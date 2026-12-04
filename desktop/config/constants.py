"""Application constants and default configuration values for FluxDM."""

from __future__ import annotations

from pathlib import Path

APP_NAME = "FluxDM"
APP_DISPLAY_NAME = "FluxDM Download Manager"
APP_VERSION = "1.0.0"
APP_AUTHOR = "FluxDM"
NATIVE_HOST_NAME = "com.fluxdm.native_host"
PROTOCOL_VERSION = "1.0"

# Default directory paths (relative to user home / AppData at runtime)
DEFAULT_APP_DIR_NAME = ".fluxdm"
DEFAULT_DOWNLOADS_DIR_NAME = "Downloads"
DEFAULT_TEMP_DIR_NAME = "temp"
DEFAULT_LOGS_DIR_NAME = "logs"
DEFAULT_BACKUPS_DIR_NAME = "backups"
DEFAULT_DB_FILENAME = "fluxdm.db"

# Engine defaults (all configurable via AppSettings)
DEFAULT_MAX_SEGMENTS = 8
DEFAULT_MIN_SEGMENT_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB
DEFAULT_MAX_CONCURRENT_DOWNLOADS = 3
DEFAULT_CHUNK_SIZE_BYTES = 1024 * 1024  # 1 MB
DEFAULT_STREAM_READ_CHUNK_BYTES = 64 * 1024  # 64 KB
DEFAULT_REQUEST_TIMEOUT_SECONDS = 30.0
DEFAULT_CONNECT_TIMEOUT_SECONDS = 15.0
DEFAULT_MAX_RETRIES = 5
DEFAULT_RETRY_BASE_DELAY_SECONDS = 1.5
DEFAULT_RETRY_MAX_DELAY_SECONDS = 60.0
DEFAULT_UI_REFRESH_INTERVAL_MS = 250
DEFAULT_DB_PROGRESS_FLUSH_INTERVAL_SEC = 0.5
DEFAULT_MAX_DOWNLOAD_SIZE_BYTES = 100 * 1024 * 1024 * 1024  # 100 GB safety cap

# Native messaging limits
MAX_NATIVE_MESSAGE_BYTES = 1024 * 1024  # 1 MB per Chrome/Firefox Native Messaging spec
DEFAULT_LOCAL_API_HOST = "127.0.0.1"
DEFAULT_LOCAL_API_PORT = 47832

# Default categories
DEFAULT_CATEGORIES: tuple[dict[str, object], ...] = (
    {
        "name": "Documents",
        "subfolder": "Documents",
        "extensions": [
            ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
            ".txt", ".rtf", ".csv", ".odt", ".ods", ".odp", ".md", ".epub",
        ],
    },
    {
        "name": "Images",
        "subfolder": "Images",
        "extensions": [
            ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg",
            ".ico", ".tif", ".tiff", ".heic", ".avif",
        ],
    },
    {
        "name": "Videos",
        "subfolder": "Videos",
        "extensions": [
            ".mp4", ".mkv", ".webm", ".avi", ".mov", ".wmv", ".flv",
            ".m4v", ".mpeg", ".mpg", ".m3u8", ".ts",
        ],
    },
    {
        "name": "Music",
        "subfolder": "Music",
        "extensions": [
            ".mp3", ".flac", ".wav", ".aac", ".ogg", ".opus", ".m4a",
            ".wma", ".alac",
        ],
    },
    {
        "name": "Archives",
        "subfolder": "Archives",
        "extensions": [
            ".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz",
            ".zst", ".iso", ".cab",
        ],
    },
    {
        "name": "Software",
        "subfolder": "Software",
        "extensions": [
            ".exe", ".msi", ".msix", ".appx", ".dmg", ".pkg", ".deb",
            ".rpm", ".appimage", ".apk", ".bat", ".ps1",
        ],
    },
    {
        "name": "Other",
        "subfolder": "Other",
        "extensions": [],
    },
)


def get_default_base_dir() -> Path:
    """Return the default application data directory path."""
    return Path.home() / DEFAULT_APP_DIR_NAME
