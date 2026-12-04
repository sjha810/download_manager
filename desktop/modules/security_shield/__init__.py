"""Virus/malware link shield and per-domain Site Logins vault."""

from modules.security_shield.site_logins import SiteLoginEntry, SiteLoginsManager
from modules.security_shield.virus_guard import (
    VirusScanResult,
    inspect_url_for_virus,
    scan_bytes_for_virus,
    scan_file_for_virus,
)

__all__ = [
    "SiteLoginEntry",
    "SiteLoginsManager",
    "VirusScanResult",
    "inspect_url_for_virus",
    "scan_bytes_for_virus",
    "scan_file_for_virus",
]
