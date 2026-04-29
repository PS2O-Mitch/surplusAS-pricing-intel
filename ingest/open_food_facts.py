"""Open Food Facts → grocery price observations.

Uses the Open Prices project (https://prices.openfoodfacts.org), which
is the actual price-bearing arm of OFF. Plain product data on OFF
itself has no prices.

API quirks discovered in live testing (2026-04-26):
  - The `categories_tags` query param is silently ignored — passing it
    returns the unfiltered global dump.
  - All `location_country` / `osm_address_country_code` shapes return
    zero items.
  - The only working filter that narrows results is `currency`.
  - Top-level `category_tag` on price items is empty for ~99.9% of
    rows; the populated category data lives on the nested
    `product.categories_tags` field instead.

Strategy: filter the API call by `currency` (USD for the US market)
and do the SurplusAS-9-category match post-fetch against
`product.categories_tags`. Yields ~31% of USD items into our schema.

API: GET https://prices.openfoodfacts.org/api/v1/prices
  query params: currency, size, page
  returns: { "items": [...], "page", "size", "total" }
"""

from __future__ import annotations

from typing import Any

import httpx
import structlog
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from .normalize import PriceObservation
from .raw_landing import land

log = structlog.get_logger("pricing_intel.ingest.off")

OFF_PRICES_API = "https://prices.openfoodfacts.org/api/v1/prices"
PAGE_SIZE = 100
MAX_PAGES = 30  # 3_000 USD-priced items max per call; pre-category-filter

# Mapping from the SurplusAS 9-category enum to OFF taxonomy tags.
# Each item's `product.categories_tags` is the deepest applicable
# product taxonomy (e.g. "en:potato-crisps") plus all parents. We match
# against the parents we list here and accept whichever item touches
# any tag in the set.
#
# Known collision: `packaged_goods` and `mixed_bag` both map to
# `en:groceries`. OFF has no taxonomy for "miscellaneous surplus
# grocery lot" (mixed_bag is a SurplusAS-specific concept) and
# `en:groceries` is the broadest grocery catch-all. Splitting
# packaged_goods into narrower tags (e.g. en:snacks, en:canned-foods,
# en:cereals-and-potatoes) doesn't disentangle them either, since the
# narrow tags' parent chain still includes en:groceries — so a
# mixed_bag query would re-catch every packaged_goods item.
# Per OPEN_ITEMS we accept this for now: both cells produce the same
# anchor row. Phase 2's anchors.SOURCE_PREFERENCE keeps them distinct
# at lookup time, and Phase 3 outcomes will tell us whether
# differentiation is worth a real fix (e.g. a per-product taxonomy
# split or a SurplusAS-side rule that mixed_bag inherits the average
# of the four other grocery cells).
SURPLUSAS_TO_OFF_TAGS: dict[str, frozenset[str]] = {
    "produce": frozenset({"en:fruits", "en:vegetables"}),
    "dairy": frozenset({"en:dairies"}),
    "bakery": frozenset({"en:bakery-products"}),
    "beverage": frozenset({"en:beverages"}),
    "frozen": frozenset({"en:frozen-foods"}),
    "packaged_goods": frozenset({"en:groceries"}),
    # OFF doesn't carve out "deli" or "prepared meal" cleanly; map them
    # to the closest tag and let coefficient calibration sort the rest.
    "prepared_meal": frozenset({"en:meals"}),
    "deli": frozenset({"en:delicatessen"}),
    "mixed_bag": frozenset({"en:groceries"}),
}

# Region → currency filter passed to the Open Prices API. The country
# fields on the API are unreliable; currency is the only working
# narrowing knob.
REGION_TO_CURRENCY: dict[str, str] = {
    "US": "USD",
    "GB": "GBP",
    "NO": "NOK",
}


def _currency_from_region(region: str) -> str | None:
    """Take the first segment, look up its currency. None means we
    don't know how to scope OFF to that region yet."""
    country = region.split("-", 1)[0].upper()
    return REGION_TO_CURRENCY.get(country)


@retry(
    retry=retry_if_exception_type((httpx.HTTPError,)),
    stop=stop_after_attempt(4),
    wait=wait_exponential(multiplier=1, min=1, max=8),
    reraise=True,
)
async def _fetch_page(
    client: httpx.AsyncClient, params: dict[str, Any], page: int
) -> dict[str, Any]:
    resp = await client.get(OFF_PRICES_API, params={**params, "page": page})
    resp.raise_for_status()
    return resp.json()


async def _fetch_all_items(*, currency: str) -> list[dict[str, Any]]:
    """Pull every USD-priced (or other-currency) item up to MAX_PAGES.

    Pagination terminates when a short page comes back. Result is the
    full unfiltered-by-category list — caller does the category match.
    """
    params: dict[str, Any] = {"currency": currency, "size": PAGE_SIZE}
    items: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=20) as client:
        for page in range(1, MAX_PAGES + 1):
            payload = await _fetch_page(client, params, page)
            page_items = payload.get("items", [])
            items.extend(page_items)
            if len(page_items) < PAGE_SIZE:
                break
    return items


def _item_matches_category(item: dict[str, Any], target_tags: frozenset[str]) -> bool:
    """Does the item's nested product belong to any of the target OFF tags?"""
    product = item.get("product") or {}
    if not isinstance(product, dict):
        return False
    item_tags = product.get("categories_tags") or []
    if not isinstance(item_tags, list):
        return False
    return any(tag in target_tags for tag in item_tags)


def _items_to_observations(
    items: list[dict[str, Any]], *, category: str, region: str
) -> list[PriceObservation]:
    target_tags = SURPLUSAS_TO_OFF_TAGS[category]
    obs: list[PriceObservation] = []
    for item in items:
        if not _item_matches_category(item, target_tags):
            continue
        price = item.get("price")
        if not isinstance(price, (int, float)) or price <= 0:
            continue
        obs.append(
            PriceObservation(
                category=category,
                region=region,
                tier=None,  # grocery rolls up to a single tier per region
                source="off",
                price=float(price),
            )
        )
    return obs


async def fetch_for_category(*, category: str, region: str) -> tuple[str, list[PriceObservation]]:
    """Fetch OFF Open Prices for one (category, region) cell.

    Returns (raw_landing_path, observations). Caller normalizes and writes
    to `reference_prices` via the shared db helper.

    Unsupported regions (no currency mapping) short-circuit with no
    observations. Unsupported categories raise — those are caller bugs,
    not data-shortcomings.
    """
    if category not in SURPLUSAS_TO_OFF_TAGS:
        raise ValueError(f"no OFF mapping for category {category!r}")

    currency = _currency_from_region(region)
    if currency is None:
        log.warning(
            "off.unmapped_region",
            region=region,
            message="No currency mapping; can't scope OFF to this region",
        )
        path = await land(
            source="off",
            payload={
                "category": category,
                "region": region,
                "skipped_reason": "no_currency_mapping",
            },
        )
        return path, []

    items = await _fetch_all_items(currency=currency)
    raw_path = await land(
        source="off",
        payload={
            "category": category,
            "region": region,
            "currency": currency,
            "items": items,
        },
    )
    obs = _items_to_observations(items, category=category, region=region)
    log.info(
        "off.fetch_complete",
        category=category,
        currency=currency,
        region=region,
        raw_path=raw_path,
        items_landed=len(items),
        observations=len(obs),
    )
    return raw_path, obs
