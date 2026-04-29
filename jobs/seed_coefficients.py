"""One-shot CLI to populate `pricing_coefficients` with industry seeds.

Writes one row per (category, region) at `version=1`, `source='seed'`. The
nightly feedback loop (Phase 3) appends `version=2,3,...` rows on top —
the table is append-only (guardrail #4), so re-running this is a no-op
once the seed row exists.

    .venv/Scripts/python -m jobs.seed_coefficients          # → Cloud SQL
    DRY_RUN=true .venv/Scripts/python -m jobs.seed_coefficients  # → SQLite

Run idempotently — `ON CONFLICT (category, region, version) DO NOTHING`.
The numbers below are educated rules-of-thumb from the design doc; the
whole point of the feedback loop is to replace them with learned values.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import structlog
from dotenv import load_dotenv

from db import acquire, close_pool
from db.schema import init_schema
from pricing_engine.schemas import VALID_CATEGORIES, PiecewiseCurve

log = structlog.get_logger("pricing_intel.jobs.seed_coefficients")


# --- Curve presets -----------------------------------------------------------
# Expiry curves: x = hours_until_expiry, y = additional discount fraction.
# Perishability tiers — steeper drop in the last 2 hours for perishables,
# flatter for shelf-stable categories.

_EXPIRY_PERISHABLE = PiecewiseCurve(
    breakpoints=[(0.0, 0.40), (2.0, 0.25), (6.0, 0.10), (24.0, 0.0), (72.0, 0.0)]
)
_EXPIRY_SEMI = PiecewiseCurve(
    breakpoints=[(0.0, 0.30), (4.0, 0.15), (12.0, 0.05), (48.0, 0.0), (168.0, 0.0)]
)
_EXPIRY_SHELF = PiecewiseCurve(breakpoints=[(0.0, 0.20), (24.0, 0.10), (72.0, 0.05), (336.0, 0.0)])

# Inventory curve: x = units in batch, y = additional discount fraction.
# Same shape across categories for v1; Phase 3 can split per category.
_INVENTORY_DEFAULT = PiecewiseCurve(
    breakpoints=[(1.0, 0.0), (5.0, 0.02), (10.0, 0.05), (50.0, 0.10), (200.0, 0.15)]
)

# Time-of-day curves: x = hour-of-day (0..23), y = additional discount.
# Lower y = peak demand (charge more, discount less). Higher y = trough.
_TOD_BAKERY = PiecewiseCurve(
    breakpoints=[(0, 0.10), (8, 0.05), (10, 0.0), (12, 0.0), (15, 0.05), (18, 0.10), (23, 0.15)]
)
_TOD_PREPARED = PiecewiseCurve(
    breakpoints=[(0, 0.10), (11, 0.05), (12, 0.0), (14, 0.05), (17, 0.0), (20, 0.0), (23, 0.15)]
)
_TOD_BEVERAGE = PiecewiseCurve(
    breakpoints=[(0, 0.10), (6, 0.05), (7, 0.0), (10, 0.0), (12, 0.05), (18, 0.10), (23, 0.15)]
)
_TOD_DELI = PiecewiseCurve(
    breakpoints=[(0, 0.10), (10, 0.05), (11, 0.0), (14, 0.0), (16, 0.05), (19, 0.10), (23, 0.15)]
)
_TOD_GROCERY = PiecewiseCurve(breakpoints=[(0, 0.05), (10, 0.0), (16, 0.0), (20, 0.05), (23, 0.05)])


# --- Per-category seed rows --------------------------------------------------
# (base_discount, expiry_curve, time_of_day_curve). Inventory is shared.

_SEEDS: dict[str, tuple[float, PiecewiseCurve, PiecewiseCurve]] = {
    "prepared_meal": (0.35, _EXPIRY_PERISHABLE, _TOD_PREPARED),
    "bakery": (0.40, _EXPIRY_PERISHABLE, _TOD_BAKERY),
    "deli": (0.35, _EXPIRY_PERISHABLE, _TOD_DELI),
    "beverage": (0.25, _EXPIRY_PERISHABLE, _TOD_BEVERAGE),
    "dairy": (0.30, _EXPIRY_PERISHABLE, _TOD_GROCERY),
    "produce": (0.25, _EXPIRY_SEMI, _TOD_GROCERY),
    "mixed_bag": (0.30, _EXPIRY_SEMI, _TOD_GROCERY),
    "packaged_goods": (0.15, _EXPIRY_SHELF, _TOD_GROCERY),
    "frozen": (0.15, _EXPIRY_SHELF, _TOD_GROCERY),
}

# Seed every category at country level. Phase 3 may add state/county rows
# once the feedback loop has enough outcomes per cell.
_SEED_REGIONS: tuple[str, ...] = ("US",)

assert set(_SEEDS) == set(VALID_CATEGORIES), "seed coverage must match category enum"


def _curve_to_json(c: PiecewiseCurve) -> str:
    return json.dumps({"breakpoints": [[x, y] for x, y in c.breakpoints]})


async def _insert_seeds(conn: Any, dialect: str) -> int:
    """Insert seed rows. Returns count actually inserted (skips duplicates)."""
    effective_at = datetime.now(UTC)
    inserted = 0
    for region in _SEED_REGIONS:
        for category, (base, expiry, tod) in _SEEDS.items():
            params = (
                category,
                region,
                1,  # version
                base,
                _curve_to_json(expiry),
                _curve_to_json(_INVENTORY_DEFAULT),
                _curve_to_json(tod),
                effective_at if dialect == "postgres" else effective_at.isoformat(),
                "seed",
            )
            if dialect == "postgres":
                result = await conn.execute(
                    "INSERT INTO pricing_coefficients "
                    "(category, region, version, base_discount, expiry_curve, "
                    " inventory_curve, time_of_day_curve, effective_at, source) "
                    "VALUES ($1, $2, $3, $4, $5::jsonb, $6::jsonb, $7::jsonb, $8, $9) "
                    "ON CONFLICT (category, region, version) DO NOTHING",
                    *params,
                )
                # asyncpg returns "INSERT 0 1" on success, "INSERT 0 0" on conflict.
                if result.endswith(" 1"):
                    inserted += 1
            else:
                cur = await conn.execute(
                    "INSERT INTO pricing_coefficients "
                    "(category, region, version, base_discount, expiry_curve, "
                    " inventory_curve, time_of_day_curve, effective_at, source) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (category, region, version) DO NOTHING",
                    params,
                )
                if cur.rowcount and cur.rowcount > 0:
                    inserted += 1
            log.info(
                "seed.row_processed",
                category=category,
                region=region,
                base=base,
            )
    if dialect == "sqlite":
        await conn.commit()
    return inserted


async def _seed_and_close() -> int:
    try:
        async with acquire() as (conn, dialect):
            await init_schema(conn, dialect)
            return await _insert_seeds(conn, dialect)
    finally:
        await close_pool()


def main() -> int:
    load_dotenv()
    inserted = asyncio.run(_seed_and_close())
    total = len(_SEEDS) * len(_SEED_REGIONS)
    print(
        f"pricing_coefficients seeded: {inserted} new row(s); "
        f"{total - inserted} already existed (idempotent skip)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
