"""Pure domain entities and value objects for FluxDM."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from domain.enums import (
    ConnectionStatus,
    DownloadStatus,
    RecurrenceType,
    SegmentStatus,
    TransferStatus,
)


@dataclass(slots=True)
class DownloadSegmentEntity:
    """Represents a byte-range segment of a download."""

    id: int | None
    download_id: int
    segment_index: int
    start_byte: int
    end_byte: int
    downloaded_bytes: int = 0
    temporary_file: str = ""
    status: SegmentStatus = SegmentStatus.PENDING

    @property
    def total_bytes(self) -> int:
        """Total byte length of this segment (inclusive end_byte)."""
        if self.end_byte < self.start_byte:
            return 0
        return (self.end_byte - self.start_byte) + 1

    @property
    def remaining_bytes(self) -> int:
        """Remaining bytes needed to finish this segment."""
        return max(0, self.total_bytes - self.downloaded_bytes)

    @property
    def next_byte(self) -> int:
        """Next absolute byte offset to request on resume."""
        return self.start_byte + self.downloaded_bytes


@dataclass(slots=True)
class DownloadEntity:
    """Domain representation of a download item."""

    id: int | None
    url: str
    filename: str
    save_path: str
    file_size: int = 0
    downloaded_size: int = 0
    progress: float = 0.0
    status: DownloadStatus = DownloadStatus.QUEUED
    speed: float = 0.0
    category_id: int | None = None
    category_name: str = "Other"
    queue_id: int | None = None
    queue_position: int = 0
    priority: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None
    completed_at: datetime | None = None
    etag: str | None = None
    last_modified: str | None = None
    supports_resume: bool = False
    supports_ranges: bool = False
    error_message: str | None = None
    mime_type: str | None = None
    referer: str | None = None
    bandwidth_limit_kbps: int = 0
    retry_count: int = 0
    is_video: bool = False
    eta_seconds: float | None = None
    segments: list[DownloadSegmentEntity] = field(default_factory=list)


@dataclass(slots=True)
class CategoryEntity:
    """Download file category configuration."""

    id: int | None
    name: str
    destination_path: str
    extensions: list[str] = field(default_factory=list)


@dataclass(slots=True)
class QueueEntity:
    """Download queue entity."""

    id: int | None
    name: str
    priority: int = 0
    is_active: bool = False
    max_concurrent: int = 3


@dataclass(slots=True)
class ScheduleEntity:
    """Download schedule entry."""

    id: int | None
    download_id: int
    scheduled_time: datetime
    recurrence: RecurrenceType = RecurrenceType.ONCE
    window_start: str | None = None
    window_end: str | None = None
    enabled: bool = True
    last_run_at: datetime | None = None


@dataclass(slots=True)
class BrowserIntegrationEntity:
    """Browser extension integration metadata."""

    id: int | None
    browser_name: str
    extension_id: str | None = None
    connection_status: ConnectionStatus = ConnectionStatus.DISCONNECTED
    paired_at: datetime | None = None
    last_connected_at: datetime | None = None
    enabled: bool = True


@dataclass(slots=True)
class BrowserTransferEntity:
    """Record of a download handoff initiated by a browser extension."""

    id: int | None
    browser_integration_id: int
    download_id: int | None
    requested_url: str
    source_page: str | None = None
    transfer_status: TransferStatus = TransferStatus.PENDING
    error_message: str | None = None
    created_at: datetime | None = None


@dataclass(slots=True)
class ProbeResult:
    """HTTP probe response metadata for a target download URL."""

    final_url: str
    status_code: int
    content_length: int | None
    accept_ranges: bool
    etag: str | None
    last_modified: str | None
    content_disposition: str | None
    content_type: str | None
    suggested_filename: str | None


@dataclass(slots=True)
class ProgressSnapshot:
    """Thread-safe progress payload emitted by the download engine."""

    download_id: int
    status: DownloadStatus
    downloaded_size: int
    file_size: int
    progress: float
    speed_bps: float
    eta_seconds: float | None
    error_message: str | None = None
    active_segments: int = 0
