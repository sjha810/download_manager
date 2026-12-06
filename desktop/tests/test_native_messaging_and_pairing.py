"""Tests for Native Messaging protocol, pairing, security guards, and LocalBridgeServer."""

from __future__ import annotations

import io
from pathlib import Path

import httpx
import pytest

from domain.enums import ConnectionStatus, DownloadStatus
from domain.exceptions import NativeMessagingError
from infrastructure.database.repositories import BrowserIntegrationRepository, SettingsRepository
from infrastructure.database.session import DatabaseManager
from modules.browser_integration.local_api import LocalBridgeServer
from modules.browser_integration.manager import BrowserIntegrationManager
from native_host.host import run_stdio_loop
from native_host.installer.registry import (
    build_manifest_payload,
    register_native_messaging_host,
    unregister_native_messaging_host,
)
from native_host.protocol import (
    read_framed_message,
    validate_message_envelope,
    write_framed_message,
)
from services.download_service import DownloadService
from services.settings_service import SettingsService
from tests.http_test_server import LocalTestServer


def _setup_browser_stack(
    tmp_path: Path, *, allow_private: bool = True
) -> tuple[DatabaseManager, DownloadService, BrowserIntegrationManager]:
    db = DatabaseManager(tmp_path / "native_test.db")
    db.initialize(migrations_dir=Path(__file__).resolve().parents[1] / "migrations")
    settings = SettingsService(SettingsRepository(db), base_dir=tmp_path)
    settings.update(
        allow_private_network_urls=allow_private,
        notify_on_complete=False,
        notify_on_fail=False,
    )
    dl_svc = DownloadService(db, settings)
    br_repo = BrowserIntegrationRepository(db)
    br_mgr = BrowserIntegrationManager(br_repo, dl_svc)
    return db, dl_svc, br_mgr


def test_native_framing_and_protocol_validation() -> None:
    buf = io.BytesIO()
    sample = {"version": "1.0", "type": "ping", "request_id": "r1", "browser_name": "chrome"}
    write_framed_message(buf, sample)
    buf.seek(0)
    parsed = read_framed_message(buf)
    assert parsed == sample
    env = validate_message_envelope(parsed)  # type: ignore[arg-type]
    assert env.msg_type == "ping"

    # Reject unknown/arbitrary commands
    with pytest.raises(NativeMessagingError):
        validate_message_envelope({"version": "1.0", "type": "exec_shell", "payload": {}})

    # Reject oversized frames
    bad_buf = io.BytesIO((2 * 1024 * 1024).to_bytes(4, "little") + b"{}")
    with pytest.raises(NativeMessagingError):
        read_framed_message(bad_buf)


def test_pairing_token_hashing_auth_and_revocation(tmp_path: Path) -> None:
    db, dl_svc, br_mgr = _setup_browser_stack(tmp_path)
    code = br_mgr.generate_pairing_code()

    # Wrong code fails
    pair_fail = br_mgr.handle_message(
        validate_message_envelope({
            "version": "1.0",
            "type": "pair_request",
            "request_id": "1",
            "browser_name": "chrome",
            "payload": {"pairing_code": "0000-0000", "extension_id": "ext123"},
        })
    )
    assert pair_fail["ok"] is False

    # Valid pairing returns token once and stores salted hash only
    pair_ok = br_mgr.handle_message(
        validate_message_envelope({
            "version": "1.0",
            "type": "pair_request",
            "request_id": "2",
            "browser_name": "chrome",
            "payload": {"pairing_code": code, "extension_id": "ext123"},
        })
    )
    assert pair_ok["ok"] is True
    token = pair_ok["data"]["auth_token"]
    assert isinstance(token, str) and len(token) >= 20

    stored = br_mgr._repo.get_by_browser("chrome")
    assert stored is not None
    entity, token_hash, token_salt = stored
    assert token_hash is not None and token_salt is not None
    assert token not in token_hash  # Never stored in plaintext

    # Authenticated status call succeeds
    status_resp = br_mgr.handle_message(
        validate_message_envelope({
            "version": "1.0",
            "type": "get_status",
            "request_id": "3",
            "browser_name": "chrome",
            "auth_token": token,
            "payload": {},
        })
    )
    assert status_resp["ok"] is True
    assert status_resp["data"]["paired"] is True

    # Revoke access -> subsequent requests fail
    br_mgr.revoke_browser("chrome")
    revoked_resp = br_mgr.handle_message(
        validate_message_envelope({
            "version": "1.0",
            "type": "get_status",
            "request_id": "4",
            "browser_name": "chrome",
            "auth_token": token,
            "payload": {},
        })
    )
    assert revoked_resp["ok"] is False
    assert revoked_resp["error"]["code"] == "not_paired"
    stored_after = br_mgr._repo.get_by_browser("chrome")
    assert (
        stored_after is not None
        and stored_after[0].connection_status == ConnectionStatus.REVOKED
    )

    dl_svc.stop_background_services()
    db.close()


def test_auto_pair_extensions_and_revocation_guard(tmp_path: Path) -> None:
    db, dl_svc, br_mgr = _setup_browser_stack(tmp_path)

    ping_resp = br_mgr.handle_message(
        validate_message_envelope({
            "version": "1.0",
            "type": "ping",
            "request_id": "ap-1",
            "browser_name": "edge",
            "payload": {},
        })
    )
    assert ping_resp["ok"] is True
    assert ping_resp["data"]["auto_pair"] is True

    auto_ok = br_mgr.handle_message(
        validate_message_envelope({
            "version": "1.0",
            "type": "pair_request",
            "request_id": "ap-2",
            "browser_name": "edge",
            "payload": {"auto_pair": True, "extension_id": "edge-ext-1"},
        })
    )
    assert auto_ok["ok"] is True
    token = auto_ok["data"]["auth_token"]
    assert isinstance(token, str) and len(token) >= 20

    # Revoked browser cannot bypass revocation via auto_pair
    br_mgr.revoke_browser("edge")
    auto_revoked = br_mgr.handle_message(
        validate_message_envelope({
            "version": "1.0",
            "type": "pair_request",
            "request_id": "ap-3",
            "browser_name": "edge",
            "payload": {"auto_pair": True, "extension_id": "edge-ext-1"},
        })
    )
    assert auto_revoked["ok"] is False

    # Disabled setting blocks auto_pair
    dl_svc._settings.update(auto_pair_extensions=False)
    auto_disabled = br_mgr.handle_message(
        validate_message_envelope({
            "version": "1.0",
            "type": "pair_request",
            "request_id": "ap-4",
            "browser_name": "brave",
            "payload": {"auto_pair": True, "extension_id": "brave-ext-1"},
        })
    )
    assert auto_disabled["ok"] is False

    dl_svc.stop_background_services()
    db.close()


def test_stdio_native_host_end_to_end_via_local_bridge(tmp_path: Path) -> None:
    with LocalTestServer() as srv:
        srv.state.files["/ext_file.zip"] = b"ZIPPAYLOAD" * 100
        db, dl_svc, br_mgr = _setup_browser_stack(tmp_path, allow_private=True)
        bridge_file = tmp_path / "ipc_bridge.json"
        bridge = LocalBridgeServer(br_mgr, bridge_file, allow_extension_origins=True)
        bridge.start()

        try:
            code = br_mgr.generate_pairing_code()
            in_stream = io.BytesIO()
            out_stream = io.BytesIO()

            # 1. Ping + Pair
            write_framed_message(
                in_stream,
                {"version": "1.0", "type": "ping", "request_id": "p1", "browser_name": "edge"},
            )
            write_framed_message(
                in_stream,
                {
                    "version": "1.0",
                    "type": "pair_request",
                    "request_id": "p2",
                    "browser_name": "edge",
                    "payload": {"pairing_code": code, "extension_id": "edge-ext-1"},
                },
            )
            in_stream.seek(0)
            run_stdio_loop(in_stream, out_stream, bridge_info_file=bridge_file)

            out_stream.seek(0)
            ping_resp = read_framed_message(out_stream)
            pair_resp = read_framed_message(out_stream)
            assert ping_resp is not None and ping_resp["data"]["app_running"] is True
            assert pair_resp is not None and pair_resp["ok"] is True
            token = pair_resp["data"]["auth_token"]

            # 2. Send actual download over stdio native host
            in2 = io.BytesIO()
            out2 = io.BytesIO()
            write_framed_message(
                in2,
                {
                    "version": "1.0",
                    "type": "add_download",
                    "request_id": "d1",
                    "browser_name": "edge",
                    "auth_token": token,
                    "payload": {
                        "url": f"{srv.base_url}/ext_file.zip",
                        "filename": "ext_file.zip",
                        "source_page": f"{srv.base_url}/downloads",
                    },
                },
            )
            in2.seek(0)
            run_stdio_loop(in2, out2, bridge_info_file=bridge_file)
            out2.seek(0)
            dl_resp = read_framed_message(out2)
            assert dl_resp is not None and dl_resp["ok"] is True
            dl_id = int(dl_resp["data"]["download_id"])

            assert (
                dl_svc.download_manager.wait_for_download(dl_id, timeout=10.0)
                == DownloadStatus.COMPLETED
            )

            # 2b. Verify probe_url & set_speed_limit protocol actions over native host
            in_adv = io.BytesIO()
            out_adv = io.BytesIO()
            write_framed_message(
                in_adv,
                {
                    "version": "1.0",
                    "type": "probe_url",
                    "request_id": "pr1",
                    "browser_name": "edge",
                    "auth_token": token,
                    "payload": {"url": f"{srv.base_url}/ext_file.zip"},
                },
            )
            write_framed_message(
                in_adv,
                {
                    "version": "1.0",
                    "type": "set_speed_limit",
                    "request_id": "sp1",
                    "browser_name": "edge",
                    "auth_token": token,
                    "payload": {"kbps": 2048},
                },
            )
            in_adv.seek(0)
            run_stdio_loop(in_adv, out_adv, bridge_info_file=bridge_file)
            out_adv.seek(0)
            probe_resp = read_framed_message(out_adv)
            spd_resp = read_framed_message(out_adv)
            assert probe_resp is not None and probe_resp["ok"] is True
            assert probe_resp["data"]["filename"] == "ext_file.zip"
            assert spd_resp is not None and spd_resp["ok"] is True
            assert spd_resp["data"]["global_bandwidth_limit_kbps"] == 2048
            rec = dl_svc.get_download(dl_id)
            assert rec is not None
            assert Path(rec.save_path).read_bytes() == b"ZIPPAYLOAD" * 100

            # 3. Disallow evil external origin on LocalBridgeServer
            evil_resp = httpx.post(
                f"http://127.0.0.1:{bridge.port}/v1/message",
                json={"version": "1.0", "type": "ping", "request_id": "x"},
                headers={"Origin": "https://evil.example.com"},
                timeout=3.0,
            )
            assert evil_resp.status_code == 403
        finally:
            bridge.stop()
            dl_svc.stop_background_services()
            db.close()


def test_ssrf_blocked_from_browser_integration(tmp_path: Path) -> None:
    db, dl_svc, br_mgr = _setup_browser_stack(tmp_path, allow_private=False)
    code = br_mgr.generate_pairing_code()
    _, token = br_mgr.pair_browser(browser_name="firefox", extension_id="ff@ext", pairing_code=code)

    resp = br_mgr.handle_message(
        validate_message_envelope({
            "version": "1.0",
            "type": "add_download",
            "request_id": "ssrf1",
            "browser_name": "firefox",
            "auth_token": token,
            "payload": {"url": "http://127.0.0.1:8080/internal-admin"},
        })
    )
    assert resp["ok"] is False
    assert resp["error"]["code"] == "download_rejected"
    dl_svc.stop_background_services()
    db.close()


def test_manifest_generation_and_unregistration(tmp_path: Path) -> None:
    manifests_dir = tmp_path / "manifests"
    chrome_manifest = register_native_messaging_host(
        "chrome",
        manifests_dir,
        chromium_extension_ids=["abcdefghijklmnopabcdefghijklmnop"],
        write_registry=False,
    )
    ff_manifest = register_native_messaging_host(
        "firefox",
        manifests_dir,
        write_registry=False,
    )
    assert chrome_manifest.exists()
    assert ff_manifest.exists()
    ff_payload = build_manifest_payload("firefox", host_command_path=tmp_path / "host.bat")
    assert "allowed_extensions" in ff_payload
    unregister_native_messaging_host("chrome", manifests_dir, write_registry=False)
    assert not chrome_manifest.exists()
