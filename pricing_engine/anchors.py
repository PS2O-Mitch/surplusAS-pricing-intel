"""Anchor-price lookup with region fallback + source-aware selection.

`reference_prices` mixes three quite different anchors:
- `apify` — restaurant-tier midpoints (cheap/mid/upscale), per-dish $.
- `off`   — Open Food Facts retail, per-product $.
- `usda`  — NASS wholesale, $/LB at the producer side. Tagged
            `tier='wholesale'` to keep retail consumers from picking it up
            blind (see OPEN_ITEMS, "Schema / convention").

Selection rules (Phase 2 — refine in Phase 3 once we have outcomes data):

1. Region fallback: caller passes the most specific region they have
   (`US-FL-Hillsborough`); we walk back to the state (`US-FL`) and then
   the country (`US`) until a row exists.
2. Source preference per category — restaurants (`apify`) for prepared
   foods, retail (`off`) for grocery, NASS wholesale only as a last
   resort with a category-specific markup.
3. Tier preference: if the caller hints a restaurant tier we prefer that
   exact match; otherwise we take the highest sample-count row.
"""

from __future__ import annotations

from typing import Any

import structlog
from pydantic import BaseModel

from db.connection import Dialect

log = structlog.get_logger("pricing_intel.pricing_engine.anchors")

# Per-category source preference, most-preferred first. Anything not in a
# list will not be returned even if rows exist — better to fail than hand
# wholesale prices to a retail formula.
SOURCE_PREFERENCE: dict[str, tuple[str, ...]] = {
    "produce": ("off", "usda"),
    "dairy": ("off", "usda"),
    "packaged_goods": ("off",),
    "frozen": ("off",),
    "mixed_bag": ("off",),
    "prepared_meal": ("apify",),
    "bakery": ("apify",),
    "beverage": ("apify",),
    "deli": ("apify",),
}

# Multiplier to convert NASS `$/LB` wholesale to a retail-equivalent
# anchor. Crude but defensible — produce typically doubles
# producer-to-shelf, dairy roughly 1.5x. Phase 3 outcomes will replace
# these with category-region-specific factors learned from data.
WHOLESALE_TO_RETAIL_MULTIPLIER: dict[str, float] = {
    "produce": 2.0,
    "dairy": 1.5,
}
_DEFAULT_WHOLESALE_MARKUP = 1.75


class Anchor(BaseModel):
    """One reference-price row, post-markup if applicable."""

    p25: float
    p50: float
    p75: float
    source: str
    region: str
    tier: str | None
    sample_count: int
    wholesale_markup_applied: float | None = None


def region_fallback_chain(region: str) -> list[str]:
    """`US-FL-Hillsborough` → `[US-FL-Hillsborough, US-FL, US]`."""
    parts = region.split("-")
    return ["-".join(parts[:n]) for n in range(len(parts), 0, -1)]


def _markup_for(category: str) -> float:
    return WHOLESALE_TO_RETAIL_MULTIPLIER.get(category, _DEFAULT_WHOLESALE_MARKUP)


async def _fetch_rows(
    conn: Any,
    dialect: Dialect,
    *,
    category: str,
    region: str,
    sources: tuple[str, ...],
) -> list[dict]:
    """Return raw reference_prices rows for (category, region) ∈ sources."""
    if not sources:
        return []
    if dialect == "postgres":
        sql = (
            "SELECT category, region, tier, source, p25, p50, p75, sample_count "
            "FROM reference_prices "
            "WHERE category = $1 AND region = $2 AND source = ANY($3::text[])"
        )
        rows = await conn.fetch(sql, category, region, list(sources))
        return [dict(r) for r in rows]

    placeholders = ", ".join("?" for _ in sources)
    sql = (
        "SELECT category, region, tier, source, p25, p50, p75, sample_count "
        "FROM reference_prices "
        f"WHERE category = ? AND region = ? AND source IN ({placeholders})"
    )
    cur = await conn.execute(sql, (category, region, *sources))
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r, strict=False)) for r in await cur.fetchall()]


def _pick_best(
    rows: list[dict],
    *,
    source_pref: tuple[str, ...],
    tier_hint: str | None,
) -> dict | None:
    """Score rows by (source preference, tier match, sample_count)."""
    if not rows:
        return None
    pref_index = {s: i for i, s in enumerate(source_pref)}

    def score(r: dict) -> tuple[int, int, int]:
        # Lower is better for the first two; higher is better for the third.
        # Negate sample_count so the whole tuple sorts ascending.
        src_rank = pref_index.get(r["source"], len(source_pref))
        tier_rank = 0 if (tier_hint and r.get("tier") == tier_hint) else 1
        return (src_rank, tier_rank, -int(r.get("sample_count") or 0))

    return min(rows, key=score)


async def lookup_anchor(
    conn: Any,
    dialect: Dialect,
    *,
    category: str,
    region: str,
    tier: str | None = None,
) -> Anchor | None:
    """Resolve the best anchor for (category, region), walking the region
    fallback chain. Returns None if no acceptable row exists.
    """
    sources = SOURCE_PREFERENCE.get(category, ())
    if not sources:
        log.warning("anchors.no_source_preference", category=category)
        return None

    for candidate_region in region_fallback_chain(region):
        rows = await _fetch_rows(
            conn, dialect, category=category, region=candidate_region, sources=sources
        )
        best = _pick_best(rows, source_pref=sources, tier_hint=tier)
        if best is None:
            continue

        markup: float | None = None
        p25, p50, p75 = float(best["p25"]), float(best["p50"]), float(best["p75"])
        if best["source"] == "usda" and (best.get("tier") or "") == "wholesale":
            markup = _markup_for(category)
            p25, p50, p75 = p25 * markup, p50 * markup, p75 * markup

        log.info(
            "anchors.resolved",
            category=category,
            requested_region=region,
            resolved_region=candidate_region,
            source=best["source"],
            tier=best.get("tier"),
            wholesale_markup=markup,
        )
        return Anchor(
            p25=p25,
            p50=p50,
            p75=p75,
            source=best["source"],
            region=candidate_region,
            tier=best.get("tier"),
            sample_count=int(best["sample_count"]),
            wholesale_markup_applied=markup,
        )

    log.warning(
        "anchors.no_row",
        category=category,
        region=region,
        fallback_chain=region_fallback_chain(region),
    )
    return None
