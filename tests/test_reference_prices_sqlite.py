"""End-to-end test of the dry-run write path on in-memory SQLite.

Exercises the actual schema DDL and upsert SQL we ship — not a mock —
so a regression in either surfaces here. The Postgres path needs a real
Cloud SQL connection and is covered separately by integration tests
(not yet wired).
"""

from __future__ import annotations

import os

import aiosqlite
import pytest

from db.reference_prices import ReferencePriceRow, upsert_many
from db.schema import init_schema


@pytest.fixture(autouse=True)
def _force_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("DRY_RUN_SQLITE_PATH", ":memory:")
    # Make sure no stale env from the dev shell leaks in.
    for var in ("CLOUD_SQL_INSTANCE", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        monkeypatch.delenv(var, raising=False)
    assert os.environ["DRY_RUN"] == "true"


async def test_upsert_inserts_then_updates_in_place() -> None:
    async with aiosqlite.connect(":memory:") as conn:
        await init_schema(conn, "sqlite")

        first = ReferencePriceRow(
            category="bakery",
            region="US-NY",
            tier="mid",
            source="apify",
            p25=3.0,
            p50=4.5,
            p75=6.0,
            sample_count=120,
        )
        assert await upsert_many(conn, "sqlite", [first]) == 1

        second = first.model_copy(update={"p50": 5.0, "sample_count": 200})
        assert await upsert_many(conn, "sqlite", [second]) == 1

        cursor = await conn.execute(
            "SELECT category, region, tier, source, p25, p50, p75, sample_count "
            "FROM reference_prices"
        )
        rows = await cursor.fetchall()
        assert rows == [("bakery", "US-NY", "mid", "apify", 3.0, 5.0, 6.0, 200)]


async def test_null_tier_collapses_with_empty_string_tier() -> None:
    """The `COALESCE(tier, '')` unique index must treat NULL and '' as the same cell."""
    async with aiosqlite.connect(":memory:") as conn:
        await init_schema(conn, "sqlite")

        base = dict(
            category="produce",
            region="US",
            source="usda",
            p25=1.0,
            p50=1.5,
            p75=2.0,
            sample_count=10,
        )
        with_null = ReferencePriceRow(tier=None, **base)
        with_empty = ReferencePriceRow(
            tier="", p50=1.7, **{k: v for k, v in base.items() if k != "p50"}
        )
        # Validator must rewrite "" → None before the row hits the DB so
        # the COALESCE(tier,'') uniqueness cell collapses both cases.
        assert with_empty.tier is None

        await upsert_many(conn, "sqlite", [with_null])
        await upsert_many(conn, "sqlite", [with_empty])

        cursor = await conn.execute("SELECT COUNT(*), MAX(p50) FROM reference_prices")
        count, p50 = await cursor.fetchone()
        assert count == 1
        assert p50 == 1.7


async def test_invalid_source_rejected() -> None:
    with pytest.raises(ValueError):
        ReferencePriceRow(
            category="bakery",
            region="US-NY",
            source="bogus",
            p25=1.0,
            p50=1.0,
            p75=1.0,
            sample_count=1,
        )


async def test_different_sources_for_same_cell_coexist() -> None:
    """A cell can have one row per source — apify and off should not collide."""
    async with aiosqlite.connect(":memory:") as conn:
        await init_schema(conn, "sqlite")

        base = dict(
            category="dairy",
            region="US-NY",
            tier=None,
            p25=2.0,
            p50=3.0,
            p75=4.0,
            sample_count=50,
        )
        await upsert_many(
            conn,
            "sqlite",
            [
                ReferencePriceRow(source="apify", **base),
                ReferencePriceRow(source="off", **base),
            ],
        )

        cursor = await conn.execute("SELECT COUNT(*) FROM reference_prices")
        (count,) = await cursor.fetchone()
        assert count == 2
