"""Integration tests for DownloadEngine and DownloadManager against local HTTP server."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from core.download_engine import DownloadEngine, EngineSettings
from core.download_manager import DownloadManager
from domain.entities import DownloadEntity, ProgressSnapshot
from domain.enums import DownloadStatus
from infrastructure.database.repositories import DownloadRepository
from infrastructure.database.session import DatabaseManager
from infrastructure.http_client import HttpClientConfig
from tests.http_test_server import LocalTestServer


def _setup_repo(tmp_path: Path) -> tuple[DatabaseManager, DownloadRepository]:
    db = DatabaseManager(tmp_path / "engine_test.db")
    db.initialize(migrations_dir=Path(__file__).resolve().parents[1] / "migrations")
    return db, DownloadRepository(db)


def _engine_settings(
    tmp_path: Path, *, max_segments: int = 4, min_seg: int = 64 * 1024
) -> EngineSettings:
    return EngineSettings(
        temp_dir=tmp_path / "temp",
        max_segments=max_segments,
        min_segment_size_bytes=min_seg,
        chunk_size_bytes=64 * 1024,
        max_retries=3,
        retry_base_delay_seconds=0.05,
        retry_max_delay_seconds=0.2,
        http_config=HttpClientConfig(allow_private_network=True),
    )


def test_multi_segment_download_integrity_and_progress(tmp_path: Path) -> None:
    payload = os.urandom(2 * 1024 * 1024 + 137)  # >2 MB
    expected_sha = hashlib.sha256(payload).hexdigest()

    with LocalTestServer() as srv:
        srv.state.files["/big.bin"] = payload
        srv.state.etags["/big.bin"] = '"etag-big-1"'

        db, repo = _setup_repo(tmp_path)
        snapshots: list[ProgressSnapshot] = []
        engine = DownloadEngine(
            repo,
            _engine_settings(tmp_path, max_segments=4, min_seg=256 * 1024),
            on_progress=snapshots.append,
        )
        dest = tmp_path / "out" / "big.bin"
        dl = repo.create(
            DownloadEntity(
                id=None,
                url=f"{srv.base_url}/big.bin",
                filename="big.bin",
                save_path=str(dest),
            )
        )
        assert dl.id is not None

        status = engine.execute_download(dl.id)
        assert status == DownloadStatus.COMPLETED
        assert dest.exists()
        assert hashlib.sha256(dest.read_bytes()).hexdigest() == expected_sha
        assert any(s.status == DownloadStatus.DOWNLOADING for s in snapshots)
        assert snapshots[-1].status == DownloadStatus.COMPLETED
        # Verify range requests were actually issued across segments
        range_reqs = [r for r in srv.state.request_log if r[0] == "GET" and r[2] is not None]
        assert len(range_reqs) >= 4
        db.close()


def test_fallback_when_server_lacks_range_support(tmp_path: Path) -> None:
    payload = os.urandom(600 * 1024)
    with LocalTestServer() as srv:
        srv.state.files["/norange.bin"] = payload
        srv.state.no_range_paths.add("/norange.bin")

        db, repo = _setup_repo(tmp_path)
        engine = DownloadEngine(repo, _engine_settings(tmp_path, max_segments=4, min_seg=64 * 1024))
        dest = tmp_path / "out" / "norange.bin"
        dl = repo.create(
            DownloadEntity(
                id=None,
                url=f"{srv.base_url}/norange.bin",
                filename="norange.bin",
                save_path=str(dest),
            )
        )
        assert dl.id is not None
        assert engine.execute_download(dl.id) == DownloadStatus.COMPLETED
        assert dest.read_bytes() == payload
        db.close()


def test_unknown_file_size_and_redirect_handling(tmp_path: Path) -> None:
    payload = b"stream-data-" * 5000
    with LocalTestServer() as srv:
        srv.state.files["/final_stream"] = payload
        srv.state.unknown_size_paths.add("/final_stream")
        srv.state.redirects["/start"] = "/final_stream"

        db, repo = _setup_repo(tmp_path)
        engine = DownloadEngine(repo, _engine_settings(tmp_path))
        dest = tmp_path / "out" / "stream.bin"
        dl = repo.create(
            DownloadEntity(
                id=None,
                url=f"{srv.base_url}/start",
                filename="stream.bin",
                save_path=str(dest),
            )
        )
        assert dl.id is not None
        assert engine.execute_download(dl.id) == DownloadStatus.COMPLETED
        assert dest.read_bytes() == payload
        saved = repo.get(dl.id)
        assert saved is not None and saved.file_size == len(payload)
        db.close()


def test_transient_retry_and_404_permanent_failure(tmp_path: Path) -> None:
    payload = b"hello-retry-" * 1000
    with LocalTestServer() as srv:
        srv.state.files["/flaky.bin"] = payload
        srv.state.fail_first_n_gets["/flaky.bin"] = 2

        db, repo = _setup_repo(tmp_path)
        engine = DownloadEngine(repo, _engine_settings(tmp_path, max_segments=1))
        dest = tmp_path / "out" / "flaky.bin"
        dl = repo.create(
            DownloadEntity(
                id=None,
                url=f"{srv.base_url}/flaky.bin",
                filename="flaky.bin",
                save_path=str(dest),
            )
        )
        assert dl.id is not None
        assert engine.execute_download(dl.id) == DownloadStatus.COMPLETED
        assert dest.read_bytes() == payload

        missing = repo.create(
            DownloadEntity(
                id=None,
                url=f"{srv.base_url}/does_not_exist.bin",
                filename="missing.bin",
                save_path=str(tmp_path / "out" / "missing.bin"),
            )
        )
        assert missing.id is not None
        assert engine.execute_download(missing.id) == DownloadStatus.FAILED
        db.close()


def test_pause_resume_and_etag_change_protection(tmp_path: Path) -> None:
    payload_v1 = os.urandom(1024 * 1024)
    payload_v2 = os.urandom(1024 * 1024)

    with LocalTestServer() as srv:
        srv.state.files["/pausable.bin"] = payload_v1
        srv.state.etags["/pausable.bin"] = '"v1"'
        srv.state.throttle_delay_per_chunk = 0.06

        db, repo = _setup_repo(tmp_path)
        paused_targets: set[int] = set()
        mgr_holder: list[DownloadManager] = []

        def on_prog(snap: ProgressSnapshot) -> None:
            if (
                snap.status == DownloadStatus.DOWNLOADING
                and snap.downloaded_size > 0
                and snap.download_id not in paused_targets
                and mgr_holder
            ):
                paused_targets.add(snap.download_id)
                mgr_holder[0].pause_download(snap.download_id)

        mgr = DownloadManager(
            repo,
            _engine_settings(tmp_path, max_segments=2, min_seg=256 * 1024),
            max_concurrent_downloads=2,
            on_progress=on_prog,
        )
        mgr_holder.append(mgr)

        dest = tmp_path / "out" / "pausable.bin"
        dl = repo.create(
            DownloadEntity(
                id=None,
                url=f"{srv.base_url}/pausable.bin",
                filename="pausable.bin",
                save_path=str(dest),
            )
        )
        assert dl.id is not None

        mgr.start_download(dl.id)
        status = mgr.wait_for_download(dl.id, timeout=10.0)

        assert dl.id in paused_targets
        assert status == DownloadStatus.PAUSED
        mid = repo.get(dl.id)
        assert mid is not None and 0 < mid.downloaded_size < len(payload_v1)

        # Resume cleanly with unchanged ETag
        srv.state.throttle_delay_per_chunk = 0.0
        assert mgr.resume_download(dl.id) is True
        resumed_status = mgr.wait_for_download(dl.id, timeout=10.0)
        assert resumed_status == DownloadStatus.COMPLETED
        assert dest.read_bytes() == payload_v1

        # Now test ETag change guard on a paused download
        srv.state.files["/mutating.bin"] = payload_v1
        srv.state.etags["/mutating.bin"] = '"v1"'
        srv.state.throttle_delay_per_chunk = 0.06
        dl2 = repo.create(
            DownloadEntity(
                id=None,
                url=f"{srv.base_url}/mutating.bin",
                filename="mutating.bin",
                save_path=str(tmp_path / "out" / "mutating.bin"),
            )
        )
        assert dl2.id is not None

        mgr.start_download(dl2.id)
        assert mgr.wait_for_download(dl2.id, timeout=10.0) == DownloadStatus.PAUSED

        # Mutate remote ETag & payload -> resume MUST fail safely instead of corrupting file
        srv.state.files["/mutating.bin"] = payload_v2
        srv.state.etags["/mutating.bin"] = '"v2"'
        srv.state.throttle_delay_per_chunk = 0.0
        mgr.resume_download(dl2.id)
        assert mgr.wait_for_download(dl2.id, timeout=10.0) == DownloadStatus.FAILED
        failed_rec = repo.get(dl2.id)
        assert failed_rec is not None and "ETag changed" in (failed_rec.error_message or "")

        # Redownload restarts cleanly with v2
        mgr.redownload(dl2.id)
        assert mgr.wait_for_download(dl2.id, timeout=10.0) == DownloadStatus.COMPLETED
        assert (tmp_path / "out" / "mutating.bin").read_bytes() == payload_v2

        mgr.shutdown()
        db.close()


def test_crash_recovery_on_startup(tmp_path: Path) -> None:
    payload = b"recover-me-" * 2000
    with LocalTestServer() as srv:
        srv.state.files["/recover.bin"] = payload
        db, repo = _setup_repo(tmp_path)
        dl = repo.create(
            DownloadEntity(
                id=None,
                url=f"{srv.base_url}/recover.bin",
                filename="recover.bin",
                save_path=str(tmp_path / "out" / "recover.bin"),
                status=DownloadStatus.DOWNLOADING,
            )
        )
        assert dl.id is not None

        mgr = DownloadManager(repo, _engine_settings(tmp_path))
        recovered = mgr.recover_interrupted_downloads(auto_resume=True)
        assert dl.id in recovered
        assert mgr.wait_for_download(dl.id, timeout=10.0) == DownloadStatus.COMPLETED
        assert (tmp_path / "out" / "recover.bin").read_bytes() == payload
        mgr.shutdown()
        db.close()
