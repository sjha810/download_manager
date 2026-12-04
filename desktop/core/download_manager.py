"""Concurrent download coordinator, pause/resume-all, and startup recovery."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from core.download_engine import DownloadEngine, EngineSettings, ProgressCallback
from domain.entities import DownloadEntity, ProgressSnapshot
from domain.enums import DownloadStatus
from domain.state_machine import ACTIVE_STATUSES, can_pause, can_resume, validate_transition
from infrastructure.database.repositories import DownloadRepository
from modules.bandwidth_control.limiter import BandwidthLimiter

logger = logging.getLogger(__name__)


class DownloadManager:
    """Coordinates concurrent DownloadEngine tasks and lifecycle recovery."""

    def __init__(
        self,
        repo: DownloadRepository,
        engine_settings: EngineSettings,
        *,
        max_concurrent_downloads: int = 3,
        global_bandwidth_kbps: int = 0,
        on_progress: ProgressCallback | None = None,
    ) -> None:
        self._repo = repo
        self._max_concurrent = max(1, max_concurrent_downloads)
        self._global_limiter = BandwidthLimiter(global_bandwidth_kbps)
        self._engine = DownloadEngine(
            repo,
            engine_settings,
            global_limiter=self._global_limiter,
            on_progress=self._handle_progress,
        )
        self._on_progress = on_progress
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(
            max_workers=self._max_concurrent,
            thread_name_prefix="fluxdm-dl",
        )
        self._active_futures: dict[int, Future[DownloadStatus]] = {}
        self._extra_headers: dict[int, dict[str, str]] = {}
        self._shutting_down = False

    @property
    def engine(self) -> DownloadEngine:
        return self._engine

    def set_global_bandwidth_kbps(self, rate_kbps: int) -> None:
        self._global_limiter.set_rate_kbps(rate_kbps)

    def update_engine_settings(self, settings: EngineSettings, max_concurrent: int) -> None:
        self._engine.update_settings(settings)
        self._max_concurrent = max(1, max_concurrent)

    def recover_interrupted_downloads(self, *, auto_resume: bool = True) -> list[int]:
        """Recover downloads left in active states after an unclean shutdown/crash."""
        recovered_ids: list[int] = []
        all_items = self._repo.list_all(include_trashed=False)
        for dl in all_items:
            if dl.id is None:
                continue
            if dl.status in ACTIVE_STATUSES:
                target = DownloadStatus.QUEUED if auto_resume else DownloadStatus.PAUSED
                self._repo.update_fields(dl.id, status=target, speed=0.0)
                recovered_ids.append(dl.id)
                logger.info(
                    "Recovered interrupted download %s (%s -> %s)",
                    dl.id,
                    dl.status.value,
                    target.value,
                )
        if auto_resume:
            self.dispatch_queued()
        return recovered_ids

    def start_download(
        self,
        download_id: int,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> bool:
        """Submit a queued/paused/failed download if a concurrency slot is available."""
        with self._lock:
            if self._shutting_down:
                return False
            if download_id in self._active_futures:
                return False
            if len(self._active_futures) >= self._max_concurrent:
                return False

            dl = self._repo.get(download_id)
            if dl is None:
                return False
            if dl.status in (DownloadStatus.PAUSED, DownloadStatus.FAILED):
                validate_transition(dl.status, DownloadStatus.QUEUED)
                self._repo.update_fields(
                    download_id, status=DownloadStatus.QUEUED, error_message=None
                )

            if extra_headers:
                self._extra_headers[download_id] = dict(extra_headers)
            headers = self._extra_headers.get(download_id)

            fut = self._pool.submit(self._run_worker, download_id, headers)
            self._active_futures[download_id] = fut
            return True

    def dispatch_queued(self) -> list[int]:
        """Fill available worker slots with pending queued downloads."""
        started: list[int] = []
        queued = self._repo.list_all(status_filter=DownloadStatus.QUEUED)
        queued.sort(key=lambda d: (-d.priority, d.queue_position, d.id or 0))
        for dl in queued:
            if dl.id is None:
                continue
            with self._lock:
                if len(self._active_futures) >= self._max_concurrent:
                    break
            if self.start_download(dl.id):
                started.append(dl.id)
        return started

    def pause_download(self, download_id: int) -> bool:
        """Pause a running or queued download."""
        dl = self._repo.get(download_id)
        if dl is None or not can_pause(dl.status):
            return False
        if self._engine.pause(download_id):
            return True
        if dl.status in (DownloadStatus.QUEUED, DownloadStatus.SCHEDULED):
            self._repo.update_fields(download_id, status=DownloadStatus.PAUSED, speed=0.0)
            return True
        return False

    def resume_download(self, download_id: int) -> bool:
        """Resume a paused or failed download."""
        dl = self._repo.get(download_id)
        if dl is None or not can_resume(dl.status):
            return False
        validate_transition(dl.status, DownloadStatus.QUEUED)
        self._repo.update_fields(download_id, status=DownloadStatus.QUEUED, error_message=None)
        self.dispatch_queued()
        return True

    def redownload(self, download_id: int) -> bool:
        """Clear partial files and restart a download from byte 0."""
        dl = self._repo.get(download_id)
        if dl is None:
            return False
        if self._engine.is_running(download_id):
            self._engine.pause(download_id)
            self.wait_for_download(download_id, timeout=5.0)
        self.cleanup_temp_files(dl)
        self._repo.replace_segments(download_id, [])
        self._repo.update_fields(
            download_id,
            downloaded_size=0,
            progress=0.0,
            speed=0.0,
            retry_count=0,
            error_message=None,
            completed_at=None,
            status=DownloadStatus.QUEUED,
        )
        self.dispatch_queued()
        return True

    def pause_all(self) -> int:
        """Pause all active, queued, and scheduled downloads."""
        count = 0
        for dl in self._repo.list_all():
            if dl.id is not None and can_pause(dl.status) and self.pause_download(dl.id):
                count += 1
        return count

    def resume_all(self) -> int:
        """Queue all paused downloads and dispatch up to concurrency limit."""
        count = 0
        for dl in self._repo.list_all(status_filter=DownloadStatus.PAUSED):
            if dl.id is not None:
                self._repo.update_fields(dl.id, status=DownloadStatus.QUEUED, error_message=None)
                count += 1
        self.dispatch_queued()
        return count

    def active_count(self) -> int:
        with self._lock:
            return len(self._active_futures)

    def wait_for_download(
        self, download_id: int, timeout: float | None = None
    ) -> DownloadStatus | None:
        with self._lock:
            fut = self._active_futures.get(download_id)
        if fut is None:
            dl = self._repo.get(download_id)
            return dl.status if dl else None
        return fut.result(timeout=timeout)

    def cleanup_temp_files(self, dl: DownloadEntity) -> None:
        """Remove any temporary segment or single-stream part files for a download."""
        for seg in dl.segments:
            Path(seg.temporary_file).unlink(missing_ok=True)
        if dl.id is not None:
            single = self._engine._settings.temp_dir / f"dl_{dl.id}_single.part"
            single.unlink(missing_ok=True)

    def shutdown(self, *, wait: bool = True, timeout: float = 10.0) -> None:
        """Gracefully pause active workers and wait for clean thread exit."""
        with self._lock:
            self._shutting_down = True
            active_ids = list(self._active_futures.keys())
            futures = list(self._active_futures.values())

        for dl_id in active_ids:
            self._engine.pause(dl_id)

        if wait:
            for fut in futures:
                try:
                    fut.result(timeout=timeout)
                except Exception:
                    logger.exception("Error while waiting for download worker shutdown")
        self._pool.shutdown(wait=wait)

    def _run_worker(self, download_id: int, headers: dict[str, str] | None) -> DownloadStatus:
        try:
            return self._engine.execute_download(download_id, extra_headers=headers)
        finally:
            with self._lock:
                self._active_futures.pop(download_id, None)
            if not self._shutting_down:
                self.dispatch_queued()

    def _handle_progress(self, snapshot: ProgressSnapshot) -> None:
        if self._on_progress is not None:
            self._on_progress(snapshot)
