"""Write one deterministic JSON trace per scored case (FR-30, D32).

For every request this replays the public agent pipeline (the same
functions ``main.process_request`` calls), keeps the intermediate
placement and allocation state, and writes ``traces/<case_id>.json``
with the family label, objective, evidence IDs, ranking order, funded
placements and rejection reasons.

The agent code is not modified and no field is invented: a field the
pipeline does not expose publicly is omitted with a note instead of
being reconstructed. Omissions:

- ``ranking_order`` is omitted for the block, options and reservation
  modes: those modes rank candidates inside ``agent.allocate`` and
  expose only the booked result, so the full ranked list cannot be
  obtained from public outputs without duplicating the ranking logic.
- ``rejections`` is omitted for fallback rows: the pipeline returns
  only the fallback rationale, not per-placement reasons.

Python 3.9, standard library only. Deterministic: same inputs give
byte-identical trace files.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_CODE_DIR = Path(__file__).resolve().parents[1]
if str(_CODE_DIR) not in sys.path:
    sys.path.insert(0, str(_CODE_DIR))

from agent.allocate import allocate  # noqa: E402
from agent.comparisons import build_comparisons  # noqa: E402
from agent.creative import build_creative  # noqa: E402
from agent.contract import build_row  # noqa: E402
from agent.data_access import DataAccess, natural_key  # noqa: E402
from agent.fallbacks import (  # noqa: E402
    UnsupportedFamily,
    detect_unsupported,
    fallback_row,
)
from agent.placements import build_placements  # noqa: E402
from agent.question_parse import parse as parse_question  # noqa: E402
from main import load_requests  # noqa: E402


def _number(value):
    """A Decimal as a JSON number: integral values without a fraction."""
    if value is None:
        return None
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def _family_label(parsed, allocation, fallback_label):
    """The allocation family of the case, from public pipeline state."""
    if fallback_label is not None:
        return fallback_label
    parts = [allocation.get("mode", "normal")]
    if allocation.get("shared_cap"):
        parts.append("shared_cap")
    if allocation.get("threshold") is not None:
        parts.append("min_confirmed_outcomes")
    if allocation.get("zero_misroutes"):
        parts.append("zero_misroutes")
    terms = ((parsed or {}).get("contributions") or {}).get("terms") or {}
    if terms:
        parts.append("contribution_in_question")
    if allocation.get("ranking_flag"):
        parts.append("ranking_flag")
    return "+".join(parts)


def _ranking_order(placements):
    """The ad/scope ids in ranking order, or None when not exposed.

    ``rank_key`` is set on every placement only by the normal ranking
    path of ``agent.allocate``; the D11/D10 modes rank candidates
    internally and expose no key, so their full ranked order is not
    obtainable from public outputs.
    """
    ranked = [p for p in placements if "rank_key" in p]
    if not ranked:
        return None
    ranked.sort(key=lambda p: p["rank_key"])
    return ["%s/%s" % (p["ad_id"], p["scope_id"]) for p in ranked]


def _rejection_reason(placement, request, allocation):
    """Why one placement got no money, from its public state flags."""
    if placement.get("funded"):
        return None
    outcome = placement["outcome"]
    secondary = placement["secondary"]
    threshold = allocation.get("threshold")
    if placement.get("block_reject"):
        return "block %s" % (placement["block_reject"],)
    if placement.get("reservation_reject"):
        return "reservation %s" % (placement["reservation_reject"],)
    if outcome["status"] != "confirmed" or not outcome["value"]:
        return "no confirmed outcome count (outcome status %s)" % (
            outcome["status"],
        )
    if placement.get("below_threshold"):
        return "only %s confirmed outcomes, below the required %s" % (
            outcome["value"],
            threshold,
        )
    if placement.get("misroute_blocked"):
        return "live-mode routing review is not zero"
    if secondary["status"] == "pending":
        return "secondary result still pending"
    if secondary["status"] == "partial_window":
        return "only a shorter-window secondary result"
    if secondary["status"] == "unavailable":
        return "secondary result unavailable"
    if placement.get("meets_limit") is False:
        return "fails the %s limit" % (request["secondary_metric"],)
    if placement.get("net") is not None and placement["net"] <= 0:
        return "net value is not positive"
    if (
        request["objective"] == "net_value"
        and placement.get("cost") is not None
        and placement["cost"] <= 0
    ):
        return "net value is not positive"
    if allocation.get("mode") in ("block", "reservation", "options"):
        return "not booked: another candidate ranked higher (at most one booking)"
    if placement.get("meets_limit") is True:
        return (
            "ranked below the funded placements; no budget or cap room "
            "remained"
        )
    return "zero cap or no remaining capacity"


def _rejections(placements, request, allocation):
    """Per-placement rejection reasons, in natural (ad, scope) order."""
    reasons = []
    for placement in sorted(
        placements,
        key=lambda p: (natural_key(p["ad_id"]), natural_key(p["scope_id"])),
    ):
        reason = _rejection_reason(placement, request, allocation)
        if reason is not None:
            reasons.append(
                {
                    "ad_variant_id": placement["ad_id"],
                    "scope_id": placement["scope_id"],
                    "reason": reason,
                }
            )
    return reasons


def _options_rejections(allocation):
    """The D11 fixed-options mode rejects whole options, not placements."""
    reasons = []
    for rejected in allocation.get("rejected", []):
        reasons.append(
            {
                "option": rejected["name"],
                "reason": "projects fewer qualifying orders (%s)"
                % (rejected["orders"],),
            }
        )
    for infeasible in allocation.get("infeasible", []):
        reasons.append(
            {"option": infeasible["name"], "reason": infeasible["reason"]}
        )
    return reasons


def build_trace(request, access):
    """One trace dict for a request, or (trace, fallback_label) pieces.

    Returns ``(trace, fallback_label)``; ``fallback_label`` is None for
    an analyzed case and carries the D36 family/error label otherwise.
    """
    fallback_label = detect_unsupported(request)
    if fallback_label is not None:
        row = fallback_row(request, fallback_label)
        return _fallback_trace(request, row, fallback_label), fallback_label
    try:
        parsed = parse_question(request)
        placements = build_placements(access, request, parsed)
        allocation = allocate(placements, request, parsed)
        comparisons = build_comparisons(
            access, request, placements, allocation, parsed
        )
        creative = build_creative(
            access, request, placements, allocation, comparisons
        )
        row = build_row(request, placements, allocation, comparisons, creative)
    except UnsupportedFamily as unsupported:
        fallback_label = unsupported.label
        row = fallback_row(request, fallback_label)
        return _fallback_trace(request, row, fallback_label), fallback_label
    except Exception as failure:  # mirrors main.py's per-case isolation
        fallback_label = "error:%s" % (type(failure).__name__,)
        row = fallback_row(request, fallback_label)
        return _fallback_trace(request, row, fallback_label), fallback_label

    ranking = _ranking_order(placements)
    trace = {
        "case_id": request["case_id"],
        "family": _family_label(parsed, allocation, None),
        "objective": request["objective"],
        "mode": allocation.get("mode", "normal"),
        "evidence_ids": [
            ref["source_id"]
            for ref in json.loads(row["evidence_refs_json"])
        ],
        "funded": [
            {
                "ad_variant_id": entry["ad_variant_id"],
                "scope_id": entry["scope_id"],
                "allocation_usd": _number(entry["allocation_usd"]),
            }
            for entry in allocation["allocations"]
        ],
        "rejections": _rejections(placements, request, allocation),
        "unallocated_budget_usd": _number(allocation["unallocated"]),
        "comparisons_emitted": len(comparisons.get("entries", [])),
        "creative_emitted": len(creative.get("entries", [])),
    }
    if ranking is not None:
        trace["ranking_order"] = ranking
    else:
        trace["ranking_order_omitted"] = (
            "the %s mode ranks candidates inside agent.allocate and "
            "exposes no public ranking key; only the booked result is "
            "public" % (allocation.get("mode", "normal"),)
        )
    if allocation.get("mode") == "options":
        trace["option_rejections"] = _options_rejections(allocation)
    return trace, None


def _fallback_trace(request, row, fallback_label):
    """The trace of a D36 fallback row: analyzed state is not public."""
    return {
        "case_id": request["case_id"],
        "family": fallback_label,
        "objective": request["objective"],
        "evidence_ids": [],
        "funded": [],
        "rejections_omitted": (
            "fallback row: the pipeline exposes no per-placement "
            "reasons for a case it did not analyze"
        ),
        "unallocated_budget_usd": _number(row["unallocated_budget_usd"]),
        "comparisons_emitted": 0,
        "creative_emitted": 0,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Write one JSON trace per scored case under traces/"
    )
    parser.add_argument("--requests", required=True, help="request CSV path")
    parser.add_argument(
        "--dataset",
        default=None,
        help="dataset directory (default: <repo>/dataset)",
    )
    parser.add_argument(
        "--out-dir",
        default=None,
        help="trace directory (default: <code>/traces)",
    )
    args = parser.parse_args(argv)

    repo_root = _CODE_DIR.parent
    dataset = Path(args.dataset) if args.dataset else repo_root / "dataset"
    out_dir = Path(args.out_dir) if args.out_dir else _CODE_DIR / "traces"
    out_dir.mkdir(parents=True, exist_ok=True)

    requests = load_requests(args.requests)
    access = DataAccess(dataset)
    families = {}
    try:
        for request in requests:
            trace, fallback_label = build_trace(request, access)
            if fallback_label is not None:
                families[fallback_label] = (
                    families.get(fallback_label, 0) + 1
                )
            path = out_dir / ("%s.json" % (request["case_id"],))
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(
                    json.dumps(
                        trace,
                        ensure_ascii=False,
                        separators=(",", ":"),
                        sort_keys=True,
                    )
                )
                handle.write("\n")
    finally:
        access.close()

    print("traces written: %d files under %s" % (len(requests), out_dir))
    for label in sorted(families):
        print("  fallback family %s: %d cases" % (label, families[label]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
