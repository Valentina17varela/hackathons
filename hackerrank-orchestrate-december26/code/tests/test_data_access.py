"""Boundary, trap, property and design tests for agent.data_access.

Every cutoff test asserts an exact id list that includes at least one row
dated after ``as_of``, so removing the filter makes the test fail.
"""

from __future__ import annotations

import inspect
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from agent.data_access import DataAccess, natural_key

AS_OF = "2026-06-05"

DATED_METHODS = [
    "deliveries",
    "outcome_reports",
    "secondary_reports",
    "ad_limits",
    "ad_limits_in_effect",
    "ab_test_rows",
    "video_segments",
]

AGENT_DIR = Path(__file__).resolve().parents[1] / "agent"


# ----------------------------------------------------------------------
# synthetic datasets: real schemas copied from sqlite_master, few rows

def _create_statements(dataset_dir, filename):
    connection = sqlite3.connect(
        "file:%s?mode=ro" % (dataset_dir / filename), uri=True
    )
    try:
        return [
            row[0]
            for row in connection.execute(
                "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL"
            )
        ]
    finally:
        connection.close()


def _write_db(path, create_statements, rows):
    connection = sqlite3.connect(str(path))
    try:
        for statement in create_statements:
            connection.execute(statement)
        for row in rows:
            table = row["__table__"]
            columns = [key for key in row if key != "__table__"]
            placeholders = ", ".join("?" for _ in columns)
            connection.execute(
                "INSERT INTO %s (%s) VALUES (%s)"
                % (table, ", ".join(columns), placeholders),
                tuple(row[column] for column in columns),
            )
        connection.commit()
    finally:
        connection.close()


def _delivery(scope_id, delivery_id, date, spend):
    return {
        "__table__": "delivery_report",
        "delivery_id": delivery_id,
        "scope_id": scope_id,
        "delivery_date": date,
        "impressions": 100,
        "clicks": 10,
        "interactions": 5,
        "video_starts": 5,
        "spend_usd": spend,
        "ad_id": "ad_1",
    }


def _outcome(report_id, date, event, count):
    return {
        "__table__": "outcome_reports",
        "report_id": report_id,
        "delivery_id": "delivery_1",
        "event": event,
        "stage": "outcome",
        "count": count,
        "reported_on": date,
        "settles_on": None,
        "measurement_definition": "cumulative",
    }


def _secondary(report_id, date, numerator, denominator):
    return {
        "__table__": "secondary_reports",
        "report_id": report_id,
        "delivery_id": "delivery_1",
        "metric": "uninstall_rate",
        "numerator": numerator,
        "denominator": denominator,
        "window_days": 7,
        "reported_on": date,
        "settles_on": None,
    }


def _limit(limit_id, ad_id, reported, effective, max_spend):
    return {
        "__table__": "ad_limits",
        "limit_id": limit_id,
        "scope_id": "scope_s",
        "ad_id": ad_id,
        "max_spend_usd": max_spend,
        "remaining_capacity": 10,
        "effective_on": effective,
        "reported_on": reported,
        "reason": "signed terms",
    }


def _ab_test(comparison_id, date):
    return {
        "__table__": "ab_tests",
        "comparison_id": comparison_id,
        "arm_id": "arm_1",
        "delivery_id": "delivery_1",
        "assignment_method": "random",
        "changed_element": "opening scene",
        "held_fixed": "audience",
        "reported_on": date,
    }


def _segment(segment_id, date):
    return {
        "__table__": "video_segment_metrics",
        "segment_report_id": segment_id,
        "delivery_id": "delivery_1",
        "segment_start_ms": 0,
        "segment_end_ms": 1000,
        "playbacks_at_start": 100,
        "playbacks_at_end": 90,
        "cta_clicks": 5,
        "reported_on": date,
    }


SYNTHETIC_FILES = {
    # filename -> (table rows to insert)
    "delivery_report.sqlite": [
        _delivery("scope_s", "delivery_3", "2026-06-06", 30),  # after as_of
        _delivery("scope_s", "delivery_1", "2026-06-04", 10.5),
        _delivery("scope_s", "delivery_2", "2026-06-05", 20.25),
    ],
    "outcome_reports.sqlite": [
        _outcome("outcome-report_100", "2026-06-05", "e2", 7),
        _outcome("outcome-report_2", "2026-06-06", "e1", 8),  # after as_of
        _outcome("outcome-report_1", "2026-06-04", "e1", 5),
        _outcome("outcome-report_12", "2026-06-05", "e1", 6),
    ],
    "secondary_reports.sqlite": [
        _secondary("secondary-report_3", "2026-06-06", 3, 10),  # after as_of
        _secondary("secondary-report_1", "2026-06-04", 1, 10),
        _secondary("secondary-report_2", "2026-06-05", 2, 10),
    ],
    "ad_limits.sqlite": [
        _limit("ad-limit_1", "ad_1", "2026-06-03", "2026-06-03", 40),
        _limit("ad-limit_2", "ad_1", "2026-06-04", "2026-06-04", 55),
        _limit("ad-limit_3", "ad_2", "2026-06-04", AS_OF, 70),
        _limit("ad-limit_4", "ad_3", "2026-06-04", "2026-06-06", 80),  # effective after
        _limit("ad-limit_5", "ad_4", "2026-06-06", "2026-06-06", 90),  # reported after
    ],
    "ab_tests.sqlite": [
        _ab_test("ab-test_1", "2026-06-04"),
        _ab_test("ab-test_2", "2026-06-05"),
        _ab_test("ab-test_3", "2026-06-06"),  # after as_of
    ],
    "video_segment_metrics.sqlite": [
        _segment("video-segment_1", "2026-06-04"),
        _segment("video-segment_2", "2026-06-05"),
        _segment("video-segment_3", "2026-06-06"),  # after as_of
    ],
}


@pytest.fixture(scope="module")
def synthetic_dataset(tmp_path_factory, dataset_dir):
    directory = tmp_path_factory.mktemp("synthetic_dataset")
    for filename, rows in SYNTHETIC_FILES.items():
        _write_db(
            directory / filename,
            _create_statements(dataset_dir, filename),
            rows,
        )
    return directory


@pytest.fixture()
def synthetic_access(synthetic_dataset):
    access = DataAccess(synthetic_dataset)
    try:
        yield access
    finally:
        access.close()


# ----------------------------------------------------------------------
# A. synthetic boundary tests


def test_deliveries_boundary(synthetic_access):
    rows = synthetic_access.deliveries("scope_s", AS_OF)
    assert [row["delivery_id"] for row in rows] == ["delivery_1", "delivery_2"]
    assert rows[0]["spend_usd"] == Decimal("10.5")
    assert isinstance(rows[0]["spend_usd"], Decimal)


def test_outcome_reports_boundary_and_natural_order(synthetic_access):
    rows = synthetic_access.outcome_reports("delivery_1", AS_OF)
    assert [row["report_id"] for row in rows] == [
        "outcome-report_1",
        "outcome-report_12",
        "outcome-report_100",
    ]


def test_secondary_reports_boundary(synthetic_access):
    rows = synthetic_access.secondary_reports("delivery_1", AS_OF)
    assert [row["report_id"] for row in rows] == [
        "secondary-report_1",
        "secondary-report_2",
    ]


def test_ad_limits_boundary(synthetic_access):
    rows = synthetic_access.ad_limits("scope_s", AS_OF)
    # ad-limit_4 is reported before as_of but effective after: excluded;
    # ad-limit_5 is reported after as_of: excluded; ad-limit_3 is
    # effective exactly at as_of: included (inclusive boundary).
    assert [row["limit_id"] for row in rows] == [
        "ad-limit_1",
        "ad-limit_2",
        "ad-limit_3",
    ]


def test_ad_limits_in_effect_latest_only_never_summed(synthetic_access):
    rows = synthetic_access.ad_limits_in_effect("scope_s", AS_OF)
    # exactly one row per ad, never several and never a summed row
    assert len(rows) == 2
    ad_ids = [row["ad_id"] for row in rows]
    assert ad_ids == ["ad_1", "ad_2"]
    by_ad = {row["ad_id"]: row for row in rows}
    # latest effective row for ad_1 wins; the two rows are never summed
    assert by_ad["ad_1"]["limit_id"] == "ad-limit_2"
    assert by_ad["ad_1"]["max_spend_usd"] == Decimal("55")
    assert by_ad["ad_2"]["limit_id"] == "ad-limit_3"


def test_ab_test_rows_boundary(synthetic_access):
    rows = synthetic_access.ab_test_rows("delivery_1", AS_OF)
    assert [row["comparison_id"] for row in rows] == ["ab-test_1", "ab-test_2"]


def test_video_segments_boundary(synthetic_access):
    rows = synthetic_access.video_segments("delivery_1", AS_OF)
    assert [row["segment_report_id"] for row in rows] == [
        "video-segment_1",
        "video-segment_2",
    ]


@pytest.mark.parametrize("bad_as_of", [None, "2026/06/05", ""])
def test_invalid_as_of_raises(synthetic_access, bad_as_of):
    calls = [
        lambda: synthetic_access.deliveries("scope_s", bad_as_of),
        lambda: synthetic_access.outcome_reports("delivery_1", bad_as_of),
        lambda: synthetic_access.secondary_reports("delivery_1", bad_as_of),
        lambda: synthetic_access.ad_limits("scope_s", bad_as_of),
        lambda: synthetic_access.ad_limits_in_effect("scope_s", bad_as_of),
        lambda: synthetic_access.ab_test_rows("delivery_1", bad_as_of),
        lambda: synthetic_access.video_segments("delivery_1", bad_as_of),
    ]
    for call in calls:
        with pytest.raises(ValueError):
            call()


# ----------------------------------------------------------------------
# B. real-data cutoff traps


def test_case_01_secondary_reports_pending_row_only(data_access):
    rows = data_access.secondary_reports("delivery_04", "2026-06-05")
    assert [row["report_id"] for row in rows] == ["secondary-report_04"]
    assert rows[0]["numerator"] is None
    assert rows[0]["denominator"] == 28
    assert rows[0]["settles_on"] == "2026-06-08"
    # secondary-report_05 (0/28, reported 2026-06-08) must not appear
    all_ids = [row["report_id"] for row in rows]
    assert "secondary-report_05" not in all_ids


def test_case_01_outcome_reports(data_access):
    rows = data_access.outcome_reports("delivery_04", "2026-06-05")
    assert [row["report_id"] for row in rows] == [
        "outcome-report_07",
        "outcome-report_08",
    ]


def test_case_01_ad_limit_inclusive_boundary(data_access):
    rows = data_access.ad_limits("scope_110", "2026-06-05")
    assert [row["limit_id"] for row in rows] == ["ad-limit_01"]
    in_effect = data_access.ad_limits_in_effect("scope_110", "2026-06-05")
    by_ad = {row["ad_id"]: row for row in in_effect}
    assert by_ad["ad_12"]["max_spend_usd"] == Decimal("55")


def test_case_01_deliveries_cutoff(data_access):
    rows = data_access.deliveries("scope_29", "2026-05-30")
    assert [row["delivery_id"] for row in rows] == ["delivery_03"]


def test_case_01_ab_test_rows_cutoff(data_access):
    assert data_access.ab_test_rows("delivery_01", "2026-06-02") == []
    rows = data_access.ab_test_rows("delivery_01", "2026-06-03")
    assert len(rows) == 1
    assert rows[0]["comparison_id"] == "ab-test_01"
    assert rows[0]["arm_id"] == "arm_01"


def test_case_01_video_segments_cutoff(data_access):
    assert data_access.video_segments("delivery_03", "2026-05-27") == []
    rows = data_access.video_segments("delivery_03", "2026-05-28")
    assert [row["segment_report_id"] for row in rows] == [
        "video-segment_01",
        "video-segment_02",
        "video-segment_471",
        "video-segment_472",
    ]


def test_case_12_secondary_reports_after_cutoff_hidden(data_access):
    rows = data_access.secondary_reports("delivery_195", "2026-12-16")
    assert [row["report_id"] for row in rows] == ["secondary-report_217"]
    rows = data_access.secondary_reports("delivery_187", "2026-12-16")
    assert [row["report_id"] for row in rows] == ["secondary-report_208"]
    assert "secondary-report_218" not in [
        row["report_id"] for row in data_access.secondary_reports(
            "delivery_195", "2026-12-16"
        )
    ]
    assert "secondary-report_209" not in [
        row["report_id"] for row in data_access.secondary_reports(
            "delivery_187", "2026-12-16"
        )
    ]


def test_case_03_secondary_reports_after_cutoff_hidden(data_access):
    rows = data_access.secondary_reports("delivery_27", "2026-12-11")
    assert [row["report_id"] for row in rows] == ["secondary-report_30"]
    rows = data_access.secondary_reports("delivery_37", "2026-12-11")
    assert [row["report_id"] for row in rows] == ["secondary-report_41"]
    assert "secondary-report_31" not in [
        row["report_id"] for row in data_access.secondary_reports(
            "delivery_27", "2026-12-11"
        )
    ]
    assert "secondary-report_42" not in [
        row["report_id"] for row in data_access.secondary_reports(
            "delivery_37", "2026-12-11"
        )
    ]


def test_case_59_ad_limits_and_outcome_cutoff(data_access):
    rows = data_access.ad_limits("scope_340", "2026-07-24")
    assert [row["limit_id"] for row in rows] == ["ad-limit_737", "ad-limit_739"]
    reports = data_access.outcome_reports("delivery_831", "2026-07-24")
    assert [row["report_id"] for row in reports] == [
        "outcome-report_1665",
        "outcome-report_1666",
    ]
    by_id = {row["report_id"]: row for row in reports}
    assert by_id["outcome-report_1666"]["count"] == 220
    assert "outcome-report_1669" not in by_id


# ----------------------------------------------------------------------
# C. property over all 500 scored requests + hidden-row totals (printed)

DELIVERY_METHODS = [
    # (db file, method name, date column in the returned rows)
    ("outcome_reports.sqlite", "outcome_reports", "reported_on"),
    ("secondary_reports.sqlite", "secondary_reports", "reported_on"),
    ("ab_tests.sqlite", "ab_test_rows", "reported_on"),
    ("video_segment_metrics.sqlite", "video_segments", "reported_on"),
]


def test_cutoff_property_all_scored_requests(data_access, dataset_dir):
    connections = {}

    def readonly(filename):
        if filename not in connections:
            connections[filename] = sqlite3.connect(
                "file:%s?mode=ro" % (dataset_dir / filename), uri=True
            )
        return connections[filename]

    hidden = {
        "deliveries": 0,
        "outcome_reports": 0,
        "secondary_reports": 0,
        "ab_test_rows": 0,
        "video_segments": 0,
        "ad_limits": 0,
    }
    requests = data_access.requests()
    assert len(requests) == 500
    assert len(set(row["case_id"] for row in requests)) == 500

    try:
        for request in requests:
            case_id = request["case_id"]
            as_of = request["as_of"]
            for scope in data_access.scopes(case_id):
                scope_id = scope["scope_id"]
                all_deliveries = readonly("delivery_report.sqlite").execute(
                    "SELECT delivery_id FROM delivery_report WHERE scope_id = ?",
                    (scope_id,),
                ).fetchall()
                returned = data_access.deliveries(scope_id, as_of)
                for row in returned:
                    assert row["delivery_date"] <= as_of
                hidden["deliveries"] += len(all_deliveries) - len(returned)

                for delivery_id in all_deliveries:
                    delivery_id = delivery_id[0]
                    for filename, method_name, date_column in DELIVERY_METHODS:
                        method = getattr(data_access, method_name)
                        rows = method(delivery_id, as_of)
                        for row in rows:
                            assert row[date_column] <= as_of
                        total = readonly(filename).execute(
                            "SELECT COUNT(*) FROM %s WHERE delivery_id = ?"
                            % _TABLE_FOR[filename],
                            (delivery_id,),
                        ).fetchone()[0]
                        hidden[method_name] += total - len(rows)

                limits = data_access.ad_limits(scope_id, as_of)
                for row in limits:
                    assert row["reported_on"] <= as_of
                    assert row["effective_on"] <= as_of
                total_limits = readonly("ad_limits.sqlite").execute(
                    "SELECT COUNT(*) FROM ad_limits WHERE scope_id = ?",
                    (scope_id,),
                ).fetchone()[0]
                hidden["ad_limits"] += total_limits - len(limits)
    finally:
        for connection in connections.values():
            connection.close()

    # printed, not asserted: totals of rows hidden by the cutoff
    print("HIDDEN-ROW TOTALS: %r" % (hidden,))


_TABLE_FOR = {
    "outcome_reports.sqlite": "outcome_reports",
    "secondary_reports.sqlite": "secondary_reports",
    "ab_tests.sqlite": "ab_tests",
    "video_segment_metrics.sqlite": "video_segment_metrics",
}


# ----------------------------------------------------------------------
# D. design tests


def test_dated_methods_require_as_of():
    for name in DATED_METHODS:
        signature = inspect.signature(getattr(DataAccess, name))
        assert "as_of" in signature.parameters, name
        parameter = signature.parameters["as_of"]
        assert parameter.default is inspect.Parameter.empty, name
        assert parameter.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        ), name


def test_only_data_access_imports_sqlite3():
    for path in sorted(AGENT_DIR.rglob("*.py")):
        if path.name == "data_access.py":
            continue
        text = path.read_text(encoding="utf-8")
        assert "import sqlite3" not in text, path


def test_repeated_calls_identical(data_access):
    first = data_access.secondary_reports("delivery_04", "2026-06-05")
    second = data_access.secondary_reports("delivery_04", "2026-06-05")
    assert first == second
    first = data_access.ad_limits("scope_340", "2026-07-24")
    second = data_access.ad_limits("scope_340", "2026-07-24")
    assert first == second


def test_money_fields_are_decimal(data_access):
    rows = data_access.deliveries("scope_340", "2026-07-24")
    by_id = {row["delivery_id"]: row for row in rows}
    spend = by_id["delivery_831"]["spend_usd"]
    assert spend == Decimal("1024.2")
    assert type(spend) is Decimal
    # request money columns are Decimal too; empty CSV strings stay None
    request = data_access.request("case_59")
    assert request["budget_usd"] == Decimal("135")
    assert type(request["budget_usd"]) is Decimal
    assert request["incentive_cost_usd"] == Decimal("0.55")
    assert request["outcome_value_usd"] is None
    assert request["secondary_limit_pct"] == Decimal("8")
    # scope cap money is Decimal
    scopes = {row["scope_id"]: row for row in data_access.scopes("case_01")}
    assert scopes["scope_110"]["max_spend_usd"] == Decimal("70")
    assert type(scopes["scope_110"]["max_spend_usd"]) is Decimal
