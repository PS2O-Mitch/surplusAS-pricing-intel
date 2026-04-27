"""Iteration semantics of the Apify Tampa Bay refresh driver.

The cells are real Apify spend, so this never makes a live call — we
patch `_run_cell` to return canned values and verify the driver visits
every (category, region) pair exactly once and aggregates results.
"""

from __future__ import annotations

import pytest

from jobs import refresh_apify


async def test_refresh_grid_visits_every_cell(monkeypatch: pytest.MonkeyPatch) -> None:
    visited: list[tuple[str, str]] = []

    async def fake_run_cell(*, source: str, category: str, region: str, dry_run: bool) -> int:
        assert source == "apify"
        assert dry_run is True
        visited.append((category, region))
        return 2  # pretend each cell yielded 2 rows

    monkeypatch.setattr(refresh_apify, "_run_cell", fake_run_cell)

    results = await refresh_apify.refresh_grid(dry_run=True)

    expected_cells = [
        (cat, reg)
        for reg in refresh_apify.TAMPA_BAY_REGIONS
        for cat in refresh_apify.APIFY_CATEGORIES
    ]
    assert visited == expected_cells
    assert len(results) == 16
    assert all(r.ok for r in results)
    assert sum(r.rows_written for r in results) == 32


async def test_one_cell_failing_doesnt_abort_others(monkeypatch: pytest.MonkeyPatch) -> None:
    async def flaky_run_cell(*, source: str, category: str, region: str, dry_run: bool) -> int:
        if category == "deli" and region == "US-FL-Pasco":
            raise RuntimeError("simulated actor failure")
        return 1

    monkeypatch.setattr(refresh_apify, "_run_cell", flaky_run_cell)

    results = await refresh_apify.refresh_grid(dry_run=True)
    assert len(results) == 16
    fails = [r for r in results if not r.ok]
    assert len(fails) == 1
    assert fails[0].category == "deli"
    assert fails[0].region == "US-FL-Pasco"
    assert "simulated" in (fails[0].error or "")


async def test_summary_includes_per_cell_lines_and_totals(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_run_cell(*, source: str, category: str, region: str, dry_run: bool) -> int:
        return 3

    monkeypatch.setattr(refresh_apify, "_run_cell", fake_run_cell)
    results = await refresh_apify.refresh_grid(dry_run=True)

    summary = refresh_apify.format_summary(results)
    assert "cells: 16" in summary
    assert "failed: 0" in summary
    assert "rows_total: 48" in summary
    # Spot-check that one of the expected cells appears.
    assert "US-FL-Hillsborough" in summary
    assert "bakery" in summary
