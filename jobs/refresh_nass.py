"""Phase 1 quarterly refresh driver for USDA NASS produce data.

NASS Quickstats publishes producer prices at state granularity. Our
focus market (Tampa Bay) sits in Florida, so this driver runs the
produce category at `US-FL`. Single cell, single source — kept as its
own driver because Phase 3 will likely schedule it on a different
cadence than the foodservice/grocery sources.

Run locally:

    USDA_NASS_API_KEY=... .venv/Scripts/python -m jobs.refresh_nass --dry-run

Free API (with key); safe to run repeatedly. See ingest/usda_nass.py
for the wholesale-vs-retail caveat — these prices are producer-level.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from dotenv import load_dotenv

from ._grid import format_summary, run_grid

# NASS commodity coverage is currently produce-only. Other 9-cat slots
# need different USDA datasets (ERS retail; AMS terminal markets) that
# aren't wired yet — see ingest/usda_nass.py docstring.
NASS_CATEGORIES: tuple[str, ...] = ("produce",)

# State-level. Add more states as the formula's region fallback covers
# them.
NASS_REGIONS: tuple[str, ...] = ("US-FL",)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m jobs.refresh_nass",
        description="Refresh USDA NASS reference_prices cells for produce.",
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
            source="usda",
            categories=NASS_CATEGORIES,
            regions=NASS_REGIONS,
            dry_run=dry_run,
        )
    )
    print(format_summary(results, header="NASS refresh summary"))
    fails = sum(1 for r in results if not r.ok)
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
