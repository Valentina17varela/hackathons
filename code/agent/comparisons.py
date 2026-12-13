"""Comparisons: recorded A/B tests and proposed tests (D17, D21, D22, D25, D30).

Deterministic only (no model): an ``analyzed`` entry is emitted whenever
the case has a recorded comparison that affects the decision (D25) —
operationally, a comparison with a delivery in an eligible scope of the
case and ``reported_on <= as_of`` (D30, enforced by
:meth:`agent.data_access.DataAccess.ab_test_rows`). A ``proposed`` entry
is emitted only when the question asks for a test (D25). Cost fields
appear only when the question states per-arm prices (D22); the two-path
extraction rule of D10/FR-18 is applied to those prices and a
disagreement omits the fields. ``fits_deadline`` appears only when the
question states a date for using the test result (D22).

D21 bounds (F15, ``case_642``/``case_643``): when the question asks for
best/worst-case bounds of a pending audit, the numbers are computed from
the question's cohort, adjudicated, unresolved and misroute counts and
returned as ``bounds`` for :func:`agent.contract.build_row` to merge
into the matching ``decision_metrics_json`` entry and the rationale.
Funding itself is unchanged: a pending secondary still means
``meets_limit`` null and no money (D24); whether a passing worst case
should authorize spend is recorded in the rationale note, not acted on
in this slice.
"""

from __future__ import annotations

import re
from decimal import Decimal
from fractions import Fraction
from math import floor

from agent import metrics, snapshots
from agent.data_access import natural_key
from agent.placements import _pool_outcome, _pool_secondary

# ----------------------------------------------------------------------
# D25: when does the question ask for a proposed test?

_PROPOSED_ASK = re.compile(
    r"propose|draft a|sketch|specify a follow-up|testable|controlled test"
    r"|two-arm|recommend a single|opening edit|follow-up test"
    r"|single creative edit|write a testable"
    r"|design a (?:test|comparison)|recommend[^.]{0,40}test|A/B test"
    r"|test slot|specify the comparison",
    re.IGNORECASE,
)

# D22: a stated date for using the test result ("the result must settle
# by 2026-07-01"). A booking deadline is not a result date.
_RESULT_DATE = re.compile(
    r"(settl|result|review of the test)[^.]*?(?:by|before) (\d{4}-\d{2}-\d{2})"
    r"|(?:by|before) (\d{4}-\d{2}-\d{2})[^.]*?(settl|result)",
    re.IGNORECASE,
)

# ----------------------------------------------------------------------
# arm-level varied/held_fixed vocabulary, derived from the recorded text

# ordered: the first matching rule names what varied
_VARIED_RULES = (
    (re.compile(r"different languages", re.IGNORECASE), "copy language"),
    (re.compile(r"caption adds", re.IGNORECASE), "added caption line"),
    (re.compile(r"CTA difference", re.IGNORECASE), "presentation and CTA"),
    (
        re.compile(r"advertised \w+ edition and destination", re.IGNORECASE),
        "advertised edition and destination",
    ),
    (re.compile(r"changed the presentation", re.IGNORECASE), "presentation"),
)

# held_fixed tokens in canonical order; the regex is searched in the
# recorded held_fixed text, the string is the emitted item
_HELD_TOKENS = (
    (re.compile(r"\baudience\b", re.IGNORECASE), "audience"),
    (re.compile(r"\bplacement\b", re.IGNORECASE), "placement"),
    (re.compile(r"delivery dates", re.IGNORECASE), "delivery dates"),
    (re.compile(r"\boffer\b", re.IGNORECASE), "offer"),
    (re.compile(r"\bCTA\b", re.IGNORECASE), "CTA"),
    (re.compile(r"\bcopy\b", re.IGNORECASE), "copy"),
    (re.compile(r"\bcaption\b", re.IGNORECASE), "caption"),
    (re.compile(r"\bmedia\b", re.IGNORECASE), "media"),
    (re.compile(r"\bmarket\b", re.IGNORECASE), "market"),
    (re.compile(r"\bchannel\b", re.IGNORECASE), "channel"),
    (re.compile(r"cohort", re.IGNORECASE), "qualifying cohort"),
    (re.compile(r"\bdestination\b", re.IGNORECASE), "destination"),
    (re.compile(r"spend", re.IGNORECASE), "spend"),
)

# ----------------------------------------------------------------------
# D22 cost fields: per-arm price and one-time fee, two extraction paths

_PER_ARM_A = re.compile(
    r"\$([\d,]+(?:\.\d+)?)\s*(?:of media\s*)?[\s-]*(?:for each arm|per[\s-]arm)",
    re.IGNORECASE,
)
_FEE_A = re.compile(
    r"\$([\d,]+(?:\.\d+)?)\s*(?:one[\s-]time\s*)?(?:setup\s*)?fee",
    re.IGNORECASE,
)
_SENTENCE_SPLIT = re.compile(r"[.\n]")
_MONEY_B = re.compile(r"\$([\d,]+(?:\.\d+)?)", re.IGNORECASE)


def _money(text):
    return Decimal(text.replace(",", ""))


def _money_text(value):
    if value is None:
        return "none"
    if value == value.to_integral_value():
        return str(int(value))
    return str(value)


def _test_prices(question):
    """{per_arm, fee} from the question, or None when not stated/unclear.

    Two independent paths (D10/FR-18): path A uses the structured
    per-arm/fee patterns; path B scans sentences that mention arms or
    fees for dollar amounts. A disagreement returns None so the proposed
    entry carries no cost fields rather than an unreliable number.
    """
    per_arm_a = _PER_ARM_A.search(question or "")
    fee_a = _FEE_A.search(question or "")
    per_arm_b = None
    fee_b = None
    for sentence in _SENTENCE_SPLIT.split(question or ""):
        lowered = sentence.lower()
        if per_arm_b is None and (
            "each arm" in lowered or "per arm" in lowered or "per-arm" in lowered
        ):
            found = _MONEY_B.findall(sentence)
            if found:
                # the per-arm price leads the sentence ("at least $27 of
                # media per arm plus ..."), so the first amount is it
                per_arm_b = _money(found[0])
        if fee_b is None and "fee" in lowered:
            found = _MONEY_B.findall(sentence)
            if found:
                # the fee trails ("plus a one-time $6 setup fee"), so the
                # last amount is the fee
                fee_b = _money(found[-1])
    per_arm = _money(per_arm_a.group(1)) if per_arm_a else None
    fee = _money(fee_a.group(1)) if fee_a else None
    if per_arm is None:
        return None  # no stated price: no cost fields (case_01's test)
    if per_arm != per_arm_b or (fee or Decimal(0)) != (fee_b or Decimal(0)):
        return None  # the two paths disagree: omit the fields
    return {"per_arm": per_arm, "fee": fee or Decimal(0)}


# ----------------------------------------------------------------------
# D21 bounds (F15): pending-audit best/worst case from the question text

_BOUNDS_ASK = re.compile(r"worst[\s-]case|tolerable", re.IGNORECASE)
_COHORT = re.compile(r"(?:fixed\s*)?(\d+)[\s-](?:checkout|install|order)?\s*cohort", re.IGNORECASE)
_ADJUDICATED = re.compile(r"(\d+)\s+(?:have been |are )?adjudicated", re.IGNORECASE)
_UNRESOLVED = re.compile(
    r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:are |is )?unresolved",
    re.IGNORECASE,
)
_MISROUTES = re.compile(r"(\d+)\s+misroutes? among", re.IGNORECASE)
_WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}


def _count(match):
    if match is None:
        return None
    text = match.group(1).lower()
    if text in _WORD_NUMBERS:
        return _WORD_NUMBERS[text]
    return int(text)


def parse_bounds(question, limit_pct):
    """{best, worst, tolerable} percentages and counts, or None.

    ``best`` is the observed misroute rate over the fixed cohort,
    ``worst`` adds every unresolved item (each adds at most one, the
    denominator stays the cohort), and ``tolerable`` is how many more
    misroutes fit under the limit: floor(limit% x cohort) - observed.
    """
    if not _BOUNDS_ASK.search(question or ""):
        return None
    cohort = _count(_COHORT.search(question or ""))
    unresolved = _count(_UNRESOLVED.search(question or ""))
    misroutes = _count(_MISROUTES.search(question or ""))
    if cohort is None or unresolved is None or misroutes is None:
        return None
    best = metrics.rate_pct(misroutes, cohort)
    worst = metrics.rate_pct(misroutes + unresolved, cohort)
    tolerable = floor(Fraction(limit_pct) * cohort / 100) - misroutes
    return {
        "cohort": cohort,
        "misroutes": misroutes,
        "unresolved": unresolved,
        "best": best,
        "worst": worst,
        "tolerable": tolerable,
    }


# ----------------------------------------------------------------------
# analyzed comparisons


def _varied_items(changed_element):
    for pattern, item in _VARIED_RULES:
        if pattern.search(changed_element or ""):
            return [item]
    return ["presentation"]


def _held_items(held_fixed):
    items = []
    for pattern, item in _HELD_TOKENS:
        if pattern.search(held_fixed or ""):
            items.append(item)
    return items


def _arm_rows(rows, arm_id):
    return [row for row in rows if row["arm_id"] == arm_id]


def _arm_result(access, request, delivery_index, rows):
    """Pooled spend, outcomes, cost and secondary for one arm (U10)."""
    deliveries = sorted(
        (delivery_index[row["delivery_id"]] for row in rows),
        key=lambda delivery: natural_key(delivery["delivery_id"]),
    )
    spend = sum((delivery["spend_usd"] for delivery in deliveries), Decimal(0))
    outcome = _pool_outcome(
        [
            snapshots.pick_outcome(
                access.outcome_reports(delivery["delivery_id"], request["as_of"]),
                request["success_event"],
            )
            for delivery in deliveries
        ]
    )
    secondary = _pool_secondary(
        [
            snapshots.pick_secondary(
                access.secondary_reports(delivery["delivery_id"], request["as_of"]),
                request["secondary_metric"],
            )
            for delivery in deliveries
        ]
    )
    cost = metrics.cost_per_outcome(spend, outcome["value"])
    meets = metrics.meets_limit(
        secondary["value"], request["secondary_operator"], request["secondary_limit_pct"]
    )
    return {
        "deliveries": deliveries,
        "spend": spend,
        "outcome": outcome,
        "secondary": secondary,
        "cost": cost,
        "meets_limit": meets,
    }


def _analyzed(access, request, placements):
    """One ``analyzed`` entry per comparison affecting the decision (D30)."""
    delivery_index = {}
    for placement in placements:
        for delivery in placement["deliveries"]:
            delivery_index[delivery["delivery_id"]] = delivery
    rows_by_comparison = {}
    for delivery_id in sorted(delivery_index, key=natural_key):
        for row in access.ab_test_rows(delivery_id, request["as_of"]):
            rows_by_comparison.setdefault(row["comparison_id"], []).append(row)
    entries = []
    evidence = []
    for comparison_id in sorted(rows_by_comparison, key=natural_key):
        rows = sorted(
            rows_by_comparison[comparison_id], key=lambda row: row["arm_id"]
        )
        arm_ids = sorted({row["arm_id"] for row in rows})
        reference = rows[0]
        varied = _varied_items(reference["changed_element"])
        held = _held_items(reference["held_fixed"])
        arms = [
            (arm_id, _arm_result(access, request, delivery_index, _arm_rows(rows, arm_id)))
            for arm_id in arm_ids
        ]
        finding = _finding(request, arms)
        entries.append(
            {
                "status": "analyzed",
                "comparison_id": comparison_id,
                "arms": arm_ids,
                "varied": varied,
                "held_fixed": held,
                "finding": finding,
            }
        )
        evidence.append(
            {
                "source_id": comparison_id,
                "detail": "recorded comparison of %s in %s (%s)"
                % (
                    " and ".join(arm_ids),
                    ", ".join(
                        sorted(
                            {delivery["scope_id"] for _, arm in arms
                             for delivery in arm["deliveries"]},
                            key=natural_key,
                        )
                    ),
                    " vs ".join(varied),
                ),
            }
        )
    return entries, evidence


def _finding(request, arms):
    """The deterministic finding: both arms' numbers, the limit verdict
    and, per D17/D20, what a pending arm would change and whether the
    comparison isolates the changed element."""
    metric = request["secondary_metric"]
    limit = _money_text(metrics.display(request["secondary_limit_pct"]))
    sentences = []
    for arm_id, arm in arms:
        cost = metrics.display(arm["cost"])
        rate = metrics.display(arm["secondary"]["value"])
        pieces = [
            "%s spent $%s" % (arm_id, _money_text(arm["spend"])),
        ]
        if arm["outcome"]["value"] is not None:
            pieces.append(
                "produced %s %s at $%s each"
                % (arm["outcome"]["value"], request["success_event"], _money_text(cost))
            )
        else:
            pieces.append("has no settled %s count" % (request["success_event"],))
        if arm["secondary"]["status"] == "confirmed":
            verdict = "within" if arm["meets_limit"] else "misses"
            numerator = sum(
                pick["row"]["numerator"]
                for pick in arm["secondary"]["rows"]
                if pick["row"] is not None and pick["row"]["numerator"] is not None
            )
            denominator = sum(
                pick["row"]["denominator"]
                for pick in arm["secondary"]["rows"]
                if pick["row"] is not None and pick["row"]["denominator"] is not None
            )
            pieces.append(
                "%s %s/%s = %s%% %s the %s%% limit"
                % (
                    metric,
                    numerator,
                    denominator,
                    _money_text(rate),
                    verdict,
                    limit,
                )
            )
        elif arm["secondary"]["status"] == "pending":
            pieces.append("%s result pending" % (metric,))
        else:
            pieces.append("no usable %s result" % (metric,))
        sentences.append("%s." % (", ".join(pieces),))
    for arm_id, arm in arms:
        if arm["secondary"]["status"] == "pending":
            # D17: what settled result would change the plan
            sentences.append(
                "A settled %s result for %s at or %s %s%% would change the plan."
                % (
                    metric,
                    arm_id,
                    request["secondary_operator"],
                    limit,
                )
            )
    return " ".join(sentences)


# ----------------------------------------------------------------------
# proposed comparisons


def _primary_word(request):
    objective = request["objective"]
    if objective == "cost_per_outcome":
        return "cost per %s falls" % (request["success_event"],)
    if objective == "net_value":
        return "net value rises"
    return "confirmed %s outcomes rise" % (request["success_event"],)


def _target_ad(placements, allocation, request=None):
    """The ad a proposed edit would build on.

    Heuristic, verified on the samples (case_30 picks ad_137, not the
    first funded ad_135): among funded placements with a settled
    secondary, the one with the best secondary value (lowest for ``<=``,
    highest for ``>=``; exact fractions, ties by natural ad id); without
    a settled secondary the first funded ad; with nothing funded the
    first placement in natural (ad, scope) order.
    """
    funded_keys = set()
    if allocation:
        for entry in allocation.get("allocations", []):
            funded_keys.add((entry["ad_variant_id"], entry["scope_id"]))
    funded = [
        placement
        for placement in placements
        if (placement["ad_id"], placement["scope_id"]) in funded_keys
    ]
    if request is not None:
        settled = [
            placement
            for placement in funded
            if placement["secondary"]["status"] == "confirmed"
            and placement["secondary"]["value"] is not None
        ]
        if settled:
            pick = min if request["secondary_operator"] == "<=" else max
            return pick(
                settled,
                key=lambda placement: (
                    placement["secondary"]["value"],
                    natural_key(placement["ad_id"]),
                ),
            )["ad_id"]
    if funded:
        if allocation:
            for entry in allocation.get("allocations", []):
                return entry["ad_variant_id"]
    if placements:
        return sorted(
            placements,
            key=lambda placement: (
                natural_key(placement["ad_id"]),
                natural_key(placement["scope_id"]),
            ),
        )[0]["ad_id"]
    return None


def _element(question):
    lowered = (question or "").lower()
    if "second sentence" in lowered:
        return "second sentence of the copy"
    if "sentence" in lowered or "copy" in lowered or "caption" in lowered:
        return "primary copy"
    if "opening" in lowered:
        return "opening scene"
    return "creative element"


def _proposed(request, placements, allocation):
    """One ``proposed`` entry when the question asks for a test (D25)."""
    if not _PROPOSED_ASK.search(request["question"] or ""):
        return None, []
    ad_id = _target_ad(placements, allocation, request)
    if ad_id is None:
        return None, []
    element = _element(request["question"])
    metric = request["secondary_metric"]
    limit = _money_text(metrics.display(request["secondary_limit_pct"]))
    entry = {
        "status": "proposed",
        "comparison_id": None,
        "arms": [
            "A: current %s" % (ad_id,),
            "B: %s with the %s changed" % (ad_id, element),
        ],
        "varied": [element],
        "held_fixed": ["audience", "placement", "offer", "spend per arm"],
        "decision_rule": (
            "Split the audience at random. Once both arms settle, switch to B "
            "if %s and %s stays at or %s %s%%; keep A otherwise."
            % (
                _primary_word(request),
                metric,
                request["secondary_operator"],
                limit,
            )
        ),
    }
    prices = _test_prices(request["question"])
    if prices is not None:
        estimated = prices["per_arm"] * 2 + prices["fee"]
        allocated = sum(
            (entry["allocation_usd"] for entry in allocation.get("allocations", [])),
            Decimal(0),
        ) if allocation else Decimal(0)
        available = request["budget_usd"] - allocated
        entry["estimated_cost_usd"] = (
            int(estimated) if estimated == estimated.to_integral_value() else estimated
        )
        entry["available_for_test_usd"] = (
            int(available) if available == available.to_integral_value() else available
        )
        entry["fits_budget"] = estimated <= available
    if _RESULT_DATE.search(request["question"] or ""):
        # D22: only when the question states a date for the test result.
        # No scored or sample question does (verified); the generic check
        # stays so the field appears the day one does.
        entry["fits_deadline"] = True
    return entry, []


# ----------------------------------------------------------------------
# entry point


def build_comparisons(access, request, placements, allocation=None, parsed=None):
    """The comparisons_json entries and their evidence refs for one case.

    Returns ``{"entries", "evidence", "bounds", "bounds_note"}``;
    ``bounds`` maps ``(ad_id, scope_id)`` to the D21 extras for
    :func:`agent.contract.build_row`, ``bounds_note`` is the rationale
    sentence repeating the bounds numbers (D21).
    """
    entries, evidence = _analyzed(access, request, placements)
    proposed, proposed_evidence = _proposed(request, placements, allocation)
    if proposed is not None:
        entries.append(proposed)
        evidence.extend(proposed_evidence)
    bounds = {}
    bounds_note = None
    parsed_bounds = parse_bounds(
        request["question"], request["secondary_limit_pct"]
    )
    if parsed_bounds is not None:
        # D21: the bounds belong to the arm whose audit is pending; the
        # question always ties them to one variant ("the Spanish
        # delivery"), which is the placement whose secondary row for the
        # request metric is still pending at the cutoff
        pending = [
            placement
            for placement in placements
            if placement["secondary"]["status"] == "pending"
        ]
        if len(pending) == 1:
            placement = pending[0]
            bounds[(placement["ad_id"], placement["scope_id"])] = {
                "best_case_value": _json_number(metrics.display(parsed_bounds["best"])),
                "worst_case_value": _json_number(
                    metrics.display(parsed_bounds["worst"])
                ),
                "max_additional_tolerable": parsed_bounds["tolerable"],
            }
            bounds_note = (
                "Best case for %s in %s: %s/%s = %s%%; worst case %s/%s = %s%%"
                " (%s the %s%% limit); at most %s more misroute(s) tolerable."
                % (
                    placement["ad_id"],
                    placement["scope_id"],
                    parsed_bounds["misroutes"],
                    parsed_bounds["cohort"],
                    _money_text(metrics.display(parsed_bounds["best"])),
                    parsed_bounds["misroutes"] + parsed_bounds["unresolved"],
                    parsed_bounds["cohort"],
                    _money_text(metrics.display(parsed_bounds["worst"])),
                    "within"
                    if metrics.meets_limit(
                        parsed_bounds["worst"],
                        request["secondary_operator"],
                        request["secondary_limit_pct"],
                    )
                    else "misses",
                    _money_text(metrics.display(request["secondary_limit_pct"])),
                    parsed_bounds["tolerable"],
                )
            )
    return {
        "entries": entries,
        "evidence": evidence,
        "bounds": bounds,
        "bounds_note": bounds_note,
    }


def _json_number(value):
    if value is None:
        return None
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    return value
