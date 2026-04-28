"""Shared (category × region) cell driver for per-source refresh jobs.

Each refresh_<source>.py wrapper supplies the constants (which source,
which categories, which regions) and calls `run_grid` here. Lives under
`jobs/` because it's shared between sibling refresh modules; an
underscore prefix marks it as not-for-direct-CLI-use.

Cells are independent — one failure doesn't abort the rest, and the
returned `CellResult` list captures success or error per cell so the
quarterly cron can grep the summary.
"""

from __future__ import annotations

from dataclasses import dataclass

import structlog

from db import close_pool
from ingest.run import _run_cell

log = structlog.get_logger("pricing_intel.jobs.grid")


@dataclass(frozen=True)
class CellResult:
    source: str
    category: str
    region: str
    rows_written: int
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


async def run_grid(
    *,
    source: str,
    categories: tuple[str, ...],
    regions: tuple[str, ...],
    dry_run: bool = True,
) -> list[CellResult]:
    """Run every (category, region) cell for one source. Sequential.

    Per-result-priced sources (Apify) make parallel runs a budget-control
    hazard, and the free sources (OFF, NASS) are fast enough that serial
    is fine. Keeping a single execution path simpler.

    Tears down the postgres pool on the way out so callers can wrap with
    a single `asyncio.run(run_grid(...))` and still exit cleanly. (The
    pool resources are tied to the calling event loop; closing in a
    second `asyncio.run` after this returns would error.)
    """
    results: list[CellResult] = []
    total = len(categories) * len(regions)
    idx = 0
    for region in regions:
        for category in categories:
            idx += 1
            log.info(
                "refresh.cell_starting",
                source=source,
                index=idx,
                total=total,
                category=category,
                region=region,
            )
            try:
                rows = await _run_cell(
                    source=source,
                    category=category,
                    region=region,
                    dry_run=dry_run,
                )
                results.append(
                    CellResult(source=source, category=category, region=region, rows_written=rows)
                )
            except Exception as exc:  # noqa: BLE001 — top-level driver, want every cell logged
                log.exception(
                    "refresh.cell_failed",
                    source=source,
                    category=category,
                    region=region,
                    error=str(exc),
                )
                results.append(
                    CellResult(
                        source=source,
                        category=category,
                        region=region,
                        rows_written=0,
                        error=str(exc),
                    )
                )
    await close_pool()
    return results


def format_summary(results: list[CellResult], *, header: str) -> str:
    """Plain-text summary table — one line per cell, total at the bottom."""
    lines = ["", f"=== {header} ===", ""]
    width_cat = max((len(r.category) for r in results), default=0)
    width_reg = max((len(r.region) for r in results), default=0)
    for r in results:
        status = f"OK    rows={r.rows_written}" if r.ok else f"FAIL  {r.error}"
        lines.append(f"  {r.category:<{width_cat}}  {r.region:<{width_reg}}  {status}")
    total_rows = sum(r.rows_written for r in results)
    fails = sum(1 for r in results if not r.ok)
    lines.append("")
    lines.append(f"  cells: {len(results)}  failed: {fails}  rows_total: {total_rows}")
    return "\n".join(lines)
