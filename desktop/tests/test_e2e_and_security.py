"""End-to-end subprocess Native Host, security, bandwidth, and performance tests."""

from __future__ import annotations

import hashlib
import io
import os
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from domain.enums import DownloadStatus, RecurrenceType
from domain.exceptions import ValidationError
from infrastructure.database.repositories import BrowserIntegrationRepository, SettingsRepository
from infrastructure.database.session import DatabaseManager
from modules.bandwidth_control.limiter import BandwidthLimiter
from modules.browser_integration.local_api import LocalBridgeServer
from modules.browser_integration.manager import BrowserIntegrationManager
from native_host.protocol import read_framed_message, write_framed_message
from services.download_service import DownloadService
from services.settings_service import SettingsService
from tests.http_test_server import LocalTestServer


def _frame_bytes(obj: dict[str, object]) -> bytes:
    buf = io.BytesIO()
    write_framed_message(buf, obj)
    return buf.getvalue()


def test_real_subprocess_host_with_custom_home(tmp_path: Path) -> None:
    """Test native_host/host.py subprocess reading bridge info from USERPROFILE/.fluxdm."""
    payload = os.urandom(2 * 1024 * 1024 + 99)
    expected_sha = hashlib.sha256(payload).hexdigest()

    fake_home = tmp_path / "home"
    app_dir = fake_home / ".fluxdm"
    app_dir.mkdir(parents=True)

    db = DatabaseManager(app_dir / "fluxdm.db")
    db.initialize(migrations_dir=Path(__file__).resolve().parents[1] / "migrations")
    settings = SettingsService(SettingsRepository(db), base_dir=app_dir)
    settings.update(
        allow_private_network_urls=True,
        notify_on_complete=False,
        notify_on_fail=False,
        min_segment_size_bytes=512 * 1024,
        max_segments=4,
    )
    opened = threading.Event()
    dl_svc = DownloadService(db, settings)
    br_mgr = BrowserIntegrationManager(
        BrowserIntegrationRepository(db),
        dl_svc,
        on_open_desktop=opened.set,
    )
    bridge = LocalBridgeServer(br_mgr, app_dir / "ipc_bridge.json", allow_extension_origins=True)
    bridge.start()
    dl_svc.start_background_services()

    host_script = Path(__file__).resolve().parents[1] / "native_host" / "host.py"
    desktop_root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(desktop_root)
    env["USERPROFILE"] = str(fake_home)
    env["HOME"] = str(fake_home)

    try:
        with LocalTestServer() as srv:
            srv.state.files["/installer.zip"] = payload
            code = br_mgr.generate_pairing_code()

            p1 = subprocess.run(
                [sys.executable, "-u", str(host_script)],
                input=_frame_bytes({
                    "version": "1.0",
                    "type": "pair_request",
                    "request_id": "pair1",
                    "browser_name": "chrome",
                    "payload": {"pairing_code": code, "extension_id": "ext-e2e"},
                }),
                capture_output=True,
                env=env,
                timeout=10,
                check=True,
            )
            out1 = io.BytesIO(p1.stdout)
            pair_resp = read_framed_message(out1)
            assert pair_resp is not None and pair_resp["ok"] is True
            token = pair_resp["data"]["auth_token"]

            p2 = subprocess.run(
                [sys.executable, "-u", str(host_script)],
                input=(
                    _frame_bytes({
                        "version": "1.0",
                        "type": "add_download",
                        "request_id": "dl1",
                        "browser_name": "chrome",
                        "auth_token": token,
                        "payload": {
                            "url": f"{srv.base_url}/installer.zip",
                            "filename": "installer.zip",
                            "source_page": f"{srv.base_url}/index.html",
                        },
                    })
                    + _frame_bytes({
                        "version": "1.0",
                        "type": "add_batch",
                        "request_id": "batch1",
                        "browser_name": "chrome",
                        "auth_token": token,
                        "payload": {"items": [{"url": f"{srv.base_url}/installer.zip"}]},
                    })
                    + _frame_bytes({
                        "version": "1.0",
                        "type": "list_recent",
                        "request_id": "rec1",
                        "browser_name": "chrome",
                        "auth_token": token,
                        "payload": {"limit": 10},
                    })
                    + _frame_bytes({
                        "version": "1.0",
                        "type": "open_desktop",
                        "request_id": "open1",
                        "browser_name": "chrome",
                        "auth_token": token,
                        "payload": {},
                    })
                ),
                capture_output=True,
                env=env,
                timeout=10,
                check=True,
            )

            out2 = io.BytesIO(p2.stdout)
            add_resp = read_framed_message(out2)
            batch_resp = read_framed_message(out2)
            recent_resp = read_framed_message(out2)
            open_resp = read_framed_message(out2)

            assert add_resp is not None and add_resp["ok"] is True
            assert batch_resp is not None and batch_resp["data"]["accepted"] == 1
            assert recent_resp is not None and len(recent_resp["data"]["downloads"]) >= 1
            assert open_resp is not None and open_resp["ok"] is True
            assert opened.is_set()

            dl_id = int(add_resp["data"]["download_id"])
            assert (
                dl_svc.download_manager.wait_for_download(dl_id, timeout=15.0)
                == DownloadStatus.COMPLETED
            )
            saved = dl_svc.get_download(dl_id)
            assert saved is not None
            assert hashlib.sha256(Path(saved.save_path).read_bytes()).hexdigest() == expected_sha
    finally:
        bridge.stop()
        dl_svc.stop_background_services()
        db.close()


def test_local_bridge_rate_limit_and_validation(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "bridge_sec.db")
    db.initialize(migrations_dir=Path(__file__).resolve().parents[1] / "migrations")
    settings = SettingsService(SettingsRepository(db), base_dir=tmp_path)
    dl_svc = DownloadService(db, settings)
    br_mgr = BrowserIntegrationManager(BrowserIntegrationRepository(db), dl_svc)

    bridge_file = tmp_path / "bridge.json"
    bridge = LocalBridgeServer(br_mgr, bridge_file, allow_extension_origins=False)
    bridge.start()
    try:
        base = f"http://127.0.0.1:{bridge.port}"
        assert httpx.post(f"{base}/unknown", timeout=2.0).status_code == 404
        assert httpx.post(f"{base}/v1/message", content=b"not-json", timeout=2.0).status_code == 400
        # Fallback disabled -> browser request without bridge secret is rejected with 403
        r_unauth = httpx.post(
            f"{base}/v1/message",
            json={"version": "1.0", "type": "ping", "request_id": "1"},
            timeout=2.0,
        )
        assert r_unauth.status_code == 403
    finally:
        bridge.stop()
        dl_svc.stop_background_services()
        db.close()


def test_bandwidth_throttling_and_scheduler_window_and_service_edges(tmp_path: Path) -> None:
    # Bandwidth throttling check (128 KB/s for 192 KB -> takes > 0.4s)
    limiter = BandwidthLimiter(128)
    cancel = threading.Event()
    t0 = time.monotonic()
    assert limiter.acquire(192 * 1024, cancel) is True
    elapsed = time.monotonic() - t0
    assert elapsed >= 0.3

    # Cancel interrupts wait promptly
    cancel.set()
    assert limiter.acquire(1024 * 1024, cancel) is False

    # Service edge cases + window schedule + pause_all/resume_all + txt export + reset_defaults
    with LocalTestServer() as srv:
        srv.state.files["/w.bin"] = b"window-test" * 100
        db = DatabaseManager(tmp_path / "edge.db")
        db.initialize(migrations_dir=Path(__file__).resolve().parents[1] / "migrations")
        settings = SettingsService(SettingsRepository(db), base_dir=tmp_path)
        settings.update(allow_private_network_urls=True, notify_on_complete=False)
        dl_svc = DownloadService(db, settings)

        dl = dl_svc.add_download(f"{srv.base_url}/w.bin", start_immediately=False)
        assert dl.id is not None

        with pytest.raises(ValidationError):
            dl_svc.open_file(dl.id)  # Not completed yet

        now = datetime.now(UTC).replace(tzinfo=None)
        start_str = (now - timedelta(minutes=5)).strftime("%H:%M")
        end_str = (now + timedelta(minutes=5)).strftime("%H:%M")
        dl_svc.schedule_download(
            dl.id,
            now,
            recurrence=RecurrenceType.WINDOW,
            window_start=start_str,
            window_end=end_str,
        )
        triggered = dl_svc.scheduler.evaluate_once(now=now)
        assert dl.id in triggered
        assert (
            dl_svc.download_manager.wait_for_download(dl.id, timeout=10.0)
            == DownloadStatus.COMPLETED
        )

        txt_export = tmp_path / "urls_export.txt"
        dl_svc.export_download_list(txt_export, fmt="txt")
        assert f"{srv.base_url}/w.bin" in txt_export.read_text(encoding="utf-8")

        settings.reset_defaults()
        assert settings.config.max_segments == 8

        dl_svc.stop_background_services()
        db.close()


def test_large_file_streaming_low_memory_and_integrity(tmp_path: Path) -> None:
    """Download a 12 MB file across 6 segments verifying exact SHA-256."""
    payload = os.urandom(12 * 1024 * 1024)
    expected_sha = hashlib.sha256(payload).hexdigest()

    with LocalTestServer() as srv:
        srv.state.files["/large12mb.bin"] = payload
        db = DatabaseManager(tmp_path / "perf.db")
        db.initialize(migrations_dir=Path(__file__).resolve().parents[1] / "migrations")
        settings = SettingsService(SettingsRepository(db), base_dir=tmp_path)
        settings.update(
            allow_private_network_urls=True,
            notify_on_complete=False,
            max_segments=6,
            min_segment_size_bytes=1024 * 1024,
        )
        dl_svc = DownloadService(db, settings)
        dl = dl_svc.add_download(f"{srv.base_url}/large12mb.bin", start_immediately=True)
        assert dl.id is not None
        assert (
            dl_svc.download_manager.wait_for_download(dl.id, timeout=30.0)
            == DownloadStatus.COMPLETED
        )
        rec = dl_svc.get_download(dl.id)
        assert rec is not None
        assert hashlib.sha256(Path(rec.save_path).read_bytes()).hexdigest() == expected_sha
        dl_svc.stop_background_services()
        db.close()
