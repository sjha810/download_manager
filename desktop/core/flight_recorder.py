"""Per-download Black-Box Flight Recorder & Bottleneck Analyzer."""

from __future__ import annotations

import json
import threading
from collections import deque
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from domain.entities import DownloadEntity


@dataclass(frozen=True, slots=True)
class FlightEvent:
    """Timestamped diagnostic telemetry event recorded during a download lifecycle."""

    timestamp_utc: str
    stage: str
    message: str
    speed_kbps: float = 0.0


@dataclass(frozen=True, slots=True)
class FlightReport:
    """Compiled black-box telemetry + bottleneck diagnosis for one download."""

    download_id: int
    filename: str
    peak_speed_kbps: float
    segment_count: int
    supports_ranges: bool
    retry_count: int
    bandwidth_limit_kbps: int
    diagnosis: tuple[str, ...]
    events: tuple[FlightEvent, ...]


class FlightRecorder:
    """Thread-safe in-memory telemetry ring buffer per download."""

    def __init__(
        self, *, max_events_per_download: int = 80, max_downloads: int = 100
    ) -> None:
        self._max_events = max(20, max_events_per_download)
        self._max_downloads = max(10, max_downloads)
        self._lock = threading.Lock()
        self._events: dict[int, deque[FlightEvent]] = {}
        self._peak_kbps: dict[int, float] = {}
        self._last_status: dict[int, str] = {}

    def clear_download(self, download_id: int) -> None:
        with self._lock:
            self._events.pop(download_id, None)
            self._peak_kbps.pop(download_id, None)
            self._last_status.pop(download_id, None)

    def _evict_if_needed_locked(self) -> None:
        while len(self._events) > self._max_downloads:
            oldest_id = next(iter(self._events))
            self._events.pop(oldest_id, None)
            self._peak_kbps.pop(oldest_id, None)
            self._last_status.pop(oldest_id, None)

    def record(
        self,
        download_id: int,
        stage: str,
        message: str,
        *,
        speed_bps: float = 0.0,
    ) -> None:
        kbps = round(max(0.0, speed_bps) / 1024.0, 1)
        evt = FlightEvent(
            timestamp_utc=datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
            stage=stage,
            message=message,
            speed_kbps=kbps,
        )
        with self._lock:
            buf = self._events.get(download_id)
            if buf is None:
                buf = deque(maxlen=self._max_events)
                self._events[download_id] = buf
                self._evict_if_needed_locked()
            buf.append(evt)
            if kbps > self._peak_kbps.get(download_id, 0.0):
                self._peak_kbps[download_id] = kbps

    def observe_progress(self, download_id: int, status: str, speed_bps: float) -> None:
        kbps = round(max(0.0, speed_bps) / 1024.0, 1)
        with self._lock:
            if kbps > self._peak_kbps.get(download_id, 0.0):
                self._peak_kbps[download_id] = kbps
            prev = self._last_status.get(download_id)
            if prev != status:
                self._last_status[download_id] = status
                buf = self._events.get(download_id)
                if buf is None:
                    buf = deque(maxlen=self._max_events)
                    self._events[download_id] = buf
                    self._evict_if_needed_locked()
                buf.append(
                    FlightEvent(
                        timestamp_utc=datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
                        stage="state",
                        message=f"Transitioned to {status.upper()}",
                        speed_kbps=kbps,
                    )
                )

    def build_report(self, dl: DownloadEntity) -> FlightReport:
        assert dl.id is not None
        with self._lock:
            events = tuple(self._events.get(dl.id, ()))
            peak = self._peak_kbps.get(dl.id, round(dl.speed / 1024.0, 1))

        seg_count = max(1, len(dl.segments))
        diagnosis: list[str] = []
        if dl.bandwidth_limit_kbps > 0:
            diagnosis.append(
                f"Throttled intentionally by per-item speed cap ({dl.bandwidth_limit_kbps} KB/s)."
            )
        if not dl.supports_ranges:
            diagnosis.append(
                "Single-stream bottleneck: origin server lacked HTTP Accept-Ranges support."
            )
        elif seg_count > 1:
            diagnosis.append(
                f"Parallelized across {seg_count} byte-range segments cleanly."
            )
        if dl.retry_count > 0:
            diagnosis.append(
                f"Network / origin instability detected ({dl.retry_count} retry attempt(s))."
            )
        if dl.error_message:
            diagnosis.append(f"Recorded fault: {dl.error_message}")
        if not diagnosis:
            diagnosis.append("Nominal transfer health — no bottlenecks detected.")

        return FlightReport(
            download_id=dl.id,
            filename=dl.filename,
            peak_speed_kbps=peak,
            segment_count=seg_count,
            supports_ranges=dl.supports_ranges,
            retry_count=dl.retry_count,
            bandwidth_limit_kbps=dl.bandwidth_limit_kbps,
            diagnosis=tuple(diagnosis),
            events=events,
        )

    def export_json(self, dl: DownloadEntity, out_path: Path) -> Path:
        report = self.build_report(dl)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        payload = asdict(report)
        payload["events"] = [asdict(e) for e in report.events]
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return out_path
