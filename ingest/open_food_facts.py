"""Open Food Facts → grocery price observations.

Uses the Open Prices project (https://prices.openfoodfacts.org), which is
the actual price-bearing arm of OFF. Plain product data on OFF itself has
no prices.

API: GET https://prices.openfoodfacts.org/api/v1/prices
  query params: page, size, location_country, ...
  returns: { "items": [...], "page", "size", "total" }

Each price item has at least: price (float), currency, date, product_code,
product_categories_tags (list[str], OFF taxonomy like "en:dairies"),
location: { country: ... }.

Region handling: callers pass an ISO/region code from the SurplusAS
9-category world (e.g. "US-NY", "US", "NO", "GB"). The first segment is
the ISO country code; sub-region filtering isn't supported by Open
Prices, so we filter to country and keep tier=None.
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
MAX_PAGES = 20  # 2_000 observations max per call; tighten/loosen as we learn

# Mapping from the SurplusAS 9-category enum to OFF taxonomy tags.
# Keep this conservative — easier to broaden than to retract once we've
# calibrated coefficients against a category. Multiple tags are OR'd in
# the OFF query (`categories_tags=tag1,tag2`).
SURPLUSAS_TO_OFF_TAGS: dict[str, tuple[str, ...]] = {
    "produce": ("en:fruits", "en:vegetables"),
    "dairy": ("en:dairies",),
    "bakery": ("en:bakery-products",),
    "beverage": ("en:beverages",),
    "frozen": ("en:frozen-foods",),
    "packaged_goods": ("en:groceries",),
    # OFF doesn't carve out "deli" or "prepared meal" cleanly; map them
    # to the closest tag and let coefficient calibration sort the rest.
    "prepared_meal": ("en:meals",),
    "deli": ("en:delicatessen",),
    "mixed_bag": ("en:groceries",),
}


def _country_from_region(region: str) -> str:
    """Open Prices `location_country` filter expects an ISO-3166 alpha-2 code.

    Callers pass `US`, `US-NY`, `NO`, `GB`, etc. Take the first segment.
    """
    return region.split("-", 1)[0].upper()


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


async def _fetch_all_items(*, category: str, region: str) -> list[dict[str, Any]]:
    tags = SURPLUSAS_TO_OFF_TAGS.get(category)
    if not tags:
        raise ValueError(f"no OFF mapping for category {category!r}")

    params: dict[str, Any] = {
        "categories_tags": ",".join(tags),
        "location_country": _country_from_region(region),
        "size": PAGE_SIZE,
    }
    items: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=20) as client:
        for page in range(1, MAX_PAGES + 1):
            payload = await _fetch_page(client, params, page)
            page_items = payload.get("items", [])
            items.extend(page_items)
            if len(page_items) < PAGE_SIZE:
                break
    return items


def _items_to_observations(
    items: list[dict[str, Any]], *, category: str, region: str
) -> list[PriceObservation]:
    obs: list[PriceObservation] = []
    for item in items:
        price = item.get("price")
        # Open Prices is multi-currency. For v1 we trust the caller-provided
        # region implies a currency the formula can use; cross-currency
        # normalisation (Phase 1.5) is out of scope. Drop items with no
        # numeric price.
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
    """
    items = await _fetch_all_items(category=category, region=region)
    raw_path = await land(
        source="off",
        payload={"category": category, "region": region, "items": items},
    )
    obs = _items_to_observations(items, category=category, region=region)
    log.info(
        "off.fetch_complete",
        category=category,
        region=region,
        raw_path=raw_path,
        items_landed=len(items),
        observations=len(obs),
    )
    return raw_path, obs
