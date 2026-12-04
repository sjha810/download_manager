"""Tests for Remote ZIP X-Ray, Range Extraction, Binary Forensics, and Hot-Swap URL."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from domain.enums import DownloadStatus
from domain.exceptions import UnsafeUrlError, ValidationError
from infrastructure.database.repositories import SettingsRepository
from infrastructure.database.session import DatabaseManager
from modules.xray.forensics import audit_file_bytes
from services.download_service import DownloadService
from services.settings_service import SettingsService
from tests.http_test_server import LocalTestServer


def _make_service(tmp_path: Path) -> DownloadService:
    db = DatabaseManager(tmp_path / "fluxdm.db")
    db.initialize(migrations_dir=Path(__file__).resolve().parents[1] / "migrations")
    settings = SettingsService(SettingsRepository(db), base_dir=tmp_path)
    settings.update(
        allow_private_network_urls=True,
        notify_on_complete=False,
        notify_on_fail=False,
    )
    return DownloadService(db, settings)


def test_preflight_magic_byte_forensics_and_spoof_detection(tmp_path: Path) -> None:
    clean = audit_file_bytes(
        b"%PDF-1.7\n%\xe2\xe3\xcf\xd3",
        filename="annual_report.pdf",
        final_url="https://cdn.example.com/annual_report.pdf",
        content_type="application/pdf",
    )
    assert clean.risk_level == "SAFE"
    assert clean.magic_type == "PDF Document"
    assert clean.warnings == ()

    spoofed = audit_file_bytes(
        b"MZ\x90\x00\x03\x00\x00\x00",
        filename="invoice.pdf",
        final_url="http://files.example.com/invoice.pdf",
        content_type="application/pdf",
    )
    assert spoofed.risk_level == "HIGH_RISK"
    assert spoofed.detected_kind == "executable"
    assert any("spoofing" in w.lower() for w in spoofed.warnings)

    double_ext = audit_file_bytes(
        b"MZ\x90\x00",
        filename="vacation.jpg.exe",
        final_url="https://files.example.com/vacation.jpg.exe",
        content_type="application/octet-stream",
    )
    assert double_ext.risk_level == "HIGH_RISK"
    assert any("double extension" in w.lower() for w in double_ext.warnings)

    svc = _make_service(tmp_path)
    try:
        with LocalTestServer() as srv:
            srv.state.files["/spoofed.pdf"] = b"MZ\x90\x00" + b"A" * 2048
            with pytest.raises(UnsafeUrlError, match="spoofing|Trojan"):
                svc.probe_url(f"{srv.base_url}/spoofed.pdf")
            svc._settings.update(block_virus_links=False)
            info = svc.probe_url(f"{srv.base_url}/spoofed.pdf")
            assert info["risk_level"] == "HIGH_RISK"
            assert "Windows Executable" in info["magic_type"]
            assert info["warnings"]
    finally:
        svc.stop_background_services()


def test_remote_zip_xray_and_selective_range_extraction(tmp_path: Path) -> None:
    buf = io.BytesIO()
    sample_text = b"FluxDM zero-download selective remote ZIP extraction payload!\n" * 60
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("docs/notes.txt", sample_text)
        zf.writestr("tools/helper.exe", b"MZ\x90\x00" + b"\x00" * 512)
        zf.writestr("../evil_escape.txt", b"zip-slip")
        zf.writestr("large_padding.bin", b"X" * (512 * 1024), compress_type=zipfile.ZIP_STORED)
    zip_bytes = buf.getvalue()

    svc = _make_service(tmp_path)
    try:
        with LocalTestServer() as srv:
            srv.state.files["/bundle.zip"] = zip_bytes
            report = svc.inspect_remote_zip(f"{srv.base_url}/bundle.zip")

            assert report.total_archive_size == len(zip_bytes)
            # X-Ray only fetched tail (< 66 KB), far less than full 512+ KB ZIP
            assert report.bytes_fetched_for_xray <= 65557
            assert report.high_risk_count == 1
            by_name = {e.filename: e for e in report.entries}
            assert "docs/notes.txt" in by_name
            assert "executable" in by_name["tools/helper.exe"].risk_flags
            assert "path_traversal" in by_name["../evil_escape.txt"].risk_flags

            out_dir = tmp_path / "extracted_single"
            out_path, fetched = svc.extract_remote_zip_entry(
                report, by_name["docs/notes.txt"], dest_dir=out_dir
            )
            assert out_path.read_bytes() == sample_text
            assert fetched < 8 * 1024

            with pytest.raises(ValidationError, match="Zip-Slip"):
                svc.extract_remote_zip_entry(
                    report, by_name["../evil_escape.txt"], dest_dir=out_dir
                )
    finally:
        svc.stop_background_services()


def test_hot_swap_url_preserves_progress_and_blocks_mismatches(tmp_path: Path) -> None:
    payload = bytes(range(256)) * 1024  # 256 KB
    svc = _make_service(tmp_path)
    try:
        with LocalTestServer() as srv:
            srv.state.files["/v1_expired.bin"] = payload
            srv.state.files["/v2_mirror.bin"] = payload
            srv.state.files["/wrong_size.bin"] = b"short"
            srv.state.files["/wrong_bytes.bin"] = b"Z" * len(payload)
            srv.state.etags["/v1_expired.bin"] = '"etag-v1"'
            srv.state.etags["/v2_mirror.bin"] = '"etag-v2"'

            dl = svc.add_download(
                f"{srv.base_url}/v1_expired.bin",
                filename="archive_part.bin",
                start_immediately=False,
            )
            assert dl.id is not None

            # Simulate existing downloaded 128 KB partial segment + failed state
            from domain.entities import DownloadSegmentEntity
            from domain.enums import SegmentStatus

            seg0_path = tmp_path / "temp" / f"dl_{dl.id}_seg_0.part"
            seg0_path.parent.mkdir(parents=True, exist_ok=True)
            seg0_path.write_bytes(payload[: 128 * 1024])
            seg = DownloadSegmentEntity(
                id=None,
                download_id=dl.id,
                segment_index=0,
                start_byte=0,
                end_byte=len(payload) - 1,
                downloaded_bytes=128 * 1024,
                temporary_file=str(seg0_path),
                status=SegmentStatus.DOWNLOADING,
            )
            svc._dl_repo.replace_segments(dl.id, [seg])
            svc._dl_repo.update_fields(
                dl.id,
                file_size=len(payload),
                downloaded_size=128 * 1024,
                progress=50.0,
                status=DownloadStatus.FAILED,
                supports_resume=True,
                supports_ranges=True,
                error_message="403 Forbidden (Signed URL expired)",
            )

            with pytest.raises(ValidationError, match="size mismatch"):
                svc.hot_swap_url(dl.id, f"{srv.base_url}/wrong_size.bin", start_immediately=False)

            with pytest.raises(ValidationError, match="content mismatch"):
                svc.hot_swap_url(dl.id, f"{srv.base_url}/wrong_bytes.bin", start_immediately=False)

            updated = svc.hot_swap_url(
                dl.id, f"{srv.base_url}/v2_mirror.bin", start_immediately=True
            )
            assert updated.url.endswith("/v2_mirror.bin")
            assert updated.error_message is None
            svc.download_manager.wait_for_download(dl.id, timeout=15.0)

            done = svc.get_download(dl.id)
            assert done is not None
            assert done.status == DownloadStatus.COMPLETED
            assert Path(done.save_path).read_bytes() == payload
    finally:
        svc.stop_background_services()
