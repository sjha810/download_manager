"""Repository classes for FluxDM database persistence."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, delete, func, select, update
from sqlalchemy.orm import selectinload

from domain.entities import (
    BrowserIntegrationEntity,
    BrowserTransferEntity,
    CategoryEntity,
    DownloadEntity,
    DownloadSegmentEntity,
    QueueEntity,
    ScheduleEntity,
)
from domain.enums import (
    ConnectionStatus,
    DownloadStatus,
    RecurrenceType,
    SegmentStatus,
    TransferStatus,
)
from infrastructure.database.models import (
    AppSetting,
    BrowserIntegration,
    BrowserTransfer,
    Download,
    DownloadCategory,
    DownloadQueue,
    DownloadSchedule,
    DownloadSegment,
    utc_now,
)
from infrastructure.database.session import DatabaseManager


def _segment_to_entity(seg: DownloadSegment) -> DownloadSegmentEntity:
    return DownloadSegmentEntity(
        id=seg.id,
        download_id=seg.download_id,
        segment_index=seg.segment_index,
        start_byte=seg.start_byte,
        end_byte=seg.end_byte,
        downloaded_bytes=seg.downloaded_bytes,
        temporary_file=seg.temporary_file,
        status=SegmentStatus(seg.status),
    )


def _download_to_entity(model: Download, *, include_segments: bool = True) -> DownloadEntity:
    return DownloadEntity(
        id=model.id,
        url=model.url,
        filename=model.filename,
        save_path=model.save_path,
        file_size=model.file_size,
        downloaded_size=model.downloaded_size,
        progress=model.progress,
        status=DownloadStatus(model.status),
        speed=model.speed,
        category_id=model.category_id,
        category_name=model.category.name if model.category else "Other",
        queue_id=model.queue_id,
        queue_position=model.queue_position,
        priority=model.priority,
        created_at=model.created_at,
        updated_at=model.updated_at,
        completed_at=model.completed_at,
        etag=model.etag,
        last_modified=model.last_modified,
        supports_resume=model.supports_resume,
        supports_ranges=model.supports_ranges,
        error_message=model.error_message,
        mime_type=model.mime_type,
        referer=model.referer,
        bandwidth_limit_kbps=model.bandwidth_limit_kbps,
        retry_count=model.retry_count,
        is_video=model.is_video,
        segments=([_segment_to_entity(s) for s in model.segments] if include_segments else []),
    )


class DownloadRepository:
    """CRUD and query operations for downloads and their byte-range segments."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def create(self, entity: DownloadEntity) -> DownloadEntity:
        with self._db.session() as session:
            model = Download(
                url=entity.url,
                filename=entity.filename,
                save_path=entity.save_path,
                file_size=entity.file_size,
                downloaded_size=entity.downloaded_size,
                progress=entity.progress,
                status=entity.status.value,
                speed=entity.speed,
                category_id=entity.category_id,
                queue_id=entity.queue_id,
                queue_position=entity.queue_position,
                priority=entity.priority,
                etag=entity.etag,
                last_modified=entity.last_modified,
                supports_resume=entity.supports_resume,
                supports_ranges=entity.supports_ranges,
                error_message=entity.error_message,
                mime_type=entity.mime_type,
                referer=entity.referer,
                bandwidth_limit_kbps=entity.bandwidth_limit_kbps,
                retry_count=entity.retry_count,
                is_video=entity.is_video,
            )
            session.add(model)
            session.flush()
            session.refresh(model)
            stmt = (
                select(Download)
                .options(selectinload(Download.category), selectinload(Download.segments))
                .where(Download.id == model.id)
            )
            loaded = session.execute(stmt).scalar_one()
            return _download_to_entity(loaded)

    def get(self, download_id: int) -> DownloadEntity | None:
        with self._db.session() as session:
            stmt = (
                select(Download)
                .options(selectinload(Download.category), selectinload(Download.segments))
                .where(Download.id == download_id)
            )
            model = session.execute(stmt).scalar_one_or_none()
            return _download_to_entity(model) if model else None

    def list_all(
        self,
        *,
        status_filter: DownloadStatus | None = None,
        search_query: str | None = None,
        category_id: int | None = None,
        video_only: bool = False,
        include_trashed: bool = False,
        include_segments: bool = True,
        limit: int | None = None,
    ) -> list[DownloadEntity]:
        with self._db.session() as session:
            opts = [selectinload(Download.category)]
            if include_segments:
                opts.append(selectinload(Download.segments))
            stmt = select(Download).options(*opts)
            if status_filter is not None:
                stmt = stmt.where(Download.status == status_filter.value)
            elif not include_trashed:
                stmt = stmt.where(Download.status != DownloadStatus.TRASHED.value)

            if category_id is not None:
                stmt = stmt.where(Download.category_id == category_id)
            if video_only:
                stmt = stmt.where(Download.is_video.is_(True))
                if not include_trashed and status_filter is None:
                    stmt = stmt.where(Download.status != DownloadStatus.TRASHED.value)
            if search_query:
                like = f"%{search_query.strip()}%"
                stmt = stmt.where(
                    (Download.filename.ilike(like)) | (Download.url.ilike(like))
                )
            stmt = stmt.order_by(Download.created_at.desc(), Download.id.desc())
            if limit is not None and limit > 0:
                stmt = stmt.limit(limit)
            rows = session.execute(stmt).scalars().all()
            return [_download_to_entity(r, include_segments=include_segments) for r in rows]

    def update_fields(self, download_id: int, **fields: Any) -> None:
        if "status" in fields and isinstance(fields["status"], DownloadStatus):
            fields["status"] = fields["status"].value
        fields["updated_at"] = utc_now()
        with self._db.session() as session:
            session.execute(
                update(Download).where(Download.id == download_id).values(**fields)
            )

    def replace_segments(
        self, download_id: int, segments: list[DownloadSegmentEntity]
    ) -> list[DownloadSegmentEntity]:
        with self._db.session() as session:
            session.execute(
                delete(DownloadSegment).where(DownloadSegment.download_id == download_id)
            )
            models: list[DownloadSegment] = []
            for seg in segments:
                m = DownloadSegment(
                    download_id=download_id,
                    segment_index=seg.segment_index,
                    start_byte=seg.start_byte,
                    end_byte=seg.end_byte,
                    downloaded_bytes=seg.downloaded_bytes,
                    temporary_file=seg.temporary_file,
                    status=seg.status.value,
                )
                session.add(m)
                models.append(m)
            session.flush()
            return [_segment_to_entity(m) for m in models]

    def update_segment(
        self,
        download_id: int,
        segment_index: int,
        *,
        downloaded_bytes: int | None = None,
        status: SegmentStatus | None = None,
    ) -> None:
        values: dict[str, Any] = {}
        if downloaded_bytes is not None:
            values["downloaded_bytes"] = downloaded_bytes
        if status is not None:
            values["status"] = status.value
        if not values:
            return
        with self._db.session() as session:
            session.execute(
                update(DownloadSegment)
                .where(
                    DownloadSegment.download_id == download_id,
                    DownloadSegment.segment_index == segment_index,
                )
                .values(**values)
            )

    def delete(self, download_id: int) -> None:
        with self._db.session() as session:
            session.execute(delete(Download).where(Download.id == download_id))

    def purge_old_history(self, retention_days: int) -> int:
        if retention_days <= 0:
            return 0
        cutoff = utc_now() - timedelta(days=retention_days)
        with self._db.session() as session:
            res = cast(
                CursorResult[Any],
                session.execute(
                    delete(Download).where(
                        Download.status.in_(
                            [DownloadStatus.COMPLETED.value, DownloadStatus.TRASHED.value]
                        ),
                        Download.updated_at < cutoff,
                    )
                ),
            )
            return int(res.rowcount or 0)

    def get_statistics(self) -> dict[str, int | float]:
        with self._db.session() as session:
            rows = session.execute(
                select(Download.status, func.count(Download.id), func.sum(Download.downloaded_size))
                .group_by(Download.status)
            ).all()
            counts: dict[str, int] = {}
            total_downloaded = 0
            total_non_trashed = 0
            for status_val, cnt, dl_sum in rows:
                counts[status_val] = int(cnt or 0)
                total_downloaded += int(dl_sum or 0)
                if status_val != DownloadStatus.TRASHED.value:
                    total_non_trashed += int(cnt or 0)

            active_count = (
                counts.get(DownloadStatus.DOWNLOADING.value, 0)
                + counts.get(DownloadStatus.PROBING.value, 0)
                + counts.get(DownloadStatus.RETRYING.value, 0)
                + counts.get(DownloadStatus.MERGING.value, 0)
            )
            video_count = int(
                session.execute(
                    select(func.count(Download.id)).where(
                        Download.is_video.is_(True),
                        Download.status != DownloadStatus.TRASHED.value,
                    )
                ).scalar()
                or 0
            )
            return {
                "total": total_non_trashed,
                "active": active_count,
                "queued": counts.get(DownloadStatus.QUEUED.value, 0),
                "completed": counts.get(DownloadStatus.COMPLETED.value, 0),
                "paused": counts.get(DownloadStatus.PAUSED.value, 0),
                "failed": counts.get(DownloadStatus.FAILED.value, 0),
                "scheduled": counts.get(DownloadStatus.SCHEDULED.value, 0),
                "videos": video_count,
                "trashed": counts.get(DownloadStatus.TRASHED.value, 0),
                "total_downloaded_bytes": total_downloaded,
            }


class CategoryRepository:
    """Persistence for download categories."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def list_all(self) -> list[CategoryEntity]:
        with self._db.session() as session:
            rows = session.execute(
                select(DownloadCategory).order_by(DownloadCategory.id.asc())
            ).scalars().all()
            return [
                CategoryEntity(
                    id=r.id,
                    name=r.name,
                    destination_path=r.destination_path,
                    extensions=json.loads(r.extensions or "[]"),
                )
                for r in rows
            ]

    def get_by_name(self, name: str) -> CategoryEntity | None:
        with self._db.session() as session:
            row = session.execute(
                select(DownloadCategory).where(func.lower(DownloadCategory.name) == name.lower())
            ).scalar_one_or_none()
            if not row:
                return None
            return CategoryEntity(
                id=row.id,
                name=row.name,
                destination_path=row.destination_path,
                extensions=json.loads(row.extensions or "[]"),
            )

    def upsert(self, entity: CategoryEntity) -> CategoryEntity:
        with self._db.session() as session:
            existing = session.execute(
                select(DownloadCategory).where(DownloadCategory.name == entity.name)
            ).scalar_one_or_none()
            ext_json = json.dumps([e.lower() for e in entity.extensions])
            if existing:
                existing.destination_path = entity.destination_path
                existing.extensions = ext_json
                session.flush()
                cat_id = existing.id
            else:
                model = DownloadCategory(
                    name=entity.name,
                    destination_path=entity.destination_path,
                    extensions=ext_json,
                )
                session.add(model)
                session.flush()
                cat_id = model.id
            return CategoryEntity(
                id=cat_id,
                name=entity.name,
                destination_path=entity.destination_path,
                extensions=[e.lower() for e in entity.extensions],
            )

    def delete(self, category_id: int) -> None:
        with self._db.session() as session:
            session.execute(
                delete(DownloadCategory).where(DownloadCategory.id == category_id)
            )


class QueueRepository:
    """Persistence for download queues."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def list_all(self) -> list[QueueEntity]:
        with self._db.session() as session:
            rows = session.execute(
                select(DownloadQueue).order_by(
                    DownloadQueue.priority.desc(), DownloadQueue.id.asc()
                )
            ).scalars().all()
            return [
                QueueEntity(
                    id=r.id,
                    name=r.name,
                    priority=r.priority,
                    is_active=r.is_active,
                    max_concurrent=r.max_concurrent,
                )
                for r in rows
            ]

    def get_or_create(self, name: str, *, max_concurrent: int = 3) -> QueueEntity:
        with self._db.session() as session:
            row = session.execute(
                select(DownloadQueue).where(DownloadQueue.name == name)
            ).scalar_one_or_none()
            if row is None:
                row = DownloadQueue(name=name, max_concurrent=max_concurrent, is_active=True)
                session.add(row)
                session.flush()
            return QueueEntity(
                id=row.id,
                name=row.name,
                priority=row.priority,
                is_active=row.is_active,
                max_concurrent=row.max_concurrent,
            )

    def update(self, queue_id: int, **fields: Any) -> None:
        with self._db.session() as session:
            session.execute(
                update(DownloadQueue).where(DownloadQueue.id == queue_id).values(**fields)
            )

    def delete(self, queue_id: int) -> None:
        with self._db.session() as session:
            session.execute(delete(DownloadQueue).where(DownloadQueue.id == queue_id))

    def list_queue_downloads(self, queue_id: int) -> list[DownloadEntity]:
        with self._db.session() as session:
            stmt = (
                select(Download)
                .options(selectinload(Download.category), selectinload(Download.segments))
                .where(Download.queue_id == queue_id)
                .order_by(
                    Download.queue_position.asc(), Download.priority.desc(), Download.id.asc()
                )
            )
            rows = session.execute(stmt).scalars().all()
            return [_download_to_entity(r) for r in rows]


class ScheduleRepository:
    """Persistence for scheduled downloads."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def create(self, entity: ScheduleEntity) -> ScheduleEntity:
        with self._db.session() as session:
            model = DownloadSchedule(
                download_id=entity.download_id,
                scheduled_time=entity.scheduled_time,
                recurrence=entity.recurrence.value,
                window_start=entity.window_start,
                window_end=entity.window_end,
                enabled=entity.enabled,
                last_run_at=entity.last_run_at,
            )
            session.add(model)
            session.flush()
            entity.id = model.id
            return entity

    def list_enabled(self) -> list[ScheduleEntity]:
        with self._db.session() as session:
            rows = session.execute(
                select(DownloadSchedule).where(DownloadSchedule.enabled.is_(True))
            ).scalars().all()
            return [
                ScheduleEntity(
                    id=r.id,
                    download_id=r.download_id,
                    scheduled_time=r.scheduled_time,
                    recurrence=RecurrenceType(r.recurrence),
                    window_start=r.window_start,
                    window_end=r.window_end,
                    enabled=r.enabled,
                    last_run_at=r.last_run_at,
                )
                for r in rows
            ]

    def list_all(self) -> list[ScheduleEntity]:
        with self._db.session() as session:
            rows = session.execute(
                select(DownloadSchedule).order_by(DownloadSchedule.scheduled_time.asc())
            ).scalars().all()
            return [
                ScheduleEntity(
                    id=r.id,
                    download_id=r.download_id,
                    scheduled_time=r.scheduled_time,
                    recurrence=RecurrenceType(r.recurrence),
                    window_start=r.window_start,
                    window_end=r.window_end,
                    enabled=r.enabled,
                    last_run_at=r.last_run_at,
                )
                for r in rows
            ]

    def mark_executed(
        self,
        schedule_id: int,
        *,
        executed_at: datetime,
        next_time: datetime | None,
        keep_enabled: bool,
    ) -> None:
        values: dict[str, Any] = {
            "last_run_at": executed_at,
            "enabled": keep_enabled,
        }
        if next_time is not None:
            values["scheduled_time"] = next_time
        with self._db.session() as session:
            session.execute(
                update(DownloadSchedule).where(DownloadSchedule.id == schedule_id).values(**values)
            )

    def delete(self, schedule_id: int) -> None:
        with self._db.session() as session:
            session.execute(delete(DownloadSchedule).where(DownloadSchedule.id == schedule_id))


class BrowserIntegrationRepository:
    """Persistence for browser integrations, hashed pairing tokens, and transfer logs."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def get_by_browser(
        self, browser_name: str
    ) -> tuple[BrowserIntegrationEntity, str | None, str | None] | None:
        with self._db.session() as session:
            row = session.execute(
                select(BrowserIntegration).where(
                    BrowserIntegration.browser_name == browser_name.lower()
                )
            ).scalar_one_or_none()
            if not row:
                return None
            return (
                BrowserIntegrationEntity(
                    id=row.id,
                    browser_name=row.browser_name,
                    extension_id=row.extension_id,
                    connection_status=ConnectionStatus(row.connection_status),
                    paired_at=row.paired_at,
                    last_connected_at=row.last_connected_at,
                    enabled=row.enabled,
                ),
                row.token_hash,
                row.token_salt,
            )

    def list_all(self) -> list[BrowserIntegrationEntity]:
        with self._db.session() as session:
            rows = session.execute(
                select(BrowserIntegration).order_by(BrowserIntegration.browser_name.asc())
            ).scalars().all()
            return [
                BrowserIntegrationEntity(
                    id=r.id,
                    browser_name=r.browser_name,
                    extension_id=r.extension_id,
                    connection_status=ConnectionStatus(r.connection_status),
                    paired_at=r.paired_at,
                    last_connected_at=r.last_connected_at,
                    enabled=r.enabled,
                )
                for r in rows
            ]

    def upsert_pairing(
        self,
        *,
        browser_name: str,
        extension_id: str | None,
        token_hash: str,
        token_salt: str,
        status: ConnectionStatus = ConnectionStatus.PAIRED,
    ) -> BrowserIntegrationEntity:
        now = utc_now()
        with self._db.session() as session:
            row = session.execute(
                select(BrowserIntegration).where(
                    BrowserIntegration.browser_name == browser_name.lower()
                )
            ).scalar_one_or_none()
            if row is None:
                row = BrowserIntegration(
                    browser_name=browser_name.lower(),
                    extension_id=extension_id,
                    token_hash=token_hash,
                    token_salt=token_salt,
                    connection_status=status.value,
                    paired_at=now,
                    last_connected_at=now,
                    enabled=True,
                )
                session.add(row)
                session.flush()
            else:
                row.extension_id = extension_id
                row.token_hash = token_hash
                row.token_salt = token_salt
                row.connection_status = status.value
                row.paired_at = now
                row.last_connected_at = now
                row.enabled = True
                session.flush()
            return BrowserIntegrationEntity(
                id=row.id,
                browser_name=row.browser_name,
                extension_id=row.extension_id,
                connection_status=ConnectionStatus(row.connection_status),
                paired_at=row.paired_at,
                last_connected_at=row.last_connected_at,
                enabled=row.enabled,
            )

    def update_connection(
        self,
        browser_name: str,
        *,
        status: ConnectionStatus,
        clear_token: bool = False,
        enabled: bool | None = None,
    ) -> None:
        values: dict[str, Any] = {
            "connection_status": status.value,
            "last_connected_at": utc_now(),
        }
        if clear_token:
            values["token_hash"] = None
            values["token_salt"] = None
        if enabled is not None:
            values["enabled"] = enabled
        with self._db.session() as session:
            session.execute(
                update(BrowserIntegration)
                .where(BrowserIntegration.browser_name == browser_name.lower())
                .values(**values)
            )

    def record_transfer(
        self,
        *,
        browser_integration_id: int,
        requested_url: str,
        source_page: str | None,
        transfer_status: TransferStatus,
        download_id: int | None = None,
        error_message: str | None = None,
    ) -> BrowserTransferEntity:
        with self._db.session() as session:
            model = BrowserTransfer(
                browser_integration_id=browser_integration_id,
                download_id=download_id,
                requested_url=requested_url,
                source_page=source_page,
                transfer_status=transfer_status.value,
                error_message=error_message,
            )
            session.add(model)
            session.flush()
            return BrowserTransferEntity(
                id=model.id,
                browser_integration_id=model.browser_integration_id,
                download_id=model.download_id,
                requested_url=model.requested_url,
                source_page=model.source_page,
                transfer_status=TransferStatus(model.transfer_status),
                error_message=model.error_message,
                created_at=model.created_at,
            )

    def get_transfer(self, transfer_id: int) -> BrowserTransferEntity | None:
        with self._db.session() as session:
            row = session.execute(
                select(BrowserTransfer).where(BrowserTransfer.id == transfer_id)
            ).scalar_one_or_none()
            if not row:
                return None
            return BrowserTransferEntity(
                id=row.id,
                browser_integration_id=row.browser_integration_id,
                download_id=row.download_id,
                requested_url=row.requested_url,
                source_page=row.source_page,
                transfer_status=TransferStatus(row.transfer_status),
                error_message=row.error_message,
                created_at=row.created_at,
            )

    def update_transfer(
        self,
        transfer_id: int,
        *,
        transfer_status: TransferStatus,
        download_id: int | None = None,
        error_message: str | None = None,
    ) -> None:
        values: dict[str, Any] = {"transfer_status": transfer_status.value}
        if download_id is not None:
            values["download_id"] = download_id
        if error_message is not None:
            values["error_message"] = error_message
        with self._db.session() as session:
            session.execute(
                update(BrowserTransfer).where(BrowserTransfer.id == transfer_id).values(**values)
            )

    def list_transfers(self, limit: int = 50) -> list[BrowserTransferEntity]:
        with self._db.session() as session:
            rows = session.execute(
                select(BrowserTransfer)
                .order_by(BrowserTransfer.created_at.desc(), BrowserTransfer.id.desc())
                .limit(limit)
            ).scalars().all()
            return [
                BrowserTransferEntity(
                    id=r.id,
                    browser_integration_id=r.browser_integration_id,
                    download_id=r.download_id,
                    requested_url=r.requested_url,
                    source_page=r.source_page,
                    transfer_status=TransferStatus(r.transfer_status),
                    error_message=r.error_message,
                    created_at=r.created_at,
                )
                for r in rows
            ]


class SettingsRepository:
    """Key-value settings persistence."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def get_all(self) -> dict[str, str]:
        with self._db.session() as session:
            rows = session.execute(select(AppSetting)).scalars().all()
            return {r.setting_key: r.setting_value for r in rows}

    def set_many(self, values: dict[str, str]) -> None:
        with self._db.session() as session:
            for key, val in values.items():
                existing = session.execute(
                    select(AppSetting).where(AppSetting.setting_key == key)
                ).scalar_one_or_none()
                if existing:
                    existing.setting_value = val
                else:
                    session.add(AppSetting(setting_key=key, setting_value=val))

    def clear_all(self) -> None:
        with self._db.session() as session:
            session.execute(delete(AppSetting))
