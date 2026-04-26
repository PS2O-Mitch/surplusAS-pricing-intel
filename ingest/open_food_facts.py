"""Open Food Facts ingest (ODbL).

Stub — Phase 1 implementation will:
  - Pull bulk dump (preferred) or per-product API for grocery categories:
    produce, dairy, packaged_goods, frozen, mixed_bag.
  - Map OFF categories to the SurplusAS 9-category enum (see
    SurplusAS-API-2.0/shared/config.py / shared/prompts/system.py).
"""

from __future__ import annotations


async def fetch_for_category(*, category: str, region: str) -> str:
    """Fetch OFF rows for one (category, region) cell.

    Returns the GCS object path of the landed raw payload.
    """
    raise NotImplementedError("open_food_facts.fetch_for_category — Phase 1")
