"""USDA FoodData Central ingest (public domain).

Stub — Phase 1 implementation will:
  - Pull the FDC bulk CSV for branded + foundation foods.
  - Map FDC food groups to the SurplusAS 9-category enum.
  - US-only; populates `region` with the appropriate US-* code.
"""

from __future__ import annotations


async def fetch_for_category(*, category: str) -> str:
    """Fetch FDC rows for one category. US coverage only.

    Returns the GCS object path of the landed raw payload.
    """
    raise NotImplementedError("usda_fdc.fetch_for_category — Phase 1")
