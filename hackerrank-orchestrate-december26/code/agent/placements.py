"""Eligible (ad, scope) placements built from deliveries as of the cutoff."""

from __future__ import annotations

from decimal import Decimal

from agent import metrics, snapshots
from agent.data_access import natural_key


def _pool_outcome(picks):
    """Pool the per-delivery outcome picks of one (ad, scope) (U10)."""
    statuses = {pick["status"] for pick in picks}
    if len(statuses) == 1 and statuses == {"unavailable"}:
        return {"value": None, "status": "unavailable", "rows": []}
    if len(statuses) != 1:
        # a partly settled pool is not a confirmed count (D24)
        return {"value": None, "status": "pending", "rows": picks}
    if "pending" in statuses:
        return {"value": None, "status": "pending", "rows": picks}
    total = sum(pick["value"] for pick in picks if pick["value"] is not None)
    return {"value": total, "status": "confirmed", "rows": picks}


def _pool_secondary(picks):
    """Pool numerators and denominators over the deliveries (U10)."""
    statuses = {pick["status"] for pick in picks}
    if len(statuses) == 1:
        status = statuses.pop()
        if status != "confirmed":
            return {"value": None, "status": status, "rows": picks}
    elif "pending" in statuses:
        return {"value": None, "status": "pending", "rows": picks}
    else:
        # any other mix (e.g. a partial-window row) is not established
        return {"value": None, "status": "unavailable", "rows": picks}
    numerator = sum(
        pick["row"]["numerator"]
        for pick in picks
        if pick["row"] is not None and pick["row"]["numerator"] is not None
    )
    denominator = sum(
        pick["row"]["denominator"]
        for pick in picks
        if pick["row"] is not None and pick["row"]["denominator"] is not None
    )
    if denominator == 0:
        return {"value": None, "status": "unavailable", "rows": picks}
    return {
        "value": metrics.rate_pct(numerator, denominator),
        "status": "confirmed",
        "rows": picks,
    }


def build_placements(access, request, parsed=None):
    """One placement per (ad, eligible scope) with data visible at as_of.

    Peer scopes never appear (they carry no case_id) and scopes with
    ``eligible = 0`` are skipped (FR-03). A (ad, scope) pair with more
    than one delivery pools them (U10): spend, outcomes, numerators and
    denominators are summed and every delivery ID is kept as evidence.
    ``scope_cap`` None means no scope-level cap was declared (D12); the
    rationale of affected rows says so. A question that requires zero
    live-mode misroutes (D28) also pools the ``misroute`` metric per
    placement so the gate can be checked.
    """
    case_id = request["case_id"]
    as_of = request["as_of"]
    zero_misroutes = bool((parsed or {}).get("zero_misroutes", {}).get("required"))
    placements = []
    for scope in access.scopes(case_id):
        if scope["eligible"] != 1:
            continue
        scope_id = scope["scope_id"]
        limits_by_ad = {
            row["ad_id"]: row for row in access.ad_limits_in_effect(scope_id, as_of)
        }
        by_ad = {}
        for delivery in access.deliveries(scope_id, as_of):
            by_ad.setdefault(delivery["ad_id"], []).append(delivery)
        for ad_id in sorted(by_ad, key=natural_key):
            deliveries = by_ad[ad_id]
            outcome_picks = [
                snapshots.pick_outcome(
                    access.outcome_reports(delivery["delivery_id"], as_of),
                    request["success_event"],
                )
                for delivery in deliveries
            ]
            secondary_picks = [
                snapshots.pick_secondary(
                    access.secondary_reports(delivery["delivery_id"], as_of),
                    request["secondary_metric"],
                )
                for delivery in deliveries
            ]
            misroute = None
            if zero_misroutes:
                # D28: the separate live-mode routing review, pooled
                # over the placement's deliveries like the secondary
                misroute = _pool_secondary(
                    [
                        snapshots.pick_secondary(
                            access.secondary_reports(
                                delivery["delivery_id"], as_of
                            ),
                            "live_mode_misrouting_rate",
                        )
                        for delivery in deliveries
                    ]
                )
            limit_row = limits_by_ad.get(ad_id)
            if limit_row is None:
                ad_cap = None  # no ad cap declared
            elif limit_row["remaining_capacity"] == 0:
                ad_cap = Decimal(0)  # D4: zero remaining capacity blocks spend
            else:
                ad_cap = limit_row["max_spend_usd"]
            placements.append(
                {
                    "ad_id": ad_id,
                    "scope_id": scope_id,
                    # the scope's region, used to match a market named in
                    # the question to its scope (D11 booking options)
                    "region": scope["region"],
                    "deliveries": deliveries,
                    "delivery_ids": [
                        delivery["delivery_id"] for delivery in deliveries
                    ],
                    "spend": sum(
                        (delivery["spend_usd"] for delivery in deliveries),
                        Decimal(0),
                    ),
                    "outcome": _pool_outcome(outcome_picks),
                    "secondary": _pool_secondary(secondary_picks),
                    "misroute": misroute,
                    "ad_cap": ad_cap,
                    "ad_limit_id": limit_row["limit_id"] if limit_row else None,
                    "ad_limit_reason": (
                        limit_row["reason"] if limit_row else None
                    ),
                    # None = no scope-level cap declared (D12)
                    "scope_cap": scope["max_spend_usd"],
                }
            )
    return placements
