"""Security validation utilities: URL/SSRF checks, filename sanitization, path safety."""

from __future__ import annotations

import ipaddress
import re
import shutil
import socket
from pathlib import Path
from urllib.parse import unquote, urlparse

from domain.enums import DuplicateAction
from domain.exceptions import DiskSpaceError, PathTraversalError, UnsafeUrlError
from infrastructure.logging_setup import redact_sensitive_text

_ALLOWED_SCHEMES = frozenset({"http", "https", "ftp", "ftps", "data"})
_WINDOWS_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_RESERVED_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
})
_RFC5987_RE = re.compile(r"filename\*\s*=\s*([^']*)'[^']*?'([^;\r\n]+)", re.IGNORECASE)
_BASIC_CD_RE = re.compile(r'filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;\r\n]+)', re.IGNORECASE)

SAFE_PASSTHROUGH_HEADERS = frozenset({
    "referer",
    "user-agent",
    "accept",
    "accept-language",
})


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_download_url(
    url: str,
    *,
    allow_private_network: bool = False,
    block_virus_links: bool = True,
) -> str:
    """Validate universal download URLs (HTTP/HTTPS/FTP/FTPS/data) & block virus/SSRF threats."""
    if not isinstance(url, str):
        raise UnsafeUrlError("URL must be a string.")
    cleaned = url.strip()
    if not cleaned or len(cleaned) > 65536:
        raise UnsafeUrlError("URL is empty or exceeds maximum allowed length.")

    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise UnsafeUrlError(
            f"Unsupported URL scheme '{parsed.scheme}'. Supported: HTTP, HTTPS, FTP, FTPS, data."
        )

    if block_virus_links:
        from modules.security_shield.virus_guard import inspect_url_for_virus

        scan = inspect_url_for_virus(cleaned)
        if not scan.clean:
            raise UnsafeUrlError(f"[{scan.threat_name}] {scan.reason}")

    if scheme == "data":
        if "," not in cleaned:
            raise UnsafeUrlError("Malformed data: URI (missing payload comma separator).")
        return cleaned

    if len(cleaned) > 4096:
        raise UnsafeUrlError("URL exceeds maximum allowed length (4096).")

    if not parsed.netloc or not parsed.hostname:
        raise UnsafeUrlError("URL is missing a valid hostname.")

    if scheme in {"http", "https"} and (parsed.username or parsed.password):
        raise UnsafeUrlError("URLs containing embedded credentials are not permitted.")

    hostname = parsed.hostname.strip().lower()
    if not allow_private_network:
        if hostname in {"localhost", "localhost.localdomain"} or hostname.endswith(".local"):
            raise UnsafeUrlError(f"Local/internal hostname '{hostname}' is blocked for security.")
        try:
            ip_obj = ipaddress.ip_address(hostname)
            if _is_disallowed_ip(ip_obj):
                raise UnsafeUrlError(
                    f"Private or loopback IP '{hostname}' is blocked (SSRF guard)."
                )
        except ValueError:
            # Resolve DNS to prevent DNS rebinding / internal IP aliases when resolvable
            try:
                default_ports = {"https": 443, "http": 80, "ftp": 21, "ftps": 21}
                port = parsed.port or default_ports.get(scheme, 80)
                infos = socket.getaddrinfo(hostname, port)
                for info in infos:
                    addr = str(info[4][0]).split("%")[0]
                    resolved_ip = ipaddress.ip_address(addr)
                    if _is_disallowed_ip(resolved_ip):
                        raise UnsafeUrlError(
                            f"Hostname '{hostname}' resolves to restricted IP '{resolved_ip}'."
                        )
            except socket.gaierror:
                # Let HTTP client report DNS failure cleanly if offline or unreachable
                pass

    return cleaned


def sanitize_filename(name: str | None, *, fallback: str = "download.bin") -> str:
    """Sanitize a filename safely for Windows/POSIX while preserving Unicode characters."""
    if not name:
        return fallback

    # Take basename only in case a path was supplied
    candidate = unquote(name).replace("\\", "/").split("/")[-1]
    candidate = _WINDOWS_INVALID_CHARS.sub("_", candidate).strip(" .")
    if not candidate:
        return fallback

    path_obj = Path(candidate)
    stem = path_obj.stem
    suffix = path_obj.suffix

    if stem.upper() in _WINDOWS_RESERVED_NAMES:
        stem = f"_{stem}"

    # Truncate overly long stems while keeping extension intact
    max_len = 200
    if len(stem) + len(suffix) > max_len:
        stem = stem[: max(1, max_len - len(suffix))]

    result = f"{stem}{suffix}".strip(" .")
    return result or fallback


def parse_content_disposition_filename(header: str | None) -> str | None:
    """Extract and sanitize filename from HTTP Content-Disposition header."""
    if not header:
        return None
    rfc_match = _RFC5987_RE.search(header)
    if rfc_match:
        encoding = rfc_match.group(1) or "utf-8"
        raw_val = rfc_match.group(2).strip().strip('"')
        try:
            decoded = unquote(raw_val, encoding=encoding)
        except LookupError:
            decoded = unquote(raw_val, encoding="utf-8")
        return sanitize_filename(decoded)

    basic_match = _BASIC_CD_RE.search(header)
    if basic_match:
        raw_val = (basic_match.group(1) or basic_match.group(2) or "").strip()
        return sanitize_filename(raw_val)
    return None


def derive_filename_from_url(url: str, *, fallback: str = "download.bin") -> str:
    """Derive a sanitized filename from a URL path."""
    parsed = urlparse(url)
    leaf = Path(unquote(parsed.path)).name
    return sanitize_filename(leaf, fallback=fallback)


def validate_destination_path(
    destination_dir: Path,
    filename: str,
    *,
    allowed_root: Path | None = None,
) -> Path:
    """Ensure final file path resolves inside destination_dir without traversal."""
    safe_name = sanitize_filename(filename)
    base_dir = destination_dir.resolve()
    target = (base_dir / safe_name).resolve()

    if target.parent != base_dir:
        raise PathTraversalError(f"Path traversal detected for filename '{filename}'.")

    if allowed_root is not None:
        root_resolved = allowed_root.resolve()
        try:
            target.relative_to(root_resolved)
        except ValueError as exc:
            raise PathTraversalError(
                f"Destination '{target}' escapes allowed root '{root_resolved}'."
            ) from exc

    return target


def resolve_duplicate_path(target_path: Path, action: DuplicateAction) -> Path | None:
    """Resolve destination path collision according to configured duplicate policy."""
    if not target_path.exists():
        return target_path
    if action == DuplicateAction.OVERWRITE:
        return target_path
    if action == DuplicateAction.SKIP:
        return None

    stem = target_path.stem
    suffix = target_path.suffix
    parent = target_path.parent
    counter = 1
    while True:
        candidate = parent / f"{stem} ({counter}){suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def check_disk_space(
    target_dir: Path, required_bytes: int, *, margin_bytes: int = 1024 * 1024
) -> None:
    """Verify sufficient free disk space before starting or allocating a download."""
    if required_bytes <= 0:
        return
    probe_dir = target_dir
    while not probe_dir.exists() and probe_dir.parent != probe_dir:
        probe_dir = probe_dir.parent
    usage = shutil.disk_usage(probe_dir)
    if usage.free < (required_bytes + margin_bytes):
        raise DiskSpaceError(
            f"Insufficient disk space in '{probe_dir}': "
            f"required {required_bytes} bytes, available {usage.free} bytes."
        )


def filter_safe_headers(headers: dict[str, str] | None) -> dict[str, str]:
    """Allow only safe, non-privileged request headers from external callers."""
    if not headers:
        return {}
    clean: dict[str, str] = {}
    for key, value in headers.items():
        lk = key.strip().lower()
        if lk in SAFE_PASSTHROUGH_HEADERS and isinstance(value, str):
            clean[key.strip()] = value.replace("\r", "").replace("\n", "")[:2048]
    return clean


def redact_url(url: str) -> str:
    """Return URL with sensitive query parameters redacted for safe logging."""
    return redact_sensitive_text(url)
