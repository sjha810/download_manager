"""Tests for domain state machine, entities, Alembic migrations, and repositories."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from domain.entities import (
    CategoryEntity,
    DownloadEntity,
    DownloadSegmentEntity,
    ScheduleEntity,
)
from domain.enums import (
    ConnectionStatus,
    DownloadStatus,
    RecurrenceType,
    SegmentStatus,
    TransferStatus,
)
from domain.exceptions import DatabaseError, StateTransitionError
from domain.state_machine import can_pause, can_resume, is_active, validate_transition
from infrastructure.database.repositories import (
    BrowserIntegrationRepository,
    CategoryRepository,
    DownloadRepository,
    QueueRepository,
    ScheduleRepository,
    SettingsRepository,
)
from infrastructure.database.session import DatabaseManager


def test_download_state_transitions() -> None:
    validate_transition(DownloadStatus.QUEUED, DownloadStatus.PROBING)
    validate_transition(DownloadStatus.PROBING, DownloadStatus.DOWNLOADING)
    validate_transition(DownloadStatus.DOWNLOADING, DownloadStatus.PAUSED)
    validate_transition(DownloadStatus.PAUSED, DownloadStatus.QUEUED)
    validate_transition(DownloadStatus.DOWNLOADING, DownloadStatus.MERGING)
    validate_transition(DownloadStatus.MERGING, DownloadStatus.COMPLETED)
    validate_transition(DownloadStatus.COMPLETED, DownloadStatus.QUEUED)

    assert can_pause(DownloadStatus.DOWNLOADING)
    assert not can_pause(DownloadStatus.COMPLETED)
    assert can_resume(DownloadStatus.PAUSED)
    assert can_resume(DownloadStatus.FAILED)
    assert is_active(DownloadStatus.DOWNLOADING)

    with pytest.raises(StateTransitionError):
        validate_transition(DownloadStatus.COMPLETED, DownloadStatus.DOWNLOADING)


def test_alembic_migration_and_crud_repositories(tmp_path: Path) -> None:
    db_path = tmp_path / "test_fluxdm.db"
    migrations_dir = Path(__file__).resolve().parents[1] / "migrations"
    db = DatabaseManager(db_path)
    db.initialize(migrations_dir=migrations_dir)
    assert db.check_integrity() is True

    cat_repo = CategoryRepository(db)
    cat = cat_repo.upsert(
        CategoryEntity(
            id=None,
            name="Archives",
            destination_path=str(tmp_path / "Archives"),
            extensions=[".zip", ".7z"],
        )
    )
    assert cat.id is not None

    queue_repo = QueueRepository(db)
    queue = queue_repo.get_or_create("Default", max_concurrent=3)
    assert queue.id is not None

    dl_repo = DownloadRepository(db)
    created = dl_repo.create(
        DownloadEntity(
            id=None,
            url="https://example.com/archive.zip",
            filename="archive.zip",
            save_path=str(tmp_path / "Archives" / "archive.zip"),
            file_size=10_000,
            category_id=cat.id,
            queue_id=queue.id,
        )
    )
    assert created.id is not None
    assert created.category_name == "Archives"

    segs = dl_repo.replace_segments(
        created.id,
        [
            DownloadSegmentEntity(
                id=None,
                download_id=created.id,
                segment_index=0,
                start_byte=0,
                end_byte=4999,
                temporary_file=str(tmp_path / "seg0.part"),
            ),
            DownloadSegmentEntity(
                id=None,
                download_id=created.id,
                segment_index=1,
                start_byte=5000,
                end_byte=9999,
                temporary_file=str(tmp_path / "seg1.part"),
            ),
        ],
    )
    assert len(segs) == 2

    dl_repo.update_segment(created.id, 0, downloaded_bytes=5000, status=SegmentStatus.COMPLETED)
    fetched = dl_repo.get(created.id)
    assert fetched is not None
    assert fetched.segments[0].downloaded_bytes == 5000
    assert fetched.segments[0].status == SegmentStatus.COMPLETED

    sched_repo = ScheduleRepository(db)
    sched = sched_repo.create(
        ScheduleEntity(
            id=None,
            download_id=created.id,
            scheduled_time=datetime.now(UTC).replace(tzinfo=None),
            recurrence=RecurrenceType.DAILY,
        )
    )
    assert sched.id is not None
    assert len(sched_repo.list_enabled()) == 1

    browser_repo = BrowserIntegrationRepository(db)
    integration = browser_repo.upsert_pairing(
        browser_name="chrome",
        extension_id="abcdefghijklmnop",
        token_hash="hashed_secret",
        token_salt="salt_val",
        status=ConnectionStatus.PAIRED,
    )
    assert integration.id is not None
    transfer = browser_repo.record_transfer(
        browser_integration_id=integration.id,
        requested_url="https://example.com/archive.zip",
        source_page="https://example.com/",
        transfer_status=TransferStatus.ACCEPTED,
        download_id=created.id,
    )
    assert transfer.id is not None

    settings_repo = SettingsRepository(db)
    settings_repo.set_many({"theme_mode": "light"})
    assert settings_repo.get_all()["theme_mode"] == "light"

    # Backup and restore check
    backup_file = db.backup(tmp_path / "backups")
    assert backup_file.exists()
    dl_repo.delete(created.id)
    assert dl_repo.get(created.id) is None
    db.restore_from_backup(backup_file)
    restored = dl_repo.get(created.id)
    assert restored is not None
    assert restored.filename == "archive.zip"
    db.close()


def test_database_corruption_detection(tmp_path: Path) -> None:
    corrupt_db = tmp_path / "corrupt.db"
    corrupt_db.write_bytes(b"not a valid sqlite database file at all")
    db = DatabaseManager(corrupt_db)
    with pytest.raises(DatabaseError):
        db.initialize()
    db.close()
