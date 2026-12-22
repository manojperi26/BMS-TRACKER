"""SQLite + SQLAlchemy engine, WAL configuration, sessions, and idempotent migrations."""

from __future__ import annotations

import logging
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def _set_sqlite_pragmas(dbapi_conn: Any, _connection_record: Any) -> None:
    cursor = dbapi_conn.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.execute("PRAGMA busy_timeout=5000;")
        cursor.execute("PRAGMA foreign_keys=ON;")
    finally:
        cursor.close()


def init_db(database_url: str) -> Engine:
    """Initialize SQLAlchemy engine, create tables, and apply lightweight migrations."""
    global _engine, _SessionLocal

    connect_args: dict[str, Any] = {}
    if database_url.startswith("sqlite"):
        connect_args = {"check_same_thread": False, "timeout": 30}

    _engine = create_engine(
        database_url,
        connect_args=connect_args,
        future=True,
        pool_pre_ping=True,
    )

    if database_url.startswith("sqlite"):
        event.listen(_engine, "connect", _set_sqlite_pragmas)

    _SessionLocal = sessionmaker(bind=_engine, autoflush=False, autocommit=False, expire_on_commit=False)

    # Import models so metadata is fully populated before create_all
    from backend.models import db_models  # noqa: F401

    Base.metadata.create_all(bind=_engine)
    ensure_schema(_engine)
    logger.info("Database initialized successfully (%s)", database_url.split("///")[0])
    return _engine


def ensure_schema(engine: Engine) -> None:
    """Lightweight idempotent column migration helper for SQLite upgrades."""
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())

    migrations: dict[str, list[tuple[str, str]]] = {
        "watches": [
            ("reopen_cycle", "INTEGER NOT NULL DEFAULT 0"),
            ("consecutive_errors", "INTEGER NOT NULL DEFAULT 0"),
            ("is_simulated", "BOOLEAN NOT NULL DEFAULT 0"),
            ("last_matched_seats_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("last_showtime_signature", "TEXT NOT NULL DEFAULT ''"),
            ("last_known_status", "TEXT NOT NULL DEFAULT 'WAITING'"),
            ("last_error_code", "TEXT NOT NULL DEFAULT ''"),
            ("last_source", "TEXT NOT NULL DEFAULT ''"),
            ("campaign_id", "INTEGER"),
            ("theatre_id", "INTEGER"),
        ],
        "screenings": [
            ("reopen_cycle", "INTEGER NOT NULL DEFAULT 0"),
            ("is_simulated", "BOOLEAN NOT NULL DEFAULT 0"),
            ("available_seats_count", "INTEGER"),
            ("seat_layout_url", "TEXT NOT NULL DEFAULT ''"),
        ],
        "notification_history": [
            ("is_simulated", "BOOLEAN NOT NULL DEFAULT 0"),
            ("is_test", "BOOLEAN NOT NULL DEFAULT 0"),
            ("action_url", "TEXT NOT NULL DEFAULT ''"),
            ("error_detail", "TEXT NOT NULL DEFAULT ''"),
        ],
        "check_history": [
            ("is_simulated", "BOOLEAN NOT NULL DEFAULT 0"),
            ("fetch_method", "TEXT NOT NULL DEFAULT ''"),
            ("error_code", "TEXT NOT NULL DEFAULT ''"),
            ("duration_ms", "INTEGER"),
        ],
    }

    with engine.begin() as conn:
        for table_name, columns in migrations.items():
            if table_name not in existing_tables:
                continue
            current_cols = {c["name"] for c in inspector.get_columns(table_name)}
            for col_name, col_def in columns:
                if col_name not in current_cols:
                    logger.info("Migrating table %s: adding column %s", table_name, col_name)
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}"))


def get_engine() -> Engine:
    if _engine is None:
        raise RuntimeError("Database has not been initialized. Call init_db() first.")
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    if _SessionLocal is None:
        raise RuntimeError("Database has not been initialized. Call init_db() first.")
    return _SessionLocal


@contextmanager
def db_session() -> Generator[Session, None, None]:
    """Context manager for background jobs and services."""
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a database session."""
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def dispose_db() -> None:
    """Dispose SQLAlchemy engine cleanly on shutdown."""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
        _engine = None
        _SessionLocal = None
