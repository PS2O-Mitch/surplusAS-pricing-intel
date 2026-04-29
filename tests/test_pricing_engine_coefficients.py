"""Coefficient loader — region fallback + cache TTL behaviour."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import aiosqlite
import pytest

from db.schema import init_schema
from pricing_engine import coefficients as coeffs_mod
from pricing_engine.coefficients import clear_cache, load_latest


@pytest.fixture(autouse=True)
def _force_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("DRY_RUN_SQLITE_PATH", ":memory:")
    clear_cache()


_FLAT_CURVE = json.dumps({"breakpoints": [[0.0, 0.0]]})


async def _insert_row(
    conn: aiosqlite.Connection,
    *,
    category: str,
    region: str,
    version: int,
    base_discount: float,
    effective_at: datetime | None = None,
    source: str = "seed",
) -> None:
    await conn.execute(
        "INSERT INTO pricing_coefficients "
        "(category, region, version, base_discount, expiry_curve, "
        " inventory_curve, time_of_day_curve, effective_at, source) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            category,
            region,
            version,
            base_discount,
            _FLAT_CURVE,
            _FLAT_CURVE,
            _FLAT_CURVE,
            (effective_at or datetime.now(UTC)).isoformat(),
            source,
        ),
    )
    await conn.commit()


async def test_returns_none_when_no_row_anywhere_in_chain() -> None:
    async with aiosqlite.connect(":memory:") as conn:
        await init_schema(conn, "sqlite")
        result = await load_latest(conn, "sqlite", category="bakery", region="US-FL-Hillsborough")
        assert result is None


async def test_falls_back_county_to_country() -> None:
    async with aiosqlite.connect(":memory:") as conn:
        await init_schema(conn, "sqlite")
        await _insert_row(conn, category="bakery", region="US", version=1, base_discount=0.40)
        result = await load_latest(conn, "sqlite", category="bakery", region="US-FL-Hillsborough")
        assert result is not None
        assert result.region == "US"
        assert result.base_discount == 0.40


async def test_picks_latest_effective_at_over_higher_version_number() -> None:
    """ORDER BY effective_at DESC — re-seeding with effective_at=now wins."""
    async with aiosqlite.connect(":memory:") as conn:
        await init_schema(conn, "sqlite")
        old = datetime(2025, 1, 1, tzinfo=UTC)
        new = datetime(2026, 1, 1, tzinfo=UTC)
        await _insert_row(
            conn,
            category="produce",
            region="US",
            version=2,
            base_discount=0.99,
            effective_at=old,
        )
        await _insert_row(
            conn,
            category="produce",
            region="US",
            version=1,
            base_discount=0.25,
            effective_at=new,
        )
        result = await load_latest(conn, "sqlite", category="produce", region="US")
        assert result is not None
        assert result.base_discount == 0.25
        assert result.version == 1


async def test_cache_serves_repeat_lookups_without_hitting_db(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with aiosqlite.connect(":memory:") as conn:
        await init_schema(conn, "sqlite")
        await _insert_row(conn, category="bakery", region="US", version=1, base_discount=0.40)
        first = await load_latest(conn, "sqlite", category="bakery", region="US")
        assert first is not None and first.base_discount == 0.40

        # Mutate the underlying row; cached value should still surface.
        await conn.execute(
            "UPDATE pricing_coefficients SET base_discount = 0.99 "
            "WHERE category = ? AND region = ?",
            ("bakery", "US"),
        )
        await conn.commit()

        cached = await load_latest(conn, "sqlite", category="bakery", region="US")
        assert cached is not None
        assert cached.base_discount == 0.40  # served from cache

        # Force-bypass returns the new value.
        forced = await load_latest(conn, "sqlite", category="bakery", region="US", use_cache=False)
        assert forced is not None
        assert forced.base_discount == 0.99


async def test_cache_expires_after_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_now = [1_000_000.0]

    def _fake_monotonic() -> float:
        return fake_now[0]

    monkeypatch.setattr(coeffs_mod.time, "monotonic", _fake_monotonic)

    async with aiosqlite.connect(":memory:") as conn:
        await init_schema(conn, "sqlite")
        await _insert_row(conn, category="bakery", region="US", version=1, base_discount=0.40)
        first = await load_latest(conn, "sqlite", category="bakery", region="US")
        assert first is not None and first.base_discount == 0.40

        await conn.execute(
            "UPDATE pricing_coefficients SET base_discount = 0.55 "
            "WHERE category = ? AND region = ?",
            ("bakery", "US"),
        )
        await conn.commit()

        # Within TTL — still cached.
        fake_now[0] += coeffs_mod.CACHE_TTL_SECONDS - 1
        cached = await load_latest(conn, "sqlite", category="bakery", region="US")
        assert cached is not None and cached.base_discount == 0.40

        # Past TTL — refetch.
        fake_now[0] += 2
        refreshed = await load_latest(conn, "sqlite", category="bakery", region="US")
        assert refreshed is not None and refreshed.base_discount == 0.55


async def test_negative_lookup_is_cached() -> None:
    """A miss should also cache so cold cells don't re-query each call."""
    async with aiosqlite.connect(":memory:") as conn:
        await init_schema(conn, "sqlite")
        first = await load_latest(conn, "sqlite", category="bakery", region="US")
        assert first is None

        # Insert after the negative cache — second call still returns None.
        await _insert_row(conn, category="bakery", region="US", version=1, base_discount=0.40)
        cached = await load_latest(conn, "sqlite", category="bakery", region="US")
        assert cached is None  # negative result still cached
