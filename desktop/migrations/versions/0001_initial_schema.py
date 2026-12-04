"""Initial FluxDM database schema.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-03 19:20:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "download_categories",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("destination_path", sa.String(length=512), nullable=False),
        sa.Column("extensions", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )

    op.create_table(
        "download_queues",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("max_concurrent", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )

    op.create_table(
        "downloads",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("save_path", sa.String(length=1024), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("downloaded_size", sa.BigInteger(), nullable=False),
        sa.Column("progress", sa.Float(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("speed", sa.Float(), nullable=False),
        sa.Column("category_id", sa.Integer(), nullable=True),
        sa.Column("queue_id", sa.Integer(), nullable=True),
        sa.Column("queue_position", sa.Integer(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("etag", sa.String(length=512), nullable=True),
        sa.Column("last_modified", sa.String(length=128), nullable=True),
        sa.Column("supports_resume", sa.Boolean(), nullable=False),
        sa.Column("supports_ranges", sa.Boolean(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("mime_type", sa.String(length=128), nullable=True),
        sa.Column("referer", sa.Text(), nullable=True),
        sa.Column("bandwidth_limit_kbps", sa.Integer(), nullable=False),
        sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("is_video", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["category_id"], ["download_categories.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["queue_id"], ["download_queues.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_downloads_category_id", "downloads", ["category_id"])
    op.create_index("ix_downloads_created_at", "downloads", ["created_at"])
    op.create_index("ix_downloads_queue_id_pos", "downloads", ["queue_id", "queue_position"])
    op.create_index("ix_downloads_status", "downloads", ["status"])

    op.create_table(
        "download_segments",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("download_id", sa.Integer(), nullable=False),
        sa.Column("segment_index", sa.Integer(), nullable=False),
        sa.Column("start_byte", sa.BigInteger(), nullable=False),
        sa.Column("end_byte", sa.BigInteger(), nullable=False),
        sa.Column("downloaded_bytes", sa.BigInteger(), nullable=False),
        sa.Column("temporary_file", sa.String(length=1024), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.ForeignKeyConstraint(["download_id"], ["downloads.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("download_id", "segment_index", name="uq_segment_download_idx"),
    )
    op.create_index("ix_download_segments_download_id", "download_segments", ["download_id"])

    op.create_table(
        "download_schedules",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("download_id", sa.Integer(), nullable=False),
        sa.Column("scheduled_time", sa.DateTime(), nullable=False),
        sa.Column("recurrence", sa.String(length=32), nullable=False),
        sa.Column("window_start", sa.String(length=16), nullable=True),
        sa.Column("window_end", sa.String(length=16), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("last_run_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["download_id"], ["downloads.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_download_schedules_enabled_time", "download_schedules", ["enabled", "scheduled_time"]
    )

    op.create_table(
        "browser_integrations",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("browser_name", sa.String(length=32), nullable=False),
        sa.Column("extension_id", sa.String(length=128), nullable=True),
        sa.Column("token_hash", sa.String(length=128), nullable=True),
        sa.Column("token_salt", sa.String(length=64), nullable=True),
        sa.Column("connection_status", sa.String(length=32), nullable=False),
        sa.Column("paired_at", sa.DateTime(), nullable=True),
        sa.Column("last_connected_at", sa.DateTime(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("browser_name"),
    )

    op.create_table(
        "browser_transfers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("browser_integration_id", sa.Integer(), nullable=False),
        sa.Column("download_id", sa.Integer(), nullable=True),
        sa.Column("requested_url", sa.Text(), nullable=False),
        sa.Column("source_page", sa.Text(), nullable=True),
        sa.Column("transfer_status", sa.String(length=32), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["browser_integration_id"], ["browser_integrations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["download_id"], ["downloads.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_browser_transfers_created_at", "browser_transfers", ["created_at"])
    op.create_index(
        "ix_browser_transfers_integration_id", "browser_transfers", ["browser_integration_id"]
    )

    op.create_table(
        "app_settings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("setting_key", sa.String(length=128), nullable=False),
        sa.Column("setting_value", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("setting_key"),
    )


def downgrade() -> None:
    op.drop_table("app_settings")
    op.drop_index("ix_browser_transfers_integration_id", table_name="browser_transfers")
    op.drop_index("ix_browser_transfers_created_at", table_name="browser_transfers")
    op.drop_table("browser_transfers")
    op.drop_table("browser_integrations")
    op.drop_index("ix_download_schedules_enabled_time", table_name="download_schedules")
    op.drop_table("download_schedules")
    op.drop_index("ix_download_segments_download_id", table_name="download_segments")
    op.drop_table("download_segments")
    op.drop_index("ix_downloads_status", table_name="downloads")
    op.drop_index("ix_downloads_queue_id_pos", table_name="downloads")
    op.drop_index("ix_downloads_created_at", table_name="downloads")
    op.drop_index("ix_downloads_category_id", table_name="downloads")
    op.drop_table("downloads")
    op.drop_table("download_queues")
    op.drop_table("download_categories")
