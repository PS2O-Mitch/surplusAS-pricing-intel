"""One-shot CLI to apply `sql/*.sql` migrations to Cloud SQL.

Reuses `db.connection.acquire()` so the credentials and pooling story
matches what the runtime ingest paths use. Idempotent — every DDL
statement uses `CREATE ... IF NOT EXISTS`, so re-running is safe.

    .venv/Scripts/python -m jobs.migrate            # → Cloud SQL
    DRY_RUN=true .venv/Scripts/python -m jobs.migrate   # → local SQLite

Output lists each statement applied. Exits 0 on success, non-zero on
any DDL error so CI can gate on it.
"""

from __future__ import annotations

import asyncio

import structlog
from dotenv import load_dotenv

from db import acquire, close_pool
from db.schema import init_schema

log = structlog.get_logger("pricing_intel.jobs.migrate")


async def _apply_and_close() -> int:
    """Run init_schema and tear down the pool inside the same event loop.

    Splitting these across two `asyncio.run(...)` calls leaves asyncpg's
    pool with file descriptors tied to the closed first loop, which
    surfaces as `RuntimeError: Event loop is closed` and unclosed
    aiohttp sessions on exit.
    """
    try:
        return await _apply()
    finally:
        await close_pool()


async def _apply() -> int:
    async with acquire() as (conn, dialect):
        log.info("migrate.starting", dialect=dialect)
        await init_schema(conn, dialect)
        # init_schema is idempotent; report the table count so a human
        # eyeballing the output knows it ran.
        if dialect == "postgres":
            row = await conn.fetchrow(
                "SELECT COUNT(*) AS n FROM information_schema.tables "
                "WHERE table_schema = 'public' "
                "AND table_name IN ('reference_prices', 'pricing_coefficients')"
            )
            tables_present = row["n"] if row else 0
        else:
            cur = await conn.execute(
                "SELECT COUNT(*) FROM sqlite_master "
                "WHERE type='table' "
                "AND name IN ('reference_prices', 'pricing_coefficients')"
            )
            (tables_present,) = await cur.fetchone()
        log.info("migrate.complete", dialect=dialect, tables_present=tables_present)
        return int(tables_present)


def main() -> int:
    load_dotenv()
    present = asyncio.run(_apply_and_close())
    print(f"reference_prices + pricing_coefficients tables present: {present}/2")
    return 0 if present == 2 else 1


if __name__ == "__main__":
    raise SystemExit(main())
