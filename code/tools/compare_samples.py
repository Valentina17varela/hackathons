"""Compare our sample run with dataset/sample_output.csv as SETS (FR-10).

python code/tools/compare_samples.py [--ours PATH] [--sample PATH]
    [--requests PATH]

Allocations compare by (ad, scope, amount); unallocated by exact value;
decision metrics by (ad, scope) with primary value/status and secondary
value/status/meets_limit. Comparisons compare as sets of (kind, ids,
key fields): ``analyzed`` by comparison id, ``proposed`` by its cost
fields (estimated cost, available balance, fits_budget). Creative
recommendations compare as sets of (ad_variant_id, source_id). Free
text (findings, decision rules, proposed changes) is never compared
byte-wise; the sample's wording is model-written and ours is
deterministic, so only the identity and the numbers are checked.
Prints one line per case: match or the diff. Exit code 0 when every
case matches, 1 otherwise. Order of entries and rationale wording are
not compared (the evaluator must not depend on order).
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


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


def _metrics_map(cell):
    entries = json.loads(cell)
    result = {}
    for entry in entries:
        primary = entry["primary"]
        secondary = entry["secondary"]
        result[(entry["ad_variant_id"], entry["scope"]["scope_id"])] = {
            "primary": (
                primary["name"],
                None if primary["value"] is None else Decimal(str(primary["value"])),
                primary["status"],
            ),
            "secondary": (
                secondary["name"],
                None
                if secondary["value"] is None
                else Decimal(str(secondary["value"])),
                secondary["status"],
                secondary["operator"],
                None
                if secondary["limit"] is None
                else Decimal(str(secondary["limit"])),
                secondary["meets_limit"],
            ),
        }
    return result


def _comparison_set(cell):
    """(kind, ids, key fields) for each comparison entry."""
    result = set()
    for entry in json.loads(cell):
        if entry.get("status") == "analyzed":
            result.add(
                (
                    "analyzed",
                    entry["comparison_id"],
                    tuple(entry.get("arms") or ()),
                )
            )
        else:
            result.add(
                (
                    "proposed",
                    entry.get("estimated_cost_usd"),
                    entry.get("available_for_test_usd"),
                    entry.get("fits_budget"),
                    entry.get("fits_deadline"),
                )
            )
    return result


def _creative_set(cell):
    """(ad_variant_id, source_id) for each creative recommendation."""
    return {
        (entry.get("ad_variant_id"), entry.get("source_id"))
        for entry in json.loads(cell)
    }


def _diff_case(ours, sample):
    """A list of human-readable diffs for one case (empty means a match)."""
    diffs = []
    ours_alloc = _alloc_set(ours["allocations_json"])
    sample_alloc = _alloc_set(sample["allocations_json"])
    if ours_alloc != sample_alloc:
        for entry in sorted(sample_alloc - ours_alloc):
            diffs.append("allocation missing: %s" % (entry,))
        for entry in sorted(ours_alloc - sample_alloc):
            diffs.append("allocation extra: %s" % (entry,))
    if Decimal(str(ours["unallocated_budget_usd"])) != Decimal(
        str(sample["unallocated_budget_usd"])
    ):
        diffs.append(
            "unallocated: ours %s, sample %s"
            % (ours["unallocated_budget_usd"], sample["unallocated_budget_usd"])
        )
    ours_metrics = _metrics_map(ours["decision_metrics_json"])
    sample_metrics = _metrics_map(sample["decision_metrics_json"])
    for key in sorted(set(ours_metrics) | set(sample_metrics)):
        if ours_metrics.get(key) != sample_metrics.get(key):
            diffs.append(
                "metrics %s: ours %r, sample %r"
                % (key, ours_metrics.get(key), sample_metrics.get(key))
            )
    ours_comparisons = _comparison_set(ours["comparisons_json"])
    sample_comparisons = _comparison_set(sample["comparisons_json"])
    if ours_comparisons != sample_comparisons:
        for entry in sorted(sample_comparisons - ours_comparisons, key=repr):
            diffs.append("comparison missing: %s" % (entry,))
        for entry in sorted(ours_comparisons - sample_comparisons, key=repr):
            diffs.append("comparison extra: %s" % (entry,))
    ours_creative = _creative_set(ours["creative_recommendations_json"])
    sample_creative = _creative_set(sample["creative_recommendations_json"])
    if ours_creative != sample_creative:
        for entry in sorted(sample_creative - ours_creative, key=repr):
            diffs.append("creative missing: %s" % (entry,))
        for entry in sorted(ours_creative - sample_creative, key=repr):
            diffs.append("creative extra: %s" % (entry,))
    return diffs


def main(argv=None):
    parser = argparse.ArgumentParser(description="Sample replay comparison")
    parser.add_argument("--ours", default=None, help="our output CSV path")
    parser.add_argument(
        "--sample",
        default=str(REPO / "dataset" / "sample_output.csv"),
    )
    parser.add_argument(
        "--requests",
        default=str(REPO / "dataset" / "sample_marketing_requests.csv"),
    )
    args = parser.parse_args(argv)

    ours_path = args.ours
    if ours_path is None:
        ours_path = tempfile.mkdtemp(prefix="samples_") + "/ours.csv"
        run = subprocess.run(
            [
                sys.executable,
                str(REPO / "code" / "main.py"),
                "--requests",
                args.requests,
                "--out",
                ours_path,
            ],
            capture_output=True,
            text=True,
        )
        if run.returncode != 0:
            sys.stderr.write(run.stderr)
            return 2

    def rows_by_id(path):
        with open(path, newline="", encoding="utf-8") as handle:
            return {
                row["case_id"]: row for row in csv.DictReader(handle)
            }

    ours = rows_by_id(ours_path)
    sample = rows_by_id(args.sample)
    if set(ours) != set(sample):
        print("case sets differ: %s" % (set(ours) ^ set(sample),))
        return 2

    mismatches = 0
    for case_id in sorted(sample):
        diffs = _diff_case(ours[case_id], sample[case_id])
        if diffs:
            mismatches += 1
            print("%s DIFF" % case_id)
            for diff in diffs:
                print("    %s" % diff)
        else:
            print("%s match" % case_id)
    print(
        "%d of %d cases match" % (len(sample) - mismatches, len(sample))
    )
    return 0 if mismatches == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
