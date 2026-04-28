"""USDA NASS Quickstats client — HTTP mocked, no live network.

Locks in the design choices that make NASS data safe to land:
  - $/LB filter: rows in $/CWT, $/BU, $/TON etc. must be dropped.
  - NASS suppression sentinels ((D), (NA), ...) must be dropped.
  - Categories outside the produce mapping must short-circuit and emit
    no observations (NASS doesn't have data we can use for them yet).
  - Non-US regions must short-circuit (NASS is US-only).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from ingest import usda_nass

_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _mock_transport(rows_per_call: list[list[dict[str, Any]]]) -> httpx.MockTransport:
    """Serve a fresh `data` list per call; one call per commodity."""
    call_iter = iter(rows_per_call)

    def handler(request: httpx.Request) -> httpx.Response:
        try:
            rows = next(call_iter)
        except StopIteration:
            rows = []
        return httpx.Response(200, json={"data": rows})

    return httpx.MockTransport(handler)


@pytest.fixture
def _dry_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("USDA_NASS_API_KEY", "fake-key-for-test")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _row(*, commodity: str, value: str, unit: str = "$ / LB") -> dict[str, Any]:
    return {
        "commodity_desc": commodity,
        "value": value,
        "unit_desc": unit,
        "year": 2025,
        "state_alpha": "NY",
    }


async def test_units_convert_to_per_lb(monkeypatch: pytest.MonkeyPatch, _dry_run: Path) -> None:
    """LB stays as-is, CWT divides by 100, TON by 2000, BOX is dropped."""
    rows = [
        _row(commodity="APPLES", value="1.50"),  # $/LB → 1.50
        _row(commodity="APPLES", value="50.00", unit="$ / CWT"),  # → 0.50
        _row(commodity="APPLES", value="2000", unit="$ / TON"),  # → 1.00
        _row(commodity="APPLES", value="20", unit="$ / BOX"),  # dropped
        _row(commodity="APPLES", value="40", unit="$ / BU"),  # dropped
    ]
    # 6 commodities in the produce mapping → 6 pages.
    pages = [rows] + [[] for _ in range(5)]

    def fake_async_client(*_a: Any, **_kw: Any) -> httpx.AsyncClient:
        return _REAL_ASYNC_CLIENT(transport=_mock_transport(pages))

    monkeypatch.setattr(usda_nass.httpx, "AsyncClient", fake_async_client)

    _raw_path, observations = await usda_nass.fetch_for_category(category="produce", region="US-NY")
    prices = sorted(o.price for o in observations)
    assert prices == [0.50, 1.00, 1.50]
    assert all(o.source == "usda" for o in observations)
    # NASS rows must be tagged wholesale so retail formulas can filter
    # or apply a markup at lookup time.
    assert all(o.tier == "wholesale" for o in observations)


async def test_400_invalid_query_handled_as_empty(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    """When NASS reports 400 'invalid query' for a commodity, skip it
    rather than failing the cell. FL has no APPLES rows, for example."""

    def handler(request) -> httpx.Response:
        commodity = request.url.params.get("commodity_desc")
        if commodity == "APPLES":
            return httpx.Response(400, json={"error": ["bad request - invalid query"]})
        return httpx.Response(200, json={"data": [_row(commodity=commodity, value="1.00")]})

    def fake(*_a: Any, **_kw: Any) -> httpx.AsyncClient:
        return _REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(usda_nass.httpx, "AsyncClient", fake)

    _raw_path, observations = await usda_nass.fetch_for_category(category="produce", region="US-FL")
    # APPLES drops out, the other 5 each contribute 1 observation.
    assert len(observations) == len(usda_nass.SURPLUSAS_TO_NASS_COMMODITIES["produce"]) - 1


async def test_suppressed_value_sentinels_are_dropped(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    rows = [
        _row(commodity="APPLES", value="(D)"),
        _row(commodity="APPLES", value="(NA)"),
        _row(commodity="APPLES", value="(Z)"),
        _row(commodity="APPLES", value="(X)"),
        _row(commodity="APPLES", value=""),
        _row(commodity="APPLES", value="2.50"),
    ]
    pages = [rows] + [[] for _ in range(5)]

    def fake_async_client(*_a: Any, **_kw: Any) -> httpx.AsyncClient:
        return _REAL_ASYNC_CLIENT(transport=_mock_transport(pages))

    monkeypatch.setattr(usda_nass.httpx, "AsyncClient", fake_async_client)

    _raw_path, observations = await usda_nass.fetch_for_category(category="produce", region="US-NY")
    assert [o.price for o in observations] == [2.50]


async def test_value_with_thousands_separator_parses(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    rows = [_row(commodity="APPLES", value="1,234.56")]
    pages = [rows] + [[] for _ in range(5)]

    def fake_async_client(*_a: Any, **_kw: Any) -> httpx.AsyncClient:
        return _REAL_ASYNC_CLIENT(transport=_mock_transport(pages))

    monkeypatch.setattr(usda_nass.httpx, "AsyncClient", fake_async_client)

    _raw_path, observations = await usda_nass.fetch_for_category(category="produce", region="US-NY")
    assert [o.price for o in observations] == [1234.56]


async def test_unsupported_category_short_circuits(_dry_run: Path) -> None:
    """`dairy`, `bakery`, etc. have no NASS commodity mapping yet."""
    raw_path, observations = await usda_nass.fetch_for_category(category="dairy", region="US-NY")
    assert Path(raw_path).is_file()
    assert observations == []


async def test_non_us_region_short_circuits(_dry_run: Path) -> None:
    raw_path, observations = await usda_nass.fetch_for_category(category="produce", region="GB")
    assert Path(raw_path).is_file()
    assert observations == []


async def test_missing_api_key_raises(monkeypatch: pytest.MonkeyPatch, _dry_run: Path) -> None:
    monkeypatch.delenv("USDA_NASS_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="USDA_NASS_API_KEY"):
        await usda_nass.fetch_for_category(category="produce", region="US-NY")


def test_country_state_split() -> None:
    assert usda_nass._country_state_from_region("US-NY") == ("US", "NY")
    assert usda_nass._country_state_from_region("US") == ("US", None)
    assert usda_nass._country_state_from_region("GB") == ("GB", None)
