"""CLI entry: run the deterministic cost_per_outcome slice.

python code/main.py --requests dataset/sample_marketing_requests.csv \
    --out /tmp/case01.csv --cases case_01
"""

from __future__ import annotations

import argparse
import csv
import sys
from decimal import Decimal
from pathlib import Path

from agent.allocate import allocate
from agent.contract import build_row, write_csv
from agent.data_access import DataAccess
from agent.placements import build_placements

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
    """Deterministic cost_per_outcome pipeline for one request row."""
    placements = build_placements(access, request)
    allocation = allocate(placements, request)
    return build_row(request, placements, allocation)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Deterministic cost_per_outcome allocation slice"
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
    try:
        rows = [process_request(row, access) for row in requests]
    finally:
        access.close()
    write_csv(args.out, rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
