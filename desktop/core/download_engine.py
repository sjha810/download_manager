"""Independent HTTP/HTTPS download engine supporting single-stream and segmented transfers."""

from __future__ import annotations

import base64
import logging
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlparse

from config.constants import DEFAULT_DB_PROGRESS_FLUSH_INTERVAL_SEC, DEFAULT_STREAM_READ_CHUNK_BYTES
from core.retry_manager import RetryManager, RetryPolicy
from core.segment_manager import (
    UnsupportedRangeError,
    compute_segments,
    merge_segments,
    validate_range_response,
)
from domain.entities import DownloadEntity, DownloadSegmentEntity, ProbeResult, ProgressSnapshot
from domain.enums import DownloadStatus, SegmentStatus
from domain.exceptions import (
    DownloadError,
    PermanentDownloadError,
    ResourceChangedError,
    TransientDownloadError,
)
from domain.state_machine import validate_transition
from infrastructure.database.models import utc_now
from infrastructure.database.repositories import DownloadRepository
from infrastructure.ftp_client import download_ftp_file, probe_ftp_url
from infrastructure.http_client import (
    HttpClientConfig,
    build_httpx_client,
    classify_http_status,
    map_httpx_exception,
    open_redirected_stream,
    probe_download_url,
)
from infrastructure.security import (
    check_disk_space,
    filter_safe_headers,
    redact_url,
    validate_download_url,
)
from modules.bandwidth_control.limiter import BandwidthLimiter, SpeedTracker

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[ProgressSnapshot], None]


class EngineSettings:
    """Runtime settings consumed by DownloadEngine."""

    def __init__(
        self,
        *,
        temp_dir: Path,
        max_segments: int = 8,
        min_segment_size_bytes: int = 5 * 1024 * 1024,
        chunk_size_bytes: int = 1024 * 1024,
        max_retries: int = 5,
        retry_base_delay_seconds: float = 1.5,
        retry_max_delay_seconds: float = 60.0,
        max_download_size_bytes: int = 100 * 1024 * 1024 * 1024,
        http_config: HttpClientConfig | None = None,
        block_virus_links: bool = True,
        credential_provider: Callable[[str], tuple[str, str] | None] | None = None,
    ) -> None:
        self.temp_dir = temp_dir
        self.max_segments = max(1, max_segments)
        self.min_segment_size_bytes = max(1, min_segment_size_bytes)
        self.chunk_size_bytes = max(4096, chunk_size_bytes)
        self.retry_policy = RetryPolicy(
            max_retries=max_retries,
            base_delay_seconds=retry_base_delay_seconds,
            max_delay_seconds=retry_max_delay_seconds,
        )
        self.max_download_size_bytes = max_download_size_bytes
        self.http_config = http_config or HttpClientConfig()
        self.block_virus_links = block_virus_links
        self.credential_provider = credential_provider


class _WorkerControl:
    """Thread-safe pause/cancel coordination for a single active download."""

    def __init__(self, download_id: int) -> None:
        self.download_id = download_id
        self.stop_event = threading.Event()
        self.pause_requested = threading.Event()
        self.cancel_requested = threading.Event()

    def request_pause(self) -> None:
        self.pause_requested.set()
        self.stop_event.set()

    def request_cancel(self) -> None:
        self.cancel_requested.set()
        self.stop_event.set()


class DownloadEngine:
    """Executes individual HTTP/HTTPS downloads independent of UI frameworks."""

    def __init__(
        self,
        repo: DownloadRepository,
        settings: EngineSettings,
        *,
        global_limiter: BandwidthLimiter | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> None:
        self._repo = repo
        self._settings = settings
        self._global_limiter = global_limiter or BandwidthLimiter(0)
        self._on_progress = on_progress
        self._controls_lock = threading.Lock()
        self._controls: dict[int, _WorkerControl] = {}

    def update_settings(self, settings: EngineSettings) -> None:
        self._settings = settings

    def pause(self, download_id: int) -> bool:
        """Signal an active download worker to pause cooperatively."""
        with self._controls_lock:
            ctrl = self._controls.get(download_id)
            if ctrl is not None:
                ctrl.request_pause()
                return True
        return False

    def cancel(self, download_id: int) -> bool:
        """Signal an active download worker to cancel cooperatively."""
        with self._controls_lock:
            ctrl = self._controls.get(download_id)
            if ctrl is not None:
                ctrl.request_cancel()
                return True
        return False

    def is_running(self, download_id: int) -> bool:
        with self._controls_lock:
            return download_id in self._controls

    def execute_download(
        self,
        download_id: int,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> DownloadStatus:
        """Run a download to completion, pause, or failure with full persistence."""
        ctrl = _WorkerControl(download_id)
        with self._controls_lock:
            if download_id in self._controls:
                raise DownloadError(f"Download {download_id} is already running.")
            self._controls[download_id] = ctrl

        retry_mgr = RetryManager(self._settings.retry_policy)
        tracker = SpeedTracker()

        try:
            dl = self._repo.get(download_id)
            if dl is None:
                raise DownloadError(f"Download {download_id} not found.")

            safe_headers = filter_safe_headers(extra_headers)
            if dl.referer and "Referer" not in safe_headers and "referer" not in safe_headers:
                safe_headers["Referer"] = dl.referer
            if (
                urlparse(dl.url).scheme.lower() in {"http", "https"}
                and self._settings.credential_provider is not None
                and "Authorization" not in safe_headers
            ):
                creds = self._settings.credential_provider(dl.url)
                if creds is not None:
                    token = base64.b64encode(f"{creds[0]}:{creds[1]}".encode()).decode("ascii")
                    safe_headers["Authorization"] = f"Basic {token}"

            per_dl_limiter = BandwidthLimiter(dl.bandwidth_limit_kbps)
            attempt = dl.retry_count

            while True:
                if ctrl.stop_event.is_set():
                    return self._handle_stop(download_id, ctrl)

                try:
                    return self._run_attempt(
                        download_id,
                        ctrl=ctrl,
                        extra_headers=safe_headers,
                        per_dl_limiter=per_dl_limiter,
                        tracker=tracker,
                    )
                except Exception as exc:
                    if ctrl.stop_event.is_set():
                        return self._handle_stop(download_id, ctrl)

                    if retry_mgr.should_retry(attempt, exc):
                        attempt += 1
                        logger.warning(
                            "Download %s transient failure (attempt %s/%s): %s",
                            download_id,
                            attempt,
                            self._settings.retry_policy.max_retries,
                            exc,
                        )
                        self._transition(
                            download_id,
                            DownloadStatus.RETRYING,
                            retry_count=attempt,
                            error_message=str(exc),
                            speed=0.0,
                        )
                        self._emit_from_db(download_id, speed_bps=0.0, eta_seconds=None)
                        completed_wait = retry_mgr.wait_for_retry(attempt - 1, ctrl.stop_event)
                        if not completed_wait:
                            return self._handle_stop(download_id, ctrl)
                        continue

                    logger.error(
                        "Download %s failed permanently (%s): %s",
                        download_id,
                        redact_url(dl.url),
                        exc,
                    )
                    self._transition(
                        download_id,
                        DownloadStatus.FAILED,
                        error_message=str(exc),
                        speed=0.0,
                    )
                    self._emit_from_db(download_id, speed_bps=0.0, eta_seconds=None)
                    return DownloadStatus.FAILED
        finally:
            with self._controls_lock:
                self._controls.pop(download_id, None)

    def _run_attempt(
        self,
        download_id: int,
        *,
        ctrl: _WorkerControl,
        extra_headers: dict[str, str],
        per_dl_limiter: BandwidthLimiter,
        tracker: SpeedTracker,
    ) -> DownloadStatus:
        dl = self._repo.get(download_id)
        if dl is None:
            raise DownloadError(f"Download {download_id} disappeared.")

        validate_download_url(
            dl.url,
            allow_private_network=self._settings.http_config.allow_private_network,
            block_virus_links=self._settings.block_virus_links,
        )

        self._transition(download_id, DownloadStatus.PROBING, error_message=None, speed=0.0)
        self._emit_from_db(download_id, speed_bps=0.0, eta_seconds=None)

        scheme = urlparse(dl.url).scheme.lower()
        if scheme in {"ftp", "ftps"}:
            return self._run_ftp_attempt(
                download_id,
                dl=dl,
                ctrl=ctrl,
                per_dl_limiter=per_dl_limiter,
                tracker=tracker,
            )

        probe = probe_download_url(dl.url, self._settings.http_config, extra_headers=extra_headers)
        if (
            probe.content_length is not None
            and probe.content_length > self._settings.max_download_size_bytes
        ):
            raise PermanentDownloadError(
                f"File size ({probe.content_length} bytes) exceeds configured limit "
                f"({self._settings.max_download_size_bytes} bytes)."
            )

        target_path = Path(dl.save_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        if probe.content_length:
            remaining_needed = max(0, probe.content_length - dl.downloaded_size)
            check_disk_space(target_path.parent, remaining_needed)
            check_disk_space(self._settings.temp_dir, remaining_needed)

        is_resuming = bool(dl.segments) or (
            dl.downloaded_size > 0 and Path(self._single_part_path(download_id)).exists()
        )
        if is_resuming:
            self._verify_resource_unchanged(dl, probe)

        file_size = probe.content_length if probe.content_length is not None else 0
        supports_ranges = bool(probe.accept_ranges and file_size > 0)

        self._repo.update_fields(
            download_id,
            file_size=file_size,
            etag=probe.etag or dl.etag,
            last_modified=probe.last_modified or dl.last_modified,
            supports_ranges=supports_ranges,
            supports_resume=supports_ranges,
            mime_type=probe.content_type or dl.mime_type,
        )

        self._transition(download_id, DownloadStatus.DOWNLOADING)
        tracker.reset()

        use_segmented = (
            supports_ranges
            and self._settings.max_segments > 1
            and file_size >= self._settings.min_segment_size_bytes
        )

        if use_segmented:
            try:
                return self._download_segmented(
                    download_id,
                    probe=probe,
                    file_size=file_size,
                    target_path=target_path,
                    ctrl=ctrl,
                    extra_headers=extra_headers,
                    per_dl_limiter=per_dl_limiter,
                    tracker=tracker,
                )
            except UnsupportedRangeError:
                logger.info(
                    "Server rejected Range for download %s; falling back to single-stream.",
                    download_id,
                )
                self._repo.update_fields(download_id, supports_ranges=False, supports_resume=False)

        return self._download_single_stream(
            download_id,
            probe=probe,
            file_size=file_size,
            supports_resume=supports_ranges,
            target_path=target_path,
            ctrl=ctrl,
            extra_headers=extra_headers,
            per_dl_limiter=per_dl_limiter,
            tracker=tracker,
        )

    def _run_ftp_attempt(
        self,
        download_id: int,
        *,
        dl: DownloadEntity,
        ctrl: _WorkerControl,
        per_dl_limiter: BandwidthLimiter,
        tracker: SpeedTracker,
    ) -> DownloadStatus:
        creds = (
            self._settings.credential_provider(dl.url)
            if self._settings.credential_provider is not None
            else None
        )
        cfg = self._settings.http_config
        probe = probe_ftp_url(
            dl.url, timeout=cfg.read_timeout, verify_ssl=cfg.verify_ssl, credentials=creds
        )
        if (
            probe.content_length is not None
            and probe.content_length > self._settings.max_download_size_bytes
        ):
            raise PermanentDownloadError(
                f"File size ({probe.content_length} bytes) exceeds configured limit."
            )
        target_path = Path(dl.save_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        file_size = probe.content_length if probe.content_length is not None else 0
        if file_size > 0:
            rem = max(0, file_size - dl.downloaded_size)
            check_disk_space(target_path.parent, rem)
            check_disk_space(self._settings.temp_dir, rem)

        self._repo.update_fields(
            download_id,
            file_size=file_size,
            supports_ranges=True,
            supports_resume=True,
            mime_type=probe.content_type or dl.mime_type,
        )
        self._transition(download_id, DownloadStatus.DOWNLOADING)
        tracker.reset()
        part_path = self._single_part_path(download_id)

        def _on_ftp_progress(downloaded: int, speed_bps: float) -> None:
            pct = min(100.0, (downloaded / file_size) * 100.0) if file_size > 0 else 0.0
            self._repo.update_fields(
                download_id, downloaded_size=downloaded, progress=pct, speed=speed_bps
            )
            self._emit_snapshot(
                ProgressSnapshot(
                    download_id=download_id,
                    status=DownloadStatus.DOWNLOADING,
                    downloaded_size=downloaded,
                    file_size=file_size,
                    progress=pct,
                    speed_bps=speed_bps,
                    eta_seconds=(
                        max(0.0, (file_size - downloaded) / speed_bps)
                        if file_size > 0 and speed_bps > 0
                        else None
                    ),
                    active_segments=1,
                )
            )

        downloaded = download_ftp_file(
            dl.url,
            part_path,
            timeout=cfg.read_timeout,
            verify_ssl=cfg.verify_ssl,
            credentials=creds,
            stop_event=ctrl.stop_event,
            global_limiter=self._global_limiter,
            per_dl_limiter=per_dl_limiter,
            tracker=tracker,
            on_bytes=_on_ftp_progress,
        )
        if ctrl.stop_event.is_set():
            return self._handle_stop(download_id, ctrl)

        final_size = file_size if file_size > 0 else downloaded
        os.replace(part_path, target_path)
        self._transition(
            download_id,
            DownloadStatus.COMPLETED,
            file_size=final_size,
            downloaded_size=final_size,
            progress=100.0,
            speed=0.0,
            completed_at=utc_now(),
            error_message=None,
        )
        self._emit_from_db(download_id, speed_bps=0.0, eta_seconds=0.0)
        return DownloadStatus.COMPLETED

    def _verify_resource_unchanged(self, dl: DownloadEntity, probe: ProbeResult) -> None:
        """Prevent file corruption on resume if the remote resource has changed."""
        if dl.etag and probe.etag and dl.etag != probe.etag:
            raise ResourceChangedError(
                "Remote file ETag changed since pause; cannot safely resume existing partial data."
            )
        if dl.last_modified and probe.last_modified and dl.last_modified != probe.last_modified:
            raise ResourceChangedError(
                "Remote file Last-Modified changed since pause; cannot safely resume."
            )
        if (
            dl.file_size > 0
            and probe.content_length is not None
            and dl.file_size != probe.content_length
        ):
            raise ResourceChangedError(
                "Remote file size changed since pause; cannot safely resume."
            )

    def _download_segmented(
        self,
        download_id: int,
        *,
        probe: ProbeResult,
        file_size: int,
        target_path: Path,
        ctrl: _WorkerControl,
        extra_headers: dict[str, str],
        per_dl_limiter: BandwidthLimiter,
        tracker: SpeedTracker,
    ) -> DownloadStatus:
        dl = self._repo.get(download_id)
        if dl is None:
            raise DownloadError(f"Download {download_id} not found.")

        segments = dl.segments
        if not segments or sum(s.total_bytes for s in segments) != file_size:
            segments = compute_segments(
                download_id,
                file_size,
                max_segments=self._settings.max_segments,
                min_segment_size=self._settings.min_segment_size_bytes,
                temp_dir=self._settings.temp_dir,
            )
            segments = self._repo.replace_segments(download_id, segments)

        # Synchronize segment byte counts with actual part files on disk
        progress_lock = threading.Lock()
        segment_bytes: dict[int, int] = {}
        for seg in segments:
            part_path = Path(seg.temporary_file)
            on_disk = part_path.stat().st_size if part_path.exists() else 0
            if on_disk > seg.total_bytes:
                # Truncate corrupted overshoot to clean start
                part_path.unlink(missing_ok=True)
                on_disk = 0
            seg.downloaded_bytes = on_disk
            if on_disk == seg.total_bytes:
                seg.status = SegmentStatus.COMPLETED
            else:
                seg.status = SegmentStatus.PENDING
            self._repo.update_segment(
                download_id,
                seg.segment_index,
                downloaded_bytes=on_disk,
                status=seg.status,
            )
            segment_bytes[seg.segment_index] = on_disk

        pending_segments = [s for s in segments if s.downloaded_bytes < s.total_bytes]
        total_dl = sum(segment_bytes.values())
        last_db_flush = time.monotonic()
        last_ui_emit = 0.0

        def report_chunk(seg_idx: int, new_seg_bytes: int, delta: int) -> None:
            nonlocal last_db_flush, last_ui_emit, total_dl
            tracker.record(delta)
            with progress_lock:
                segment_bytes[seg_idx] = new_seg_bytes
                total_dl += delta
                now = time.monotonic()
                db_due = (now - last_db_flush) >= DEFAULT_DB_PROGRESS_FLUSH_INTERVAL_SEC
                ui_due = (now - last_ui_emit) >= 0.1 or total_dl >= file_size
                if db_due:
                    last_db_flush = now
                    pct = min(100.0, (total_dl / file_size) * 100.0) if file_size > 0 else 0.0
                    speed, eta = tracker.get_speed_and_eta(total_dl, file_size)
                    self._repo.update_fields(
                        download_id,
                        downloaded_size=total_dl,
                        progress=pct,
                        speed=speed,
                    )
                    self._repo.update_segment(
                        download_id, seg_idx, downloaded_bytes=new_seg_bytes
                    )
                if ui_due:
                    last_ui_emit = now
                    pct = min(100.0, (total_dl / file_size) * 100.0) if file_size > 0 else 0.0
                    speed, eta = tracker.get_speed_and_eta(total_dl, file_size)
                    self._emit_snapshot(
                        ProgressSnapshot(
                            download_id=download_id,
                            status=DownloadStatus.DOWNLOADING,
                            downloaded_size=total_dl,
                            file_size=file_size,
                            progress=pct,
                            speed_bps=speed,
                            eta_seconds=eta,
                            active_segments=len(pending_segments),
                        )
                    )

        def run_segment(seg: DownloadSegmentEntity) -> None:
            self._download_single_segment(
                download_id=download_id,
                url=probe.final_url,
                seg=seg,
                file_size=file_size,
                ctrl=ctrl,
                extra_headers=extra_headers,
                per_dl_limiter=per_dl_limiter,
                on_bytes=report_chunk,
            )

        if pending_segments:
            workers = min(len(pending_segments), self._settings.max_segments)
            with ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix=f"dl{download_id}-seg"
            ) as pool:
                futures = [pool.submit(run_segment, seg) for seg in pending_segments]
                first_exc: Exception | None = None
                for fut in as_completed(futures):
                    try:
                        fut.result()
                    except Exception as exc:
                        if first_exc is None:
                            first_exc = exc
                        if isinstance(exc, UnsupportedRangeError) or not ctrl.stop_event.is_set():
                            ctrl.stop_event.set()
                if (
                    first_exc is not None
                    and not ctrl.pause_requested.is_set()
                    and not ctrl.cancel_requested.is_set()
                ):
                    # Flush current downloaded size before raising for retry/fallback
                    total_dl = sum(segment_bytes.values())
                    pct = min(100.0, (total_dl / file_size) * 100.0) if file_size > 0 else 0.0
                    self._repo.update_fields(
                        download_id, downloaded_size=total_dl, progress=pct, speed=0.0
                    )
                    raise first_exc

        if ctrl.pause_requested.is_set() or ctrl.cancel_requested.is_set():
            total_dl = sum(segment_bytes.values())
            pct = min(100.0, (total_dl / file_size) * 100.0) if file_size > 0 else 0.0
            self._repo.update_fields(download_id, downloaded_size=total_dl, progress=pct, speed=0.0)
            return self._handle_stop(download_id, ctrl)

        # All segments complete -> merge atomically
        self._transition(
            download_id,
            DownloadStatus.MERGING,
            downloaded_size=file_size,
            progress=100.0,
            speed=0.0,
        )
        self._emit_from_db(download_id, speed_bps=0.0, eta_seconds=0.0)

        merge_segments(
            segments,
            target_path,
            expected_size=file_size,
            chunk_size=self._settings.chunk_size_bytes,
        )
        self._transition(
            download_id,
            DownloadStatus.COMPLETED,
            downloaded_size=file_size,
            progress=100.0,
            speed=0.0,
            completed_at=utc_now(),
            error_message=None,
        )
        self._emit_from_db(download_id, speed_bps=0.0, eta_seconds=0.0)
        return DownloadStatus.COMPLETED

    def _download_single_segment(
        self,
        *,
        download_id: int,
        url: str,
        seg: DownloadSegmentEntity,
        file_size: int,
        ctrl: _WorkerControl,
        extra_headers: dict[str, str],
        per_dl_limiter: BandwidthLimiter,
        on_bytes: Callable[[int, int, int], None],
    ) -> None:
        if seg.downloaded_bytes >= seg.total_bytes:
            self._repo.update_segment(
                download_id,
                seg.segment_index,
                downloaded_bytes=seg.total_bytes,
                status=SegmentStatus.COMPLETED,
            )
            return

        self._repo.update_segment(
            download_id, seg.segment_index, status=SegmentStatus.DOWNLOADING
        )
        req_start = seg.next_byte
        req_end = seg.end_byte
        headers = dict(extra_headers)
        headers["Range"] = f"bytes={req_start}-{req_end}"

        part_path = Path(seg.temporary_file)
        part_path.parent.mkdir(parents=True, exist_ok=True)
        mode = "ab" if seg.downloaded_bytes > 0 and part_path.exists() else "wb"

        try:
            with (
                build_httpx_client(self._settings.http_config) as client,
                open_redirected_stream(
                    client,
                    url,
                    headers=headers,
                    allow_private_network=self._settings.http_config.allow_private_network,
                    max_redirects=self._settings.http_config.max_redirects,
                ) as resp,
            ):
                    validate_range_response(
                        status_code=resp.status_code,
                        content_range=resp.headers.get("content-range"),
                        expected_start=req_start,
                        expected_end=req_end,
                        expected_total=file_size,
                    )

                    written = seg.downloaded_bytes
                    expected_total = seg.total_bytes

                    with part_path.open(mode) as fh:
                        for chunk in resp.iter_bytes(chunk_size=DEFAULT_STREAM_READ_CHUNK_BYTES):
                            if ctrl.stop_event.is_set():
                                break
                            if not chunk:
                                continue
                            remaining = expected_total - written
                            if remaining <= 0:
                                break
                            if len(chunk) > remaining:
                                chunk = chunk[:remaining]

                            if not per_dl_limiter.acquire(len(chunk), ctrl.stop_event):
                                break
                            if not self._global_limiter.acquire(len(chunk), ctrl.stop_event):
                                break

                            fh.write(chunk)
                            written += len(chunk)
                            seg.downloaded_bytes = written
                            on_bytes(seg.segment_index, written, len(chunk))
                            if written >= expected_total:
                                break
                        fh.flush()

            if ctrl.stop_event.is_set() and seg.downloaded_bytes < seg.total_bytes:
                self._repo.update_segment(
                    download_id,
                    seg.segment_index,
                    downloaded_bytes=seg.downloaded_bytes,
                    status=SegmentStatus.PAUSED,
                )
                return

            if seg.downloaded_bytes != seg.total_bytes:
                raise TransientDownloadError(
                    f"Segment {seg.segment_index} ended early "
                    f"({seg.downloaded_bytes}/{seg.total_bytes} bytes)."
                )

            self._repo.update_segment(
                download_id,
                seg.segment_index,
                downloaded_bytes=seg.total_bytes,
                status=SegmentStatus.COMPLETED,
            )
        except Exception as exc:
            self._repo.update_segment(
                download_id,
                seg.segment_index,
                downloaded_bytes=seg.downloaded_bytes,
                status=(SegmentStatus.PAUSED if ctrl.stop_event.is_set() else SegmentStatus.FAILED),
            )
            if isinstance(exc, UnsupportedRangeError):
                raise
            raise map_httpx_exception(exc) from exc

    def _single_part_path(self, download_id: int) -> Path:
        return self._settings.temp_dir / f"dl_{download_id}_single.part"

    def _download_single_stream(
        self,
        download_id: int,
        *,
        probe: ProbeResult,
        file_size: int,
        supports_resume: bool,
        target_path: Path,
        ctrl: _WorkerControl,
        extra_headers: dict[str, str],
        per_dl_limiter: BandwidthLimiter,
        tracker: SpeedTracker,
    ) -> DownloadStatus:
        part_path = self._single_part_path(download_id)
        part_path.parent.mkdir(parents=True, exist_ok=True)

        # Clean up any segment metadata when running in single-stream mode
        self._repo.replace_segments(download_id, [])

        existing_bytes = part_path.stat().st_size if part_path.exists() else 0
        if not supports_resume or (file_size > 0 and existing_bytes > file_size):
            existing_bytes = 0
            part_path.unlink(missing_ok=True)

        headers = dict(extra_headers)
        if supports_resume and existing_bytes > 0:
            headers["Range"] = f"bytes={existing_bytes}-"

        try:
            with (
                build_httpx_client(self._settings.http_config) as client,
                open_redirected_stream(
                    client,
                    probe.final_url,
                    headers=headers,
                    allow_private_network=self._settings.http_config.allow_private_network,
                    max_redirects=self._settings.http_config.max_redirects,
                ) as resp,
            ):
                    if existing_bytes > 0 and resp.status_code == 200:
                        # Server ignored Range; restart safely from byte 0
                        existing_bytes = 0
                        part_path.unlink(missing_ok=True)
                    elif existing_bytes > 0 and resp.status_code == 206:
                        validate_range_response(
                            status_code=resp.status_code,
                            content_range=resp.headers.get("content-range"),
                            expected_start=existing_bytes,
                            expected_end=None,
                            expected_total=file_size if file_size > 0 else None,
                        )
                    else:
                        err = classify_http_status(resp.status_code)
                        if err is not None:
                            raise err

                    mode = "ab" if existing_bytes > 0 else "wb"
                    downloaded = existing_bytes
                    last_flush = time.monotonic()

                    last_ui_emit = 0.0
                    with part_path.open(mode) as fh:
                        for chunk in resp.iter_bytes(chunk_size=DEFAULT_STREAM_READ_CHUNK_BYTES):
                            if ctrl.stop_event.is_set():
                                break
                            if not chunk:
                                continue
                            if not per_dl_limiter.acquire(len(chunk), ctrl.stop_event):
                                break
                            if not self._global_limiter.acquire(len(chunk), ctrl.stop_event):
                                break

                            fh.write(chunk)
                            downloaded += len(chunk)
                            if downloaded > self._settings.max_download_size_bytes:
                                raise PermanentDownloadError(
                                    "Stream exceeded maximum allowed download size."
                                )

                            tracker.record(len(chunk))
                            now = time.monotonic()
                            db_due = (now - last_flush) >= DEFAULT_DB_PROGRESS_FLUSH_INTERVAL_SEC
                            ui_due = (now - last_ui_emit) >= 0.1 or (
                                file_size > 0 and downloaded >= file_size
                            )
                            if db_due or ui_due:
                                speed, eta = tracker.get_speed_and_eta(downloaded, file_size)
                                pct = (
                                    min(100.0, (downloaded / file_size) * 100.0)
                                    if file_size > 0
                                    else 0.0
                                )
                                if db_due:
                                    last_flush = now
                                    self._repo.update_fields(
                                        download_id,
                                        downloaded_size=downloaded,
                                        progress=pct,
                                        speed=speed,
                                    )
                                if ui_due:
                                    last_ui_emit = now
                                    self._emit_snapshot(
                                        ProgressSnapshot(
                                            download_id=download_id,
                                            status=DownloadStatus.DOWNLOADING,
                                            downloaded_size=downloaded,
                                            file_size=file_size,
                                            progress=pct,
                                            speed_bps=speed,
                                            eta_seconds=eta,
                                            active_segments=1,
                                        )
                                    )
                        fh.flush()
                        os.fsync(fh.fileno())

            pct = min(100.0, (downloaded / file_size) * 100.0) if file_size > 0 else 100.0
            if ctrl.stop_event.is_set():
                self._repo.update_fields(
                    download_id,
                    downloaded_size=downloaded,
                    progress=pct if file_size > 0 else 0.0,
                    speed=0.0,
                )
                return self._handle_stop(download_id, ctrl)

            if file_size > 0 and downloaded != file_size:
                raise TransientDownloadError(
                    f"Incomplete transfer: received {downloaded} of {file_size} bytes."
                )

            final_size = file_size if file_size > 0 else downloaded
            os.replace(part_path, target_path)
            self._transition(
                download_id,
                DownloadStatus.COMPLETED,
                file_size=final_size,
                downloaded_size=final_size,
                progress=100.0,
                speed=0.0,
                completed_at=utc_now(),
                error_message=None,
            )
            self._emit_from_db(download_id, speed_bps=0.0, eta_seconds=0.0)
            return DownloadStatus.COMPLETED
        except Exception as exc:
            raise map_httpx_exception(exc) from exc

    def _handle_stop(self, download_id: int, ctrl: _WorkerControl) -> DownloadStatus:
        if ctrl.cancel_requested.is_set():
            self._transition(download_id, DownloadStatus.TRASHED, speed=0.0)
            self._emit_from_db(download_id, speed_bps=0.0, eta_seconds=None)
            return DownloadStatus.TRASHED
        self._transition(download_id, DownloadStatus.PAUSED, speed=0.0)
        self._emit_from_db(download_id, speed_bps=0.0, eta_seconds=None)
        return DownloadStatus.PAUSED

    def _transition(self, download_id: int, target: DownloadStatus, **fields: object) -> None:
        dl = self._repo.get(download_id)
        if dl is not None:
            validate_transition(dl.status, target)
        self._repo.update_fields(download_id, status=target, **fields)

    def _emit_from_db(
        self, download_id: int, *, speed_bps: float, eta_seconds: float | None
    ) -> None:
        dl = self._repo.get(download_id)
        if dl is None:
            return
        self._emit_snapshot(
            ProgressSnapshot(
                download_id=download_id,
                status=dl.status,
                downloaded_size=dl.downloaded_size,
                file_size=dl.file_size,
                progress=dl.progress,
                speed_bps=speed_bps,
                eta_seconds=eta_seconds,
                error_message=dl.error_message,
            )
        )

    def _emit_snapshot(self, snapshot: ProgressSnapshot) -> None:
        if self._on_progress is not None:
            try:
                self._on_progress(snapshot)
            except Exception:
                logger.exception("Progress callback failed for download %s", snapshot.download_id)
