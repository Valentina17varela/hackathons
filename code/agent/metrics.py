"""Exact arithmetic for decisions (D14): Fraction and Decimal only.

No ``float`` anywhere in this module: decisions are made with exact
fractions; :func:`display` exists only for output formatting.
"""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
from math import floor


def cost_per_outcome(spend, outcomes):
    """Spend per outcome as an exact Fraction; None when outcomes is None or 0."""
    if outcomes is None or outcomes == 0:
        return None
    return Fraction(spend) / Fraction(outcomes)


def rate_pct(numerator, denominator):
    """Numerator/denominator times 100 as an exact Fraction; None when undefined."""
    if numerator is None or denominator is None or denominator == 0:
        return None
    return Fraction(numerator) * 100 / Fraction(denominator)


def meets_limit(value, operator, limit):
    """Inclusive exact comparison (D14); None when the value is None."""
    if value is None:
        return None
    exact = Fraction(value)
    bound = Fraction(limit)
    if operator == "<=":
        return exact <= bound
    if operator == ">=":
        return exact >= bound
    raise ValueError("unsupported operator %r" % (operator,))


def floor_projection(price, outcomes, spend):
    """Floor of the exact price x outcomes / spend (D14: 28.998 must floor to 28)."""
    if spend is None or spend == 0 or outcomes is None:
        return None
    exact = Fraction(price) * Fraction(outcomes) / Fraction(spend)
    return floor(exact)


def display(value):
    """Round to 2 decimals, ROUND_HALF_UP, for output only; never a decision input."""
    if value is None:
        return None
    scaled = Fraction(value) * 100
    if scaled >= 0:
        return Decimal(floor(scaled + Fraction(1, 2))).scaleb(-2)
    return Decimal(-floor(-scaled + Fraction(1, 2))).scaleb(-2)
