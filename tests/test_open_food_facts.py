"""OFF Open Prices client — HTTP mocked, no live network."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from ingest import open_food_facts as off

# Capture the real class up-front. monkeypatch will replace
# `httpx.AsyncClient` globally (because `off.httpx` IS `httpx`), so the
# fake has to construct from this captured reference or it self-recurses.
_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _mock_transport(pages: list[list[dict[str, Any]]]) -> httpx.MockTransport:
    """Return an httpx MockTransport that serves pages sequentially.

    Each call consumes one page; once exhausted, returns an empty page so
    the client's pagination loop terminates.
    """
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


async def test_fetch_for_category_paginates_and_emits_observations(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    # Two pages of items, second page short → pagination terminates after page 2.
    page1 = [{"price": 2.5} for _ in range(off.PAGE_SIZE)]
    page2 = [{"price": 3.5} for _ in range(10)]

    def fake_async_client_paginated(*_args: Any, **_kwargs: Any) -> httpx.AsyncClient:
        return _REAL_ASYNC_CLIENT(transport=_mock_transport([page1, page2]))

    monkeypatch.setattr(off.httpx, "AsyncClient", fake_async_client_paginated)

    raw_path, observations = await off.fetch_for_category(category="dairy", region="US-NY")

    assert Path(raw_path).is_file()
    assert len(observations) == off.PAGE_SIZE + 10
    assert all(o.source == "off" for o in observations)
    assert all(o.tier is None for o in observations)
    assert all(o.region == "US-NY" for o in observations)


async def test_fetch_drops_items_with_missing_or_invalid_price(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    page = [
        {"price": 4.0},
        {"price": None},
        {"price": "not a number"},
        {"price": -1.0},
        {},
        {"price": 5.5},
    ]

    def fake_async_client_drops(*_args: Any, **_kwargs: Any) -> httpx.AsyncClient:
        return _REAL_ASYNC_CLIENT(transport=_mock_transport([page]))

    monkeypatch.setattr(off.httpx, "AsyncClient", fake_async_client_drops)

    _raw_path, observations = await off.fetch_for_category(category="bakery", region="GB")
    prices = sorted(o.price for o in observations)
    assert prices == [4.0, 5.5]


def test_country_from_region_takes_first_segment() -> None:
    assert off._country_from_region("US-NY") == "US"
    assert off._country_from_region("us") == "US"
    assert off._country_from_region("NO") == "NO"


async def test_unknown_category_raises(_dry_run: Path) -> None:
    with pytest.raises(ValueError, match="no OFF mapping"):
        await off.fetch_for_category(category="not_a_real_category", region="US")
