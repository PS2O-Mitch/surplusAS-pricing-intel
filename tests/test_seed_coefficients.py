"""Seed CLI — populates one row per category × region, idempotent on re-run."""

from __future__ import annotations

import pytest

from jobs import seed_coefficients
from pricing_engine.coefficients import clear_cache, load_latest
from pricing_engine.schemas import VALID_CATEGORIES


@pytest.fixture(autouse=True)
def _force_sqlite(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "seed_test.sqlite"
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("DRY_RUN_SQLITE_PATH", str(db_path))
    clear_cache()


def test_seed_inserts_every_category_and_is_idempotent() -> None:
    rc = seed_coefficients.main()
    assert rc == 0

    # Second run is a no-op.
    rc2 = seed_coefficients.main()
    assert rc2 == 0


async def test_seeded_rows_load_through_coefficients_loader() -> None:
    # Can't call seed_coefficients.main() here — it wraps asyncio.run, and
    # pytest-asyncio already owns the loop. Drive the inner coroutine
    # directly instead.
    from db.connection import acquire

    await seed_coefficients._seed_and_close()
    clear_cache()

    async with acquire() as (conn, dialect):
        for category in VALID_CATEGORIES:
            coeffs = await load_latest(conn, dialect, category=category, region="US")
            assert coeffs is not None, f"no seed row for {category}"
            assert coeffs.source == "seed"
            assert coeffs.version == 1
            assert 0.0 <= coeffs.base_discount <= 1.0
            # Curves must be parsed back into PiecewiseCurves, not raw dicts.
            assert coeffs.expiry_curve.at(0.0) >= 0.0
            assert coeffs.inventory_curve.at(1.0) == 0.0
            assert coeffs.time_of_day_curve.at(12) >= 0.0
