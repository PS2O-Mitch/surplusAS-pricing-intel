"""USDA NASS Quickstats → producer (wholesale) price observations.

⚠️ WHOLESALE, NOT RETAIL ⚠️
NASS publishes "PRICE RECEIVED" — what producers were paid at the farm
gate. Retail shelf prices are higher by a markup that varies per
commodity, region, and season. The Phase 3 feedback loop is what closes
that gap by adjusting coefficients against real outcomes; the formula in
Phase 2 should treat NASS-sourced anchors as a *floor* signal, not as
literal expected retail prices. This is documented here and in CLAUDE.md
so it isn't a surprise downstream.

Why NASS over FDC: FDC has no prices at all (catalog only). NASS has a
real price API. ERS has more retail-relevant data but only as
downloadable CSVs with no API. NASS Quickstats was the highest-leverage
choice given the API requirement; ERS bulk imports are a follow-up.

Unit normalisation: NASS returns prices in mixed units ($/CWT, $/BU,
$/TON, $/LB, $/BOX, ...). Mixing units in `reference_prices` would
silently break the formula's math. We accept only `unit_desc == "$ / LB"`
rows; everything else is dropped with a log line. That keeps semantics
clean at the cost of leaving milk (CWT), wheat (BU), and many other
commodities outside the corpus until a unit-conversion table lands.

API: GET https://quickstats.nass.usda.gov/api/api_GET/
  query params: key, commodity_desc, statisticcat_desc=PRICE RECEIVED,
                year_GE=..., agg_level_desc=NATIONAL|STATE,
                state_alpha=..., format=JSON
  returns: { "data": [ {commodity_desc, value, unit_desc, year,
                        state_alpha, ...}, ... ] }
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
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

NASS_API = "https://quickstats.nass.usda.gov/api/api_GET/"

# Window of years to include. Going back too far drags in stale prices;
# too narrow gives small samples. Five years is the calibration target.
PRICE_LOOKBACK_YEARS = 5

# Only this unit makes it into reference_prices. NASS rows in any other
# unit are dropped — see module docstring.
ACCEPTED_UNIT = "$ / LB"

# Map SurplusAS 9-category to the NASS commodities where per-LB price
# data is plausibly available. Kept narrow on purpose; widening is
# better than retracting once Phase 3 has calibrated against the cell.
SURPLUSAS_TO_NASS_COMMODITIES: dict[str, tuple[str, ...]] = {
    "produce": (
        "APPLES",
        "ORANGES",
        "POTATOES",
        "ONIONS",
        "TOMATOES",
    ),
}


def _country_state_from_region(region: str) -> tuple[str, str | None]:
    """NASS state filtering uses two-letter US state codes via state_alpha.

    Returns (country, state_alpha_or_None). NASS Quickstats is US-only,
    so non-US regions yield no data — caller must short-circuit.

    Three-segment regions (e.g. `US-FL-Hillsborough`) lose their county
    granularity — NASS only ships state-level rows, so the same call is
    made for any county within a state. Callers that store NASS data
    should use a two-segment region code so the row tag matches what
    NASS actually represents.
    """
    parts = region.split("-")
    country = parts[0].upper()
    state = parts[1].upper() if len(parts) >= 2 and len(parts[1]) == 2 else None
    return country, state


@retry(
    retry=retry_if_exception_type((httpx.HTTPError,)),
    stop=stop_after_attempt(4),
    wait=wait_exponential(multiplier=1, min=1, max=8),
    reraise=True,
)
async def _fetch_commodity(
    client: httpx.AsyncClient,
    *,
    api_key: str,
    commodity: str,
    state_alpha: str | None,
    year_ge: int,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {
        "key": api_key,
        "commodity_desc": commodity,
        "statisticcat_desc": "PRICE RECEIVED",
        "format": "JSON",
        "year__GE": year_ge,
    }
    if state_alpha:
        params["agg_level_desc"] = "STATE"
        params["state_alpha"] = state_alpha
    else:
        params["agg_level_desc"] = "NATIONAL"

    resp = await client.get(NASS_API, params=params)
    # NASS returns 200 with `{"error": [...]}` for "no rows" — treat that
    # as an empty result rather than a failure.
    if resp.status_code == 200:
        data = resp.json()
        if "error" in data and "data" not in data:
            return []
        return data.get("data", [])
    resp.raise_for_status()
    return []


def _row_to_observation(
    row: dict[str, Any], *, category: str, region: str
) -> PriceObservation | None:
    if row.get("unit_desc") != ACCEPTED_UNIT:
        return None
    raw_value = row.get("value")
    if not isinstance(raw_value, str):
        return None
    cleaned = raw_value.replace(",", "").strip()
    if not cleaned or cleaned in {"(D)", "(NA)", "(Z)", "(X)"}:
        # NASS uses these sentinels for suppressed / withheld values.
        return None
    try:
        price = float(cleaned)
    except ValueError:
        return None
    if price <= 0:
        return None
    return PriceObservation(
        category=category,
        region=region,
        tier=None,
        source="usda",
        price=price,
    )


async def fetch_for_category(*, category: str, region: str) -> tuple[str, list[PriceObservation]]:
    """Fetch NASS PRICE RECEIVED rows for one (category, region) cell.

    Returns (raw_landing_path, observations). Observations are filtered
    to the ACCEPTED_UNIT and to non-suppressed values; everything else is
    landed in the raw payload but not normalized.

    Categories outside SURPLUSAS_TO_NASS_COMMODITIES (currently anything
    except `produce`) return an empty observation list — NASS has no
    data we can use yet for those cells.
    """
    country, state = _country_state_from_region(region)
    if country != "US":
        log.warning("nass.non_us_region", region=region, message="NASS is US-only")
        path = await land(
            source="usda",
            payload={"category": category, "region": region, "skipped_reason": "non-US"},
        )
        return path, []

    commodities = SURPLUSAS_TO_NASS_COMMODITIES.get(category)
    if not commodities:
        log.warning(
            "nass.unsupported_category",
            category=category,
            message="No NASS commodity mapping for this category yet",
        )
        path = await land(
            source="usda",
            payload={
                "category": category,
                "region": region,
                "skipped_reason": "no_commodity_mapping",
            },
        )
        return path, []

    api_key = os.environ.get("USDA_NASS_API_KEY")
    if not api_key:
        raise RuntimeError("USDA_NASS_API_KEY must be set to call NASS")

    year_ge = datetime.now(UTC).year - PRICE_LOOKBACK_YEARS
    raw_rows: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=20) as client:
        for commodity in commodities:
            rows = await _fetch_commodity(
                client,
                api_key=api_key,
                commodity=commodity,
                state_alpha=state,
                year_ge=year_ge,
            )
            raw_rows.extend(rows)

    raw_path = await land(
        source="usda",
        payload={
            "category": category,
            "region": region,
            "commodities": list(commodities),
            "data": raw_rows,
        },
    )

    observations: list[PriceObservation] = []
    for row in raw_rows:
        obs = _row_to_observation(row, category=category, region=region)
        if obs is not None:
            observations.append(obs)

    log.info(
        "nass.fetch_complete",
        category=category,
        region=region,
        raw_path=raw_path,
        rows_landed=len(raw_rows),
        observations=len(observations),
        unit_filter=ACCEPTED_UNIT,
    )
    return raw_path, observations
