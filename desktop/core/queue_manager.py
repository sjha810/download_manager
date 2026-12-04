"""Download queue orchestration with strict concurrency locking and prioritization."""

from __future__ import annotations

import threading

from core.download_manager import DownloadManager
from domain.entities import DownloadEntity, QueueEntity
from domain.enums import DownloadStatus
from domain.state_machine import ACTIVE_STATUSES, can_pause, can_resume
from infrastructure.database.repositories import DownloadRepository, QueueRepository


class QueueManager:
    """Manages named download queues, ordering, priority, and automatic dispatch."""

    def __init__(
        self,
        queue_repo: QueueRepository,
        download_repo: DownloadRepository,
        download_manager: DownloadManager,
    ) -> None:
        self._queue_repo = queue_repo
        self._dl_repo = download_repo
        self._dl_mgr = download_manager
        self._dispatch_lock = threading.Lock()
        self._in_dispatch_ids: set[int] = set()

    def ensure_default_queue(self, max_concurrent: int = 3) -> QueueEntity:
        return self._queue_repo.get_or_create("Default", max_concurrent=max_concurrent)

    def create_queue(self, name: str, *, priority: int = 0, max_concurrent: int = 3) -> QueueEntity:
        q = self._queue_repo.get_or_create(name.strip(), max_concurrent=max(1, max_concurrent))
        assert q.id is not None
        self._queue_repo.update(q.id, priority=priority, max_concurrent=max(1, max_concurrent))
        q.priority = priority
        q.max_concurrent = max(1, max_concurrent)
        return q

    def list_queues(self) -> list[QueueEntity]:
        return self._queue_repo.list_all()

    def add_to_queue(self, download_id: int, queue_id: int, *, priority: int | None = None) -> None:
        existing = self._queue_repo.list_queue_downloads(queue_id)
        next_pos = max((d.queue_position for d in existing), default=-1) + 1
        fields: dict[str, object] = {"queue_id": queue_id, "queue_position": next_pos}
        if priority is not None:
            fields["priority"] = priority
        self._dl_repo.update_fields(download_id, **fields)

    def move_item(self, queue_id: int, download_id: int, direction: int) -> bool:
        """Move an item up (-1) or down (+1) inside a queue."""
        items = self._queue_repo.list_queue_downloads(queue_id)
        idx = next((i for i, item in enumerate(items) if item.id == download_id), -1)
        if idx < 0:
            return False
        target_idx = idx + direction
        if target_idx < 0 or target_idx >= len(items):
            return False

        items[idx], items[target_idx] = items[target_idx], items[idx]
        for pos, item in enumerate(items):
            if item.id is not None:
                self._dl_repo.update_fields(item.id, queue_position=pos)
        return True

    def set_priority(self, download_id: int, priority: int) -> None:
        self._dl_repo.update_fields(download_id, priority=priority)

    def start_queue(self, queue_id: int) -> list[int]:
        """Mark queue active and launch eligible downloads up to queue max_concurrent."""
        self._queue_repo.update(queue_id, is_active=True)
        return self.process_queue(queue_id)

    def stop_queue(self, queue_id: int) -> int:
        """Stop queue and pause any active/queued downloads belonging to it."""
        self._queue_repo.update(queue_id, is_active=False)
        paused = 0
        for item in self._queue_repo.list_queue_downloads(queue_id):
            if (
                item.id is not None
                and can_pause(item.status)
                and self._dl_mgr.pause_download(item.id)
            ):
                paused += 1
        return paused

    def pause_queue(self, queue_id: int) -> int:
        return self.stop_queue(queue_id)

    def resume_queue(self, queue_id: int) -> list[int]:
        for item in self._queue_repo.list_queue_downloads(queue_id):
            if item.id is not None and can_resume(item.status):
                self._dl_repo.update_fields(
                    item.id, status=DownloadStatus.QUEUED, error_message=None
                )
        return self.start_queue(queue_id)

    def set_queue_max_concurrent(self, queue_id: int, max_concurrent: int) -> None:
        self._queue_repo.update(queue_id, max_concurrent=max(1, max_concurrent))

    def process_queue(self, queue_id: int) -> list[int]:
        """Atomically pick and start next queued downloads in a queue without double-dispatch."""
        with self._dispatch_lock:
            queues = {q.id: q for q in self._queue_repo.list_all()}
            queue = queues.get(queue_id)
            if queue is None or not queue.is_active:
                return []

            items = self._queue_repo.list_queue_downloads(queue_id)
            active_in_queue = sum(
                1
                for item in items
                if item.status in ACTIVE_STATUSES
                or (item.id is not None and self._dl_mgr.engine.is_running(item.id))
            )
            slots = max(0, queue.max_concurrent - active_in_queue)
            if slots == 0:
                return []

            candidates: list[DownloadEntity] = [
                item
                for item in items
                if item.status == DownloadStatus.QUEUED
                and item.id is not None
                and item.id not in self._in_dispatch_ids
                and not self._dl_mgr.engine.is_running(item.id)
            ]
            candidates.sort(key=lambda d: (-d.priority, d.queue_position, d.id or 0))

            started: list[int] = []
            for item in candidates[:slots]:
                assert item.id is not None
                self._in_dispatch_ids.add(item.id)
                try:
                    if self._dl_mgr.start_download(item.id):
                        started.append(item.id)
                finally:
                    self._in_dispatch_ids.discard(item.id)
            return started

    def process_all_active_queues(self) -> list[int]:
        started: list[int] = []
        for q in self._queue_repo.list_all():
            if q.is_active and q.id is not None:
                started.extend(self.process_queue(q.id))
        return started
