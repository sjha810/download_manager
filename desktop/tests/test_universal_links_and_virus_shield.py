"""Tests for universal download links (HTTP/HTTPS/FTP/data), Site Logins, and Virus Shield."""

from __future__ import annotations

import base64
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from domain.enums import DownloadStatus
from domain.exceptions import UnsafeUrlError
from infrastructure.database.repositories import SettingsRepository
from infrastructure.database.session import DatabaseManager
from modules.security_shield.virus_guard import scan_bytes_for_virus, scan_file_for_virus
from services.download_service import DownloadService
from services.settings_service import SettingsService
from tests.http_test_server import LocalTestServer

_EICAR_BYTES = (
    b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
)


def _make_service(tmp_path: Path) -> DownloadService:
    db = DatabaseManager(tmp_path / "fluxdm.db")
    db.initialize(migrations_dir=Path(__file__).resolve().parents[1] / "migrations")
    settings = SettingsService(SettingsRepository(db), base_dir=tmp_path)
    settings.update(
        allow_private_network_urls=True,
        notify_on_complete=False,
        notify_on_fail=False,
    )
    return DownloadService(db, settings)


def test_virus_links_and_malware_payloads_blocked(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        virus_urls = [
            "javascript:alert(1)",
            "vbscript:msgbox(1)",
            "data:text/html,<script>evil()</script>",
            "https://secure.eicar.org/eicar.com.txt",
            "https://cdn.example.com/invoice.pdf.exe",
            "https://cdn.example.com/payload.vbs",
            "https://cdn.example.com/screensaver.scr",
            "http://198.51.100.12/dropper.exe",
        ]
        for bad_url in virus_urls:
            with pytest.raises(UnsafeUrlError):
                svc.add_download(bad_url, start_immediately=False)

        with LocalTestServer() as srv:
            srv.state.files["/eicar.bin"] = _EICAR_BYTES
            srv.state.files["/spoofed.pdf"] = b"MZ\x90\x00" + b"A" * 512

            with pytest.raises(UnsafeUrlError, match="EICAR"):
                svc.probe_url(f"{srv.base_url}/eicar.bin")
            with pytest.raises(UnsafeUrlError, match="spoofing|Trojan"):
                svc.probe_url(f"{srv.base_url}/spoofed.pdf")

        mem_res = scan_bytes_for_virus(_EICAR_BYTES, filename="eicar.com")
        assert mem_res.clean is False
        assert mem_res.threat_name == "EICAR.Test.Signature"

        # Test streaming disk file scanner + quarantine without fighting live host Defender locks
        infected = tmp_path / "infected.dat"
        marker = b"FLUXDM-SYNTHETIC-AV-SIGNATURE"
        infected.write_bytes(b"header-" + marker + b"-tail")
        with patch("modules.security_shield.virus_guard._EICAR_SIG", marker):
            res = scan_file_for_virus(infected, use_defender=False, quarantine_on_detect=True)
        assert res.clean is False
        assert res.threat_name == "EICAR.Test.File"
        assert not infected.exists()
    finally:
        svc.stop_background_services()


def test_data_uri_and_ftp_and_site_logins(tmp_path: Path) -> None:
    svc = _make_service(tmp_path)
    try:
        # 1. data: URI download
        b64 = base64.b64encode(b"Universal Data URI Content OK").decode("ascii")
        dl = svc.add_download(
            f"data:text/plain;base64,{b64}",
            filename="hello_data.txt",
            start_immediately=True,
        )
        assert dl.status == DownloadStatus.COMPLETED
        assert Path(dl.save_path).read_bytes() == b"Universal Data URI Content OK"

        # 2. Protected HTTP Basic server + Site Logins vault
        expected_auth = "Basic " + base64.b64encode(b"alice:wonderland").decode("ascii")
        body = b"PROTECTED-BINARY-BODY" * 64

        class _AuthHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_HEAD(self) -> None:
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()

            def do_GET(self) -> None:
                if self.headers.get("Authorization") != expected_auth:
                    self.send_response(401)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _AuthHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            port = srv.server_address[1]
            svc.site_logins.upsert("127.0.0.1", "alice", "wonderland", notes="Test Auth")
            auth_dl = svc.add_download(
                f"http://127.0.0.1:{port}/secret.bin",
                start_immediately=True,
            )
            assert auth_dl.id is not None
            svc.download_manager.wait_for_download(auth_dl.id, timeout=10.0)
            done = svc.get_download(auth_dl.id)
            assert done is not None
            assert done.status == DownloadStatus.COMPLETED
            assert Path(done.save_path).read_bytes() == body
        finally:
            srv.shutdown()
            srv.server_close()

        # 3. FTP probe & URL scheme acceptance cleanly routed
        from domain.entities import ProbeResult

        with (
            patch("infrastructure.ftp_client.probe_ftp_url") as mock_ftp_probe,
            patch("services.download_service.probe_ftp_url") as mock_svc_probe,
        ):
            mock_probe = ProbeResult(
                final_url="ftp://mirror.example.com/debian.iso",
                status_code=200,
                content_length=1024,
                accept_ranges=True,
                etag=None,
                last_modified=None,
                content_disposition=None,
                content_type="application/octet-stream",
                suggested_filename="debian.iso",
            )
            mock_ftp_probe.return_value = mock_probe
            mock_svc_probe.return_value = mock_probe
            info = svc.probe_url("ftp://mirror.example.com/debian.iso")
            assert info["filename"] == "debian.iso"
            assert info["accept_ranges"] is True
    finally:
        svc.stop_background_services()
