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


def net_value(value_usd, outcomes, spend):
    """value x outcomes - spend as an exact Fraction (U1); None without outcomes."""
    if outcomes is None:
        return None
    return Fraction(value_usd) * Fraction(outcomes) - Fraction(spend)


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
    """Round to 2 decimals for output only; never a decision input.

    Ties round to even (ROUND_HALF_EVEN), matching the sample output
    (7.625 prints 7.62, 3.125 prints 3.12). Exact fractions throughout.
    """
    if value is None:
        return None
    scaled = Fraction(value) * 100
    negative = scaled < 0
    if negative:
        scaled = -scaled
    whole = floor(scaled)
    remainder = scaled - whole
    if remainder > Fraction(1, 2):
        whole += 1
    elif remainder == Fraction(1, 2) and whole % 2 == 1:
        whole += 1
    result = Decimal(whole).scaleb(-2)
    return -result if negative else result
