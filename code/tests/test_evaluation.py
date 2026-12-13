"""Tests for the independent evaluator (FR-31).

The evaluator re-derives every allocation family (D10 contributions
and finance-terms reservations, D11 blocks and fixed booking options,
D19 shared caps, D28 ranking wording and the zero-misroute gate), the
comparisons (arms, per-arm numbers, D21 bounds) and the creative
citations on its own.  Each hand-corrupted row below must FAIL for the
check it targets, and the untouched run of the real ``output.csv``
must PASS every case (a D36 fallback row, when one appears, is
SKIPPED only for a family the evaluator itself cannot re-derive).
"""

from __future__ import annotations

import csv
import json
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

_CODE_DIR = Path(__file__).resolve().parents[1]
if str(_CODE_DIR) not in sys.path:
    sys.path.insert(0, str(_CODE_DIR))

_REPO_ROOT = _CODE_DIR.parents[0]

from evaluation import independent  # noqa: E402
from evaluation import main as eval_main  # noqa: E402

_REQUESTS = _REPO_ROOT / "dataset" / "marketing_requests.csv"
_OUTPUT = _REPO_ROOT / "output.csv"


# ----------------------------------------------------------------------
# helpers


def _rows():
    with open(_OUTPUT, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _request_rows():
    """Requests keyed by case_id, money columns as Decimal (as loaded
    by the evaluator itself)."""
    return {row["case_id"]: row for row in eval_main.load_requests(_REQUESTS)}


def _write_output(rows, tmp_path):
    path = tmp_path / "output.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(eval_main.HEADER)
        for row in rows:
            writer.writerow([row[column] for column in eval_main.HEADER])
    return path


def _run(rows, tmp_path):
    """Run the evaluator over the given rows; {case_id: (verdict, reason)}."""
    out_path = _write_output(rows, tmp_path)
    report = tmp_path / "evaluation.md"
    code = eval_main.main(
        [
            "--requests",
            str(_REQUESTS),
            "--output",
            str(out_path),
            "--out",
            str(report),
        ]
    )
    verdicts = {}
    for line in report.read_text(encoding="utf-8").splitlines():
        parts = [part.strip() for part in line.split("|")]
        if len(parts) == 3 and parts[0].startswith("case_"):
            verdicts[parts[0]] = (parts[1], parts[2])
    return code, verdicts


def _edit_cell(rows, case_id, column, value):
    rows = [dict(row) for row in rows]
    for row in rows:
        if row["case_id"] == case_id:
            row[column] = value
    return rows


def _edit_json(rows, case_id, column, edit):
    """Apply ``edit`` (called with the parsed list) to one JSON cell."""
    rows = [dict(row) for row in rows]
    for row in rows:
        if row["case_id"] == case_id:
            value = json.loads(row[column])
            edit(value)
            row[column] = json.dumps(
                value, separators=(",", ":"), ensure_ascii=False
            )
    return rows


def _assert_fail(verdicts, case_id, expected_text):
    verdict, reason = verdicts[case_id]
    assert verdict == "FAIL", "expected FAIL, got %s: %s" % (verdict, reason)
    assert expected_text in reason, reason


# ----------------------------------------------------------------------
# the untouched run


def test_full_run_of_real_output(tmp_path):
    code, verdicts = _run(_rows(), tmp_path)
    assert code == 0
    assert len(verdicts) == 500
    counts = {}
    for verdict, _ in verdicts.values():
        counts[verdict] = counts.get(verdict, 0) + 1
    assert sum(counts.values()) == 500
    assert counts.get("FAIL", 0) == 0
    assert counts.get("PASS", 0) + counts.get("SKIPPED", 0) == 500
    # every SKIPPED row is a "not analyzed" fallback in the CSV
    fallback_ids = {
        row["case_id"]
        for row in _rows()
        if "Request not analyzed" in row["rationale"]
    }
    skipped_ids = {
        case_id for case_id, (verdict, _) in verdicts.items() if verdict == "SKIPPED"
    }
    assert skipped_ids == fallback_ids


def test_report_is_deterministic(tmp_path):
    first = tmp_path / "evaluation.md"
    second = tmp_path / "evaluation2.md"
    eval_main.main(
        ["--requests", str(_REQUESTS), "--output", str(_OUTPUT), "--out", str(first)]
    )
    eval_main.main(
        ["--requests", str(_REQUESTS), "--output", str(_OUTPUT), "--out", str(second)]
    )
    assert first.read_text(encoding="utf-8") == second.read_text(encoding="utf-8")


def test_report_has_500_case_lines(tmp_path):
    report = tmp_path / "evaluation.md"
    eval_main.main(
        ["--requests", str(_REQUESTS), "--output", str(_OUTPUT), "--out", str(report)]
    )
    lines = report.read_text(encoding="utf-8").splitlines()
    case_lines = [line for line in lines if line.startswith("case_")]
    assert len(case_lines) == 500
    # request-file order
    request_ids = [row["case_id"] for row in csv.DictReader(
        open(_REQUESTS, newline="", encoding="utf-8")
    )]
    assert [line.split("|")[0].strip() for line in case_lines] == request_ids


# ----------------------------------------------------------------------
# hand-corrupted rows: one failing check each


def test_budget_reconciliation_failure(tmp_path):
    # case_37: 65 + 35 allocated, 30 unallocated of the 130 budget
    rows = _edit_cell(_rows(), "case_37", "unallocated_budget_usd", "25")
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_37", "do not equal the $130 budget")


def test_ineligible_scope_funded(tmp_path):
    # case_539 funds ad_143 in scope_127; scope_128 exists but eligible = 0
    def edit(allocations):
        allocations[0]["scope"]["scope_id"] = "scope_128"

    rows = _edit_json(_rows(), "case_539", "allocations_json", edit)
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_539", "scope_128 is not eligible")


def test_scope_cap_exceeded(tmp_path):
    # case_37: scope_655 has a $65 scope cap; fund $95 in it
    def edit(allocations):
        allocations[0]["allocation_usd"] = 95

    rows = _edit_json(_rows(), "case_37", "allocations_json", edit)
    rows = _edit_cell(rows, "case_37", "unallocated_budget_usd", "0")
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_37", "over its $65 scope cap")


def test_ad_cap_exceeded(tmp_path):
    # case_50: ad_01 in scope_287 has a $47 ad cap under a $99 scope cap
    def edit(allocations):
        allocations[0]["allocation_usd"] = 60

    rows = _edit_json(_rows(), "case_50", "allocations_json", edit)
    rows = _edit_cell(rows, "case_50", "unallocated_budget_usd", "38")
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_50", "over its $47 ad cap")


def test_post_cutoff_evidence_cited(tmp_path):
    # secondary-report_1004 exists but is reported 2026-12-08, after
    # case_37's as_of 2026-10-15
    def edit(refs):
        refs.append(
            {"source_id": "secondary-report_1004", "detail": "fabricated"}
        )

    rows = _edit_json(_rows(), "case_37", "evidence_refs_json", edit)
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_37", "after as_of 2026-10-15")


def test_unknown_evidence_id(tmp_path):
    def edit(refs):
        refs.append(
            {"source_id": "outcome-report_999999", "detail": "fabricated"}
        )

    rows = _edit_json(_rows(), "case_37", "evidence_refs_json", edit)
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_37", "does not exist")


def test_primary_value_mismatch(tmp_path):
    # case_37 reports ad_97 in scope_655 at $11.88 per outcome
    def edit(entries):
        for entry in entries:
            if entry["ad_variant_id"] == "ad_97":
                entry["primary"]["value"] = 12.88
                return

    rows = _edit_json(_rows(), "case_37", "decision_metrics_json", edit)
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_37", "recomputed 11.88 from the raw rows")


def test_primary_status_mismatch(tmp_path):
    def edit(entries):
        for entry in entries:
            if entry["ad_variant_id"] == "ad_97":
                entry["primary"]["status"] = "pending"
                return

    rows = _edit_json(_rows(), "case_37", "decision_metrics_json", edit)
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_37", "primary status for ad_97")


def test_meets_limit_mismatch(tmp_path):
    def edit(entries):
        for entry in entries:
            if entry["secondary"].get("meets_limit") is True:
                entry["secondary"]["meets_limit"] = False
                return

    rows = _edit_json(_rows(), "case_37", "decision_metrics_json", edit)
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_37", "meets_limit")


def test_secondary_value_mismatch(tmp_path):
    def edit(entries):
        for entry in entries:
            if entry["ad_variant_id"] == "ad_97":
                entry["secondary"]["value"] = 1
                return

    rows = _edit_json(_rows(), "case_37", "decision_metrics_json", edit)
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_37", "recomputed")


def test_missing_metrics_entry(tmp_path):
    def edit(entries):
        entries.pop()  # drop the last (ad, scope) entry

    rows = _edit_json(_rows(), "case_37", "decision_metrics_json", edit)
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_37", "missing metrics entry")


def test_ranking_violation(tmp_path):
    # case_37 funds ad_98/scope_655 ($65) then ad_98/scope_656 ($35);
    # dropping the better-ranked first allocation while the budget
    # still had room must fail the ranking check
    def edit(allocations):
        allocations.pop(0)

    rows = _edit_json(_rows(), "case_37", "allocations_json", edit)
    rows = _edit_cell(rows, "case_37", "unallocated_budget_usd", "95")
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_37", "does not follow the ranking rule")


def test_allocation_amount_mismatch(tmp_path):
    # same funded set and order, wrong amount for the first placement
    def edit(allocations):
        allocations[0]["allocation_usd"] = 60

    rows = _edit_json(_rows(), "case_37", "allocations_json", edit)
    rows = _edit_cell(rows, "case_37", "unallocated_budget_usd", "35")
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_37", "expected $65")


# ----------------------------------------------------------------------
# the allocation families (D10, D11, D19), hand-corrupted rows


def test_wrong_block_booked_fails(tmp_path):
    # case_54: the ad_41 block projects 11 qualifying outcomes against
    # ad_42's 7, so booking the ad_42 block instead must fail
    rows = [dict(row) for row in _rows()]
    for row in rows:
        if row["case_id"] == "case_54":
            row["allocations_json"] = json.dumps(
                [
                    {
                        "ad_variant_id": "ad_42",
                        "scope": {"scope_id": "scope_336"},
                        "allocation_usd": 71,
                    }
                ],
                separators=(",", ":"),
                ensure_ascii=False,
            )
            row["unallocated_budget_usd"] = "89"
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_54", "does not follow the ranking rule")


def test_partial_block_fails(tmp_path):
    # a block is booked at its signed $150 amount or not at all (D11)
    def edit(allocations):
        allocations[0]["allocation_usd"] = 100

    rows = _edit_json(_rows(), "case_54", "allocations_json", edit)
    rows = _edit_cell(rows, "case_54", "unallocated_budget_usd", "60")
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_54", "expected $150")


def test_funded_negative_net_reservation_fails(tmp_path):
    # case_470: both reservations compute a negative net (ad_101
    # -35.25, ad_102 -44.00), so the budget must stay unallocated
    rows = [dict(row) for row in _rows()]
    for row in rows:
        if row["case_id"] == "case_470":
            row["allocations_json"] = json.dumps(
                [
                    {
                        "ad_variant_id": "ad_101",
                        "scope": {"scope_id": "scope_564"},
                        "allocation_usd": 135,
                    }
                ],
                separators=(",", ":"),
                ensure_ascii=False,
            )
            row["unallocated_budget_usd"] = "0"
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_470", "expected nothing funded")


def test_wrong_shared_cap_sum_fails(tmp_path):
    # case_82: the $110 shared cap in effect on 2026-10-05 covers
    # ad_135 and ad_136 together; $72 + $53 = $125 fills both ad caps
    # but is over the shared cap (D19)
    def edit(allocations):
        allocations[1]["allocation_usd"] = 53

    rows = _edit_json(_rows(), "case_82", "allocations_json", edit)
    rows = _edit_cell(rows, "case_82", "unallocated_budget_usd", "0")
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_82", "over the $110 shared cap")


def test_block_projected_value_mismatch(tmp_path):
    # case_54: the booked block projects floor($150 x 108 / $1453.08)
    # = 11 qualifying outcomes
    def edit(entries):
        for entry in entries:
            if entry["ad_variant_id"] == "ad_41":
                entry["primary"]["value"] = 12
                return

    rows = _edit_json(_rows(), "case_54", "decision_metrics_json", edit)
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_54", "recomputed 11 from the raw rows")


def test_reservation_net_value_mismatch(tmp_path):
    # case_59: ad_101 projects 21 orders; net 21 x ($9.20 - $0.55) -
    # $135 = $46.65
    def edit(entries):
        for entry in entries:
            if entry["ad_variant_id"] == "ad_101":
                entry["primary"]["value"] = 50
                return

    rows = _edit_json(_rows(), "case_59", "decision_metrics_json", edit)
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_59", "recomputed 46.65")


# ----------------------------------------------------------------------
# comparisons, bounds and creative, hand-corrupted rows


def test_unknown_comparison_id_fails(tmp_path):
    def edit(entries):
        for entry in entries:
            if entry.get("status") == "analyzed":
                entry["comparison_id"] = "ab-test_9999"

    rows = _edit_json(_rows(), "case_41", "comparisons_json", edit)
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_41", "does not exist")


def test_comparison_number_corrupted_fails(tmp_path):
    # case_41: arm_01 pooled $665.35 of spend; a changed number must
    # disagree with the recomputed finding fragment
    def edit(entries):
        for entry in entries:
            if entry.get("status") == "analyzed":
                entry["finding"] = entry["finding"].replace("$665.35", "$1")

    rows = _edit_json(_rows(), "case_41", "comparisons_json", edit)
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_41", "disagree with the raw rows")


def test_bounds_value_mismatch_fails(tmp_path):
    # case_642: worst case (0 + 2 unresolved)/100 = 2%
    def edit(entries):
        for entry in entries:
            if "worst_case_value" in entry:
                entry["worst_case_value"] = 5

    rows = _edit_json(_rows(), "case_642", "decision_metrics_json", edit)
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_642", "recomputed 2")


def test_creative_names_ineligible_ad_fails(tmp_path):
    def edit(entries):
        entries[0]["ad_variant_id"] = "ad_999"

    rows = _edit_json(_rows(), "case_62", "creative_recommendations_json", edit)
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_62", "neither funded nor an eligible ad")


# ----------------------------------------------------------------------
# fallback rows


def test_unjustified_fallback_fails(tmp_path):
    # case_37's question needs no unimplemented rule, so a "not
    # analyzed" row for it is not a justified fallback
    rows = [dict(row) for row in _rows()]
    for row in rows:
        if row["case_id"] == "case_37":
            row["allocations_json"] = "[]"
            row["decision_metrics_json"] = "[]"
            row["creative_recommendations_json"] = "[]"
            row["comparisons_json"] = "[]"
            row["evidence_refs_json"] = "[]"
            row["unallocated_budget_usd"] = "130"
            row["rationale"] = (
                "Request not analyzed: fabricated fallback for a supported "
                "question."
            )
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_37", "no unimplemented family")


def test_fallback_for_supported_family_fails(tmp_path):
    # case_36's question-stated contributions are re-derived by the
    # evaluator now, so a "not analyzed" row for it is not justified
    rows = [dict(row) for row in _rows()]
    for row in rows:
        if row["case_id"] == "case_36":
            row["allocations_json"] = "[]"
            row["decision_metrics_json"] = "[]"
            row["creative_recommendations_json"] = "[]"
            row["comparisons_json"] = "[]"
            row["evidence_refs_json"] = "[]"
            row["unallocated_budget_usd"] = "125"
            row["rationale"] = (
                "Request not analyzed: fabricated fallback for a supported "
                "question."
            )
    _, verdicts = _run(rows, tmp_path)
    _assert_fail(verdicts, "case_36", "no unimplemented family")


# ----------------------------------------------------------------------
# unit checks of the independent re-derivation


def test_shared_cap_extraction_case_82():
    request = _request_rows()["case_82"]
    cap = independent.parse_shared_cap(request["question"], request["as_of"])
    assert cap["ads"] == ["ad_135", "ad_136"]
    assert cap["amount"] == Decimal("110")
    assert cap["effective_on"] == "2026-10-05"


def test_shared_cap_no_row_in_effect():
    question = (
        "The shared cap covers ad_1 and ad_2 together. The shared cap "
        "published and effective on 2026-10-05 is $110."
    )
    with pytest.raises(independent.SharedCapUnverified):
        independent.parse_shared_cap(question, "2026-10-01")


def test_shared_cap_absent():
    assert independent.parse_shared_cap("Fund the best ad.", "2026-10-01") is None


def test_family_detection_labels():
    # every allocation family of the dataset is re-derived by the
    # evaluator, so none of these is a fallback family any more
    requests = _request_rows()
    assert independent.detect_unsupported_family(requests["case_36"]) is None
    assert independent.detect_unsupported_family(requests["case_54"]) is None
    assert independent.detect_unsupported_family(requests["case_358"]) is None
    assert independent.detect_unsupported_family(requests["case_82"]) is None
    # a ranking instruction that is not the default cost-per ranking
    # stays an unimplemented family (D28)
    override = dict(requests["case_358"])
    override["question"] = "Rank the ads by net value per dollar."
    assert independent.detect_unsupported_family(override) == "ranking_override"


def test_parse_contributions_case_36():
    request = _request_rows()["case_36"]
    parsed = independent.parse_contributions(request["question"], request["as_of"])
    assert parsed["terms"] == {"ad_09": Decimal("22"), "ad_11": Decimal("25")}
    assert parsed["effective"] is True
    assert parsed["effective_on"] == "2026-12-15"


def test_parse_contributions_not_effective_at_as_of():
    # D10: terms effective after as_of give no usable economics
    question = (
        "The signed contribution terms published and effective on "
        "2026-12-15 are $22 per qualifying unit for ad_09 and $25 for "
        "ad_11."
    )
    parsed = independent.parse_contributions(question, "2026-12-14")
    assert parsed["terms"] == {}
    assert parsed["effective"] is False


def test_parse_fixed_options_case_293():
    request = _request_rows()["case_293"]
    options = independent.parse_fixed_options(request["question"])
    assert [option["name"] for option in options] == [
        "Seattle video",
        "Boston text",
        "bundle",
    ]
    bundle = options[2]["legs"]
    assert bundle[0] == {
        "ad": "ad_13",
        "market": "Seattle",
        "spend": Decimal("42"),
        "orders": 10,
        "uninstalls": 1,
        "installs": 12,
    }
    assert bundle[1]["ad"] == "ad_12"
    assert bundle[1]["installs"] == 18
    assert bundle[1]["uninstalls"] == 1


def test_parse_market_cap_case_442():
    request = _request_rows()["case_442"]
    assert (
        independent.parse_market_cap(
            request["question"], request["secondary_metric"]
        )
        == Decimal("12")
    )
    request_293 = _request_rows()["case_293"]
    assert (
        independent.parse_market_cap(
            request_293["question"], request_293["secondary_metric"]
        )
        is None
    )


def test_parse_ranking_wording_default():
    # all three scored ranking wordings state the default cost-per
    # ranking, so no override applies (D28)
    for case_id in ("case_358", "case_429", "case_431"):
        request = _request_rows()[case_id]
        assert independent.parse_ranking_wording(request["question"]) == {
            "override": False
        }
    # third-person forms are descriptive, not instructions
    assert independent.parse_ranking_wording(
        "The report ranks ads by installs."
    ) == {"override": False}
    assert independent.parse_ranking_wording(
        "Rank the ads by net value per dollar."
    ) == {"override": True}


def test_parse_zero_misroutes_case_429():
    request = _request_rows()["case_429"]
    assert independent.parse_zero_misroutes(request["question"]) is True
    assert independent.parse_zero_misroutes("Fund the best ad.") is False


def test_parse_bounds_case_642():
    request = _request_rows()["case_642"]
    bounds = independent.parse_bounds(
        request["question"], request["secondary_limit_pct"]
    )
    assert bounds["cohort"] == 100
    assert bounds["misroutes"] == 0
    assert bounds["unresolved"] == 2
    assert bounds["best"] == Fraction(0)
    assert bounds["worst"] == Fraction(2)
    assert bounds["tolerable"] == 2


def test_display_rounds_half_to_even():
    assert independent.display(Fraction(7625, 1000)) == Decimal("7.62")
    assert independent.display(Fraction(3125, 1000)) == Decimal("3.12")
    assert independent.display(Fraction(1, 23) * 100) == Decimal("4.35")


def test_natural_key_order():
    ids = ["ad_100", "ad_2", "ad_12", "scope_9", "scope_10"]
    assert sorted(ids, key=independent.natural_key) == [
        "ad_2",
        "ad_12",
        "ad_100",
        "scope_9",
        "scope_10",
    ]


def test_meets_limit_exact_fraction():
    # 1/23 = 4.35% passes a 6% limit; 2/23 = 8.70% fails (case_03, U4)
    assert independent.meets_limit(Fraction(1) * 100 / 23, "<=", Decimal(6)) is True
    assert independent.meets_limit(Fraction(2) * 100 / 23, "<=", Decimal(6)) is False
    assert independent.meets_limit(None, "<=", Decimal(6)) is None
