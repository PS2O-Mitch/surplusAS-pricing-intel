"""Phase 1 quarterly refresh driver for the Apify-sourced restaurant grid.

Iterates the (category, region) cells we care about for restaurants and
calls into `ingest.run._run_cell` for each. The current grid covers the
four Tampa Bay counties × the four foodservice categories (16 cells).

Run locally:

    APIFY_MAX_ITEMS_PER_CELL=50 \
    .venv/Scripts/python -m jobs.refresh_apify --dry-run

Each cell is independent; one failure doesn't abort the rest. The script
prints a per-cell result line and a summary table at the end so a
quarterly cron can grep the output for problems.

Designed to also be the entrypoint a Phase 3 Cloud Run job + Cloud
Scheduler trigger calls — keep it side-effect-light and env-driven.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from dotenv import load_dotenv

from ._grid import format_summary, run_grid

# Tampa Bay metro is the primary market focus (see CLAUDE.md / project
# memory). Other counties / metros land here as we expand.
TAMPA_BAY_REGIONS: tuple[str, ...] = (
    "US-FL-Hillsborough",
    "US-FL-Pinellas",
    "US-FL-Pasco",
    "US-FL-Hernando",
)

# The four foodservice categories Apify GMaps actually has data for.
APIFY_CATEGORIES: tuple[str, ...] = (
    "bakery",
    "prepared_meal",
    "beverage",
    "deli",
)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m jobs.refresh_apify",
        description="Refresh Apify-sourced reference_prices cells for the Tampa Bay grid.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Write to local SQLite + ./tmp/ instead of Cloud SQL + GCS.",
    )
    parser.add_argument(
        "--regions",
        nargs="+",
        default=None,
        help=(
            "Subset of regions to refresh (default: all four Tampa Bay counties). "
            "Useful for targeted top-ups when only some counties have thin coverage."
        ),
    )
    parser.add_argument(
        "--categories",
        nargs="+",
        default=None,
        help="Subset of categories to refresh (default: bakery, prepared_meal, beverage, deli).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    dry_run = args.dry_run or os.environ.get("DRY_RUN", "").lower() == "true"
    regions = tuple(args.regions) if args.regions else TAMPA_BAY_REGIONS
    categories = tuple(args.categories) if args.categories else APIFY_CATEGORIES
    results = asyncio.run(
        run_grid(
            source="apify",
            categories=categories,
            regions=regions,
            dry_run=dry_run,
        )
    )
    print(format_summary(results, header="Apify refresh summary"))
    fails = sum(1 for r in results if not r.ok)
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
