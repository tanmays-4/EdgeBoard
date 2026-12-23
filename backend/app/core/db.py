"""Database engine and session factory (SQLAlchemy 2.0, async).

SQLite is the default for zero-setup development; the same code runs on
Postgres by switching DATABASE_URL to a `postgresql+asyncpg://` URL.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

from sqlalchemy import event, inspect
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings


class Base(DeclarativeBase):
    """Declarative base for every ORM table."""


_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def _ensure_sqlite_dir(url: str) -> None:
    """Create the parent folder of a file-based SQLite database if needed."""
    if url.startswith("sqlite") and ":///" in url and ":memory:" not in url:
        path = Path(url.split(":///", 1)[1])
        path.parent.mkdir(parents=True, exist_ok=True)


def init_engine(url: str | None = None) -> AsyncEngine:
    """Create (or replace) the global async engine and session factory."""
    global _engine, _sessionmaker
    url = url or get_settings().database_url
    _ensure_sqlite_dir(url)
    kwargs: dict = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs = {"connect_args": {"check_same_thread": False}}
    _engine = create_async_engine(url, **kwargs)

    if url.startswith("sqlite"):
        # WAL lets the API read while the live poller writes; foreign keys are off by default in SQLite.
        @event.listens_for(_engine.sync_engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):  # pragma: no cover - trivial
            cur = dbapi_conn.cursor()
            if ":memory:" not in url:
                cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

    _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def get_engine() -> AsyncEngine:
    """Return the global engine, creating it lazily."""
    return _engine or init_engine()


def session_factory() -> async_sessionmaker[AsyncSession]:
    """Return the global session factory, creating the engine lazily."""
    if _sessionmaker is None:
        init_engine()
    assert _sessionmaker is not None
    return _sessionmaker


# Tables holding only counters/caches: if their columns change between versions they are
# dropped and recreated instead of migrated (losing them costs nothing important).
DISPOSABLE_TABLES = ("provider_health", "api_cache")


def _reset_changed_disposables(conn) -> None:
    """Drop disposable tables whose stored columns no longer match the ORM definition."""
    insp = inspect(conn)
    for name in DISPOSABLE_TABLES:
        if not insp.has_table(name):
            continue
        stored = {c["name"] for c in insp.get_columns(name)}
        wanted = {c.name for c in Base.metadata.tables[name].columns}
        if stored != wanted:
            Base.metadata.tables[name].drop(conn)


async def create_all() -> None:
    """Create all tables (lightweight alternative to migrations for this project).

    New tables are added automatically; changed columns on non-disposable tables
    still need a migration (or deleting the dev database).
    """
    from app.data import schema  # noqa: F401  (registers tables on Base.metadata)

    async with get_engine().begin() as conn:
        await conn.run_sync(_reset_changed_disposables)
        await conn.run_sync(Base.metadata.create_all)
        if conn.dialect.name == "sqlite":
            # The paper ledger is append-only: refuse any UPDATE or DELETE at the database level.
            for op in ("UPDATE", "DELETE"):
                await conn.exec_driver_sql(
                    f"CREATE TRIGGER IF NOT EXISTS ledger_no_{op.lower()} BEFORE {op} ON ledger_entries "
                    "BEGIN SELECT RAISE(ABORT, 'ledger_entries is append-only'); END")


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding a session that is closed after the request."""
    async with session_factory()() as session:
        yield session
