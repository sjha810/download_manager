"""Rotating logging configuration, sensitive data redaction, and diagnostics export."""

from __future__ import annotations

import json
import logging
import platform
import re
import zipfile
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from config.constants import APP_NAME, APP_VERSION

_SENSITIVE_PARAM_RE = re.compile(
    r"([?&](?:token|access_token|auth|key|apikey|api_key|sig|signature|password|secret)=)([^&\s]+)",
    re.IGNORECASE,
)
_SENSITIVE_HEADER_RE = re.compile(
    r"((?:authorization|cookie|set-cookie|x-auth-token|x-api-key)\s*[:=]\s*)([^\r\n,;]+)",
    re.IGNORECASE,
)


def redact_sensitive_text(text: str) -> str:
    """Redact sensitive query parameters and auth headers from log messages."""
    redacted = _SENSITIVE_PARAM_RE.sub(r"\1[REDACTED]", text)
    redacted = _SENSITIVE_HEADER_RE.sub(r"\1[REDACTED]", redacted)
    return redacted


class SensitiveDataFilter(logging.Filter):
    """Logging filter that scrubs credentials and tokens before writing logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        clean = redact_sensitive_text(msg)
        if clean != msg:
            record.msg = clean
            record.args = ()
        return True


def configure_logging(logs_dir: Path, *, level: str = "INFO", console: bool = False) -> Path:
    """Configure rotating file logs and return the active log file path."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = logs_dir / "fluxdm.log"

    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    # Remove previously attached FluxDM handlers to avoid duplicate lines
    for handler in list(root.handlers):
        if getattr(handler, "_fluxdm_handler", False):
            root.removeHandler(handler)
            handler.close()

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s (%(threadName)s): %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    redaction_filter = SensitiveDataFilter()

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(redaction_filter)
    file_handler._fluxdm_handler = True  # type: ignore[attr-defined]
    root.addHandler(file_handler)

    if console:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        stream_handler.addFilter(redaction_filter)
        stream_handler._fluxdm_handler = True  # type: ignore[attr-defined]
        root.addHandler(stream_handler)

    return log_file


def export_diagnostics(
    output_zip: Path,
    *,
    logs_dir: Path,
    stats: dict[str, Any],
    settings: dict[str, Any],
) -> Path:
    """Bundle sanitized logs, system metadata, and runtime stats into a zip file."""
    output_zip.parent.mkdir(parents=True, exist_ok=True)
    safe_settings = {
        k: ("[REDACTED]" if any(w in k.lower() for w in ("token", "secret", "password", "proxy"))
            and v else v)
        for k, v in settings.items()
    }
    manifest = {
        "app": APP_NAME,
        "version": APP_VERSION,
        "exported_at_utc": datetime.now(UTC).isoformat(),
        "platform": platform.platform(),
        "python_version": platform.python_version(),
        "statistics": stats,
        "settings": safe_settings,
    }
    with zipfile.ZipFile(output_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("diagnostics.json", json.dumps(manifest, indent=2, default=str))
        if logs_dir.exists():
            for log_path in sorted(logs_dir.glob("fluxdm.log*")):
                if log_path.is_file():
                    content = redact_sensitive_text(
                        log_path.read_text(encoding="utf-8", errors="replace")
                    )
                    zf.writestr(f"logs/{log_path.name}", content)
    return output_zip
