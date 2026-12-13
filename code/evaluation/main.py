"""Evaluator entry point (FR-31): one verdict per scored case_id.

python code/evaluation/main.py --requests dataset/marketing_requests.csv
    --output output.csv --out code/evaluation/evaluation.md

Every case is re-checked independently of the agent's decision modules
(:mod:`evaluation.independent` re-derives the placements, metrics,
ranking and sizing from the dataset; only the read-only
``agent.data_access`` retrieval layer is shared).  The checks per case:

- structure and exact budget reconciliation
  (``sum(allocation_usd) + unallocated_budget_usd == budget_usd``);
- every funded (ad, scope) is eligible, within the scope cap and the
  ad cap in effect at ``as_of``, and every evidence ID exists with its
  date at or before ``as_of``;
- each primary metric value is recomputed from the raw rows with exact
  ``Fraction`` arithmetic and must equal the reported value and status;
- the funded set follows the ranking rule: no unfunded passing
  placement may rank above a funded one while budget or caps remained
  (checked by re-deriving the full expected allocation);
- fallback rows ("not analyzed", D36) are reported as SKIPPED, never
  PASS — after verifying that the fallback itself is well formed and
  justified by an unimplemented family.

The report is deterministic: no timestamps, no wall-clock values, cases
in request-file order.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_CODE_DIR = Path(__file__).resolve().parents[1]
if str(_CODE_DIR) not in sys.path:
    sys.path.insert(0, str(_CODE_DIR))

from agent.data_access import DataAccess, natural_key  # noqa: E402
from evaluation import independent  # noqa: E402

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

_JSON_COLUMNS = (
    "allocations_json",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
)

_MONEY_COLUMNS = (
    "budget_usd",
    "outcome_value_usd",
    "incentive_cost_usd",
    "secondary_limit_pct",
)

_FALLBACK_MARK = "Request not analyzed"


def _money(text: Optional[str]) -> Optional[Decimal]:
    if text is None or text == "":
        return None
    return Decimal(text)


def load_requests(path) -> List[Dict[str, Any]]:
    """Request rows as dicts in file order, money columns as Decimal."""
    with open(path, newline="", encoding="utf-8") as handle:
        rows = []
        for raw in csv.DictReader(handle):
            row = dict(raw)
            for column in _MONEY_COLUMNS:
                if column in row:
                    row[column] = _money(row[column])
            rows.append(row)
        return rows


def load_output(path) -> Tuple[Dict[str, Dict[str, str]], bool]:
    """Output rows keyed by case_id, and whether the header is exact."""
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        header_ok = reader.fieldnames == HEADER
        rows = {row["case_id"]: row for row in reader}
    return rows, header_ok


def _json_dec(value) -> Optional[Decimal]:
    """A JSON number as an exact Decimal; None stays None."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise TypeError("boolean is not a number")
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(repr(value))
    raise TypeError("not a JSON number: %r" % (value,))


def _text_dec(text) -> Optional[Decimal]:
    """A CSV money field as an exact Decimal; None on a bad format."""
    if text is None or text == "":
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _money_text(value) -> str:
    if value is None:
        return "none"
    if value == value.to_integral_value():
        return str(int(value))
    return str(value)


def _parse_json_cells(row) -> Tuple[Dict[str, Optional[list]], List[str]]:
    """Parse the five _json cells; problems for anything unparseable."""
    cells: Dict[str, Optional[list]] = {}
    problems: List[str] = []
    for column in _JSON_COLUMNS:
        try:
            value = json.loads(row[column])
        except (ValueError, TypeError):
            problems.append("%s does not parse as JSON" % (column,))
            cells[column] = None
            continue
        if not isinstance(value, list) or any(
            not isinstance(item, dict) for item in value
        ):
            problems.append("%s is not an array of objects" % (column,))
            cells[column] = None
            continue
        cells[column] = value
    return cells, problems


def _budget_problem(request, row, allocations) -> Optional[str]:
    """Exact reconciliation: allocations + unallocated == budget_usd."""
    budget = request["budget_usd"]
    unallocated = _text_dec(row["unallocated_budget_usd"])
    if unallocated is None:
        return "unallocated_budget_usd %r is not a number" % (
            row["unallocated_budget_usd"],
        )
    if unallocated < 0:
        return "unallocated_budget_usd %s is negative" % (unallocated,)
    total = Decimal(0)
    for entry in allocations:
        amount = entry.get("allocation_usd")
        try:
            total += _json_dec(amount) or Decimal(0)
        except TypeError:
            return "allocation_usd %r is not a number" % (amount,)
    if total + unallocated != budget:
        return (
            "allocations $%s plus unallocated $%s do not equal the "
            "$%s budget" % (_money_text(total), _money_text(unallocated), _money_text(budget))
        )
    return None


def _placement_label(ad_id, scope_id) -> str:
    return "%s in %s" % (ad_id, scope_id)


def _allocation_list(allocations) -> Tuple[List[Tuple[str, str, Decimal]], List[str]]:
    """The reported allocations as (ad, scope, amount) with shape checks."""
    parsed: List[Tuple[str, str, Decimal]] = []
    problems: List[str] = []
    for entry in allocations:
        ad_id = entry.get("ad_variant_id")
        scope = entry.get("scope")
        scope_id = scope.get("scope_id") if isinstance(scope, dict) else None
        amount = entry.get("allocation_usd")
        if not isinstance(ad_id, str) or not isinstance(scope_id, str):
            problems.append(
                "allocation %r lacks an ad_variant_id or scope.scope_id string"
                % (entry,)
            )
            continue
        try:
            amount_dec = _json_dec(amount)
        except TypeError:
            problems.append(
                "allocation_usd %r for %s is not a number"
                % (amount, _placement_label(ad_id, scope_id))
            )
            continue
        if amount_dec is None or amount_dec <= 0:
            problems.append(
                "allocation_usd for %s is not a positive number"
                % (_placement_label(ad_id, scope_id),)
            )
            continue
        parsed.append((ad_id, scope_id, amount_dec))
    return parsed, problems


def _eligibility_problems(
    request, parsed_allocations, access
) -> List[str]:
    """Eligibility, delivery existence and cap checks for funded rows."""
    problems: List[str] = []
    case_id = request["case_id"]
    as_of = request["as_of"]
    scope_rows = access.scopes(case_id)
    scopes = {scope["scope_id"]: scope for scope in scope_rows}
    campaign_ads = {
        ad["ad_id"]
        for ad in access.ads_for_campaign(request["campaign_id"])
        if ad["ad_source"] == "campaign"
    }
    deliveries_by_scope: Dict[str, Dict[str, int]] = {}
    for scope in scope_rows:
        counts: Dict[str, int] = {}
        for delivery in access.deliveries(scope["scope_id"], as_of):
            counts[delivery["ad_id"]] = counts.get(delivery["ad_id"], 0) + 1
        deliveries_by_scope[scope["scope_id"]] = counts

    scope_totals: Dict[str, Decimal] = {}
    pair_totals: Dict[Tuple[str, str], Decimal] = {}
    seen_pairs = set()
    for ad_id, scope_id, amount in parsed_allocations:
        label = _placement_label(ad_id, scope_id)
        if (ad_id, scope_id) in seen_pairs:
            problems.append("%s is funded more than once" % (label,))
        seen_pairs.add((ad_id, scope_id))
        scope_row = scopes.get(scope_id)
        if scope_row is None:
            problems.append(
                "funded scope %s is not a scope of %s" % (scope_id, case_id)
            )
            continue
        if scope_row["eligible"] != 1:
            problems.append("funded scope %s is not eligible" % (scope_id,))
        if ad_id not in campaign_ads:
            problems.append(
                "funded ad %s is not a campaign ad of %s"
                % (ad_id, request["campaign_id"])
            )
        if deliveries_by_scope.get(scope_id, {}).get(ad_id, 0) < 1:
            problems.append(
                "%s has no delivery in %s by as_of %s" % (label, scope_id, as_of)
            )
        scope_totals[scope_id] = scope_totals.get(scope_id, Decimal(0)) + amount
        pair_totals[(scope_id, ad_id)] = (
            pair_totals.get((scope_id, ad_id), Decimal(0)) + amount
        )

    for scope_id in sorted(scope_totals, key=natural_key):
        cap = scopes[scope_id]["max_spend_usd"]
        total = scope_totals[scope_id]
        if cap is not None and total > cap:
            problems.append(
                "scope %s is funded $%s, over its $%s scope cap"
                % (scope_id, _money_text(total), _money_text(cap))
            )
    for scope_id, ad_id in sorted(pair_totals, key=lambda k: (natural_key(k[0]), natural_key(k[1]))):
        total = pair_totals[(scope_id, ad_id)]
        limits = {
            row["ad_id"]: row
            for row in access.ad_limits_in_effect(scope_id, as_of)
        }
        limit_row = limits.get(ad_id)
        if limit_row is None:
            continue
        if limit_row["remaining_capacity"] == 0:
            cap = Decimal(0)
        else:
            cap = limit_row["max_spend_usd"]
        if cap is not None and total > cap:
            problems.append(
                "%s is funded $%s, over its $%s ad cap in effect at as_of"
                % (_placement_label(ad_id, scope_id), _money_text(total), _money_text(cap))
            )
    return problems


def _evidence_problems(request, refs, evidence, known_case_ids) -> List[str]:
    """Every evidence ID exists and is at or before as_of (D1)."""
    problems: List[str] = []
    for ref in refs:
        source_id = ref.get("source_id")
        detail = ref.get("detail")
        if not isinstance(detail, str) or not detail:
            problems.append(
                "evidence ref %r has no detail string" % (source_id,)
            )
        problem = evidence.check(source_id, request["as_of"], known_case_ids)
        if problem is not None:
            problems.append(problem)
    return problems


def _metric_problems(request, placements, metrics_entries) -> List[str]:
    """Recompute every primary and secondary value from the raw rows."""
    problems: List[str] = []
    objective = request["objective"]
    expected_map = {
        (placement["ad_id"], placement["scope_id"]): placement
        for placement in placements
    }
    reported_map = {}
    for entry in metrics_entries:
        scope = entry.get("scope")
        key = (
            entry.get("ad_variant_id"),
            scope.get("scope_id") if isinstance(scope, dict) else None,
        )
        reported_map[key] = entry

    keys = sorted(
        set(expected_map) | set(reported_map),
        key=lambda key: (natural_key(key[0] or ""), natural_key(key[1] or "")),
    )
    for key in keys:
        label = _placement_label(key[0], key[1])
        if key not in expected_map:
            problems.append(
                "metrics entry for %s has no eligible placement" % (label,)
            )
            continue
        if key not in reported_map:
            problems.append("missing metrics entry for %s" % (label,))
            continue
        placement = expected_map[key]
        entry = reported_map[key]
        primary = entry.get("primary")
        secondary = entry.get("secondary")
        if not isinstance(primary, dict) or not isinstance(secondary, dict):
            problems.append(
                "metrics entry for %s lacks a primary or secondary object"
                % (label,)
            )
            continue
        if primary.get("name") != objective:
            problems.append(
                "primary name %r does not match the objective %r"
                % (primary.get("name"), objective)
            )
        if primary.get("status") != placement["outcome"]["status"]:
            problems.append(
                "primary status for %s is %r, recomputed %r"
                % (
                    label,
                    primary.get("status"),
                    placement["outcome"]["status"],
                )
            )
        try:
            reported_value = _json_dec(primary.get("value"))
        except TypeError:
            problems.append(
                "primary value %r for %s is not a number"
                % (primary.get("value"), label)
            )
            reported_value = None
        expected_value = independent.display(placement["cost"])
        if expected_value != reported_value or (
            expected_value is None) != (reported_value is None):
            problems.append(
                "primary value for %s is %s, recomputed %s from the raw rows"
                % (
                    label,
                    _money_text(reported_value),
                    _money_text(expected_value),
                )
            )
        if secondary.get("name") != request["secondary_metric"]:
            problems.append(
                "secondary name %r does not match the request metric %r"
                % (secondary.get("name"), request["secondary_metric"])
            )
        if secondary.get("operator") != request["secondary_operator"]:
            problems.append(
                "secondary operator %r does not match the request %r"
                % (
                    secondary.get("operator"),
                    request["secondary_operator"],
                )
            )
        if secondary.get("status") != placement["secondary"]["status"]:
            problems.append(
                "secondary status for %s is %r, recomputed %r"
                % (
                    label,
                    secondary.get("status"),
                    placement["secondary"]["status"],
                )
            )
        try:
            reported_secondary = _json_dec(secondary.get("value"))
        except TypeError:
            problems.append(
                "secondary value %r for %s is not a number"
                % (secondary.get("value"), label)
            )
            reported_secondary = None
        expected_secondary = independent.display(placement["secondary"]["value"])
        if expected_secondary != reported_secondary or (
            expected_secondary is None) != (reported_secondary is None):
            problems.append(
                "secondary value for %s is %s, recomputed %s"
                % (
                    label,
                    _money_text(reported_secondary),
                    _money_text(expected_secondary),
                )
            )
        try:
            reported_limit = _json_dec(secondary.get("limit"))
        except TypeError:
            reported_limit = None
        expected_limit = independent.display(request["secondary_limit_pct"])
        if expected_limit != reported_limit or (
            expected_limit is None) != (reported_limit is None):
            problems.append(
                "secondary limit for %s is %s, the request says %s"
                % (
                    label,
                    _money_text(reported_limit),
                    _money_text(expected_limit),
                )
            )
        if secondary.get("meets_limit") != placement["meets_limit"]:
            problems.append(
                "meets_limit for %s is %r, recomputed %r with the exact fraction"
                % (label, secondary.get("meets_limit"), placement["meets_limit"])
            )
    return problems


def _ranking_problem(request, expected, parsed_allocations) -> Optional[str]:
    """The funded set must match the independent ranking and sizing."""
    expected_list = [
        (entry["ad_variant_id"], entry["scope_id"], entry["allocation_usd"])
        for entry in expected["allocations"]
    ]
    reported_list = [
        (ad_id, scope_id, amount) for ad_id, scope_id, amount in parsed_allocations
    ]
    if expected_list == reported_list:
        return None
    expected_keys = [(ad, scope) for ad, scope, _ in expected_list]
    reported_keys = [(ad, scope) for ad, scope, _ in reported_list]
    if set(expected_keys) != set(reported_keys):
        return (
            "the funded set does not follow the ranking rule: expected %s, "
            "found %s"
            % (
                _keys_text(expected_keys),
                _keys_text(reported_keys),
            )
        )
    if expected_keys != reported_keys:
        return (
            "allocation order does not follow the ranking: expected %s, "
            "found %s"
            % (_keys_text(expected_keys), _keys_text(reported_keys))
        )
    for expected_entry, reported_entry in zip(expected_list, reported_list):
        if expected_entry[2] != reported_entry[2]:
            return (
                "allocation for %s is $%s, expected $%s (the smallest of "
                "the scope cap left, the ad cap and the budget left)"
                % (
                    _placement_label(expected_entry[0], expected_entry[1]),
                    _money_text(reported_entry[2]),
                    _money_text(expected_entry[2]),
                )
            )
    return None


def _keys_text(keys) -> str:
    if not keys:
        return "nothing funded"
    return ", ".join(_placement_label(ad, scope) for ad, scope in keys)


def evaluate_case(request, row, access, evidence, known_case_ids):
    """All problems found for one case, plus the D36 family label.

    Returns ``(problems, family)``; an empty problem list means the row
    passes (or, for a fallback row, is a well-formed skip).
    """
    problems: List[str] = []
    cells, parse_problems = _parse_json_cells(row)
    problems.extend(parse_problems)
    allocations = cells["allocations_json"] or []
    if cells["allocations_json"] is None:
        return problems

    budget_problem = _budget_problem(request, row, allocations)
    if budget_problem is not None:
        problems.append(budget_problem)

    family = independent.detect_unsupported_family(request)
    if not independent.objective_supported(request["objective"]):
        family = family or "objective"
    shared_cap = None
    shared_unverified = None
    try:
        shared_cap = independent.parse_shared_cap(
            request.get("question"), request["as_of"]
        )
    except independent.SharedCapUnverified as error:
        shared_unverified = str(error)
        if family is None:
            family = "shared_cap"
    is_fallback = _FALLBACK_MARK in row["rationale"]

    if is_fallback:
        if family is None:
            problems.append(
                "fallback row, but the question matches no unimplemented "
                "family"
            )
        if allocations:
            problems.append("fallback row must fund nothing")
        for column in _JSON_COLUMNS[1:]:
            if cells[column]:
                problems.append("fallback row must keep %s empty" % (column,))
        if _text_dec(row["unallocated_budget_usd"]) != request["budget_usd"]:
            problems.append(
                "fallback row must leave the whole budget unallocated"
            )
        return problems, family

    if family is not None:
        problems.append(
            "the question states an unimplemented %s rule, so the row "
            "should be the D36 fallback" % (family,)
        )
    if shared_unverified is not None:
        problems.append(
            "the shared cap could not be independently established: %s"
            % (shared_unverified,)
        )

    parsed_allocations, allocation_problems = _allocation_list(allocations)
    problems.extend(allocation_problems)
    problems.extend(_eligibility_problems(request, parsed_allocations, access))
    problems.extend(
        _evidence_problems(
            request, cells["evidence_refs_json"] or [], evidence, known_case_ids
        )
    )

    placements = independent.build_placements(access, request)
    expected = independent.allocate_expected(request, placements, shared_cap)
    problems.extend(
        _metric_problems(
            request, placements, cells["decision_metrics_json"] or []
        )
    )
    ranking_problem = _ranking_problem(request, expected, parsed_allocations)
    if ranking_problem is not None:
        problems.append(ranking_problem)
    return problems, family


def _reason(problems, verdict, family) -> str:
    if not problems:
        if verdict == "SKIPPED":
            return (
                "not analyzed: the question's %s rule is not implemented "
                "in this run, and the fallback row (nothing funded, the "
                "whole budget unallocated) is well formed." % (family,)
            )
        return (
            "structure, budget, eligibility, caps, evidence, recomputed "
            "metrics and ranking all check out."
        )
    reason = problems[0]
    if len(problems) > 1:
        reason += " (+%d more problems)" % (len(problems) - 1,)
    return reason


def write_report(path, results, source_names) -> None:
    """The deterministic report: header with totals, one line per case."""
    counts = Counter(verdict for _, verdict, _ in results)
    lines = [
        "# Evaluator report",
        "",
        "Checks %s against %s with an independent re-derivation of every "
        "case from the dataset (FR-31)." % (source_names[0], source_names[1]),
        "",
        "cases: %d" % (len(results),),
        "PASS: %d" % (counts.get("PASS", 0),),
        "FAIL: %d" % (counts.get("FAIL", 0),),
        "SKIPPED: %d" % (counts.get("SKIPPED", 0),),
        "",
    ]
    for case_id, verdict, reason in results:
        lines.append("%s | %s | %s" % (case_id, verdict, reason))
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Independent evaluator for the marketing allocation output"
    )
    parser.add_argument("--requests", required=True, help="request CSV path")
    parser.add_argument("--output", required=True, help="output CSV path")
    parser.add_argument(
        "--out",
        default=None,
        help="report path (default: code/evaluation/evaluation.md)",
    )
    parser.add_argument(
        "--dataset",
        default=None,
        help="dataset directory (default: <repo>/dataset)",
    )
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parents[2]
    dataset = args.dataset or (repo_root / "dataset")
    out_path = (
        Path(args.out)
        if args.out
        else (Path(__file__).resolve().parent / "evaluation.md")
    )

    requests = load_requests(args.requests)
    output_rows, header_ok = load_output(args.output)
    if not header_ok:
        sys.stderr.write("error: %s header does not match the contract\n" % (args.output,))
        return 2

    access = DataAccess(dataset)
    evidence = independent.EvidenceChecker(dataset)
    known_case_ids = {request["case_id"] for request in requests}
    results = []
    try:
        for request in requests:
            case_id = request["case_id"]
            row = output_rows.get(case_id)
            if row is None:
                results.append((case_id, "FAIL", "no output row for this case_id"))
                continue
            try:
                problems, family = evaluate_case(
                    request, row, access, evidence, known_case_ids
                )
            except Exception as failure:  # a checker crash is a FAIL, never a pass
                problems = [
                    "evaluator could not re-derive the case: %s: %s"
                    % (type(failure).__name__, failure)
                ]
                family = None
            if _FALLBACK_MARK in row["rationale"]:
                verdict = "SKIPPED" if not problems else "FAIL"
            else:
                verdict = "PASS" if not problems else "FAIL"
            results.append((case_id, verdict, _reason(problems, verdict, family)))
    finally:
        access.close()
        evidence.close()

    write_report(
        out_path,
        results,
        (Path(args.output).name, Path(args.requests).name),
    )
    counts = Counter(verdict for _, verdict, _ in results)
    extra = sorted(set(output_rows) - known_case_ids)
    print(
        "cases %d PASS %d FAIL %d SKIPPED %d"
        % (
            len(results),
            counts.get("PASS", 0),
            counts.get("FAIL", 0),
            counts.get("SKIPPED", 0),
        )
    )
    if extra:
        print(
            "warning: %d output case_id values are not in the request file: %s"
            % (len(extra), ", ".join(extra[:10]))
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
