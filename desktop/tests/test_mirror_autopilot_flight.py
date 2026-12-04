"""Tests for Mirror Racer, Sidecar Checksums, Auto-Pilot Rules, and Flight Recorder."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from domain.enums import DownloadStatus
from infrastructure.database.repositories import SettingsRepository
from infrastructure.database.session import DatabaseManager
from modules.autopilot.rules import AutoPilotEngine, AutoPilotRule
from modules.xray.sidecar_checksum import parse_checksum_manifest
from services.download_service import DownloadService
from services.settings_service import SettingsService
from tests.http_test_server import LocalTestServer


def _make_service(tmp_path: Path) -> tuple[DatabaseManager, DownloadService]:
    db = DatabaseManager(tmp_path / "fluxdm.db")
    db.initialize(migrations_dir=Path(__file__).resolve().parents[1] / "migrations")
    settings = SettingsService(SettingsRepository(db), base_dir=tmp_path)
    settings.update(
        allow_private_network_urls=True,
        notify_on_complete=False,
        notify_on_fail=False,
    )
    return db, DownloadService(db, settings)


def test_mirror_benchmarker_ranks_and_rejects_poisoned_mirror(tmp_path: Path) -> None:
    _db, svc = _make_service(tmp_path)
    try:
        payload = b"MIRROR-PAYLOAD-" * 4096
        with LocalTestServer() as fast_srv, LocalTestServer() as bad_srv:
            fast_srv.state.files["/fast.iso"] = payload
            bad_srv.state.files["/wrong_size.iso"] = b"tiny"
            bad_srv.state.files["/poisoned.iso"] = b"X" * len(payload)

            results = svc.benchmark_mirrors([
                f"{fast_srv.base_url}/fast.iso",
                f"{bad_srv.base_url}/wrong_size.iso",
                f"{bad_srv.base_url}/poisoned.iso",
                f"{bad_srv.base_url}/missing.iso",
            ])
            assert len(results) == 4
            assert results[0].healthy is True
            assert results[0].parity_verified is True
            assert results[0].final_url.endswith("/fast.iso")

            rejected = {r.url.split("/")[-1]: r for r in results[1:]}
            assert rejected["wrong_size.iso"].healthy is False
            assert "size mismatch" in (rejected["wrong_size.iso"].error or "").lower()
            assert rejected["poisoned.iso"].healthy is False
            assert "poisoned" in (rejected["poisoned.iso"].error or "").lower()
            assert rejected["missing.iso"].healthy is False
    finally:
        svc.stop_background_services()


def test_sidecar_checksum_discovery_and_manifest_parsing(tmp_path: Path) -> None:
    sample = b"FluxDM release artifact bytes 2026"
    digest = hashlib.sha256(sample).hexdigest()

    assert parse_checksum_manifest(digest, "app.zip") == ("sha256", digest)
    assert parse_checksum_manifest(
        f"deadbeef{'0' * 56}  other.zip\n{digest}  dist/app.zip\n", "app.zip"
    ) == ("sha256", digest)
    assert parse_checksum_manifest(f"SHA256 (app.zip) = {digest}\n", "app.zip") == (
        "sha256",
        digest,
    )

    _db, svc = _make_service(tmp_path)
    try:
        with LocalTestServer() as srv:
            srv.state.files["/releases/sdk.tar.gz"] = sample
            srv.state.files["/releases/SHA256SUMS"] = f"{digest}  sdk.tar.gz\n".encode()
            found = svc.discover_sidecar_checksum(f"{srv.base_url}/releases/sdk.tar.gz")
            assert found is not None
            assert found.algorithm == "sha256"
            assert found.digest == digest
            assert found.source_url.endswith("/releases/SHA256SUMS")
    finally:
        svc.stop_background_services()


def test_autopilot_rules_engine_persists_and_applies_actions(tmp_path: Path) -> None:
    db, svc = _make_service(tmp_path)
    try:
        svc.autopilot.add_rule(
            AutoPilotRule(
                rule_id="r1",
                name="Quarantine Large Archives",
                extension_equals=".bin",
                target_queue="BulkQueue",
                priority_boost=3,
                bandwidth_limit_kbps=256,
                pause_for_review=True,
            )
        )
        # Verify persistence across fresh engine load
        reloaded = AutoPilotEngine(SettingsRepository(db))
        assert len(reloaded.list_rules()) == 1
        assert reloaded.list_rules()[0].name == "Quarantine Large Archives"

        dl = svc.add_download(
            "https://cdn.example.com/archive.bin",
            start_immediately=True,
        )
        assert dl.status == DownloadStatus.PAUSED
        assert dl.priority == 3
        assert dl.bandwidth_limit_kbps == 256
        queues = {q.id: q.name for q in svc.queue_manager.list_queues()}
        assert queues.get(dl.queue_id) == "BulkQueue"
    finally:
        svc.stop_background_services()


def test_flight_recorder_captures_events_diagnosis_and_export(tmp_path: Path) -> None:
    _db, svc = _make_service(tmp_path)
    try:
        payload = b"FLIGHT-RECORDER-DATA-" * 1024
        with LocalTestServer() as srv:
            srv.state.files["/telemetry.bin"] = payload
            srv.state.no_range_paths.add("/telemetry.bin")

            dl = svc.add_download(f"{srv.base_url}/telemetry.bin", start_immediately=True)
            assert dl.id is not None
            svc.download_manager.wait_for_download(dl.id, timeout=10.0)

            report = svc.get_flight_report(dl.id)
            assert report.download_id == dl.id
            assert any(e.stage == "created" for e in report.events)
            assert any("Single-stream" in d or "Nominal" in d for d in report.diagnosis)

            out_json = svc.export_flight_report(dl.id, tmp_path / "flight.json")
            parsed = json.loads(out_json.read_text(encoding="utf-8"))
            assert parsed["filename"] == "telemetry.bin"
            assert isinstance(parsed["events"], list) and len(parsed["events"]) >= 2
    finally:
        svc.stop_background_services()
