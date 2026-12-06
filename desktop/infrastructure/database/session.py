"""SQLite database engine, session management, backup, and integrity recovery."""

from __future__ import annotations

import gc
import logging
import re
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from domain.exceptions import DatabaseError
from infrastructure.database.models import Base

logger = logging.getLogger(__name__)


def _configure_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
    """Enforce SQLite foreign keys, WAL mode, bounded cache, and busy timeout."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA cache_size=-2048")
        cursor.execute("PRAGMA mmap_size=0")
        cursor.execute("PRAGMA busy_timeout=10000")
    finally:
        cursor.close()


def _latest_migration_revision(migrations_dir: Path) -> str | None:
    versions_dir = migrations_dir / "versions"
    if not versions_dir.is_dir():
        return None
    py_files = sorted(p for p in versions_dir.glob("*.py") if p.name != "__init__.py")
    if not py_files:
        return None
    text_body = py_files[-1].read_text(encoding="utf-8")
    m = re.search(r'^revision(?:\s*:\s*[^=]+)?\s*=\s*["\']([^"\']+)["\']', text_body, re.M)
    return m.group(1) if m else None


class DatabaseManager:
    """Manages SQLAlchemy engine, sessions, schema initialization, and backups."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._engine: Engine = create_engine(
            f"sqlite:///{self.db_path.as_posix()}",
            echo=False,
            future=True,
            connect_args={"check_same_thread": False},
        )
        event.listen(self._engine, "connect", _configure_sqlite_pragma)
        self._session_factory = sessionmaker(
            bind=self._engine,
            autoflush=False,
            expire_on_commit=False,
            class_=Session,
        )

    @property
    def engine(self) -> Engine:
        """Return underlying SQLAlchemy engine."""
        return self._engine

    def initialize(self, migrations_dir: Path | None = None) -> None:
        """Verify DB health and apply schema migrations."""
        if (
            self.db_path.exists()
            and self.db_path.stat().st_size > 0
            and not self.check_integrity()
        ):
            logger.error("SQLite integrity check failed for %s", self.db_path)
            raise DatabaseError(
                f"Database integrity check failed for '{self.db_path}'. "
                "Restore from backup or move the corrupted file."
            )
        if migrations_dir is not None and migrations_dir.exists():
            expected_rev = _latest_migration_revision(migrations_dir)
            if expected_rev is not None:
                try:
                    with self._engine.connect() as conn:
                        current_rev = conn.execute(
                            text("SELECT version_num FROM alembic_version LIMIT 1")
                        ).scalar()
                        if current_rev == expected_rev:
                            logger.debug("Database schema already at revision %s", current_rev)
                            return
                except Exception as exc:
                    logger.debug("Fast revision check skipped; running Alembic: %s", exc)

            from alembic import command
            from alembic.config import Config

            logger.info("Applying Alembic migrations from %s", migrations_dir)
            cfg = Config()
            cfg.set_main_option("script_location", str(migrations_dir))
            cfg.set_main_option("sqlalchemy.url", f"sqlite:///{self.db_path.as_posix()}")
            with self._engine.begin() as conn:
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "head")
            logger.info("Alembic migrations complete.")
            gc.collect()
        else:
            logger.info("Creating schema directly via SQLAlchemy metadata.")
            Base.metadata.create_all(self._engine)

    def check_integrity(self) -> bool:
        """Run SQLite PRAGMA quick_check to detect database corruption."""
        try:
            with self._engine.connect() as conn:
                result = conn.execute(text("PRAGMA quick_check")).scalar()
                return str(result).lower() == "ok"
        except Exception as exc:
            logger.exception("Database integrity check error: %s", exc)
            return False

    @contextmanager
    def session(self) -> Iterator[Session]:
        """Provide a transactional SQLAlchemy session scope."""
        session = self._session_factory()
        try:
            yield session
            session.commit()
        except Exception as exc:
            session.rollback()
            if isinstance(exc, DatabaseError):
                raise
            raise DatabaseError(f"Database transaction failed: {exc}") from exc
        finally:
            session.close()

    def backup(self, backup_dir: Path) -> Path:
        """Create a consistent SQLite hot backup using sqlite3 backup API."""
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        backup_path = backup_dir / f"fluxdm_backup_{stamp}.db"
        try:
            src_conn = sqlite3.connect(str(self.db_path))
            dst_conn = sqlite3.connect(str(backup_path))
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
                src_conn.close()
            logger.info("Created database backup at %s", backup_path)
            return backup_path
        except Exception as exc:
            raise DatabaseError(f"Failed to back up database: {exc}") from exc

    def restore_from_backup(self, backup_path: Path) -> None:
        """Restore the database from a verified SQLite backup file."""
        if not backup_path.exists():
            raise DatabaseError(f"Backup file does not exist: {backup_path}")
        try:
            check_conn = sqlite3.connect(str(backup_path))
            try:
                res = check_conn.execute("PRAGMA quick_check").fetchone()
                if not res or str(res[0]).lower() != "ok":
                    raise DatabaseError("Selected backup file failed integrity check")
            finally:
                check_conn.close()

            self.close()
            shutil.copy2(backup_path, self.db_path)
            # Re-bind engine
            self._engine = create_engine(
                f"sqlite:///{self.db_path.as_posix()}",
                echo=False,
                future=True,
                connect_args={"check_same_thread": False},
            )
            event.listen(self._engine, "connect", _configure_sqlite_pragma)
            self._session_factory = sessionmaker(
                bind=self._engine,
                autoflush=False,
                expire_on_commit=False,
                class_=Session,
            )
            logger.info("Restored database from %s", backup_path)
        except DatabaseError:
            raise
        except Exception as exc:
            raise DatabaseError(f"Failed to restore database: {exc}") from exc

    def close(self) -> None:
        """Dispose connection pool cleanly."""
        self._engine.dispose()
