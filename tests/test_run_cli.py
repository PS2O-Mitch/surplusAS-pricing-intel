"""End-to-end CLI dry-run for the OFF source.

Mocks the OFF HTTP layer, runs through `_run_cell`, and asserts a row
landed in the SQLite database.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import aiosqlite
import httpx
import pytest

from ingest import open_food_facts as off
from ingest.run import _run_cell

_REAL_ASYNC_CLIENT = httpx.AsyncClient


@pytest.fixture
def _isolated_dry_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("DRY_RUN", "true")
    db_path = tmp_path / "pricing_intel.sqlite"
    monkeypatch.setenv("DRY_RUN_SQLITE_PATH", str(db_path))
    monkeypatch.chdir(tmp_path)
    return tmp_path


async def test_off_dry_run_writes_reference_prices_row(
    monkeypatch: pytest.MonkeyPatch, _isolated_dry_run: Path
) -> None:
    # Items must carry product.categories_tags matching the requested
    # 9-cat — the API ignores categories filtering server-side, so OFF
    # does the match post-fetch.
    page = [
        {
            "price": 1.0 + 0.1 * i,
            "product": {"categories_tags": ["en:dairies"]},
        }
        for i in range(20)
    ]

    def fake_async_client(*_args: Any, **_kwargs: Any) -> httpx.AsyncClient:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"items": page})

        return _REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(off.httpx, "AsyncClient", fake_async_client)

    rows_written = await _run_cell(source="off", category="dairy", region="US-NY", dry_run=True)
    assert rows_written == 1

    db_path = _isolated_dry_run / "pricing_intel.sqlite"
    async with aiosqlite.connect(db_path) as conn:
        cursor = await conn.execute(
            "SELECT category, region, source, sample_count FROM reference_prices"
        )
        rows = await cursor.fetchall()
    assert rows == [("dairy", "US-NY", "off", 20)]
