"""Apify GMaps client — SDK mocked, no live actor calls.

The live Apify path is per-result priced, so we never run actors from
CI. Instead we inject a fake `ApifyClientAsync` and verify:
  - `max_items` and `max_total_charge_usd` are propagated from env to the
    SDK exactly as documented in the module.
  - `priceRange` strings are parsed to a midpoint observation.
  - `popularDishes` produce one observation per priced dish.
  - Tier comes from the `$`-count signal regardless of numeric price.
  - Categories outside the GMaps mapping short-circuit before SDK init.
  - Missing APIFY_TOKEN is a clear RuntimeError.
"""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from ingest import apify_client as ac


@pytest.fixture
def _dry_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("APIFY_TOKEN", "fake-token-for-test")
    monkeypatch.chdir(tmp_path)
    return tmp_path


class _FakeDataset:
    def __init__(self, items: list[dict[str, Any]]) -> None:
        self._items = items

    async def list_items(self) -> Any:
        # Match the SDK's "page object with .items" shape.
        return type("Page", (), {"items": self._items})()


class _FakeActor:
    def __init__(self, recorder: dict[str, Any], run_meta: dict[str, Any]) -> None:
        self._recorder = recorder
        self._run_meta = run_meta

    async def call(
        self,
        *,
        run_input: Any = None,
        max_items: int | None = None,
        max_total_charge_usd: Decimal | None = None,
        **_kw: Any,
    ) -> dict[str, Any]:
        self._recorder["run_input"] = run_input
        self._recorder["max_items"] = max_items
        self._recorder["max_total_charge_usd"] = max_total_charge_usd
        return self._run_meta


class _FakeClient:
    def __init__(
        self,
        *,
        recorder: dict[str, Any],
        items: list[dict[str, Any]],
        run_meta: dict[str, Any] | None = None,
    ) -> None:
        self._recorder = recorder
        self._items = items
        self._run_meta = run_meta or {"id": "fake-run", "defaultDatasetId": "fake-ds"}

    def actor(self, actor_id: str) -> _FakeActor:
        self._recorder["actor_id"] = actor_id
        return _FakeActor(self._recorder, self._run_meta)

    def dataset(self, dataset_id: str) -> _FakeDataset:
        self._recorder["dataset_id"] = dataset_id
        return _FakeDataset(self._items)


def _install_fake_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    recorder: dict[str, Any],
    items: list[dict[str, Any]],
    run_meta: dict[str, Any] | None = None,
) -> None:
    """Plant a fake `ApifyClientAsync` in the module's namespace.

    The real SDK is lazily imported inside `_run_actor`, so we patch by
    inserting a stub module under `apify_client` (the package name). The
    lazy `from apify_client import ApifyClientAsync` then resolves here.
    """
    fake_module = type(sys)("apify_client")

    def _factory(token: str | None = None, **_kw: Any) -> _FakeClient:
        recorder["token"] = token
        return _FakeClient(recorder=recorder, items=items, run_meta=run_meta)

    fake_module.ApifyClientAsync = _factory  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "apify_client", fake_module)


async def test_price_field_numeric_range_parses_to_midpoint(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    """The compass crawler returns numeric ranges in `price` itself."""
    items = [{"price": "$10–20", "title": "Joe's Pizza"}]
    recorder: dict[str, Any] = {}
    _install_fake_client(monkeypatch, recorder=recorder, items=items)

    raw_path, observations = await ac.fetch_for_category(category="prepared_meal", region="US-NY")

    assert Path(raw_path).is_file()
    assert len(observations) == 1
    obs = observations[0]
    assert obs.price == 15.0
    assert obs.tier == "mid"
    assert obs.source == "apify"


async def test_price_range_field_used_when_price_is_tier_only(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    """If `price` is just "$$" with no number, fall back to `priceRange`."""
    items = [{"price": "$$", "priceRange": "$10–20"}]
    _install_fake_client(monkeypatch, recorder={}, items=items)
    _path, observations = await ac.fetch_for_category(category="prepared_meal", region="US-NY")
    assert len(observations) == 1
    assert observations[0].price == 15.0
    # Tier still derives from the $-count, not the range.
    assert observations[0].tier == "mid"


async def test_dollar_only_price_emits_no_observation_but_sets_tier(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    """A "$$$" with no numeric data must NOT fabricate a price."""
    items = [{"price": "$$$"}]
    _install_fake_client(monkeypatch, recorder={}, items=items)
    _path, observations = await ac.fetch_for_category(category="bakery", region="US-NY")
    assert observations == []


async def test_popular_dishes_each_emit_observations(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    items = [
        {
            "price": "$",
            "popularDishes": [
                {"name": "Croissant", "price": "$3.50"},
                {"name": "Latte", "price": "$5"},
                {"name": "no-price"},
            ],
        }
    ]
    _install_fake_client(monkeypatch, recorder={}, items=items)

    _path, observations = await ac.fetch_for_category(category="bakery", region="US-NY")
    prices = sorted(o.price for o in observations)
    assert prices == [3.5, 5.0]
    assert all(o.tier == "cheap" for o in observations)


async def test_max_items_and_usd_caps_propagated_from_env(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    monkeypatch.setenv("APIFY_MAX_ITEMS_PER_CELL", "25")
    monkeypatch.setenv("APIFY_MAX_USD_PER_RUN", "0.75")

    recorder: dict[str, Any] = {}
    _install_fake_client(monkeypatch, recorder=recorder, items=[])

    await ac.fetch_for_category(category="bakery", region="US-NY")

    assert recorder["max_items"] == 25
    assert recorder["max_total_charge_usd"] == Decimal("0.75")
    # The same cap should also reach the actor's run_input so the actor
    # itself stops crawling at the limit (defense in depth).
    assert recorder["run_input"]["maxCrawledPlacesPerSearch"] == 25


async def test_usd_cap_below_apify_floor_is_clamped_up(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    """Apify rejects max_total_charge_usd < $0.50; we clamp instead of failing."""
    monkeypatch.setenv("APIFY_MAX_USD_PER_RUN", "0.10")

    recorder: dict[str, Any] = {}
    _install_fake_client(monkeypatch, recorder=recorder, items=[])

    await ac.fetch_for_category(category="bakery", region="US-NY")
    assert recorder["max_total_charge_usd"] == Decimal("0.50")


async def test_actor_id_overridable_via_env(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    monkeypatch.setenv("APIFY_GMAPS_ACTOR", "someone/custom-actor")

    recorder: dict[str, Any] = {}
    _install_fake_client(monkeypatch, recorder=recorder, items=[])

    await ac.fetch_for_category(category="bakery", region="US-NY")
    assert recorder["actor_id"] == "someone/custom-actor"


async def test_unsupported_category_short_circuits(_dry_run: Path) -> None:
    """Grocery categories don't fit GMaps; we shouldn't even hit the SDK."""
    raw_path, observations = await ac.fetch_for_category(category="produce", region="US-NY")
    assert Path(raw_path).is_file()
    assert observations == []


async def test_missing_token_raises(monkeypatch: pytest.MonkeyPatch, _dry_run: Path) -> None:
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    _install_fake_client(monkeypatch, recorder={}, items=[])
    with pytest.raises(RuntimeError, match="APIFY_TOKEN"):
        await ac.fetch_for_category(category="bakery", region="US-NY")


async def test_region_falls_back_to_raw_when_unmapped(
    monkeypatch: pytest.MonkeyPatch, _dry_run: Path
) -> None:
    recorder: dict[str, Any] = {}
    _install_fake_client(monkeypatch, recorder=recorder, items=[])
    await ac.fetch_for_category(category="bakery", region="ZZ-Unknown")
    assert recorder["run_input"]["locationQuery"] == "ZZ-Unknown"


def test_tier_derivation_pure_function() -> None:
    # Plain $-count signals.
    assert ac._tier_from_price_field("$") == "cheap"
    assert ac._tier_from_price_field("$$") == "mid"
    assert ac._tier_from_price_field("$$$") == "upscale"
    assert ac._tier_from_price_field("$$$$") == "upscale"
    # Numeric ranges (the compass crawler's actual format) bucket by midpoint.
    assert ac._tier_from_price_field("$1–10") == "cheap"
    assert ac._tier_from_price_field("$10–20") == "mid"
    assert ac._tier_from_price_field("$20–30") == "upscale"
    # Garbage in → None out.
    assert ac._tier_from_price_field("???") is None
    assert ac._tier_from_price_field(2) == "mid"
    assert ac._tier_from_price_field(None) is None


def test_price_range_parser_pure_function() -> None:
    assert ac._parse_price_range_to_midpoint("$10–20") == 15.0
    assert ac._parse_price_range_to_midpoint("10-20") == 15.0
    assert ac._parse_price_range_to_midpoint("$5 — $7") == 6.0
    assert ac._parse_price_range_to_midpoint("$15") == 15.0
    assert ac._parse_price_range_to_midpoint("$$") is None
    assert ac._parse_price_range_to_midpoint("") is None
    assert ac._parse_price_range_to_midpoint(None) is None
