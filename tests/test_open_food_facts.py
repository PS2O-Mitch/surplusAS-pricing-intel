"""OFF Open Prices client — HTTP mocked, no live network.

The OFF Open Prices API ignores `categories_tags` filtering and its
country filters return zero rows; only `currency` narrows results
server-side. The category match is done post-fetch against each item's
nested `product.categories_tags`. These tests pin that behavior so a
future "let me just pass categories_tags to the API" doesn't silently
revert.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from ingest import open_food_facts as off

_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _mock_transport(pages: list[list[dict[str, Any]]]) -> httpx.MockTransport:
    page_iter = iter(pages)

    def handler(request: httpx.Request) -> httpx.Response:
        try:
            items = next(page_iter)
        except StopIteration:
            items = []
        return httpx.Response(200, json={"items": items, "page": 0, "size": len(items)})

    return httpx.MockTransport(handler)


@pytest.fixture
def _dry_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _item(*, price: float | None = 4.0, tags: list[str] | None = None) -> dict[str, Any]:
    return {"price": price, "product": {"categories_tags": tags or []}}


async def test_post_fetch_matches_only_target_category(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    page = [
        _item(price=2.50, tags=["en:dairies", "en:fermented-foods"]),  # match
        _item(price=3.00, tags=["en:dairies"]),  # match
        _item(price=99.00, tags=["en:bakery-products"]),  # different cat — drop
        _item(price=1.00, tags=[]),  # untagged — drop
        _item(price=4.50, tags=["en:beverages"]),  # different cat — drop
    ]

    def fake(*_a: Any, **_kw: Any) -> httpx.AsyncClient:
        return _REAL_ASYNC_CLIENT(transport=_mock_transport([page]))

    monkeypatch.setattr(off.httpx, "AsyncClient", fake)

    raw_path, observations = await off.fetch_for_category(category="dairy", region="US")
    assert Path(raw_path).is_file()
    prices = sorted(o.price for o in observations)
    assert prices == [2.50, 3.00]


async def test_invalid_prices_dropped_after_category_match(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    page = [
        _item(price=2.0, tags=["en:bakery-products"]),
        _item(price=None, tags=["en:bakery-products"]),
        _item(price=-1.0, tags=["en:bakery-products"]),
        _item(price="not numeric", tags=["en:bakery-products"]),  # type: ignore[arg-type]
        _item(price=5.5, tags=["en:bakery-products"]),
    ]

    def fake(*_a: Any, **_kw: Any) -> httpx.AsyncClient:
        return _REAL_ASYNC_CLIENT(transport=_mock_transport([page]))

    monkeypatch.setattr(off.httpx, "AsyncClient", fake)

    _raw_path, observations = await off.fetch_for_category(category="bakery", region="US")
    prices = sorted(o.price for o in observations)
    assert prices == [2.0, 5.5]


async def test_unmapped_region_skips_with_no_observations(_dry_run: Path) -> None:
    """No currency for the region → short-circuit, never hit the API."""
    raw_path, observations = await off.fetch_for_category(category="produce", region="ZZ-Atlantis")
    assert Path(raw_path).is_file()
    assert observations == []


async def test_unknown_category_raises(_dry_run: Path) -> None:
    with pytest.raises(ValueError, match="no OFF mapping"):
        await off.fetch_for_category(category="not_a_real_category", region="US")


async def test_three_segment_us_region_resolves_to_usd(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    """`US-FL-Hillsborough` should still scope OFF to USD."""
    captured_params: dict[str, Any] = {}

    def fake(*_a: Any, **_kw: Any) -> httpx.AsyncClient:
        def handler(request: httpx.Request) -> httpx.Response:
            captured_params.update(request.url.params)
            return httpx.Response(200, json={"items": [], "page": 1, "size": 0})

        return _REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(off.httpx, "AsyncClient", fake)

    await off.fetch_for_category(category="dairy", region="US-FL-Hillsborough")
    assert captured_params.get("currency") == "USD"


def test_currency_from_region_lookup_table() -> None:
    assert off._currency_from_region("US") == "USD"
    assert off._currency_from_region("US-NY") == "USD"
    assert off._currency_from_region("US-FL-Hillsborough") == "USD"
    assert off._currency_from_region("GB") == "GBP"
    assert off._currency_from_region("NO") == "NOK"
    assert off._currency_from_region("ZZ") is None


def test_item_match_walks_product_categories_tags() -> None:
    target = off.SURPLUSAS_TO_OFF_TAGS["produce"]
    assert off._item_matches_category(
        {"product": {"categories_tags": ["en:fruits", "en:apples"]}}, target
    )
    assert off._item_matches_category({"product": {"categories_tags": ["en:vegetables"]}}, target)
    assert not off._item_matches_category({"product": {"categories_tags": ["en:dairies"]}}, target)
    # Robustness: missing or malformed product/tags must not crash.
    assert not off._item_matches_category({}, target)
    assert not off._item_matches_category({"product": None}, target)
    assert not off._item_matches_category({"product": {"categories_tags": None}}, target)
