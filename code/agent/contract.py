"""Row assembly and CSV writing for the output contract (U12, CON-01)."""

from __future__ import annotations

import csv
import json
from decimal import Decimal

from agent import metrics
from agent.data_access import natural_key

HEADER = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]


def _json_number(value):
    """A Decimal as a JSON number: integral values without a fraction part."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, int):
        return value
    raise TypeError("not a JSON number: %r" % (value,))


def _compact(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _money_text(value):
    """Money for detail and rationale text; every number here is computed."""
    if value is None:
        return "none"
    if value == value.to_integral_value():
        return str(int(value))
    return str(value)


def build_row(request, placements, allocation):
    """Assemble one output row dict from the computed placement state.

    The dict carries two private ``_``-prefixed keys (the D16 threshold
    and whether it dropped a placement) for the run summary;
    :func:`write_csv` writes only the HEADER columns.
    """
    ordered = sorted(
        placements,
        key=lambda placement: (
            natural_key(placement["ad_id"]),
            natural_key(placement["scope_id"]),
        ),
    )
    primary_unit = (
        "count" if request["objective"] == "max_confirmed_outcomes" else "USD"
    )
    metrics_entries = [
        {
            "ad_variant_id": placement["ad_id"],
            "scope": {"scope_id": placement["scope_id"]},
            "primary": {
                "name": request["objective"],
                "value": (
                    _json_number(metrics.display(placement["cost"]))
                    if placement["cost"] is not None
                    else None
                ),
                "unit": primary_unit,
                "status": placement["outcome"]["status"],
            },
            "secondary": {
                "name": request["secondary_metric"],
                "value": (
                    _json_number(metrics.display(placement["secondary"]["value"]))
                    if placement["secondary"]["value"] is not None
                    else None
                ),
                "unit": "percent",
                "status": placement["secondary"]["status"],
                "operator": request["secondary_operator"],
                "limit": _json_number(metrics.display(request["secondary_limit_pct"])),
                "meets_limit": placement["meets_limit"],
            },
        }
        for placement in ordered
    ]
    allocations = [
        {
            "ad_variant_id": entry["ad_variant_id"],
            "scope": {"scope_id": entry["scope_id"]},
            "allocation_usd": _json_number(entry["allocation_usd"]),
        }
        for entry in allocation["allocations"]
    ]
    return {
        "case_id": request["case_id"],
        "allocations_json": _compact(allocations),
        "unallocated_budget_usd": _json_number(allocation["unallocated"]),
        "decision_metrics_json": _compact(metrics_entries),
        # known gap in this slice: no creative or comparison analysis yet
        "creative_recommendations_json": _compact([]),
        "comparisons_json": _compact([]),
        "evidence_refs_json": _compact(_evidence_refs(request, ordered, allocation)),
        "rationale": _rationale(request, ordered, allocation),
        # private run-summary keys; never written to the CSV
        "_threshold": allocation.get("threshold"),
        "_threshold_dropped": [
            "%s in %s" % (placement["ad_id"], placement["scope_id"])
            for placement in allocation.get("threshold_dropped", [])
        ],
    }


def _evidence_refs(request, placements, allocation):
    """One {source_id, detail} per record relied on; never post-cutoff."""
    request_detail = (
        "request: budget $%s, %s %s %s percent limit"
        % (
            _money_text(request["budget_usd"]),
            request["secondary_metric"],
            request["secondary_operator"],
            _money_text(request["secondary_limit_pct"]),
        )
    )
    shared_cap = allocation.get("shared_cap")
    if shared_cap:
        # D19: the shared cap is stated in the question itself
        request_detail += "; shared cap $%s in effect on %s covers %s together" % (
            _money_text(shared_cap["amount"]),
            shared_cap["effective_on"],
            " and ".join(shared_cap["ads"]),
        )
    refs = [{"source_id": request["case_id"], "detail": request_detail}]
    scope_caps = {}
    for placement in placements:
        scope_caps.setdefault(placement["scope_id"], placement["scope_cap"])
    for scope_id in sorted(scope_caps, key=natural_key):
        cap = scope_caps[scope_id]
        detail = (
            "scope cap $%s" % _money_text(cap)
            if cap is not None
            else "no scope cap declared"
        )
        refs.append({"source_id": scope_id, "detail": detail})
    for placement in placements:
        if placement["ad_limit_id"] is not None:
            refs.append(
                {
                    "source_id": placement["ad_limit_id"],
                    "detail": "ad cap $%s for %s"
                    % (_money_text(placement["ad_cap"]), placement["ad_id"]),
                }
            )
    for placement in placements:
        # U10: every pooled delivery is listed as evidence
        for delivery in placement["deliveries"]:
            refs.append(
                {
                    "source_id": delivery["delivery_id"],
                    "detail": "%s in %s on %s, spend $%s"
                    % (
                        placement["ad_id"],
                        placement["scope_id"],
                        delivery["delivery_date"],
                        _money_text(delivery["spend_usd"]),
                    ),
                }
            )
        for pick in placement["outcome"]["rows"]:
            outcome_row = pick["row"]
            if outcome_row is None:
                continue
            if pick["value"] is not None:
                refs.append(
                    {
                        "source_id": outcome_row["report_id"],
                        "detail": "%s %s outcomes"
                        % (pick["value"], request["success_event"]),
                    }
                )
            else:
                refs.append(
                    {
                        "source_id": outcome_row["report_id"],
                        "detail": "%s count pending" % request["success_event"],
                    }
                )
        for pick in placement["secondary"]["rows"]:
            secondary_row = pick["row"]
            if secondary_row is None:
                continue
            if pick["value"] is not None:
                refs.append(
                    {
                        "source_id": secondary_row["report_id"],
                        "detail": "%s/%s %s"
                        % (
                            secondary_row["numerator"],
                            secondary_row["denominator"],
                            request["secondary_metric"],
                        ),
                    }
                )
            elif pick["status"] == "partial_window":
                refs.append(
                    {
                        "source_id": secondary_row["report_id"],
                        "detail": "%s covers only %s of the reference window"
                        % (
                            request["secondary_metric"],
                            secondary_row["window_days"],
                        ),
                    }
                )
            else:
                refs.append(
                    {
                        "source_id": secondary_row["report_id"],
                        "detail": "%s result pending" % request["secondary_metric"],
                    }
                )
    return refs


def _binding_cap(placement, allocation):
    """Which cap bound the amount, in a deterministic order."""
    if (
        placement["ad_cap"] is not None
        and placement["allocation_usd"] == placement["ad_cap"]
    ):
        return "ad cap"
    if (
        placement["scope_cap"] is not None
        and placement["allocation_usd"] == placement["scope_cap"]
    ):
        return "scope cap"
    shared_cap = allocation.get("shared_cap")
    if shared_cap and placement["ad_id"] in shared_cap["ads"]:
        # D19: the shared cap bound this placement when the combined
        # spend of the named ads reached it
        combined = sum(
            (
                entry["allocation_usd"]
                for entry in allocation["allocations"]
                if entry["ad_variant_id"] in shared_cap["ads"]
            ),
            Decimal(0),
        )
        if combined == shared_cap["amount"]:
            return "shared cap"
    return "remaining budget"


def _primary_text(request, placement):
    """Objective-aware wording for the primary metric value."""
    objective = request["objective"]
    value = metrics.display(placement["cost"])
    if objective == "cost_per_outcome":
        return "costs $%s per outcome" % _money_text(value)
    if objective == "net_value":
        return "nets $%s" % _money_text(value)
    return "has %s confirmed outcomes" % _money_text(value)


def _rationale(request, placements, allocation):
    """Short deterministic rationale; only computed numbers appear in it."""
    metric = request["secondary_metric"]
    threshold = allocation.get("threshold")
    by_key = {
        (placement["ad_id"], placement["scope_id"]): placement
        for placement in placements
    }
    sentences = []
    shared_cap = allocation.get("shared_cap")
    if shared_cap:
        # D19: one combined cap over the ads the question names
        sentences.append(
            "The shared cap of $%s in effect on %s covers %s together, "
            "bounding their combined spend."
            % (
                _money_text(shared_cap["amount"]),
                shared_cap["effective_on"],
                " and ".join(shared_cap["ads"]),
            )
        )
    for entry in allocation["allocations"]:
        placement = by_key[(entry["ad_variant_id"], entry["scope_id"])]
        where = "%s in %s" % (placement["ad_id"], placement["scope_id"])
        if len(placement["delivery_ids"]) > 1:
            where += " (pooled deliveries %s)" % (
                ", ".join(placement["delivery_ids"]),
            )
        sentences.append(
            "Funded %s with $%s (%s)."
            % (
                where,
                _money_text(entry["allocation_usd"]),
                _binding_cap(placement, allocation),
            )
        )
        if placement["scope_cap"] is None:
            # D12: no scope-level cap was available for this funded row
            sentences.append(
                "No scope cap was available for %s; only the ad cap and the "
                "remaining budget bound it." % (placement["scope_id"],)
            )
    for placement in placements:
        if placement["funded"]:
            continue
        where = "%s in %s" % (placement["ad_id"], placement["scope_id"])
        where = where[0].upper() + where[1:]
        if placement["outcome"]["status"] != "confirmed" or not placement["outcome"][
            "value"
        ]:
            sentences.append(
                "%s has no confirmed outcome count, so it is not fundable." % (where,)
            )
        elif placement.get("below_threshold"):
            # D16: fewer than N pooled confirmed outcomes
            sentences.append(
                "%s has only %s confirmed outcomes, below the required %s, "
                "so it is not funded."
                % (where, placement["outcome"]["value"], threshold)
            )
        elif placement["secondary"]["status"] == "partial_window":
            window = placement["secondary"]["rows"][0]["row"]
            sentences.append(
                "%s has only a shorter-window %s result (%s days), which is "
                "not established for the limit, so it is not funded."
                % (where, metric, window["window_days"])
            )
        elif placement["secondary"]["status"] == "pending":
            sentences.append(
                "%s %s and its %s result is still pending, so it is not "
                "funded." % (where, _primary_text(request, placement), metric)
            )
        elif placement["meets_limit"] is False:
            sentences.append(
                "%s %s but fails the %s limit (%s against %s)."
                % (
                    where,
                    _primary_text(request, placement),
                    metric,
                    _money_text(metrics.display(placement["secondary"]["value"])),
                    _money_text(request["secondary_limit_pct"]),
                )
            )
        else:
            sentences.append("%s is blocked by a zero cap." % (where,))
    sentences.append(
        "$%s of the $%s budget is unallocated."
        % (
            _money_text(allocation["unallocated"]),
            _money_text(request["budget_usd"]),
        )
    )
    return " ".join(sentences)


def write_csv(path, rows):
    """Write the CSV in UTF-8 with LF line endings and the exact header."""
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(HEADER)
        for row in rows:
            writer.writerow([row[column] for column in HEADER])
