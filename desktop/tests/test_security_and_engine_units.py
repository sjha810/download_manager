"""Unit tests for security validation, segment math, retry policy, and bandwidth limiter."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from core.retry_manager import RetryManager, RetryPolicy
from core.segment_manager import (
    UnsupportedRangeError,
    compute_segments,
    merge_segments,
    validate_range_response,
    verify_segment_boundaries,
)
from domain.enums import DuplicateAction
from domain.exceptions import (
    DiskSpaceError,
    PathTraversalError,
    PermanentDownloadError,
    ResourceChangedError,
    TransientDownloadError,
    UnsafeUrlError,
)
from infrastructure.security import (
    check_disk_space,
    parse_content_disposition_filename,
    resolve_duplicate_path,
    sanitize_filename,
    validate_destination_path,
    validate_download_url,
)
from modules.bandwidth_control.limiter import BandwidthLimiter, SpeedTracker


def test_url_validation_and_ssrf_guards() -> None:
    assert validate_download_url("https://example.com/file.zip") == "https://example.com/file.zip"
    assert validate_download_url("ftp://example.com/file.zip") == "ftp://example.com/file.zip"
    assert validate_download_url("ftps://example.com/file.zip") == "ftps://example.com/file.zip"

    for bad in [
        "gopher://example.com/file.zip",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "https://secure.eicar.org/eicar.com.txt",
        "https://example.com/invoice.pdf.exe",
        "https://user:pass@example.com/a.zip",
        "http://127.0.0.1/secret",
        "http://localhost:8080/api",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal",
        "http://192.168.1.50/admin",
    ]:
        with pytest.raises(UnsafeUrlError):
            validate_download_url(bad, allow_private_network=False)

    assert (
        validate_download_url("http://127.0.0.1:9000/test.bin", allow_private_network=True)
        == "http://127.0.0.1:9000/test.bin"
    )


def test_filename_sanitization_unicode_and_path_traversal(tmp_path: Path) -> None:
    assert sanitize_filename("CON") == "_CON"
    assert sanitize_filename("../../evil/..\\file:name?.txt") == "file_name_.txt"
    assert sanitize_filename("résumé_日本語.pdf") == "résumé_日本語.pdf"
    assert (
        parse_content_disposition_filename("attachment; filename*=UTF-8''%E2%9C%93%20report.pdf")
        == "✓ report.pdf"
    )
    assert (
        parse_content_disposition_filename('attachment; filename="installer.exe"')
        == "installer.exe"
    )

    safe = validate_destination_path(tmp_path, "sub/../../report.pdf", allowed_root=tmp_path)
    assert safe == (tmp_path / "report.pdf").resolve()

    outside = tmp_path.parent / "outside"
    with pytest.raises(PathTraversalError):
        validate_destination_path(outside, "file.txt", allowed_root=tmp_path)


def test_duplicate_filename_and_disk_space(tmp_path: Path) -> None:
    f1 = tmp_path / "archive.zip"
    f1.write_bytes(b"123")
    assert resolve_duplicate_path(f1, DuplicateAction.RENAME) == tmp_path / "archive (1).zip"
    assert resolve_duplicate_path(f1, DuplicateAction.OVERWRITE) == f1
    assert resolve_duplicate_path(f1, DuplicateAction.SKIP) is None

    with pytest.raises(DiskSpaceError):
        check_disk_space(tmp_path, 10**18)


def test_segment_computation_validation_and_merge(tmp_path: Path) -> None:
    segs = compute_segments(
        download_id=42,
        file_size=10_000_003,
        max_segments=8,
        min_segment_size=1_000_000,
        temp_dir=tmp_path,
    )
    assert len(segs) == 8
    verify_segment_boundaries(segs, 10_000_003)

    # Small file falls back to 1 segment
    small = compute_segments(
        download_id=43,
        file_size=1024,
        max_segments=8,
        min_segment_size=5 * 1024 * 1024,
        temp_dir=tmp_path,
    )
    assert len(small) == 1

    # Write fake part data and merge
    payload = b"ABCD" * 256
    seg_list = compute_segments(
        download_id=44,
        file_size=len(payload),
        max_segments=4,
        min_segment_size=100,
        temp_dir=tmp_path,
    )
    for seg in seg_list:
        Path(seg.temporary_file).write_bytes(payload[seg.start_byte : seg.end_byte + 1])
    out_file = tmp_path / "merged.bin"
    merge_segments(seg_list, out_file, expected_size=len(payload), chunk_size=128)
    assert out_file.read_bytes() == payload
    for seg in seg_list:
        assert not Path(seg.temporary_file).exists()


def test_range_response_validation() -> None:
    assert validate_range_response(
        status_code=206,
        content_range="bytes 100-199/500",
        expected_start=100,
        expected_end=199,
        expected_total=500,
    ) == (100, 199, 500)

    with pytest.raises(UnsupportedRangeError):
        validate_range_response(
            status_code=200,
            content_range=None,
            expected_start=0,
            expected_end=99,
            expected_total=100,
        )

    with pytest.raises(TransientDownloadError):
        validate_range_response(
            status_code=206,
            content_range="bytes 50-199/500",
            expected_start=100,
            expected_end=199,
            expected_total=500,
        )


def test_retry_manager_and_bandwidth_limiter() -> None:
    mgr = RetryManager(RetryPolicy(max_retries=3, base_delay_seconds=0.01, max_delay_seconds=0.05))
    assert mgr.should_retry(0, TransientDownloadError("timeout")) is True
    assert mgr.should_retry(3, TransientDownloadError("timeout")) is False
    assert mgr.should_retry(0, PermanentDownloadError("404")) is False
    assert mgr.should_retry(0, ResourceChangedError("etag changed")) is False

    ev = threading.Event()
    assert mgr.wait_for_retry(0, ev) is True
    ev.set()
    assert mgr.wait_for_retry(0, ev) is False

    limiter = BandwidthLimiter(0)
    assert limiter.acquire(1024 * 1024, threading.Event()) is True
    limiter.set_rate_kbps(100)
    assert limiter.rate_kbps == 100

    tracker = SpeedTracker()
    tracker.record(50_000)
    speed, eta = tracker.get_speed_and_eta(50_000, 150_000)
    assert speed > 0
    assert eta is not None and eta > 0
