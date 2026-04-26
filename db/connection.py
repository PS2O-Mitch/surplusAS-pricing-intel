"""Async DB connection factory: Cloud SQL Postgres or local SQLite.

The Postgres path mirrors SurplusAS-API-2.0/shared/db.py — Cloud SQL Python
Connector + asyncpg pool, no separate cloud-sql-proxy. The SQLite path is
a dev convenience so ingest source modules can be exercised without
credentials; it's not production-grade and never runs in deployed images.

Caller pattern (uniform across dialects):

    async with acquire() as (conn, dialect):
        ...

`dialect` is one of "postgres" | "sqlite"; data modules branch on it to
emit the right placeholder syntax and ON CONFLICT clause. asyncpg uses
$1/$2/$3 placeholders, aiosqlite uses ?.
"""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

import asyncpg

logger = logging.getLogger("pricing_intel.db")

Dialect = Literal["postgres", "sqlite"]


# Module-level singletons. Reset on close_pool().
_pg_connector = None  # type: ignore[var-annotated]
_pg_pool: asyncpg.Pool | None = None
_sqlite_path: str | None = None


def _required(env: str) -> str:
    val = os.environ.get(env)
    if not val:
        raise RuntimeError(f"Required env var {env!r} is not set")
    return val


def get_dialect() -> Dialect:
    """Pick a dialect from env. DRY_RUN=true → sqlite, else postgres."""
    return "sqlite" if os.environ.get("DRY_RUN", "").lower() == "true" else "postgres"


# ---------------------------------------------------------------------------
# Postgres path (Cloud SQL Connector + asyncpg pool)
# ---------------------------------------------------------------------------
async def _open_pg_pool() -> asyncpg.Pool:
    from google.cloud.sql.connector import IPTypes, create_async_connector

    global _pg_connector
    if _pg_connector is None:
        _pg_connector = await create_async_connector()

    instance = _required("CLOUD_SQL_INSTANCE")
    db_name = _required("DB_NAME")
    db_user = _required("DB_USER")
    db_password = _required("DB_PASSWORD")
    ip_type = IPTypes.PRIVATE if os.environ.get("DB_PRIVATE_IP") == "true" else IPTypes.PUBLIC

    async def get_conn(*_args, **_kwargs) -> asyncpg.Connection:
        return await _pg_connector.connect_async(
            instance,
            "asyncpg",
            user=db_user,
            password=db_password,
            db=db_name,
            ip_type=ip_type,
        )

    pool = await asyncpg.create_pool(
        connect=get_conn,
        min_size=1,
        max_size=5,
        command_timeout=30,
    )
    logger.info("Cloud SQL pool opened (instance=%s db=%s user=%s)", instance, db_name, db_user)
    return pool


async def _get_pg_pool() -> asyncpg.Pool:
    global _pg_pool
    if _pg_pool is None:
        _pg_pool = await _open_pg_pool()
    return _pg_pool


# ---------------------------------------------------------------------------
# SQLite path (aiosqlite, single shared connection)
# ---------------------------------------------------------------------------
def _resolve_sqlite_path() -> str:
    return os.environ.get("DRY_RUN_SQLITE_PATH", "./tmp/pricing_intel.sqlite")


@asynccontextmanager
async def acquire() -> AsyncIterator[tuple[object, Dialect]]:
    """Acquire a connection. Yields (conn, dialect).

    For postgres: `conn` is an `asyncpg.Connection` from the pool.
    For sqlite:   `conn` is an `aiosqlite.Connection`. A fresh connection
                  is opened per call so callers can run independently;
                  pooling isn't worth the complexity for a dev path.
    """
    dialect = get_dialect()
    if dialect == "postgres":
        pool = await _get_pg_pool()
        async with pool.acquire() as conn:
            yield conn, "postgres"
        return

    import aiosqlite

    path = _resolve_sqlite_path()
    if path != ":memory:":
        # Filesystem prep is fast and synchronous — running it inside an
        # async function is fine here.
        parent = os.path.dirname(os.path.abspath(path)) or "."  # noqa: ASYNC240
        os.makedirs(parent, exist_ok=True)  # noqa: ASYNC240
    async with aiosqlite.connect(path) as conn:
        await conn.execute("PRAGMA foreign_keys = ON")
        yield conn, "sqlite"


async def close_pool() -> None:
    """Close the postgres pool and connector. No-op for sqlite."""
    global _pg_pool, _pg_connector
    if _pg_pool is not None:
        await _pg_pool.close()
        _pg_pool = None
    if _pg_connector is not None:
        await _pg_connector.close_async()
        _pg_connector = None
