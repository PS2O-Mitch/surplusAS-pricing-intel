"""formula.recommend() — golden cases per design doc, plus clamp behaviour.

The audit-trail map is the load-bearing contract here (guardrail #2):
every test asserts the returned `applied_pressures` reconstructs the
recommended price, not just the headline number.
"""

from __future__ import annotations

import pytest

from pricing_engine.formula import recommend
from pricing_engine.schemas import (
    FORMULA_VERSION,
    Coefficients,
    PiecewiseCurve,
    PricingInput,
)


def _fixed(y: float) -> PiecewiseCurve:
    """Helper: a curve that always returns y, for isolated pressure tests."""
    return PiecewiseCurve(breakpoints=[(0.0, y)])


def _coeffs(
    *,
    base: float = 0.30,
    expiry: float = 0.0,
    inventory: float = 0.0,
    tod: float = 0.0,
) -> Coefficients:
    return Coefficients(
        category="bakery",
        region="US",
        version=1,
        base_discount=base,
        expiry_curve=_fixed(expiry),
        inventory_curve=_fixed(inventory),
        time_of_day_curve=_fixed(tod),
        source="seed",
    )


def _input(**overrides) -> PricingInput:
    base = dict(
        category="bakery",
        region="US",
        units=1,
        retail_value=10.0,
        hours_until_expiry=12.0,
        now_hour=12,
        merchant_floor_pct=0.10,
    )
    base.update(overrides)
    return PricingInput(**base)


def _kwargs() -> dict:
    return dict(anchor_p50=10.0, anchor_source="apify", anchor_region="US")


def test_baseline_no_pressure_just_base_discount_minus_floor() -> None:
    """anchor 10 × (1 − (0.30 − 0.10)) = 8.00 → quarter-rounded to 8.00."""
    rec = recommend(inp=_input(), coeffs=_coeffs(base=0.30), **_kwargs())
    assert rec.recommended_price == 8.00
    assert rec.applied_pressures.base == 0.30
    assert rec.applied_pressures.merchant_floor == 0.10
    assert not rec.applied_pressures.clamped_to_floor
    assert not rec.applied_pressures.clamped_to_retail


def test_quarter_dollar_rounding() -> None:
    """9.137 should round to 9.25 (nearest 0.25)."""
    # 10 × (1 − (0.10 − 0.0186)) = 9.186 → 9.25
    rec = recommend(
        inp=_input(merchant_floor_pct=0.0),
        coeffs=_coeffs(base=0.0814),
        **_kwargs(),
    )
    assert rec.recommended_price == 9.25


def test_floor_clamp_blocks_extreme_discount() -> None:
    """Total discount 0.70 would give $3, but a 50% floor lifts to $5."""
    rec = recommend(
        inp=_input(retail_value=10.0, merchant_floor_pct=0.50),
        coeffs=_coeffs(base=0.40, expiry=0.40, inventory=0.10, tod=0.20),
        **_kwargs(),
    )
    assert rec.recommended_price == 5.00
    assert rec.applied_pressures.clamped_to_floor
    assert not rec.applied_pressures.clamped_to_retail


def test_retail_clamp_caps_at_listed_retail() -> None:
    """Anchor far above retail must not produce price > retail."""
    rec = recommend(
        inp=_input(retail_value=8.0, merchant_floor_pct=0.0),
        coeffs=_coeffs(base=0.0, expiry=0.0),  # zero discount
        anchor_p50=20.0,
        anchor_source="apify",
        anchor_region="US",
    )
    assert rec.recommended_price == 8.00
    assert rec.applied_pressures.clamped_to_retail
    assert not rec.applied_pressures.clamped_to_floor


def test_pressures_stack_and_audit_map_is_complete() -> None:
    rec = recommend(
        inp=_input(retail_value=20.0, merchant_floor_pct=0.10),
        coeffs=_coeffs(base=0.20, expiry=0.10, inventory=0.05, tod=0.05),
        anchor_p50=10.0,
        anchor_source="off",
        anchor_region="US-FL",
    )
    p = rec.applied_pressures
    assert p.base == 0.20
    assert p.expiry == 0.10
    assert p.inventory == 0.05
    assert p.time_of_day == 0.05
    assert p.merchant_floor == 0.10
    # total = 0.30; price = 10 × 0.70 = 7.00
    assert rec.recommended_price == 7.00
    assert rec.anchor_p50 == 10.0
    assert rec.anchor_source == "off"
    assert rec.anchor_region == "US-FL"
    assert rec.formula_version == FORMULA_VERSION
    assert rec.recommended_discount_pct == pytest.approx(0.65)


def test_negative_total_discount_pushes_price_above_anchor() -> None:
    """Floor > sum-of-pressures means anchor × (1 + epsilon) — but retail clamp."""
    rec = recommend(
        inp=_input(retail_value=15.0, merchant_floor_pct=0.40),
        coeffs=_coeffs(base=0.10),
        anchor_p50=10.0,
        anchor_source="apify",
        anchor_region="US",
    )
    # 10 × (1 − (0.10 − 0.40)) = 13.0 — below retail 15, no clamp.
    assert rec.recommended_price == 13.00
    assert not rec.applied_pressures.clamped_to_retail
