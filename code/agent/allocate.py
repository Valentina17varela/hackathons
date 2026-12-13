"""Ranking and sizing for the cost_per_outcome objective (D9, D23, D24)."""

from __future__ import annotations

from decimal import Decimal

from agent import metrics
from agent.data_access import natural_key


def allocate(placements, request):
    """Rank fundable placements by cost per outcome and fill to the caps.

    A placement is fundable only when the secondary is confirmed with
    ``meets_limit`` True and the primary is confirmed with outcomes > 0
    (D24). Ranking is cost per outcome ascending as an exact Fraction,
    then more outcomes first, then natural ad id, then scope number
    (D23). Each placement is sized to ``min(scope cap left, ad cap,
    budget left)``; the scope cap is shared by all ads in the scope
    (D9). ``unallocated = budget_usd - sum(allocations)`` (D7).
    """
    if request["objective"] != "cost_per_outcome":
        raise NotImplementedError(
            "objective %r is not in this slice" % (request["objective"],)
        )
    operator = request["secondary_operator"]
    limit = request["secondary_limit_pct"]
    for placement in placements:
        placement["cost"] = metrics.cost_per_outcome(
            placement["spend"], placement["outcome"]["value"]
        )
        placement["meets_limit"] = metrics.meets_limit(
            placement["secondary"]["value"], operator, limit
        )
        placement["allocation_usd"] = Decimal(0)
        placement["funded"] = False

    fundable = [
        placement
        for placement in placements
        if placement["meets_limit"] is True
        and placement["secondary"]["status"] == "confirmed"
        and placement["outcome"]["status"] == "confirmed"
        and placement["cost"] is not None
    ]
    fundable.sort(
        key=lambda placement: (
            placement["cost"],
            -placement["outcome"]["value"],
            natural_key(placement["ad_id"]),
            natural_key(placement["scope_id"]),
        )
    )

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

    unallocated = request["budget_usd"] - sum(
        (entry["allocation_usd"] for entry in allocations), Decimal(0)
    )
    return {"allocations": allocations, "unallocated": unallocated}
