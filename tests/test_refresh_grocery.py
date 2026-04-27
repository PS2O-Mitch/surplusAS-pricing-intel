"""Wiring tests for refresh_off and refresh_nass.

Both wrappers are tiny — they declare constants and call
`_grid.run_grid`. The tests confirm the right `source` reaches the
grid and that the constants haven't drifted from what the design
expects (grocery categories for OFF, produce for NASS, US for OFF
country, US-FL for NASS state).
"""

from __future__ import annotations

import pytest

from jobs import _grid, refresh_nass, refresh_off


def test_off_wrapper_runs_grocery_grid_with_off_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, str, str]] = []

    async def capture(*, source: str, category: str, region: str, dry_run: bool) -> int:
        seen.append((source, category, region))
        return 1

    monkeypatch.setattr(_grid, "_run_cell", capture)
    rc = refresh_off.main(["--dry-run"])
    assert rc == 0

    assert seen == [
        ("off", "produce", "US"),
        ("off", "dairy", "US"),
        ("off", "packaged_goods", "US"),
        ("off", "frozen", "US"),
        ("off", "mixed_bag", "US"),
    ]


def test_off_constants_pin_grocery_focus() -> None:
    """OFF must NOT cover restaurant cats (those are Apify's job)."""
    restaurant_cats = {"prepared_meal", "bakery", "beverage", "deli"}
    assert restaurant_cats.isdisjoint(refresh_off.GROCERY_CATEGORIES)


def test_nass_wrapper_runs_produce_florida_with_usda_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, str, str]] = []

    async def capture(*, source: str, category: str, region: str, dry_run: bool) -> int:
        seen.append((source, category, region))
        return 1

    monkeypatch.setattr(_grid, "_run_cell", capture)
    rc = refresh_nass.main(["--dry-run"])
    assert rc == 0
    assert seen == [("usda", "produce", "US-FL")]


def test_nass_three_segment_region_split_drops_county() -> None:
    """`US-FL-Hillsborough` must yield ('US', 'FL') for NASS state_alpha."""
    from ingest import usda_nass

    assert usda_nass._country_state_from_region("US-FL-Hillsborough") == ("US", "FL")
    assert usda_nass._country_state_from_region("US-FL") == ("US", "FL")
    # Non-2-letter "state" segment is treated as no-state — degrades to NATIONAL.
    assert usda_nass._country_state_from_region("US-California") == ("US", None)
