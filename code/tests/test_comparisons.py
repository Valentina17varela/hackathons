"""Comparisons (D17, D21, D22, D25, D30) and creative (D18, D25) tests.

Table-driven from the samples (case_01, 30, 32, 33, 34, 636, 637 — the
only sample rows with non-empty comparisons/creative) and from scored
cases the data guide hand-derives (case_85 D17, case_642/643 D21, the
14 F11 priced tests).
"""

from __future__ import annotations

import csv
import json
from decimal import Decimal
from pathlib import Path

import pytest

from agent.comparisons import (
    _test_prices,
    build_comparisons,
    parse_bounds,
)
from agent.data_access import DataAccess
from agent.placements import build_placements
from agent.question_parse import parse as parse_question
from agent.allocate import allocate
from main import process_request

REPO = Path(__file__).resolve().parents[2]


def _requests(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _request(case_id, filename="sample_marketing_requests.csv"):
    for row in _requests(REPO / "dataset" / filename):
        if row["case_id"] == case_id:
            for column in ("budget_usd", "secondary_limit_pct"):
                row[column] = Decimal(row[column])
            return row
    raise AssertionError("case %s not found" % case_id)


def _pipeline(access, request):
    parsed = parse_question(request)
    placements = build_placements(access, request, parsed)
    allocation = allocate(placements, request, parsed)
    return build_comparisons(access, request, placements, allocation, parsed)


def _entries(result, status):
    return [entry for entry in result["entries"] if entry["status"] == status]


@pytest.fixture()
def access():
    handle = DataAccess(REPO / "dataset")
    try:
        yield handle
    finally:
        handle.close()


# ----------------------------------------------------------------------
# D25/D30: analyzed comparisons


def test_analyzed_emitted_when_comparison_affects_decision(access):
    result = _pipeline(access, _request("case_01"))
    analyzed = _entries(result, "analyzed")
    assert [entry["comparison_id"] for entry in analyzed] == ["ab-test_01"]
    entry = analyzed[0]
    assert entry["arms"] == ["arm_01", "arm_02"]
    # the recorded held_fixed vocabulary, derived deterministically
    assert set(entry["held_fixed"]) >= {
        "copy", "CTA", "offer", "audience", "placement", "spend",
    }
    # both arms' numbers, computed from the reports (U10 pooling)
    assert "arm_01 spent $72" in entry["finding"]
    assert "3/25 = 12% misses the 10% limit" in entry["finding"]
    assert "arm_02 spent $72" in entry["finding"]
    assert "1/25 = 4% within the 10% limit" in entry["finding"]
    # evidence: one ref per comparison, real id
    assert {ref["source_id"] for ref in result["evidence"]} >= {"ab-test_01"}


def test_no_analyzed_when_no_comparison_in_eligible_scopes(access):
    # case_02's scopes carry no ab_tests rows
    result = _pipeline(access, _request("case_02"))
    assert _entries(result, "analyzed") == []


def test_pending_arm_reported_with_change_condition(access):
    # case_85 (D17/FR-22): the edit arm's secondary is pending at as_of
    request = _request("case_85", "marketing_requests.csv")
    result = _pipeline(access, request)
    analyzed = _entries(result, "analyzed")
    assert analyzed, "case_85 has a recorded comparison"
    finding = analyzed[0]["finding"]
    assert "pending" in finding
    assert "would change the plan" in finding


# ----------------------------------------------------------------------
# D25/D22: proposed comparisons


def test_proposed_only_when_the_question_asks(access):
    result_ask = _pipeline(access, _request("case_01"))
    assert _entries(result_ask, "proposed"), "case_01 asks for a test"
    result_plain = _pipeline(access, _request("case_02"))
    assert _entries(result_plain, "proposed") == []


def test_proposed_cost_fields_two_prices(access):
    # case_636 (FR-23): 2 x $25 against the $60 balance, fits
    result = _pipeline(access, _request("case_636"))
    proposed = _entries(result, "proposed")[0]
    assert proposed["estimated_cost_usd"] == 50
    assert proposed["available_for_test_usd"] == 60
    assert proposed["fits_budget"] is True
    assert "fits_deadline" not in proposed  # D22: no stated result date
    # case_637: the same test against a $30 balance, does not fit
    result = _pipeline(access, _request("case_637"))
    proposed = _entries(result, "proposed")[0]
    assert proposed["estimated_cost_usd"] == 50
    assert proposed["available_for_test_usd"] == 30
    assert proposed["fits_budget"] is False


def test_proposed_cost_fields_fee(access):
    # case_121 (FR-23): 2 x $27 + $6 fee = $60 against the balance
    request = _request("case_121", "marketing_requests.csv")
    result = _pipeline(access, request)
    proposed = _entries(result, "proposed")[0]
    assert proposed["estimated_cost_usd"] == 60
    assert proposed["available_for_test_usd"] >= 0
    assert proposed["fits_budget"] == (
        proposed["estimated_cost_usd"] <= proposed["available_for_test_usd"]
    )
    assert "fits_deadline" not in proposed  # no stated result date (D22)


def test_price_paths_disagree_omits_cost_fields():
    # path A reads the structured patterns, path B the sentence scan;
    # a fee-first sentence makes them disagree, so no cost fields
    question = (
        "A $5 setup fee applies and the flight needs $30 of media per arm."
    )
    assert _test_prices(question) is None
    # the dataset's arm-first wording agrees on both paths
    assert _test_prices(
        "A useful comparison requires at least $24 of media per arm "
        "plus a one-time $12 setup fee."
    ) == {"per_arm": Decimal("24"), "fee": Decimal("12")}
    # no stated price: no cost fields (case_01's proposed test)
    assert _test_prices("Propose a single opening-shot test.") is None


# ----------------------------------------------------------------------
# D21: bounds


def test_parse_bounds_word_numbers_and_fractions():
    question = (
        "Require the worst-case rate to be at or below the 2% limit. "
        "The audit covers a fixed 100-checkout cohort: 98 have been "
        "adjudicated and two are unresolved. The audit handoff records "
        "0 misroutes among the 98 adjudicated checkouts."
    )
    bounds = parse_bounds(question, Decimal("2"))
    assert bounds["best"] == 0
    assert bounds["worst"] == 2  # (0 + 2)/100, inclusive against 2%
    assert bounds["tolerable"] == 2  # floor(2% x 100) - 0


def test_bounds_case_642_and_643(access):
    for case_id, worst, tolerable in (("case_642", 2, 2), ("case_643", 3, 1)):
        request = _request(case_id, "marketing_requests.csv")
        result = _pipeline(access, request)
        # the bounds ride on the pending arm's metric entry
        keys = list(result["bounds"])
        assert len(keys) == 1 and keys[0][0] == "ad_191"
        assert result["bounds"][keys[0]]["worst_case_value"] == worst
        assert result["bounds"][keys[0]]["max_additional_tolerable"] == tolerable
        assert result["bounds_note"] and "worst case" in result["bounds_note"]
    # the full row carries them into decision_metrics and the rationale
    row = process_request(_request("case_642", "marketing_requests.csv"), access)
    metrics_rows = json.loads(row["decision_metrics_json"])
    spanish = [m for m in metrics_rows if m["ad_variant_id"] == "ad_191"][0]
    assert spanish["best_case_value"] == 0
    assert spanish["worst_case_value"] == 2
    assert spanish["max_additional_tolerable"] == 2
    assert "Best case for ad_191" in row["rationale"]


def test_bounds_absent_without_ask():
    assert parse_bounds("Just allocate the budget.", Decimal("2")) is None
