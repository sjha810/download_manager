"""Download state transition rules and lifecycle guards."""

from __future__ import annotations

from domain.enums import DownloadStatus
from domain.exceptions import StateTransitionError

ALLOWED_DOWNLOAD_TRANSITIONS: dict[DownloadStatus, frozenset[DownloadStatus]] = {
    DownloadStatus.QUEUED: frozenset({
        DownloadStatus.PROBING,
        DownloadStatus.DOWNLOADING,
        DownloadStatus.PAUSED,
        DownloadStatus.SCHEDULED,
        DownloadStatus.FAILED,
        DownloadStatus.TRASHED,
    }),
    DownloadStatus.SCHEDULED: frozenset({
        DownloadStatus.QUEUED,
        DownloadStatus.PROBING,
        DownloadStatus.PAUSED,
        DownloadStatus.FAILED,
        DownloadStatus.TRASHED,
    }),
    DownloadStatus.PROBING: frozenset({
        DownloadStatus.DOWNLOADING,
        DownloadStatus.PAUSED,
        DownloadStatus.RETRYING,
        DownloadStatus.FAILED,
        DownloadStatus.QUEUED,
        DownloadStatus.TRASHED,
    }),
    DownloadStatus.DOWNLOADING: frozenset({
        DownloadStatus.PAUSED,
        DownloadStatus.RETRYING,
        DownloadStatus.MERGING,
        DownloadStatus.COMPLETED,
        DownloadStatus.FAILED,
        DownloadStatus.QUEUED,
        DownloadStatus.TRASHED,
    }),
    DownloadStatus.RETRYING: frozenset({
        DownloadStatus.PROBING,
        DownloadStatus.DOWNLOADING,
        DownloadStatus.PAUSED,
        DownloadStatus.FAILED,
        DownloadStatus.QUEUED,
        DownloadStatus.TRASHED,
    }),
    DownloadStatus.MERGING: frozenset({
        DownloadStatus.COMPLETED,
        DownloadStatus.RETRYING,
        DownloadStatus.FAILED,
        DownloadStatus.PAUSED,
        DownloadStatus.TRASHED,
    }),
    DownloadStatus.PAUSED: frozenset({
        DownloadStatus.QUEUED,
        DownloadStatus.PROBING,
        DownloadStatus.SCHEDULED,
        DownloadStatus.FAILED,
        DownloadStatus.TRASHED,
    }),
    DownloadStatus.FAILED: frozenset({
        DownloadStatus.QUEUED,
        DownloadStatus.PROBING,
        DownloadStatus.SCHEDULED,
        DownloadStatus.TRASHED,
    }),
    DownloadStatus.COMPLETED: frozenset({
        DownloadStatus.QUEUED,  # re-download
        DownloadStatus.TRASHED,
    }),
    DownloadStatus.TRASHED: frozenset({
        DownloadStatus.QUEUED,
        DownloadStatus.PAUSED,
        DownloadStatus.COMPLETED,
        DownloadStatus.FAILED,
    }),
}

ACTIVE_STATUSES: frozenset[DownloadStatus] = frozenset({
    DownloadStatus.PROBING,
    DownloadStatus.DOWNLOADING,
    DownloadStatus.RETRYING,
    DownloadStatus.MERGING,
})

PAUSABLE_STATUSES: frozenset[DownloadStatus] = frozenset({
    DownloadStatus.QUEUED,
    DownloadStatus.PROBING,
    DownloadStatus.DOWNLOADING,
    DownloadStatus.RETRYING,
    DownloadStatus.SCHEDULED,
})

RESUMABLE_STATUSES: frozenset[DownloadStatus] = frozenset({
    DownloadStatus.PAUSED,
    DownloadStatus.FAILED,
})


def validate_transition(current: DownloadStatus, target: DownloadStatus) -> None:
    """Validate that moving from current to target state is allowed."""
    if current == target:
        return
    allowed = ALLOWED_DOWNLOAD_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        raise StateTransitionError(
            f"Invalid download state transition: {current.value} -> {target.value}"
        )


def can_pause(status: DownloadStatus) -> bool:
    """Return True if a download in this state can be paused."""
    return status in PAUSABLE_STATUSES


def can_resume(status: DownloadStatus) -> bool:
    """Return True if a download in this state can be resumed or retried."""
    return status in RESUMABLE_STATUSES


def is_active(status: DownloadStatus) -> bool:
    """Return True if a download worker is actively processing this item."""
    return status in ACTIVE_STATUSES
