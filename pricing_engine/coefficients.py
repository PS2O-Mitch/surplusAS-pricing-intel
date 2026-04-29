"""Coefficient loader — read latest `pricing_coefficients` row per cell.

The pricing service reads "the latest version per (category, region)" at
process start with a 10-minute refresh (per the design doc, "Feedback
loop"). The table is append-only (guardrail #4): we never UPDATE; we
write a new versioned row in Phase 3 and let this loader pick it up on
the next refresh.

Region fallback mirrors `anchors.lookup_anchor`: county → state →
country. Most cells will only have country-level seed rows for now.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

import structlog

from db.connection import Dialect

from .anchors import region_fallback_chain
from .schemas import Coefficients, PiecewiseCurve

log = structlog.get_logger("pricing_intel.pricing_engine.coefficients")

CACHE_TTL_SECONDS = 600  # 10 minutes — matches the design doc.


@dataclass
class _CacheEntry:
    coeffs: Coefficients | None  # None caches a negative lookup
    fetched_at: float


# Process-local cache. Keyed by the *requested* (category, region) so the
# fallback chain doesn't have to be re-walked on every call. Negative
# results are cached too, so we don't hammer the DB for missing cells.
_cache: dict[tuple[str, str], _CacheEntry] = {}


def _parse_curve(raw: Any) -> PiecewiseCurve:
    """JSONB on Postgres comes back as a Python object; SQLite stores TEXT."""
    if isinstance(raw, str):
        raw = json.loads(raw)
    return PiecewiseCurve.model_validate(raw)


def _row_to_coefficients(row: dict[str, Any]) -> Coefficients:
    return Coefficients(
        category=row["category"],
        region=row["region"],
        version=int(row["version"]),
        base_discount=float(row["base_discount"]),
        expiry_curve=_parse_curve(row["expiry_curve"]),
        inventory_curve=_parse_curve(row["inventory_curve"]),
        time_of_day_curve=_parse_curve(row["time_of_day_curve"]),
        source=row["source"],
    )


async def _fetch_latest_for(
    conn: Any,
    dialect: Dialect,
    *,
    category: str,
    region: str,
) -> dict[str, Any] | None:
    sql_pg = (
        "SELECT category, region, version, base_discount, expiry_curve, "
        "       inventory_curve, time_of_day_curve, source "
        "FROM pricing_coefficients "
        "WHERE category = $1 AND region = $2 "
        "ORDER BY effective_at DESC "
        "LIMIT 1"
    )
    sql_sqlite = (
        "SELECT category, region, version, base_discount, expiry_curve, "
        "       inventory_curve, time_of_day_curve, source "
        "FROM pricing_coefficients "
        "WHERE category = ? AND region = ? "
        "ORDER BY effective_at DESC "
        "LIMIT 1"
    )
    if dialect == "postgres":
        row = await conn.fetchrow(sql_pg, category, region)
        return dict(row) if row else None
    cur = await conn.execute(sql_sqlite, (category, region))
    raw = await cur.fetchone()
    if raw is None:
        return None
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, raw, strict=False))


async def load_latest(
    conn: Any,
    dialect: Dialect,
    *,
    category: str,
    region: str,
    use_cache: bool = True,
) -> Coefficients | None:
    """Return the most recent coefficient row for (category, region).

    Walks the region fallback chain. Caches both hits and misses for
    `CACHE_TTL_SECONDS`. Pass `use_cache=False` to force a refetch (used
    by the seed job's smoke check).
    """
    key = (category, region)
    now = time.monotonic()
    if use_cache:
        entry = _cache.get(key)
        if entry is not None and (now - entry.fetched_at) < CACHE_TTL_SECONDS:
            return entry.coeffs

    for candidate_region in region_fallback_chain(region):
        row = await _fetch_latest_for(conn, dialect, category=category, region=candidate_region)
        if row is None:
            continue
        coeffs = _row_to_coefficients(row)
        _cache[key] = _CacheEntry(coeffs=coeffs, fetched_at=now)
        log.info(
            "coefficients.resolved",
            category=category,
            requested_region=region,
            resolved_region=candidate_region,
            version=coeffs.version,
            source=coeffs.source,
        )
        return coeffs

    _cache[key] = _CacheEntry(coeffs=None, fetched_at=now)
    log.warning(
        "coefficients.no_row",
        category=category,
        region=region,
        fallback_chain=region_fallback_chain(region),
    )
    return None


def clear_cache() -> None:
    """Drop the in-process cache. Called from tests; harmless in prod."""
    _cache.clear()
