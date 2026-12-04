"""Virus, Malware-Link, EICAR, Spoof-Dropper, and Windows Defender Shield."""

from __future__ import annotations

import ipaddress
import logging
import os
import platform
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlparse

from modules.xray.forensics import audit_file_bytes

# Standard harmless EICAR test virus signature used by antivirus engines worldwide
_EICAR_SIG = (
    b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
)

_HIGH_RISK_DROPPER_EXTS = frozenset({
    ".scr",
    ".pif",
    ".hta",
    ".vbs",
    ".vbe",
    ".jse",
    ".wsf",
    ".wsh",
    ".cpl",
    ".lnk",
})

_BINARY_EXTS = frozenset({".exe", ".msi", ".dll", ".bat", ".cmd", ".ps1", ".com"})
_NON_EXEC_EXTS = frozenset({
    ".pdf", ".txt", ".md", ".csv", ".doc", ".docx", ".xls", ".xlsx",
    ".ppt", ".pptx", ".jpg", ".jpeg", ".png", ".gif", ".webp",
    ".mp3", ".mp4", ".mkv", ".webm", ".zip", ".rar", ".7z", ".iso",
})
_BLOCKED_VIRUS_HOST_KEYWORDS = (
    "eicar.org",
    "malware.",
    "ransomware.",
    "trojan.",
    "phishing.",
    "virus-drop.",
)
_BLOCKED_VIRUS_FILENAMES = frozenset({
    "eicar.com",
    "eicar.com.txt",
    "eicar_com.zip",
    "eicarcom2.zip",
})
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class VirusScanResult:
    """Outcome of URL, byte-stream, or file-level malware inspection."""

    clean: bool
    threat_name: str | None
    reason: str
    scanner: str = "fluxdm-shield"


def inspect_url_for_virus(
    url: str, *, custom_blocked_domains: frozenset[str] = frozenset()
) -> VirusScanResult:
    """Block malicious, dropper, spoofed double-extension, or known virus links pre-transfer."""
    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()
    if scheme in {"javascript", "vbscript", "ms-msdt", "search-ms", "hcp", "shell"}:
        return VirusScanResult(
            clean=False,
            threat_name="UnsafeScriptURI",
            reason=f"Blocked dangerous protocol scheme '{scheme}:'.",
        )

    if scheme == "data":
        lower_u = url.lower()
        if "text/html" in lower_u or "x-msdownload" in lower_u or "x-dosexec" in lower_u:
            return VirusScanResult(
                clean=False,
                threat_name="MaliciousDataURI",
                reason="Blocked potentially malicious HTML/executable data: URI.",
            )
        return VirusScanResult(clean=True, threat_name=None, reason="Clean data: URI.")

    host = (parsed.hostname or "").strip().lower()
    leaf = PurePosixPath(unquote(parsed.path)).name.lower()

    if leaf in _BLOCKED_VIRUS_FILENAMES or "eicar" in leaf:
        return VirusScanResult(
            clean=False,
            threat_name="EICAR.Test.VirusLink",
            reason=f"Blocked known virus test payload link '{leaf}'.",
        )

    if any(kw in host for kw in _BLOCKED_VIRUS_HOST_KEYWORDS) or host in custom_blocked_domains:
        return VirusScanResult(
            clean=False,
            threat_name="ThreatDomainBlocklist",
            reason=f"Blocked download from flagged malware/virus host '{host}'.",
        )

    suffixes = [s.lower() for s in PurePosixPath(leaf).suffixes]
    final_ext = suffixes[-1] if suffixes else ""
    if final_ext in _HIGH_RISK_DROPPER_EXTS:
        return VirusScanResult(
            clean=False,
            threat_name="HighRiskDropperExtension",
            reason=f"Blocked high-risk script/dropper extension '{final_ext}'.",
        )

    if len(suffixes) >= 2 and final_ext in _BINARY_EXTS and suffixes[-2] in _NON_EXEC_EXTS:
        return VirusScanResult(
            clean=False,
            threat_name="DoubleExtensionTrojanLure",
            reason=(
                f"Blocked virus masquerade filename '{leaf}' "
                f"(double extension '{''.join(suffixes[-2:])}')."
            ),
        )

    # Raw non-loopback IP address serving an executable binary directly
    if final_ext in _BINARY_EXTS and host:
        try:
            ip_obj = ipaddress.ip_address(host)
            if not ip_obj.is_loopback:
                return VirusScanResult(
                    clean=False,
                    threat_name="RawIPExecutableDropper",
                    reason=f"Blocked raw IP executable dropper '{host}/{leaf}'.",
                )
        except ValueError:
            if host.startswith("xn--"):
                return VirusScanResult(
                    clean=False,
                    threat_name="IDNHomographExecutable",
                    reason=f"Blocked Punycode IDN executable download from '{host}'.",
                )

    return VirusScanResult(clean=True, threat_name=None, reason="No URL virus indicators found.")


def scan_bytes_for_virus(
    data: bytes,
    *,
    filename: str = "download.bin",
    url: str = "",
    content_type: str | None = None,
) -> VirusScanResult:
    """Inspect initial or in-memory bytes for EICAR signature and executable spoofing."""
    if _EICAR_SIG in data:
        return VirusScanResult(
            clean=False,
            threat_name="EICAR.Test.Signature",
            reason="Detected EICAR antivirus virus signature in payload bytes.",
            scanner="fluxdm-eicar",
        )

    if filename and url:
        audit = audit_file_bytes(
            data[:64],
            filename=filename,
            final_url=url,
            content_type=content_type,
        )
        if audit.risk_level == "HIGH_RISK" and any("spoofing" in w.lower() for w in audit.warnings):
            return VirusScanResult(
                clean=False,
                threat_name="Trojan.BinarySpoof",
                reason=audit.warnings[0],
                scanner="fluxdm-forensics",
            )

    return VirusScanResult(clean=True, threat_name=None, reason="Payload bytes clean.")


def _find_defender_cli() -> Path | None:
    if platform.system() != "Windows":
        return None
    pf = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
    candidate = pf / "Windows Defender" / "MpCmdRun.exe"
    return candidate if candidate.is_file() else None


def scan_file_for_virus(
    file_path: Path,
    *,
    use_defender: bool = True,
    quarantine_on_detect: bool = True,
) -> VirusScanResult:
    """Scan a downloaded file for EICAR signatures and optionally Windows Defender."""
    target = file_path.resolve()
    if not target.is_file():
        return VirusScanResult(clean=True, threat_name=None, reason="File missing; skipped.")

    # 1. Streaming EICAR check with cross-chunk overlap
    tail = b""
    sig_len = len(_EICAR_SIG)
    found_eicar = False
    try:
        with target.open("rb") as fh:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                window = tail + chunk
                if _EICAR_SIG in window:
                    found_eicar = True
                    break
                tail = window[-sig_len:]
    except FileNotFoundError:
        return VirusScanResult(
            clean=True, threat_name=None, reason="File moved or missing during scan; skipped."
        )
    except OSError as exc:
        return VirusScanResult(
            clean=False,
            threat_name="HostAntivirus.Blocked",
            reason=f"Host OS or antivirus blocked read access to downloaded file ({exc}).",
            scanner="os-av",
        )

    if found_eicar:
        if quarantine_on_detect:
            target.unlink(missing_ok=True)
        return VirusScanResult(
            clean=False,
            threat_name="EICAR.Test.File",
            reason="EICAR virus signature detected; file removed.",
            scanner="fluxdm-eicar",
        )

    # 2. Optional Windows Defender MpCmdRun scan (requires resolved path; ignore CmdTool errors)
    if use_defender and target.is_file():
        defender = _find_defender_cli()
        if defender is not None:
            try:
                proc = subprocess.run(  # noqa: S603
                    [str(defender), "-Scan", "-ScanType", "3", "-File", str(target)],
                    capture_output=True,
                    text=True,
                    timeout=20,
                    check=False,
                )
                combined = f"{proc.stdout}\n{proc.stderr}".lower()
                is_tool_error = "cmdtool: failed" in combined
                if proc.returncode == 2 and not is_tool_error:
                    if quarantine_on_detect:
                        target.unlink(missing_ok=True)
                    return VirusScanResult(
                        clean=False,
                        threat_name="WindowsDefender.Threat",
                        reason="Windows Defender flagged downloaded file as malicious; removed.",
                        scanner="windows-defender",
                    )
                if is_tool_error:
                    logger.debug("Windows Defender CmdTool scan skipped: %s", combined.strip())
            except Exception as exc:
                logger.debug("Windows Defender scan skipped: %s", exc)

    return VirusScanResult(clean=True, threat_name=None, reason="File passed virus scan.")
