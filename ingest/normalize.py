"""Raw payload → reference_prices rows.

Stub — Phase 1 implementation will:
  - Load a raw payload from GCS (or local ./tmp/ in dry-run).
  - Infer restaurant tier from `$ / $$ / $$$` review signals.
  - Aggregate to (category, region, tier) p25/p50/p75 + sample_count.
  - Write a row per cell into `reference_prices` (or local SQLite in dry-run).
"""

from __future__ import annotations


async def normalize_payload(*, gcs_path: str, source: str) -> int:
    """Normalize one raw payload into reference_prices rows.

    Returns the number of rows written.
    """
    raise NotImplementedError("normalize.normalize_payload — Phase 1")
