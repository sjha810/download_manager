"""Automatic Origin Sidecar Checksum Discovery (.sha256 / SHA256SUMS / .md5)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

from infrastructure.http_client import (
    HttpClientConfig,
    build_httpx_client,
    open_redirected_stream,
)
from infrastructure.security import derive_filename_from_url, validate_download_url

logger = logging.getLogger(__name__)
_HASH_LINE_RE = re.compile(r"^([0-9a-fA-F]{64}|[0-9a-fA-F]{32})(?:\s+[* ]?(.+))?$")
_TAGGED_HASH_RE = re.compile(
    r"^(SHA256|MD5)\s*\((.+?)\)\s*=\s*([0-9a-fA-F]{64}|[0-9a-fA-F]{32})$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class SidecarChecksumMatch:
    """Discovered checksum from an adjacent origin sidecar or manifest file."""

    algorithm: str  # sha256 | md5
    digest: str
    source_url: str
    matched_filename: str


def parse_checksum_manifest(text: str, target_filename: str) -> tuple[str, str] | None:
    """Extract (algorithm, hex_digest) matching target_filename or single-file digest."""
    target_lower = target_filename.strip().lower()
    single_fallback: tuple[str, str] | None = None
    non_empty_lines = [
        ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")
    ]

    for line in non_empty_lines:
        tagged = _TAGGED_HASH_RE.match(line)
        if tagged:
            algo = tagged.group(1).lower()
            fname = tagged.group(2).strip()
            digest = tagged.group(3).lower()
            if fname.lower().endswith(target_lower) or fname.lower().split("/")[-1] == target_lower:
                return algo, digest
            continue

        m = _HASH_LINE_RE.match(line)
        if not m:
            continue
        digest = m.group(1).lower()
        algo = "sha256" if len(digest) == 64 else "md5"
        fname_part = (m.group(2) or "").strip()
        if not fname_part and len(non_empty_lines) == 1:
            return algo, digest
        if fname_part:
            leaf = fname_part.replace("\\", "/").split("/")[-1].lower()
            if leaf == target_lower:
                return algo, digest
            if len(non_empty_lines) == 1:
                single_fallback = (algo, digest)

    return single_fallback


def discover_sidecar_checksum(
    download_url: str,
    cfg: HttpClientConfig,
    *,
    filename: str | None = None,
) -> SidecarChecksumMatch | None:
    """Probe small well-known checksum sidecar URLs next to `download_url`."""
    validated = validate_download_url(download_url, allow_private_network=cfg.allow_private_network)
    parsed = urlparse(validated)
    target_name = filename or derive_filename_from_url(validated) or "download.bin"

    base_no_query = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    parent_dir = base_no_query.rsplit("/", 1)[0] + "/"
    candidates = [
        f"{base_no_query}.sha256",
        f"{base_no_query}.sha256sum",
        urljoin(parent_dir, "SHA256SUMS"),
        f"{base_no_query}.md5",
        urljoin(parent_dir, "MD5SUMS"),
    ]

    with build_httpx_client(cfg) as client:
        for cand_url in candidates:
            try:
                safe_cand = validate_download_url(
                    cand_url, allow_private_network=cfg.allow_private_network
                )
                with open_redirected_stream(
                    client,
                    safe_cand,
                    allow_private_network=cfg.allow_private_network,
                    max_redirects=cfg.max_redirects,
                ) as resp:
                    if resp.status_code != 200:
                        continue
                    buf = bytearray()
                    for chunk in resp.iter_bytes(32768):
                        buf.extend(chunk)
                        if len(buf) >= 256 * 1024:
                            break
                    text = bytes(buf).decode("utf-8", errors="replace")
                    found = parse_checksum_manifest(text, target_name)
                    if found is not None:
                        algo, digest = found
                        return SidecarChecksumMatch(
                            algorithm=algo,
                            digest=digest,
                            source_url=str(resp.url),
                            matched_filename=target_name,
                        )
            except Exception as exc:
                logger.debug("Sidecar candidate probe skipped (%s): %s", cand_url, exc)
                continue
    return None
