"""Independent re-derivation of every scored case (FR-31, CON-02).

This module re-implements the decision rules from ``docs/decisions.md``
on its own, reading the dataset only through ``agent.data_access`` (the
read-only retrieval layer) plus its own read-only SQLite connections
for evidence-ID existence checks.  It never imports ``agent.allocate``,
``agent.metrics``, ``agent.placements`` or ``agent.snapshots``: the
snapshot choice (D15), the exact arithmetic (D14), the pooling (U10),
the ranking, tie-break and sizing (D9, D23, D24, U1, U2) and the
unsupported-family detection (D36) are all rebuilt here, so a defect in
the agent cannot hide behind a shared implementation.

Secondary windows follow D37 (the reference-window comparison of the
old D29 was dropped): ``window_days`` never changes a status.
"""

from __future__ import annotations

import re
import sqlite3
from decimal import Decimal
from fractions import Fraction
from math import floor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from agent.data_access import DataAccess

__all__ = [
    "EvidenceChecker",
    "SharedCapUnverified",
    "allocate_expected",
    "build_placements",
    "detect_unsupported_family",
    "display",
    "natural_key",
    "objective_supported",
    "parse_shared_cap",
]


# ----------------------------------------------------------------------
# IDs


_TRAILING_NUMBER = re.compile(r"(\d+)$")


def natural_key(identifier: str):
    """Sort key ordering IDs by the natural number at their end."""
    match = _TRAILING_NUMBER.search(identifier)
    if match is None:
        return (identifier, -1)
    return (identifier[: match.start()], int(match.group(1)))


# ----------------------------------------------------------------------
# snapshot choice (D15) and exact arithmetic (D14), re-implemented

# D15: a definition disqualifying the row as a qualifying count
_DISQUALIFIERS = ("dashboard", "operational", "provisional", "placeholder", "planning")


def _disqualified(definition) -> bool:
    if not definition:
        return False
    lowered = definition.lower()
    return any(word in lowered for word in _DISQUALIFIERS)


def pick_outcome(rows, success_event):
    """The usable outcome snapshot of one delivery (D15, status table).

    Outcome-stage rows of the success event that survive the
    disqualifier check; the latest by ``reported_on`` then natural id;
    ``pending`` when the count is NULL, else ``confirmed`` (a settled
    zero is a confirmed value of 0).
    """
    usable = [
        row
        for row in rows
        if row["stage"] == "outcome"
        and row["event"] == success_event
        and not _disqualified(row["measurement_definition"])
    ]
    if not usable:
        return {"value": None, "status": "unavailable", "row": None}
    latest = max(
        usable, key=lambda row: (row["reported_on"], natural_key(row["report_id"]))
    )
    if latest["count"] is None:
        return {"value": None, "status": "pending", "row": latest}
    return {"value": latest["count"], "status": "confirmed", "row": latest}


def pick_secondary(rows, metric):
    """The latest secondary snapshot of one metric for one delivery.

    D37: ``window_days`` never changes the status.  ``pending`` when the
    numerator is NULL, ``unavailable`` when the denominator is missing
    or zero, else ``confirmed`` with the exact rate.
    """
    usable = [row for row in rows if row["metric"] == metric]
    if not usable:
        return {"value": None, "status": "unavailable", "row": None}
    latest_row = max(
        usable, key=lambda row: (row["reported_on"], natural_key(row["report_id"]))
    )
    if latest_row["numerator"] is None:
        return {"value": None, "status": "pending", "row": latest_row}
    if latest_row["denominator"] is None or latest_row["denominator"] == 0:
        return {"value": None, "status": "unavailable", "row": latest_row}
    return {
        "value": rate_pct(latest_row["numerator"], latest_row["denominator"]),
        "status": "confirmed",
        "row": latest_row,
    }


def cost_per_outcome(spend, outcomes):
    """Spend per outcome as an exact Fraction; None when undefined (D24)."""
    if outcomes is None or outcomes == 0:
        return None
    return Fraction(spend) / Fraction(outcomes)


def rate_pct(numerator, denominator):
    """Numerator/denominator times 100 as an exact Fraction."""
    if numerator is None or denominator is None or denominator == 0:
        return None
    return Fraction(numerator) * 100 / Fraction(denominator)


def net_value(value_usd, outcomes, spend):
    """value x outcomes - spend as an exact Fraction (U1)."""
    if outcomes is None:
        return None
    return Fraction(value_usd) * Fraction(outcomes) - Fraction(spend)


def meets_limit(value, operator, limit):
    """Inclusive exact comparison (D14); None when the value is None."""
    if value is None:
        return None
    exact = Fraction(value)
    bound = Fraction(limit)
    if operator == "<=":
        return exact <= bound
    if operator == ">=":
        return exact >= bound
    raise ValueError("unsupported operator %r" % (operator,))


def display(value):
    """2-decimal display rounding (half to even) of an exact value.

    Display only: never a decision input.  7.625 prints 7.62 and 3.125
    prints 3.12, matching the sample output.
    """
    if value is None:
        return None
    scaled = Fraction(value) * 100
    negative = scaled < 0
    if negative:
        scaled = -scaled
    whole = floor(scaled)
    remainder = scaled - whole
    if remainder > Fraction(1, 2):
        whole += 1
    elif remainder == Fraction(1, 2) and whole % 2 == 1:
        whole += 1
    result = Decimal(whole).scaleb(-2)
    return -result if negative else result


# ----------------------------------------------------------------------
# placements (eligible scopes, pooled deliveries, caps)


def _pool_outcome(picks):
    """Pool per-delivery outcome picks of one (ad, scope) (U10)."""
    statuses = {pick["status"] for pick in picks}
    if len(statuses) == 1 and statuses == {"unavailable"}:
        return {"value": None, "status": "unavailable", "rows": []}
    if len(statuses) != 1:
        # a partly settled pool is not a confirmed count (D24)
        return {"value": None, "status": "pending", "rows": picks}
    if "pending" in statuses:
        return {"value": None, "status": "pending", "rows": picks}
    total = sum(pick["value"] for pick in picks if pick["value"] is not None)
    return {"value": total, "status": "confirmed", "rows": picks}


def _pool_secondary(picks):
    """Pool numerators and denominators over the deliveries (U10)."""
    statuses = {pick["status"] for pick in picks}
    if len(statuses) == 1:
        status = statuses.pop()
        if status != "confirmed":
            return {"value": None, "status": status, "rows": picks}
    elif "pending" in statuses:
        return {"value": None, "status": "pending", "rows": picks}
    else:
        # any other mix is not established
        return {"value": None, "status": "unavailable", "rows": picks}
    numerator = sum(
        pick["row"]["numerator"]
        for pick in picks
        if pick["row"] is not None and pick["row"]["numerator"] is not None
    )
    denominator = sum(
        pick["row"]["denominator"]
        for pick in picks
        if pick["row"] is not None and pick["row"]["denominator"] is not None
    )
    if denominator == 0:
        return {"value": None, "status": "unavailable", "rows": picks}
    return {
        "value": rate_pct(numerator, denominator),
        "status": "confirmed",
        "rows": picks,
    }


def build_placements(access: DataAccess, request: Dict[str, Any]) -> List[Dict]:
    """One placement per (ad, eligible scope) with data visible at as_of.

    Scopes with ``eligible = 0`` and peer scopes never appear (FR-03);
    a (ad, scope) pair with several deliveries pools them (U10).  The
    ad cap follows D1/D4 (latest limit in effect, zero remaining
    capacity blocks); a NULL scope cap means no scope-level cap (D12).
    """
    case_id = request["case_id"]
    as_of = request["as_of"]
    placements = []
    for scope in access.scopes(case_id):
        if scope["eligible"] != 1:
            continue
        scope_id = scope["scope_id"]
        limits_by_ad = {
            row["ad_id"]: row for row in access.ad_limits_in_effect(scope_id, as_of)
        }
        by_ad: Dict[str, List[Dict[str, Any]]] = {}
        for delivery in access.deliveries(scope_id, as_of):
            by_ad.setdefault(delivery["ad_id"], []).append(delivery)
        for ad_id in sorted(by_ad, key=natural_key):
            deliveries = by_ad[ad_id]
            outcome_picks = [
                pick_outcome(
                    access.outcome_reports(delivery["delivery_id"], as_of),
                    request["success_event"],
                )
                for delivery in deliveries
            ]
            secondary_picks = [
                pick_secondary(
                    access.secondary_reports(delivery["delivery_id"], as_of),
                    request["secondary_metric"],
                )
                for delivery in deliveries
            ]
            limit_row = limits_by_ad.get(ad_id)
            if limit_row is None:
                ad_cap = None  # no ad cap declared
            elif limit_row["remaining_capacity"] == 0:
                ad_cap = Decimal(0)  # D4: zero remaining capacity blocks spend
            else:
                ad_cap = limit_row["max_spend_usd"]
            placements.append(
                {
                    "ad_id": ad_id,
                    "scope_id": scope_id,
                    "deliveries": deliveries,
                    "spend": sum(
                        (delivery["spend_usd"] for delivery in deliveries),
                        Decimal(0),
                    ),
                    "outcome": _pool_outcome(outcome_picks),
                    "secondary": _pool_secondary(secondary_picks),
                    "ad_cap": ad_cap,
                    "scope_cap": scope["max_spend_usd"],
                }
            )
    return placements


# ----------------------------------------------------------------------
# ranking, tie-break and sizing (D9, D23, D24, U1, U2, D16)


_MIN_CONFIRMED = re.compile(r"at least (\d+) confirmed", re.IGNORECASE)

_SUPPORTED_OBJECTIVES = ("cost_per_outcome", "net_value", "max_confirmed_outcomes")


def min_confirmed_outcomes(question) -> Optional[int]:
    """The D16 threshold N from the question text, or None."""
    match = _MIN_CONFIRMED.search(question or "")
    if match is None:
        return None
    return int(match.group(1))


def _rank(value, best="low"):
    """One ranking component: None sorts last, sign set by best order."""
    if value is None:
        return (1, Fraction(0))
    exact = Fraction(value)
    return (0, -exact if best == "high" else exact)


def objective_supported(objective) -> bool:
    """True when the objective has a ranking rule in this evaluator."""
    return objective in _SUPPORTED_OBJECTIVES


def _rank_key(placement, request):
    """The ranking key of one placement for the request's objective.

    cost_per_outcome: lowest spend per outcome first.  net_value: net
    per dollar of spend first (U1).  max_confirmed_outcomes: outcomes
    first, then outcomes per dollar (U2).  Every key ends with the D23
    tie-break: more confirmed outcomes, then natural ad id, then scope
    number — exact fractions throughout.
    """
    objective = request["objective"]
    if objective not in _SUPPORTED_OBJECTIVES:
        raise ValueError("objective %r is not supported" % (objective,))
    outcomes = placement["outcome"]["value"]
    spend = placement["spend"]
    ad_key = natural_key(placement["ad_id"])
    scope_key = natural_key(placement["scope_id"])
    outcomes_or_zero = outcomes or 0
    if objective == "cost_per_outcome":
        cost = cost_per_outcome(spend, outcomes)
        return cost, (
            _rank(cost),
            -outcomes_or_zero,
            ad_key,
            scope_key,
        )
    if objective == "net_value":
        cost = (
            net_value(request["outcome_value_usd"], outcomes, spend)
            if outcomes is not None
            else None
        )
        per_dollar = cost / Fraction(spend) if cost is not None and spend else None
        return cost, (
            _rank(per_dollar, best="high"),
            -outcomes_or_zero,
            ad_key,
            scope_key,
        )
    cost = outcomes
    per_dollar = (
        Fraction(outcomes) / Fraction(spend)
        if outcomes is not None and spend
        else None
    )
    return cost, (
        _rank(outcomes, best="high"),
        _rank(per_dollar, best="high"),
        ad_key,
        scope_key,
    )


def allocate_expected(
    request: Dict[str, Any],
    placements: List[Dict],
    shared_cap: Optional[Dict[str, Any]] = None,
) -> Dict:
    """The expected allocation: rank, gate and size independently.

    Fundable (D24, D16): secondary confirmed with ``meets_limit`` True,
    primary count confirmed and non-zero, and for net_value a positive
    net; a D16 threshold requires at least N pooled confirmed outcomes.
    Each funded placement gets ``min(scope cap left, ad cap, budget
    left)``; the scope cap is shared by all ads in the scope (D9).  A
    shared cap stated in the question (D19) is one more cap, shared by
    the ads it names across all of the case's scopes.
    """
    threshold = min_confirmed_outcomes(request.get("question"))
    objective = request["objective"]
    for placement in placements:
        placement["meets_limit"] = meets_limit(
            placement["secondary"]["value"],
            request["secondary_operator"],
            request["secondary_limit_pct"],
        )
        placement["cost"], placement["rank_key"] = _rank_key(placement, request)

    fundable = []
    for placement in placements:
        if not (
            placement["meets_limit"] is True
            and placement["secondary"]["status"] == "confirmed"
            and placement["outcome"]["status"] == "confirmed"
            and placement["outcome"]["value"]
        ):
            continue
        if (
            objective == "net_value"
            and placement["cost"] is not None
            and placement["cost"] <= 0
        ):
            continue
        if threshold is not None and placement["outcome"]["value"] < threshold:
            continue
        fundable.append(placement)
    fundable.sort(key=lambda placement: placement["rank_key"])

    budget_left = request["budget_usd"]
    scope_left: Dict[str, Optional[Decimal]] = {}
    for placement in placements:
        scope_left.setdefault(placement["scope_id"], placement["scope_cap"])
    shared_ads = frozenset(shared_cap["ads"]) if shared_cap else frozenset()
    shared_left = shared_cap["amount"] if shared_cap else None

    allocations = []
    for placement in fundable:
        caps = [budget_left]
        if placement["ad_cap"] is not None:
            caps.append(placement["ad_cap"])
        scope_cap_left = scope_left[placement["scope_id"]]
        if scope_cap_left is not None:
            caps.append(scope_cap_left)
        if placement["ad_id"] in shared_ads:
            # D19: one combined cap over the ads the question names
            caps.append(shared_left)
        amount = min(caps)
        if amount <= 0:
            continue
        allocations.append(
            {
                "ad_variant_id": placement["ad_id"],
                "scope_id": placement["scope_id"],
                "allocation_usd": amount,
            }
        )
        budget_left -= amount
        if scope_cap_left is not None:
            scope_left[placement["scope_id"]] = scope_cap_left - amount
        if placement["ad_id"] in shared_ads:
            shared_left -= amount

    unallocated = request["budget_usd"] - sum(
        (entry["allocation_usd"] for entry in allocations), Decimal(0)
    )
    return {
        "allocations": allocations,
        "unallocated": unallocated,
        "threshold": threshold,
    }


# ----------------------------------------------------------------------
# unsupported families (D36), detected independently of agent.fallbacks


_I = re.IGNORECASE
# D10: per-ad contributions or incentives stated in the question text
_CONTRIBUTION_RE = re.compile(
    r"signed contribution"
    r"|contribution per (?:qualifying )?(?:unit|order|basket)"
    r"|per-order contribution"
    r"|per-basket contribution"
    r"|whole-order contribution"
    r"|product mix contribution"
    r"|whole pickup basket"
    r"|offer credit"
    r"|first-order credit"
    r"|\$\d+(?:\.\d+)? per (?:qualifying )?(?:unit|order|basket)",
    _I,
)
# D11: indivisible blocks and fixed booking options
_BLOCK_RE = re.compile(
    r"no partial blocks"
    r"|fixed booking options"
    r"|one more \$[\d,]+ block"
    r"|for each block, divide its quoted budget",
    _I,
)
# D28: a ranking instruction that overrides the default order
_RANKING_RE = re.compile(r"\brank\b|\bprefer(?:s)?\b|prioritiz", _I)


def detect_unsupported_family(request: Dict[str, Any]) -> Optional[str]:
    """The D36 family this request belongs to, or None when supported.

    The ``incentive_cost_usd`` column is a per-ad incentive stated in
    the request itself, so it routes to the contribution family without
    any text match (D10).  Shared-cap questions are NOT a family by
    text match: they fall back only when the cap cannot be established
    (see :func:`parse_shared_cap`), so the caller passes that state in
    separately.
    """
    if request.get("incentive_cost_usd") is not None:
        return "contribution_in_question"
    question = request["question"]
    for label, pattern in (
        ("contribution_in_question", _CONTRIBUTION_RE),
        ("indivisible_block", _BLOCK_RE),
        ("ranking_override", _RANKING_RE),
    ):
        if pattern.search(question):
            return label
    return None


# ----------------------------------------------------------------------
# the shared cap stated in the question (D19), extracted independently


class SharedCapUnverified(Exception):
    """The shared cap in the question cannot be established (D19).

    The message says why; the caller treats the case as belonging to
    the ``shared_cap`` fallback family, mirroring the two-path
    disagreement rule of the pipeline.
    """


_SENTENCE_SPLIT = re.compile(r"[.\n]")
_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
_MONEY_RE = re.compile(r"\$([\d,]+(?:\.\d+)?)")
_AD_ID_RE = re.compile(r"\bad_\d+\b")


def parse_shared_cap(question, as_of: str) -> Optional[Dict[str, Any]]:
    """The shared cap in effect at ``as_of``: {ads, amount} or None.

    Independent extraction: scan the question's sentences.  A sentence
    naming the shared cap and the ads it covers "together" gives the
    covered ads; every other shared-cap sentence with a date and a
    dollar amount is a dated cap row.  The row with the latest
    effective date at or before ``as_of`` wins (D19).

    Returns None when the question states no shared cap.  Raises
    :class:`SharedCapUnverified` when a shared cap is stated but the
    ads or the amount in effect cannot be established — the case then
    belongs to the ``shared_cap`` fallback family.
    """
    question = question or ""
    ads: Optional[List[str]] = None
    rows: List[Tuple[str, Decimal]] = []
    for sentence in _SENTENCE_SPLIT.split(question):
        sentence = sentence.strip()
        if "shared cap" not in sentence.lower():
            continue
        if "together" in sentence.lower():
            found = _AD_ID_RE.findall(sentence)
            if len(found) == 2:
                ads = found
            elif ads is None and found:
                raise SharedCapUnverified(
                    "the shared cap covers %d ads, not the two-ad shape "
                    "this evaluator can verify" % (len(found),)
                )
            continue
        date = _DATE_RE.search(sentence)
        amount = _MONEY_RE.search(sentence)
        if date is not None and amount is not None:
            rows.append(
                (date.group(1), Decimal(amount.group(1).replace(",", "")))
            )
    if ads is None and not rows:
        return None  # no shared cap stated
    if ads is None:
        raise SharedCapUnverified(
            "the shared cap rows are stated but the covered ads are not"
        )
    in_effect = [row for row in rows if row[0] <= as_of]
    if not in_effect:
        raise SharedCapUnverified(
            "no shared cap row is in effect at as_of %s" % (as_of,)
        )
    latest_date = max(row[0] for row in in_effect)
    amounts = [row[1] for row in in_effect if row[0] == latest_date]
    if len(amounts) != 1:
        raise SharedCapUnverified(
            "shared cap rows on one effective date disagree"
        )
    return {
        "ads": list(ads),
        "amount": amounts[0],
        "effective_on": latest_date,
    }


# ----------------------------------------------------------------------
# evidence-ID existence and cutoff checks (own read-only connections)


class EvidenceChecker:
    """Existence and cutoff checks for ``evidence_refs_json`` source IDs.

    Opens its own read-only SQLite connections (CON-02 lets the
    evaluator read the data itself) and resolves each source ID to its
    table; report-type sources must carry ``reported_on <= as_of`` and
    ad-limit rows also ``effective_on <= as_of`` (D1).  Every query is
    a string literal with a ``?`` placeholder; the source ID only ever
    travels as a parameter.
    """

    def __init__(self, dataset_dir):
        self.dataset_dir = Path(dataset_dir)
        self._connections: Dict[str, sqlite3.Connection] = {}

    def _connect(self, filename: str) -> sqlite3.Connection:
        connection = self._connections.get(filename)
        if connection is None:
            path = self.dataset_dir / filename
            uri = "file:%s?mode=ro" % (path,)
            connection = sqlite3.connect(uri, uri=True)
            self._connections[filename] = connection
        return connection

    def close(self) -> None:
        for connection in self._connections.values():
            connection.close()
        self._connections = {}

    # prefix -> (sqlite file, literal parameterized query, the date
    # columns it selects, checked against as_of)
    _SOURCES = (
        (
            "outcome-report_",
            "outcome_reports.sqlite",
            "SELECT reported_on FROM outcome_reports WHERE report_id = ?",
            ("reported_on",),
        ),
        (
            "secondary-report_",
            "secondary_reports.sqlite",
            "SELECT reported_on FROM secondary_reports WHERE report_id = ?",
            ("reported_on",),
        ),
        (
            "ad-limit_",
            "ad_limits.sqlite",
            "SELECT reported_on, effective_on FROM ad_limits WHERE limit_id = ?",
            ("reported_on", "effective_on"),
        ),
        (
            "delivery_",
            "delivery_report.sqlite",
            "SELECT delivery_date FROM delivery_report WHERE delivery_id = ?",
            ("delivery_date",),
        ),
        (
            "ab-test_",
            "ab_tests.sqlite",
            "SELECT reported_on FROM ab_tests WHERE comparison_id = ?",
            ("reported_on",),
        ),
        (
            "video-segment_",
            "video_segment_metrics.sqlite",
            "SELECT reported_on FROM video_segment_metrics"
            " WHERE segment_report_id = ?",
            ("reported_on",),
        ),
        (
            "scope_",
            "case_scopes.sqlite",
            "SELECT 1 FROM case_scopes WHERE scope_id = ?",
            (),
        ),
        (
            "ad_",
            "ads.sqlite",
            "SELECT 1 FROM ads WHERE ad_id = ?",
            (),
        ),
    )

    def check(self, source_id, as_of: str, known_case_ids) -> Optional[str]:
        """A problem description for this source ID, or None when valid."""
        if not source_id or not isinstance(source_id, str):
            return "evidence source_id %r is not a non-empty string" % (source_id,)
        if source_id.startswith("case_"):
            if source_id in known_case_ids:
                return None
            return "evidence source_id %s is not a request case_id" % (source_id,)
        for prefix, filename, query, date_columns in self._SOURCES:
            if not source_id.startswith(prefix):
                continue
            connection = self._connect(filename)
            row = connection.execute(query, (source_id,)).fetchone()
            if row is None:
                return "evidence source_id %s does not exist" % (source_id,)
            for column, value in zip(date_columns, row):
                if value is None or value <= as_of:
                    continue
                return "evidence source_id %s is dated %s, after as_of %s" % (
                    source_id,
                    value,
                    as_of,
                )
            return None
        return "evidence source_id %s has an unrecognized prefix" % (source_id,)
