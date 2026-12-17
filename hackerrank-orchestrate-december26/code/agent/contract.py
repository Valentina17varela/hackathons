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


def build_row(request, placements, allocation, comparisons=None, creative=None):
    """Assemble one output row dict from the computed placement state.

    ``comparisons`` and ``creative`` are the
    :func:`agent.comparisons.build_comparisons` /
    :func:`agent.creative.build_creative` results; None keeps both JSON
    columns empty. The dict carries two private ``_``-prefixed keys (the
    D16 threshold and whether it dropped a placement) for the run
    summary; :func:`write_csv` writes only the HEADER columns.
    """
    comparisons = comparisons or {}
    creative = creative or {}
    bounds = comparisons.get("bounds") or {}
    bounds_note = comparisons.get("bounds_note")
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
    metrics_entries = []
    for placement in ordered:
        entry = {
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
                # D11 modes carry their own projected primary status
                "status": placement.get(
                    "primary_status", placement["outcome"]["status"]
                ),
            },
            "secondary": {
                "name": request["secondary_metric"],
                "value": _json_number(
                    metrics.display(
                        placement.get(
                            "secondary_value",
                            placement["secondary"]["value"],
                        )
                    )
                )
                if placement.get(
                    "secondary_value", placement["secondary"]["value"]
                )
                is not None
                else None,
                "unit": "percent",
                "status": placement.get(
                    "secondary_status", placement["secondary"]["status"]
                ),
                "operator": request["secondary_operator"],
                "limit": _json_number(metrics.display(request["secondary_limit_pct"])),
                "meets_limit": placement["meets_limit"],
            },
        }
        # D21: the requested best/worst-case bounds ride on the matching
        # entry (the placement the bounds question is about)
        entry.update(
            bounds.get((placement["ad_id"], placement["scope_id"]), {})
        )
        metrics_entries.append(entry)
    allocations = [
        {
            "ad_variant_id": entry["ad_variant_id"],
            "scope": {"scope_id": entry["scope_id"]},
            "allocation_usd": _json_number(entry["allocation_usd"]),
        }
        for entry in allocation["allocations"]
    ]
    evidence_refs = _evidence_refs(request, ordered, allocation)
    # comparison and creative evidence rides after the placement refs
    evidence_refs.extend(comparisons.get("evidence", []))
    evidence_refs.extend(creative.get("evidence", []))
    rationale = _rationale(request, ordered, allocation)
    if bounds_note:
        # D21: the bounds numbers repeat in the rationale
        rationale = "%s %s" % (rationale, bounds_note)
    return {
        "case_id": request["case_id"],
        "allocations_json": _compact(allocations),
        "unallocated_budget_usd": _json_number(allocation["unallocated"]),
        "decision_metrics_json": _compact(metrics_entries),
        "creative_recommendations_json": _compact(creative.get("entries", [])),
        "comparisons_json": _compact(comparisons.get("entries", [])),
        "evidence_refs_json": _compact(evidence_refs),
        "rationale": rationale,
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
            if placement.get("block_price") is not None:
                detail = "signed indivisible block price $%s for %s" % (
                    _money_text(placement["block_price"]),
                    placement["ad_id"],
                )
            elif placement.get("reservation") is not None:
                detail = (
                    "signed finance-terms reservation: $%s full booking, "
                    "contribution $%s per qualifying order"
                    % (
                        _money_text(placement["reservation"]["price"]),
                        _money_text(placement["reservation"]["contribution"]),
                    )
                )
            else:
                detail = "ad cap $%s for %s" % (
                    _money_text(placement["ad_cap"]),
                    placement["ad_id"],
                )
            refs.append(
                {"source_id": placement["ad_limit_id"], "detail": detail}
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
        # D28: the separate live-mode routing review, when the question
        # made it a gate
        for pick in (placement.get("misroute") or {}).get("rows", []):
            misroute_row = pick["row"]
            if misroute_row is None:
                continue
            refs.append(
                {
                    "source_id": misroute_row["report_id"],
                    "detail": "%s/%s live_mode_misrouting_rate"
                    % (
                        misroute_row["numerator"],
                        misroute_row["denominator"],
                    ),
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


def _unallocated_sentence(request, allocation):
    return "$%s of the $%s budget is unallocated." % (
        _money_text(allocation["unallocated"]),
        _money_text(request["budget_usd"]),
    )


def _block_rationale(request, placements, allocation):
    """D11: at most one complete block at its signed amount."""
    metric = request["secondary_metric"]
    by_key = {
        (placement["ad_id"], placement["scope_id"]): placement
        for placement in placements
    }
    sentences = []
    booked = allocation.get("booked")
    if booked:
        placement = by_key[(booked["ad_id"], booked["scope_id"])]
        sentences.append(
            "Booked the complete %s block in %s for $%s: floor($%s x %s"
            " outcomes / $%s historical spend) = %s projected qualifying"
            " outcomes, settled %s %s within the %s%% limit."
            % (
                booked["ad_id"],
                booked["scope_id"],
                _money_text(booked["price"]),
                _money_text(booked["price"]),
                placement["outcome"]["value"],
                _money_text(placement["spend"]),
                booked["projected"],
                metric,
                _money_text(metrics.display(placement["secondary"]["value"])),
                _money_text(request["secondary_limit_pct"]),
            )
        )
        if placement["scope_cap"] is None:
            sentences.append(
                "No scope cap was available for %s; only the budget bound "
                "the booking." % (placement["scope_id"],)
            )
    for placement in placements:
        if placement["funded"] or placement.get("block_price") is None:
            continue
        where = "%s in %s" % (placement["ad_id"], placement["scope_id"])
        where = where[0].upper() + where[1:]
        if placement.get("block_reject"):
            sentences.append(
                "%s was not booked: its $%s block is %s."
                % (where, _money_text(placement["block_price"]), placement["block_reject"])
            )
        elif placement["secondary"]["status"] != "confirmed":
            sentences.append(
                "%s was not booked: its %s result is not settled."
                % (where, metric)
            )
        elif placement["meets_limit"] is not True:
            sentences.append(
                "%s was not booked: it fails the %s%% limit (%s against %s%%)."
                % (
                    where,
                    metric,
                    _money_text(metrics.display(placement["secondary"]["value"])),
                    _money_text(request["secondary_limit_pct"]),
                )
            )
        elif placement["projected"] is None:
            sentences.append(
                "%s was not booked: no confirmed historical outcome count "
                "to project from." % (where,)
            )
        else:
            sentences.append(
                "%s was not booked: it projects %s qualifying outcomes, "
                "fewer than the booked block (at most one complete block)."
                % (where, placement["projected"])
            )
    if not booked:
        sentences.append(
            "No complete block was bookable, so nothing was funded."
        )
    sentences.append(_unallocated_sentence(request, allocation))
    return " ".join(sentences)


def _options_rationale(request, placements, allocation):
    """D11: the fixed booking options stated in the question."""
    metric = request["secondary_metric"]
    sentences = []
    chosen = allocation.get("chosen")
    if chosen:
        leg_sentences = []
        for entry in allocation["allocations"]:
            leg_sentences.append(
                "%s in %s for $%s"
                % (
                    entry["ad_variant_id"],
                    entry["scope_id"],
                    _money_text(entry["allocation_usd"]),
                )
            )
        sentences.append(
            "Booked the %s option: %s, projecting %s qualifying "
            "orders with a combined %s/%s = %s%% %s within the %s%% limit."
            % (
                chosen["name"],
                " and ".join(leg_sentences),
                chosen["orders"],
                chosen["uninstalls"],
                chosen["installs"],
                _money_text(metrics.display(chosen["combined"])),
                metric,
                _money_text(request["secondary_limit_pct"]),
            )
        )
        if chosen["market_cap"] is not None:
            sentences.append(
                "Every funded market also stays within the %s%% per-market "
                "cap." % (_money_text(chosen["market_cap"]),)
            )
    else:
        sentences.append("No fixed booking option was feasible, so nothing was funded.")
    for rejected in allocation.get("rejected", []):
        sentences.append(
            "The %s option was not booked: it projects fewer qualifying "
            "orders (%s)." % (rejected["name"], rejected["orders"])
        )
    for infeasible in allocation.get("infeasible", []):
        sentences.append(
            "The %s option was not bookable: it %s."
            % (infeasible["name"], infeasible["reason"])
        )
    sentences.append(_unallocated_sentence(request, allocation))
    return " ".join(sentences)


def _reservation_rationale(request, placements, allocation):
    """D10 shape 2: full-budget reservation alternatives."""
    metric = request["secondary_metric"]
    sentences = []
    for placement in placements:
        reservation = placement.get("reservation")
        if reservation is None:
            continue
        where = "%s in %s" % (placement["ad_id"], placement["scope_id"])
        where = where[0].upper() + where[1:]
        if placement.get("reservation_reject"):
            sentences.append(
                "%s was not booked: its $%s reservation is %s."
                % (
                    where,
                    _money_text(reservation["price"]),
                    placement["reservation_reject"],
                )
            )
            continue
        if placement["projected"] is None:
            sentences.append(
                "%s was not booked: no confirmed historical outcome count "
                "to project from." % (where,)
            )
            continue
        sentences.append(
            "%s projects floor($%s x %s / $%s) = %s qualifying orders; "
            "net %s x ($%s - $%s) - $%s = $%s%s."
            % (
                where,
                _money_text(reservation["price"]),
                placement["outcome"]["value"],
                _money_text(placement["spend"]),
                placement["projected"],
                placement["projected"],
                _money_text(reservation["contribution"]),
                _money_text(allocation["incentive"]),
                _money_text(reservation["price"]),
                _money_text(metrics.display(placement["net"])),
                (
                    " with %s %s within the %s%% limit"
                    % (
                        metric,
                        _money_text(
                            metrics.display(placement["secondary"]["value"])
                        ),
                        _money_text(request["secondary_limit_pct"]),
                    )
                    if placement["meets_limit"] is True
                    else " but it fails the %s%% limit" % (
                        _money_text(request["secondary_limit_pct"]),
                    )
                ),
            )
        )
    booked = allocation.get("booked")
    if booked:
        sentences.append(
            "Booked the %s reservation in %s for $%s, the better "
            "economic alternative."
            % (booked["ad_id"], booked["scope_id"], _money_text(booked["price"]))
        )
        placement = [
            p
            for p in placements
            if p["ad_id"] == booked["ad_id"]
            and p["scope_id"] == booked["scope_id"]
        ][0]
        if placement["scope_cap"] is None:
            sentences.append(
                "No scope cap was available for %s; only the budget bound "
                "the booking." % (placement["scope_id"],)
            )
    else:
        sentences.append(
            "Neither reservation offers positive net value, so the budget "
            "stays unallocated."
        )
    sentences.append(_unallocated_sentence(request, allocation))
    return " ".join(sentences)


def _rationale(request, placements, allocation):
    """Short deterministic rationale; only computed numbers appear in it."""
    mode = allocation.get("mode")
    if mode == "block":
        return _block_rationale(request, placements, allocation)
    if mode == "options":
        return _options_rationale(request, placements, allocation)
    if mode == "reservation":
        return _reservation_rationale(request, placements, allocation)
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
        if allocation.get("zero_misroutes") and placement.get("misroute") is not None:
            # D28: the separate live-mode routing review is zero
            sentences.append(
                "The live-mode routing review for %s is zero."
                % (placement["scope_id"],)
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
        elif placement.get("misroute_blocked"):
            # D28: the separate live-mode routing review is not zero
            misroute = placement["misroute"]
            sentences.append(
                "%s %s but the live-mode routing review is not zero "
                "(%s), so it is not funded."
                % (
                    where,
                    _primary_text(request, placement),
                    _money_text(metrics.display(misroute["value"]))
                    if misroute is not None and misroute["value"] is not None
                    else "no settled review",
                ),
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
    if allocation.get("ranking_flag"):
        # D28: the wording could not be read reliably; default used
        sentences.append(
            "The question's ranking wording could not be read reliably, "
            "so the default ranking was used."
        )
    if allocation.get("misroute_flag"):
        sentences.append(
            "The zero-misroute wording could not be read reliably, so "
            "that extra check was not applied."
        )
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
