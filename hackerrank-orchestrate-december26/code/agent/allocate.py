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

# D10 shape 2: the signed finance-terms reservation row of ad_limits
# ("Signed account finance terms for this full $135 booking.
#  Contribution is $9.20 per qualifying order, ...")
_FINANCE_REASON = re.compile(r"finance terms", re.IGNORECASE)
_FINANCE_PRICE = re.compile(r"full \$([\d,]+(?:\.\d+)?) booking", re.IGNORECASE)
_FINANCE_CONTRIB = re.compile(
    r"Contribution is \$([\d,]+(?:\.\d+)?) per qualifying order",
    re.IGNORECASE,
)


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


def _reservation_terms(placement):
    """(price, contribution) from the signed finance-terms row, or None.

    The price is read twice: from the row's ``max_spend_usd`` and from
    the "full $N booking" inside its reason text; the contribution is
    the "$N per qualifying order" of the same text. A row that is not
    a signed finance-terms reservation is not a candidate; a signed
    row whose prices disagree raises so the case keeps its fallback.
    """
    reason = placement.get("ad_limit_reason")
    if not reason or _FINANCE_REASON.search(reason) is None:
        return None
    price_match = _FINANCE_PRICE.search(reason)
    contrib_match = _FINANCE_CONTRIB.search(reason)
    if price_match is None or contrib_match is None:
        raise UnsupportedFamily(
            "contribution_in_question",
            "finance-terms row %s states no full booking price or "
            "contribution" % (placement.get("ad_limit_id"),),
        )
    price = Decimal(price_match.group(1).replace(",", ""))
    if price != placement["ad_cap"]:
        raise UnsupportedFamily(
            "contribution_in_question",
            "finance-terms row %s states a full $%s booking but caps at "
            "$%s" % (placement.get("ad_limit_id"), price, placement["ad_cap"]),
        )
    return price, Decimal(contrib_match.group(1).replace(",", ""))


def allocate_reservations(placements, request, parsed=None):
    """D10 shape 2: full-budget reservation alternatives (at most one).

    Per the question: project whole qualifying outcomes by multiplying
    the reservation price by historical outcomes per historical ad
    dollar, rounding down; net = projected x (signed contribution -
    per-order incentive) - reservation price. The better reservation is
    booked at its full price only when its net is positive and its
    settled historical secondary passes; otherwise the budget stays
    unallocated. Ranking: net, ties per D23.
    """
    _set_secondary_check(placements, request)
    budget = request["budget_usd"]
    incentive = request.get("incentive_cost_usd") or Decimal(0)
    candidates = []
    for placement in placements:
        terms = _reservation_terms(placement)
        placement["reservation"] = None
        placement["projected"] = None
        if terms is None:
            # no signed finance terms: no usable economics (D10)
            placement["cost"] = None
            continue
        price, contribution = terms
        placement["reservation"] = {
            "price": price,
            "contribution": contribution,
        }
        outcome = placement["outcome"]
        if (
            outcome["status"] == "confirmed"
            and outcome["value"]
            and placement["spend"]
        ):
            projected = metrics.floor_projection(
                price, outcome["value"], placement["spend"]
            )
            net = (
                Fraction(projected)
                * (Fraction(contribution) - Fraction(incentive))
                - Fraction(price)
            )
            placement["projected"] = projected
            placement["net"] = net
            placement["cost"] = net
            placement["primary_status"] = "projected"
        else:
            placement["net"] = None
            placement["cost"] = None
        if placement["secondary"]["status"] != "confirmed":
            continue
        if placement["meets_limit"] is not True:
            continue
        if placement["projected"] is None:
            continue
        if placement["net"] <= 0:
            continue
        if terms[0] > budget:
            placement["reservation_reject"] = "above the budget"
            continue
        candidates.append(placement)
    candidates.sort(
        key=lambda placement: (
            -placement["net"],
            -placement["outcome"]["value"],
            natural_key(placement["ad_id"]),
            natural_key(placement["scope_id"]),
        )
    )
    allocations = []
    booked = None
    if candidates:
        booked = candidates[0]
        booked["allocation_usd"] = booked["reservation"]["price"]
        booked["funded"] = True
        allocations.append(
            {
                "ad_variant_id": booked["ad_id"],
                "scope_id": booked["scope_id"],
                "allocation_usd": booked["reservation"]["price"],
            }
        )
    unallocated = request["budget_usd"] - sum(
        (entry["allocation_usd"] for entry in allocations), Decimal(0)
    )
    return {
        "allocations": allocations,
        "unallocated": unallocated,
        "threshold": None,
        "threshold_dropped": [],
        "shared_cap": None,
        "mode": "reservation",
        "incentive": incentive,
        "booked": (
            {
                "ad_id": booked["ad_id"],
                "scope_id": booked["scope_id"],
                "price": booked["reservation"]["price"],
                "contribution": booked["reservation"]["contribution"],
                "projected": booked["projected"],
                "net": booked["net"],
            }
            if booked
            else None
        ),
    }


def _primary(placements, request, parsed=None):
    """Compute the primary metric and the ranking key per objective.

    cost_per_outcome: spend / outcomes, best = lowest.
    net_value: net = value x outcomes - spend (exact), ranked by net per
    dollar of spend, best = highest (U1). The value per qualifying unit
    is the request's ``outcome_value_usd``, or the per-ad signed
    contribution stated in the question when there is one (D10); an ad
    with no usable value has no economics and is not funded.
    max_confirmed_outcomes: outcomes first, then outcomes per dollar
    (U2).
    Every key ends with the D23 tie-break: more confirmed outcomes,
    then natural ad id, then scope number, exact fractions throughout.
    """
    objective = request["objective"]
    contributions = ((parsed or {}).get("contributions") or {}).get("terms") or {}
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
            value = contributions.get(
                placement["ad_id"], request["outcome_value_usd"]
            )
            placement["cost"] = (
                metrics.net_value(value, outcomes, spend)
                if outcomes is not None and value is not None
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


def _block_price(placement):
    """The signed block price of one placement, or None (D11).

    The price is read twice: from the limit row's ``max_spend_usd`` and
    from the "$N total" inside its reason text. A row that is not a
    signed indivisible booking, or whose two prices disagree, is not a
    usable block; a disagreement on a signed row raises so the whole
    case keeps its fallback instead of booking an unreliable price.
    """
    reason = placement.get("ad_limit_reason")
    if not reason or _BOOKING_REASON.search(reason) is None:
        return None
    match = _BOOKING_PRICE.search(reason)
    if match is None:
        raise UnsupportedFamily(
            "indivisible_block",
            "signed booking row %s states no total price"
            % (placement.get("ad_limit_id"),),
        )
    stated = Decimal(match.group(1).replace(",", ""))
    if stated != placement["ad_cap"]:
        raise UnsupportedFamily(
            "indivisible_block",
            "signed booking row %s states $%s but caps at $%s"
            % (placement.get("ad_limit_id"), stated, placement["ad_cap"]),
        )
    return stated


def _set_secondary_check(placements, request):
    """meets_limit and zero allocation on every placement (shared)."""
    for placement in placements:
        placement["meets_limit"] = metrics.meets_limit(
            placement["secondary"]["value"],
            request["secondary_operator"],
            request["secondary_limit_pct"],
        )
        placement["allocation_usd"] = Decimal(0)
        placement["funded"] = False
        # default primary value: the historical outcome count; the D11
        # modes overwrite it with their projected decision number
        placement["cost"] = placement["outcome"]["value"]


def _block_candidates(placements, request):
    """Eligible blocks with their projected counts (D11).

    Projection: floor(block price x historical outcomes / historical
    spend) on the placement's pooled deliveries. Eligibility: a
    confirmed, passing, settled historical secondary (the question's
    "use the settled historical secondary rate"); a confirmed non-zero
    historical outcome count; a price that fits the budget and the
    scope cap when one exists.
    """
    budget = request["budget_usd"]
    candidates = []
    for placement in placements:
        placement["block_price"] = _block_price(placement)
        placement["projected"] = None
        if placement["block_price"] is None:
            continue
        outcome = placement["outcome"]
        if (
            outcome["status"] == "confirmed"
            and outcome["value"]
            and placement["spend"]
        ):
            placement["projected"] = metrics.floor_projection(
                placement["block_price"], outcome["value"], placement["spend"]
            )
        # U11: the projected count is the decision number
        placement["cost"] = placement["projected"]
        placement["primary_status"] = "projected"
        if placement["secondary"]["status"] != "confirmed":
            continue
        if placement["meets_limit"] is not True:
            continue
        if placement["projected"] is None:
            continue
        price = placement["block_price"]
        if price > budget:
            placement["block_reject"] = "above the budget"
            continue
        if (
            placement["scope_cap"] is not None
            and price > placement["scope_cap"]
        ):
            placement["block_reject"] = "above the scope cap"
            continue
        candidates.append(placement)
    return candidates


def allocate_blocks(placements, request, parsed=None):
    """D11: book at most one complete block at its signed amount.

    Ranking: the projected qualifying count, highest first; ties break
    per D23 (more confirmed outcomes, then natural ad id, then scope
    number). The winner is booked at its full price or nothing is
    booked; D9 fill-to-cap does not apply.
    """
    _set_secondary_check(placements, request)
    candidates = _block_candidates(placements, request)
    candidates.sort(
        key=lambda placement: (
            -placement["projected"],
            -placement["outcome"]["value"],
            natural_key(placement["ad_id"]),
            natural_key(placement["scope_id"]),
        )
    )
    allocations = []
    booked = None
    if candidates:
        booked = candidates[0]
        booked["allocation_usd"] = booked["block_price"]
        booked["funded"] = True
        allocations.append(
            {
                "ad_variant_id": booked["ad_id"],
                "scope_id": booked["scope_id"],
                "allocation_usd": booked["block_price"],
            }
        )
    unallocated = request["budget_usd"] - sum(
        (entry["allocation_usd"] for entry in allocations), Decimal(0)
    )
    return {
        "allocations": allocations,
        "unallocated": unallocated,
        "threshold": None,
        "threshold_dropped": [],
        "shared_cap": None,
        "mode": "block",
        "booked": (
            {
                "ad_id": booked["ad_id"],
                "scope_id": booked["scope_id"],
                "price": booked["block_price"],
                "projected": booked["projected"],
            }
            if booked
            else None
        ),
    }


def allocate_fixed_options(placements, request, parsed):
    """D11: the fixed booking options stated in the question.

    One option is booked at most ("buy each option at most once"; the
    bundle overlaps the standalone buys). An option is feasible when
    every leg fits its scope cap and its ad cap in effect, the total
    price fits the budget, the combined projected secondary rate meets
    the request's limit, and (when the question adds a per-market cap)
    every leg's rate meets that cap too. Ranking: total projected
    qualifying orders, ties per D23.
    """
    _set_secondary_check(placements, request)
    budget = request["budget_usd"]
    options = parsed["fixed_options"]
    # the per-market cap applies only when its named metric word is the
    # request's secondary metric ("uninstall" for
    # seven_day_uninstall_rate)
    market_word = parsed.get("market_cap_metric_word")
    market_cap = (
        parsed.get("market_cap_pct")
        if market_word and market_word in request["secondary_metric"]
        else None
    )
    by_market = {}
    for placement in placements:
        key = (placement["ad_id"], (placement["region"] or "").lower())
        by_market.setdefault(key, placement)
    feasible = []
    infeasible = []
    for option in options:
        legs = []
        reason = None
        for leg in option["legs"]:
            placement = by_market.get(
                (leg["ad"], leg["market"].lower())
            )
            if placement is None:
                reason = "names a market with no eligible placement"
                break
            if (
                placement["scope_cap"] is not None
                and leg["spend"] > placement["scope_cap"]
            ):
                reason = "a leg is above its scope cap"
                break
            if (
                placement["ad_cap"] is not None
                and leg["spend"] > placement["ad_cap"]
            ):
                reason = "a leg is above its ad cap"
                break
            legs.append((leg, placement))
        if reason is None:
            total_spend = sum(
                (leg["spend"] for leg, _ in legs), Decimal(0)
            )
            if total_spend > budget:
                reason = "is above the budget"
        if reason is None:
            uninstalls = sum(leg["uninstalls"] for leg, _ in legs)
            installs = sum(leg["installs"] for leg, _ in legs)
            combined = metrics.rate_pct(uninstalls, installs)
            if (
                metrics.meets_limit(
                    combined,
                    request["secondary_operator"],
                    request["secondary_limit_pct"],
                )
                is not True
            ):
                reason = "misses the combined secondary ceiling"
        if reason is None and market_cap is not None:
            for leg, _ in legs:
                leg_rate = metrics.rate_pct(
                    leg["uninstalls"], leg["installs"]
                )
                if (
                    metrics.meets_limit(leg_rate, "<=", market_cap)
                    is not True
                ):
                    reason = "misses the per-market cap"
                    break
        if reason is not None:
            infeasible.append({"name": option["name"], "reason": reason})
            continue
        feasible.append(
            {
                "name": option["name"],
                "legs": legs,
                "orders": sum(leg["orders"] for leg, _ in legs),
                "spend": total_spend,
                "uninstalls": uninstalls,
                "installs": installs,
                "combined": combined,
            }
        )
    feasible.sort(
        key=lambda entry: (
            -entry["orders"],
            -sum(
                placement["outcome"]["value"] or 0
                for _, placement in entry["legs"]
            ),
            tuple(
                natural_key(leg["ad"]) for leg, _ in entry["legs"]
            ),
        )
    )
    allocations = []
    chosen = None
    if feasible:
        chosen = feasible[0]
        for leg, placement in chosen["legs"]:
            placement["allocation_usd"] = leg["spend"]
            placement["funded"] = True
            leg_rate = metrics.rate_pct(leg["uninstalls"], leg["installs"])
            # U11: projected decision numbers for the booked legs
            placement["cost"] = leg["orders"]
            placement["primary_status"] = "projected"
            placement["secondary_value"] = leg_rate
            placement["secondary_status"] = "projected"
            placement["meets_limit"] = metrics.meets_limit(
                leg_rate,
                request["secondary_operator"],
                request["secondary_limit_pct"],
            )
            allocations.append(
                {
                    "ad_variant_id": leg["ad"],
                    "scope_id": placement["scope_id"],
                    "allocation_usd": leg["spend"],
                }
            )
    unallocated = request["budget_usd"] - sum(
        (entry["allocation_usd"] for entry in allocations), Decimal(0)
    )
    return {
        "allocations": allocations,
        "unallocated": unallocated,
        "threshold": None,
        "threshold_dropped": [],
        "shared_cap": None,
        "mode": "options",
        "chosen": (
            {
                "name": chosen["name"],
                "orders": chosen["orders"],
                "uninstalls": chosen["uninstalls"],
                "installs": chosen["installs"],
                "combined": chosen["combined"],
                "market_cap": market_cap,
            }
            if chosen
            else None
        ),
        "rejected": [
            {"name": entry["name"], "orders": entry["orders"]}
            for entry in feasible[1:]
        ],
        "infeasible": infeasible,
    }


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
    if parsed and parsed.get("fixed_options"):
        return allocate_fixed_options(placements, request, parsed)
    if parsed and parsed.get("block_mode"):
        return allocate_blocks(placements, request, parsed)
    if parsed and parsed.get("reservation_mode"):
        return allocate_reservations(placements, request, parsed)
    _primary(placements, request, parsed)
    objective = request["objective"]
    threshold = min_confirmed_outcomes(request.get("question"))
    zero_misroutes = (parsed or {}).get("zero_misroutes", {})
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
        if zero_misroutes.get("required"):
            # D28: "Require zero live-mode misroutes in the separate
            # live-mode routing review", separately from the floor
            misroute = placement.get("misroute")
            if not (
                misroute is not None
                and misroute["status"] == "confirmed"
                and misroute["value"] == 0
            ):
                placement["misroute_blocked"] = True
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
        # D28 flags: a ranking or misroute wording the two paths read
        # differently; the default was used and the row is flagged
        "ranking_flag": ((parsed or {}).get("ranking") or {}).get("flag"),
        "misroute_flag": zero_misroutes.get("flag"),
        "zero_misroutes": bool(zero_misroutes.get("required")),
    }
