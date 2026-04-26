"""Schema initialisation for both dialects.

Postgres: applies `sql/*.sql` files in lexicographic order. Those are the
canonical production migrations — keep them Postgres-specific (BIGSERIAL,
JSONB, TIMESTAMPTZ).

SQLite: applies an inline DDL translated to SQLite types. SQLite is a dev
convenience only; we accept the small duplication rather than write a
generic translator. Keep the two in sync when DDL changes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .connection import Dialect

# Repo-root sql/ directory, resolved relative to this file.
_SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


_SQLITE_DDL: tuple[str, ...] = (
    # Mirror of sql/001_reference_prices.sql.
    """
    CREATE TABLE IF NOT EXISTS reference_prices (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        category      TEXT    NOT NULL,
        region        TEXT    NOT NULL,
        tier          TEXT,
        source        TEXT    NOT NULL,
        p25           REAL    NOT NULL,
        p50           REAL    NOT NULL,
        p75           REAL    NOT NULL,
        sample_count  INTEGER NOT NULL,
        updated_at    TEXT    NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS reference_prices_lookup_idx
        ON reference_prices (category, region, tier)
    """,
    # Use COALESCE(tier,'') so NULL and '' collide on the same uniqueness
    # cell — matches the Postgres unique index.
    """
    CREATE UNIQUE INDEX IF NOT EXISTS reference_prices_cell_uidx
        ON reference_prices (category, region, COALESCE(tier, ''), source)
    """,
    # Mirror of sql/002_pricing_coefficients.sql.
    """
    CREATE TABLE IF NOT EXISTS pricing_coefficients (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        category          TEXT    NOT NULL,
        region            TEXT    NOT NULL,
        version           INTEGER NOT NULL,
        base_discount     REAL    NOT NULL,
        expiry_curve      TEXT    NOT NULL,
        inventory_curve   TEXT    NOT NULL,
        time_of_day_curve TEXT    NOT NULL,
        effective_at      TEXT    NOT NULL,
        source            TEXT    NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS pricing_coefficients_latest_idx
        ON pricing_coefficients (category, region, effective_at DESC)
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS pricing_coefficients_version_uidx
        ON pricing_coefficients (category, region, version)
    """,
)


def _split_postgres_statements(sql: str) -> list[str]:
    """Naive splitter — sufficient for the simple DDL we author.

    Strips line comments and splits on `;`. Don't use for arbitrary SQL.
    """
    cleaned: list[str] = []
    for line in sql.splitlines():
        stripped = line.split("--", 1)[0]
        if stripped.strip():
            cleaned.append(stripped)
    text = "\n".join(cleaned)
    return [stmt.strip() for stmt in text.split(";") if stmt.strip()]


async def init_schema(conn: Any, dialect: Dialect) -> None:
    """Apply the schema to the given connection. Idempotent.

    `conn` is whatever `db.acquire()` yielded — an asyncpg.Connection or
    an aiosqlite.Connection. Both expose `execute()` for DDL.
    """
    if dialect == "postgres":
        for path in sorted(_SQL_DIR.glob("*.sql")):
            for stmt in _split_postgres_statements(path.read_text(encoding="utf-8")):
                await conn.execute(stmt)
        return

    for stmt in _SQLITE_DDL:
        await conn.execute(stmt)
    await conn.commit()
