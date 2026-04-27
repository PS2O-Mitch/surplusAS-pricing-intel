"""Phase 1 quarterly refresh driver for the Open Food Facts grocery grid.

Runs the Open Prices client for the five grocery categories at country
granularity. OFF Open Prices filters by `location_country` only; it has
no sub-country filter, so running per-county would yield duplicate rows
with no information gained. The Phase 2 formula's lookup will fall back
from county → state → country, so a single `US`-tagged row per category
is the right shape here.

Run locally:

    .venv/Scripts/python -m jobs.refresh_off --dry-run

Free API; safe to run repeatedly.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from dotenv import load_dotenv

from ._grid import format_summary, run_grid

# Grocery categories — restaurant-leaning categories (bakery, deli,
# beverage, prepared_meal) come from Apify GMaps. OFF technically has
# tag mappings for all 9 categories, but the corpus is grocery-focused
# and the foodservice cells produce too few priced rows to be useful.
GROCERY_CATEGORIES: tuple[str, ...] = (
    "produce",
    "dairy",
    "packaged_goods",
    "frozen",
    "mixed_bag",
)

# Country-level rows. Add more countries when expanding markets.
OFF_REGIONS: tuple[str, ...] = ("US",)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m jobs.refresh_off",
        description="Refresh OFF Open Prices reference_prices cells for grocery categories.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Write to local SQLite + ./tmp/ instead of Cloud SQL + GCS.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    dry_run = args.dry_run or os.environ.get("DRY_RUN", "").lower() == "true"
    results = asyncio.run(
        run_grid(
            source="off",
            categories=GROCERY_CATEGORIES,
            regions=OFF_REGIONS,
            dry_run=dry_run,
        )
    )
    print(format_summary(results, header="OFF refresh summary"))
    fails = sum(1 for r in results if not r.ok)
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
