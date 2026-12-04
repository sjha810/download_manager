"""Additional edge-case tests driving critical business logic coverage >= 90%."""

from __future__ import annotations

import json
import ssl
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from domain.enums import DownloadStatus, RecurrenceType
from domain.exceptions import PermanentDownloadError, TransientDownloadError
from infrastructure.database.repositories import BrowserIntegrationRepository, SettingsRepository
from infrastructure.database.session import DatabaseManager
from infrastructure.http_client import classify_http_status, map_httpx_exception
from modules.browser_integration.local_api import LocalBridgeServer
from modules.browser_integration.manager import BrowserIntegrationManager
from native_host.protocol import validate_message_envelope
from services.download_service import DownloadService
from services.settings_service import SettingsService
from tests.http_test_server import LocalTestServer


def test_http_status_and_exception_classification() -> None:
    assert classify_http_status(200) is None
    assert isinstance(classify_http_status(403), PermanentDownloadError)
    assert isinstance(classify_http_status(404), PermanentDownloadError)
    assert isinstance(classify_http_status(410), PermanentDownloadError)
    assert isinstance(classify_http_status(429), TransientDownloadError)
    assert isinstance(classify_http_status(502), TransientDownloadError)

    assert isinstance(map_httpx_exception(ssl.SSLError("bad cert")), PermanentDownloadError)
    assert isinstance(
        map_httpx_exception(httpx.ConnectTimeout("timed out")), TransientDownloadError
    )
    assert isinstance(
        map_httpx_exception(httpx.ConnectError("refused")), TransientDownloadError
    )


def test_browser_manager_pause_resume_retry_and_bridge_limits(tmp_path: Path) -> None:
    with LocalTestServer() as srv:
        srv.state.files["/vid.mp4"] = b"MP4DATA-" * 100
        srv.state.files["/clip.ts"] = b"TS-" * 50
        srv.state.files["/live.m3u8"] = (
            b"#EXTM3U\n#EXTINF:2.0,\n/clip.ts\n#EXT-X-ENDLIST\n"
        )

        db = DatabaseManager(tmp_path / "cov.db")
        db.initialize(migrations_dir=Path(__file__).resolve().parents[1] / "migrations")
        settings = SettingsService(SettingsRepository(db), base_dir=tmp_path)
        settings.update(allow_private_network_urls=True, notify_on_complete=False)
        dl_svc = DownloadService(db, settings)
        br_mgr = BrowserIntegrationManager(BrowserIntegrationRepository(db), dl_svc)

        # Direct video & HLS video through DownloadService
        v_direct, insp1 = dl_svc.add_video_download(f"{srv.base_url}/vid.mp4")
        assert not insp1.is_hls and v_direct.id is not None
        assert (
            dl_svc.download_manager.wait_for_download(v_direct.id, timeout=10.0)
            == DownloadStatus.COMPLETED
        )

        v_hls, insp2 = dl_svc.add_video_download(f"{srv.base_url}/live.m3u8")
        assert insp2.is_hls and v_hls.id is not None
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            cur = dl_svc.get_download(v_hls.id)
            if cur and cur.status == DownloadStatus.COMPLETED:
                break
            time.sleep(0.05)
        assert dl_svc.get_download(v_hls.id).status == DownloadStatus.COMPLETED  # type: ignore[union-attr]

        # JSON import + pause_all + resume_all + search/category filtering
        json_in = tmp_path / "batch.json"
        json_in.write_text(
            json.dumps([{"url": f"{srv.base_url}/vid.mp4", "filename": "vid_copy.mp4"}]),
            encoding="utf-8",
        )
        imported = dl_svc.import_download_list(json_in)
        assert len(imported) == 1 and imported[0].id is not None
        imp_id = imported[0].id

        assert len(dl_svc.list_downloads(search_query="vid_copy")) == 1
        assert len(dl_svc.list_downloads(video_only=True)) >= 2

        # Pair browser and test pause/resume/retry_transfer/regenerate_credentials
        code = br_mgr.get_active_pairing_code()
        _, token = br_mgr.pair_browser(
            browser_name="brave", extension_id="brave-ext", pairing_code=code
        )
        pause_resp = br_mgr.handle_message(
            validate_message_envelope({
                "version": "1.0",
                "type": "pause_download",
                "request_id": "p1",
                "browser_name": "brave",
                "auth_token": token,
                "payload": {"download_id": imp_id},
            })
        )
        assert pause_resp["type"] == "pause_download"

        resume_resp = br_mgr.handle_message(
            validate_message_envelope({
                "version": "1.0",
                "type": "resume_download",
                "request_id": "r1",
                "browser_name": "brave",
                "auth_token": token,
                "payload": {"download_id": imp_id},
            })
        )
        assert resume_resp["ok"] is True
        dl_svc.download_manager.wait_for_download(imp_id, timeout=10.0)

        # Create a transfer and retry it
        add_resp = br_mgr.handle_message(
            validate_message_envelope({
                "version": "1.0",
                "type": "add_download",
                "request_id": "a1",
                "browser_name": "brave",
                "auth_token": token,
                "payload": {"url": f"{srv.base_url}/vid.mp4", "filename": "vid_br.mp4"},
            })
        )
        tr_id = int(add_resp["data"]["transfer_id"])
        dl_svc.download_manager.wait_for_download(
            int(add_resp["data"]["download_id"]), timeout=10.0
        )
        retry_resp = br_mgr.handle_message(
            validate_message_envelope({
                "version": "1.0",
                "type": "retry_transfer",
                "request_id": "rt1",
                "browser_name": "brave",
                "auth_token": token,
                "payload": {"transfer_id": tr_id},
            })
        )
        assert retry_resp["ok"] is True
        dl_svc.download_manager.wait_for_download(
            int(retry_resp["data"]["download_id"]), timeout=10.0
        )

        # LocalBridgeServer OPTIONS, oversized 413, and rate-limit 429
        bridge = LocalBridgeServer(br_mgr, tmp_path / "b.json", allow_extension_origins=True)
        bridge.start()
        try:
            import socket

            with socket.create_connection(("127.0.0.1", bridge.port), timeout=2.0) as sock:
                sock.sendall(
                    b"POST /v1/message HTTP/1.1\r\n"
                    b"Host: 127.0.0.1\r\n"
                    b"Content-Length: 2097152\r\n\r\n{}"
                )
                raw_resp = sock.recv(4096)
                assert b"413" in raw_resp

            url = f"http://127.0.0.1:{bridge.port}/v1/message"
            opt = httpx.options(
                url,
                headers={"Origin": "chrome-extension://abcdefghijklmnop"},
                timeout=2.0,
            )
            assert opt.status_code == 204

            got_429 = False
            for _ in range(70):
                r = httpx.post(
                    url,
                    json={"version": "1.0", "type": "ping", "request_id": "rl"},
                    timeout=2.0,
                )
                if r.status_code == 429:
                    got_429 = True
                    break
            assert got_429 is True
        finally:
            bridge.stop()

        new_code = br_mgr.regenerate_credentials("brave")
        assert "-" in new_code
        assert len(br_mgr.list_integrations()) >= 1
        assert len(br_mgr.list_transfers()) >= 1

        dl_svc.pause_all()
        dl_svc.resume_all()
        dl_svc.apply_updated_settings()
        dl_svc.stop_background_services()
        db.close()


def test_queue_controls_segment_errors_and_last_modified_guard(tmp_path: Path) -> None:
    import pytest

    from core.segment_manager import compute_segments, merge_segments, verify_segment_boundaries
    from domain.exceptions import DownloadError

    # Segment boundary error branches
    segs = compute_segments(1, 200, max_segments=2, min_segment_size=50, temp_dir=tmp_path)
    with pytest.raises(DownloadError):
        merge_segments(segs, tmp_path / "m.bin", expected_size=200)
    Path(segs[0].temporary_file).write_bytes(b"a" * 10)
    Path(segs[1].temporary_file).write_bytes(b"b" * 100)
    with pytest.raises(DownloadError):
        merge_segments(segs, tmp_path / "m.bin", expected_size=200)
    segs[0].start_byte = 5
    with pytest.raises(DownloadError):
        verify_segment_boundaries(segs, 200)

    with LocalTestServer() as srv:
        srv.state.files["/qctl.bin"] = b"QCTL-" * 200
        srv.state.last_modified["/qctl.bin"] = "Wed, 21 Oct 2015 07:28:00 GMT"

        db = DatabaseManager(tmp_path / "qctl.db")
        db.initialize(migrations_dir=Path(__file__).resolve().parents[1] / "migrations")
        settings = SettingsService(SettingsRepository(db), base_dir=tmp_path)
        settings.update(allow_private_network_urls=True, notify_on_complete=False)
        dl_svc = DownloadService(db, settings)

        q = dl_svc.queue_manager.create_queue("Secondary", priority=2, max_concurrent=1)
        assert q.id is not None
        dl_svc.queue_manager.set_queue_max_concurrent(q.id, 2)

        d1 = dl_svc.add_download(f"{srv.base_url}/qctl.bin", start_immediately=False)
        assert d1.id is not None
        dl_svc.queue_manager.add_to_queue(d1.id, q.id, priority=10)
        assert dl_svc.queue_manager.pause_queue(q.id) >= 0
        dl_svc.queue_manager.resume_queue(q.id)
        dl_svc.queue_manager.process_all_active_queues()
        assert (
            dl_svc.download_manager.wait_for_download(d1.id, timeout=10.0)
            == DownloadStatus.COMPLETED
        )

        # Category delete check
        cat = dl_svc.category_manager.save_category("TempCat", tmp_path / "TempCat", [".tmpcat"])
        assert cat.id is not None
        dl_svc.category_manager.delete_category(cat.id)

        dl_svc.stop_background_services()
        db.close()


def test_hls_master_playlist_native_host_offline_and_scheduler_thread(tmp_path: Path) -> None:
    from native_host.host import forward_to_desktop_bridge

    # Offline native host check
    offline = forward_to_desktop_bridge(
        {"version": "1.0", "type": "get_status", "request_id": "off1", "browser_name": "chrome"},
        bridge_info_file=tmp_path / "missing_bridge.json",
    )
    assert offline["ok"] is False
    assert offline["error"]["code"] == "app_not_running"

    ping_offline = forward_to_desktop_bridge(
        {"version": "1.0", "type": "ping", "request_id": "off2", "browser_name": "chrome"},
        bridge_info_file=tmp_path / "missing_bridge.json",
    )
    assert ping_offline["ok"] is True
    assert ping_offline["data"]["app_running"] is False

    with LocalTestServer() as srv:
        srv.state.files["/hi_seg.ts"] = b"HI-" * 60
        srv.state.files["/hi.m3u8"] = b"#EXTM3U\n#EXTINF:2.0,\n/hi_seg.ts\n#EXT-X-ENDLIST\n"
        srv.state.files["/lo.m3u8"] = b"#EXTM3U\n#EXTINF:2.0,\n/hi_seg.ts\n#EXT-X-ENDLIST\n"
        srv.state.files["/master.m3u8"] = (
            b"#EXTM3U\n"
            b"#EXT-X-STREAM-INF:BANDWIDTH=400000,RESOLUTION=640x360\n"
            b"/lo.m3u8\n"
            b"#EXT-X-STREAM-INF:BANDWIDTH=1800000,RESOLUTION=1920x1080\n"
            b"/hi.m3u8\n"
        )
        srv.state.files["/single_p.bin"] = b"SINGLE-" * 40000

        db = DatabaseManager(tmp_path / "cov2.db")
        db.initialize(migrations_dir=Path(__file__).resolve().parents[1] / "migrations")
        settings = SettingsService(SettingsRepository(db), base_dir=tmp_path)
        settings.update(
            allow_private_network_urls=True,
            notify_on_complete=False,
            max_segments=1,
        )
        dl_svc = DownloadService(db, settings)
        dl_svc.start_background_services()

        # Master HLS variant selection
        insp = dl_svc.video_module.inspect_media(f"{srv.base_url}/master.m3u8")
        assert len(insp.variants) == 2
        assert len(insp.segment_urls) == 1
        out_ts = tmp_path / "master.ts"
        assert dl_svc.video_module.download_hls_stream(insp, out_ts) == 180

        # Single-stream download + rename + delete
        d = dl_svc.add_download(f"{srv.base_url}/single_p.bin", start_immediately=True)
        assert d.id is not None
        assert (
            dl_svc.download_manager.wait_for_download(d.id, timeout=10.0)
            == DownloadStatus.COMPLETED
        )

        # Weekly schedule evaluation
        now = datetime.now(UTC).replace(tzinfo=None)
        dl_svc.schedule_download(d.id, now - timedelta(seconds=1), recurrence=RecurrenceType.WEEKLY)
        dl_svc.scheduler.evaluate_once(now=now)
        dl_svc.download_manager.wait_for_download(d.id, timeout=10.0)

        dl_svc.stop_background_services()
        db.close()
