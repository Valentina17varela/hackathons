"""Contract validator for output.csv (docs/decisions.md section 5, checks C01-C20).

CLI:
    python code/validate_output.py --output <csv> --requests <csv> [--check-order] [--dataset DIR]

The expected case_ids (and their order) come from the requests file. The
dataset directory (default ``dataset/``) supplies the SQLite lookups behind
C08, C09 and C16; those checks are skipped, with a warning, when the
directory is missing. Exit 0 when every check passes, 1 otherwise; each
failed check is printed with its case_id.

Rules implemented here: C01-C20 of section 5, D5 (extra keys allowed in
metric and creative entries), D7 (budget arithmetic, Decimal-exact),
D1 (ad cap in effect at as_of) and U12 (natural sort order, only under
--check-order because the 37 samples are not sorted that way).

Python 3.9, standard library only.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sqlite3
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Dict, List, Optional, Tuple

HEADER = (
    "case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,"
    "creative_recommendations_json,comparisons_json,evidence_refs_json,rationale"
)
JSON_COLUMNS = (
    "allocations_json",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
)
METRIC_STATUSES = {"confirmed", "pending", "unavailable", "partial_window", "projected"}
NULL_MEETS_LIMIT_STATUSES = {"pending", "unavailable", "partial_window"}
FUNDABLE_PRIMARY_STATUSES = {"confirmed", "projected"}
REQUEST_COLUMNS = (
    "case_id",
    "campaign_id",
    "as_of",
    "budget_usd",
    "objective",
    "secondary_metric",
    "secondary_operator",
    "secondary_limit_pct",
)
COLUMNS = HEADER.split(",")

# C16 source families: existence query and latest-date query (None when the
# family carries no reporting date). All queries are literals; IDs are bound
# parameters.
FAMILY_QUERIES = {
    "scope": ("select count(*) from case_scopes where scope_id = ?", None),
    "ad": ("select count(*) from ads where ad_id = ?", None),
    "delivery": (
        "select count(*) from delivery_report where delivery_id = ?",
        "select max(delivery_date) from delivery_report where delivery_id = ?",
    ),
    "outcome-report": (
        "select count(*) from outcome_reports where report_id = ?",
        "select max(reported_on) from outcome_reports where report_id = ?",
    ),
    "secondary-report": (
        "select count(*) from secondary_reports where report_id = ?",
        "select max(reported_on) from secondary_reports where report_id = ?",
    ),
    "ab-test": (
        "select count(*) from ab_tests where comparison_id = ?",
        "select max(reported_on) from ab_tests where comparison_id = ?",
    ),
    "video-segment": (
        "select count(*) from video_segment_metrics where segment_report_id = ?",
        "select max(reported_on) from video_segment_metrics where segment_report_id = ?",
    ),
    "ad-limit": (
        "select count(*) from ad_limits where limit_id = ?",
        "select reported_on, effective_on from ad_limits where limit_id = ?",
    ),
}
FAMILY_TABLE = {
    "scope": "case_scopes",
    "ad": "ads",
    "delivery": "delivery_report",
    "outcome-report": "outcome_reports",
    "secondary-report": "secondary_reports",
    "ab-test": "ab_tests",
    "video-segment": "video_segment_metrics",
    "ad-limit": "ad_limits",
}

_ID_RE = re.compile(r"^(?P<prefix>[A-Za-z][A-Za-z-]*)_(?P<num>\d+)$")


class Failure:
    """One failed check, tied to a case when the check is row-level."""

    def __init__(self, check: str, case_id: Optional[str], message: str) -> None:
        self.check = check
        self.case_id = case_id
        self.message = message

    def __repr__(self) -> str:
        if self.case_id:
            return "%s %s: %s" % (self.check, self.case_id, self.message)
        return "%s: %s" % (self.check, self.message)


def natural_number(text: str) -> int:
    """Trailing digits of an ID such as ad_2 / ad_12 / scope_110, for U12 order."""
    match = re.search(r"(\d+)$", text)
    return int(match.group(1)) if match else -1


def _reject_constant(name: str):
    raise ValueError("%s is not allowed in JSON cells" % name)


def load_json_cell(cell: str) -> Tuple[Optional[object], Optional[str]]:
    """Parse one _json cell; return (value, error message)."""
    try:
        return json.loads(cell, parse_constant=_reject_constant), None
    except ValueError as exc:
        return None, str(exc)


def is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def as_decimal(value: object) -> Optional[Decimal]:
    """Exact Decimal for a JSON/CSV number; None when not usable."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return dec if dec.is_finite() else None


def compact(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


class Dataset:
    """Read-only lookups over dataset/*.sqlite for C08, C09 and C16."""

    DB_NAMES = (
        "ab_tests",
        "ad_limits",
        "ads",
        "case_scopes",
        "delivery_report",
        "outcome_reports",
        "secondary_reports",
        "video_segment_metrics",
    )

    def __init__(self, root: Path) -> None:
        self.root = root
        self.available = all((root / (name + ".sqlite")).exists() for name in self.DB_NAMES)
        self._conns = {}
        self._scopes_by_case = {}
        self._ads = None
        self._delivery_pairs = None
        self._ad_limits = {}
        self._source_counts = {}
        self._source_dates = {}
        self._ab_test_ids = None

    def conn(self, name: str) -> sqlite3.Connection:
        if name not in self._conns:
            self._conns[name] = sqlite3.connect(
                "file:%s?mode=ro" % (self.root / (name + ".sqlite")), uri=True
            )
        return self._conns[name]

    def scopes(self, case_id: str) -> Dict[str, Tuple[int, Optional[float]]]:
        """scope_id -> (eligible, max_spend_usd) for one case's scopes."""
        if case_id not in self._scopes_by_case:
            rows = self.conn("case_scopes").execute(
                "select scope_id, eligible, max_spend_usd from case_scopes"
                " where case_id = ?",
                (case_id,),
            ).fetchall()
            self._scopes_by_case[case_id] = {
                scope: (eligible, cap) for scope, eligible, cap in rows
            }
        return self._scopes_by_case[case_id]

    def ad(self, ad_id: str) -> Optional[Tuple[str, str]]:
        """ad_id -> (campaign_id, ad_source)."""
        if self._ads is None:
            self._ads = {
                ad: (campaign, source)
                for ad, campaign, source in self.conn("ads").execute(
                    "select ad_id, campaign_id, ad_source from ads"
                )
            }
        return self._ads.get(ad_id)

    def has_delivery(self, scope_id: str, ad_id: str) -> bool:
        if self._delivery_pairs is None:
            self._delivery_pairs = set(
                self.conn("delivery_report").execute(
                    "select distinct scope_id, ad_id from delivery_report"
                )
            )
        return (scope_id, ad_id) in self._delivery_pairs

    def ad_cap(self, scope_id: str, ad_id: str, as_of: str) -> Optional[Decimal]:
        """Cap in effect at as_of for one (scope, ad): latest effective row with
        reported_on <= as_of and effective_on <= as_of (D1); never summed."""
        key = (scope_id, ad_id)
        if key not in self._ad_limits:
            self._ad_limits[key] = self.conn("ad_limits").execute(
                "select effective_on, reported_on, max_spend_usd from ad_limits"
                " where scope_id = ? and ad_id = ?",
                key,
            ).fetchall()
        in_effect = [
            (effective, reported, cap)
            for effective, reported, cap in self._ad_limits[key]
            if reported is not None
            and effective is not None
            and reported <= as_of
            and effective <= as_of
        ]
        if not in_effect:
            return None
        latest = max(in_effect, key=lambda row: (row[0], row[1]))
        if latest[2] is None:
            return None
        return Decimal(str(latest[2]))

    def ab_test_exists(self, comparison_id: str) -> bool:
        if self._ab_test_ids is None:
            self._ab_test_ids = {
                row[0]
                for row in self.conn("ab_tests").execute(
                    "select distinct comparison_id from ab_tests"
                )
            }
        return comparison_id in self._ab_test_ids

    def source_problem(self, source_id: str, as_of: str) -> Optional[str]:
        """C16: None when the source exists and is not post-cutoff."""
        match = _ID_RE.match(source_id)
        if not match:
            return "source_id %r is not a dataset ID" % source_id
        prefix = match.group("prefix")
        if prefix == "case":
            return None  # case_ IDs are checked against the requests set by the caller
        if prefix not in FAMILY_QUERIES:
            return "unknown source family in %r" % source_id
        exists_sql, date_sql = FAMILY_QUERIES[prefix]
        if (prefix, source_id) not in self._source_counts:
            self._source_counts[(prefix, source_id)] = self.conn(
                FAMILY_TABLE[prefix]
            ).execute(exists_sql, (source_id,)).fetchone()[0]
        if not self._source_counts[(prefix, source_id)]:
            return "source_id %r not found in %s" % (source_id, FAMILY_TABLE[prefix])
        if prefix in ("scope", "ad"):
            return None  # no reporting date
        if (prefix, source_id) not in self._source_dates:
            self._source_dates[(prefix, source_id)] = self.conn(
                FAMILY_TABLE[prefix]
            ).execute(date_sql, (source_id,)).fetchall()
        rows = self._source_dates[(prefix, source_id)]
        if prefix == "ad-limit":
            for reported, effective in rows:
                if reported is not None and reported > as_of:
                    return "limit %r is reported %s, after as_of %s" % (
                        source_id,
                        reported,
                        as_of,
                    )
                if effective is not None and effective > as_of:
                    return "limit %r is effective %s, after as_of %s" % (
                        source_id,
                        effective,
                        as_of,
                    )
            return None
        latest = rows[0][0] if rows else None
        if latest is not None and latest > as_of:
            return "source %r is reported %s, after as_of %s" % (source_id, latest, as_of)
        return None


def load_requests(path: Path) -> Tuple[List[str], Dict[str, dict]]:
    """Ordered case_ids and per-case fields from the requests file."""
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in REQUEST_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise SystemExit("requests file is missing columns: %s" % ", ".join(missing))
        order, requests_by_id = [], {}
        for row in reader:
            case_id = row["case_id"]
            if case_id in requests_by_id:
                raise SystemExit("duplicate case_id in requests file: %s" % case_id)
            order.append(case_id)
            requests_by_id[case_id] = row
    return order, requests_by_id


def check_row(
    row: List[str],
    requests_by_id: Dict[str, dict],
    dataset: Optional[Dataset],
    failures: List[Failure],
) -> None:
    """Row-level checks C05-C18 for one data row of output.csv."""
    case_id = row[0]
    request = requests_by_id.get(case_id)
    as_of = request["as_of"] if request else ""
    budget = as_decimal(request["budget_usd"]) if request else None
    cells = dict(zip(COLUMNS, row))

    parsed = {}
    for column in JSON_COLUMNS:
        value, error = load_json_cell(cells[column])
        if error is not None:
            failures.append(
                Failure("C05", case_id, "%s is not valid JSON: %s" % (column, error))
            )
            parsed[column] = None
            continue
        if not isinstance(value, list):
            failures.append(Failure("C05", case_id, "%s is not a JSON array" % column))
            parsed[column] = None
            continue
        if any(not isinstance(item, dict) for item in value):
            failures.append(
                Failure("C05", case_id, "%s has an element that is not an object" % column)
            )
            parsed[column] = None
            continue
        if compact(value) != cells[column]:
            failures.append(
                Failure("C06", case_id, "%s is not compact canonical JSON" % column)
            )
        parsed[column] = value

    allocations = parsed["allocations_json"] or []
    metrics = parsed["decision_metrics_json"] or []
    creative = parsed["creative_recommendations_json"] or []
    comparisons = parsed["comparisons_json"] or []
    evidence = parsed["evidence_refs_json"] or []

    # C07 allocation shape + no repeated (ad, scope)
    allocation_amounts = []
    pairs_seen = []
    for item in allocations:
        if set(item) != {"ad_variant_id", "scope", "allocation_usd"}:
            failures.append(
                Failure(
                    "C07",
                    case_id,
                    "allocation keys are %s, expected exactly"
                    " ad_variant_id, scope, allocation_usd" % sorted(item),
                )
            )
            continue
        ad = item["ad_variant_id"]
        scope = item["scope"]
        amount = item["allocation_usd"]
        if not isinstance(ad, str):
            failures.append(
                Failure("C07", case_id, "ad_variant_id is not a string: %r" % (ad,))
            )
            continue
        if (
            not isinstance(scope, dict)
            or set(scope) != {"scope_id"}
            or not isinstance(scope.get("scope_id"), str)
        ):
            failures.append(
                Failure(
                    "C07",
                    case_id,
                    "allocation scope must be an object with a string scope_id,"
                    " got %r" % (scope,),
                )
            )
            continue
        if not is_number(amount) or amount <= 0:
            failures.append(
                Failure(
                    "C07",
                    case_id,
                    "allocation_usd for %s is not a number > 0: %r" % (ad, amount),
                )
            )
            continue
        pair = (ad, scope["scope_id"])
        if pair in pairs_seen:
            failures.append(
                Failure("C07", case_id, "repeated allocation for (%s, %s)" % pair)
            )
            continue
        pairs_seen.append(pair)
        allocation_amounts.append((pair, as_decimal(amount)))
        if "e" in compact(amount).lower():
            failures.append(
                Failure("C18", case_id, "allocation_usd for %s uses an exponent" % (ad,))
            )

    # C08 eligibility / C09 caps
    scope_totals = {}
    pair_totals = {}
    for (ad, scope_id), amount in allocation_amounts:
        scope_totals[scope_id] = scope_totals.get(scope_id, Decimal("0")) + amount
        pair_totals[(scope_id, ad)] = pair_totals.get((scope_id, ad), Decimal("0")) + amount
    if dataset is not None and dataset.available and request is not None:
        scopes = dataset.scopes(case_id)
        for (ad, scope_id), _amount in allocation_amounts:
            if scope_id not in scopes:
                failures.append(
                    Failure(
                        "C08",
                        case_id,
                        "funded scope %s does not belong to the case" % scope_id,
                    )
                )
            elif scopes[scope_id][0] != 1:
                failures.append(
                    Failure("C08", case_id, "funded scope %s is not eligible" % scope_id)
                )
            ad_row = dataset.ad(ad)
            if ad_row is None:
                failures.append(
                    Failure("C08", case_id, "funded ad %s does not exist" % ad)
                )
            elif ad_row[0] != request["campaign_id"]:
                failures.append(
                    Failure(
                        "C08",
                        case_id,
                        "funded ad %s belongs to campaign %s, not %s"
                        % (ad, ad_row[0], request["campaign_id"]),
                    )
                )
            elif ad_row[1] != "campaign":
                failures.append(
                    Failure(
                        "C08",
                        case_id,
                        "funded ad %s is ad_source=%r, not 'campaign'" % (ad, ad_row[1]),
                    )
                )
            if not dataset.has_delivery(scope_id, ad):
                failures.append(
                    Failure("C08", case_id, "no delivery for (%s, %s)" % (ad, scope_id))
                )
            ad_cap = dataset.ad_cap(scope_id, ad, as_of)
            if ad_cap is not None and pair_totals[(scope_id, ad)] > ad_cap:
                failures.append(
                    Failure(
                        "C09",
                        case_id,
                        "allocation %s for (%s, %s) exceeds the ad cap %s in effect"
                        " at as_of" % (pair_totals[(scope_id, ad)], ad, scope_id, ad_cap),
                    )
                )
        for scope_id, total in scope_totals.items():
            cap = scopes.get(scope_id, (0, None))[1]
            if cap is not None and total > Decimal(str(cap)):
                failures.append(
                    Failure(
                        "C09",
                        case_id,
                        "scope %s total %s exceeds the scope cap %s"
                        % (scope_id, total, cap),
                    )
                )

    # C10 budget arithmetic (D7)
    raw_unallocated = cells["unallocated_budget_usd"]
    unallocated = as_decimal(raw_unallocated)
    if unallocated is None or unallocated < 0:
        failures.append(
            Failure(
                "C10",
                case_id,
                "unallocated_budget_usd is not a number >= 0: %r" % raw_unallocated,
            )
        )
    elif budget is not None:
        total = sum((amount for _, amount in allocation_amounts), Decimal("0"))
        if total + unallocated != budget:
            failures.append(
                Failure(
                    "C10",
                    case_id,
                    "allocations %s + unallocated %s != budget %s"
                    % (total, unallocated, budget),
                )
            )
    # C18 money formatting for the unallocated column
    if unallocated is not None:
        if "e" in raw_unallocated.lower():
            failures.append(
                Failure(
                    "C18",
                    case_id,
                    "unallocated_budget_usd uses an exponent: %r" % raw_unallocated,
                )
            )
        if unallocated == unallocated.to_integral_value() and "." in raw_unallocated:
            failures.append(
                Failure(
                    "C18",
                    case_id,
                    "whole-dollar unallocated_budget_usd prints with a decimal part: %r"
                    % raw_unallocated,
                )
            )

    # C11 metric entry shape
    for item in metrics:
        missing = [
            key
            for key in ("ad_variant_id", "scope", "primary", "secondary")
            if key not in item
        ]
        if missing:
            failures.append(
                Failure(
                    "C11",
                    case_id,
                    "metric entry is missing keys: %s" % ", ".join(missing),
                )
            )
            continue
        for part, required in (
            ("primary", ("name", "value", "unit", "status")),
            (
                "secondary",
                ("name", "value", "unit", "status", "operator", "limit", "meets_limit"),
            ),
        ):
            block = item[part]
            if not isinstance(block, dict):
                failures.append(
                    Failure(
                        "C11",
                        case_id,
                        "%s is not an object in entry for %s"
                        % (part, item.get("ad_variant_id")),
                    )
                )
                continue
            absent = [key for key in required if key not in block]
            if absent:
                failures.append(
                    Failure(
                        "C11",
                        case_id,
                        "%s of %s is missing keys: %s"
                        % (part, item.get("ad_variant_id"), ", ".join(absent)),
                    )
                )
        if not isinstance(item["scope"], dict) or "scope_id" not in item["scope"]:
            failures.append(
                Failure("C11", case_id, "metric scope is not an object with scope_id")
            )

    # C12 statuses, meets_limit, and names against the request
    for item in metrics:
        primary = item.get("primary") if isinstance(item.get("primary"), dict) else {}
        secondary = item.get("secondary") if isinstance(item.get("secondary"), dict) else {}
        if primary.get("status") not in METRIC_STATUSES:
            failures.append(
                Failure(
                    "C12",
                    case_id,
                    "primary status %r is not one of %s"
                    % (primary.get("status"), sorted(METRIC_STATUSES)),
                )
            )
        if secondary.get("status") not in METRIC_STATUSES:
            failures.append(
                Failure(
                    "C12",
                    case_id,
                    "secondary status %r is not one of %s"
                    % (secondary.get("status"), sorted(METRIC_STATUSES)),
                )
            )
            continue
        meets = secondary.get("meets_limit")
        if meets is not None and not isinstance(meets, bool):
            failures.append(
                Failure(
                    "C12",
                    case_id,
                    "meets_limit %r is not true, false or null" % (meets,),
                )
            )
        elif secondary["status"] in NULL_MEETS_LIMIT_STATUSES and meets is not None:
            failures.append(
                Failure(
                    "C12",
                    case_id,
                    "meets_limit must be null when the secondary status is %s"
                    % secondary["status"],
                )
            )
        elif isinstance(meets, bool) and secondary.get("value") is None:
            failures.append(
                Failure(
                    "C12",
                    case_id,
                    "meets_limit is %s but the secondary value is null" % meets,
                )
            )
        if request is not None:
            if primary.get("name") != request["objective"]:
                failures.append(
                    Failure(
                        "C12",
                        case_id,
                        "primary name %r != request objective %r"
                        % (primary.get("name"), request["objective"]),
                    )
                )
            if request["secondary_metric"] and secondary.get("name") != request[
                "secondary_metric"
            ]:
                failures.append(
                    Failure(
                        "C12",
                        case_id,
                        "secondary name %r != request %r"
                        % (secondary.get("name"), request["secondary_metric"]),
                    )
                )
            if request["secondary_operator"] and secondary.get("operator") != request[
                "secondary_operator"
            ]:
                failures.append(
                    Failure(
                        "C12",
                        case_id,
                        "secondary operator %r != request %r"
                        % (secondary.get("operator"), request["secondary_operator"]),
                    )
                )
            request_limit = as_decimal(request["secondary_limit_pct"])
            if request_limit is not None:
                limit = as_decimal(secondary.get("limit"))
                if limit is None or limit != request_limit:
                    failures.append(
                        Failure(
                            "C12",
                            case_id,
                            "secondary limit %r != request %s"
                            % (secondary.get("limit"), request_limit),
                        )
                    )

    # C13 every funded placement passes on fundable evidence
    metrics_index = {}
    for item in metrics:
        scope = item.get("scope")
        if isinstance(item.get("ad_variant_id"), str) and isinstance(scope, dict):
            metrics_index[(item["ad_variant_id"], scope.get("scope_id"))] = item
    for (ad, scope_id) in pairs_seen:
        entry = metrics_index.get((ad, scope_id))
        if entry is None:
            failures.append(
                Failure(
                    "C13",
                    case_id,
                    "funded (%s, %s) has no metrics entry" % (ad, scope_id),
                )
            )
            continue
        secondary = entry.get("secondary") or {}
        primary = entry.get("primary") or {}
        if secondary.get("meets_limit") is not True:
            failures.append(
                Failure(
                    "C13",
                    case_id,
                    "funded (%s, %s) has meets_limit %r, not true"
                    % (ad, scope_id, secondary.get("meets_limit")),
                )
            )
        if primary.get("status") not in FUNDABLE_PRIMARY_STATUSES:
            failures.append(
                Failure(
                    "C13",
                    case_id,
                    "funded (%s, %s) has primary status %r"
                    % (ad, scope_id, primary.get("status")),
                )
            )

    # C14 creative entries (D5: reason and source_id are allowed extras)
    for item in creative:
        ad = item.get("ad_variant_id")
        if "ad_variant_id" not in item or not (ad is None or isinstance(ad, str)):
            failures.append(
                Failure(
                    "C14",
                    case_id,
                    "creative ad_variant_id must be a string or null, got %r" % (ad,),
                )
            )
        for key in ("element", "proposed_change"):
            if not isinstance(item.get(key), str):
                failures.append(
                    Failure(
                        "C14",
                        case_id,
                        "creative %s must be a string, got %r" % (key, item.get(key)),
                    )
                )
        for key in ("reference", "reason", "source_id"):
            if key in item and not isinstance(item[key], str):
                failures.append(
                    Failure(
                        "C14",
                        case_id,
                        "creative %s must be a string, got %r" % (key, item[key]),
                    )
                )

    # C15 comparisons
    for item in comparisons:
        status = item.get("status")
        if status not in ("analyzed", "proposed"):
            failures.append(
                Failure(
                    "C15",
                    case_id,
                    "comparison status %r is not analyzed or proposed" % (status,),
                )
            )
            continue
        for key in ("arms", "varied", "held_fixed"):
            value = item.get(key)
            if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
                failures.append(
                    Failure(
                        "C15",
                        case_id,
                        "comparison %s must be a list of strings" % key,
                    )
                )
        if status == "analyzed":
            comparison_id = item.get("comparison_id")
            if not isinstance(comparison_id, str):
                failures.append(
                    Failure(
                        "C15",
                        case_id,
                        "analyzed comparison_id must be a string, got %r"
                        % (comparison_id,),
                    )
                )
            elif dataset is not None and dataset.available:
                if not dataset.ab_test_exists(comparison_id):
                    failures.append(
                        Failure(
                            "C15",
                            case_id,
                            "comparison_id %r is not an ab_tests ID" % comparison_id,
                        )
                    )
            if not isinstance(item.get("finding"), str) or not item.get("finding"):
                failures.append(
                    Failure("C15", case_id, "analyzed comparison has no finding")
                )
        else:
            if item.get("comparison_id") is not None:
                failures.append(
                    Failure(
                        "C15",
                        case_id,
                        "proposed comparison_id must be null, got %r"
                        % (item.get("comparison_id"),),
                    )
                )
            if not isinstance(item.get("decision_rule"), str) or not item.get(
                "decision_rule"
            ):
                failures.append(
                    Failure(
                        "C15",
                        case_id,
                        "proposed comparison has no decision_rule",
                    )
                )
        cost_keys = ("estimated_cost_usd", "available_for_test_usd", "fits_budget")
        present = [key for key in cost_keys if key in item]
        if present and len(present) != len(cost_keys):
            failures.append(
                Failure(
                    "C15",
                    case_id,
                    "comparison cost fields must be all present or all absent,"
                    " found %s" % present,
                )
            )
        elif present:
            cost = as_decimal(item.get("estimated_cost_usd"))
            available = as_decimal(item.get("available_for_test_usd"))
            fits = item.get("fits_budget")
            if not isinstance(fits, bool):
                failures.append(
                    Failure(
                        "C15",
                        case_id,
                        "fits_budget must be a boolean, got %r" % (fits,),
                    )
                )
            if available is None or budget is None:
                failures.append(
                    Failure(
                        "C15",
                        case_id,
                        "comparison cost fields are not usable numbers",
                    )
                )
            else:
                rollout = sum((a for _, a in allocation_amounts), Decimal("0"))
                if available != budget - rollout:
                    failures.append(
                        Failure(
                            "C15",
                            case_id,
                            "available_for_test_usd %s != budget %s - allocations %s"
                            % (available, budget, rollout),
                        )
                    )
                if cost is not None and isinstance(fits, bool):
                    if fits != (cost <= available):
                        failures.append(
                            Failure(
                                "C15",
                                case_id,
                                "fits_budget is %s but cost %s vs available %s says %s"
                                % (fits, cost, available, cost <= available),
                            )
                        )
                for key in ("estimated_cost_usd", "available_for_test_usd"):
                    if "e" in compact(item.get(key)).lower():
                        failures.append(
                            Failure("C18", case_id, "%s uses an exponent" % key)
                        )
        if "fits_deadline" in item and not isinstance(item.get("fits_deadline"), bool):
            failures.append(
                Failure(
                    "C15",
                    case_id,
                    "fits_deadline must be a boolean, got %r"
                    % (item.get("fits_deadline"),),
                )
            )

    # C16 evidence references
    for item in evidence:
        source_id = item.get("source_id")
        detail = item.get("detail")
        if not isinstance(source_id, str) or not source_id:
            failures.append(
                Failure(
                    "C16",
                    case_id,
                    "evidence source_id must be a non-empty string, got %r"
                    % (source_id,),
                )
            )
            continue
        if not isinstance(detail, str) or not detail:
            failures.append(
                Failure(
                    "C16",
                    case_id,
                    "evidence detail for %s must be a non-empty string" % source_id,
                )
            )
            continue
        if source_id.startswith("case_"):
            if source_id not in requests_by_id:
                failures.append(
                    Failure(
                        "C16",
                        case_id,
                        "source_id %r is not a request case_id" % source_id,
                    )
                )
            continue
        if dataset is not None and dataset.available:
            problem = dataset.source_problem(source_id, as_of)
            if problem:
                failures.append(Failure("C16", case_id, problem))

    # C17 rationale
    rationale = cells["rationale"]
    if not rationale or "\n" in rationale or "\r" in rationale:
        failures.append(
            Failure("C17", case_id, "rationale must be a non-empty single-line string")
        )


def validate(
    output_path: Path,
    requests_path: Path,
    check_order: bool = False,
    dataset_dir: Optional[Path] = None,
) -> List[Failure]:
    """Run C01-C20; return every failure (empty list means the file passes)."""
    failures = []

    # C01 encoding, line endings, BOM
    data = output_path.read_bytes()
    try:
        text = data.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        return [Failure("C01", None, "file is not strict UTF-8: %s" % exc)]
    if data.startswith(b"\xef\xbb\xbf"):
        failures.append(Failure("C01", None, "file starts with a BOM"))
    if "\r" in text:
        failures.append(Failure("C01", None, "file contains CR characters"))

    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines:
        return failures + [Failure("C02", None, "file is empty")]

    # C02 header
    if lines[0] != HEADER:
        failures.append(
            Failure("C02", None, "header is %r, expected %r" % (lines[0], HEADER))
        )
        return failures

    # Parse records from the whole text so that a newline quoted inside a
    # field (a C17 failure) reaches check_row instead of being lost.
    records = list(csv.reader(io.StringIO(text, newline="")))
    rows = [record for record in records[1:]]
    for number, row in enumerate(rows, start=2):
        if len(row) != len(COLUMNS):
            failures.append(
                Failure(
                    "C02",
                    None,
                    "row %d has %d fields, expected %d"
                    % (number, len(row), len(COLUMNS)),
                )
            )

    order, requests_by_id = load_requests(requests_path)

    dataset = None
    if dataset_dir is not None:
        candidate = Dataset(Path(dataset_dir))
        if candidate.available:
            dataset = candidate
        else:
            print(
                "warning: dataset files missing under %s; skipping C08, C09 and the"
                " dataset lookups of C15/C16" % dataset_dir,
                file=sys.stderr,
            )

    # C03 record count, C04 case_id set, C19 order and duplicate rows
    output_ids = [row[0] for row in rows if row]
    if len(output_ids) != len(order):
        failures.append(
            Failure(
                "C03",
                None,
                "file has %d data records, expected %d from the requests file"
                % (len(output_ids), len(order)),
            )
        )
    if len(set(output_ids)) != len(output_ids):
        duplicates = sorted(
            {case_id for case_id in output_ids if output_ids.count(case_id) > 1}
        )
        failures.append(
            Failure("C04", None, "duplicate case_id values: %s" % ", ".join(duplicates))
        )
    missing = [case_id for case_id in order if case_id not in set(output_ids)]
    extra = [case_id for case_id in output_ids if case_id not in requests_by_id]
    if missing:
        failures.append(
            Failure(
                "C04",
                None,
                "case_ids missing from the output: %s" % ", ".join(missing),
            )
        )
    if extra:
        failures.append(
            Failure(
                "C04",
                None,
                "case_ids not in the requests file: %s" % ", ".join(extra),
            )
        )
    if (
        output_ids != order
        and not missing
        and not extra
        and len(set(output_ids)) == len(output_ids)
    ):
        failures.append(
            Failure("C19", None, "row order does not follow the requests file")
        )
    seen_rows = set()
    for row in rows:
        key = tuple(row)
        if key in seen_rows:
            failures.append(
                Failure("C19", row[0], "row is identical to an earlier row")
            )
        seen_rows.add(key)

    for row in rows:
        if len(row) != len(COLUMNS):
            continue
        check_row(row, requests_by_id, dataset, failures)
        if check_order:
            value, _error = load_json_cell(row[3])
            if isinstance(value, list) and value:
                keys = [
                    (
                        natural_number(item.get("ad_variant_id", "")),
                        natural_number((item.get("scope") or {}).get("scope_id", "")),
                    )
                    for item in value
                    if isinstance(item, dict)
                ]
                if keys != sorted(keys):
                    failures.append(
                        Failure(
                            "C20",
                            row[0],
                            "decision_metrics_json is not sorted by natural ad_id"
                            " then scope number",
                        )
                    )
    return failures


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate output.csv against the output contract (C01-C20)"
    )
    parser.add_argument("--output", required=True, help="the output.csv to check")
    parser.add_argument(
        "--requests", required=True, help="marketing requests CSV with the expected case_ids"
    )
    parser.add_argument(
        "--check-order",
        action="store_true",
        help="also check C20 (metrics in natural ad_id then scope order)",
    )
    parser.add_argument(
        "--dataset",
        default="dataset",
        help="dataset directory for C08, C09 and C16 (default: ./dataset)",
    )
    args = parser.parse_args(argv)

    output_path = Path(args.output)
    if not output_path.exists():
        print("FAIL C01: output file %s does not exist" % output_path, file=sys.stderr)
        return 1

    failures = validate(
        output_path,
        Path(args.requests),
        check_order=args.check_order,
        dataset_dir=Path(args.dataset),
    )
    if failures:
        for failure in failures:
            print("FAIL %s" % failure)
        print("%d failed check(s)" % len(failures))
        return 1
    print("OK: all checks passed%s" % (" including C20" if args.check_order else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
