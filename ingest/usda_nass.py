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
silently break the formula's math. We convert known mass units to
$/LB at ingest:

  - $/LB  : keep as-is
  - $/CWT : divide by 100 (1 hundredweight = 100 lb)
  - $/TON : divide by 2000 (1 short ton = 2000 lb)

$/BOX is dropped because the box weight varies per commodity (orange
field box ≈ 90 lb, tomato box varies, strawberry flat ≈ 8 lb). $/BU
(bushel) likewise depends on the commodity (wheat 60 lb, corn 56 lb)
and is dropped until a per-commodity conversion table lands.

Empty-state handling: NASS returns 400 "bad request - invalid query"
when a commodity isn't reported for the requested state (e.g.
APPLES in FL — not commercially produced there). We treat that as
"no data for this cell" and continue with the next commodity rather
than failing the run.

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

# Conversion table: unit_desc → divisor that takes the value to $/LB.
# Units not in this table are dropped at normalisation. See module
# docstring for why $/BOX and $/BU don't land here.
UNIT_CONVERSION_TO_LB: dict[str, float] = {
    "$ / LB": 1.0,
    "$ / CWT": 100.0,  # hundredweight
    "$ / TON": 2000.0,  # short ton
}

# Map SurplusAS 9-category to the NASS commodities we'll ask about.
# Some of these will 400 for any given state (e.g. APPLES doesn't
# exist in FL data); the per-commodity loop catches that and moves on.
SURPLUSAS_TO_NASS_COMMODITIES: dict[str, tuple[str, ...]] = {
    "produce": (
        "APPLES",
        "ORANGES",
        "POTATOES",
        "ONIONS",
        "TOMATOES",
        "STRAWBERRIES",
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
    # 400 + "bad request - invalid query" is NASS's way of saying the
    # commodity isn't reported for this (state, year) — empty result.
    if resp.status_code == 400:
        try:
            payload = resp.json()
        except ValueError:
            payload = {}
        errors = payload.get("error") or []
        if any("invalid query" in str(e).lower() for e in errors):
            log.info("nass.commodity_not_in_state", commodity=commodity, state=state_alpha)
            return []
    resp.raise_for_status()
    return []


def _row_to_observation(
    row: dict[str, Any], *, category: str, region: str
) -> PriceObservation | None:
    divisor = UNIT_CONVERSION_TO_LB.get(row.get("unit_desc") or "")
    if divisor is None:
        return None
    # NASS sometimes uses lowercase "value" (the API's standard column),
    # other endpoints capitalise it; check both.
    raw_value = row.get("value") if isinstance(row.get("value"), str) else row.get("Value")
    if not isinstance(raw_value, str):
        return None
    cleaned = raw_value.replace(",", "").strip()
    if not cleaned or cleaned in {"(D)", "(NA)", "(Z)", "(X)"}:
        # NASS uses these sentinels for suppressed / withheld values.
        return None
    try:
        price = float(cleaned) / divisor
    except ValueError:
        return None
    if price <= 0:
        return None
    return PriceObservation(
        category=category,
        region=region,
        # Tag every NASS row "wholesale" so the Phase 2 formula can
        # filter or apply a known markup at lookup time. NASS publishes
        # PRICE RECEIVED (farm-gate); retail-formula consumers must
        # not treat these as ordinary anchors. See the module docstring.
        tier="wholesale",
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
        accepted_units=sorted(UNIT_CONVERSION_TO_LB),
    )
    return raw_path, observations
