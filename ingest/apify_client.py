"""Apify Google Maps actor wrapper.

Stub — Phase 1 implementation will:
  - Run `compass/Google-Maps-Reviews-Scraper` (and friends) per (category, region) cell.
  - Page through results, retrying transient failures.
  - Land raw JSON in `gs://$GCS_BUCKET/raw/apify/<run-id>.json`.
  - Track per-run cost against the budget cap (risk #6 in the design doc).
"""

from __future__ import annotations


async def run_actor_for_cell(*, category: str, region: str) -> str:
    """Kick off an Apify actor run for one (category, region) cell.

    Returns the GCS object path of the landed raw payload.
    """
    raise NotImplementedError("apify_client.run_actor_for_cell — Phase 1")
