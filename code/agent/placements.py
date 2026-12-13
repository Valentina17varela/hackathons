"""Eligible (ad, scope) placements built from deliveries as of the cutoff."""

from __future__ import annotations

from decimal import Decimal

from agent import snapshots
from agent.data_access import natural_key


def build_placements(access, request):
    """One placement per (ad, eligible scope) with data visible at as_of.

    Peer scopes never appear (they carry no case_id) and scopes with
    ``eligible = 0`` are skipped (FR-03). A (ad, scope) pair with more
    than one delivery raises: arm pooling (U10) is not in this slice.
    """
    case_id = request["case_id"]
    as_of = request["as_of"]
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
            if len(deliveries) > 1:
                raise NotImplementedError("U10 pooling is not in this slice")
            delivery = deliveries[0]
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
                    "delivery_id": delivery["delivery_id"],
                    "delivery_date": delivery["delivery_date"],
                    "spend": delivery["spend_usd"],
                    "outcome": snapshots.pick_outcome(
                        access.outcome_reports(delivery["delivery_id"], as_of),
                        request["success_event"],
                    ),
                    "secondary": snapshots.pick_secondary(
                        access.secondary_reports(delivery["delivery_id"], as_of),
                        request["secondary_metric"],
                    ),
                    "ad_cap": ad_cap,
                    "ad_limit_id": limit_row["limit_id"] if limit_row else None,
                    # None = no scope-level cap declared (D12)
                    "scope_cap": scope["max_spend_usd"],
                }
            )
    return placements
