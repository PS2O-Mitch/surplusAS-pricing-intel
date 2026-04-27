"""Apify Google Maps actor wrapper → restaurant price observations.

Two safety rails baked in (risk #6 in the design doc — Apify is per-result
priced):

  1. `max_items` cap (APIFY_MAX_ITEMS_PER_CELL, default 100). Passed
     directly to the SDK so the actor stops crawling once the cap is hit.
  2. `max_total_charge_usd` ceiling (APIFY_MAX_USD_PER_RUN, default 0.50).
     Passed to the SDK as a Decimal; Apify aborts the run if it would
     exceed.

Either guard, exceeded, prevents a runaway. `apify_client` is also lazily
imported so the dry-run paths and CI install of the SDK don't have to be
network-online.

GMaps data is sparse on real numeric prices. Most place rows return a
`price` field like "$$" — a tier signal, not a price. We extract a price
only when the actor returns a numeric range (e.g. "$10–20") or a list of
priced popular dishes; otherwise the row contributes a tier signal but
no observation. Tier ($/$$/$$$) → cheap/mid/upscale.
"""

from __future__ import annotations

import os
import re
from decimal import Decimal
from typing import Any

import structlog

from .normalize import PriceObservation
from .raw_landing import land

log = structlog.get_logger("pricing_intel.ingest.apify")

# Default actor — overrideable via APIFY_GMAPS_ACTOR env. The compass
# `crawler-google-places` actor returns place-level data with the `price`
# tier signal and (sometimes) numeric range fields. The design doc names
# `Google-Maps-Reviews-Scraper`, but reviews don't carry prices, so we
# default to the place crawler instead.
DEFAULT_ACTOR_ID = "compass/crawler-google-places"

DEFAULT_MAX_ITEMS_PER_CELL = 100
DEFAULT_MAX_USD_PER_RUN = Decimal("0.50")
# Apify's API rejects max_total_charge_usd below this with
# "Maximum cost per run is less than the allowed minimum of $0.50".
# Per-cell effective spend below $0.50 has to come from `max_items`,
# not the USD ceiling.
APIFY_MIN_ALLOWED_USD = Decimal("0.50")

# 9-category → GMaps search query. Conservative phrasing — broad
# searches hit too many irrelevant places, narrow ones miss inventory.
SURPLUSAS_TO_GMAPS_QUERIES: dict[str, tuple[str, ...]] = {
    "prepared_meal": ("restaurant",),
    "bakery": ("bakery",),
    "beverage": ("coffee shop", "cafe"),
    "deli": ("deli",),
}

# Region → GMaps `locationQuery`. Unmapped regions fall through with the
# raw region code as the location string; that usually still works for
# country-level queries but is best handled by adding the mapping
# explicitly when expanding to new markets.
#
# Tampa Bay metro (Hillsborough / Pinellas / Pasco / Hernando) is the
# primary ingest target — the first four county-level entries below.
# Region codes follow the `US-<STATE>-<County>` convention, an extension
# of the schema's "ISO country or US state" comment to give the formula
# enough granularity to differentiate metros within a state.
REGION_TO_LOCATION: dict[str, str] = {
    "US-FL-Hillsborough": "Hillsborough County, FL, USA",
    "US-FL-Pinellas": "Pinellas County, FL, USA",
    "US-FL-Pasco": "Pasco County, FL, USA",
    "US-FL-Hernando": "Hernando County, FL, USA",
    "US-NY": "New York, NY, USA",
    "US-CA": "California, USA",
    "US-TX": "Texas, USA",
    "US": "United States",
    "GB": "United Kingdom",
    "NO": "Norway",
}

# Map "$" / "$$" / "$$$" to our tier vocabulary. "$$$$" collapses to
# "upscale" — the formula doesn't have a 4-tier bucket and we don't want
# to add one for one Michelin-tier outlier per region.
DOLLAR_TO_TIER: dict[str, str] = {
    "$": "cheap",
    "$$": "mid",
    "$$$": "upscale",
    "$$$$": "upscale",
}

# Strip whitespace and dash variants when parsing numeric ranges like
# "$10 – $20" or "10—20".
_RANGE_RE = re.compile(r"\$?\s*(?P<lo>\d+(?:\.\d+)?)\s*[-–—]\s*\$?\s*(?P<hi>\d+(?:\.\d+)?)")
_SINGLE_PRICE_RE = re.compile(r"\$?\s*(?P<v>\d+(?:\.\d+)?)")


def _max_items() -> int:
    raw = os.environ.get("APIFY_MAX_ITEMS_PER_CELL")
    return int(raw) if raw else DEFAULT_MAX_ITEMS_PER_CELL


def _max_usd() -> Decimal:
    raw = os.environ.get("APIFY_MAX_USD_PER_RUN")
    requested = Decimal(raw) if raw else DEFAULT_MAX_USD_PER_RUN
    if requested < APIFY_MIN_ALLOWED_USD:
        log.warning(
            "apify.usd_cap_clamped",
            requested=str(requested),
            clamped_to=str(APIFY_MIN_ALLOWED_USD),
            message=(
                "Apify rejects max_total_charge_usd below $0.50; clamping. "
                "For lower effective per-cell spend, reduce APIFY_MAX_ITEMS_PER_CELL."
            ),
        )
        return APIFY_MIN_ALLOWED_USD
    return requested


def _actor_id() -> str:
    return os.environ.get("APIFY_GMAPS_ACTOR") or DEFAULT_ACTOR_ID


def _resolve_location(region: str) -> str:
    return REGION_TO_LOCATION.get(region, region)


def _tier_from_price_field(price: Any) -> str | None:
    """Derive cheap/mid/upscale from a Google price signal.

    The compass `crawler-google-places` actor returns the `price` field
    in two flavors:
      - Plain $-counts: "$", "$$", "$$$", "$$$$".
      - Numeric ranges: "$10–20", "$1–10", "$20–30", "$100+".

    Both reduce to a tier bucket. Numeric ranges go through the
    midpoint and bucket by lower-bound thresholds tuned to typical
    foodservice item prices.
    """
    if isinstance(price, int) and 1 <= price <= 4:
        return DOLLAR_TO_TIER[(price * "$")]
    if not isinstance(price, str):
        return None
    stripped = price.strip()
    if stripped in DOLLAR_TO_TIER:
        return DOLLAR_TO_TIER[stripped]
    midpoint = _parse_price_range_to_midpoint(stripped)
    if midpoint is None:
        return None
    if midpoint < 10:
        return "cheap"
    if midpoint < 20:
        return "mid"
    return "upscale"


def _parse_price_range_to_midpoint(value: Any) -> float | None:
    if not isinstance(value, str):
        return None
    match = _RANGE_RE.search(value)
    if match:
        lo = float(match.group("lo"))
        hi = float(match.group("hi"))
        if hi >= lo > 0:
            return (lo + hi) / 2.0
    # Single-price fallback (e.g. "$15").
    single = _SINGLE_PRICE_RE.fullmatch(value.strip())
    if single:
        v = float(single.group("v"))
        return v if v > 0 else None
    return None


def _item_to_observations(
    item: dict[str, Any], *, category: str, region: str
) -> list[PriceObservation]:
    """Extract zero or more price observations from one GMaps place item.

    Three numeric-price sources, in priority order:
      1. `price` field as a numeric range (the compass crawler's primary
         signal — "$10–20", "$1–10", etc.).
      2. `priceRange` field (some actor variants put it here).
      3. `popularDishes[*].price` (per-dish prices, one observation each).

    Tier is derived from the same `price` field regardless of where the
    numeric value came from. A row with only "$$" contributes a tier
    label but no observation — that's intentional; we'd rather have no
    row than a fabricated one.
    """
    raw_price = item.get("price")
    tier = _tier_from_price_field(raw_price)

    out: list[PriceObservation] = []

    midpoint = _parse_price_range_to_midpoint(raw_price)
    if midpoint is None:
        midpoint = _parse_price_range_to_midpoint(item.get("priceRange"))
    if midpoint is not None:
        out.append(
            PriceObservation(
                category=category,
                region=region,
                tier=tier,
                source="apify",
                price=midpoint,
            )
        )

    for dish in item.get("popularDishes") or []:
        if not isinstance(dish, dict):
            continue
        dish_price = _parse_price_range_to_midpoint(dish.get("price"))
        if dish_price is not None:
            out.append(
                PriceObservation(
                    category=category,
                    region=region,
                    tier=tier,
                    source="apify",
                    price=dish_price,
                )
            )

    return out


async def _run_actor(
    *, actor_id: str, run_input: dict[str, Any], max_items: int, max_usd: Decimal
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Kick off the actor, wait for completion, return (run_meta, items)."""
    # Lazy import — keeps the SDK off the hot path for non-Apify ingest.
    from apify_client import ApifyClientAsync

    token = os.environ.get("APIFY_TOKEN")
    if not token:
        raise RuntimeError("APIFY_TOKEN must be set to call Apify")

    client = ApifyClientAsync(token=token)
    actor = client.actor(actor_id)
    run = await actor.call(
        run_input=run_input,
        max_items=max_items,
        max_total_charge_usd=max_usd,
    )
    if run is None:
        raise RuntimeError("Apify actor.call returned no run metadata")

    dataset_id = run.get("defaultDatasetId")
    if not dataset_id:
        raise RuntimeError(f"Apify run {run.get('id')!r} has no defaultDatasetId")

    items_page = await client.dataset(dataset_id).list_items()
    items = items_page.items if hasattr(items_page, "items") else []
    return run, items


async def fetch_for_category(*, category: str, region: str) -> tuple[str, list[PriceObservation]]:
    """Fetch GMaps places for one (category, region) cell via Apify.

    Categories outside SURPLUSAS_TO_GMAPS_QUERIES short-circuit with an
    empty observation list — Apify GMaps is a restaurant/foodservice
    source and doesn't fit grocery categories well.
    """
    queries = SURPLUSAS_TO_GMAPS_QUERIES.get(category)
    if not queries:
        log.warning(
            "apify.unsupported_category",
            category=category,
            message="No GMaps query mapping for this category",
        )
        path = await land(
            source="apify",
            payload={
                "category": category,
                "region": region,
                "skipped_reason": "no_query_mapping",
            },
        )
        return path, []

    location = _resolve_location(region)
    max_items = _max_items()
    max_usd = _max_usd()

    run_input = {
        "searchStringsArray": list(queries),
        "locationQuery": location,
        "maxCrawledPlacesPerSearch": max_items,
        "language": "en",
        "skipClosedPlaces": True,
        "scrapeReviews": False,
    }

    log.info(
        "apify.run_starting",
        category=category,
        region=region,
        actor=_actor_id(),
        max_items=max_items,
        max_usd=str(max_usd),
        location=location,
    )

    run, items = await _run_actor(
        actor_id=_actor_id(),
        run_input=run_input,
        max_items=max_items,
        max_usd=max_usd,
    )

    raw_path = await land(
        source="apify",
        payload={
            "category": category,
            "region": region,
            "actor": _actor_id(),
            "run_id": run.get("id"),
            "stats": run.get("stats"),
            "usage": run.get("usageTotalUsd"),
            "items": items,
        },
    )

    observations: list[PriceObservation] = []
    for item in items:
        if isinstance(item, dict):
            observations.extend(_item_to_observations(item, category=category, region=region))

    log.info(
        "apify.run_complete",
        category=category,
        region=region,
        run_id=run.get("id"),
        usage_usd=str(run.get("usageTotalUsd") or ""),
        items_landed=len(items),
        observations=len(observations),
    )
    return raw_path, observations
