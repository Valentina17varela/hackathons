"""Indivisible-block and fixed-option tests (D11).

Hand-verified against the dataset (no worked sample exists for this
family; the evaluator re-derives these cases independently):

- case_54 (as_of 2026-03-26, limit <= 10%): the signed blocks are
  ad_41 $150 and ad_42 $71 (ad-limit_713/715, effective 03-25; the
  03-23 rows are superseded provisional quotes). Historical spend
  1453.08 each; ad_41 has 108 retained orders (the signed review of
  03-18 replaces the 228 cumulative snapshot, D15) with 90/1180 =
  7.63% returns; ad_42 has 156 orders with 72/972 = 7.41%. Projections
  floor(150 x 108 / 1453.08) = 11 and floor(71 x 156 / 1453.08) = 7.
  Book ad_41 for $150 (scope cap 160, budget 160), unallocated 10.
- case_63 (as_of 2026-03-13, limit <= 10%): blocks ad_28 $131 and
  ad_29 $62; scope cap is NULL (D12). ad_28: 48 orders (signed review)
  on 414.16 spend, 36/468 = 7.69% transfer failures, projection
  floor(131 x 48 / 414.16) = 15; ad_29: 64 orders, 20/268 = 7.46%,
  projection floor(62 x 64 / 414.16) = 9. Book ad_28 for $131,
  unallocated 14.
- case_293/442 (as_of 2026-06-02, limit <= 10%): three fixed options.
  Seattle video fails (3/20 = 15% uninstalls); Boston text passes
  (1/20 = 5%) but projects 8 orders; the bundle spends 42 + 58 = 100
  of the 120 budget, fits the scope caps (80/64) and the ad cap in
  effect (ad_13 $62, ad-limit_16), projects 10 + 7 = 17 orders with a
  combined 2/30 = 6.67% within the 10% ceiling. case_442 adds a 12%
  per-market cap; both legs stay within it (8.33%, 5.56%).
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
# the generic block wording: one complete block at its signed amount


def test_case_54_books_the_higher_projection(data_access):
    row = process_request(_request(data_access, "case_54"), data_access)
    assert _alloc_list(row) == [("ad_41", "scope_336", Decimal("150"))]
    assert Decimal(str(row["unallocated_budget_usd"])) == Decimal("10")
    # the booked block's primary is its projected count (U11)
    entry = _metric(row, "ad_41", "scope_336")
    assert entry["primary"]["value"] == 11
    assert entry["primary"]["status"] == "projected"
    assert entry["secondary"]["meets_limit"] is True
    # the losing block is reported with its own projection
    losing = _metric(row, "ad_42", "scope_336")
    assert losing["primary"]["value"] == 7
    assert "projects 7 qualifying outcomes" in row["rationale"]


def test_case_63_null_scope_cap_books_ad_28(data_access):
    row = process_request(_request(data_access, "case_63"), data_access)
    assert _alloc_list(row) == [("ad_28", "scope_345", Decimal("131"))]
    assert Decimal(str(row["unallocated_budget_usd"])) == Decimal("14")
    entry = _metric(row, "ad_28", "scope_345")
    assert entry["primary"]["value"] == 15
    assert entry["primary"]["status"] == "projected"
    # D12: no scope cap was available
    assert "No scope cap was available" in row["rationale"]


def test_block_price_disagreement_keeps_the_fallback():
    # the reason text says $150 but the row caps at $156: the two
    # prices disagree, so the case must not book either (D10)
    from agent.allocate import _block_price

    placement = {
        "ad_limit_id": "ad-limit_01",
        "ad_limit_reason": (
            "Signed indivisible booking for the next flight: $150 total, "
            "one market and ad. No partial placement."
        ),
        "ad_cap": Decimal("156"),
    }
    with pytest.raises(UnsupportedFamily) as excinfo:
        _block_price(placement)
    assert excinfo.value.label == "indivisible_block"


# ----------------------------------------------------------------------
# the fixed booking options (case_293/442)


def test_case_293_books_the_bundle(data_access):
    row = process_request(_request(data_access, "case_293"), data_access)
    assert _alloc_list(row) == [
        ("ad_13", "scope_291", Decimal("42")),
        ("ad_12", "scope_292", Decimal("58")),
    ]
    assert Decimal(str(row["unallocated_budget_usd"])) == Decimal("20")
    seattle = _metric(row, "ad_13", "scope_291")
    assert seattle["primary"]["value"] == 10
    assert seattle["primary"]["status"] == "projected"
    assert seattle["secondary"]["value"] == 8.33
    assert seattle["secondary"]["status"] == "projected"
    assert seattle["secondary"]["meets_limit"] is True
    boston = _metric(row, "ad_12", "scope_292")
    assert boston["primary"]["value"] == 7
    assert boston["secondary"]["value"] == 5.56
    # the planned counts are asked for and stated in the rationale (D13)
    assert "projecting 17 qualifying orders" in row["rationale"]
    assert "combined 2/30 = 6.67%" in row["rationale"]
    assert "Seattle video option was not bookable" in row["rationale"]


def test_case_442_per_market_cap_still_books_the_bundle(data_access):
    row = process_request(_request(data_access, "case_442"), data_access)
    assert _alloc_list(row) == [
        ("ad_13", "scope_293", Decimal("42")),
        ("ad_12", "scope_294", Decimal("58")),
    ]
    assert Decimal(str(row["unallocated_budget_usd"])) == Decimal("20")
    assert "12% per-market cap" in row["rationale"]


def test_option_extraction_disagreement_keeps_the_fallback():
    # path A reads the standalone options with one structured pattern;
    # merging two option sentences breaks path B's sentence scan, so
    # the two paths disagree and the case keeps its fallback
    question = (
        "The signed media plan offers fixed booking options. "
        "Seattle video: spend $60 on ad_13 in Seattle for 12 qualifying "
        "orders from 20 installs with 3 expected uninstalls and Boston "
        "text: spend $60 on ad_12 in Boston for 8 qualifying orders from "
        "20 installs with 1 expected uninstall. "
        "Two-market bundle: spend $42 on Seattle ad_13 for 10 qualifying "
        "orders and $58 on Boston ad_12 for 7. "
        "The bundle projects 1 uninstall from 12 Seattle installs and 1 "
        "from 18 Boston installs. The booking options cannot be prorated."
    )
    with pytest.raises(UnsupportedFamily) as excinfo:
        question_parse.parse_fixed_options(question)
    assert excinfo.value.label == "indivisible_block"
