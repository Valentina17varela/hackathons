"""Tests for code/validate_output.py (contract checks C01-C20).

Every bad-row test starts from dataset/sample_output.csv and mutates one
row so exactly one family of checks should fire; the assertions name the
expected check ID rather than requiring it to be the only failure.

The dataset .sqlite files are used read-only (C08, C09, C15, C16). The
autouse fixture in conftest.py verifies they are unchanged.
"""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from pathlib import Path

import pytest

import validate_output as vo

REPO = Path(__file__).resolve().parents[2]
SAMPLE_OUT = REPO / "dataset" / "sample_output.csv"
SAMPLE_REQ = REPO / "dataset" / "sample_marketing_requests.csv"
DATASET = REPO / "dataset"
VALIDATOR = REPO / "code" / "validate_output.py"

CASE_ID, ALLOCATIONS, UNALLOCATED, METRICS, CREATIVE, COMPARISONS, EVIDENCE, RATIONALE = (
    range(8)
)


def read_sample_rows():
    text = SAMPLE_OUT.read_text(encoding="utf-8")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [list(row) for row in csv.reader(lines[1:])]


def write_csv(path, rows, header=None):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow((header or vo.HEADER).split(","))
        writer.writerows(rows)
    return path


def validate_rows(tmp_path, rows, requests=SAMPLE_REQ, header=None, check_order=False):
    out = write_csv(tmp_path / "output.csv", rows, header)
    return vo.validate(
        out, requests, check_order=check_order, dataset_dir=DATASET
    )


def find_row(rows, case_id):
    matches = [row for row in rows if row[CASE_ID] == case_id]
    assert matches, "case %s not in the sample output" % case_id
    return matches[0]


def checks(failures):
    return sorted({failure.check for failure in failures})


def dump(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def row_with(row, **cells):
    """Copy of a sample row with some cells replaced by JSON values."""
    copied = list(row)
    for column, value in cells.items():
        index = {"allocations": ALLOCATIONS, "metrics": METRICS, "creative": CREATIVE,
                 "comparisons": COMPARISONS, "evidence": EVIDENCE,
                 "unallocated": UNALLOCATED, "rationale": RATIONALE}[column]
        copied[index] = value if isinstance(value, str) else dump(value)
    return copied


def requests_subset(tmp_path, case_ids):
    """A requests file holding only the named sample cases, order preserved."""
    with open(SAMPLE_REQ, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames
        wanted = [row for row in reader if row["case_id"] in case_ids]
    path = tmp_path / "requests.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(wanted)
    return path


def sorted_metrics(row):
    entries = json.loads(row[METRICS])
    entries.sort(
        key=lambda item: (
            vo.natural_number(item["ad_variant_id"]),
            vo.natural_number(item["scope"]["scope_id"]),
        )
    )
    return entries


# ---------------------------------------------------------------- good files

def test_sample_output_passes(tmp_path):
    failures = validate_rows(tmp_path, read_sample_rows())
    assert failures == []


def test_sample_with_check_order_fails_only_c20(tmp_path):
    failures = validate_rows(tmp_path, read_sample_rows(), check_order=True)
    assert checks(failures) == ["C20"]
    assert len(failures) == 32  # calibration: 32 of 37 sample rows are unsorted


def test_sorted_single_row_passes_check_order(tmp_path):
    rows = read_sample_rows()
    row = find_row(rows, "case_01")
    good = row_with(row, metrics=sorted_metrics(row))
    request = requests_subset(tmp_path, {"case_01"})
    assert validate_rows(tmp_path, [good], requests=request, check_order=True) == []

    bad = row_with(row, metrics=json.loads(row[METRICS]))
    failures = validate_rows(tmp_path, [bad], requests=request, check_order=True)
    assert checks(failures) == ["C20"]


def test_cli_exit_codes(tmp_path):
    ok = subprocess.run(
        [sys.executable, str(VALIDATOR), "--output", str(SAMPLE_OUT),
         "--requests", str(SAMPLE_REQ)],
        cwd=str(REPO), capture_output=True, text=True,
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "OK" in ok.stdout

    rows = read_sample_rows()
    rows[0][UNALLOCATED] = "16"  # breaks C10 for case_01
    bad = write_csv(tmp_path / "bad.csv", rows)
    result = subprocess.run(
        [sys.executable, str(VALIDATOR), "--output", str(bad),
         "--requests", str(SAMPLE_REQ)],
        cwd=str(REPO), capture_output=True, text=True,
    )
    assert result.returncode == 1
    assert "FAIL C10 case_01" in result.stdout


# ---------------------------------------------------------------- file shape

def test_missing_column(tmp_path):
    rows = read_sample_rows()
    failures = validate_rows(tmp_path, rows, header=vo.HEADER.replace(",rationale", ""))
    assert "C02" in checks(failures)


def test_crlf_line_endings(tmp_path):
    rows = read_sample_rows()
    path = tmp_path / "output.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\r\n")
        writer.writerow(vo.HEADER.split(","))
        writer.writerows(rows)
    failures = vo.validate(path, SAMPLE_REQ, dataset_dir=DATASET)
    assert "C01" in checks(failures)


def test_bom(tmp_path):
    rows = read_sample_rows()
    path = tmp_path / "output.csv"
    path.write_bytes(
        b"\xef\xbb\xbf" + write_csv(tmp_path / "plain.csv", rows).read_bytes()
    )
    failures = vo.validate(path, SAMPLE_REQ, dataset_dir=DATASET)
    assert "C01" in checks(failures)


def test_duplicate_case_id(tmp_path):
    rows = read_sample_rows()
    twin = list(rows[0])
    twin[RATIONALE] = twin[RATIONALE] + " twin"  # not byte-identical: C04 only
    failures = validate_rows(tmp_path, rows + [twin])
    assert "C04" in checks(failures)


def test_row_order_does_not_follow_requests(tmp_path):
    rows = read_sample_rows()
    shuffled = [rows[1], rows[0]] + rows[2:]
    failures = validate_rows(tmp_path, shuffled)
    assert "C19" in checks(failures)


def test_identical_duplicate_row(tmp_path):
    rows = read_sample_rows()
    failures = validate_rows(tmp_path, rows + [list(rows[0])])
    assert "C19" in checks(failures)
    assert any("identical" in failure.message for failure in failures)


# ---------------------------------------------------------------- allocations

def test_budget_does_not_reconcile(tmp_path):
    rows = read_sample_rows()
    rows[0][UNALLOCATED] = "16"  # 55 + 110 + 16 != 180
    failures = validate_rows(tmp_path, rows)
    assert checks(failures) == ["C10"]
    assert failures[0].case_id == "case_01"


def test_ineligible_scope_funded(tmp_path):
    rows = read_sample_rows()
    row = find_row(rows, "case_02")  # scope_35: case_02, eligible = 0, deliveries exist
    allocations = json.loads(row[ALLOCATIONS])
    allocations[0]["scope"]["scope_id"] = "scope_35"
    rows[rows.index(row)] = row_with(row, allocations=allocations)
    failures = validate_rows(tmp_path, rows)
    c08 = [failure for failure in failures if failure.check == "C08"]
    assert c08 and any("not eligible" in failure.message for failure in c08)


def test_repeated_ad_scope_allocation(tmp_path):
    rows = read_sample_rows()
    row = find_row(rows, "case_01")
    allocations = json.loads(row[ALLOCATIONS])
    allocations[0]["allocation_usd"] = 27.5  # 27.5 + 27.5 = 55 keeps budget and caps
    allocations = [allocations[0], dict(allocations[0])]
    rows[rows.index(row)] = row_with(row, allocations=allocations, unallocated="70")
    failures = validate_rows(tmp_path, rows)
    assert "C07" in checks(failures)


def test_over_ad_cap_in_effect(tmp_path):
    rows = read_sample_rows()
    row = find_row(rows, "case_01")  # ad-limit_01: ad_12 in scope_110 capped at 55
    allocations = json.loads(row[ALLOCATIONS])
    for item in allocations:
        if item["ad_variant_id"] == "ad_12":
            item["allocation_usd"] = 56  # scope_110 cap is 70, so only the ad cap binds
    rows[rows.index(row)] = row_with(row, allocations=allocations, unallocated="14")
    failures = validate_rows(tmp_path, rows)
    c09 = [failure for failure in failures if failure.check == "C09"]
    assert c09 and any("ad cap" in failure.message for failure in c09)


def test_over_scope_cap(tmp_path):
    rows = read_sample_rows()
    row = find_row(rows, "case_01")  # scope_29 cap is 110 and ad_13 gets exactly 110
    allocations = json.loads(row[ALLOCATIONS])
    for item in allocations:
        if item["scope"]["scope_id"] == "scope_29":
            item["allocation_usd"] = 111
    rows[rows.index(row)] = row_with(row, allocations=allocations, unallocated="14")
    failures = validate_rows(tmp_path, rows)
    c09 = [failure for failure in failures if failure.check == "C09"]
    assert c09 and any("scope cap" in failure.message for failure in c09)


# ---------------------------------------------------------------- JSON cells

@pytest.mark.parametrize("cell", ['{"a": 1}', "null", '"text"', "0"])
def test_non_array_json_cell(tmp_path, cell):
    rows = read_sample_rows()
    rows[0][CREATIVE] = cell
    failures = validate_rows(tmp_path, rows)
    assert checks(failures) == ["C05"]
    assert failures[0].case_id == "case_01"


def test_non_compact_json_cell(tmp_path):
    rows = read_sample_rows()
    row = find_row(rows, "case_01")
    entries = json.loads(row[EVIDENCE])
    rows[rows.index(row)] = row_with(
        row, evidence=json.dumps(entries)  # default separators: not compact
    )
    failures = validate_rows(tmp_path, rows)
    assert "C06" in checks(failures)


# ---------------------------------------------------------------- metrics

def test_bad_status(tmp_path):
    rows = read_sample_rows()
    row = find_row(rows, "case_01")
    metrics = json.loads(row[METRICS])
    metrics[0]["primary"]["status"] = "settled"
    rows[rows.index(row)] = row_with(row, metrics=metrics)
    failures = validate_rows(tmp_path, rows)
    assert "C12" in checks(failures)


def test_meets_limit_true_with_pending_secondary(tmp_path):
    rows = read_sample_rows()
    row = find_row(rows, "case_01")
    metrics = json.loads(row[METRICS])
    for entry in metrics:
        if entry["secondary"]["status"] == "pending":
            entry["secondary"]["meets_limit"] = True
            break
    else:
        pytest.fail("case_01 has no pending secondary to corrupt")
    rows[rows.index(row)] = row_with(row, metrics=metrics)
    failures = validate_rows(tmp_path, rows)
    assert "C12" in checks(failures)


def test_primary_name_not_the_request_objective(tmp_path):
    rows = read_sample_rows()
    row = find_row(rows, "case_01")
    metrics = json.loads(row[METRICS])
    metrics[0]["primary"]["name"] = "cost_per_order"
    rows[rows.index(row)] = row_with(row, metrics=metrics)
    failures = validate_rows(tmp_path, rows)
    assert "C12" in checks(failures)


def test_metrics_entry_missing_required_key(tmp_path):
    rows = read_sample_rows()
    row = find_row(rows, "case_01")
    metrics = json.loads(row[METRICS])
    del metrics[0]["secondary"]["limit"]
    rows[rows.index(row)] = row_with(row, metrics=metrics)
    failures = validate_rows(tmp_path, rows)
    assert "C11" in checks(failures)


def test_funded_placement_without_passing_metrics(tmp_path):
    rows = read_sample_rows()
    row = find_row(rows, "case_01")  # ad_12 in scope_110 is funded at 55
    metrics = json.loads(row[METRICS])
    for entry in metrics:
        if entry["ad_variant_id"] == "ad_12" and entry["scope"]["scope_id"] == "scope_110":
            entry["secondary"]["meets_limit"] = False
    rows[rows.index(row)] = row_with(row, metrics=metrics)
    failures = validate_rows(tmp_path, rows)
    assert "C13" in checks(failures)


# ---------------------------------------------------------------- other cells

def test_creative_entry_missing_element(tmp_path):
    rows = read_sample_rows()
    row = find_row(rows, "case_01")
    creative = json.loads(row[CREATIVE])
    del creative[0]["element"]
    rows[rows.index(row)] = row_with(row, creative=creative)
    failures = validate_rows(tmp_path, rows)
    assert "C14" in checks(failures)


def test_proposed_comparison_without_decision_rule(tmp_path):
    rows = read_sample_rows()
    row = find_row(rows, "case_01")
    comparisons = json.loads(row[COMPARISONS])
    for entry in comparisons:
        if entry["status"] == "proposed":
            del entry["decision_rule"]
    rows[rows.index(row)] = row_with(row, comparisons=comparisons)
    failures = validate_rows(tmp_path, rows)
    assert "C15" in checks(failures)


def test_analyzed_comparison_id_not_in_ab_tests(tmp_path):
    rows = read_sample_rows()
    row = find_row(rows, "case_01")
    comparisons = json.loads(row[COMPARISONS])
    for entry in comparisons:
        if entry["status"] == "analyzed":
            entry["comparison_id"] = "ab-test_999"
    rows[rows.index(row)] = row_with(row, comparisons=comparisons)
    failures = validate_rows(tmp_path, rows)
    assert "C15" in checks(failures)


def test_unknown_evidence_source(tmp_path):
    rows = read_sample_rows()
    row = find_row(rows, "case_01")
    evidence = json.loads(row[EVIDENCE])
    evidence.append({"source_id": "bogus_99", "detail": "not a record"})
    rows[rows.index(row)] = row_with(row, evidence=evidence)
    failures = validate_rows(tmp_path, rows)
    assert "C16" in checks(failures)


def test_post_cutoff_evidence_source(tmp_path):
    rows = read_sample_rows()
    row = find_row(rows, "case_01")  # as_of 2026-06-05
    evidence = json.loads(row[EVIDENCE])
    evidence.append(
        {"source_id": "secondary-report_05", "detail": "reported 2026-06-08, too late"}
    )
    rows[rows.index(row)] = row_with(row, evidence=evidence)
    failures = validate_rows(tmp_path, rows)
    c16 = [failure for failure in failures if failure.check == "C16"]
    assert c16 and any("after as_of" in failure.message for failure in c16)


def test_rationale_with_newline(tmp_path):
    rows = read_sample_rows()
    rows[0][RATIONALE] = "line one\nline two"
    failures = validate_rows(tmp_path, rows)
    assert "C17" in checks(failures)


@pytest.mark.parametrize("text", ["1.5e1", "15.0"])
def test_unallocated_money_format(tmp_path, text):
    rows = read_sample_rows()
    rows[0][UNALLOCATED] = text  # both equal 15, so C10 still reconciles
    failures = validate_rows(tmp_path, rows)
    assert "C18" in checks(failures)
