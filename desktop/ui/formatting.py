"""Human-readable formatting helpers for UI presentation."""

from __future__ import annotations

from datetime import datetime


def format_bytes(num_bytes: int | float) -> str:
    """Format byte count using binary IEC units (B, KB, MB, GB)."""
    val = float(max(0.0, num_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{int(val)} {unit}" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{val:.1f} TB"


def format_speed(bps: float) -> str:
    """Format transfer speed in bytes/sec."""
    if bps <= 0.5:
        return "0 B/s"
    return f"{format_bytes(bps)}/s"


def format_eta(seconds: float | None) -> str:
    """Format ETA seconds into hh:mm:ss or mm:ss."""
    if seconds is None or seconds < 0 or seconds > 86400 * 30:
        return "--"
    total = int(seconds)
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs:d}h {mins:02d}m {secs:02d}s"
    if mins > 0:
        return f"{mins:d}m {secs:02d}s"
    return f"{secs:d}s"


def format_datetime(dt: datetime | None) -> str:
    """Format timestamp concisely for table display."""
    if dt is None:
        return "--"
    return dt.strftime("%Y-%m-%d %H:%M")
