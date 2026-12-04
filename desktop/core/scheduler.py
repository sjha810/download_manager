"""Download scheduler supporting one-time, recurring, time-window, and battery rules."""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, time, timedelta

import psutil

from core.download_manager import DownloadManager
from domain.entities import ScheduleEntity
from domain.enums import DownloadStatus, RecurrenceType
from domain.state_machine import ACTIVE_STATUSES
from infrastructure.database.repositories import DownloadRepository, ScheduleRepository

logger = logging.getLogger(__name__)


def _parse_hhmm(value: str | None) -> time | None:
    if not value:
        return None
    parts = value.strip().split(":")
    if len(parts) != 2:
        return None
    try:
        return time(hour=int(parts[0]), minute=int(parts[1]))
    except ValueError:
        return None


def is_within_daily_window(
    now_time: time, window_start: str | None, window_end: str | None
) -> bool:
    """Return True if `now_time` falls inside [window_start, window_end], supporting overnight."""
    start_t = _parse_hhmm(window_start)
    end_t = _parse_hhmm(window_end)
    if start_t is None or end_t is None:
        return True
    if start_t <= end_t:
        return start_t <= now_time <= end_t
    # Overnight off-peak window (e.g., 23:00 -> 06:00)
    return now_time >= start_t or now_time <= end_t


class SchedulerService:
    """Evaluates persisted schedules and battery power state on a background timer."""

    def __init__(
        self,
        schedule_repo: ScheduleRepository,
        download_repo: DownloadRepository,
        download_manager: DownloadManager,
        *,
        poll_interval_seconds: float = 5.0,
        pause_on_battery: bool = False,
        min_battery_percent: int = 20,
    ) -> None:
        self._sched_repo = schedule_repo
        self._dl_repo = download_repo
        self._dl_mgr = download_manager
        self._poll_interval = max(0.5, poll_interval_seconds)
        self._pause_on_battery = pause_on_battery
        self._min_battery_percent = min_battery_percent
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def configure_power_policy(self, *, pause_on_battery: bool, min_battery_percent: int) -> None:
        self._pause_on_battery = pause_on_battery
        self._min_battery_percent = min_battery_percent

    def schedule_download(
        self,
        download_id: int,
        scheduled_time: datetime,
        *,
        recurrence: RecurrenceType = RecurrenceType.ONCE,
        window_start: str | None = None,
        window_end: str | None = None,
    ) -> ScheduleEntity:
        self._dl_repo.update_fields(download_id, status=DownloadStatus.SCHEDULED)
        return self._sched_repo.create(
            ScheduleEntity(
                id=None,
                download_id=download_id,
                scheduled_time=scheduled_time,
                recurrence=recurrence,
                window_start=window_start,
                window_end=window_end,
                enabled=True,
            )
        )

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name="fluxdm-scheduler", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None

    def is_battery_restricted(self) -> bool:
        """Check whether battery policy requires pausing downloads."""
        if not self._pause_on_battery:
            return False
        try:
            battery = psutil.sensors_battery()
        except Exception:
            return False
        if battery is None:
            return False
        if battery.power_plugged:
            return False
        return float(battery.percent) <= float(self._min_battery_percent)

    def evaluate_once(self, *, now: datetime | None = None) -> list[int]:
        """Run one scheduler evaluation tick; returns download IDs triggered."""
        current = now or datetime.now(UTC).replace(tzinfo=None)
        if self.is_battery_restricted():
            logger.info("Battery threshold reached; pausing active downloads.")
            self._dl_mgr.pause_all()
            return []

        triggered: list[int] = []
        for sched in self._sched_repo.list_enabled():
            if sched.id is None:
                continue
            dl = self._dl_repo.get(sched.download_id)
            if dl is None:
                self._sched_repo.delete(sched.id)
                continue

            if sched.recurrence == RecurrenceType.WINDOW:
                in_win = is_within_daily_window(
                    current.time(), sched.window_start, sched.window_end
                )
                if in_win and dl.status in (DownloadStatus.SCHEDULED, DownloadStatus.PAUSED):
                    self._dl_repo.update_fields(dl.id, status=DownloadStatus.QUEUED)  # type: ignore[arg-type]
                    self._dl_mgr.start_download(sched.download_id)
                    triggered.append(sched.download_id)
                elif not in_win and dl.status in ACTIVE_STATUSES:
                    self._dl_mgr.pause_download(sched.download_id)
                continue

            if current >= sched.scheduled_time:
                in_win = is_within_daily_window(
                    current.time(), sched.window_start, sched.window_end
                )
                if not in_win:
                    continue

                if dl.status in (
                    DownloadStatus.SCHEDULED,
                    DownloadStatus.PAUSED,
                    DownloadStatus.FAILED,
                    DownloadStatus.COMPLETED,
                ):
                    self._dl_repo.update_fields(
                        sched.download_id,
                        status=DownloadStatus.QUEUED,
                        error_message=None,
                    )
                    self._dl_mgr.start_download(sched.download_id)
                    triggered.append(sched.download_id)

                if sched.recurrence == RecurrenceType.DAILY:
                    self._sched_repo.mark_executed(
                        sched.id,
                        executed_at=current,
                        next_time=sched.scheduled_time + timedelta(days=1),
                        keep_enabled=True,
                    )
                elif sched.recurrence == RecurrenceType.WEEKLY:
                    self._sched_repo.mark_executed(
                        sched.id,
                        executed_at=current,
                        next_time=sched.scheduled_time + timedelta(weeks=1),
                        keep_enabled=True,
                    )
                else:
                    self._sched_repo.mark_executed(
                        sched.id,
                        executed_at=current,
                        next_time=None,
                        keep_enabled=False,
                    )
        return triggered

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.evaluate_once()
            except Exception:
                logger.exception("Scheduler evaluation error")
            self._stop_event.wait(self._poll_interval)
