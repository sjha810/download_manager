"""Byte-range segmentation, Content-Range verification, and atomic segment merging."""

from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path

from domain.entities import DownloadSegmentEntity
from domain.enums import SegmentStatus
from domain.exceptions import DownloadError, RangeValidationError
from infrastructure.http_client import parse_content_range_total


class UnsupportedRangeError(DownloadError):
    """Signals that the server ignored Range and returned full content (HTTP 200)."""


def compute_segments(
    download_id: int,
    file_size: int,
    *,
    max_segments: int,
    min_segment_size: int,
    temp_dir: Path,
) -> list[DownloadSegmentEntity]:
    """Split `file_size` into contiguous non-overlapping inclusive byte ranges."""
    if file_size <= 0:
        return []

    temp_dir.mkdir(parents=True, exist_ok=True)
    if max_segments <= 1 or file_size < min_segment_size:
        seg_count = 1
    else:
        max_by_size = max(1, file_size // max(1, min_segment_size))
        seg_count = min(max_segments, max_by_size)

    # Ensure at least 1 byte per segment
    seg_count = min(seg_count, file_size)
    base_span, remainder = divmod(file_size, seg_count)

    segments: list[DownloadSegmentEntity] = []
    cursor = 0
    for idx in range(seg_count):
        span = base_span + (1 if idx < remainder else 0)
        start = cursor
        end = cursor + span - 1
        cursor = end + 1
        temp_file = str(temp_dir / f"dl_{download_id}_seg_{idx}.part")
        segments.append(
            DownloadSegmentEntity(
                id=None,
                download_id=download_id,
                segment_index=idx,
                start_byte=start,
                end_byte=end,
                downloaded_bytes=0,
                temporary_file=temp_file,
                status=SegmentStatus.PENDING,
            )
        )

    verify_segment_boundaries(segments, file_size)
    return segments


def verify_segment_boundaries(segments: list[DownloadSegmentEntity], expected_size: int) -> None:
    """Assert segments cover [0, expected_size - 1] with zero gaps and zero overlaps."""
    if not segments:
        raise DownloadError("Segment list cannot be empty for a sized file.")
    ordered = sorted(segments, key=lambda s: s.segment_index)
    cursor = 0
    for seg in ordered:
        if seg.start_byte != cursor:
            raise DownloadError(
                f"Segment {seg.segment_index} gap/overlap: "
                f"expected start {cursor}, got {seg.start_byte}."
            )
        if seg.end_byte < seg.start_byte:
            raise DownloadError(
                f"Segment {seg.segment_index} invalid range {seg.start_byte}-{seg.end_byte}."
            )
        cursor = seg.end_byte + 1
    if cursor != expected_size:
        raise DownloadError(
            f"Segment coverage mismatch: covered {cursor} bytes, expected {expected_size}."
        )


def validate_range_response(
    *,
    status_code: int,
    content_range: str | None,
    expected_start: int,
    expected_end: int | None,
    expected_total: int | None,
) -> tuple[int, int, int | None]:
    """Validate an HTTP Range response; reject forged/mismatched ranges."""
    if status_code == 200:
        raise UnsupportedRangeError("Server responded HTTP 200 instead of 206 Partial Content.")
    if status_code != 206:
        raise RangeValidationError(
            f"Unexpected status {status_code} for byte range request.",
            status_code=status_code,
        )

    parsed = parse_content_range_total(content_range)
    if parsed is None:
        raise RangeValidationError("HTTP 206 response missing valid Content-Range header.")

    start, end, total = parsed
    if start != expected_start:
        raise RangeValidationError(
            f"Content-Range start mismatch: requested {expected_start}, got {start}."
        )
    if expected_total is not None and total is not None and total != expected_total:
        raise RangeValidationError(
            f"Content-Range total size mismatch: expected {expected_total}, got {total}."
        )
    if expected_end is not None and end < expected_start:
        raise RangeValidationError(f"Invalid Content-Range span {start}-{end}.")
    return start, end, total


def merge_segments(
    segments: list[DownloadSegmentEntity],
    target_path: Path,
    *,
    expected_size: int,
    chunk_size: int = 1024 * 1024,
) -> None:
    """Verify segment part files and stream-merge them atomically into `target_path`."""
    ordered = sorted(segments, key=lambda s: s.segment_index)
    verify_segment_boundaries(ordered, expected_size)

    for seg in ordered:
        part = Path(seg.temporary_file)
        if not part.exists():
            raise DownloadError(f"Missing segment part file: {part}")
        actual_len = part.stat().st_size
        if actual_len != seg.total_bytes:
            raise DownloadError(
                f"Corrupted segment {seg.segment_index}: expected {seg.total_bytes} bytes, "
                f"found {actual_len} bytes."
            )

    target_path.parent.mkdir(parents=True, exist_ok=True)
    staging_path = target_path.with_name(f"{target_path.name}.fluxmerge")
    written_total = 0

    try:
        with staging_path.open("wb") as out_f:
            for seg in ordered:
                part = Path(seg.temporary_file)
                with part.open("rb") as in_f:
                    while True:
                        buf = in_f.read(chunk_size)
                        if not buf:
                            break
                        out_f.write(buf)
                        written_total += len(buf)
            out_f.flush()
            os.fsync(out_f.fileno())

        if written_total != expected_size:
            raise DownloadError(
                f"Merged file size mismatch: wrote {written_total} bytes, expected {expected_size}."
            )

        for attempt in range(6):
            try:
                os.replace(staging_path, target_path)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.05 * (attempt + 1))
    except Exception:
        if staging_path.exists():
            with contextlib.suppress(PermissionError):
                staging_path.unlink(missing_ok=True)
        raise

    # Clean up temporary segment files only after atomic target replace succeeds
    for seg in ordered:
        Path(seg.temporary_file).unlink(missing_ok=True)
