"""Default settings catalog and typed settings helper."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from config.constants import (
    DEFAULT_CHUNK_SIZE_BYTES,
    DEFAULT_CONNECT_TIMEOUT_SECONDS,
    DEFAULT_MAX_CONCURRENT_DOWNLOADS,
    DEFAULT_MAX_DOWNLOAD_SIZE_BYTES,
    DEFAULT_MAX_RETRIES,
    DEFAULT_MAX_SEGMENTS,
    DEFAULT_MIN_SEGMENT_SIZE_BYTES,
    DEFAULT_REQUEST_TIMEOUT_SECONDS,
    DEFAULT_RETRY_BASE_DELAY_SECONDS,
    DEFAULT_RETRY_MAX_DELAY_SECONDS,
    DEFAULT_UI_REFRESH_INTERVAL_MS,
)


@dataclass
class AppConfig:
    """Typed application configuration persisted in AppSettings."""

    # General
    default_download_dir: str = field(
        default_factory=lambda: str(Path.home() / "Downloads" / "FluxDM")
    )
    temp_dir: str = field(
        default_factory=lambda: str(Path.home() / ".fluxdm" / "temp")
    )
    backup_dir: str = field(
        default_factory=lambda: str(Path.home() / ".fluxdm" / "backups")
    )
    logs_dir: str = field(
        default_factory=lambda: str(Path.home() / ".fluxdm" / "logs")
    )
    minimize_to_tray: bool = True
    start_with_windows: bool = False
    start_minimized: bool = False
    auto_resume_on_startup: bool = True
    language: str = "en"

    # Downloads
    max_concurrent_downloads: int = DEFAULT_MAX_CONCURRENT_DOWNLOADS
    max_segments: int = DEFAULT_MAX_SEGMENTS
    min_segment_size_bytes: int = DEFAULT_MIN_SEGMENT_SIZE_BYTES
    chunk_size_bytes: int = DEFAULT_CHUNK_SIZE_BYTES
    max_retries: int = DEFAULT_MAX_RETRIES
    default_category: str = "Other"
    duplicate_action: str = "rename"  # rename | overwrite | skip | ask
    max_download_size_bytes: int = DEFAULT_MAX_DOWNLOAD_SIZE_BYTES
    categorize_into_subfolders: bool = True
    auto_extract_archives: bool = False

    # Network
    global_bandwidth_limit_kbps: int = 0  # 0 = unlimited
    per_download_bandwidth_limit_kbps: int = 0  # 0 = unlimited
    request_timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT_SECONDS
    connect_timeout_seconds: float = DEFAULT_CONNECT_TIMEOUT_SECONDS
    retry_base_delay_seconds: float = DEFAULT_RETRY_BASE_DELAY_SECONDS
    retry_max_delay_seconds: float = DEFAULT_RETRY_MAX_DELAY_SECONDS
    proxy_enabled: bool = False
    proxy_url: str = ""
    verify_ssl: bool = True
    allow_private_network_urls: bool = False

    # Appearance
    theme_mode: str = "dark"  # dark | light
    glass_effect: bool = True
    window_opacity: float = 0.96
    theme_name_dark: str = "darkly"
    theme_name_light: str = "flatly"
    font_scale: float = 1.0
    ui_refresh_interval_ms: int = DEFAULT_UI_REFRESH_INTERVAL_MS
    visible_columns: list[str] = field(
        default_factory=lambda: [
            "filename",
            "file_size",
            "downloaded_size",
            "progress",
            "speed",
            "eta",
            "status",
            "category",
            "created_at",
        ]
    )

    # Notifications & Post-Queue Actions
    notify_on_complete: bool = True
    notify_on_fail: bool = True
    notify_on_queue_complete: bool = True
    notify_on_scheduled: bool = True
    popup_on_download_start: bool = True
    on_queue_complete_action: str = "none"  # none | notify | exit | sleep | shutdown

    # Security Shield
    block_virus_links: bool = True
    scan_completed_with_antivirus: bool = True

    # Scheduler / Power
    pause_on_battery: bool = False
    min_battery_percent: int = 20

    # Advanced
    log_level: str = "INFO"
    history_retention_days: int = 90
    auto_pair_extensions: bool = True
    enable_local_api_fallback: bool = False
    local_api_port: int = 47832

    def to_dict(self) -> dict[str, Any]:
        """Convert config to plain JSON-serializable dictionary."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppConfig:
        """Create AppConfig from a dictionary, ignoring unknown keys safely."""
        defaults = cls()
        valid_fields = defaults.__dataclass_fields__
        kwargs: dict[str, Any] = {}
        for key, value in data.items():
            if key in valid_fields:
                kwargs[key] = value
        return cls(**kwargs)
