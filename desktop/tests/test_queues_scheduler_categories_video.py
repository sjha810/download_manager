"""Tests for QueueManager, SchedulerService, CategoryManager, Video, and DownloadService."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from core.scheduler import is_within_daily_window
from domain.enums import DownloadStatus, RecurrenceType
from domain.exceptions import PermanentDownloadError
from infrastructure.database.repositories import SettingsRepository
from infrastructure.database.session import DatabaseManager
from services.download_service import DownloadService
from services.settings_service import SettingsService
from tests.http_test_server import LocalTestServer


def _make_service(tmp_path: Path) -> tuple[DatabaseManager, DownloadService]:
    db = DatabaseManager(tmp_path / "svc_test.db")
    db.initialize(migrations_dir=Path(__file__).resolve().parents[1] / "migrations")
    settings = SettingsService(SettingsRepository(db), base_dir=tmp_path)
    settings.update(allow_private_network_urls=True, notify_on_complete=False, notify_on_fail=False)
    svc = DownloadService(db, settings)
    return db, svc


def test_categories_auto_detection_and_custom_rules(tmp_path: Path) -> None:
    db, svc = _make_service(tmp_path)
    cats = svc.list_categories()
    names = {c.name for c in cats}
    assert {"Documents", "Images", "Videos", "Music", "Archives", "Software", "Other"} <= names

    assert svc.category_manager.detect_category("invoice.pdf").name == "Documents"
    assert svc.category_manager.detect_category("photo.webp").name == "Images"
    assert svc.category_manager.detect_category("clip.mp4").name == "Videos"
    assert svc.category_manager.detect_category("song.flac").name == "Music"
    assert svc.category_manager.detect_category("bundle.7z").name == "Archives"
    assert svc.category_manager.detect_category("setup.msi").name == "Software"
    assert svc.category_manager.detect_category("unknown.xyz", "video/webm").name == "Videos"

    custom_dir = tmp_path / "Datasets"
    svc.category_manager.save_category("Datasets", custom_dir, [".parquet", ".arrow"])
    assert svc.category_manager.detect_category("train.parquet").name == "Datasets"
    assert custom_dir.exists()
    db.close()


def test_queue_ordering_concurrency_and_execution(tmp_path: Path) -> None:
    with LocalTestServer() as srv:
        srv.state.files["/q1.bin"] = b"1111" * 100
        srv.state.files["/q2.bin"] = b"2222" * 100
        srv.state.files["/q3.bin"] = b"3333" * 100

        db, svc = _make_service(tmp_path)
        q = svc.queue_manager.create_queue("Batch", priority=5, max_concurrent=1)
        assert q.id is not None

        d1 = svc.add_download(f"{srv.base_url}/q1.bin", start_immediately=False)
        d2 = svc.add_download(f"{srv.base_url}/q2.bin", start_immediately=False)
        d3 = svc.add_download(f"{srv.base_url}/q3.bin", start_immediately=False)
        assert d1.id and d2.id and d3.id

        for d in (d1, d2, d3):
            svc.queue_manager.add_to_queue(d.id, q.id)  # type: ignore[arg-type]
            svc._dl_repo.update_fields(d.id, status=DownloadStatus.QUEUED)  # type: ignore[arg-type]

        # Move d3 up twice so it moves ahead of d2 and d1
        assert svc.queue_manager.move_item(q.id, d3.id, -1) is True
        assert svc.queue_manager.move_item(q.id, d3.id, -1) is True
        ordered = svc._queue_repo.list_queue_downloads(q.id)
        assert ordered[0].id == d3.id

        started = svc.queue_manager.start_queue(q.id)
        assert len(started) == 1
        assert started[0] == d3.id

        for d in (d1, d2, d3):
            svc.download_manager.wait_for_download(d.id, timeout=10.0)  # type: ignore[arg-type]

        # Wait briefly for queued follow-ups dispatched on worker completion
        import time

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            statuses = [svc.get_download(d.id).status for d in (d1, d2, d3)]  # type: ignore[union-attr, arg-type]
            if all(s == DownloadStatus.COMPLETED for s in statuses):
                break
            svc.queue_manager.process_queue(q.id)
            time.sleep(0.05)

        for d in (d1, d2, d3):
            rec = svc.get_download(d.id)  # type: ignore[arg-type]
            assert rec is not None and rec.status == DownloadStatus.COMPLETED

        svc.stop_background_services()
        db.close()


def test_scheduler_once_daily_window_and_battery_pause(tmp_path: Path) -> None:
    assert is_within_daily_window(time(23, 30), "23:00", "06:00") is True
    assert is_within_daily_window(time(5, 45), "23:00", "06:00") is True
    assert is_within_daily_window(time(12, 0), "23:00", "06:00") is False

    with LocalTestServer() as srv:
        srv.state.files["/sched.bin"] = b"scheduled-bytes" * 50
        db, svc = _make_service(tmp_path)
        dl = svc.add_download(f"{srv.base_url}/sched.bin", start_immediately=False)
        assert dl.id is not None

        now = datetime.now(UTC).replace(tzinfo=None)
        sched = svc.schedule_download(
            dl.id,
            now - timedelta(seconds=5),
            recurrence=RecurrenceType.DAILY,
        )
        assert sched.id is not None

        triggered = svc.scheduler.evaluate_once(now=now)
        assert dl.id in triggered
        assert (
            svc.download_manager.wait_for_download(dl.id, timeout=10.0)
            == DownloadStatus.COMPLETED
        )

        # Verify daily recurrence bumped next scheduled_time by +1 day
        updated_scheds = svc._sched_repo.list_enabled()
        assert len(updated_scheds) == 1
        assert updated_scheds[0].scheduled_time > now

        # Battery policy check
        svc.scheduler.configure_power_policy(pause_on_battery=True, min_battery_percent=25)
        fake_battery = type("Batt", (), {"percent": 15, "power_plugged": False})()
        with patch("core.scheduler.psutil.sensors_battery", return_value=fake_battery):
            assert svc.scheduler.is_battery_restricted() is True

        svc.stop_background_services()
        db.close()


def test_video_module_hls_and_drm_rejection(tmp_path: Path) -> None:
    with LocalTestServer() as srv:
        srv.state.files["/seg1.ts"] = b"TS1-" * 100
        srv.state.files["/seg2.ts"] = b"TS2-" * 100
        srv.state.files["/stream.m3u8"] = (
            b"#EXTM3U\n"
            b"#EXT-X-VERSION:3\n"
            b"#EXTINF:4.0,\n"
            b"/seg1.ts\n"
            b"#EXTINF:4.0,\n"
            b"/seg2.ts\n"
            b"#EXT-X-ENDLIST\n"
        )
        srv.state.files["/drm.m3u8"] = (
            b"#EXTM3U\n"
            b'#EXT-X-KEY:METHOD=AES-128,URI="https://example.com/key"\n'
            b"#EXTINF:4.0,\n"
            b"/seg1.ts\n"
        )

        db, svc = _make_service(tmp_path)
        inspection = svc.video_module.inspect_media(f"{srv.base_url}/stream.m3u8")
        assert inspection.is_hls is True
        assert len(inspection.segment_urls) == 2

        out_ts = tmp_path / "video_out" / "stream.ts"
        written = svc.video_module.download_hls_stream(inspection, out_ts)
        assert written == 800
        assert out_ts.read_bytes() == (b"TS1-" * 100) + (b"TS2-" * 100)

        with pytest.raises(PermanentDownloadError):
            svc.video_module.inspect_media(f"{srv.base_url}/drm.m3u8")

        svc.stop_background_services()
        db.close()


def test_import_export_rename_trash_and_diagnostics(tmp_path: Path) -> None:
    with LocalTestServer() as srv:
        srv.state.files["/a.txt"] = b"hello"
        db, svc = _make_service(tmp_path)

        urls_file = tmp_path / "urls.txt"
        urls_file.write_text(f"{srv.base_url}/a.txt\n# comment\n", encoding="utf-8")
        imported = svc.import_download_list(urls_file)
        assert len(imported) == 1
        dl = imported[0]
        assert dl.id is not None

        svc.resume(dl.id)
        assert (
            svc.download_manager.wait_for_download(dl.id, timeout=10.0)
            == DownloadStatus.COMPLETED
        )

        new_path = svc.rename_download(dl.id, "renamed_a.txt")
        assert new_path.exists()
        assert new_path.read_bytes() == b"hello"

        export_json = tmp_path / "export.json"
        svc.export_download_list(export_json, fmt="json")
        assert "renamed_a.txt" in export_json.read_text(encoding="utf-8")

        svc.move_to_trash(dl.id)
        assert svc.get_download(dl.id).status == DownloadStatus.TRASHED  # type: ignore[union-attr]
        svc.restore_from_trash(dl.id)
        assert svc.get_download(dl.id).status == DownloadStatus.COMPLETED  # type: ignore[union-attr]

        diag_zip = svc.export_diagnostics_zip(tmp_path / "diag.zip")
        assert diag_zip.exists()

        svc.delete_download(dl.id, delete_file=True)
        assert not new_path.exists()
        assert svc.get_download(dl.id) is None

        svc.stop_background_services()
        db.close()
