"""Evaluator entry point (FR-31): one verdict per scored case_id.

python code/evaluation/main.py --requests dataset/marketing_requests.csv
    --output output.csv --out code/evaluation/evaluation.md

Every case is re-checked independently of the agent's decision modules
(:mod:`evaluation.independent` re-derives the placements, metrics,
ranking, sizing and every allocation family — shared caps (D19),
indivisible blocks and fixed booking options (D11), question-stated
contributions and finance-terms reservations (D10), the ranking wording
and the zero-misroute gate (D28) — from the dataset; only the read-only
``agent.data_access`` retrieval layer is shared).  The checks per case:

- structure and exact budget reconciliation
  (``sum(allocation_usd) + unallocated_budget_usd == budget_usd``);
- every funded (ad, scope) is eligible, within the scope cap, the ad
  cap in effect at ``as_of`` and the shared cap stated in the question
  (D19), and every evidence ID exists with its date at or before
  ``as_of``;
- each primary and secondary metric value is recomputed from the raw
  rows with exact ``Fraction`` arithmetic and must equal the reported
  value and status (mode-aware: projected values for the D11/D10
  modes);
- the funded set follows the family's rule: no unfunded passing
  placement may rank above a funded one while budget or caps remained
  (checked by re-deriving the full expected allocation per mode);
- every ``analyzed`` comparison exists in ``ab_tests`` with a delivery
  in an eligible scope by ``as_of`` (D30), its arms are the raw arm
  ids, and the finding's per-arm numbers (spend, outcomes, cost, rates)
  and the D21 bounds recompute from the raw rows; ``proposed``
  comparisons name an ad of the case and recompute their cost fields
  from the question's stated prices (D22);
- every creative recommendation cites an ad that is funded or eligible
  in the case and a source ID that exists with its date at or before
  ``as_of`` (D1);
- fallback rows ("not analyzed", D36) are reported as SKIPPED, never
  PASS — after verifying that the fallback itself is well formed and
  justified by an unimplemented family.

Where the independent derivation disagrees with the pipeline, the case
FAILs with both readings; the agent is never adjusted from here.

The report is deterministic: no timestamps, no wall-clock values, cases
in request-file order.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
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

_BOUNDS_KEYS = ("best_case_value", "worst_case_value", "max_additional_tolerable")

_AD_ID_RE = re.compile(r"\bad_\d+\b")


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


def _metric_problems(request, expected_metrics, metrics_entries) -> List[str]:
    """Recompute every primary and secondary value from the raw rows.

    ``expected_metrics`` is the mode-aware expectation map of
    :func:`independent.derive_expected`: the primary value/status of a
    D11/D10 mode is the projected decision number, everything else is
    the historical pooled evidence.
    """
    problems: List[str] = []
    objective = request["objective"]
    reported_map = {}
    for entry in metrics_entries:
        scope = entry.get("scope")
        key = (
            entry.get("ad_variant_id"),
            scope.get("scope_id") if isinstance(scope, dict) else None,
        )
        reported_map[key] = entry

    keys = sorted(
        set(expected_metrics) | set(reported_map),
        key=lambda key: (natural_key(key[0] or ""), natural_key(key[1] or "")),
    )
    for key in keys:
        label = _placement_label(key[0], key[1])
        if key not in expected_metrics:
            problems.append(
                "metrics entry for %s has no eligible placement" % (label,)
            )
            continue
        if key not in reported_map:
            problems.append("missing metrics entry for %s" % (label,))
            continue
        expected = expected_metrics[key]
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
        if primary.get("status") != expected["primary_status"]:
            problems.append(
                "primary status for %s is %r, recomputed %r"
                % (
                    label,
                    primary.get("status"),
                    expected["primary_status"],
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
        expected_value = independent.display(expected["primary"])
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
        if secondary.get("status") != expected["secondary_status"]:
            problems.append(
                "secondary status for %s is %r, recomputed %r"
                % (
                    label,
                    secondary.get("status"),
                    expected["secondary_status"],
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
        expected_secondary = independent.display(expected["secondary"])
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
        if secondary.get("meets_limit") != expected["meets_limit"]:
            problems.append(
                "meets_limit for %s is %r, recomputed %r with the exact fraction"
                % (label, secondary.get("meets_limit"), expected["meets_limit"])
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


def _shared_cap_problems(shared_cap, parsed_allocations) -> List[str]:
    """The combined spend of the shared-cap ads stays under the cap (D19)."""
    ads = frozenset(shared_cap["ads"])
    combined = sum(
        (amount for ad_id, _, amount in parsed_allocations if ad_id in ads),
        Decimal(0),
    )
    if combined > shared_cap["amount"]:
        return [
            "the combined $%s allocation of %s is over the $%s shared cap "
            "in effect on %s"
            % (
                _money_text(combined),
                " and ".join(shared_cap["ads"]),
                _money_text(shared_cap["amount"]),
                shared_cap["effective_on"],
            )
        ]
    return []


# ----------------------------------------------------------------------
# comparisons_json: analyzed entries recompute from the raw ab_tests
# rows (arms, spend, outcomes, rates); proposed entries recompute their
# cost fields (D22); D21 bounds recompute from the question's counts


def _arm_fragments(request, access, delivery_index, rows) -> List[str]:
    """The per-arm number fragments the finding must carry, recomputed."""
    as_of = request["as_of"]
    deliveries = sorted(
        (delivery_index[row["delivery_id"]] for row in rows),
        key=lambda delivery: natural_key(delivery["delivery_id"]),
    )
    spend = sum((delivery["spend_usd"] for delivery in deliveries), Decimal(0))
    outcome = independent._pool_outcome(
        [
            independent.pick_outcome(
                access.outcome_reports(delivery["delivery_id"], as_of),
                request["success_event"],
            )
            for delivery in deliveries
        ]
    )
    secondary = independent._pool_secondary(
        [
            independent.pick_secondary(
                access.secondary_reports(delivery["delivery_id"], as_of),
                request["secondary_metric"],
            )
            for delivery in deliveries
        ]
    )
    cost = independent.cost_per_outcome(spend, outcome["value"])
    meets = independent.meets_limit(
        secondary["value"],
        request["secondary_operator"],
        request["secondary_limit_pct"],
    )
    # the raw pooled spend, not display-rounded (the finding quotes it
    # as stored: $369.9, not $369.90)
    fragments = ["spent $%s" % _money_text(spend)]
    if outcome["value"] is not None:
        fragments.append(
            "produced %s %s at $%s each"
            % (
                outcome["value"],
                request["success_event"],
                _money_text(independent.display(cost)),
            )
        )
    else:
        fragments.append(
            "has no settled %s count" % (request["success_event"],)
        )
    if secondary["status"] == "confirmed":
        numerator = sum(
            pick["row"]["numerator"]
            for pick in secondary["rows"]
            if pick["row"] is not None and pick["row"]["numerator"] is not None
        )
        denominator = sum(
            pick["row"]["denominator"]
            for pick in secondary["rows"]
            if pick["row"] is not None and pick["row"]["denominator"] is not None
        )
        fragments.append(
            "%s %s/%s = %s%% %s the %s%% limit"
            % (
                request["secondary_metric"],
                numerator,
                denominator,
                _money_text(independent.display(secondary["value"])),
                "within" if meets else "misses",
                _money_text(
                    independent.display(request["secondary_limit_pct"])
                ),
            )
        )
    elif secondary["status"] == "pending":
        fragments.append(
            "%s result pending" % (request["secondary_metric"],)
        )
    else:
        fragments.append(
            "no usable %s result" % (request["secondary_metric"],)
        )
    return fragments


def _comparison_problems(
    request,
    entries,
    access,
    evidence,
    known_case_ids,
    placements,
    parsed_allocations,
) -> List[str]:
    """Every comparison entry re-derives from the raw rows (D25/D30)."""
    problems: List[str] = []
    as_of = request["as_of"]
    placement_ads = {placement["ad_id"] for placement in placements}
    analyzed = [
        entry for entry in entries if entry.get("status") == "analyzed"
    ]
    proposed = [
        entry for entry in entries if entry.get("status") == "proposed"
    ]
    for entry in entries:
        if entry.get("status") not in ("analyzed", "proposed"):
            problems.append(
                "comparison entry with status %r is neither analyzed nor "
                "proposed" % (entry.get("status"),)
            )

    # the comparisons that affect the decision (D30): a delivery in an
    # eligible scope with reported_on <= as_of
    delivery_index = {}
    for placement in placements:
        for delivery in placement["deliveries"]:
            delivery_index[delivery["delivery_id"]] = delivery
    rows_by_comparison: Dict[str, List[Dict[str, Any]]] = {}
    for delivery_id in sorted(delivery_index, key=natural_key):
        for row in access.ab_test_rows(delivery_id, as_of):
            rows_by_comparison.setdefault(row["comparison_id"], []).append(row)

    reported_ids = set()
    for entry in analyzed:
        comparison_id = entry.get("comparison_id")
        reported_ids.add(comparison_id)
        if not isinstance(comparison_id, str):
            problems.append(
                "analyzed comparison_id %r is not a string" % (comparison_id,)
            )
            continue
        problem = evidence.check(comparison_id, as_of, known_case_ids)
        if problem is not None:
            problems.append(problem)
        if comparison_id not in rows_by_comparison:
            problems.append(
                "analyzed comparison %s has no delivery in an eligible "
                "scope of the case by as_of %s (D30)" % (comparison_id, as_of)
            )
            continue
        rows = rows_by_comparison[comparison_id]
        arms_expected = sorted({row["arm_id"] for row in rows})
        if entry.get("arms") != arms_expected:
            problems.append(
                "comparison %s arms are %r, recomputed %r from the raw "
                "ab_tests rows" % (comparison_id, entry.get("arms"), arms_expected)
            )
        finding = entry.get("finding")
        if not isinstance(finding, str) or not finding:
            problems.append(
                "comparison %s carries no finding" % (comparison_id,)
            )
            continue
        for arm_id in arms_expected:
            arm_rows = [row for row in rows if row["arm_id"] == arm_id]
            for fragment in _arm_fragments(
                request, access, delivery_index, arm_rows
            ):
                if fragment not in finding:
                    problems.append(
                        "comparison %s: the finding's numbers for %s "
                        "disagree with the raw rows (expected %r)"
                        % (comparison_id, arm_id, fragment)
                    )
    for comparison_id in sorted(set(rows_by_comparison) - reported_ids, key=natural_key):
        problems.append(
            "recorded comparison %s affects the decision (a delivery in "
            "an eligible scope by as_of) but has no analyzed entry"
            % (comparison_id,)
        )

    for entry in proposed:
        if entry.get("comparison_id") is not None:
            problems.append(
                "proposed comparison carries comparison_id %r, which must "
                "be null" % (entry.get("comparison_id"),)
            )
        for arm in entry.get("arms") or []:
            if not isinstance(arm, str):
                continue
            for ad_id in sorted(set(_AD_ID_RE.findall(arm))):
                problem = evidence.check(ad_id, as_of, known_case_ids)
                if problem is not None:
                    problems.append(problem)
                elif ad_id not in placement_ads:
                    problems.append(
                        "proposed comparison builds on ad %s, which is not "
                        "an eligible ad of the case" % (ad_id,)
                    )
        prices = independent.parse_test_prices(request.get("question") or "")
        has_cost_fields = any(
            key in entry
            for key in (
                "estimated_cost_usd",
                "available_for_test_usd",
                "fits_budget",
            )
        )
        if has_cost_fields:
            if prices is None:
                problems.append(
                    "proposed comparison carries cost fields although the "
                    "per-arm prices cannot be established from the question"
                )
            else:
                estimated = prices["per_arm"] * 2 + prices["fee"]
                allocated = sum(
                    (amount for _, _, amount in parsed_allocations), Decimal(0)
                )
                available = request["budget_usd"] - allocated
                if _json_dec(entry.get("estimated_cost_usd")) != estimated:
                    problems.append(
                        "estimated_cost_usd is %s, recomputed $%s from the "
                        "stated prices"
                        % (
                            _money_text(_json_dec(entry.get("estimated_cost_usd"))),
                            _money_text(estimated),
                        )
                    )
                if _json_dec(entry.get("available_for_test_usd")) != available:
                    problems.append(
                        "available_for_test_usd is %s, recomputed $%s"
                        % (
                            _money_text(
                                _json_dec(entry.get("available_for_test_usd"))
                            ),
                            _money_text(available),
                        )
                    )
                if entry.get("fits_budget") != (estimated <= available):
                    problems.append(
                        "fits_budget is %r, recomputed %r"
                        % (
                            entry.get("fits_budget"),
                            estimated <= available,
                        )
                    )
        elif prices is not None:
            problems.append(
                "the question states per-arm test prices but the proposed "
                "comparison omits the cost fields"
            )
        if "fits_deadline" in entry:
            problems.append(
                "proposed comparison carries fits_deadline although the "
                "question states no date for the test result (D22)"
            )
    return problems


def _bounds_problems(request, metrics_entries) -> List[str]:
    """The D21 bounds fields recompute from the question's counts."""
    problems: List[str] = []
    bounds = independent.parse_bounds(
        request.get("question") or "", request["secondary_limit_pct"]
    )
    carrying = [
        entry
        for entry in metrics_entries
        if any(key in entry for key in _BOUNDS_KEYS)
    ]
    if bounds is None:
        if carrying:
            problems.append(
                "metrics entries carry D21 bounds fields but the "
                "question's bounds cannot be independently re-derived"
            )
        return problems
    if not carrying:
        problems.append(
            "the question asks for best/worst-case bounds but no metrics "
            "entry carries them"
        )
        return problems
    for entry in carrying:
        scope = entry.get("scope")
        label = _placement_label(
            entry.get("ad_variant_id"),
            scope.get("scope_id") if isinstance(scope, dict) else None,
        )
        secondary = entry.get("secondary")
        if not isinstance(secondary, dict) or secondary.get("status") != "pending":
            # D39: the bounds ride the entry whose audit is pending
            problems.append(
                "the bounds fields ride %s, whose secondary is not the "
                "pending audit" % (label,)
            )
        for key, expected in (
            ("best_case_value", bounds["best"]),
            ("worst_case_value", bounds["worst"]),
        ):
            try:
                reported = _json_dec(entry.get(key))
            except TypeError:
                reported = None
            expected_display = independent.display(expected)
            if reported != expected_display or (
                reported is None) != (expected_display is None):
                problems.append(
                    "%s for %s is %s, recomputed %s from the question's "
                    "counts" % (key, label, _money_text(reported), _money_text(expected_display))
                )
        try:
            reported_tolerable = _json_dec(entry.get("max_additional_tolerable"))
        except TypeError:
            reported_tolerable = None
        if reported_tolerable != bounds["tolerable"]:
            problems.append(
                "max_additional_tolerable for %s is %s, recomputed %s"
                % (
                    label,
                    _money_text(reported_tolerable),
                    bounds["tolerable"],
                )
            )
    return problems


# ----------------------------------------------------------------------
# creative_recommendations_json: cited ads and source IDs


def _creative_problems(
    request, entries, placements, evidence, known_case_ids
) -> List[str]:
    """Every creative item cites a funded or eligible ad of the case
    and a source ID that exists with its date at or before as_of."""
    problems: List[str] = []
    if len(entries) > 1:
        problems.append(
            "%d creative recommendations, at most one per case"
            % (len(entries),)
        )
    placement_ads = {placement["ad_id"] for placement in placements}
    for entry in entries:
        ad_id = entry.get("ad_variant_id")
        if ad_id is not None and ad_id not in placement_ads:
            problems.append(
                "creative recommendation names ad %s, which is neither "
                "funded nor an eligible ad of the case" % (ad_id,)
            )
        source_id = entry.get("source_id")
        if source_id is not None:
            problem = evidence.check(source_id, request["as_of"], known_case_ids)
            if problem is not None:
                problems.append(problem)
    return problems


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
        return problems, None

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

    try:
        parsed = independent.parse_request(request)
        placements = independent.build_placements(
            access, request, zero_misroutes=parsed["zero_misroutes"]
        )
        expected = independent.derive_expected(
            request, placements, parsed, shared_cap
        )
    except independent.IndependentUnverified as error:
        problems.append(
            "the evaluator could not independently establish the "
            "question's numbers: %s" % (error,)
        )
        return problems, family

    problems.extend(
        _metric_problems(
            request, expected["metrics"], cells["decision_metrics_json"] or []
        )
    )
    if shared_cap is not None:
        problems.extend(_shared_cap_problems(shared_cap, parsed_allocations))
    ranking_problem = _ranking_problem(request, expected, parsed_allocations)
    if ranking_problem is not None:
        problems.append(ranking_problem)
    problems.extend(
        _comparison_problems(
            request,
            cells["comparisons_json"] or [],
            access,
            evidence,
            known_case_ids,
            placements,
            parsed_allocations,
        )
    )
    problems.extend(
        _bounds_problems(request, cells["decision_metrics_json"] or [])
    )
    problems.extend(
        _creative_problems(
            request,
            cells["creative_recommendations_json"] or [],
            placements,
            evidence,
            known_case_ids,
        )
    )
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
            "metrics, ranking, comparisons and creative all check out."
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
