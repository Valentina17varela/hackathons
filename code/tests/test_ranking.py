"""Ranking-wording tests (D28) and the zero-misroute gate.

Hand-verified against the dataset (no worked sample exists for this
family; the evaluator re-derives these cases independently):

- case_431 (as_of 2026-02-20, floor >= 84%): the question says "Rank
  ads that pass the floor by cost per confirmed intended-guide
  download" — the default cost_per_outcome ranking, so no override
  applies. ad_24 has 55 orders (the signed review of 01-18 replaces
  the 105 cumulative snapshot) on $518.95 = $9.44 per order with
  108/126 = 85.71% audience share (passes); ad_25 has 75 orders =
  $6.92 with 96/122 = 78.69% (fails). The cheaper ad fails the floor,
  so ad_24 is funded $140 (scope cap, budget 140).
- case_429 (as_of 2026-10-23, floor >= 94%): "prefer lower cost per"
  is again the default, plus "Require zero live-mode misroutes in the
  separate live-mode routing review" as a separate gate. ad_107
  (93/100 = 93%) and ad_108 (92/100 = 92%) both fail the floor even
  though both misroute reviews are zero (0/318, 0/435), so nothing is
  funded and the full $140 stays unallocated.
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


# ----------------------------------------------------------------------
# the ranking wording (D28, two paths)


@pytest.mark.parametrize(
    "case_id",
    ["case_358", "case_429", "case_431"],
)
def test_scored_ranking_wordings_match_the_default(data_access, case_id):
    request = _request(data_access, case_id)
    parsed = question_parse.parse_ranking(
        request["question"], request["objective"]
    )
    # all three scored wordings state the default cost-per ranking, so
    # no override applies and nothing is flagged
    assert parsed == {"key": "cost_per", "flag": None}


def test_non_default_ranking_keeps_the_fallback():
    with pytest.raises(UnsupportedFamily) as excinfo:
        question_parse.parse_ranking(
            "Rank the placements by total spend and fund the top one.",
            "cost_per_outcome",
        )
    assert excinfo.value.label == "ranking_override"


def test_ranking_disagreement_uses_the_default_and_flags():
    # path A requires "cost per" AFTER the ranking verb; path B only
    # needs both in one sentence. With "cost per" before the verb the
    # two paths disagree: the default is used and the case is flagged
    # (D28)
    question = "Cost per download is the key; rank accordingly."
    parsed = question_parse.parse_ranking(question, "cost_per_outcome")
    assert parsed["flag"] is not None


def test_descriptive_ranking_mention_is_not_an_instruction():
    # "the report ranks ads by installs" describes a report, it does
    # not tell the planner to rank by installs (case_22 wording)
    question = (
        "PUMA's early-access report ranks ads by installs. Find the "
        "variant with the most installs in each approved market. Then "
        "allocate the remaining money using the settled results."
    )
    parsed = question_parse.parse_ranking(question, "cost_per_outcome")
    assert parsed == {"key": None, "flag": None}


def test_zero_misroutes_wording_detected(data_access):
    request = _request(data_access, "case_429")
    parsed = question_parse.parse_zero_misroutes(request["question"])
    assert parsed == {"required": True, "flag": None}
    plain = question_parse.parse_zero_misroutes("No extra gate stated.")
    assert plain == {"required": False, "flag": None}


# ----------------------------------------------------------------------
# allocation


def test_case_431_default_ranking_funds_the_passing_ad(data_access):
    row = process_request(_request(data_access, "case_431"), data_access)
    assert _alloc_list(row) == [("ad_24", "scope_550", Decimal("140"))]
    assert Decimal(str(row["unallocated_budget_usd"])) == Decimal("0")
    funded = json.loads(row["decision_metrics_json"])
    entry = [
        e
        for e in funded
        if e["ad_variant_id"] == "ad_24"
    ][0]
    assert entry["primary"]["value"] == 9.44
    assert entry["secondary"]["value"] == 85.71
    assert entry["secondary"]["meets_limit"] is True


def test_case_429_both_ads_fail_the_floor_nothing_funded(data_access):
    row = process_request(_request(data_access, "case_429"), data_access)
    assert _alloc_list(row) == []
    assert Decimal(str(row["unallocated_budget_usd"])) == Decimal("140")
    # the zero-misroute reviews are cited as evidence even though the
    # floor already blocked both ads
    refs = json.loads(row["evidence_refs_json"])
    cited = {
        ref["source_id"]
        for ref in refs
        if "live_mode_misrouting_rate" in ref["detail"]
    }
    assert cited == {"secondary-report_1217", "secondary-report_1218"}
