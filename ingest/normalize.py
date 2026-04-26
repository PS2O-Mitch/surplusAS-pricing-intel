"""Raw observations → ReferencePriceRow rows.

Each source module fetches a list of `PriceObservation` records (one per
real-world price datapoint), then this module aggregates by (category,
region, tier) into p25/p50/p75 + sample_count rows that go into
`reference_prices`.

Aggregation uses the empirical inclusive-quantile method: every input
contributes equally and outliers aren't trimmed at this stage. Outlier
trimming belongs upstream (the source-specific filter) or downstream
(the formula's anchor selection), not here.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from statistics import quantiles

from pydantic import BaseModel, Field

from db.reference_prices import VALID_SOURCES, ReferencePriceRow

# Minimum observations required for a (category, region, tier) cell to
# yield a row. Below this, p25/p50/p75 are unstable and we'd rather have
# no row than a noisy one. Tuned conservatively; re-evaluate once the
# Phase 2 formula has a fall-through to a coarser cell.
MIN_OBSERVATIONS_PER_CELL = 5


class PriceObservation(BaseModel):
    """One price datapoint produced by a source module."""

    category: str
    region: str
    tier: str | None = None
    source: str = Field(description="One of VALID_SOURCES")
    price: float = Field(gt=0)


def _percentiles(prices: list[float]) -> tuple[float, float, float]:
    """Empirical p25/p50/p75 of a non-empty price list."""
    qs = quantiles(prices, n=4, method="inclusive")
    return qs[0], qs[1], qs[2]


def aggregate(observations: Iterable[PriceObservation]) -> list[ReferencePriceRow]:
    """Bucket observations by (category, region, tier, source) and emit
    one ReferencePriceRow per cell that meets MIN_OBSERVATIONS_PER_CELL.

    Cells below the threshold are silently dropped — the count is logged
    by the caller, which has the (source, category, region) context to
    make the message useful.
    """
    buckets: dict[tuple[str, str, str | None, str], list[float]] = defaultdict(list)
    for obs in observations:
        if obs.source not in VALID_SOURCES:
            raise ValueError(f"unknown source {obs.source!r} (valid={VALID_SOURCES})")
        buckets[(obs.category, obs.region, obs.tier, obs.source)].append(obs.price)

    rows: list[ReferencePriceRow] = []
    for (category, region, tier, source), prices in buckets.items():
        if len(prices) < MIN_OBSERVATIONS_PER_CELL:
            continue
        p25, p50, p75 = _percentiles(prices)
        rows.append(
            ReferencePriceRow(
                category=category,
                region=region,
                tier=tier,
                source=source,
                p25=p25,
                p50=p50,
                p75=p75,
                sample_count=len(prices),
            )
        )
    return rows
