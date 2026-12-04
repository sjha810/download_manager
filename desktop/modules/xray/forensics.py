"""Pre-flight magic-byte binary forensics and masquerade/spoof risk auditing."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import urlparse

from infrastructure.http_client import HttpClientConfig, build_httpx_client, open_redirected_stream

_EXECUTABLE_EXTS = frozenset({
    ".exe",
    ".msi",
    ".dll",
    ".scr",
    ".bat",
    ".cmd",
    ".ps1",
    ".vbs",
    ".js",
    ".jse",
    ".hta",
    ".com",
    ".pif",
})

_NON_EXEC_EXTS = frozenset({
    ".pdf",
    ".txt",
    ".md",
    ".csv",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
    ".bmp",
    ".svg",
    ".mp3",
    ".mp4",
    ".mkv",
    ".webm",
    ".avi",
    ".wav",
    ".flac",
    ".zip",
    ".rar",
    ".7z",
    ".tar",
    ".gz",
    ".iso",
    ".json",
    ".xml",
})


@dataclass(frozen=True, slots=True)
class ForensicAuditResult:
    """Result of pre-flight magic-byte and filename/MIME consistency inspection."""

    risk_level: str  # SAFE | CAUTION | HIGH_RISK
    magic_type: str
    detected_kind: str  # executable|script|archive|document|image|media|db|unknown
    is_remote_zip: bool
    warnings: tuple[str, ...]
    head_bytes_sampled: int


def _identify_magic(head: bytes) -> tuple[str, str]:
    """Identify true payload file signature from its leading bytes."""
    if head.startswith(b"MZ"):
        return "Windows Executable / DLL (PE)", "executable"
    if head.startswith(b"\x7fELF"):
        return "Linux / UNIX ELF Binary", "executable"
    if head[:4] in (
        b"\xfe\xed\xfa\xce",
        b"\xfe\xed\xfa\xcf",
        b"\xcf\xfa\xed\xfe",
        b"\xce\xfa\xed\xfe",
    ):
        return "macOS Mach-O Binary", "executable"
    if head.startswith(b"%PDF-"):
        return "PDF Document", "document"
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return "ZIP Archive / Package", "archive"
    if head.startswith(b"Rar!\x1a\x07"):
        return "RAR Archive", "archive"
    if head.startswith(b"7z\xbc\xaf'\x1c"):
        return "7-Zip Archive", "archive"
    if head.startswith(b"\x1f\x8b\x08"):
        return "GZIP Stream", "archive"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG Image", "image"
    if head.startswith(b"\xff\xd8\xff"):
        return "JPEG Image", "image"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "GIF Image", "image"
    if head.startswith(b"RIFF") and len(head) >= 12 and head[8:12] in (b"WEBP", b"AVI ", b"WAVE"):
        kind = "image" if head[8:12] == b"WEBP" else "media"
        return f"RIFF {head[8:12].decode('ascii', errors='ignore').strip()}", kind
    if len(head) >= 8 and head[4:8] == b"ftyp":
        return "MP4 / QuickTime Media", "media"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "Matroska / WebM Media", "media"
    if head.startswith(b"SQLite format 3\x00"):
        return "SQLite Database", "database"
    if head.startswith(b"#!"):
        return "Executable Script (Shebang)", "script"
    return "Generic / Text / Unknown", "unknown"


def audit_file_bytes(
    head_bytes: bytes,
    *,
    filename: str,
    final_url: str,
    content_type: str | None = None,
) -> ForensicAuditResult:
    """Audit leading payload bytes against declared filename, MIME type, and URL scheme."""
    magic_type, detected_kind = _identify_magic(head_bytes)
    warnings: list[str] = []
    risk_rank = 0  # 0=SAFE, 1=CAUTION, 2=HIGH_RISK

    suffixes = [s.lower() for s in PurePosixPath(filename.lower()).suffixes]
    final_ext = suffixes[-1] if suffixes else ""
    mime_lower = (content_type or "").split(";", 1)[0].strip().lower()
    scheme = urlparse(final_url).scheme.lower()

    # 1. Double-extension spoofing check (e.g., invoice.pdf.exe)
    if len(suffixes) >= 2 and final_ext in _EXECUTABLE_EXTS and suffixes[-2] in _NON_EXEC_EXTS:
        warnings.append(
            f"Double extension spoofing detected ('{''.join(suffixes[-2:])}'): "
            "disguised executable filename."
        )
        risk_rank = max(risk_rank, 2)

    # 2. Magic-byte vs filename/MIME spoofing check
    claims_non_exec = (final_ext in _NON_EXEC_EXTS) or mime_lower.startswith(
        ("image/", "video/", "audio/", "text/", "application/pdf")
    )
    if detected_kind in ("executable", "script") and claims_non_exec:
        warnings.append(
            f"Type spoofing detected: target masquerades as '{filename}' "
            f"({mime_lower or 'unknown MIME'}), but actual magic bytes match {magic_type}."
        )
        risk_rank = max(risk_rank, 2)

    # 3. Direct executable/script risk & unencrypted HTTP transfer check
    if final_ext in _EXECUTABLE_EXTS or detected_kind in ("executable", "script"):
        if risk_rank < 2:
            warnings.append(f"Executable payload ({magic_type}): verify publisher & checksum.")
            risk_rank = max(risk_rank, 1)
        if scheme == "http":
            warnings.append("Downloaded over unencrypted HTTP (vulnerable to MITM tampering).")
            risk_rank = max(risk_rank, 2 if risk_rank == 2 else 1)

    is_zip = detected_kind == "archive" and "ZIP" in magic_type or final_ext == ".zip"
    risk_label = ("SAFE", "CAUTION", "HIGH_RISK")[risk_rank]

    return ForensicAuditResult(
        risk_level=risk_label,
        magic_type=magic_type,
        detected_kind=detected_kind,
        is_remote_zip=is_zip,
        warnings=tuple(warnings),
        head_bytes_sampled=len(head_bytes),
    )


def fetch_head_bytes(
    url: str,
    cfg: HttpClientConfig,
    *,
    num_bytes: int = 64,
    extra_headers: dict[str, str] | None = None,
) -> bytes:
    """Safely fetch up to `num_bytes` leading bytes using a tiny Range request."""
    headers = dict(extra_headers or {})
    headers["Range"] = f"bytes=0-{max(0, num_bytes - 1)}"
    with (
        build_httpx_client(cfg) as client,
        open_redirected_stream(
            client,
            url,
            headers=headers,
            allow_private_network=cfg.allow_private_network,
            max_redirects=cfg.max_redirects,
        ) as resp,
    ):
        collected = bytearray()
        for chunk in resp.iter_bytes(num_bytes):
            collected.extend(chunk)
            if len(collected) >= num_bytes:
                break
        return bytes(collected[:num_bytes])
