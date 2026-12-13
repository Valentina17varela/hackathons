"""Detector and fallback-row tests (D36, FR-33)."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from agent.fallbacks import UnsupportedFamily, detect_unsupported, fallback_row


def _request(**overrides):
    request = {
        "case_id": "case_00",
        "question": "A plain optimization question with no special rule.",
        "budget_usd": Decimal("150"),
        "objective": "cost_per_outcome",
        "incentive_cost_usd": None,
    }
    request.update(overrides)
    return request


def test_plain_question_is_supported():
    assert detect_unsupported(_request()) is None


@pytest.mark.parametrize(
    "text,label",
    [
        (
            "The signed contribution terms are $22 per qualifying unit for ad_09.",
            "contribution_in_question",
        ),
        (
            "Book at most one complete block; no partial blocks are allowed.",
            "indivisible_block",
        ),
        (
            "Rank ads that pass the floor by cost per download.",
            "ranking_override",
        ),
    ],
)
def test_detector_routes_each_family(text, label):
    assert detect_unsupported(_request(question=text)) == label


def test_shared_cap_text_is_implemented_not_a_fallback():
    # D19 is implemented in allocate() + question_parse(); its wording
    # must NOT route to the fallback (an extraction disagreement still
    # raises its own fallback from question_parse)
    request = _request(
        question="The shared cap covers ad_135 and ad_136 together. "
        "The shared cap published and effective on 2026-09-29 was $133. "
        "The shared cap published and effective on 2026-10-05 is $110."
    )
    assert detect_unsupported(request) is None


def test_incentive_column_routes_to_contribution():
    request = _request(incentive_cost_usd=Decimal("0.55"))
    assert detect_unsupported(request) == "contribution_in_question"


def test_min_confirmed_threshold_is_implemented_not_a_fallback():
    # D16 is implemented in allocate(); its wording must NOT route to
    # the fallback, and "before the booking deadline" stays benign
    request = _request(
        question="Can we commit the last $160 today? Require at least 11 "
        "confirmed outcomes before funding an unproven option, before the "
        "booking deadline."
    )
    assert detect_unsupported(request) is None


def test_fallback_row_is_the_d36_shape():
    row = fallback_row(_request(budget_usd=Decimal("160")), "indivisible_block")
    assert row["case_id"] == "case_00"
    assert row["unallocated_budget_usd"] == 160
    for column in (
        "allocations_json",
        "decision_metrics_json",
        "creative_recommendations_json",
        "comparisons_json",
        "evidence_refs_json",
    ):
        assert json.loads(row[column]) == []
    assert "not analyzed" in row["rationale"]
    assert "indivisible_block" in row["rationale"]
    assert "\n" not in row["rationale"]


def test_fallback_row_fractional_budget_stays_decimal():
    row = fallback_row(_request(budget_usd=Decimal("150.5")), "shared_cap")
    assert row["unallocated_budget_usd"] == Decimal("150.5")


def test_unsupported_family_carries_label():
    error = UnsupportedFamily("objective:net_value", "net_value is not built")
    assert error.label == "objective:net_value"
    assert "net_value" in error.detail
