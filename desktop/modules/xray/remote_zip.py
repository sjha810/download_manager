"""Zero-download Remote ZIP X-Ray & Selective HTTP Range Extraction."""

from __future__ import annotations

import os
import stat
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from domain.enums import DuplicateAction
from domain.exceptions import ValidationError
from infrastructure.http_client import (
    HttpClientConfig,
    build_httpx_client,
    classify_http_status,
    open_redirected_stream,
    probe_download_url,
)
from infrastructure.security import (
    resolve_duplicate_path,
    sanitize_filename,
    validate_destination_path,
    validate_download_url,
)

_EOCD_SIG = b"PK\x05\x06"
_CD_SIG = b"PK\x01\x02"
_LOCAL_SIG = b"PK\x03\x04"

_RISKY_EXTS = frozenset({
    ".exe",
    ".msi",
    ".dll",
    ".bat",
    ".cmd",
    ".ps1",
    ".vbs",
    ".js",
    ".jse",
    ".scr",
    ".hta",
})


@dataclass(frozen=True, slots=True)
class RemoteZipEntry:
    """Metadata for one entry inside a remote ZIP archive discovered without full download."""

    filename: str
    compressed_size: int
    uncompressed_size: int
    compress_type: int
    crc32: int
    local_header_offset: int
    is_dir: bool
    encrypted: bool
    risk_flags: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RemoteZipReport:
    """Summary of a remote ZIP archive Central Directory X-Ray scan."""

    url: str
    final_url: str
    total_archive_size: int
    bytes_fetched_for_xray: int
    entries: list[RemoteZipEntry]
    high_risk_count: int
    risk_summary: str


def _fetch_range(
    url: str,
    start: int,
    end: int,
    cfg: HttpClientConfig,
    *,
    extra_headers: dict[str, str] | None = None,
) -> bytes:
    """Fetch exact inclusive byte range [start, end] cleanly over HTTPS/HTTP."""
    headers = dict(extra_headers or {})
    headers["Range"] = f"bytes={start}-{end}"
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
        err = classify_http_status(resp.status_code)
        if err is not None:
            raise err
        if resp.status_code != 206:
            raise ValidationError(
                "Remote server did not honor HTTP 206 Partial Content for range X-Ray."
            )
        expected = end - start + 1
        buf = bytearray()
        for chunk in resp.iter_bytes(65536):
            buf.extend(chunk)
            if len(buf) >= expected:
                break
        return bytes(buf[:expected])


def _is_unsafe_archive_entry(name: str) -> bool:
    if name.startswith(("/", "\\")) or ":" in name.split("/", 1)[0]:
        return True
    norm = name.replace("\\", "/")
    return any(part == ".." for part in PurePosixPath(norm).parts)


def inspect_remote_zip(
    url: str,
    cfg: HttpClientConfig,
    *,
    extra_headers: dict[str, str] | None = None,
) -> RemoteZipReport:
    """Inspect all files & security risks inside a remote .zip using only Range tail reads."""
    validated = validate_download_url(url, allow_private_network=cfg.allow_private_network)
    probe = probe_download_url(validated, cfg, extra_headers=extra_headers)
    if not probe.accept_ranges or probe.content_length is None:
        raise ValidationError(
            "Remote server does not expose Content-Length + Accept-Ranges required for ZIP X-Ray."
        )

    total_size = probe.content_length
    if total_size < 22:
        raise ValidationError("Target file is too small to be a valid ZIP archive.")

    tail_len = min(total_size, 65557)
    tail_start = total_size - tail_len
    tail = _fetch_range(
        probe.final_url, tail_start, total_size - 1, cfg, extra_headers=extra_headers
    )
    fetched = len(tail)

    eocd_pos = tail.rfind(_EOCD_SIG)
    if eocd_pos == -1 or eocd_pos + 22 > len(tail):
        raise ValidationError("End-of-Central-Directory signature not found (not a valid ZIP).")

    _disk, _cd_disk, _cnt_disk, _total_entries, cd_size, cd_offset, _comment_len = struct.unpack(
        "<HHHHIIH", tail[eocd_pos + 4 : eocd_pos + 22]
    )
    if cd_size == 0xFFFFFFFF or cd_offset == 0xFFFFFFFF:
        raise ValidationError("Zip64 archives (>4 GB central directory) are not supported yet.")
    if cd_size > 32 * 1024 * 1024:
        raise ValidationError("Remote ZIP central directory exceeds 32 MB safety cap.")
    if cd_offset + cd_size > total_size:
        raise ValidationError("Corrupt remote ZIP central directory bounds.")

    if cd_offset >= tail_start:
        rel = cd_offset - tail_start
        cd_bytes = tail[rel : rel + cd_size]
    else:
        cd_bytes = _fetch_range(
            probe.final_url,
            cd_offset,
            cd_offset + cd_size - 1,
            cfg,
            extra_headers=extra_headers,
        )
        fetched += len(cd_bytes)

    entries: list[RemoteZipEntry] = []
    pos = 0
    high_risk_count = 0
    while pos + 46 <= len(cd_bytes):
        if cd_bytes[pos : pos + 4] != _CD_SIG:
            break
        (
            _ver_made,
            _ver_need,
            flags,
            comp_type,
            _mod_t,
            _mod_d,
            crc32,
            comp_size,
            uncomp_size,
            fn_len,
            ex_len,
            cm_len,
            _disk_no,
            _int_attr,
            ext_attr,
            local_off,
        ) = struct.unpack("<HHHHHHIIIHHHHHII", cd_bytes[pos + 4 : pos + 46])

        name_start = pos + 46
        name_end = name_start + fn_len
        if name_end > len(cd_bytes):
            break
        encoding = "utf-8" if (flags & 0x800) else "cp437"
        filename = cd_bytes[name_start:name_end].decode(encoding, errors="replace")
        pos = name_end + ex_len + cm_len

        is_symlink = stat.S_ISLNK(ext_attr >> 16)
        is_dir = filename.endswith("/") and uncomp_size == 0
        encrypted = bool(flags & 0x1)

        risks: list[str] = []
        if _is_unsafe_archive_entry(filename):
            risks.append("path_traversal")
        if is_symlink:
            risks.append("symlink")
        if (
            comp_size > 0
            and uncomp_size >= 10 * 1024 * 1024
            and (uncomp_size / comp_size) >= 50.0
        ) or (comp_size == 0 and uncomp_size > 0):
            risks.append("zip_bomb_ratio")
        if PurePosixPath(filename.lower()).suffix in _RISKY_EXTS:
            risks.append("executable")

        if any(r in ("path_traversal", "zip_bomb_ratio", "symlink") for r in risks):
            high_risk_count += 1

        entries.append(
            RemoteZipEntry(
                filename=filename,
                compressed_size=comp_size,
                uncompressed_size=uncomp_size,
                compress_type=comp_type,
                crc32=crc32,
                local_header_offset=local_off,
                is_dir=is_dir,
                encrypted=encrypted,
                risk_flags=tuple(risks),
            )
        )

    if high_risk_count > 0:
        summary = (
            f"WARNING: {high_risk_count} dangerous entry/entries (traversal/symlink/zip-bomb)!"
        )
    elif any("executable" in e.risk_flags for e in entries):
        summary = "Caution: Contains executable/script binaries inside archive."
    else:
        summary = f"Clean archive: {len(entries)} item(s) inspected cleanly."

    return RemoteZipReport(
        url=validated,
        final_url=probe.final_url,
        total_archive_size=total_size,
        bytes_fetched_for_xray=fetched,
        entries=entries,
        high_risk_count=high_risk_count,
        risk_summary=summary,
    )


def extract_remote_zip_entry(
    final_url: str,
    entry: RemoteZipEntry,
    archive_total_size: int,
    dest_dir: Path,
    cfg: HttpClientConfig,
    *,
    extra_headers: dict[str, str] | None = None,
) -> tuple[Path, int]:
    """Download ONLY the compressed byte slice for one ZIP entry and verify CRC-32 cleanly."""
    if entry.is_dir:
        raise ValidationError("Selected ZIP entry is a directory.")
    if "path_traversal" in entry.risk_flags or _is_unsafe_archive_entry(entry.filename):
        raise ValidationError(f"Blocked unsafe Zip-Slip entry: {entry.filename}")
    if "symlink" in entry.risk_flags:
        raise ValidationError(f"Blocked symlink entry inside remote archive: {entry.filename}")
    if entry.encrypted:
        raise ValidationError("Encrypted remote ZIP entries are not supported.")
    if entry.compress_type not in (0, 8):
        raise ValidationError(f"Unsupported ZIP compression method ({entry.compress_type}).")

    # Fetch local header + compressed payload in a single byte-range call (extra slack)
    name_byte_len = len(entry.filename.encode("utf-8"))
    est_end = min(
        archive_total_size - 1,
        entry.local_header_offset + 512 + name_byte_len + entry.compressed_size,
    )
    chunk = _fetch_range(
        final_url,
        entry.local_header_offset,
        est_end,
        cfg,
        extra_headers=extra_headers,
    )
    fetched = len(chunk)
    if len(chunk) < 30 or chunk[:4] != _LOCAL_SIG:
        raise ValidationError("Invalid local ZIP entry header at reported offset.")

    fn_len, ex_len = struct.unpack("<HH", chunk[26:30])
    data_start = 30 + fn_len + ex_len
    data_end = data_start + entry.compressed_size
    if data_end > len(chunk):
        extra_start = entry.local_header_offset + len(chunk)
        extra_end = min(archive_total_size - 1, entry.local_header_offset + data_end - 1)
        more = _fetch_range(final_url, extra_start, extra_end, cfg, extra_headers=extra_headers)
        chunk += more
        fetched += len(more)

    comp_payload = chunk[data_start:data_end]
    if len(comp_payload) != entry.compressed_size:
        raise ValidationError("Truncated compressed payload for selected remote ZIP entry.")

    if entry.compress_type == 0:
        raw_data = comp_payload
    else:
        raw_data = zlib.decompress(comp_payload, -zlib.MAX_WBITS)

    actual_crc = zlib.crc32(raw_data) & 0xFFFFFFFF
    if actual_crc != entry.crc32:
        raise ValidationError(
            f"CRC-32 mismatch for '{entry.filename}': "
            f"expected {entry.crc32:#010x}, got {actual_crc:#010x}."
        )

    dest_root = dest_dir.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    raw_leaf = os.path.basename(entry.filename.replace("\\", "/"))
    leaf_name = sanitize_filename(raw_leaf, fallback="file.bin")
    safe_target = validate_destination_path(dest_root, leaf_name)
    final_target = resolve_duplicate_path(safe_target, DuplicateAction.RENAME)
    assert final_target is not None
    final_target.write_bytes(raw_data)
    return final_target, fetched
