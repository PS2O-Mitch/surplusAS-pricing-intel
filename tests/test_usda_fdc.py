"""USDA FDC client — catalog fetch only, no observations emitted.

These tests pin the documented behavior: FDC has no retail prices, so
`fetch_for_category` must return an empty observation list even on a
successful fetch. If a future change wires a real price source, the
"empty observations" assertion is the canary that needs to be flipped.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from ingest import usda_fdc

_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _mock_transport(foods_pages: list[list[dict[str, Any]]]) -> httpx.MockTransport:
    page_iter = iter(foods_pages)

    def handler(request: httpx.Request) -> httpx.Response:
        try:
            foods = next(page_iter)
        except StopIteration:
            foods = []
        return httpx.Response(200, json={"foods": foods, "totalHits": len(foods)})

    return httpx.MockTransport(handler)


@pytest.fixture
def _dry_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("USDA_FDC_API_KEY", "fake-key-for-test")
    monkeypatch.chdir(tmp_path)
    return tmp_path


async def test_fetch_lands_catalog_but_emits_no_observations(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    foods = [{"description": "apple", "fdcId": 1}, {"description": "banana", "fdcId": 2}]

    def fake_async_client(*_args: Any, **_kwargs: Any) -> httpx.AsyncClient:
        return _REAL_ASYNC_CLIENT(transport=_mock_transport([foods]))

    monkeypatch.setattr(usda_fdc.httpx, "AsyncClient", fake_async_client)

    raw_path, observations = await usda_fdc.fetch_for_category(category="produce")

    assert Path(raw_path).is_file()
    # Catalog landed but no price observations — FDC has no prices.
    # If you're flipping this, you've wired a real price source; update
    # the module docstring before flipping.
    assert observations == []


async def test_fetch_requires_api_key(monkeypatch: pytest.MonkeyPatch, _dry_run: Path) -> None:
    monkeypatch.delenv("USDA_FDC_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="USDA_FDC_API_KEY"):
        await usda_fdc.fetch_for_category(category="produce")


async def test_fetch_rejects_unknown_category(_dry_run: Path) -> None:
    with pytest.raises(ValueError, match="no FDC mapping"):
        await usda_fdc.fetch_for_category(category="not_a_real_category")
