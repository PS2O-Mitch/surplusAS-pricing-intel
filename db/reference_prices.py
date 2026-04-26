"""Upsert helper for the `reference_prices` table.

This is the single write path used by every ingest source (Apify, Open
Food Facts, USDA). Sources land raw payloads in GCS, normalize to
(category, region, tier, source) p25/p50/p75 cells, then call
`upsert_many` here. The dialect branch lives in this module so source
modules don't have to care.

Uniqueness is on `(category, region, COALESCE(tier, ''), source)` — a
quarterly re-run for the same cell *replaces* the existing row rather
than appending. (Contrast `pricing_coefficients`, which is append-only;
that's a different table for a reason — see guardrail #4 in CLAUDE.md.)
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from .connection import Dialect

VALID_SOURCES = ("apify", "off", "usda")


class ReferencePriceRow(BaseModel):
    """One (category, region, tier, source) cell of the reference corpus."""

    category: str
    region: str
    tier: str | None = None
    source: str
    p25: float
    p50: float
    p75: float
    sample_count: int = Field(ge=0)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("source")
    @classmethod
    def _valid_source(cls, v: str) -> str:
        if v not in VALID_SOURCES:
            raise ValueError(f"source must be one of {VALID_SOURCES}, got {v!r}")
        return v

    @field_validator("tier")
    @classmethod
    def _normalize_tier(cls, v: str | None) -> str | None:
        # Empty-string tier collapses to NULL so it shares a uniqueness
        # cell with rows that omit tier entirely.
        if v == "":
            return None
        return v


_PG_UPSERT = """
    INSERT INTO reference_prices
        (category, region, tier, source, p25, p50, p75, sample_count, updated_at)
    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
    ON CONFLICT (category, region, (COALESCE(tier, '')), source) DO UPDATE SET
        p25 = EXCLUDED.p25,
        p50 = EXCLUDED.p50,
        p75 = EXCLUDED.p75,
        sample_count = EXCLUDED.sample_count,
        updated_at = EXCLUDED.updated_at
"""


_SQLITE_UPSERT = """
    INSERT INTO reference_prices
        (category, region, tier, source, p25, p50, p75, sample_count, updated_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT (category, region, COALESCE(tier, ''), source) DO UPDATE SET
        p25 = excluded.p25,
        p50 = excluded.p50,
        p75 = excluded.p75,
        sample_count = excluded.sample_count,
        updated_at = excluded.updated_at
"""


def _row_values(row: ReferencePriceRow, dialect: Dialect) -> tuple[Any, ...]:
    # SQLite has no native datetime — store ISO-8601 UTC strings.
    updated = row.updated_at if dialect == "postgres" else row.updated_at.isoformat()
    return (
        row.category,
        row.region,
        row.tier,
        row.source,
        row.p25,
        row.p50,
        row.p75,
        row.sample_count,
        updated,
    )


async def upsert_many(
    conn: Any,
    dialect: Dialect,
    rows: list[ReferencePriceRow],
) -> int:
    """Upsert one or more reference-price rows. Returns the count attempted.

    Caller owns the connection (acquired via `db.acquire()`); this keeps
    the helper composable with whatever transaction boundary the caller
    wants.
    """
    if not rows:
        return 0

    if dialect == "postgres":
        await conn.executemany(_PG_UPSERT, [_row_values(r, "postgres") for r in rows])
        return len(rows)

    await conn.executemany(_SQLITE_UPSERT, [_row_values(r, "sqlite") for r in rows])
    await conn.commit()
    return len(rows)
