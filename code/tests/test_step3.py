"""Objective tests: net_value (U1), max_confirmed_outcomes (U2), D16 (FR-14)."""

from __future__ import annotations

import csv
import json
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

from agent import metrics
from agent.allocate import allocate, min_confirmed_outcomes
from agent.data_access import DataAccess
from agent.placements import build_placements
from main import process_request

REPO = Path(__file__).resolve().parents[2]
SAMPLE_OUTPUT = REPO / "dataset" / "sample_output.csv"


def _sample_row(case_id):
    with open(SAMPLE_OUTPUT, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if row["case_id"] == case_id:
                return row
    raise AssertionError("case %s not in the sample output" % case_id)


def _alloc_set(row):
    return {
        (
            entry["ad_variant_id"],
            entry["scope"]["scope_id"],
            Decimal(str(entry["allocation_usd"])),
        )
        for entry in json.loads(row["allocations_json"])
    }


def _request(data_access, case_id, path="sample_marketing_requests.csv"):
    with open(
        data_access.dataset_dir / path, newline="", encoding="utf-8"
    ) as handle:
        for row in csv.DictReader(handle):
            if row["case_id"] == case_id:
                # money columns as Decimal, like main.load_requests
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


# ----------------------------------------------------------------------
# net_value (U1): rank by net per dollar of spend


def test_case_12_matches_the_sample(data_access):
    row = process_request(_request(data_access, "case_12"), data_access)
    assert _alloc_set(row) == {
        ("ad_53", "scope_101", Decimal("75")),
        ("ad_53", "scope_46", Decimal("50")),
    }
    assert Decimal(str(row["unallocated_budget_usd"])) == Decimal("0")
    assert row["allocations_json"].index("scope_101") < row[
        "allocations_json"
    ].index("scope_46")  # rank order: Midwest first


def test_net_value_ranking_is_per_dollar_not_absolute():
    # case_12 shape: absolute net 343 > 329, but 329/75 = 4.39 per
    # dollar beats 343/... when spend differs; the sample funds the
    # higher per-dollar placement first
    net_midwest = metrics.net_value(Decimal("26"), 93, Decimal("68"))
    per_dollar_midwest = net_midwest / Fraction(Decimal("68"))
    assert per_dollar_midwest > Fraction(5)


def test_case_27_net_values_match_the_sample(data_access):
    # the nets equal the sample; D37 dropped the D29 window rule, so
    # the 3-day rows now fund like the sample (84 + 86 of 197)
    request = _request(data_access, "case_27")
    placements = build_placements(data_access, request)
    allocation = allocate(placements, request)
    by_key = {
        (p["ad_id"], p["scope_id"]): p["cost"] for p in placements
    }
    assert by_key[("ad_124", "scope_26")] == 620  # 42 x 19 - 178
    assert by_key[("ad_123", "scope_07")] == 536
    assert [
        (a["ad_variant_id"], a["scope_id"], Decimal(str(a["allocation_usd"])))
        for a in allocation["allocations"]
    ] == [
        ("ad_124", "scope_26", Decimal("84")),
        ("ad_123", "scope_07", Decimal("86")),
    ]
    assert allocation["unallocated"] == Decimal("27")


# ----------------------------------------------------------------------
# max_confirmed_outcomes (U2): outcomes first, then per dollar


def test_case_03_matches_the_sample(data_access):
    row = process_request(_request(data_access, "case_03"), data_access)
    assert _alloc_set(row) == {("ad_06", "scope_76", Decimal("73"))}
    assert Decimal(str(row["unallocated_budget_usd"])) == Decimal("112")
    metrics_entries = json.loads(row["decision_metrics_json"])
    entry = [
        e
        for e in metrics_entries
        if e["ad_variant_id"] == "ad_08" and e["scope"]["scope_id"] == "scope_76"
    ][0]
    # ad_08 has the most outcomes (19) but fails the limit, so ad_06 (15)
    # is funded; unit is count
    assert entry["primary"]["value"] == 19
    assert entry["primary"]["unit"] == "count"
    assert entry["secondary"]["meets_limit"] is False


def test_case_03_tolerable_late_orders_in_rationale(data_access):
    # D13/FR-20: floor(6% x 23) = 1 tolerable late order is asked for
    row = process_request(_request(data_access, "case_03"), data_access)
    assert "1" in row["rationale"]


# ----------------------------------------------------------------------
# D16 (FR-14): "at least N confirmed outcomes"


def test_threshold_parsing():
    assert min_confirmed_outcomes("Require at least 9 confirmed outcomes.") == 9
    assert min_confirmed_outcomes("plain question") is None


def test_case_43_threshold_nine(data_access):
    request = _request(
        data_access, "case_43", path="marketing_requests.csv"
    )
    placements = build_placements(data_access, request)
    allocation = allocate(placements, request)
    assert allocation["threshold"] == 9
    # the threshold never removes an otherwise fundable placement
    assert allocation["threshold_dropped"] == []


def test_threshold_drops_a_small_placement(data_access):
    # synthetic threshold on case_01: ad_12/scope_29 is pending anyway;
    # force N=16 so ad_13/scope_29 (15 outcomes) falls below it
    request = _request(data_access, "case_01")
    request["question"] = "Require at least 16 confirmed outcomes."
    placements = build_placements(data_access, request)
    allocation = allocate(placements, request)
    assert allocation["threshold"] == 16
    assert allocation["allocations"] == []
    assert allocation["unallocated"] == Decimal("180")
    dropped = allocation["threshold_dropped"]
    assert ("ad_13", "scope_29") in [
        (p["ad_id"], p["scope_id"]) for p in dropped
    ]
