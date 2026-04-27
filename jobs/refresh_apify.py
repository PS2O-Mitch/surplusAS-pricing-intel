"""Phase 1 quarterly refresh driver for the Apify-sourced restaurant grid.

Iterates the (category, region) cells we care about for restaurants and
calls into `ingest.run._run_cell` for each. The current grid covers the
four Tampa Bay counties × the four foodservice categories (16 cells).

Run locally:

    APIFY_MAX_ITEMS_PER_CELL=50 \
    APIFY_MAX_USD_PER_RUN=0.25 \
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
from dataclasses import dataclass

import structlog
from dotenv import load_dotenv

from ingest.run import _run_cell

log = structlog.get_logger("pricing_intel.jobs.refresh_apify")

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


@dataclass(frozen=True)
class CellResult:
    category: str
    region: str
    rows_written: int
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


async def refresh_grid(
    *,
    categories: tuple[str, ...] = APIFY_CATEGORIES,
    regions: tuple[str, ...] = TAMPA_BAY_REGIONS,
    dry_run: bool = True,
) -> list[CellResult]:
    """Run every (category, region) cell sequentially and return results.

    Sequential by design — Apify per-result pricing makes parallel runs
    a budget-control hazard, and runs are short enough (~30s each) that
    serial is fine for a quarterly job.
    """
    results: list[CellResult] = []
    total = len(categories) * len(regions)
    idx = 0
    for region in regions:
        for category in categories:
            idx += 1
            log.info(
                "refresh.cell_starting",
                index=idx,
                total=total,
                category=category,
                region=region,
            )
            try:
                rows = await _run_cell(
                    source="apify",
                    category=category,
                    region=region,
                    dry_run=dry_run,
                )
                results.append(CellResult(category=category, region=region, rows_written=rows))
            except Exception as exc:  # noqa: BLE001 — top-level driver, want every cell logged
                log.exception(
                    "refresh.cell_failed", category=category, region=region, error=str(exc)
                )
                results.append(
                    CellResult(category=category, region=region, rows_written=0, error=str(exc))
                )
    return results


def format_summary(results: list[CellResult]) -> str:
    """Plain-text summary table — one line per cell, total at the bottom."""
    lines = ["", "=== Apify refresh summary ===", ""]
    width_cat = max(len(r.category) for r in results) if results else 0
    width_reg = max(len(r.region) for r in results) if results else 0
    for r in results:
        status = f"OK    rows={r.rows_written}" if r.ok else f"FAIL  {r.error}"
        lines.append(f"  {r.category:<{width_cat}}  {r.region:<{width_reg}}  {status}")
    total_rows = sum(r.rows_written for r in results)
    fails = sum(1 for r in results if not r.ok)
    lines.append("")
    lines.append(f"  cells: {len(results)}  failed: {fails}  rows_total: {total_rows}")
    return "\n".join(lines)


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
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    dry_run = args.dry_run or os.environ.get("DRY_RUN", "").lower() == "true"
    results = asyncio.run(refresh_grid(dry_run=dry_run))
    print(format_summary(results))
    fails = sum(1 for r in results if not r.ok)
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
