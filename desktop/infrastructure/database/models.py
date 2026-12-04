"""SQLAlchemy 2.0 ORM models for FluxDM."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now() -> datetime:
    """Return timezone-naive UTC datetime for consistent SQLite storage."""
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


class DownloadCategory(Base):
    """Download file category with extensions and destination folder."""

    __tablename__ = "download_categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    destination_path: Mapped[str] = mapped_column(String(512), nullable=False)
    extensions: Mapped[str] = mapped_column(Text, nullable=False, default="[]")

    downloads: Mapped[list[Download]] = relationship(back_populates="category")


class DownloadQueue(Base):
    """Named download queue with concurrency and priority configuration."""

    __tablename__ = "download_queues"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    max_concurrent: Mapped[int] = mapped_column(Integer, nullable=False, default=3)

    downloads: Mapped[list[Download]] = relationship(back_populates="queue")


class Download(Base):
    """Core download record."""

    __tablename__ = "downloads"
    __table_args__ = (
        Index("ix_downloads_status", "status"),
        Index("ix_downloads_category_id", "category_id"),
        Index("ix_downloads_queue_id_pos", "queue_id", "queue_position"),
        Index("ix_downloads_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    save_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    downloaded_size: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    speed: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("download_categories.id", ondelete="SET NULL"), nullable=True
    )
    queue_id: Mapped[int | None] = mapped_column(
        ForeignKey("download_queues.id", ondelete="SET NULL"), nullable=True
    )
    queue_position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utc_now, onupdate=utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    etag: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_modified: Mapped[str | None] = mapped_column(String(128), nullable=True)
    supports_resume: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    supports_ranges: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    mime_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    referer: Mapped[str | None] = mapped_column(Text, nullable=True)
    bandwidth_limit_kbps: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_video: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    category: Mapped[DownloadCategory | None] = relationship(back_populates="downloads")
    queue: Mapped[DownloadQueue | None] = relationship(back_populates="downloads")
    segments: Mapped[list[DownloadSegment]] = relationship(
        back_populates="download",
        cascade="all, delete-orphan",
        order_by="DownloadSegment.segment_index",
    )
    schedules: Mapped[list[DownloadSchedule]] = relationship(
        back_populates="download",
        cascade="all, delete-orphan",
    )
    transfers: Mapped[list[BrowserTransfer]] = relationship(back_populates="download")


class DownloadSegment(Base):
    """Byte-range segment belonging to a Download."""

    __tablename__ = "download_segments"
    __table_args__ = (
        UniqueConstraint("download_id", "segment_index", name="uq_segment_download_idx"),
        Index("ix_download_segments_download_id", "download_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    download_id: Mapped[int] = mapped_column(
        ForeignKey("downloads.id", ondelete="CASCADE"), nullable=False
    )
    segment_index: Mapped[int] = mapped_column(Integer, nullable=False)
    start_byte: Mapped[int] = mapped_column(BigInteger, nullable=False)
    end_byte: Mapped[int] = mapped_column(BigInteger, nullable=False)
    downloaded_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    temporary_file: Mapped[str] = mapped_column(String(1024), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")

    download: Mapped[Download] = relationship(back_populates="segments")


class DownloadSchedule(Base):
    """Scheduled start/window rule for a download."""

    __tablename__ = "download_schedules"
    __table_args__ = (Index("ix_download_schedules_enabled_time", "enabled", "scheduled_time"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    download_id: Mapped[int] = mapped_column(
        ForeignKey("downloads.id", ondelete="CASCADE"), nullable=False
    )
    scheduled_time: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    recurrence: Mapped[str] = mapped_column(String(32), nullable=False, default="once")
    window_start: Mapped[str | None] = mapped_column(String(16), nullable=True)
    window_end: Mapped[str | None] = mapped_column(String(16), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    download: Mapped[Download] = relationship(back_populates="schedules")


class BrowserIntegration(Base):
    """Registered browser extension pairing & state (never stores plaintext secrets)."""

    __tablename__ = "browser_integrations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    browser_name: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    extension_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    token_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    token_salt: Mapped[str | None] = mapped_column(String(64), nullable=True)
    connection_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="disconnected"
    )
    paired_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_connected_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    transfers: Mapped[list[BrowserTransfer]] = relationship(
        back_populates="integration",
        cascade="all, delete-orphan",
    )


class BrowserTransfer(Base):
    """Audit and status record of download handoffs from a browser extension."""

    __tablename__ = "browser_transfers"
    __table_args__ = (
        Index("ix_browser_transfers_created_at", "created_at"),
        Index("ix_browser_transfers_integration_id", "browser_integration_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    browser_integration_id: Mapped[int] = mapped_column(
        ForeignKey("browser_integrations.id", ondelete="CASCADE"), nullable=False
    )
    download_id: Mapped[int | None] = mapped_column(
        ForeignKey("downloads.id", ondelete="SET NULL"), nullable=True
    )
    requested_url: Mapped[str] = mapped_column(Text, nullable=False)
    source_page: Mapped[str | None] = mapped_column(Text, nullable=True)
    transfer_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    integration: Mapped[BrowserIntegration] = relationship(back_populates="transfers")
    download: Mapped[Download | None] = relationship(back_populates="transfers")


class AppSetting(Base):
    """Key-value persisted application settings."""

    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    setting_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    setting_value: Mapped[str] = mapped_column(Text, nullable=False)
