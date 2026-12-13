"""Creative recommendation tests (D18, D25), table-driven from samples.

The sample's proposed_change wording is model-written; these tests check
the deterministic parts: the ad, the cited source id, the timestamp
reference and the computed click rates.
"""

from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path

import pytest

from agent.comparisons import build_comparisons
from agent.creative import _timestamp, build_creative
from agent.data_access import DataAccess
from agent.placements import build_placements
from agent.question_parse import parse as parse_question
from agent.allocate import allocate

REPO = Path(__file__).resolve().parents[2]


def _request(case_id, filename="sample_marketing_requests.csv"):
    with open(REPO / "dataset" / filename, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if row["case_id"] == case_id:
                for column in ("budget_usd", "secondary_limit_pct"):
                    row[column] = Decimal(row[column])
                return row
    raise AssertionError("case %s not found" % case_id)


@pytest.fixture()
def access():
    handle = DataAccess(REPO / "dataset")
    try:
        yield handle
    finally:
        handle.close()


def _pipeline(access, request):
    parsed = parse_question(request)
    placements = build_placements(access, request, parsed)
    allocation = allocate(placements, request, parsed)
    comparisons = build_comparisons(access, request, placements, allocation, parsed)
    creative = build_creative(access, request, placements, allocation, comparisons)
    return creative, comparisons


# ----------------------------------------------------------------------
# timestamps (D3's citation rule, deterministic part)


@pytest.mark.parametrize(
    "milliseconds,expected",
    [(0, "00:00"), (3000, "00:03"), (4000, "00:04"), (7800, "00:07.8")],
)
def test_timestamp_format(milliseconds, expected):
    assert _timestamp(milliseconds) == expected


# ----------------------------------------------------------------------
# kinds


def test_video_opener_picks_strongest_segment(access):
    # case_01: the funded Seattle video's best segment is 3-4 s
    creative, _ = _pipeline(access, _request("case_01"))
    entry = creative["entries"][0]
    assert entry["ad_variant_id"] == "ad_13"
    assert entry["element"] == "video opening"
    assert entry["reference"] == "00:03–00:04"
    assert entry["source_id"] == "video-segment_02"
    assert "36 CTA clicks from 690 playbacks" in entry["reason"]
    # evidence cites the segment by its real id
    assert {ref["source_id"] for ref in creative["evidence"]} == {
        "video-segment_02"
    }


def test_video_opener_without_funding(access):
    # case_34: the scope cap is $0, so nothing is funded; the target is
    # the first placement and the selector segment (4-7.8 s) wins
    creative, _ = _pipeline(access, _request("case_34"))
    entry = creative["entries"][0]
    assert entry["source_id"] == "video-segment_473"
    assert entry["reference"] == "00:04–00:07.8"
    assert "29 CTA clicks from 549 playbacks" in entry["reason"]


def test_copy_sentence_cites_catalog_copy(access):
    # case_636/637: the copy recommendation cites the ad's own copy
    for case_id in ("case_636", "case_637"):
        creative, _ = _pipeline(access, _request(case_id))
        entry = creative["entries"][0]
        assert entry["ad_variant_id"] == "ad_139"
        assert entry["source_id"] == "ad_139"
        assert "practice organization" in entry["reference"]


def test_peer_angle_is_idea_only(access):
    # case_33: the Meesho line is an idea, never a benchmark (D6)
    creative, _ = _pipeline(access, _request("case_33"))
    entry = creative["entries"][0]
    assert entry["ad_variant_id"] == "ad_85"
    assert "never set a benchmark" in entry["proposed_change"]
    refs = {ref["source_id"] for ref in creative["evidence"]}
    assert "ad_91" in refs  # the peer ad is cited as evidence


def test_isolate_claim_followup(access):
    # case_32: the follow-up changes only what the comparison varied
    creative, _ = _pipeline(access, _request("case_32"))
    entry = creative["entries"][0]
    assert entry["ad_variant_id"] == "ad_102"
    assert "holding every other element" in entry["proposed_change"]


def test_d18_rule_cites_the_limit_row(access):
    # a scored F9-style case: the creative requirement in ad_limits.reason
    # is restated with its limit-row id (D18)
    request = _request("case_115", "marketing_requests.csv")
    creative, _ = _pipeline(access, request)
    entry = creative["entries"][0]
    assert entry["source_id"].startswith("ad-limit_")
    assert entry["proposed_change"].startswith("Check the creative")
    refs = {ref["source_id"] for ref in creative["evidence"]}
    assert entry["source_id"] in refs


def test_no_creative_when_the_question_does_not_ask(access):
    creative, _ = _pipeline(access, _request("case_02"))
    assert creative["entries"] == []
    assert creative["evidence"] == []
