"""CLI entry: run the deterministic allocation pipeline (D36 fallback).

python code/main.py --requests dataset/marketing_requests.csv --out output.csv
"""

from __future__ import annotations

import argparse
import csv
import sys
import traceback
from collections import Counter
from decimal import Decimal
from pathlib import Path

from agent.allocate import allocate
from agent.comparisons import build_comparisons
from agent.contract import build_row, write_csv
from agent.creative import build_creative
from agent.data_access import DataAccess
from agent.fallbacks import (
    UnsupportedFamily,
    detect_unsupported,
    fallback_row,
)
from agent.placements import build_placements
from agent.question_parse import parse as parse_question

# money columns of the request file; mirrors agent.data_access
_MONEY_COLUMNS = (
    "budget_usd",
    "outcome_value_usd",
    "incentive_cost_usd",
    "secondary_limit_pct",
)


def _money(text):
    if text is None or text == "":
        return None
    return Decimal(text)


def load_requests(path):
    """Request rows as dicts in file order, money columns as Decimal."""
    with open(path, newline="", encoding="utf-8") as handle:
        rows = []
        for raw in csv.DictReader(handle):
            row = dict(raw)
            for column in _MONEY_COLUMNS:
                if column in row:
                    row[column] = _money(row[column])
            rows.append(row)
    return rows


def process_request(request, access):
    """Deterministic allocation pipeline for one request row."""
    parsed = parse_question(request)
    placements = build_placements(access, request, parsed)
    allocation = allocate(placements, request, parsed)
    comparisons = build_comparisons(access, request, placements, allocation, parsed)
    creative = build_creative(access, request, placements, allocation, comparisons)
    return build_row(request, placements, allocation, comparisons, creative)


def _run_summary(requests, rows, fallback_labels):
    """Per-family fallback counts and per-objective support counts."""
    lines = ["family count"]
    families = Counter(
        label for label in fallback_labels if label is not None
    )
    for label in sorted(families):
        lines.append("  %s %d" % (label, families[label]))
    lines.append("objective count")
    objectives = Counter()
    for request, label in zip(requests, fallback_labels):
        if label is None:
            objectives[request["objective"]] += 1
        else:
            objectives["fallback"] += 1
    for objective in sorted(objectives):
        lines.append("  %s %d" % (objective, objectives[objective]))
    # D16/FR-14: report whether the "at least N confirmed outcomes"
    # threshold ever removed an otherwise fundable placement
    with_threshold = [
        row for row in rows if row.get("_threshold") is not None
    ]
    changed = [row for row in with_threshold if row.get("_threshold_dropped")]
    lines.append(
        "min_confirmed_outcomes threshold present in %d cases, "
        "changed the allocation in %d"
        % (len(with_threshold), len(changed))
    )
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Deterministic marketing allocation pipeline"
    )
    parser.add_argument("--requests", required=True, help="request CSV path")
    parser.add_argument("--out", required=True, help="output CSV path")
    parser.add_argument(
        "--cases", default=None, help="comma-separated case_id list (default: all)"
    )
    parser.add_argument(
        "--dataset",
        default=None,
        help="dataset directory (default: <repo>/dataset)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="fail the run if any case ends in an 'error:' fallback",
    )
    args = parser.parse_args(argv)

    dataset = args.dataset or (Path(__file__).resolve().parents[1] / "dataset")
    requests = load_requests(args.requests)
    if args.cases:
        wanted = {case.strip() for case in args.cases.split(",") if case.strip()}
        known = {row["case_id"] for row in requests}
        missing = sorted(wanted - known)
        if missing:
            parser.error("unknown case ids: %s" % ", ".join(missing))
        requests = [row for row in requests if row["case_id"] in wanted]

    access = DataAccess(dataset)
    rows = []
    fallback_labels = []
    errors = []
    try:
        for request in requests:
            label = detect_unsupported(request)
            if label is not None:
                row = fallback_row(request, label)
            else:
                try:
                    row = process_request(request, access)
                except UnsupportedFamily as unsupported:
                    label = unsupported.label
                    row = fallback_row(request, label)
                except Exception as failure:  # per-case isolation (NFR-08 is the
                    # strict mode; the default keeps the run alive (D36)
                    traceback.print_exc(file=sys.stderr)
                    label = "error:%s" % (type(failure).__name__,)
                    errors.append((request["case_id"], label))
                    row = fallback_row(request, label)
            rows.append(row)
            fallback_labels.append(label)
    finally:
        access.close()
    write_csv(args.out, rows)

    print(_run_summary(requests, rows, fallback_labels))
    if errors:
        sys.stderr.write(
            "cases that failed with an error: %s\n"
            % (", ".join("%s (%s)" % pair for pair in errors),)
        )
    if args.strict and errors:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
