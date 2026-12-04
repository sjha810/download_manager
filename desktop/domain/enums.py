"""Domain enumerations for FluxDM."""

from __future__ import annotations

from enum import StrEnum


class DownloadStatus(StrEnum):
    """Lifecycle states for a download task."""

    QUEUED = "queued"
    PROBING = "probing"
    DOWNLOADING = "downloading"
    PAUSED = "paused"
    RETRYING = "retrying"
    MERGING = "merging"
    COMPLETED = "completed"
    FAILED = "failed"
    SCHEDULED = "scheduled"
    TRASHED = "trashed"


class SegmentStatus(StrEnum):
    """Lifecycle states for an individual byte-range segment."""

    PENDING = "pending"
    DOWNLOADING = "downloading"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"


class RecurrenceType(StrEnum):
    """Supported schedule recurrence patterns."""

    ONCE = "once"
    DAILY = "daily"
    WEEKLY = "weekly"
    WINDOW = "window"


class BrowserName(StrEnum):
    """Supported browser integrations."""

    CHROME = "chrome"
    EDGE = "edge"
    FIREFOX = "firefox"
    BRAVE = "brave"
    CHROMIUM = "chromium"


class ConnectionStatus(StrEnum):
    """Pairing and connection states for browser extensions."""

    DISCONNECTED = "disconnected"
    PAIRED = "paired"
    CONNECTED = "connected"
    REVOKED = "revoked"
    ERROR = "error"


class TransferStatus(StrEnum):
    """Status of a browser-to-desktop download handoff."""

    PENDING = "pending"
    ACCEPTED = "accepted"
    DOWNLOADING = "downloading"
    COMPLETED = "completed"
    FAILED = "failed"
    REJECTED = "rejected"


class DuplicateAction(StrEnum):
    """Policy when a destination file already exists."""

    RENAME = "rename"
    OVERWRITE = "overwrite"
    SKIP = "skip"
