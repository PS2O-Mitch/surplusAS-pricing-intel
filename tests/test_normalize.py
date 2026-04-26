"""Aggregation math: percentile bucketing of price observations."""

from __future__ import annotations

import pytest

from ingest.normalize import MIN_OBSERVATIONS_PER_CELL, PriceObservation, aggregate


def _obs(
    *,
    category: str = "bakery",
    region: str = "US-NY",
    tier: str | None = None,
    source: str = "off",
    price: float,
) -> PriceObservation:
    return PriceObservation(category=category, region=region, tier=tier, source=source, price=price)


def test_aggregate_groups_by_cell_and_emits_percentiles() -> None:
    prices = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    rows = aggregate(_obs(price=p) for p in prices)
    assert len(rows) == 1
    row = rows[0]
    assert row.sample_count == 10
    # Inclusive quartiles of 1..10 are [3.25, 5.5, 7.75].
    assert row.p25 == pytest.approx(3.25)
    assert row.p50 == pytest.approx(5.5)
    assert row.p75 == pytest.approx(7.75)


def test_aggregate_drops_cells_below_threshold() -> None:
    rows = aggregate([_obs(price=float(i)) for i in range(1, MIN_OBSERVATIONS_PER_CELL)])
    assert rows == []


def test_aggregate_separates_tiers() -> None:
    obs = [_obs(tier="cheap", price=2.0)] * MIN_OBSERVATIONS_PER_CELL + [
        _obs(tier="upscale", price=10.0)
    ] * MIN_OBSERVATIONS_PER_CELL
    rows = aggregate(obs)
    tiers = sorted(r.tier for r in rows)
    assert tiers == ["cheap", "upscale"]
    by_tier = {r.tier: r for r in rows}
    assert by_tier["cheap"].p50 == pytest.approx(2.0)
    assert by_tier["upscale"].p50 == pytest.approx(10.0)


def test_aggregate_separates_sources() -> None:
    enough = MIN_OBSERVATIONS_PER_CELL
    obs = [_obs(source="off", price=3.0)] * enough + [_obs(source="apify", price=8.0)] * enough
    rows = aggregate(obs)
    assert {r.source for r in rows} == {"off", "apify"}


def test_aggregate_rejects_unknown_source() -> None:
    with pytest.raises(ValueError):
        # Construct a valid observation, then mutate `source` to something
        # the registry won't accept. Pydantic blocks the obvious
        # constructor path so we do this by-passing for the test.
        good = _obs(price=1.0)
        bad = good.model_copy(update={"source": "bogus"})
        aggregate([bad])
