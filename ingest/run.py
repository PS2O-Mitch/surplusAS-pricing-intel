"""CLI entrypoint for the Phase 1 ingest pipeline.

Each (source, category, region) cell can be exercised in isolation so a
problem with one source doesn't block the whole quarterly refresh:

    python -m ingest.run --source apify --category bakery --region US-NY
    python -m ingest.run --source off   --category produce --region US-NY
    python -m ingest.run --source usda  --category produce --region US

Pass --dry-run (or set DRY_RUN=true) to write to local SQLite + ./tmp/
instead of Cloud SQL + GCS — useful for development without credentials.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from dotenv import load_dotenv

VALID_SOURCES = ("apify", "off", "usda")

# Mirror SurplusAS-API-2.0/shared/prompts/system.py — keep the canonical
# 9-category list there; this is a duplicated-for-validation copy and the
# Phase 2 wire-through will import the real source.
VALID_CATEGORIES = (
    "produce",
    "prepared_meal",
    "bakery",
    "dairy",
    "beverage",
    "packaged_goods",
    "deli",
    "frozen",
    "mixed_bag",
)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m ingest.run",
        description="Run a single source/category/region cell of the reference-price ingest.",
    )
    parser.add_argument("--source", required=True, choices=VALID_SOURCES)
    parser.add_argument("--category", required=True, choices=VALID_CATEGORIES)
    parser.add_argument(
        "--region",
        required=True,
        help="ISO country code or US-XX state code, e.g. US-NY, NO, GB.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Write to local SQLite + ./tmp/ instead of Cloud SQL + GCS.",
    )
    return parser.parse_args(argv)


async def _run_cell(*, source: str, category: str, region: str, dry_run: bool) -> int:
    """Dispatch to the right source module. Returns rows-written count."""
    # Stubs — Phase 1 implementation lands the real wiring.
    raise NotImplementedError(
        f"ingest.run — Phase 1 not yet implemented "
        f"(source={source} category={category} region={region} dry_run={dry_run})"
    )


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    dry_run = args.dry_run or os.environ.get("DRY_RUN", "").lower() == "true"
    rows = asyncio.run(
        _run_cell(
            source=args.source,
            category=args.category,
            region=args.region,
            dry_run=dry_run,
        )
    )
    print(f"wrote {rows} rows ({args.source}/{args.category}/{args.region})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
