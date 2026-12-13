"""The only module in agent/ that opens the dataset SQLite files.

Every dated table is read through the ``as_of`` evidence cutoff (D1, FR-02):
a row dated exactly at ``as_of`` is visible, a row dated later never leaves
this module. Money columns come back as exact ``decimal.Decimal`` values
built from the stored value, never from ``float`` arithmetic (D14).
"""

from __future__ import annotations

import csv
import re
import sqlite3
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

__all__ = ["DataAccess", "natural_key"]

_REQUESTS_FILE = "marketing_requests.csv"

# file name -> table name for the eight SQLite files
_DB_TABLES = {
    "case_scopes.sqlite": "case_scopes",
    "ads.sqlite": "ads",
    "delivery_report.sqlite": "delivery_report",
    "outcome_reports.sqlite": "outcome_reports",
    "secondary_reports.sqlite": "secondary_reports",
    "ad_limits.sqlite": "ad_limits",
    "ab_tests.sqlite": "ab_tests",
    "video_segment_metrics.sqlite": "video_segment_metrics",
}

# columns returned as exact Decimal (D14); counts stay int
_MONEY_COLUMNS = frozenset(
    {
        "spend_usd",
        "max_spend_usd",
        "budget_usd",
        "outcome_value_usd",
        "incentive_cost_usd",
        "secondary_limit_pct",
    }
)

_AS_OF_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TRAILING_NUMBER = re.compile(r"(\d+)$")
_CAMPAIGN_ID_RE = re.compile(r"\*\*Campaign ID\*\*\s*`([A-Za-z0-9_-]+)`")


def natural_key(identifier: str):
    """Sort key ordering IDs by the natural number at their end.

    ``report_12`` sorts before ``report_100``; an ID without a trailing
    number sorts by its own text.
    """
    match = _TRAILING_NUMBER.search(identifier)
    if match is None:
        return (identifier, -1)
    return (identifier[: match.start()], int(match.group(1)))


def _check_as_of(as_of: Any) -> str:
    """Require a ``YYYY-MM-DD`` string; the comparison is inclusive."""
    if not isinstance(as_of, str) or not _AS_OF_RE.match(as_of):
        raise ValueError(
            "as_of must be a string in YYYY-MM-DD form, got %r" % (as_of,)
        )
    return as_of


def _money(value: Any) -> Optional[Decimal]:
    """Exact money from the stored value; NULL and empty CSV stay None."""
    if value is None:
        return None
    if isinstance(value, str):
        if value == "":
            return None
        return Decimal(value)
    if isinstance(value, float):
        # shortest text that round-trips the stored REAL, e.g. "1024.2"
        return Decimal(repr(value))
    return Decimal(value)


class DataAccess:
    """Read-only access to the dataset with the ``as_of`` cutoff enforced.

    Connections are opened lazily, each with
    ``sqlite3.connect("file:<path>?mode=ro", uri=True)``, and cached until
    :meth:`close`. Nothing in this class writes to the dataset (CON-03).
    """

    def __init__(self, dataset_dir):
        self.dataset_dir = Path(dataset_dir)
        self._connections: Dict[str, sqlite3.Connection] = {}
        self._requests: Optional[List[Dict[str, Any]]] = None

    # ------------------------------------------------------------------
    # plumbing

    def _connect(self, filename: str) -> sqlite3.Connection:
        connection = self._connections.get(filename)
        if connection is None:
            path = self.dataset_dir / filename
            uri = "file:%s?mode=ro" % (path,)
            connection = sqlite3.connect(uri, uri=True)
            self._connections[filename] = connection
        return connection

    def _query(
        self,
        filename: str,
        sql: str,
        parameters: tuple,
    ) -> List[Dict[str, Any]]:
        connection = self._connect(filename)
        cursor = connection.execute(sql, parameters)
        columns = [description[0] for description in cursor.description]
        return [
            {
                column: (_money(value) if column in _MONEY_COLUMNS else value)
                for column, value in zip(columns, row)
            }
            for row in cursor.fetchall()
        ]

    def close(self) -> None:
        for connection in self._connections.values():
            connection.close()
        self._connections = {}

    # ------------------------------------------------------------------
    # static tables (no cutoff)

    def requests(self) -> List[Dict[str, Any]]:
        """All request rows as dicts, in request-file order."""
        if self._requests is None:
            path = self.dataset_dir / _REQUESTS_FILE
            with open(path, newline="", encoding="utf-8") as handle:
                rows = []
                for raw in csv.DictReader(handle):
                    row = dict(raw)
                    for column in _MONEY_COLUMNS:
                        if column in row:
                            row[column] = _money(row[column])
                    rows.append(row)
            self._requests = rows
        return self._requests

    def request(self, case_id: str) -> Optional[Dict[str, Any]]:
        """The request row for ``case_id``, or None."""
        for row in self.requests():
            if row["case_id"] == case_id:
                return row
        return None

    def scopes(self, case_id: str) -> List[Dict[str, Any]]:
        """All scopes of the case (eligible or not), by natural scope number."""
        rows = self._query(
            "case_scopes.sqlite",
            "SELECT * FROM case_scopes WHERE case_id = ?",
            (case_id,),
        )
        rows.sort(key=lambda row: natural_key(row["scope_id"]))
        return rows

    def ad(self, ad_id: str) -> Optional[Dict[str, Any]]:
        """One ads catalog row (including ad_source), or None."""
        rows = self._query(
            "ads.sqlite", "SELECT * FROM ads WHERE ad_id = ?", (ad_id,)
        )
        return rows[0] if rows else None

    def ads_for_campaign(self, campaign_id: str) -> List[Dict[str, Any]]:
        """All catalog rows of a campaign (campaign and peer ads)."""
        rows = self._query(
            "ads.sqlite",
            "SELECT * FROM ads WHERE campaign_id = ?",
            (campaign_id,),
        )
        rows.sort(key=lambda row: natural_key(row["ad_id"]))
        return rows

    def brief_text(self, campaign_id: str) -> Optional[str]:
        """The text of the brief whose Campaign ID line names the campaign."""
        briefs_dir = self.dataset_dir / "campaign_briefs"
        for path in sorted(briefs_dir.glob("*.md")):
            text = path.read_text(encoding="utf-8")
            match = _CAMPAIGN_ID_RE.search(text)
            if match and match.group(1) == campaign_id:
                return text
        return None

    # ------------------------------------------------------------------
    # dated tables: as_of is required and inclusive

    def deliveries(self, scope_id: str, as_of: str) -> List[Dict[str, Any]]:
        """Deliveries of the scope with ``delivery_date <= as_of``."""
        _check_as_of(as_of)
        rows = self._query(
            "delivery_report.sqlite",
            "SELECT * FROM delivery_report WHERE scope_id = ?"
            " AND delivery_date <= ?",
            (scope_id, as_of),
        )
        rows.sort(
            key=lambda row: (row["delivery_date"], natural_key(row["delivery_id"]))
        )
        return rows

    def outcome_reports(
        self, delivery_id: str, as_of: str
    ) -> List[Dict[str, Any]]:
        """Outcome reports of the delivery, all events and stages."""
        _check_as_of(as_of)
        rows = self._query(
            "outcome_reports.sqlite",
            "SELECT * FROM outcome_reports WHERE delivery_id = ?"
            " AND reported_on <= ?",
            (delivery_id, as_of),
        )
        rows.sort(
            key=lambda row: (row["reported_on"], natural_key(row["report_id"]))
        )
        return rows

    def secondary_reports(
        self, delivery_id: str, as_of: str
    ) -> List[Dict[str, Any]]:
        """Secondary reports of the delivery with ``reported_on <= as_of``."""
        _check_as_of(as_of)
        rows = self._query(
            "secondary_reports.sqlite",
            "SELECT * FROM secondary_reports WHERE delivery_id = ?"
            " AND reported_on <= ?",
            (delivery_id, as_of),
        )
        rows.sort(
            key=lambda row: (row["reported_on"], natural_key(row["report_id"]))
        )
        return rows

    def secondary_window_mode(self, metric: str) -> Optional[int]:
        """The most common ``window_days`` of the metric (D29).

        Metadata only: the count runs over every row of the metric,
        ignoring any ``as_of`` (the reference window describes how the
        metric is measured, not what one case saw). Ties break to the
        shorter window so the result is deterministic.
        """
        rows = self._query(
            "secondary_reports.sqlite",
            "SELECT window_days, COUNT(*) AS n FROM secondary_reports"
            " WHERE metric = ? AND window_days IS NOT NULL"
            " GROUP BY window_days ORDER BY n DESC, window_days ASC",
            (metric,),
        )
        if not rows:
            return None
        return rows[0]["window_days"]

    def ad_limits(self, scope_id: str, as_of: str) -> List[Dict[str, Any]]:
        """Limit rows with ``reported_on <= as_of`` and ``effective_on <= as_of``."""
        _check_as_of(as_of)
        rows = self._query(
            "ad_limits.sqlite",
            "SELECT * FROM ad_limits WHERE scope_id = ?"
            " AND reported_on <= ? AND effective_on <= ?",
            (scope_id, as_of, as_of),
        )
        rows.sort(
            key=lambda row: (row["reported_on"], natural_key(row["limit_id"]))
        )
        return rows

    def ad_limits_in_effect(
        self, scope_id: str, as_of: str
    ) -> List[Dict[str, Any]]:
        """One limit row per ad of the scope: the latest in effect, never summed.

        Built from :meth:`ad_limits` (D1): among the rows visible at
        ``as_of``, each ad keeps the one with the latest ``effective_on``;
        on an exact tie the later natural limit id wins. Output is ordered
        by natural ad id.
        """
        rows = self.ad_limits(scope_id, as_of)
        by_effective = sorted(
            rows,
            key=lambda row: (row["effective_on"], natural_key(row["limit_id"])),
        )
        in_effect: Dict[str, Dict[str, Any]] = {}
        for row in by_effective:
            in_effect[row["ad_id"]] = row
        return sorted(
            in_effect.values(), key=lambda row: natural_key(row["ad_id"])
        )

    def ab_test_rows(
        self, delivery_id: str, as_of: str
    ) -> List[Dict[str, Any]]:
        """A/B test rows of the delivery with ``reported_on <= as_of``."""
        _check_as_of(as_of)
        rows = self._query(
            "ab_tests.sqlite",
            "SELECT * FROM ab_tests WHERE delivery_id = ?"
            " AND reported_on <= ?",
            (delivery_id, as_of),
        )
        rows.sort(
            key=lambda row: (
                row["reported_on"],
                natural_key(row["comparison_id"]),
                row["arm_id"],
            )
        )
        return rows

    def video_segments(
        self, delivery_id: str, as_of: str
    ) -> List[Dict[str, Any]]:
        """Video segment rows of the delivery with ``reported_on <= as_of``."""
        _check_as_of(as_of)
        rows = self._query(
            "video_segment_metrics.sqlite",
            "SELECT * FROM video_segment_metrics WHERE delivery_id = ?"
            " AND reported_on <= ?",
            (delivery_id, as_of),
        )
        rows.sort(
            key=lambda row: (
                row["reported_on"],
                natural_key(row["segment_report_id"]),
            )
        )
        return rows
