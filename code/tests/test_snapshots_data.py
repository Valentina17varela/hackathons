"""Real-data tests for snapshot selection (D15), windows (D29) and pooling (U10)."""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction

import pytest

from agent.data_access import DataAccess
from agent.placements import build_placements
from agent import snapshots


def _request(data_access, case_id):
    for row in data_access.requests():
        if row["case_id"] == case_id:
            return row
    raise AssertionError("case %s not found" % case_id)


def _sample_request(data_access, case_id):
    import csv
    from pathlib import Path

    sample = Path(data_access.dataset_dir) / "sample_marketing_requests.csv"
    with open(sample, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if row["case_id"] == case_id:
                return row
    raise AssertionError("case %s not in the sample requests" % case_id)


def _outcome_for(data_access, case_id, ad_id, scope_id=None):
    request = _request(data_access, case_id)
    for placement in build_placements(data_access, request):
        if placement["ad_id"] == ad_id and (
            scope_id is None or placement["scope_id"] == scope_id
        ):
            return placement["outcome"]
    raise AssertionError("no placement for %s in %s" % (ad_id, case_id))


# ----------------------------------------------------------------------
# D15: the usable outcome snapshot, on the real rows


def test_case_164_dashboard_row_never_counts(data_access):
    # signed 23 (2026-01-26) against an operational dashboard 27 (2026-01-29)
    outcome = _outcome_for(data_access, "case_164", "ad_01")
    assert outcome["value"] == 23
    assert outcome["status"] == "confirmed"


def test_case_323_latest_signed_row_wins(data_access):
    # signed 23 then a later signed 13, then a dashboard 27
    outcome = _outcome_for(data_access, "case_323", "ad_01")
    assert outcome["value"] == 13
    assert outcome["status"] == "confirmed"


def test_case_59_delivery_831_is_220_confirmed(data_access):
    # the 120 replacement row (outcome-report_1669) is reported 07-25,
    # after as_of 07-24, so it never leaves data_access
    outcome = _outcome_for(data_access, "case_59", "ad_102")
    assert outcome["value"] == 220
    assert outcome["status"] == "confirmed"
    assert outcome["rows"][0]["row"]["report_id"] == "outcome-report_1666"


def test_case_109_settled_zero_is_confirmed_zero(data_access):
    outcome = _outcome_for(data_access, "case_109", "ad_58")
    assert outcome["value"] == 0
    assert outcome["status"] == "confirmed"
    assert outcome["rows"][0]["row"]["report_id"] == "outcome-report_1762"


def test_case_83_open_review_row_is_pending(data_access):
    # FR-04: the only visible row is the open qualification review
    # (delivery_855, ad_75, count NULL)
    outcome = _outcome_for(data_access, "case_83", "ad_75")
    assert outcome["value"] is None
    assert outcome["status"] == "pending"


def test_case_71_final_row_replaces_cumulative(data_access):
    outcome = _outcome_for(data_access, "case_71", "ad_200")
    assert outcome["value"] == 51
    assert outcome["status"] == "confirmed"


def test_case_161_signed_reconciliation_wins(data_access):
    # ad_173 pools delivery_648 (30) and delivery_649 (90 -> 83 signed)
    outcome = _outcome_for(data_access, "case_161", "ad_173")
    assert outcome["value"] == 113  # 30 + 83
    assert outcome["status"] == "confirmed"
    assert outcome["rows"][1]["row"]["report_id"] == "outcome-report_5217"


# ----------------------------------------------------------------------
# D37: window_days never changes the secondary status


def test_case_636_longer_window_row_is_confirmed(data_access):
    # the funded sample row covers 6 days against the metric's 3-day
    # mode; the sample treats it as confirmed (1/20 = 5%)
    request = _sample_request(data_access, "case_636")
    placement = [
        p
        for p in build_placements(data_access, request)
        if p["ad_id"] == "ad_139"
    ][0]
    assert placement["secondary"]["status"] == "confirmed"
    assert placement["secondary"]["value"] == Fraction(5)


def test_case_27_shorter_window_rows_are_confirmed(data_access):
    # every coastal_collection_return_rate row of the case covers 3 days
    # against the metric's 7-day mode; the sample funds on them
    request = _sample_request(data_access, "case_27")
    placements = build_placements(data_access, request)
    by_key = {(p["ad_id"], p["scope_id"]): p for p in placements}
    # ad_124/scope_26: 1/17 from delivery_438
    assert by_key[("ad_124", "scope_26")]["secondary"]["status"] == "confirmed"
    assert by_key[("ad_124", "scope_26")]["secondary"]["value"] == Fraction(
        100, 17
    )


# ----------------------------------------------------------------------
# U10: pooling several deliveries of one (ad, scope)


def test_case_412_pools_the_two_deliveries(data_access):
    request = _request(data_access, "case_412")
    placements = build_placements(data_access, request)
    pooled = [
        placement
        for placement in placements
        if placement["ad_id"] == "ad_146"
    ]
    assert len(pooled) == 1
    placement = pooled[0]
    assert placement["delivery_ids"] == ["delivery_536", "delivery_537"]
    # spend, outcomes, numerators and denominators are summed
    assert placement["spend"] == Decimal("880.16")
    assert placement["outcome"]["value"] == 192
    assert placement["secondary"]["value"] == Fraction(
        64 * 100, 720
    )  # 64/720 = 8.89%
    assert placement["secondary"]["status"] == "confirmed"


def test_every_placement_carries_its_delivery_ids(data_access):
    # case_01 lives in the sample requests file, not the scored 500
    import csv
    from pathlib import Path

    sample = (
        Path(data_access.dataset_dir) / "sample_marketing_requests.csv"
    )
    with open(sample, newline="", encoding="utf-8") as handle:
        request = next(
            row for row in csv.DictReader(handle) if row["case_id"] == "case_01"
        )
    for placement in build_placements(data_access, request):
        assert placement["delivery_ids"]
        assert len(placement["deliveries"]) == len(placement["delivery_ids"])
