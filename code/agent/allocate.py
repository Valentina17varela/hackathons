"""Ranking, sizing and minimum evidence (D9, D11, D16, D23, D24, U1, U2)."""

from __future__ import annotations

import re
from decimal import Decimal
from fractions import Fraction

from agent import metrics
from agent.data_access import natural_key
from agent.fallbacks import UnsupportedFamily

# D16: "Require at least 9 confirmed outcomes before funding ..."
_MIN_CONFIRMED = re.compile(r"at least (\d+) confirmed", re.IGNORECASE)

# D11: the signed indivisible booking row of ad_limits ("Signed
# indivisible booking for the next flight: $150 total, ...")
_BOOKING_REASON = re.compile(r"signed indivisible booking", re.IGNORECASE)
_BOOKING_PRICE = re.compile(r"\$([\d,]+(?:\.\d+)?) total")

_SUPPORTED_OBJECTIVES = ("cost_per_outcome", "net_value", "max_confirmed_outcomes")


def min_confirmed_outcomes(question):
    """The D16 threshold N from the question text, or None."""
    match = _MIN_CONFIRMED.search(question or "")
    if match is None:
        return None
    return int(match.group(1))


def _rank(value, best="low"):
    """One ranking component: None sorts last, sign set by best order.

    ``best="low"`` ranks the smallest value first (cost per outcome);
    ``best="high"`` ranks the largest first (net per dollar, outcomes).
    """
    if value is None:
        return (1, Fraction(0))
    exact = Fraction(value)
    return (0, -exact if best == "high" else exact)


def _primary(placements, request):
    """Compute the primary metric and the ranking key per objective.

    cost_per_outcome: spend / outcomes, best = lowest.
    net_value: net = value x outcomes - spend (exact), ranked by net per
    dollar of spend, best = highest (U1).
    max_confirmed_outcomes: outcomes first, then outcomes per dollar
    (U2).
    Every key ends with the D23 tie-break: more confirmed outcomes,
    then natural ad id, then scope number, exact fractions throughout.
    """
    objective = request["objective"]
    if objective not in _SUPPORTED_OBJECTIVES:
        raise UnsupportedFamily(
            "objective:%s" % (objective,),
            "objective %r is not implemented in this run" % (objective,),
        )
    for placement in placements:
        outcomes = placement["outcome"]["value"]
        spend = placement["spend"]
        placement["meets_limit"] = metrics.meets_limit(
            placement["secondary"]["value"],
            request["secondary_operator"],
            request["secondary_limit_pct"],
        )
        placement["allocation_usd"] = Decimal(0)
        placement["funded"] = False
        ad_key = natural_key(placement["ad_id"])
        scope_key = natural_key(placement["scope_id"])
        outcomes_or_zero = outcomes or 0
        if objective == "cost_per_outcome":
            placement["cost"] = metrics.cost_per_outcome(spend, outcomes)
            placement["rank_key"] = (
                _rank(placement["cost"]),
                -outcomes_or_zero,
                ad_key,
                scope_key,
            )
        elif objective == "net_value":
            placement["cost"] = (
                metrics.net_value(request["outcome_value_usd"], outcomes, spend)
                if outcomes is not None
                else None
            )
            net = placement["cost"]
            per_dollar = (
                net / Fraction(spend) if net is not None and spend else None
            )
            placement["rank_key"] = (
                _rank(per_dollar, best="high"),
                -outcomes_or_zero,
                ad_key,
                scope_key,
            )
        else:  # max_confirmed_outcomes
            placement["cost"] = outcomes
            per_dollar = (
                Fraction(outcomes) / Fraction(spend)
                if outcomes is not None and spend
                else None
            )
            placement["rank_key"] = (
                _rank(outcomes, best="high"),
                _rank(per_dollar, best="high"),
                ad_key,
                scope_key,
            )


def allocate(placements, request, parsed=None):
    """Rank fundable placements by the objective and fill to the caps.

    A placement is fundable only when the secondary is confirmed with
    ``meets_limit`` True, the primary count is confirmed and non-zero
    (D24), and, for net_value, the net is positive. A D16 threshold
    ("at least N confirmed outcomes") additionally requires N pooled
    confirmed outcomes; pending never counts. Each funded placement is
    sized to ``min(scope cap left, ad cap, budget left)``; the scope cap
    is shared by all ads in the scope (D9). A shared cap stated in the
    question (D19, ``parsed['shared_cap']``) is one more cap, shared by
    the ads it names across all of the case's scopes. ``unallocated =
    budget_usd - sum(allocations)`` (D7).
    """
    _primary(placements, request)
    objective = request["objective"]
    threshold = min_confirmed_outcomes(request.get("question"))
    shared_cap = (parsed or {}).get("shared_cap")
    shared_ads = frozenset(shared_cap["ads"]) if shared_cap else frozenset()
    shared_left = shared_cap["amount"] if shared_cap else None

    fundable = []
    for placement in placements:
        if not (
            placement["meets_limit"] is True
            and placement["secondary"]["status"] == "confirmed"
            and placement["outcome"]["status"] == "confirmed"
            and placement["outcome"]["value"]
        ):
            continue
        if (
            objective == "net_value"
            and placement["cost"] is not None
            and placement["cost"] <= 0
        ):
            continue
        if threshold is not None and placement["outcome"]["value"] < threshold:
            placement["below_threshold"] = True
            continue
        fundable.append(placement)
    fundable.sort(key=lambda placement: placement["rank_key"])

    budget_left = request["budget_usd"]
    scope_left = {}
    for placement in placements:
        scope_left.setdefault(placement["scope_id"], placement["scope_cap"])

    allocations = []
    for placement in fundable:
        caps = [budget_left]
        if placement["ad_cap"] is not None:
            caps.append(placement["ad_cap"])
        scope_cap_left = scope_left[placement["scope_id"]]
        if scope_cap_left is not None:
            caps.append(scope_cap_left)
        if placement["ad_id"] in shared_ads:
            # D19: one combined cap over the ads the question names
            caps.append(shared_left)
        amount = min(caps)
        if amount <= 0:
            continue
        placement["allocation_usd"] = amount
        placement["funded"] = True
        allocations.append(
            {
                "ad_variant_id": placement["ad_id"],
                "scope_id": placement["scope_id"],
                "allocation_usd": amount,
            }
        )
        budget_left -= amount
        if scope_cap_left is not None:
            scope_left[placement["scope_id"]] = scope_cap_left - amount
        if placement["ad_id"] in shared_ads:
            shared_left -= amount

    unallocated = request["budget_usd"] - sum(
        (entry["allocation_usd"] for entry in allocations), Decimal(0)
    )
    threshold_dropped = [
        placement
        for placement in placements
        if placement.get("below_threshold")
    ]
    return {
        "allocations": allocations,
        "unallocated": unallocated,
        "threshold": threshold,
        "threshold_dropped": threshold_dropped,
        "shared_cap": shared_cap,
    }
