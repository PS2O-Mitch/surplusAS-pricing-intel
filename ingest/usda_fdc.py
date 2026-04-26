"""USDA FoodData Central — catalog only (no retail prices).

⚠️ FLAG FOR FOLLOW-UP DECISION ⚠️
The design doc lists USDA FDC as the source for "US bulk commodity
reference prices," but FDC is a foundation/branded foods *catalog* — it
publishes nutrient composition, ingredient lists, and food descriptions.
It does NOT publish retail prices or commodity prices.

The right USDA price source is one of:
  - USDA ERS retail price datasets (https://www.ers.usda.gov/data-products/)
  - USDA NASS Quickstats (https://quickstats.nass.usda.gov/) for commodity
    prices
  - USDA AMS specialty crop terminal market reports

Until the user picks a successor, this module:
  1. Implements the FDC search call so the catalog half is real and
     downstream code can join FDC food descriptions to whatever price
     source we end up wiring.
  2. Refuses to emit `PriceObservation`s — `fetch_for_category` returns
     the catalog payload + an empty observation list. The CLI prints
     a clear message.

API: GET https://api.nal.usda.gov/fdc/v1/foods/search
  query params: api_key, query, dataType, pageSize, pageNumber
  returns: { "foods": [...], "totalHits": N, ... }
"""

from __future__ import annotations

import os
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

log = structlog.get_logger("pricing_intel.ingest.usda")

FDC_SEARCH_API = "https://api.nal.usda.gov/fdc/v1/foods/search"
PAGE_SIZE = 200
MAX_PAGES = 5

# Mapping from SurplusAS 9-category enum to FDC search queries. FDC has
# its own food-group taxonomy ("foodCategory" on each row); keyword search
# is more forgiving and easier to keep in sync than a hard-coded category
# id list.
SURPLUSAS_TO_FDC_QUERY: dict[str, str] = {
    "produce": "fresh produce",
    "dairy": "milk cheese yogurt",
    "bakery": "bread bakery",
    "beverage": "beverage drink",
    "frozen": "frozen",
    "packaged_goods": "packaged",
    "prepared_meal": "prepared meal entree",
    "deli": "deli sandwich",
    "mixed_bag": "grocery",
}


@retry(
    retry=retry_if_exception_type((httpx.HTTPError,)),
    stop=stop_after_attempt(4),
    wait=wait_exponential(multiplier=1, min=1, max=8),
    reraise=True,
)
async def _fetch_page(
    client: httpx.AsyncClient, params: dict[str, Any], page: int
) -> dict[str, Any]:
    resp = await client.get(FDC_SEARCH_API, params={**params, "pageNumber": page})
    resp.raise_for_status()
    return resp.json()


async def _fetch_all_foods(*, category: str) -> list[dict[str, Any]]:
    query = SURPLUSAS_TO_FDC_QUERY.get(category)
    if not query:
        raise ValueError(f"no FDC mapping for category {category!r}")

    api_key = os.environ.get("USDA_FDC_API_KEY")
    if not api_key:
        raise RuntimeError("USDA_FDC_API_KEY must be set to call FDC")

    params: dict[str, Any] = {
        "api_key": api_key,
        "query": query,
        "dataType": "Branded,Foundation",
        "pageSize": PAGE_SIZE,
    }
    foods: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=20) as client:
        for page in range(1, MAX_PAGES + 1):
            payload = await _fetch_page(client, params, page)
            page_foods = payload.get("foods", [])
            foods.extend(page_foods)
            if len(page_foods) < PAGE_SIZE:
                break
    return foods


async def fetch_for_category(*, category: str) -> tuple[str, list[PriceObservation]]:
    """Fetch FDC catalog rows for one category. US-only by API design.

    Returns (raw_landing_path, observations). The observations list is
    ALWAYS empty until a real US price source is wired — see the module
    docstring. The catalog payload is still landed so downstream
    code can join against it once prices arrive.
    """
    foods = await _fetch_all_foods(category=category)
    raw_path = await land(
        source="usda",
        payload={"category": category, "foods": foods},
    )
    log.warning(
        "usda.no_prices_in_fdc",
        category=category,
        foods_landed=len(foods),
        message=(
            "FDC has no retail prices; catalog landed but no observations emitted. "
            "Wire USDA ERS / NASS to produce price observations."
        ),
    )
    return raw_path, []
