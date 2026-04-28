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

import structlog
from dotenv import load_dotenv

from db import acquire, close_pool
from db.reference_prices import upsert_many
from db.schema import init_schema

from . import apify_client, open_food_facts, usda_nass
from .normalize import PriceObservation, aggregate

log = structlog.get_logger("pricing_intel.ingest.run")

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


async def _fetch(*, source: str, category: str, region: str) -> tuple[str, list[PriceObservation]]:
    if source == "off":
        return await open_food_facts.fetch_for_category(category=category, region=region)
    if source == "usda":
        return await usda_nass.fetch_for_category(category=category, region=region)
    if source == "apify":
        return await apify_client.fetch_for_category(category=category, region=region)
    raise ValueError(f"unknown source {source!r}")


async def _run_cell(*, source: str, category: str, region: str, dry_run: bool) -> int:
    if dry_run:
        os.environ["DRY_RUN"] = "true"

    raw_path, observations = await _fetch(source=source, category=category, region=region)
    rows = aggregate(observations)

    if not rows:
        log.warning(
            "ingest.no_rows",
            source=source,
            category=category,
            region=region,
            raw_path=raw_path,
            observations=len(observations),
            message=(
                "No reference_prices rows produced. Either too few observations "
                "(MIN_OBSERVATIONS_PER_CELL) or the source emits no prices."
            ),
        )
        return 0

    async with acquire() as (conn, dialect):
        await init_schema(conn, dialect)
        await upsert_many(conn, dialect, rows)
    log.info(
        "ingest.rows_written",
        source=source,
        category=category,
        region=region,
        raw_path=raw_path,
        rows=len(rows),
    )
    return len(rows)


async def _run_and_close(*, source: str, category: str, region: str, dry_run: bool) -> int:
    """Run one cell and tear the pool down inside the same event loop.

    Postgres pool resources are tied to whichever loop opened them;
    closing in a separate `asyncio.run(...)` triggers
    "Event loop is closed" plus unclosed-aiohttp-session warnings.
    """
    try:
        return await _run_cell(source=source, category=category, region=region, dry_run=dry_run)
    finally:
        await close_pool()


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    dry_run = args.dry_run or os.environ.get("DRY_RUN", "").lower() == "true"
    rows = asyncio.run(
        _run_and_close(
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
