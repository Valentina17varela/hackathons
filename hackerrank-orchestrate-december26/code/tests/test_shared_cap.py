"""Shared-cap tests (D19): extraction (two paths) and allocation.

Hand-verified against the dataset (see docs/sample_diffs.md for the
family inventory; no worked sample exists for this family):

- case_82 (as_of 2026-10-06): ad_135/scope_1381 costs 407.45/80 =
  $5.09 per review with 60/660 = 9.09% failures (limit 12); ad_136/
  scope_1382 costs 407.45/50 = $8.15 with 36/344 = 10.47%. Ad caps in
  effect: ad_135 $72 (ad-limit_490, effective 10-05; the 10-10 row is
  after as_of), ad_136 $53 (ad-limit_491). Scope caps 125/125, budget
  125. Shared cap $110 (effective 10-05) replaces $133 (09-29).
  Fill order ad_135 then ad_136: 72, then min(53 budget, 53 ad, 38
  shared) = 38. Total 110, unallocated 15.
- case_386 (as_of 2026-10-21): ad_107 434.05/125 = $3.47 with 0/655 =
  0% misroutes (limit 2); ad_108 434.05/95 = $4.57 with 0/545 = 0%.
  Both scopes have no cap (D12), ad caps $80/$60, budget 140, shared
  cap $140 (effective 10-20). Fill: 80 then 60, unallocated 0.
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


def _alloc_set(row):
    return {
        (
            entry["ad_variant_id"],
            entry["scope"]["scope_id"],
            Decimal(str(entry["allocation_usd"])),
        )
        for entry in json.loads(row["allocations_json"])
    }


# ----------------------------------------------------------------------
# extraction (D19, two paths)


def test_parse_shared_cap_uses_the_row_in_effect_at_as_of(data_access):
    request = _request(data_access, "case_82")
    parsed = question_parse.parse_shared_cap(
        request["question"], request["as_of"]
    )
    # the $110 row (effective 2026-10-05) is in effect at as_of
    # 2026-10-06; the $133 row (effective 2026-09-29) is superseded
    assert parsed == {
        "ads": ["ad_135", "ad_136"],
        "amount": Decimal("110"),
        "effective_on": "2026-10-05",
    }


def test_parse_shared_cap_none_without_the_wording():
    assert question_parse.parse_shared_cap("Plain question.", "2026-01-01") is None


def test_parse_shared_cap_disagreement_keeps_the_fallback():
    # path A sees two dated rows, path B's sentence scan only sees one
    # (a missing period merges two sentences); the case must fall back
    # instead of allocating on one path's guess (D10/FR-18)
    question = (
        "The shared cap covers ad_1 and ad_2 together. "
        "The shared cap published and effective on 2026-09-29 was $133 "
        "and the shared cap published and effective on 2026-10-05 is $110."
    )
    with pytest.raises(UnsupportedFamily) as excinfo:
        question_parse.parse_shared_cap(question, "2026-10-06")
    assert excinfo.value.label == "shared_cap"


def test_parse_shared_cap_no_row_in_effect_keeps_the_fallback():
    question = (
        "The shared cap covers ad_1 and ad_2 together. "
        "The shared cap published and effective on 2026-10-05 is $110."
    )
    with pytest.raises(UnsupportedFamily) as excinfo:
        question_parse.parse_shared_cap(question, "2026-10-01")
    assert excinfo.value.label == "shared_cap"


# ----------------------------------------------------------------------
# allocation (D19: one combined cap over the named ads)


def test_case_82_shared_cap_binds_the_second_ad(data_access):
    row = process_request(_request(data_access, "case_82"), data_access)
    assert _alloc_set(row) == {
        ("ad_135", "scope_1381", Decimal("72")),
        ("ad_136", "scope_1382", Decimal("38")),
    }
    # 72 + 38 = 110 = the shared cap in effect; 125 - 110 = 15 left
    assert Decimal(str(row["unallocated_budget_usd"])) == Decimal("15")
    assert "shared cap of $110" in row["rationale"]


def test_case_386_shared_cap_with_no_scope_caps(data_access):
    row = process_request(_request(data_access, "case_386"), data_access)
    assert _alloc_set(row) == {
        ("ad_107", "scope_1419", Decimal("80")),
        ("ad_108", "scope_1420", Decimal("60")),
    }
    assert Decimal(str(row["unallocated_budget_usd"])) == Decimal("0")
    # D12: both scopes have no cap; the rationale must say so
    assert row["rationale"].count("No scope cap was available") == 2
