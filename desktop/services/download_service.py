"""Application facade orchestrating downloads, queues, scheduler, categories, and media."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import platform
import queue
import re
import shutil
import subprocess
import threading
import zipfile
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import unquote_to_bytes, urljoin, urlparse

from core.download_engine import EngineSettings
from core.download_manager import DownloadManager
from core.flight_recorder import FlightRecorder, FlightReport
from core.queue_manager import QueueManager
from core.scheduler import SchedulerService
from domain.entities import (
    CategoryEntity,
    DownloadEntity,
    ProgressSnapshot,
    QueueEntity,
    ScheduleEntity,
)
from domain.enums import DownloadStatus, DuplicateAction, RecurrenceType
from domain.exceptions import DownloadError, UnsafeUrlError, ValidationError
from infrastructure.database.models import utc_now
from infrastructure.database.repositories import (
    CategoryRepository,
    DownloadRepository,
    QueueRepository,
    ScheduleRepository,
    SettingsRepository,
)
from infrastructure.database.session import DatabaseManager
from infrastructure.ftp_client import probe_ftp_url
from infrastructure.http_client import (
    HttpClientConfig,
    build_httpx_client,
    open_redirected_stream,
    probe_download_url,
)
from infrastructure.logging_setup import export_diagnostics
from infrastructure.notifications import NotificationService
from infrastructure.security import (
    derive_filename_from_url,
    resolve_duplicate_path,
    sanitize_filename,
    validate_destination_path,
    validate_download_url,
)
from modules.autopilot import AutoPilotEngine
from modules.categories.manager import CategoryManager
from modules.security_shield import (
    SiteLoginsManager,
    inspect_url_for_virus,
    scan_bytes_for_virus,
    scan_file_for_virus,
)
from modules.video_download.extractor import MediaInspectionResult, VideoDownloadModule
from modules.xray import (
    MirrorBenchmarkResult,
    RemoteZipEntry,
    RemoteZipReport,
    SidecarChecksumMatch,
    audit_file_bytes,
    benchmark_mirrors,
    fetch_head_bytes,
)
from modules.xray import (
    discover_sidecar_checksum as _discover_sidecar_checksum,
)
from modules.xray import (
    extract_remote_zip_entry as _extract_remote_zip_entry,
)
from modules.xray import (
    inspect_remote_zip as _inspect_remote_zip,
)
from services.settings_service import SettingsService

logger = logging.getLogger(__name__)
_EXTRACT_URL_RE = re.compile(r"(?:https?|ftps?)://[^\s<>\"']+", flags=re.IGNORECASE)


@dataclass(slots=True)
class UiEvent:
    """Thread-safe event delivered to Presentation Layer via queue."""

    kind: str  # progress | status | notification | refresh
    payload: Any


class DownloadService:
    """Central application service decoupling UI and IPC hosts from core engine internals."""

    def __init__(
        self,
        db: DatabaseManager,
        settings_service: SettingsService,
        *,
        notifications: NotificationService | None = None,
    ) -> None:
        self._db = db
        self._settings = settings_service
        self._ui_events: queue.Queue[UiEvent] = queue.Queue(maxsize=400)

        self._dl_repo = DownloadRepository(db)
        self._cat_repo = CategoryRepository(db)
        self._queue_repo = QueueRepository(db)
        self._sched_repo = ScheduleRepository(db)

        cfg = self._settings.config
        self._categories = CategoryManager(self._cat_repo, Path(cfg.default_download_dir))
        self._categories.ensure_defaults()

        self._notifications = notifications or NotificationService()
        self._video_module = VideoDownloadModule(self._build_http_config())

        self._autopilot = AutoPilotEngine(SettingsRepository(db))
        self._site_logins = SiteLoginsManager(SettingsRepository(db))
        self._flight_recorder = FlightRecorder()
        self._lock = threading.Lock()

        self._dl_mgr = DownloadManager(
            self._dl_repo,
            self._build_engine_settings(),
            max_concurrent_downloads=cfg.max_concurrent_downloads,
            global_bandwidth_kbps=cfg.global_bandwidth_limit_kbps,
            on_progress=self._on_engine_progress,
        )
        self._queue_mgr = QueueManager(self._queue_repo, self._dl_repo, self._dl_mgr)
        self._default_queue = self._queue_mgr.ensure_default_queue(cfg.max_concurrent_downloads)
        self._scheduler = SchedulerService(
            self._sched_repo,
            self._dl_repo,
            self._dl_mgr,
            pause_on_battery=cfg.pause_on_battery,
            min_battery_percent=cfg.min_battery_percent,
        )
        self._notified_terminal: set[tuple[int, str]] = set()
        self._expected_checksums: dict[int, str] = {}
        self._auto_extract_ids: set[int] = set()
        self._post_pipeline_events: dict[int, threading.Event] = {}
        self._popped_download_ids: set[int] = set()

    def mark_popup_shown(self, download_id: int) -> None:
        with self._lock:
            self._popped_download_ids.add(download_id)

    @property
    def download_manager(self) -> DownloadManager:
        return self._dl_mgr

    @property
    def queue_manager(self) -> QueueManager:
        return self._queue_mgr

    @property
    def category_manager(self) -> CategoryManager:
        return self._categories

    @property
    def scheduler(self) -> SchedulerService:
        return self._scheduler

    @property
    def video_module(self) -> VideoDownloadModule:
        return self._video_module

    @property
    def autopilot(self) -> AutoPilotEngine:
        return self._autopilot

    @property
    def site_logins(self) -> SiteLoginsManager:
        return self._site_logins

    @property
    def flight_recorder(self) -> FlightRecorder:
        return self._flight_recorder

    @property
    def global_bandwidth_limit_kbps(self) -> int:
        return int(self._settings.config.global_bandwidth_limit_kbps)

    def start_background_services(self) -> None:
        cfg = self._settings.config
        self._dl_mgr.recover_interrupted_downloads(auto_resume=cfg.auto_resume_on_startup)
        self._scheduler.start()
        self._dl_repo.purge_old_history(cfg.history_retention_days)

    def _wait_post_pipeline(
        self, download_id: int | None = None, timeout: float = 15.0
    ) -> None:
        with self._lock:
            events = (
                [self._post_pipeline_events[download_id]]
                if download_id is not None and download_id in self._post_pipeline_events
                else ([] if download_id is not None else list(self._post_pipeline_events.values()))
            )
        for ev in events:
            ev.wait(timeout=timeout)

    def stop_background_services(self) -> None:
        self._scheduler.stop()
        self._dl_mgr.shutdown(wait=True, timeout=10.0)
        self._wait_post_pipeline(timeout=15.0)

    def apply_updated_settings(self) -> None:
        cfg = self._settings.config
        self._categories.set_base_dir(Path(cfg.default_download_dir))
        self._dl_mgr.set_global_bandwidth_kbps(cfg.global_bandwidth_limit_kbps)
        self._dl_mgr.update_engine_settings(
            self._build_engine_settings(), cfg.max_concurrent_downloads
        )
        self._scheduler.configure_power_policy(
            pause_on_battery=cfg.pause_on_battery,
            min_battery_percent=cfg.min_battery_percent,
        )
        self._video_module.update_http_config(self._build_http_config())

    def pop_ui_events(self, max_items: int = 200) -> list[UiEvent]:
        events: list[UiEvent] = []
        for _ in range(max_items):
            try:
                events.append(self._ui_events.get_nowait())
            except queue.Empty:
                break
        return events

    def add_download(
        self,
        url: str,
        *,
        filename: str | None = None,
        destination_dir: Path | None = None,
        category_name: str | None = None,
        queue_name: str | None = None,
        referer: str | None = None,
        mime_type: str | None = None,
        bandwidth_limit_kbps: int = 0,
        priority: int = 0,
        start_immediately: bool = True,
        is_video: bool = False,
        extra_headers: dict[str, str] | None = None,
        duplicate_action: DuplicateAction | None = None,
    ) -> DownloadEntity:
        cfg = self._settings.config
        validated_url = validate_download_url(
            url,
            allow_private_network=cfg.allow_private_network_urls,
            block_virus_links=cfg.block_virus_links,
        )
        scheme = urlparse(validated_url).scheme.lower()
        data_bytes: bytes | None = None
        if scheme == "data":
            raw_hdr, raw_body = validated_url[5:].split(",", 1)
            data_mime = raw_hdr.split(";", 1)[0].strip().lower() or "application/octet-stream"
            mime_type = mime_type or data_mime
            if ";base64" in raw_hdr.lower():
                data_bytes = base64.b64decode(raw_body, validate=True)
            else:
                data_bytes = unquote_to_bytes(raw_body)
            ext_guess = ".txt" if "text/" in data_mime else ".bin"
            clean_name = sanitize_filename(filename or f"data_payload{ext_guess}")
        else:
            clean_name = sanitize_filename(
                filename or derive_filename_from_url(validated_url),
                fallback="download.bin",
            )
        category = self._categories.detect_category(
            clean_name, mime_type, preferred_name=category_name
        )

        if destination_dir is not None:
            dest_dir = destination_dir
        elif cfg.categorize_into_subfolders:
            dest_dir = Path(category.destination_path)
        else:
            dest_dir = Path(cfg.default_download_dir)

        dest_dir.mkdir(parents=True, exist_ok=True)
        target_path = validate_destination_path(dest_dir, clean_name)

        dup_key = (
            cfg.duplicate_action
            if cfg.duplicate_action in {"rename", "overwrite", "skip"}
            else "rename"
        )
        policy = duplicate_action or DuplicateAction(dup_key)
        resolved_path = resolve_duplicate_path(target_path, policy)
        if resolved_path is None:
            raise ValidationError(
                f"File already exists and duplicate policy is 'skip': {target_path}"
            )

        ap_eval = self._autopilot.evaluate(url=validated_url, filename=resolved_path.name)
        eff_queue = queue_name or ap_eval.target_queue
        eff_priority = priority + ap_eval.priority_boost
        eff_limit = (
            bandwidth_limit_kbps
            if bandwidth_limit_kbps > 0
            else (ap_eval.bandwidth_limit_kbps or 0)
        )
        eff_start = start_immediately and not ap_eval.pause_for_review

        target_queue: QueueEntity = (
            self._queue_repo.get_or_create(eff_queue, max_concurrent=cfg.max_concurrent_downloads)
            if eff_queue
            else self._default_queue
        )
        assert target_queue.id is not None

        existing_in_q = self._queue_repo.list_queue_downloads(target_queue.id)
        next_pos = max((d.queue_position for d in existing_in_q), default=-1) + 1

        if data_bytes is not None:
            if cfg.block_virus_links:
                scan = scan_bytes_for_virus(
                    data_bytes,
                    filename=resolved_path.name,
                    url=f"https://data-uri.local/{resolved_path.name}",
                    content_type=mime_type,
                )
                if not scan.clean:
                    raise UnsafeUrlError(f"[{scan.threat_name}] {scan.reason}")
            resolved_path.write_bytes(data_bytes)
            entity = self._dl_repo.create(
                DownloadEntity(
                    id=None,
                    url=validated_url[:512],
                    filename=resolved_path.name,
                    save_path=str(resolved_path),
                    file_size=len(data_bytes),
                    downloaded_size=len(data_bytes),
                    progress=100.0,
                    status=DownloadStatus.COMPLETED,
                    completed_at=utc_now(),
                    category_id=category.id,
                    category_name=category.name,
                    queue_id=target_queue.id,
                    queue_position=next_pos,
                    priority=eff_priority,
                    mime_type=mime_type,
                )
            )
            if entity.id is not None:
                self._flight_recorder.record(
                    entity.id, "completed", f"Decoded data: URI ({len(data_bytes)} bytes)."
                )
            self._push_ui_event(UiEvent(kind="refresh", payload=entity.id))
            if cfg.popup_on_download_start and eff_start:
                self._push_ui_event(UiEvent(kind="status", payload="popup_window"))
            return entity

        entity = self._dl_repo.create(
            DownloadEntity(
                id=None,
                url=validated_url,
                filename=resolved_path.name,
                save_path=str(resolved_path),
                status=DownloadStatus.QUEUED if eff_start else DownloadStatus.PAUSED,
                category_id=category.id,
                category_name=category.name,
                queue_id=target_queue.id,
                queue_position=next_pos,
                priority=eff_priority,
                mime_type=mime_type,
                referer=referer,
                bandwidth_limit_kbps=max(0, eff_limit),
                is_video=is_video,
            )
        )
        if entity.id is not None:
            if ap_eval.auto_extract_zip:
                with self._lock:
                    self._auto_extract_ids.add(entity.id)
            rule_note = (
                f" | Auto-Pilot rules: {', '.join(ap_eval.matched_rule_names)}"
                if ap_eval.matched_rule_names
                else ""
            )
            self._flight_recorder.record(
                entity.id,
                "created",
                f"Added '{entity.filename}' (queue={target_queue.name}, "
                f"priority={eff_priority}, cap={eff_limit} KB/s){rule_note}",
            )
        self._push_ui_event(UiEvent(kind="refresh", payload=entity.id))
        if eff_start and entity.id is not None:
            self._dl_mgr.start_download(entity.id, extra_headers=extra_headers)
        return entity

    def add_video_download(
        self,
        url: str,
        *,
        destination_dir: Path | None = None,
        custom_filename: str | None = None,
    ) -> tuple[DownloadEntity, MediaInspectionResult]:
        """Inspect authorized media URL and download directly or via non-DRM HLS stream."""
        inspection = self._video_module.inspect_media(url)
        fname = sanitize_filename(custom_filename or inspection.filename, fallback="video.mp4")

        if not inspection.is_hls:
            dl = self.add_download(
                inspection.url,
                filename=fname,
                destination_dir=destination_dir,
                category_name="Videos" if inspection.media_kind != "direct_audio" else "Music",
                mime_type=inspection.content_type,
                is_video=True,
                start_immediately=True,
            )
            return dl, inspection

        # Non-DRM HLS stream download runs in a background daemon thread
        cat = self._categories.detect_category(
            fname, inspection.content_type, preferred_name="Videos"
        )
        dest_dir = destination_dir or Path(cat.destination_path)
        dest_dir.mkdir(parents=True, exist_ok=True)
        resolved = resolve_duplicate_path(
            validate_destination_path(dest_dir, fname), DuplicateAction.RENAME
        )
        assert resolved is not None
        dl = self._dl_repo.create(
            DownloadEntity(
                id=None,
                url=inspection.url,
                filename=resolved.name,
                save_path=str(resolved),
                status=DownloadStatus.DOWNLOADING,
                category_id=cat.id,
                category_name=cat.name,
                is_video=True,
            )
        )
        assert dl.id is not None
        dl_id = dl.id

        def _hls_worker() -> None:
            try:
                total = self._video_module.download_hls_stream(inspection, resolved)
                self._dl_repo.update_fields(
                    dl_id,
                    status=DownloadStatus.COMPLETED,
                    file_size=total,
                    downloaded_size=total,
                    progress=100.0,
                    completed_at=utc_now(),
                )
            except Exception as exc:
                self._dl_repo.update_fields(
                    dl_id, status=DownloadStatus.FAILED, error_message=str(exc)
                )
            self._push_ui_event(UiEvent(kind="refresh", payload=dl_id))

        threading.Thread(target=_hls_worker, name=f"fluxdm-hls-{dl_id}", daemon=True).start()
        return dl, inspection

    def pause(self, download_id: int) -> bool:
        ok = self._dl_mgr.pause_download(download_id)
        self._push_ui_event(UiEvent(kind="refresh", payload=download_id))
        return ok

    def resume(self, download_id: int) -> bool:
        ok = self._dl_mgr.resume_download(download_id)
        self._push_ui_event(UiEvent(kind="refresh", payload=download_id))
        return ok

    def redownload(self, download_id: int) -> bool:
        ok = self._dl_mgr.redownload(download_id)
        self._push_ui_event(UiEvent(kind="refresh", payload=download_id))
        return ok

    def pause_all(self) -> int:
        cnt = self._dl_mgr.pause_all()
        self._push_ui_event(UiEvent(kind="refresh", payload=None))
        return cnt

    def resume_all(self) -> int:
        cnt = self._dl_mgr.resume_all()
        self._push_ui_event(UiEvent(kind="refresh", payload=None))
        return cnt

    def retry_all_failed(self) -> int:
        """Re-queue and start all currently failed downloads."""
        failed = self._dl_repo.list_all(status_filter=DownloadStatus.FAILED)
        retried = 0
        for dl in failed:
            if dl.id is not None and self._dl_mgr.resume_download(dl.id):
                retried += 1
        if retried:
            self._push_ui_event(UiEvent(kind="refresh", payload=None))
        return retried

    def set_download_bandwidth_limit(self, download_id: int, kbps: int) -> int:
        """Update per-download bandwidth limit in KB/s (0 = unlimited)."""
        limit = max(0, int(kbps))
        if self._dl_repo.get(download_id) is None:
            raise DownloadError(f"Download {download_id} not found.")
        self._dl_repo.update_fields(download_id, bandwidth_limit_kbps=limit)
        self._push_ui_event(UiEvent(kind="refresh", payload=download_id))
        return limit

    def register_expected_checksum(self, download_id: int, expected_hash: str) -> None:
        """Register an expected SHA-256 or MD5 digest for automatic post-download check."""
        cleaned = expected_hash.strip()
        if cleaned:
            with self._lock:
                self._expected_checksums[download_id] = cleaned

    def extract_archive(self, download_id: int, *, dest_dir: Path | None = None) -> Path:
        """Safely extract a completed ZIP archive with strict Zip-Slip traversal protection."""
        dl = self._dl_repo.get(download_id)
        if dl is None:
            raise DownloadError(f"Download {download_id} not found.")
        if dl.status != DownloadStatus.COMPLETED:
            raise ValidationError("Only completed archives can be extracted.")
        archive_path = Path(dl.save_path)
        if not archive_path.is_file() or not zipfile.is_zipfile(archive_path):
            raise ValidationError(f"Not a valid ZIP archive: {archive_path.name}")

        out_dir = dest_dir or (archive_path.parent / archive_path.stem)
        out_dir.mkdir(parents=True, exist_ok=True)
        root_resolved = out_dir.resolve()

        with zipfile.ZipFile(archive_path, "r") as zf:
            for info in zf.infolist():
                # Skip symlinks safely
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    continue
                target = (root_resolved / info.filename).resolve()
                if target != root_resolved and not target.is_relative_to(root_resolved):
                    raise ValidationError(
                        f"Unsafe path traversal entry inside archive: {info.filename}"
                    )
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst, length=1024 * 64)

        self._push_ui_event(UiEvent(kind="refresh", payload=download_id))
        return out_dir

    def scan_webpage_links(self, page_url: str, *, max_links: int = 300) -> list[dict[str, str]]:
        """Fetch a webpage safely and extract downloadable HTTP/HTTPS links with categories."""
        cfg = self._settings.config
        validated = validate_download_url(
            page_url, allow_private_network=cfg.allow_private_network_urls
        )
        http_cfg = self._build_http_config()
        chunks: list[bytes] = []
        total = 0
        final_url = validated
        with (
            build_httpx_client(http_cfg) as client,
            open_redirected_stream(
                client,
                validated,
                allow_private_network=http_cfg.allow_private_network,
                max_redirects=http_cfg.max_redirects,
            ) as resp,
        ):
            final_url = str(resp.url)
            for chunk in resp.iter_bytes(65536):
                chunks.append(chunk)
                total += len(chunk)
                if total >= 2 * 1024 * 1024:
                    break

        html_text = b"".join(chunks).decode("utf-8", errors="replace")
        raw_links: list[tuple[str, str]] = []

        class _LinkParser(HTMLParser):
            def handle_starttag(
                self, tag: str, attrs: list[tuple[str, str | None]]
            ) -> None:
                attr_map = dict(attrs)
                if tag == "a" and attr_map.get("href"):
                    raw_links.append((tag, str(attr_map["href"])))
                elif tag in ("video", "audio", "source", "img") and attr_map.get("src"):
                    raw_links.append((tag, str(attr_map["src"])))

        parser = _LinkParser()
        parser.feed(html_text)

        seen: set[str] = set()
        results: list[dict[str, str]] = []
        for tag, href in raw_links:
            abs_url = urljoin(final_url, href.strip())
            if abs_url in seen:
                continue
            try:
                safe_url = validate_download_url(
                    abs_url, allow_private_network=cfg.allow_private_network_urls
                )
            except Exception as exc:
                logger.debug("Skipping disallowed link %s: %s", abs_url, exc)
                continue
            seen.add(safe_url)
            fname = sanitize_filename(derive_filename_from_url(safe_url), fallback="file.bin")
            cat = self._categories.detect_category(fname)
            results.append({
                "url": safe_url,
                "filename": fname,
                "category": cat.name,
                "tag": tag,
            })
            if len(results) >= max_links:
                break
        return results

    def move_to_trash(self, download_id: int) -> None:
        self._wait_post_pipeline(download_id)
        dl = self._dl_repo.get(download_id)
        if dl is None:
            return
        if self._dl_mgr.engine.is_running(download_id):
            self._dl_mgr.pause_download(download_id)
            self._dl_mgr.wait_for_download(download_id, timeout=5.0)
        self._dl_repo.update_fields(download_id, status=DownloadStatus.TRASHED, speed=0.0)
        self._push_ui_event(UiEvent(kind="refresh", payload=download_id))

    def restore_from_trash(self, download_id: int) -> None:
        dl = self._dl_repo.get(download_id)
        if dl is None or dl.status != DownloadStatus.TRASHED:
            return
        target = DownloadStatus.COMPLETED if dl.progress >= 100.0 else DownloadStatus.PAUSED
        self._dl_repo.update_fields(download_id, status=target)
        self._push_ui_event(UiEvent(kind="refresh", payload=download_id))

    def delete_download(self, download_id: int, *, delete_file: bool = False) -> None:
        self._wait_post_pipeline(download_id)
        dl = self._dl_repo.get(download_id)
        if dl is None:
            return
        if self._dl_mgr.engine.is_running(download_id):
            self._dl_mgr.engine.cancel(download_id)
            self._dl_mgr.wait_for_download(download_id, timeout=5.0)
        self._dl_mgr.cleanup_temp_files(dl)
        if delete_file:
            Path(dl.save_path).unlink(missing_ok=True)
        self._dl_repo.delete(download_id)
        with self._lock:
            self._expected_checksums.pop(download_id, None)
            self._auto_extract_ids.discard(download_id)
            self._popped_download_ids.discard(download_id)
            self._notified_terminal = {
                k for k in self._notified_terminal if k[0] != download_id
            }
        self._flight_recorder.clear_download(download_id)
        self._push_ui_event(UiEvent(kind="refresh", payload=download_id))

    def rename_download(self, download_id: int, new_filename: str) -> Path:
        self._wait_post_pipeline(download_id)
        dl = self._dl_repo.get(download_id)
        if dl is None:
            raise DownloadError(f"Download {download_id} not found.")
        safe_new = sanitize_filename(new_filename)
        old_path = Path(dl.save_path)
        new_path = validate_destination_path(old_path.parent, safe_new)
        if new_path != old_path and new_path.exists():
            raise ValidationError(f"Target file already exists: {new_path.name}")
        if dl.status == DownloadStatus.COMPLETED and old_path.exists() and new_path != old_path:
            os.replace(old_path, new_path)
        self._dl_repo.update_fields(download_id, filename=new_path.name, save_path=str(new_path))
        self._push_ui_event(UiEvent(kind="refresh", payload=download_id))
        return new_path

    def open_file(self, download_id: int) -> None:
        self._wait_post_pipeline(download_id)
        dl = self._dl_repo.get(download_id)
        if dl is None or dl.status != DownloadStatus.COMPLETED:
            raise ValidationError("Only completed downloads can be opened.")
        target = Path(dl.save_path)
        if not target.exists():
            raise ValidationError(f"Downloaded file not found: {target}")
        if platform.system() == "Windows":
            os.startfile(str(target))  # type: ignore[attr-defined]  # noqa: S606
        elif platform.system() == "Darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])

    def open_containing_folder(self, download_id: int) -> None:
        dl = self._dl_repo.get(download_id)
        if dl is None:
            raise DownloadError(f"Download {download_id} not found.")
        target = Path(dl.save_path)
        folder = (
            target.parent
            if target.parent.exists()
            else Path(self._settings.config.default_download_dir)
        )
        if platform.system() == "Windows":
            if target.exists():
                subprocess.Popen(["explorer", "/select,", str(target)])
            else:
                os.startfile(str(folder))  # type: ignore[attr-defined]  # noqa: S606
        elif platform.system() == "Darwin":
            subprocess.Popen(["open", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])

    def import_download_list(self, source_file: Path) -> list[DownloadEntity]:
        """Import URLs from a .txt (one URL per line) or .json list file."""
        content = source_file.read_text(encoding="utf-8")
        urls: list[dict[str, Any]] = []
        if source_file.suffix.lower() == ".json":
            data = json.loads(content)
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, str):
                        urls.append({"url": item})
                    elif isinstance(item, dict) and "url" in item:
                        urls.append(item)
        else:
            for line in content.splitlines():
                s = line.strip()
                if s and not s.startswith("#"):
                    urls.append({"url": s})

        added: list[DownloadEntity] = []
        for entry in urls:
            dl = self.add_download(
                str(entry["url"]),
                filename=entry.get("filename"),
                category_name=entry.get("category"),
                start_immediately=False,
            )
            added.append(dl)
        return added

    def export_download_list(self, dest_file: Path, *, fmt: str = "json") -> Path:
        items = self._dl_repo.list_all(include_trashed=False)
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        if fmt.lower() == "txt":
            dest_file.write_text("\n".join(d.url for d in items), encoding="utf-8")
        else:
            payload = [
                {
                    "id": d.id,
                    "url": d.url,
                    "filename": d.filename,
                    "save_path": d.save_path,
                    "status": d.status.value,
                    "file_size": d.file_size,
                    "category": d.category_name,
                }
                for d in items
            ]
            dest_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return dest_file

    def schedule_download(
        self,
        download_id: int,
        when: datetime,
        *,
        recurrence: RecurrenceType = RecurrenceType.ONCE,
        window_start: str | None = None,
        window_end: str | None = None,
    ) -> ScheduleEntity:
        sched = self._scheduler.schedule_download(
            download_id,
            when,
            recurrence=recurrence,
            window_start=window_start,
            window_end=window_end,
        )
        self._push_ui_event(UiEvent(kind="refresh", payload=download_id))
        return sched

    def list_downloads(
        self,
        *,
        status_filter: DownloadStatus | None = None,
        search_query: str | None = None,
        category_id: int | None = None,
        video_only: bool = False,
        include_trashed: bool = False,
        include_segments: bool = False,
        limit: int | None = 500,
    ) -> list[DownloadEntity]:
        return self._dl_repo.list_all(
            status_filter=status_filter,
            search_query=search_query,
            category_id=category_id,
            video_only=video_only,
            include_trashed=include_trashed,
            include_segments=include_segments,
            limit=limit,
        )

    def get_download(self, download_id: int) -> DownloadEntity | None:
        return self._dl_repo.get(download_id)

    def list_categories(self) -> list[CategoryEntity]:
        return self._categories.list_categories()

    def get_statistics(self) -> dict[str, int | float]:
        return self._dl_repo.get_statistics()

    def set_global_bandwidth_limit(self, kbps: int) -> int:
        """Persist and immediately apply a global bandwidth ceiling in KB/s (0 = unlimited)."""
        limit = max(0, int(kbps))
        self._settings.update(global_bandwidth_limit_kbps=limit)
        self._dl_mgr.set_global_bandwidth_kbps(limit)
        self._push_ui_event(UiEvent(kind="refresh", payload=None))
        return limit

    def probe_url(self, url: str) -> dict[str, Any]:
        """Validate URL (blocking virus links), probe metadata, and run magic-byte forensics."""
        cfg = self._settings.config
        validated = validate_download_url(
            url,
            allow_private_network=cfg.allow_private_network_urls,
            block_virus_links=cfg.block_virus_links,
        )
        scheme = urlparse(validated).scheme.lower()
        http_cfg = self._build_http_config()

        if scheme in {"ftp", "ftps"}:
            probe = probe_ftp_url(
                validated,
                timeout=http_cfg.read_timeout,
                verify_ssl=http_cfg.verify_ssl,
                credentials=self._site_logins.get_for_url(validated),
            )
            fname = sanitize_filename(
                probe.suggested_filename or derive_filename_from_url(validated),
                fallback="ftp_download.bin",
            )
            cat = self._categories.detect_category(fname, probe.content_type)
            return {
                "final_url": probe.final_url,
                "filename": fname,
                "file_size": probe.content_length,
                "content_type": probe.content_type or "application/octet-stream",
                "accept_ranges": True,
                "category": cat.name,
                "etag": None,
                "magic_type": f"{scheme.upper()} File Transfer",
                "risk_level": "SAFE",
                "is_remote_zip": fname.lower().endswith(".zip"),
                "warnings": [],
            }

        if scheme == "data":
            hdr, body = validated[5:].split(",", 1)
            mime = hdr.split(";", 1)[0].strip().lower() or "application/octet-stream"
            raw = (
                base64.b64decode(body, validate=True)
                if ";base64" in hdr.lower()
                else unquote_to_bytes(body)
            )
            fname = sanitize_filename(
                "data_payload.txt" if "text/" in mime else "data_payload.bin"
            )
            audit = audit_file_bytes(
                raw[:64], filename=fname, final_url="https://data.local/", content_type=mime
            )
            cat = self._categories.detect_category(fname, mime)
            return {
                "final_url": validated[:128],
                "filename": fname,
                "file_size": len(raw),
                "content_type": mime,
                "accept_ranges": False,
                "category": cat.name,
                "etag": None,
                "magic_type": audit.magic_type,
                "risk_level": audit.risk_level,
                "is_remote_zip": False,
                "warnings": list(audit.warnings),
            }

        req_headers: dict[str, str] = {}
        creds = self._site_logins.get_for_url(validated)
        if creds is not None:
            token = base64.b64encode(f"{creds[0]}:{creds[1]}".encode()).decode("ascii")
            req_headers["Authorization"] = f"Basic {token}"

        probe = probe_download_url(validated, http_cfg, extra_headers=req_headers or None)
        fname = sanitize_filename(
            probe.suggested_filename or derive_filename_from_url(probe.final_url),
            fallback="download.bin",
        )
        cat = self._categories.detect_category(fname, probe.content_type)
        head_bytes = b""
        try:
            head_bytes = fetch_head_bytes(
                probe.final_url, http_cfg, num_bytes=128, extra_headers=req_headers or None
            )
        except Exception as exc:
            logger.debug("Pre-flight head byte read skipped for %s: %s", probe.final_url, exc)

        if cfg.block_virus_links:
            url_check = inspect_url_for_virus(probe.final_url)
            if not url_check.clean:
                raise UnsafeUrlError(f"[{url_check.threat_name}] {url_check.reason}")
            payload_check = scan_bytes_for_virus(
                head_bytes,
                filename=fname,
                url=probe.final_url,
                content_type=probe.content_type,
            )
            if not payload_check.clean:
                raise UnsafeUrlError(f"[{payload_check.threat_name}] {payload_check.reason}")

        audit = audit_file_bytes(
            head_bytes[:64],
            filename=fname,
            final_url=probe.final_url,
            content_type=probe.content_type,
        )
        return {
            "final_url": probe.final_url,
            "filename": fname,
            "file_size": probe.content_length,
            "content_type": probe.content_type or "",
            "accept_ranges": probe.accept_ranges,
            "category": cat.name,
            "etag": probe.etag,
            "magic_type": audit.magic_type,
            "risk_level": audit.risk_level,
            "is_remote_zip": audit.is_remote_zip and probe.accept_ranges,
            "warnings": list(audit.warnings),
        }

    def inspect_remote_zip(
        self, url: str, *, extra_headers: dict[str, str] | None = None
    ) -> RemoteZipReport:
        """Inspect remote ZIP entries & security risks using Range tail reads."""
        return _inspect_remote_zip(url, self._build_http_config(), extra_headers=extra_headers)

    def extract_remote_zip_entry(
        self,
        report: RemoteZipReport,
        entry: RemoteZipEntry,
        *,
        dest_dir: Path | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[Path, int]:
        """Download and verify ONLY one selected entry from a remote ZIP archive."""
        target_dir = dest_dir or Path(self._settings.config.default_download_dir)
        return _extract_remote_zip_entry(
            report.final_url,
            entry,
            report.total_archive_size,
            target_dir,
            self._build_http_config(),
            extra_headers=extra_headers,
        )

    def hot_swap_url(
        self, download_id: int, new_url: str, *, start_immediately: bool = True
    ) -> DownloadEntity:
        """Replace an expired/slow URL with a verified compatible mirror, keeping progress."""
        dl = self._dl_repo.get(download_id)
        if dl is None:
            raise DownloadError(f"Download #{download_id} was not found.")
        if self._dl_mgr.engine.is_running(download_id):
            raise ValidationError("Pause the download before hot-swapping its source URL.")
        if dl.status in (DownloadStatus.COMPLETED, DownloadStatus.TRASHED):
            raise ValidationError("Completed or trashed downloads cannot hot-swap URLs.")

        cfg = self._settings.config
        validated = validate_download_url(
            new_url, allow_private_network=cfg.allow_private_network_urls
        )
        http_cfg = self._build_http_config()
        probe = probe_download_url(validated, http_cfg)

        if (
            dl.file_size > 0
            and probe.content_length is not None
            and probe.content_length != dl.file_size
        ):
            raise ValidationError(
                f"Mirror file size mismatch: expected {dl.file_size} bytes, "
                f"mirror reported {probe.content_length} bytes."
            )
        if dl.downloaded_size > 0 and not probe.accept_ranges:
            raise ValidationError(
                "Replacement URL does not support HTTP byte-range resume."
            )

        # Verify byte-0 fingerprint against local segment 0 if partial data exists
        if dl.segments:
            seg0 = min(dl.segments, key=lambda s: s.segment_index)
            seg0_path = Path(seg0.temporary_file)
            if seg0.start_byte == 0 and seg0_path.is_file() and seg0_path.stat().st_size >= 64:
                with seg0_path.open("rb") as fh:
                    local_head = fh.read(64)
                remote_head = fetch_head_bytes(probe.final_url, http_cfg, num_bytes=len(local_head))
                if remote_head != local_head:
                    raise ValidationError(
                        "Mirror content mismatch: leading bytes differ from local partial segment."
                    )

        self._dl_repo.update_fields(
            download_id,
            url=probe.final_url,
            etag=probe.etag,
            last_modified=probe.last_modified,
            error_message=None,
            status=DownloadStatus.PAUSED,
            retry_count=0,
        )
        self._flight_recorder.record(
            download_id, "hot_swap", f"Verified mirror swap -> {probe.final_url}"
        )
        if start_immediately:
            self._dl_mgr.resume_download(download_id)
        updated = self._dl_repo.get(download_id)
        assert updated is not None
        self._push_ui_event(UiEvent(kind="refresh", payload=download_id))
        return updated

    def benchmark_mirrors(self, urls: list[str]) -> list[MirrorBenchmarkResult]:
        """Benchmark candidate mirror URLs concurrently, verifying byte parity."""
        return benchmark_mirrors(urls, self._build_http_config())

    def discover_sidecar_checksum(
        self, url: str, *, filename: str | None = None
    ) -> SidecarChecksumMatch | None:
        """Probe origin sidecar checksum files (.sha256, SHA256SUMS, .md5)."""
        return _discover_sidecar_checksum(url, self._build_http_config(), filename=filename)

    def get_flight_report(self, download_id: int) -> FlightReport:
        """Return black-box Flight Recorder telemetry and diagnosis for a download."""
        dl = self._dl_repo.get(download_id)
        if dl is None:
            raise DownloadError(f"Download #{download_id} was not found.")
        return self._flight_recorder.build_report(dl)

    def export_flight_report(self, download_id: int, out_path: Path) -> Path:
        """Export Flight Recorder telemetry report to JSON."""
        dl = self._dl_repo.get(download_id)
        if dl is None:
            raise DownloadError(f"Download #{download_id} was not found.")
        return self._flight_recorder.export_json(dl, out_path)

    def verify_download_checksum(
        self, download_id: int, expected_hash: str | None = None
    ) -> dict[str, Any]:
        """Compute streaming SHA-256 and MD5 checksums for a completed/existing download file."""
        dl = self._dl_repo.get(download_id)
        if dl is None:
            raise ValidationError(f"Download #{download_id} was not found.")
        file_path = Path(dl.save_path)
        if not file_path.is_file():
            raise ValidationError(f"Downloaded file not found on disk: {file_path}")

        sha256_h = hashlib.sha256()
        md5_h = hashlib.md5(usedforsecurity=False)
        total_bytes = 0
        with file_path.open("rb") as fh:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                sha256_h.update(chunk)
                md5_h.update(chunk)
                total_bytes += len(chunk)

        sha256_hex = sha256_h.hexdigest()
        md5_hex = md5_h.hexdigest()
        result: dict[str, Any] = {
            "download_id": download_id,
            "filename": dl.filename,
            "bytes": total_bytes,
            "sha256": sha256_hex,
            "md5": md5_hex,
            "matched": None,
            "algorithm": None,
        }
        if expected_hash and expected_hash.strip():
            cleaned = re.sub(r"^(sha256|md5)\s*:\s*", "", expected_hash.strip(), flags=re.I)
            cleaned = cleaned.replace(" ", "").lower()
            if len(cleaned) == 32:
                result["algorithm"] = "md5"
                result["matched"] = cleaned == md5_hex
            elif len(cleaned) == 64:
                result["algorithm"] = "sha256"
                result["matched"] = cleaned == sha256_hex
            else:
                result["algorithm"] = "auto"
                result["matched"] = cleaned in (sha256_hex, md5_hex)
        return result

    @staticmethod
    def extract_urls_from_text(text: str) -> list[str]:
        """Extract unique HTTP/HTTPS/FTP/FTPS URLs from multi-line or mixed text cleanly."""
        seen: set[str] = set()
        results: list[str] = []
        for match in _EXTRACT_URL_RE.finditer(text):
            url = match.group(0).rstrip(".,;)]}")
            if url not in seen:
                seen.add(url)
                results.append(url)
        return results

    def add_batch_downloads(
        self,
        urls: list[str],
        *,
        destination_dir: Path | None = None,
        category_name: str | None = None,
        queue_name: str | None = None,
        start_immediately: bool = False,
    ) -> tuple[list[DownloadEntity], list[tuple[str, str]]]:
        """Queue/add multiple URLs safely, returning created entities and per-URL errors."""
        added: list[DownloadEntity] = []
        errors: list[tuple[str, str]] = []
        for raw in urls:
            u = raw.strip()
            if not u:
                continue
            try:
                dl = self.add_download(
                    u,
                    destination_dir=destination_dir,
                    category_name=category_name,
                    queue_name=queue_name,
                    start_immediately=start_immediately,
                )
                added.append(dl)
            except Exception as exc:
                errors.append((u, str(exc)))
        return added, errors

    def export_diagnostics_zip(self, output_zip: Path) -> Path:
        cfg = self._settings.config
        return export_diagnostics(
            output_zip,
            logs_dir=Path(cfg.logs_dir),
            stats=self.get_statistics(),
            settings=cfg.to_dict(),
        )

    def _build_http_config(self) -> HttpClientConfig:
        cfg = self._settings.config
        return HttpClientConfig(
            connect_timeout=cfg.connect_timeout_seconds,
            read_timeout=cfg.request_timeout_seconds,
            verify_ssl=cfg.verify_ssl,
            proxy_url=cfg.proxy_url if cfg.proxy_enabled and cfg.proxy_url else None,
            allow_private_network=cfg.allow_private_network_urls,
        )

    def _build_engine_settings(self) -> EngineSettings:
        cfg = self._settings.config
        return EngineSettings(
            temp_dir=Path(cfg.temp_dir),
            max_segments=cfg.max_segments,
            min_segment_size_bytes=cfg.min_segment_size_bytes,
            chunk_size_bytes=cfg.chunk_size_bytes,
            max_retries=cfg.max_retries,
            retry_base_delay_seconds=cfg.retry_base_delay_seconds,
            retry_max_delay_seconds=cfg.retry_max_delay_seconds,
            max_download_size_bytes=cfg.max_download_size_bytes,
            http_config=self._build_http_config(),
            block_virus_links=cfg.block_virus_links,
            credential_provider=self._site_logins.get_for_url,
        )

    def _on_engine_progress(self, snapshot: ProgressSnapshot) -> None:
        self._flight_recorder.observe_progress(
            snapshot.download_id, snapshot.status.value, snapshot.speed_bps
        )
        self._push_ui_event(UiEvent(kind="progress", payload=snapshot))
        cfg = self._settings.config
        if snapshot.status == DownloadStatus.DOWNLOADING and cfg.popup_on_download_start:
            should_pop = False
            with self._lock:
                if snapshot.download_id not in self._popped_download_ids:
                    self._popped_download_ids.add(snapshot.download_id)
                    should_pop = True
            if should_pop:
                self._push_ui_event(UiEvent(kind="status", payload="popup_window"))
        if snapshot.status in (DownloadStatus.COMPLETED, DownloadStatus.FAILED):
            key = (snapshot.download_id, snapshot.status.value)
            with self._lock:
                self._popped_download_ids.discard(snapshot.download_id)
                if key in self._notified_terminal:
                    return
                if len(self._notified_terminal) > 500:
                    self._notified_terminal.clear()
                self._notified_terminal.add(key)

            dl = self._dl_repo.get(snapshot.download_id)
            name = dl.filename if dl else f"Download #{snapshot.download_id}"
            if snapshot.status == DownloadStatus.COMPLETED:
                if cfg.notify_on_complete:
                    self._notifications.notify(
                        "Download Complete", f"{name} finished downloading."
                    )
                with self._lock:
                    expected = self._expected_checksums.pop(snapshot.download_id, None)
                    rule_auto_extract = snapshot.download_id in self._auto_extract_ids
                    self._auto_extract_ids.discard(snapshot.download_id)
                should_unzip = bool(
                    (cfg.auto_extract_archives or rule_auto_extract)
                    and dl is not None
                    and dl.save_path.lower().endswith(".zip")
                )
                if cfg.scan_completed_with_antivirus or expected or should_unzip:
                    done_ev = threading.Event()
                    with self._lock:
                        self._post_pipeline_events[snapshot.download_id] = done_ev
                    threading.Thread(
                        target=self._run_post_completion_pipeline,
                        args=(snapshot.download_id, name, expected, should_unzip, done_ev),
                        name=f"fluxdm-post-done-{snapshot.download_id}",
                        daemon=True,
                    ).start()

                stats = self.get_statistics()
                if int(stats["active"]) == 0 and int(stats["queued"]) == 0:
                    if cfg.notify_on_queue_complete:
                        self._notifications.notify(
                            "Queue Complete", "All active & queued FluxDM downloads finished."
                        )
                    self._run_queue_complete_action(cfg.on_queue_complete_action)
            elif snapshot.status == DownloadStatus.FAILED and cfg.notify_on_fail:
                self._notifications.notify(
                    "Download Failed", f"{name}: {snapshot.error_message or 'Transfer error'}"
                )

    def _run_post_completion_pipeline(
        self,
        dl_id: int,
        name: str,
        expected: str | None,
        should_unzip: bool,
        done_ev: threading.Event | None = None,
    ) -> None:
        try:
            cfg = self._settings.config
            if cfg.scan_completed_with_antivirus:
                dl = self._dl_repo.get(dl_id)
                if dl is not None:
                    res = scan_file_for_virus(
                        Path(dl.save_path), use_defender=True, quarantine_on_detect=True
                    )
                    if not res.clean:
                        msg = f"[{res.threat_name}] {res.reason}"
                        self._dl_repo.update_fields(
                            dl_id,
                            status=DownloadStatus.FAILED,
                            progress=0.0,
                            error_message=msg,
                        )
                        self._flight_recorder.record(dl_id, "security", f"BLOCKED: {msg}")
                        self._notifications.notify("Virus / Threat Quarantined", f"{name}: {msg}")
                        self._push_ui_event(UiEvent(kind="refresh", payload=dl_id))
                        return
            if expected:
                self._run_post_verify(dl_id, name, expected)
            if should_unzip:
                self._run_post_extract(dl_id, name)
        finally:
            if done_ev is not None:
                done_ev.set()
            with self._lock:
                if self._post_pipeline_events.get(dl_id) is done_ev:
                    self._post_pipeline_events.pop(dl_id, None)

    def _run_queue_complete_action(self, action: str) -> None:
        act = action.strip().lower()
        if act in ("", "none", "notify"):
            return
        logger.info("Executing post-queue power action: %s", act)
        if act == "exit":
            self._push_ui_event(UiEvent(kind="status", payload="queue_exit"))
            return
        if platform.system() != "Windows":
            return
        try:
            if act == "sleep":
                subprocess.Popen(
                    ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"]
                )
            elif act == "shutdown":
                subprocess.Popen(["shutdown", "/s", "/t", "30"])
        except Exception as exc:
            logger.warning("Post-queue system action '%s' failed: %s", act, exc)

    def _run_post_verify(self, dl_id: int, name: str, expected: str) -> None:
        try:
            res = self.verify_download_checksum(dl_id, expected)
            status = "Verified Match" if res["matched"] else "CHECKSUM MISMATCH"
            self._notifications.notify("Checksum Check", f"{name}: {status} ({res['algorithm']})")
        except Exception as exc:
            logger.warning("Post-download checksum check failed for %s: %s", dl_id, exc)

    def _run_post_extract(self, dl_id: int, name: str) -> None:
        try:
            dest = self.extract_archive(dl_id)
            self._notifications.notify("Archive Extracted", f"{name} extracted to {dest.name}/")
        except Exception as exc:
            logger.warning("Auto-extract failed for %s: %s", dl_id, exc)

    def _push_ui_event(self, event: UiEvent) -> None:
        try:
            self._ui_events.put_nowait(event)
        except queue.Full:
            # Drop stale progress updates rather than blocking worker threads
            try:
                self._ui_events.get_nowait()
                self._ui_events.put_nowait(event)
            except queue.Empty:
                pass
