"""Schemas — curve interpolation + Pydantic validation."""

from __future__ import annotations

import pytest

from pricing_engine.schemas import (
    Coefficients,
    PiecewiseCurve,
    PricingInput,
)


class TestPiecewiseCurve:
    def test_clamps_below_first_breakpoint(self) -> None:
        c = PiecewiseCurve(breakpoints=[(0.0, 0.4), (10.0, 0.0)])
        assert c.at(-5.0) == 0.4

    def test_clamps_above_last_breakpoint(self) -> None:
        c = PiecewiseCurve(breakpoints=[(0.0, 0.4), (10.0, 0.0)])
        assert c.at(50.0) == 0.0

    def test_interpolates_linearly(self) -> None:
        c = PiecewiseCurve(breakpoints=[(0.0, 0.4), (10.0, 0.0)])
        assert c.at(5.0) == pytest.approx(0.2)
        assert c.at(2.5) == pytest.approx(0.3)

    def test_exact_breakpoint(self) -> None:
        c = PiecewiseCurve(breakpoints=[(0.0, 0.4), (2.0, 0.25), (24.0, 0.0)])
        assert c.at(2.0) == 0.25

    def test_rejects_unsorted_breakpoints(self) -> None:
        with pytest.raises(ValueError):
            PiecewiseCurve(breakpoints=[(10.0, 0.0), (0.0, 0.4)])

    def test_rejects_empty(self) -> None:
        with pytest.raises(ValueError):
            PiecewiseCurve(breakpoints=[])


def test_pricing_input_rejects_invalid_category() -> None:
    with pytest.raises(ValueError):
        PricingInput(
            category="not_a_real_category",
            region="US",
            units=1,
            retail_value=10.0,
            hours_until_expiry=4.0,
            now_hour=12,
        )


def test_pricing_input_rejects_zero_retail() -> None:
    with pytest.raises(ValueError):
        PricingInput(
            category="bakery",
            region="US",
            units=1,
            retail_value=0.0,
            hours_until_expiry=4.0,
            now_hour=12,
        )


def test_coefficients_rejects_invalid_category() -> None:
    flat = PiecewiseCurve(breakpoints=[(0.0, 0.0)])
    with pytest.raises(ValueError):
        Coefficients(
            category="bogus",
            region="US",
            version=1,
            base_discount=0.3,
            expiry_curve=flat,
            inventory_curve=flat,
            time_of_day_curve=flat,
            source="seed",
        )
