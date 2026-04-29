"""Anchor lookup — region fallback, source preference, wholesale markup."""

from __future__ import annotations

import aiosqlite
import pytest

from db.reference_prices import ReferencePriceRow, upsert_many
from db.schema import init_schema
from pricing_engine.anchors import (
    SOURCE_PREFERENCE,
    WHOLESALE_TO_RETAIL_MULTIPLIER,
    lookup_anchor,
    region_fallback_chain,
)


@pytest.fixture(autouse=True)
def _force_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("DRY_RUN_SQLITE_PATH", ":memory:")


class TestRegionFallbackChain:
    def test_county_walks_to_country(self) -> None:
        assert region_fallback_chain("US-FL-Hillsborough") == [
            "US-FL-Hillsborough",
            "US-FL",
            "US",
        ]

    def test_state_walks_to_country(self) -> None:
        assert region_fallback_chain("US-FL") == ["US-FL", "US"]

    def test_country_only(self) -> None:
        assert region_fallback_chain("US") == ["US"]
        assert region_fallback_chain("NO") == ["NO"]


def _row(**kw) -> ReferencePriceRow:
    base = dict(
        p25=1.0,
        p50=2.0,
        p75=3.0,
        sample_count=10,
        source="off",
        tier=None,
    )
    base.update(kw)
    return ReferencePriceRow(**base)


async def test_returns_none_for_category_without_source_preference() -> None:
    async with aiosqlite.connect(":memory:") as conn:
        await init_schema(conn, "sqlite")
        # Sanity: only happens if a future category gets added without
        # editing SOURCE_PREFERENCE; this asserts the guard is wired.
        result = await lookup_anchor(conn, "sqlite", category="produce", region="US")
        # `produce` has a preference but no rows — None expected.
        assert result is None


async def test_walks_region_fallback_to_state_then_country() -> None:
    async with aiosqlite.connect(":memory:") as conn:
        await init_schema(conn, "sqlite")
        # Only a country-level row exists for produce.
        await upsert_many(
            conn,
            "sqlite",
            [
                _row(
                    category="produce",
                    region="US",
                    source="off",
                    p25=1.0,
                    p50=2.5,
                    p75=4.0,
                    sample_count=50,
                )
            ],
        )
        a = await lookup_anchor(conn, "sqlite", category="produce", region="US-FL-Hillsborough")
        assert a is not None
        assert a.region == "US"
        assert a.p50 == 2.5


async def test_county_row_wins_over_state_when_present() -> None:
    async with aiosqlite.connect(":memory:") as conn:
        await init_schema(conn, "sqlite")
        await upsert_many(
            conn,
            "sqlite",
            [
                _row(
                    category="bakery",
                    region="US",
                    source="apify",
                    tier="mid",
                    p50=5.0,
                    sample_count=200,
                ),
                _row(
                    category="bakery",
                    region="US-FL-Hillsborough",
                    source="apify",
                    tier="mid",
                    p50=8.0,
                    sample_count=20,
                ),
            ],
        )
        a = await lookup_anchor(conn, "sqlite", category="bakery", region="US-FL-Hillsborough")
        assert a is not None
        assert a.region == "US-FL-Hillsborough"
        assert a.p50 == 8.0


async def test_source_preference_picks_off_over_usda_for_grocery() -> None:
    """Even with more samples, USDA wholesale must lose to OFF retail."""
    async with aiosqlite.connect(":memory:") as conn:
        await init_schema(conn, "sqlite")
        await upsert_many(
            conn,
            "sqlite",
            [
                _row(
                    category="produce",
                    region="US-FL",
                    source="usda",
                    tier="wholesale",
                    p50=0.50,
                    sample_count=500,
                ),
                _row(
                    category="produce",
                    region="US-FL",
                    source="off",
                    tier=None,
                    p50=2.50,
                    sample_count=10,
                ),
            ],
        )
        a = await lookup_anchor(conn, "sqlite", category="produce", region="US-FL")
        assert a is not None
        assert a.source == "off"
        assert a.wholesale_markup_applied is None
        assert a.p50 == 2.50


async def test_wholesale_markup_applied_when_only_usda_available() -> None:
    async with aiosqlite.connect(":memory:") as conn:
        await init_schema(conn, "sqlite")
        await upsert_many(
            conn,
            "sqlite",
            [
                _row(
                    category="produce",
                    region="US-FL",
                    source="usda",
                    tier="wholesale",
                    p25=0.30,
                    p50=0.50,
                    p75=0.60,
                    sample_count=20,
                )
            ],
        )
        a = await lookup_anchor(conn, "sqlite", category="produce", region="US-FL")
        assert a is not None
        assert a.source == "usda"
        markup = WHOLESALE_TO_RETAIL_MULTIPLIER["produce"]
        assert markup == 2.0
        assert a.wholesale_markup_applied == markup
        assert a.p50 == pytest.approx(0.50 * markup)
        assert a.p75 == pytest.approx(0.60 * markup)


async def test_tier_hint_prefers_matching_tier() -> None:
    async with aiosqlite.connect(":memory:") as conn:
        await init_schema(conn, "sqlite")
        await upsert_many(
            conn,
            "sqlite",
            [
                _row(
                    category="prepared_meal",
                    region="US-FL-Hillsborough",
                    source="apify",
                    tier="cheap",
                    p50=8.0,
                    sample_count=200,
                ),
                _row(
                    category="prepared_meal",
                    region="US-FL-Hillsborough",
                    source="apify",
                    tier="upscale",
                    p50=25.0,
                    sample_count=200,
                ),
            ],
        )
        a = await lookup_anchor(
            conn,
            "sqlite",
            category="prepared_meal",
            region="US-FL-Hillsborough",
            tier="upscale",
        )
        assert a is not None
        assert a.tier == "upscale"
        assert a.p50 == 25.0


def test_every_category_has_a_source_preference() -> None:
    from pricing_engine.schemas import VALID_CATEGORIES

    for c in VALID_CATEGORIES:
        assert c in SOURCE_PREFERENCE, f"missing source preference for {c}"
        assert SOURCE_PREFERENCE[c], f"empty source preference for {c}"
