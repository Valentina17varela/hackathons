"""Question-stated contribution tests (D10): two shapes.

Hand-verified against the dataset (no worked sample exists for this
family; the evaluator re-derives these cases independently):

- case_36 (shape 1, as_of 2026-12-16, limit <= 6%): the question states
  $22 per qualifying unit for ad_09 and $25 for ad_11 (effective
  2026-12-15). Historical: ad_09 280 orders on $1340.64 with 42/1162 =
  3.61% late fulfillments; ad_11 224 orders on $1340.64 with 28/728 =
  3.85%. Nets 22 x 280 - 1340.64 = $4819.36 ($3.59 per dollar) and
  25 x 224 - 1340.64 = $4259.36 ($3.18 per dollar): ad_09 leads and
  takes the whole $125 (scope cap 125, budget 125).
- case_59 (shape 2, as_of 2026-07-24, limit <= 8%): finance terms from
  ad-limit_737/739 — ad_101 $9.20 per order, ad_102 $6.30, incentive
  $0.55, full $135 booking each. ad_101: floor(135 x 160 / 1024.2) = 21
  projected orders, net 21 x ($9.20 - $0.55) - 135 = $46.65, settled
  60/970 = 6.19% cancellations. ad_102: floor(135 x 220 / 1024.2) =
  floor(28.998) = 28, net 28 x $5.75 - 135 = $26.00. Book ad_101 for
  $135, unallocated 0.
- case_470 (shape 2): both nets are negative (ad_101 19 x $5.25 - 135
  = -$35.25; ad_102 14 x $6.50 - 135 = -$44), so nothing is booked and
  the full $135 stays unallocated.
"""

from __future__ import annotations

import csv
import json
from decimal import Decimal
from pathlib import Path

import pytest

from agent import question_parse
from agent.fallbacks import UnsupportedFamily
from main import process_request

REPO = Path(__file__).resolve().parents[2]


def _request(data_access, case_id):
    with open(
        data_access.dataset_dir / "marketing_requests.csv",
        newline="",
        encoding="utf-8",
    ) as handle:
        for row in csv.DictReader(handle):
            if row["case_id"] == case_id:
                for column in (
                    "budget_usd",
                    "outcome_value_usd",
                    "incentive_cost_usd",
                    "secondary_limit_pct",
                ):
                    if row.get(column):
                        row[column] = Decimal(row[column])
                return row
    raise AssertionError("case %s not found" % case_id)


def _alloc_list(row):
    return [
        (
            entry["ad_variant_id"],
            entry["scope"]["scope_id"],
            Decimal(str(entry["allocation_usd"])),
        )
        for entry in json.loads(row["allocations_json"])
    ]


def _metric(row, ad_id, scope_id):
    for entry in json.loads(row["decision_metrics_json"]):
        if (
            entry["ad_variant_id"] == ad_id
            and entry["scope"]["scope_id"] == scope_id
        ):
            return entry
    raise AssertionError("no metrics entry for %s in %s" % (ad_id, scope_id))


# ----------------------------------------------------------------------
# extraction (D10, two paths)


def test_parse_contributions_case_36(data_access):
    request = _request(data_access, "case_36")
    parsed = question_parse.parse_contributions(
        request["question"], request["as_of"]
    )
    assert parsed == {
        "terms": {"ad_09": Decimal("22"), "ad_11": Decimal("25")},
        "effective_on": "2026-12-15",
        "effective": True,
    }


def test_parse_contributions_disagreement_keeps_the_fallback():
    # path A reads exactly the two terms with one structured pattern;
    # an extra "$40 for ad_12" clause in the same sentence makes path
    # B's pair scan pick up a third term, so the paths disagree and the
    # case falls back instead of allocating on one path's guess
    question = (
        "The signed contribution terms published and effective on "
        "2026-12-15 are $22 per qualifying unit for ad_09 and $25 for "
        "ad_11, and the runner-up credit is $40 for ad_12."
    )
    with pytest.raises(UnsupportedFamily) as excinfo:
        question_parse.parse_contributions(question, "2026-12-16")
    assert excinfo.value.label == "contribution_in_question"


def test_parse_contributions_none_without_the_wording():
    assert (
        question_parse.parse_contributions("Plain question.", "2026-01-01")
        is None
    )


# ----------------------------------------------------------------------
# shape 1: contributions in the question, normal ranking (U1)


def test_case_36_ad_09_leads_on_net_per_dollar(data_access):
    row = process_request(_request(data_access, "case_36"), data_access)
    assert _alloc_list(row) == [("ad_09", "scope_1379", Decimal("125"))]
    assert Decimal(str(row["unallocated_budget_usd"])) == Decimal("0")
    winner = _metric(row, "ad_09", "scope_1379")
    assert winner["primary"]["value"] == 4819.36
    assert winner["primary"]["status"] == "confirmed"
    assert winner["secondary"]["meets_limit"] is True
    loser = _metric(row, "ad_11", "scope_1379")
    assert loser["primary"]["value"] == 4259.36


# ----------------------------------------------------------------------
# shape 2: full-budget finance-terms reservations


def test_case_59_books_ad_101_at_positive_net(data_access):
    row = process_request(_request(data_access, "case_59"), data_access)
    assert _alloc_list(row) == [("ad_101", "scope_340", Decimal("135"))]
    assert Decimal(str(row["unallocated_budget_usd"])) == Decimal("0")
    winner = _metric(row, "ad_101", "scope_340")
    assert winner["primary"]["value"] == 46.65
    assert winner["primary"]["status"] == "projected"
    assert winner["secondary"]["meets_limit"] is True
    loser = _metric(row, "ad_102", "scope_340")
    # floor(28.998) = 28 (D14); net 28 x $5.75 - $135 = $26.00
    assert loser["primary"]["value"] == 26
    assert loser["primary"]["status"] == "projected"
    assert "= 21 qualifying orders" in row["rationale"]
    assert "= 28 qualifying orders" in row["rationale"]


def test_case_470_negative_nets_leave_the_budget_unallocated(data_access):
    row = process_request(_request(data_access, "case_470"), data_access)
    assert _alloc_list(row) == []
    assert Decimal(str(row["unallocated_budget_usd"])) == Decimal("135")
    assert (
        "Neither reservation offers positive net value" in row["rationale"]
    )
