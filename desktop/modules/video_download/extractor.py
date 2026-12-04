"""Independent video/media metadata inspector and non-DRM HLS/direct media downloader."""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin

from domain.exceptions import PermanentDownloadError
from infrastructure.http_client import (
    HttpClientConfig,
    build_httpx_client,
    classify_http_status,
    open_redirected_stream,
    probe_download_url,
)
from infrastructure.security import (
    derive_filename_from_url,
    sanitize_filename,
    validate_download_url,
)

logger = logging.getLogger(__name__)

SUPPORTED_MEDIA_EXTENSIONS = frozenset({
    ".mp4", ".webm", ".m3u8", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".flac",
})
_HLS_KEY_RE = re.compile(r"#EXT-X-KEY:([^\r\n]+)", re.IGNORECASE)
_HLS_STREAM_INF_RE = re.compile(r"#EXT-X-STREAM-INF:([^\r\n]+)", re.IGNORECASE)
_BANDWIDTH_RE = re.compile(r"BANDWIDTH=(\d+)")
_RESOLUTION_RE = re.compile(r"RESOLUTION=([0-9x]+)")


@dataclass(slots=True)
class MediaVariant:
    """Represents a selectable stream or quality variant."""

    url: str
    bandwidth: int | None = None
    resolution: str | None = None


@dataclass(slots=True)
class MediaInspectionResult:
    """Metadata discovered for an authorized direct or HLS media URL."""

    url: str
    filename: str
    media_kind: str  # direct_video | direct_audio | hls_playlist
    content_type: str | None
    content_length: int | None
    is_hls: bool = False
    is_encrypted_or_drm: bool = False
    segment_urls: list[str] = field(default_factory=list)
    variants: list[MediaVariant] = field(default_factory=list)


class VideoDownloadModule:
    """Inspects and downloads authorized direct MP4/WebM/audio and non-DRM HLS streams."""

    def __init__(self, http_config: HttpClientConfig | None = None) -> None:
        self._http_config = http_config or HttpClientConfig()

    def update_http_config(self, http_config: HttpClientConfig) -> None:
        self._http_config = http_config

    def inspect_media(self, url: str) -> MediaInspectionResult:
        """Probe media URL, detect HLS playlists, and reject DRM-encrypted streams."""
        validated = validate_download_url(
            url, allow_private_network=self._http_config.allow_private_network
        )
        probe = probe_download_url(validated, self._http_config)
        ct = (probe.content_type or "").split(";", 1)[0].strip().lower()
        fallback_name = derive_filename_from_url(probe.final_url)
        ext = Path(probe.suggested_filename or fallback_name).suffix.lower()

        is_hls = (
            ext == ".m3u8"
            or "mpegurl" in ct
        )
        if is_hls:
            return self._inspect_hls_playlist(probe.final_url, probe.content_type)

        audio_exts = {".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".flac"}
        kind = "direct_audio" if ct.startswith("audio/") or ext in audio_exts else "direct_video"

        filename = sanitize_filename(probe.suggested_filename, fallback="media.mp4")
        return MediaInspectionResult(
            url=probe.final_url,
            filename=filename,
            media_kind=kind,
            content_type=probe.content_type,
            content_length=probe.content_length,
            is_hls=False,
        )

    def _inspect_hls_playlist(
        self, playlist_url: str, content_type: str | None
    ) -> MediaInspectionResult:
        text = self._fetch_text(playlist_url)
        self._assert_no_drm_or_encryption(text)

        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        variants: list[MediaVariant] = []
        segment_urls: list[str] = []

        idx = 0
        while idx < len(lines):
            line = lines[idx]
            if line.startswith("#EXT-X-STREAM-INF:"):
                bw_m = _BANDWIDTH_RE.search(line)
                res_m = _RESOLUTION_RE.search(line)
                if idx + 1 < len(lines) and not lines[idx + 1].startswith("#"):
                    variant_url = validate_download_url(
                        urljoin(playlist_url, lines[idx + 1]),
                        allow_private_network=self._http_config.allow_private_network,
                    )
                    variants.append(
                        MediaVariant(
                            url=variant_url,
                            bandwidth=int(bw_m.group(1)) if bw_m else None,
                            resolution=res_m.group(1) if res_m else None,
                        )
                    )
                    idx += 2
                    continue
            elif not line.startswith("#"):
                seg_url = validate_download_url(
                    urljoin(playlist_url, line),
                    allow_private_network=self._http_config.allow_private_network,
                )
                segment_urls.append(seg_url)
            idx += 1

        # If master playlist, inspect highest-bandwidth non-DRM variant automatically
        if variants and not segment_urls:
            best = max(variants, key=lambda v: v.bandwidth or 0)
            sub_text = self._fetch_text(best.url)
            self._assert_no_drm_or_encryption(sub_text)
            for ln in sub_text.splitlines():
                s = ln.strip()
                if s and not s.startswith("#"):
                    segment_urls.append(
                        validate_download_url(
                            urljoin(best.url, s),
                            allow_private_network=self._http_config.allow_private_network,
                        )
                    )

        base_name = Path(derive_filename_from_url(playlist_url, fallback="stream")).stem
        return MediaInspectionResult(
            url=playlist_url,
            filename=sanitize_filename(f"{base_name}.ts"),
            media_kind="hls_playlist",
            content_type=content_type,
            content_length=None,
            is_hls=True,
            is_encrypted_or_drm=False,
            segment_urls=segment_urls,
            variants=variants,
        )

    def download_hls_stream(self, inspection: MediaInspectionResult, output_path: Path) -> int:
        """Download segments of an unencrypted, non-DRM HLS stream into `output_path`."""
        if not inspection.is_hls or not inspection.segment_urls:
            raise PermanentDownloadError("No downloadable HLS media segments found.")
        if inspection.is_encrypted_or_drm:
            raise PermanentDownloadError("DRM or encrypted HLS streams are not supported.")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        staging = output_path.with_name(f"{output_path.name}.hlspart")
        total_bytes = 0

        try:
            with build_httpx_client(self._http_config) as client, staging.open("wb") as out_f:
                for seg_url in inspection.segment_urls:
                    with open_redirected_stream(
                        client,
                        seg_url,
                        allow_private_network=self._http_config.allow_private_network,
                        max_redirects=self._http_config.max_redirects,
                    ) as resp:
                        err = classify_http_status(resp.status_code)
                        if err is not None:
                            raise err
                        for chunk in resp.iter_bytes(chunk_size=64 * 1024):
                            if chunk:
                                out_f.write(chunk)
                                total_bytes += len(chunk)
                out_f.flush()
                os.fsync(out_f.fileno())
            os.replace(staging, output_path)
            return total_bytes
        except Exception:
            staging.unlink(missing_ok=True)
            raise

    def _fetch_text(self, url: str) -> str:
        with (
            build_httpx_client(self._http_config) as client,
            open_redirected_stream(
                client,
                url,
                allow_private_network=self._http_config.allow_private_network,
                max_redirects=self._http_config.max_redirects,
            ) as resp,
        ):
            err = classify_http_status(resp.status_code)
            if err is not None:
                raise err
            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_bytes(chunk_size=32 * 1024):
                total += len(chunk)
                if total > 4 * 1024 * 1024:
                    raise PermanentDownloadError("HLS playlist exceeds 4 MB safety cap.")
                chunks.append(chunk)
            return b"".join(chunks).decode("utf-8", errors="replace")

    @staticmethod
    def _assert_no_drm_or_encryption(playlist_text: str) -> None:
        for match in _HLS_KEY_RE.finditer(playlist_text):
            attrs = match.group(1).upper()
            if "METHOD=NONE" not in attrs:
                raise PermanentDownloadError(
                    "Encrypted or DRM-protected streams (#EXT-X-KEY) cannot be downloaded."
                )
        upper = playlist_text.upper()
        if "COM.APPLE.FPS" in upper or "EDEF8BA9-79D6-4ACE-A3C8-27DCD51D21ED" in upper:
            raise PermanentDownloadError("DRM-protected media streams are not supported.")
