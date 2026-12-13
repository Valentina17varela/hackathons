"""case_01 slice tests: pipeline output against dataset/sample_output.csv.

creative_recommendations_json and comparisons_json are [] in this slice
(known gap); they are compared neither here nor against the sample.
"""

from __future__ import annotations

import csv
import io
import json
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from agent import snapshots
from agent.data_access import DataAccess
from main import load_requests, process_request

REPO = Path(__file__).resolve().parents[2]
SAMPLE_REQUESTS = REPO / "dataset" / "sample_marketing_requests.csv"
SAMPLE_OUTPUT = REPO / "dataset" / "sample_output.csv"
NEW_AGENT_MODULES = [
    "snapshots.py",
    "metrics.py",
    "placements.py",
    "allocate.py",
    "contract.py",
]


def _sample_case01_row():
    with open(SAMPLE_OUTPUT, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if row["case_id"] == "case_01":
                return row
    raise AssertionError("case_01 row not found in sample_output.csv")


def _case01_request():
    for row in load_requests(SAMPLE_REQUESTS):
        if row["case_id"] == "case_01":
            return row
    raise AssertionError("case_01 not found in the sample requests")


def _alloc_set(cell):
    entries = json.loads(cell)
    return {
        (
            entry["ad_variant_id"],
            entry["scope"]["scope_id"],
            Decimal(str(entry["allocation_usd"])),
        )
        for entry in entries
    }


def _metrics_by_key(cell):
    entries = json.loads(cell)
    return {
        (entry["ad_variant_id"], entry["scope"]["scope_id"]): entry
        for entry in entries
    }


@pytest.fixture()
def case01_row(data_access):
    return process_request(_case01_request(), data_access)


# ----------------------------------------------------------------------
# pipeline (process_request) against the sample


def test_allocations_equal_sample_as_set(case01_row):
    ours = _alloc_set(case01_row["allocations_json"])
    sample = _alloc_set(_sample_case01_row()["allocations_json"])
    assert ours == sample
    assert ours == {
        ("ad_12", "scope_110", Decimal("55")),
        ("ad_13", "scope_29", Decimal("110")),
    }


def test_unallocated_budget_is_15(case01_row):
    assert Decimal(str(case01_row["unallocated_budget_usd"])) == Decimal("15")
    assert (
        Decimal(str(_sample_case01_row()["unallocated_budget_usd"])) == Decimal("15")
    )


def test_decision_metrics_equal_sample(case01_row):
    ours = _metrics_by_key(case01_row["decision_metrics_json"])
    sample = _metrics_by_key(_sample_case01_row()["decision_metrics_json"])
    assert set(ours) == set(sample)
    assert set(ours) == {
        ("ad_12", "scope_110"),
        ("ad_13", "scope_110"),
        ("ad_12", "scope_29"),
        ("ad_13", "scope_29"),
    }
    for key in sorted(sample):
        produced = ours[key]
        expected = sample[key]
        assert produced["primary"]["name"] == expected["primary"]["name"]
        assert produced["primary"]["value"] == expected["primary"]["value"]
        assert produced["primary"]["unit"] == expected["primary"]["unit"]
        assert produced["primary"]["status"] == expected["primary"]["status"]
        assert produced["secondary"]["name"] == expected["secondary"]["name"]
        assert produced["secondary"]["value"] == expected["secondary"]["value"]
        assert produced["secondary"]["unit"] == expected["secondary"]["unit"]
        assert produced["secondary"]["status"] == expected["secondary"]["status"]
        assert produced["secondary"]["operator"] == expected["secondary"]["operator"]
        assert produced["secondary"]["limit"] == expected["secondary"]["limit"]
        assert (
            produced["secondary"]["meets_limit"]
            == expected["secondary"]["meets_limit"]
        )


def test_seattle_text_secondary_is_pending(case01_row):
    entry = _metrics_by_key(case01_row["decision_metrics_json"])[("ad_12", "scope_29")]
    assert entry["secondary"]["status"] == "pending"
    assert entry["secondary"]["value"] is None
    assert entry["secondary"]["meets_limit"] is None
    assert entry["primary"]["status"] == "confirmed"
    assert entry["primary"]["value"] == 10


def test_no_post_cutoff_record_in_row(case01_row):
    for column, cell in case01_row.items():
        assert "secondary-report_05" not in str(cell), column


def test_row_is_contract_shaped(case01_row):
    # the private _threshold keys carry run-summary data only and are
    # never written by write_csv (it emits the HEADER columns)
    assert set(case01_row) - {"_threshold", "_threshold_dropped"} == {
        "case_id",
        "allocations_json",
        "unallocated_budget_usd",
        "decision_metrics_json",
        "creative_recommendations_json",
        "comparisons_json",
        "evidence_refs_json",
        "rationale",
    }
    assert case01_row["_threshold"] is None
    assert case01_row["_threshold_dropped"] == []
    assert case01_row["case_id"] == "case_01"
    assert json.loads(case01_row["creative_recommendations_json"]) == []
    assert json.loads(case01_row["comparisons_json"]) == []
    refs = json.loads(case01_row["evidence_refs_json"])
    assert refs and all(ref["source_id"] and ref["detail"] for ref in refs)
    assert "\n" not in case01_row["rationale"]
    assert case01_row["rationale"]


# ----------------------------------------------------------------------
# CLI


def test_cli_case01(tmp_path):
    out_path = tmp_path / "case01.csv"
    result = subprocess.run(
        [
            sys.executable,
            str(REPO / "code" / "main.py"),
            "--requests",
            str(SAMPLE_REQUESTS),
            "--out",
            str(out_path),
            "--cases",
            "case_01",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    text = out_path.read_text(encoding="utf-8")
    assert "\r" not in text
    assert "secondary-report_05" not in text
    with open(out_path, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 1
    assert rows[0]["case_id"] == "case_01"
    assert _alloc_set(rows[0]["allocations_json"]) == {
        ("ad_12", "scope_110", Decimal("55")),
        ("ad_13", "scope_29", Decimal("110")),
    }
    assert Decimal(str(rows[0]["unallocated_budget_usd"])) == Decimal("15")


def test_validate_output_runs_when_present(tmp_path):
    validator = REPO / "code" / "validate_output.py"
    if not validator.exists():
        pytest.skip("code/validate_output.py does not exist yet")
    out_path = tmp_path / "samples.csv"
    # the validator checks every case_id of the requests file, so run all
    # 37 sample requests, not a --cases subset
    result = subprocess.run(
        [
            sys.executable,
            str(REPO / "code" / "main.py"),
            "--requests",
            str(SAMPLE_REQUESTS),
            "--out",
            str(out_path),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    check = subprocess.run(
        [
            sys.executable,
            str(validator),
            "--output",
            str(out_path),
            "--requests",
            str(SAMPLE_REQUESTS),
        ],
        capture_output=True,
        text=True,
    )
    assert check.returncode == 0, check.stdout + check.stderr


# ----------------------------------------------------------------------
# module restrictions and the D29 TODO


def test_agent_modules_never_import_sqlite3():
    agent_dir = REPO / "code" / "agent"
    for path in sorted(agent_dir.rglob("*.py")):
        if path.name == "data_access.py":
            continue
        text = path.read_text(encoding="utf-8")
        assert "import sqlite3" not in text, path


def test_new_modules_no_network_imports():
    banned = re.compile(r"^\s*(import|from)\s+(urllib|socket|requests|http)\b", re.M)
    paths = [REPO / "code" / "agent" / name for name in NEW_AGENT_MODULES]
    paths.append(REPO / "code" / "main.py")
    for path in paths:
        text = path.read_text(encoding="utf-8")
        assert not banned.search(text), path


def test_pick_outcome_skips_dashboard_placeholder():
    rows = [
        {
            "report_id": "outcome-report_1",
            "event": "evt",
            "stage": "outcome",
            "count": 27,
            "reported_on": "2026-06-01",
            "settles_on": None,
            "measurement_definition": "Signed reconciled count",
        },
        {
            "report_id": "outcome-report_2",
            "event": "evt",
            "stage": "outcome",
            "count": 99,
            "reported_on": "2026-06-04",
            "settles_on": None,
            "measurement_definition": "Dashboard placeholder export",
        },
        {
            "report_id": "outcome-report_3",
            "event": "evt",
            "stage": "funnel",
            "count": 5,
            "reported_on": "2026-06-05",
            "settles_on": None,
            "measurement_definition": None,
        },
    ]
    picked = snapshots.pick_outcome(rows, "evt")
    assert picked["value"] == 27
    assert picked["status"] == "confirmed"
    assert picked["row"]["report_id"] == "outcome-report_1"


def test_pick_outcome_pending_when_count_is_null():
    rows = [
        {
            "report_id": "outcome-report_1",
            "event": "evt",
            "stage": "outcome",
            "count": None,
            "reported_on": "2026-06-05",
            "settles_on": "2026-06-08",
            "measurement_definition": None,
        }
    ]
    picked = snapshots.pick_outcome(rows, "evt")
    assert picked["value"] is None
    assert picked["status"] == "pending"


def test_pick_secondary_different_window_is_not_established():
    # D29: the metric name declares a 7-day reference window; the latest
    # row covers 14 days, so it is not established and never funded
    rows = [
        {
            "report_id": "secondary-report_1",
            "metric": "seven_day_uninstall_rate",
            "numerator": 1,
            "denominator": 20,
            "window_days": 7,
            "reported_on": "2026-06-01",
            "settles_on": None,
        },
        {
            "report_id": "secondary-report_2",
            "metric": "seven_day_uninstall_rate",
            "numerator": 2,
            "denominator": 20,
            "window_days": 14,
            "reported_on": "2026-06-05",
            "settles_on": None,
        },
    ]
    picked = snapshots.pick_secondary(
        rows[1:], "seven_day_uninstall_rate"  # only the 14-day row exists
    )
    assert picked["status"] == "unavailable"
    assert picked["value"] is None
    assert picked["row"]["report_id"] == "secondary-report_2"


def test_pick_secondary_shorter_window_is_partial():
    # D29: a shorter row is partial_window; a matching full-window row,
    # even an older one, is preferred
    rows = [
        {
            "report_id": "secondary-report_1",
            "metric": "seven_day_uninstall_rate",
            "numerator": 1,
            "denominator": 30,
            "window_days": 7,
            "reported_on": "2026-06-01",
            "settles_on": None,
        },
        {
            "report_id": "secondary-report_2",
            "metric": "seven_day_uninstall_rate",
            "numerator": 2,
            "denominator": 20,
            "window_days": 3,
            "reported_on": "2026-06-05",
            "settles_on": None,
        },
    ]
    partial = snapshots.pick_secondary(rows, "seven_day_uninstall_rate")
    assert partial["status"] == "confirmed"  # the 7-day row is preferred
    assert partial["row"]["report_id"] == "secondary-report_1"
    only_short = snapshots.pick_secondary(
        rows[1:], "seven_day_uninstall_rate"
    )
    assert only_short["status"] == "partial_window"
    assert only_short["value"] is None
