"""Exact-arithmetic tests for agent.metrics (D14)."""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

from agent import metrics


def test_meets_limit_exact_fractions():
    # U4: 1/23 = 4.35% passes, 2/23 = 8.70% fails against 6%
    assert metrics.meets_limit(metrics.rate_pct(1, 23), "<=", Decimal("6")) is True
    assert metrics.meets_limit(metrics.rate_pct(2, 23), "<=", Decimal("6")) is False


def test_meets_limit_inclusive_for_greater_equal():
    # case_382: 95/100 against >= 95; case_349: 104/130 against >= 80
    assert metrics.meets_limit(metrics.rate_pct(95, 100), ">=", Decimal("95")) is True
    assert metrics.meets_limit(metrics.rate_pct(104, 130), ">=", Decimal("80")) is True


def test_meets_limit_exact_boundary_is_inclusive():
    assert metrics.meets_limit(Fraction(6), "<=", Decimal("6")) is True


def test_meets_limit_none_value_and_bad_operator():
    assert metrics.meets_limit(None, "<=", Decimal("6")) is None
    with pytest.raises(ValueError):
        metrics.meets_limit(Fraction(1), "<", Decimal("6"))


def test_floor_projection_case_59():
    # 135 x 220 / 1024.2 = 28.998... must floor to 28 (D14)
    assert metrics.floor_projection(Decimal("135"), 220, Decimal("1024.2")) == 28


def test_cost_per_outcome():
    assert metrics.cost_per_outcome(72, 0) is None
    assert metrics.cost_per_outcome(72, None) is None
    assert metrics.cost_per_outcome(Decimal("72"), 12) == Fraction(6)


def test_rate_pct():
    assert metrics.rate_pct(1, 0) is None
    assert metrics.rate_pct(None, 28) is None
    assert metrics.rate_pct(1, 30) == Fraction(10, 3)


def test_display_round_half_even():
    assert metrics.display(Fraction(10, 3)) == Decimal("3.33")
    # exact halves round to even: the samples print 7.625 as 7.62 and
    # 3.125 as 3.12 (Python round behavior), 12.125 as 12.12
    assert metrics.display(Fraction(61, 8)) == Decimal("7.62")
    assert metrics.display(Fraction(25, 8)) == Decimal("3.12")
    assert metrics.display(Fraction(97, 8)) == Decimal("12.12")
    assert metrics.display(Fraction(6)) == Decimal("6.00")
    assert metrics.display(None) is None


def test_metrics_contains_no_float():
    source = Path(metrics.__file__).read_text(encoding="utf-8")
    assert "float(" not in source
