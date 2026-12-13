"""CLI-level tests for the per-case fallback and --strict (D36, FR-33)."""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _run(requests, out, extra=()):
    return subprocess.run(
        [
            sys.executable,
            str(REPO / "code" / "main.py"),
            "--requests",
            str(requests),
            "--out",
            str(out),
        ]
        + list(extra),
        capture_output=True,
        text=True,
    )


def test_full_run_writes_500_rows_and_passes_validator(tmp_path):
    out = tmp_path / "output.csv"
    result = _run(REPO / "dataset" / "marketing_requests.csv", out)
    assert result.returncode == 0, result.stderr
    with open(out, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 500
    case_ids = [row["case_id"] for row in rows]
    assert len(set(case_ids)) == 500
    for row in rows:
        for column in (
            "allocations_json",
            "decision_metrics_json",
            "creative_recommendations_json",
            "comparisons_json",
            "evidence_refs_json",
        ):
            json.loads(row[column])
    check = subprocess.run(
        [
            sys.executable,
            str(REPO / "code" / "validate_output.py"),
            "--output",
            str(out),
            "--requests",
            str(REPO / "dataset" / "marketing_requests.csv"),
        ],
        capture_output=True,
        text=True,
    )
    assert check.returncode == 0, check.stdout + check.stderr


def test_strict_fails_when_a_case_errors(tmp_path):
    # a malformed as_of makes the pipeline raise per case; strict mode
    # must fail the run and list the case with its error label
    import csv as csv_mod

    with open(
        REPO / "dataset" / "marketing_requests.csv", newline="", encoding="utf-8"
    ) as handle:
        reader = csv_mod.reader(handle)
        header = next(reader)
        row = dict(zip(header, next(reader)))
    # first scored row, but with a broken as_of and no detector trigger
    row["as_of"] = "not-a-date"
    row["question"] = "A plain optimization question."
    requests = tmp_path / "bad_requests.csv"
    with open(requests, "w", newline="", encoding="utf-8") as handle:
        writer = csv_mod.DictWriter(handle, fieldnames=header, lineterminator="\n")
        writer.writeheader()
        writer.writerow(row)
    out = tmp_path / "strict.csv"
    result = _run(requests, out, extra=("--strict",))
    assert result.returncode == 1
    assert row["case_id"] in result.stderr
    assert "error:" in result.stderr


def test_strict_passes_when_no_case_errors(tmp_path):
    # U10 pooling is implemented, so the full scored run has no error row
    out = tmp_path / "strict.csv"
    result = _run(
        REPO / "dataset" / "marketing_requests.csv",
        out,
        extra=("--strict",),
    )
    assert result.returncode == 0, result.stderr
    with open(out, newline="", encoding="utf-8") as handle:
        assert len(list(csv.DictReader(handle))) == 500
