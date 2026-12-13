"""Independent re-derivation of every scored case (FR-31, CON-02).

This module re-implements the decision rules from ``docs/decisions.md``
on its own, reading the dataset only through ``agent.data_access`` (the
read-only retrieval layer) plus its own read-only SQLite connections
for evidence-ID existence checks.  It never imports ``agent.allocate``,
``agent.metrics``, ``agent.placements``, ``agent.blocks`` or any
contribution module: the snapshot choice (D15), the exact arithmetic
(D14), the pooling (U10), the ranking, tie-break and sizing (D9, D23,
D24, U1, U2), the shared caps (D19), the indivisible blocks and fixed
booking options (D11), the question-stated contributions and
finance-terms reservations (D10), the ranking wording and the
zero-misroute gate (D28), the bounds (D21) and the test prices (D22)
are all rebuilt here with this module's own regexes and arithmetic, so
a defect in the agent cannot hide behind a shared implementation.

Secondary windows follow D37 (the reference-window comparison of the
old D29 was dropped): ``window_days`` never changes a status.  Where
this module's independent derivation disagrees with the pipeline, the
evaluator reports a FAIL with both readings; the agent is never
"fixed" from here.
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
    "IndependentUnverified",
    "SharedCapUnverified",
    "block_price",
    "derive_expected",
    "build_placements",
    "detect_unsupported_family",
    "display",
    "floor_projection",
    "natural_key",
    "objective_supported",
    "parse_block_mode",
    "parse_bounds",
    "parse_contributions",
    "parse_fixed_options",
    "parse_market_cap",
    "parse_ranking_wording",
    "parse_request",
    "parse_shared_cap",
    "parse_test_prices",
    "parse_zero_misroutes",
    "reservation_terms",
]


class IndependentUnverified(Exception):
    """This module's own two extraction paths disagree on a prose number.

    The message says which input could not be established; the evaluator
    turns this into a FAIL for the case (a disagreement with the
    pipeline's reading is a finding, not something to paper over).
    """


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
    """value x outcomes - spend as an exact Fraction (U1).

    None when the outcomes or the value per unit are unknown (D10: an
    ad without usable economics has no net value).
    """
    if outcomes is None or value_usd is None:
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


def floor_projection(price, outcomes, spend):
    """Floor of the exact price x outcomes / spend (D14, D11)."""
    if spend is None or spend == 0 or outcomes is None:
        return None
    return floor(Fraction(price) * Fraction(outcomes) / Fraction(spend))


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


def build_placements(
    access: DataAccess,
    request: Dict[str, Any],
    zero_misroutes: bool = False,
) -> List[Dict]:
    """One placement per (ad, eligible scope) with data visible at as_of.

    Scopes with ``eligible = 0`` and peer scopes never appear (FR-03);
    a (ad, scope) pair with several deliveries pools them (U10).  The
    ad cap follows D1/D4 (latest limit in effect, zero remaining
    capacity blocks); a NULL scope cap means no scope-level cap (D12).
    The limit row's id, reason and the scope's region are carried for
    the D11 block/reservation derivations, and the pooled
    ``live_mode_misrouting_rate`` when the question gates on it (D28).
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
            misroute = None
            if zero_misroutes:
                # D28: the separate live-mode routing review, pooled over
                # the placement's deliveries like the secondary
                misroute = _pool_secondary(
                    [
                        pick_secondary(
                            access.secondary_reports(
                                delivery["delivery_id"], as_of
                            ),
                            "live_mode_misrouting_rate",
                        )
                        for delivery in deliveries
                    ]
                )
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
                    "region": scope["region"],
                    "deliveries": deliveries,
                    "spend": sum(
                        (delivery["spend_usd"] for delivery in deliveries),
                        Decimal(0),
                    ),
                    "outcome": _pool_outcome(outcome_picks),
                    "secondary": _pool_secondary(secondary_picks),
                    "misroute": misroute,
                    "ad_cap": ad_cap,
                    "ad_limit_id": limit_row["limit_id"] if limit_row else None,
                    "ad_limit_reason": (
                        limit_row["reason"] if limit_row else None
                    ),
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


def _rank_key(placement, request, contributions):
    """The ranking key of one placement for the request's objective.

    cost_per_outcome: lowest spend per outcome first.  net_value: net
    per dollar of spend first (U1); the value per qualifying unit is
    the request's ``outcome_value_usd`` or the per-ad signed
    contribution stated in the question (D10), and an ad with neither
    has no economics.  max_confirmed_outcomes: outcomes first, then
    outcomes per dollar (U2).  Every key ends with the D23 tie-break:
    more confirmed outcomes, then natural ad id, then scope number —
    exact fractions throughout.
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
        value = contributions.get(
            placement["ad_id"], request["outcome_value_usd"]
        )
        cost = net_value(value, outcomes, spend)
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


# ----------------------------------------------------------------------
# question parsing (own regexes; D10, D11, D19, D21, D22, D28)

_SENTENCE_SPLIT = re.compile(r"[.\n]")
_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
_MONEY_RE = re.compile(r"\$([\d,]+(?:\.\d+)?)")
_AD_ID_RE = re.compile(r"\bad_\d+\b")


def _sentences(question) -> List[str]:
    return [part.strip() for part in _SENTENCE_SPLIT.split(question or "") if part.strip()]


def _money(text) -> Decimal:
    return Decimal(text.replace(",", ""))


# D10 shape 1: "The signed contribution terms published and effective
# on 2026-12-15 are $22 per qualifying unit for ad_09 and $25 for
# ad_11."  Path A: one structured pattern.  Path B: a sentence scan for
# "$N ... for ad_N" pairs inside the terms sentence.
_CONTRIB_A = re.compile(
    r"contribution terms published and effective on (\d{4}-\d{2}-\d{2})"
    r" are \$([\d,]+(?:\.\d+)?) per qualifying unit for (ad_\d+)"
    r" and \$([\d,]+(?:\.\d+)?) for (ad_\d+)",
    re.IGNORECASE,
)
_CONTRIB_PAIR_B = re.compile(
    r"\$([\d,]+(?:\.\d+)?)\D{0,40}?for (ad_\d+)", re.IGNORECASE
)


def parse_contributions(question, as_of: str) -> Optional[Dict[str, Any]]:
    """The per-ad contribution terms stated in the question (D10).

    Returns ``{"terms": {ad_id: Decimal}, "effective_on": date,
    "effective": bool}`` or None when the question states no terms.
    Terms effective after ``as_of`` give no usable economics (D10): the
    terms come back empty so no ad is fundable on value.  Raises
    :class:`IndependentUnverified` when this module's two extraction
    paths disagree.
    """
    match = _CONTRIB_A.search(question or "")
    if match is None:
        return None
    effective_on = match.group(1)
    terms_a = {
        match.group(3): _money(match.group(2)),
        match.group(5): _money(match.group(4)),
    }
    terms_b: Dict[str, Decimal] = {}
    for sentence in _sentences(question):
        if "contribution terms" not in sentence.lower():
            continue
        for amount, ad in _CONTRIB_PAIR_B.findall(sentence):
            terms_b[ad] = _money(amount)
    if terms_a != terms_b:
        raise IndependentUnverified(
            "the two contribution extraction paths disagree: %r vs %r"
            % (terms_a, terms_b)
        )
    effective = effective_on <= as_of
    return {
        "terms": terms_a if effective else {},
        "effective_on": effective_on,
        "effective": effective,
    }


# D11: the mode wordings
_BLOCK_MODE = re.compile(r"no partial blocks", re.IGNORECASE)
_RESERVATION_MODE = re.compile(r"full-budget alternatives", re.IGNORECASE)
_OPTIONS_MODE = re.compile(r"fixed booking options|cannot be prorated", re.IGNORECASE)


def parse_block_mode(question) -> bool:
    """Whether the question books signed indivisible blocks (D11)."""
    return _BLOCK_MODE.search(question or "") is not None


def parse_reservation_mode(question) -> bool:
    """Whether the question compares full-budget reservations (D10/D11)."""
    return _RESERVATION_MODE.search(question or "") is not None


# D11 fixed booking options.  Path A: structured patterns over the
# whole text.  Path B: keyword-anchored mini-patterns per sentence.
_OPTION_STANDALONE_A = re.compile(
    r"([A-Za-z][\w ]*?): spend \$([\d,]+(?:\.\d+)?) on (ad_\d+) in"
    r" ([A-Za-z][\w\- ]*?) for (\d+) qualifying orders from (\d+) installs"
    r" with (\d+) expected uninstall",
    re.IGNORECASE,
)
_OPTION_BUNDLE_LEG_A = re.compile(
    r"\$([\d,]+(?:\.\d+)?) on ([A-Za-z][\w\- ]*?) (ad_\d+) for"
    r" (\d+)(?: qualifying orders)?",
    re.IGNORECASE,
)
_OPTION_BUNDLE_RATE_A = re.compile(
    r"(\d+) uninstall from (\d+) ([A-Za-z][\w\- ]*?) installs"
    r"(?: and (\d+) from (\d+) ([A-Za-z][\w\- ]*?) installs)?",
    re.IGNORECASE,
)

_B_INT_ORDERS = re.compile(r"(\d+)\s+qualifying orders", re.IGNORECASE)
_B_INT_UNINSTALLS = re.compile(r"(\d+)\s+expected uninstall", re.IGNORECASE)
_B_INT_INSTALLS = re.compile(r"from\s+(\d+)\s+installs", re.IGNORECASE)
_B_AD = re.compile(r"on\s+(ad_\d+)", re.IGNORECASE)
_B_MARKET = re.compile(r"in\s+([A-Za-z][\w\- ]*?)\s+for", re.IGNORECASE)


def _option_leg_b(sentence) -> Optional[Dict[str, Any]]:
    """Path B for one standalone option sentence, or None."""
    spend = _MONEY_RE.search(sentence)
    ad = _B_AD.search(sentence)
    market = _B_MARKET.search(sentence)
    if not (spend and ad and market):
        return None
    numbers = {}
    for key, pattern in (
        ("orders", _B_INT_ORDERS),
        ("uninstalls", _B_INT_UNINSTALLS),
        ("installs", _B_INT_INSTALLS),
    ):
        match = pattern.search(sentence)
        if match is None:
            return None
        numbers[key] = int(match.group(1))
    return {
        "ad": ad.group(1),
        "market": market.group(1).strip(),
        "spend": _money(spend.group(1)),
        "orders": numbers["orders"],
        "installs": numbers["installs"],
        "uninstalls": numbers["uninstalls"],
    }


def _fixed_options_b(question: str):
    """Path B: the standalone legs, bundle legs and bundle rates."""
    standalone = []
    bundle_legs = []
    rates: Dict[str, Tuple[int, int]] = {}
    bundle_sentence = None
    rates_sentence = None
    for sentence in _sentences(question):
        lowered = sentence.lower()
        if "qualifying orders" in lowered and "bundle" in lowered:
            bundle_sentence = sentence
        elif "qualifying orders" in lowered:
            leg = _option_leg_b(sentence)
            if leg is not None:
                standalone.append(leg)
        elif "bundle projects" in lowered:
            rates_sentence = sentence
    if bundle_sentence is not None:
        for fragment in re.split(r"\band\b", bundle_sentence, flags=re.IGNORECASE):
            spend = _MONEY_RE.search(fragment)
            ad = _AD_ID_RE.search(fragment)
            orders = _B_INT_ORDERS.search(fragment) or re.search(
                r"for\s+(\d+)\s*$", fragment.strip(), re.IGNORECASE
            )
            market = re.search(
                r"on\s+([A-Za-z][\w\- ]*?)\s+ad_\d+", fragment, re.IGNORECASE
            )
            if spend and ad and orders and market:
                bundle_legs.append(
                    {
                        "ad": ad.group(0),
                        "market": market.group(1).strip(),
                        "spend": _money(spend.group(1)),
                        "orders": int(orders.group(1)),
                    }
                )
    if rates_sentence is not None:
        for fragment in re.split(r"\band\b", rates_sentence, flags=re.IGNORECASE):
            uninstalls = re.search(r"(\d+)\s+uninstall", fragment, re.IGNORECASE) or re.search(
                r"(\d+)\s+from", fragment, re.IGNORECASE
            )
            installs = re.search(
                r"from\s+(\d+)\s+[A-Za-z][A-Za-z\- ]*?installs",
                fragment,
                re.IGNORECASE,
            )
            market = re.search(
                r"([A-Za-z][A-Za-z\- ]*?)\s+installs", fragment, re.IGNORECASE
            )
            if uninstalls and installs and market:
                rates[market.group(1).strip().lower()] = (
                    int(uninstalls.group(1)),
                    int(installs.group(1)),
                )
    return standalone, bundle_legs, rates


def parse_fixed_options(question) -> Optional[List[Dict[str, Any]]]:
    """The fixed booking options stated in the question (D11), or None.

    Returns a list of options; a standalone option is one leg, the
    two-market bundle is two legs plus its projected uninstall and
    install counts per leg.  Raises :class:`IndependentUnverified`
    when the two extraction paths disagree or the wording is not the
    expected shape.
    """
    if _OPTIONS_MODE.search(question or "") is None:
        return None
    options_a = []
    for match in _OPTION_STANDALONE_A.finditer(question or ""):
        options_a.append(
            {
                "name": match.group(1),
                "legs": [
                    {
                        "ad": match.group(3),
                        "market": match.group(4).strip(),
                        "spend": _money(match.group(2)),
                        "orders": int(match.group(5)),
                        "installs": int(match.group(6)),
                        "uninstalls": int(match.group(7)),
                    }
                ],
            }
        )
    bundle_legs_a = []
    for match in _OPTION_BUNDLE_LEG_A.finditer(question or ""):
        bundle_legs_a.append(
            {
                "ad": match.group(3),
                "market": match.group(2).strip(),
                "spend": _money(match.group(1)),
                "orders": int(match.group(4)),
            }
        )
    bundle_rates_a: Dict[str, Tuple[int, int]] = {}
    rate_match = _OPTION_BUNDLE_RATE_A.search(question or "")
    if rate_match:
        bundle_rates_a[rate_match.group(3).strip().lower()] = (
            int(rate_match.group(1)),
            int(rate_match.group(2)),
        )
        if rate_match.group(4):
            bundle_rates_a[rate_match.group(6).strip().lower()] = (
                int(rate_match.group(4)),
                int(rate_match.group(5)),
            )
    standalone_b, bundle_legs_b, rates_b = _fixed_options_b(question or "")
    key_a = sorted(
        (leg["ad"], leg["market"].lower(), leg["spend"], leg["orders"],
         leg["installs"], leg["uninstalls"])
        for option in options_a
        for leg in option["legs"]
    )
    key_b = sorted(
        (leg["ad"], leg["market"].lower(), leg["spend"], leg["orders"],
         leg["installs"], leg["uninstalls"])
        for leg in standalone_b
    )
    if key_a != key_b:
        raise IndependentUnverified(
            "the two booking-option extraction paths disagree on the "
            "standalone options: %r vs %r" % (key_a, key_b)
        )
    bundle_key_a = sorted(
        (leg["ad"], leg["market"].lower(), leg["spend"], leg["orders"])
        for leg in bundle_legs_a
    )
    bundle_key_b = sorted(
        (leg["ad"], leg["market"].lower(), leg["spend"], leg["orders"])
        for leg in bundle_legs_b
    )
    if bundle_key_a != bundle_key_b:
        raise IndependentUnverified(
            "the two booking-option extraction paths disagree on the "
            "bundle: %r vs %r" % (bundle_key_a, bundle_key_b)
        )
    if {k: list(v) for k, v in bundle_rates_a.items()} != {
        k: list(v) for k, v in rates_b.items()
    }:
        raise IndependentUnverified(
            "the two booking-option extraction paths disagree on the "
            "projected uninstall counts: %r vs %r"
            % (bundle_rates_a, rates_b)
        )
    if not options_a or not bundle_legs_a or not bundle_rates_a:
        raise IndependentUnverified(
            "the booking-option wording is not the expected shape"
        )
    legs = []
    for leg in bundle_legs_a:
        market = leg["market"].lower()
        if market not in bundle_rates_a:
            raise IndependentUnverified(
                "no projected uninstall counts for bundle market %r"
                % (leg["market"],)
            )
        uninstalls, installs = bundle_rates_a[market]
        legs.append(dict(leg, uninstalls=uninstalls, installs=installs))
    return options_a + [{"name": "bundle", "legs": legs}]


# case_442 wording: "There is also a 12% uninstall cap in every funded
# market" (an extra per-market ceiling, applied when its named metric
# word is the request's secondary metric)
_MARKET_CAP_RE = re.compile(
    r"(\d+(?:\.\d+)?)% (\w+) cap in every funded market", re.IGNORECASE
)


def parse_market_cap(question, secondary_metric) -> Optional[Decimal]:
    """The per-market ceiling the question adds, or None."""
    match = _MARKET_CAP_RE.search(question or "")
    if match is None:
        return None
    if match.group(2).lower() not in (secondary_metric or "").lower():
        return None
    return Decimal(match.group(1))


# D28: the ranking wording.  A bare imperative ranking verb (rank,
# prefer, prioritize) whose sentence also says "cost per" states the
# default cost-per ranking, so no override applies.  Third-person
# forms ("the report ranks ads by installs") are descriptive and
# ignored.  Any other imperative ranking instruction is a rule this
# evaluator cannot re-derive.
_RANK_VERB = re.compile(r"\b(?:rank|prefer|prioritize)\b", re.IGNORECASE)


def parse_ranking_wording(question) -> Dict[str, Any]:
    """Whether the question's wording overrides the default ranking.

    Returns ``{"override": bool}``; ``override`` is True only for an
    imperative ranking instruction that does not state the default
    cost-per ranking (no other ranking is implemented here).
    """
    for sentence in _sentences(question):
        if _RANK_VERB.search(sentence) and "cost per" not in sentence.lower():
            return {"override": True}
    return {"override": False}


# D28, case_429: "Require zero live-mode misroutes in the separate
# live-mode routing review" — an extra eligibility gate, checked
# separately from the secondary floor
_ZERO_MISROUTES_A = re.compile(r"require zero live-mode misroutes", re.IGNORECASE)


def parse_zero_misroutes(question) -> bool:
    """Whether the question gates funding on zero live-mode misroutes.

    Two paths: the phrase itself and a sentence scan for "zero" and
    "misroute".  A disagreement raises :class:`IndependentUnverified`.
    """
    a = _ZERO_MISROUTES_A.search(question or "") is not None
    b = False
    for sentence in _sentences(question):
        lowered = sentence.lower()
        if "misroute" in lowered and "zero" in lowered:
            b = True
            break
    if a != b:
        raise IndependentUnverified(
            "the two zero-misroute wording paths disagree"
        )
    return a


# D21: the pending-audit bounds asked for in the question ("It covers
# a fixed 100-checkout cohort: 98 have been adjudicated and two are
# unresolved. ... records 0 misroutes among the 98 ...")
_BOUNDS_ASK = re.compile(r"worst[\s-]case|tolerable", re.IGNORECASE)
_COHORT_RE = re.compile(
    r"(?:fixed\s*)?(\d+)[\s-]*(?:checkout|install|order)?\s*cohort",
    re.IGNORECASE,
)
_ADJUDICATED_RE = re.compile(r"(\d+)\s+(?:have been |are )?adjudicated", re.IGNORECASE)
_UNRESOLVED_RE = re.compile(
    r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:are |is )?unresolved",
    re.IGNORECASE,
)
_MISROUTES_RE = re.compile(r"(\d+)\s+misroutes?\s+among", re.IGNORECASE)
_WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}


def _word_count(match) -> Optional[int]:
    if match is None:
        return None
    text = match.group(1).lower()
    if text in _WORD_NUMBERS:
        return _WORD_NUMBERS[text]
    return int(text)


def parse_bounds(question, limit_pct) -> Optional[Dict[str, Any]]:
    """{best, worst, tolerable} of the pending audit, or None.

    ``best`` is the observed misroute rate over the fixed cohort,
    ``worst`` adds every unresolved item (each adds at most one, the
    denominator stays the cohort), and ``tolerable`` is how many more
    misroutes fit under the limit: floor(limit% x cohort) - observed.
    """
    if not _BOUNDS_ASK.search(question or ""):
        return None
    cohort = _word_count(_COHORT_RE.search(question or ""))
    unresolved = _word_count(_UNRESOLVED_RE.search(question or ""))
    misroutes = _word_count(_MISROUTES_RE.search(question or ""))
    if cohort is None or unresolved is None or misroutes is None:
        return None
    best = rate_pct(misroutes, cohort)
    worst = rate_pct(misroutes + unresolved, cohort)
    tolerable = floor(Fraction(limit_pct) * cohort / 100) - misroutes
    return {
        "cohort": cohort,
        "misroutes": misroutes,
        "unresolved": unresolved,
        "best": best,
        "worst": worst,
        "tolerable": tolerable,
    }


# D22: the per-arm test price and one-time fee stated in the question
# ("at least $27 of media per arm plus a one-time $6 setup fee")
_PER_ARM_A = re.compile(
    r"\$([\d,]+(?:\.\d+)?)\s*(?:of media\s*)?[\s-]*(?:for each arm|per[\s-]?arm)",
    re.IGNORECASE,
)
_FEE_A = re.compile(
    r"\$([\d,]+(?:\.\d+)?)\s*(?:one[\s-]time\s*)?(?:setup\s*)?fee",
    re.IGNORECASE,
)


def parse_test_prices(question) -> Optional[Dict[str, Decimal]]:
    """{per_arm, fee} from the question, or None when not established.

    Two paths: the structured patterns and a sentence scan.  A
    disagreement returns None (the prices cannot be verified either
    way); no stated per-arm price also returns None.
    """
    per_arm_a = _PER_ARM_A.search(question or "")
    fee_a = _FEE_A.search(question or "")
    per_arm_b = None
    fee_b = None
    for sentence in _sentences(question):
        lowered = sentence.lower()
        if per_arm_b is None and (
            "each arm" in lowered or "per arm" in lowered or "per-arm" in lowered
        ):
            found = _MONEY_RE.findall(sentence)
            if found:
                # the per-arm price leads the sentence
                per_arm_b = _money(found[0])
        if fee_b is None and "fee" in lowered:
            found = _MONEY_RE.findall(sentence)
            if found:
                # the fee trails the sentence
                fee_b = _money(found[-1])
    per_arm = _money(per_arm_a.group(1)) if per_arm_a else None
    fee = _money(fee_a.group(1)) if fee_a else None
    if per_arm is None:
        return None
    if per_arm != per_arm_b or (fee or Decimal(0)) != (fee_b or Decimal(0)):
        return None
    return {"per_arm": per_arm, "fee": fee or Decimal(0)}


def parse_request(request: Dict[str, Any]) -> Dict[str, Any]:
    """This module's own parse of one request's question inputs.

    Raises :class:`IndependentUnverified` when a prose number cannot
    be established; the caller turns that into a FAIL for the case.
    """
    question = request.get("question") or ""
    options = parse_fixed_options(question)
    if options is not None:
        mode = "options"
    elif parse_block_mode(question):
        mode = "block"
    elif parse_reservation_mode(question):
        mode = "reservation"
    else:
        mode = "normal"
    return {
        "mode": mode,
        "options": options,
        "market_cap": parse_market_cap(question, request["secondary_metric"]),
        "contributions": parse_contributions(question, request["as_of"]),
        "zero_misroutes": parse_zero_misroutes(question),
        "ranking_override": parse_ranking_wording(question)["override"],
    }


def detect_unsupported_family(request: Dict[str, Any]) -> Optional[str]:
    """The D36 family this request belongs to, or None when supported.

    Every allocation family of this dataset is re-derived here (D19
    shared caps through :func:`parse_shared_cap`, D11 blocks, fixed
    options and reservations, D10 contributions, D28 ranking wording
    and the zero-misroute gate), so the only text-detected unsupported
    family left is a ranking instruction that states a rule this
    evaluator cannot re-derive.
    """
    if parse_ranking_wording(request.get("question") or "")["override"]:
        return "ranking_override"
    return None


# ----------------------------------------------------------------------
# the shared cap stated in the question (D19), extracted independently


class SharedCapUnverified(Exception):
    """The shared cap in the question cannot be established (D19).

    The message says why; the caller treats the case as belonging to
    the ``shared_cap`` fallback family, mirroring the two-path
    disagreement rule of the pipeline.
    """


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
# D11/D10 rows of ad_limits: the signed block price and the signed
# finance-terms reservation

_BOOKING_REASON = re.compile(r"signed indivisible booking", re.IGNORECASE)
_BOOKING_TOTAL = re.compile(r"\$([\d,]+(?:\.\d+)?) total")
_FINANCE_REASON = re.compile(r"finance terms", re.IGNORECASE)
_FINANCE_PRICE = re.compile(r"full \$([\d,]+(?:\.\d+)?) booking", re.IGNORECASE)
_FINANCE_CONTRIB = re.compile(
    r"Contribution is \$([\d,]+(?:\.\d+)?) per qualifying order",
    re.IGNORECASE,
)


def block_price(placement) -> Optional[Decimal]:
    """The signed block price of one placement, or None (D11).

    The price is read twice: from the limit row's ``max_spend_usd``
    and from the "$N total" inside its reason text.  A row that is not
    a signed indivisible booking is not a block candidate; a signed
    row whose two prices disagree, or that states no total, raises
    :class:`IndependentUnverified`.
    """
    reason = placement.get("ad_limit_reason")
    if not reason or _BOOKING_REASON.search(reason) is None:
        return None
    match = _BOOKING_TOTAL.search(reason)
    if match is None:
        raise IndependentUnverified(
            "signed booking row %s states no total price"
            % (placement.get("ad_limit_id"),)
        )
    stated = _money(match.group(1))
    if stated != placement["ad_cap"]:
        raise IndependentUnverified(
            "signed booking row %s states $%s but caps at $%s"
            % (placement.get("ad_limit_id"), stated, placement["ad_cap"])
        )
    return stated


def reservation_terms(placement) -> Optional[Tuple[Decimal, Decimal]]:
    """(price, contribution) from the signed finance-terms row, or None.

    The price is read twice: from the row's ``max_spend_usd`` and from
    the "full $N booking" inside its reason text; the contribution is
    the "$N per qualifying order" of the same text.  A signed row
    whose prices disagree, or that states no price or contribution,
    raises :class:`IndependentUnverified`.
    """
    reason = placement.get("ad_limit_reason")
    if not reason or _FINANCE_REASON.search(reason) is None:
        return None
    price_match = _FINANCE_PRICE.search(reason)
    contrib_match = _FINANCE_CONTRIB.search(reason)
    if price_match is None or contrib_match is None:
        raise IndependentUnverified(
            "finance-terms row %s states no full booking price or "
            "contribution" % (placement.get("ad_limit_id"),)
        )
    price = _money(price_match.group(1))
    if price != placement["ad_cap"]:
        raise IndependentUnverified(
            "finance-terms row %s states a full $%s booking but caps at "
            "$%s" % (placement.get("ad_limit_id"), price, placement["ad_cap"])
        )
    return price, _money(contrib_match.group(1))


# ----------------------------------------------------------------------
# the expected allocation and metrics, per mode


def derive_expected(
    request: Dict[str, Any],
    placements: List[Dict],
    parsed: Optional[Dict[str, Any]] = None,
    shared_cap: Optional[Dict[str, Any]] = None,
) -> Dict:
    """The expected allocation and metrics, re-derived per mode.

    Modes (D11/D10): ``options`` (fixed booking options stated in the
    question), ``block`` (at most one complete signed block),
    ``reservation`` (at most one full-budget finance-terms reservation
    at positive net) and ``normal`` (rank by the objective and fill to
    the caps).  Returns ``{"allocations", "unallocated", "mode",
    "metrics"}`` where ``metrics`` maps (ad, scope) to the expected
    primary value/status, secondary value/status and ``meets_limit``
    for the ``decision_metrics_json`` check.
    """
    parsed = parsed or {}
    mode = parsed.get("mode") or "normal"
    if mode == "options":
        return _derive_options(request, placements, parsed)
    if mode == "block":
        return _derive_blocks(request, placements)
    if mode == "reservation":
        return _derive_reservations(request, placements)
    return _derive_normal(request, placements, parsed, shared_cap)


def _derive_normal(request, placements, parsed, shared_cap) -> Dict:
    """Rank by the objective and fill to the caps (D9, D23, D24)."""
    objective = request["objective"]
    contributions = ((parsed.get("contributions") or {}).get("terms")) or {}
    threshold = min_confirmed_outcomes(request.get("question"))
    zero_misroutes = bool(parsed.get("zero_misroutes"))
    metrics: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for placement in placements:
        placement["meets_limit"] = meets_limit(
            placement["secondary"]["value"],
            request["secondary_operator"],
            request["secondary_limit_pct"],
        )
        placement["cost"], placement["rank_key"] = _rank_key(
            placement, request, contributions
        )
        metrics[(placement["ad_id"], placement["scope_id"])] = {
            "primary": placement["cost"],
            "primary_status": placement["outcome"]["status"],
            "secondary": placement["secondary"]["value"],
            "secondary_status": placement["secondary"]["status"],
            "meets_limit": placement["meets_limit"],
        }

    fundable = []
    for placement in placements:
        if not (
            placement["meets_limit"] is True
            and placement["secondary"]["status"] == "confirmed"
            and placement["outcome"]["status"] == "confirmed"
            and placement["outcome"]["value"]
        ):
            continue
        if objective == "net_value":
            # D10: no usable value per unit means no economics; a net
            # at or below zero is not funded either
            if placement["cost"] is None or placement["cost"] <= 0:
                continue
        if threshold is not None and placement["outcome"]["value"] < threshold:
            continue
        if zero_misroutes:
            # D28: the separate live-mode routing review must be zero
            misroute = placement.get("misroute")
            if not (
                misroute is not None
                and misroute["status"] == "confirmed"
                and misroute["value"] == 0
            ):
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
        "mode": "normal",
        "metrics": metrics,
        "threshold": threshold,
    }


def _derive_blocks(request, placements) -> Dict:
    """D11: book at most one complete block at its signed amount.

    Projection: floor(block price x historical outcomes / historical
    spend).  Eligibility: a confirmed, passing, settled historical
    secondary; a confirmed non-zero historical outcome count; a price
    that fits the budget and the scope cap when one exists.  Ranking:
    the projected qualifying count, highest first, ties per D23.  The
    winner is booked at its full price or nothing is booked; D9
    fill-to-cap does not apply.
    """
    budget = request["budget_usd"]
    metrics: Dict[Tuple[str, str], Dict[str, Any]] = {}
    candidates = []
    for placement in placements:
        placement["meets_limit"] = meets_limit(
            placement["secondary"]["value"],
            request["secondary_operator"],
            request["secondary_limit_pct"],
        )
        price = block_price(placement)
        placement["block_price"] = price
        projected = None
        outcome = placement["outcome"]
        if price is not None:
            if (
                outcome["status"] == "confirmed"
                and outcome["value"]
                and placement["spend"]
            ):
                projected = floor_projection(
                    price, outcome["value"], placement["spend"]
                )
            metrics[(placement["ad_id"], placement["scope_id"])] = {
                "primary": projected,
                "primary_status": "projected",
                "secondary": placement["secondary"]["value"],
                "secondary_status": placement["secondary"]["status"],
                "meets_limit": placement["meets_limit"],
            }
        else:
            metrics[(placement["ad_id"], placement["scope_id"])] = {
                "primary": outcome["value"],
                "primary_status": outcome["status"],
                "secondary": placement["secondary"]["value"],
                "secondary_status": placement["secondary"]["status"],
                "meets_limit": placement["meets_limit"],
            }
        placement["projected"] = projected
        if price is None:
            continue
        if placement["secondary"]["status"] != "confirmed":
            continue
        if placement["meets_limit"] is not True:
            continue
        if projected is None:
            continue
        if price > budget:
            continue
        if placement["scope_cap"] is not None and price > placement["scope_cap"]:
            continue
        candidates.append(placement)
    candidates.sort(
        key=lambda placement: (
            -placement["projected"],
            -placement["outcome"]["value"],
            natural_key(placement["ad_id"]),
            natural_key(placement["scope_id"]),
        )
    )
    allocations = []
    if candidates:
        booked = candidates[0]
        allocations.append(
            {
                "ad_variant_id": booked["ad_id"],
                "scope_id": booked["scope_id"],
                "allocation_usd": booked["block_price"],
            }
        )
    unallocated = request["budget_usd"] - sum(
        (entry["allocation_usd"] for entry in allocations), Decimal(0)
    )
    return {
        "allocations": allocations,
        "unallocated": unallocated,
        "mode": "block",
        "metrics": metrics,
        "threshold": None,
    }


def _derive_reservations(request, placements) -> Dict:
    """D10 shape 2: full-budget reservation alternatives (at most one).

    net = floor-projected outcomes x (signed contribution - per-order
    incentive) - reservation price; a reservation is a candidate only
    at positive net, a confirmed passing settled secondary and a price
    that fits the budget.  Ranking: net, ties per D23.  The winner is
    booked at its full price or the budget stays unallocated.
    """
    budget = request["budget_usd"]
    incentive = request.get("incentive_cost_usd") or Decimal(0)
    metrics: Dict[Tuple[str, str], Dict[str, Any]] = {}
    candidates = []
    for placement in placements:
        placement["meets_limit"] = meets_limit(
            placement["secondary"]["value"],
            request["secondary_operator"],
            request["secondary_limit_pct"],
        )
        terms = reservation_terms(placement)
        placement["reservation"] = None
        placement["projected"] = None
        net = None
        primary_status = placement["outcome"]["status"]
        if terms is not None:
            price, contribution = terms
            placement["reservation"] = {
                "price": price,
                "contribution": contribution,
            }
            outcome = placement["outcome"]
            if (
                outcome["status"] == "confirmed"
                and outcome["value"]
                and placement["spend"]
            ):
                projected = floor_projection(
                    price, outcome["value"], placement["spend"]
                )
                net = (
                    Fraction(projected)
                    * (Fraction(contribution) - Fraction(incentive))
                    - Fraction(price)
                )
                placement["projected"] = projected
                placement["net"] = net
                primary_status = "projected"
        metrics[(placement["ad_id"], placement["scope_id"])] = {
            "primary": net,
            "primary_status": primary_status,
            "secondary": placement["secondary"]["value"],
            "secondary_status": placement["secondary"]["status"],
            "meets_limit": placement["meets_limit"],
        }
        if terms is None:
            continue
        if placement["secondary"]["status"] != "confirmed":
            continue
        if placement["meets_limit"] is not True:
            continue
        if placement["projected"] is None:
            continue
        if net is None or net <= 0:
            continue
        if terms[0] > budget:
            continue
        candidates.append(placement)
    candidates.sort(
        key=lambda placement: (
            -placement["net"],
            -placement["outcome"]["value"],
            natural_key(placement["ad_id"]),
            natural_key(placement["scope_id"]),
        )
    )
    allocations = []
    if candidates:
        booked = candidates[0]
        allocations.append(
            {
                "ad_variant_id": booked["ad_id"],
                "scope_id": booked["scope_id"],
                "allocation_usd": booked["reservation"]["price"],
            }
        )
    unallocated = request["budget_usd"] - sum(
        (entry["allocation_usd"] for entry in allocations), Decimal(0)
    )
    return {
        "allocations": allocations,
        "unallocated": unallocated,
        "mode": "reservation",
        "metrics": metrics,
        "threshold": None,
    }


def _derive_options(request, placements, parsed) -> Dict:
    """D11: the fixed booking options stated in the question.

    One option is booked at most.  An option is feasible when every
    leg fits its scope cap and its ad cap in effect, the total price
    fits the budget, the combined projected secondary rate meets the
    request's limit and (when the question adds a per-market cap)
    every leg's rate meets that cap too.  Ranking: total projected
    qualifying orders, ties per D23.  The booked legs carry projected
    primary and secondary values (U11); every other placement keeps
    its historical values.
    """
    budget = request["budget_usd"]
    market_cap = parsed.get("market_cap")
    by_market = {}
    for placement in placements:
        key = (placement["ad_id"], (placement["region"] or "").lower())
        by_market.setdefault(key, placement)
    feasible = []
    for option in parsed["options"]:
        legs = []
        reason = None
        for leg in option["legs"]:
            placement = by_market.get((leg["ad"], leg["market"].lower()))
            if placement is None:
                reason = "names a market with no eligible placement"
                break
            if (
                placement["scope_cap"] is not None
                and leg["spend"] > placement["scope_cap"]
            ):
                reason = "a leg is above its scope cap"
                break
            if (
                placement["ad_cap"] is not None
                and leg["spend"] > placement["ad_cap"]
            ):
                reason = "a leg is above its ad cap"
                break
            legs.append((leg, placement))
        total_spend = sum((leg["spend"] for leg, _ in legs), Decimal(0))
        if reason is None and total_spend > budget:
            reason = "is above the budget"
        uninstalls = sum(leg["uninstalls"] for leg, _ in legs)
        installs = sum(leg["installs"] for leg, _ in legs)
        combined = rate_pct(uninstalls, installs)
        if reason is None and (
            meets_limit(
                combined,
                request["secondary_operator"],
                request["secondary_limit_pct"],
            )
            is not True
        ):
            reason = "misses the combined secondary ceiling"
        if reason is None and market_cap is not None:
            for leg, _ in legs:
                leg_rate = rate_pct(leg["uninstalls"], leg["installs"])
                if meets_limit(leg_rate, "<=", market_cap) is not True:
                    reason = "misses the per-market cap"
                    break
        if reason is not None:
            continue
        feasible.append(
            {
                "name": option["name"],
                "legs": legs,
                "orders": sum(leg["orders"] for leg, _ in legs),
                "spend": total_spend,
            }
        )
    feasible.sort(
        key=lambda entry: (
            -entry["orders"],
            -sum(
                placement["outcome"]["value"] or 0
                for _, placement in entry["legs"]
            ),
            tuple(natural_key(leg["ad"]) for leg, _ in entry["legs"]),
        )
    )
    booked_legs = {}
    allocations = []
    if feasible:
        chosen = feasible[0]
        for leg, placement in chosen["legs"]:
            leg_rate = rate_pct(leg["uninstalls"], leg["installs"])
            booked_legs[(leg["ad"], placement["scope_id"])] = (leg, leg_rate)
            allocations.append(
                {
                    "ad_variant_id": leg["ad"],
                    "scope_id": placement["scope_id"],
                    "allocation_usd": leg["spend"],
                }
            )
    metrics: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for placement in placements:
        key = (placement["ad_id"], placement["scope_id"])
        if key in booked_legs:
            leg, leg_rate = booked_legs[key]
            metrics[key] = {
                "primary": leg["orders"],
                "primary_status": "projected",
                "secondary": leg_rate,
                "secondary_status": "projected",
                "meets_limit": meets_limit(
                    leg_rate,
                    request["secondary_operator"],
                    request["secondary_limit_pct"],
                ),
            }
        else:
            metrics[key] = {
                "primary": placement["outcome"]["value"],
                "primary_status": placement["outcome"]["status"],
                "secondary": placement["secondary"]["value"],
                "secondary_status": placement["secondary"]["status"],
                "meets_limit": meets_limit(
                    placement["secondary"]["value"],
                    request["secondary_operator"],
                    request["secondary_limit_pct"],
                ),
            }
    unallocated = request["budget_usd"] - sum(
        (entry["allocation_usd"] for entry in allocations), Decimal(0)
    )
    return {
        "allocations": allocations,
        "unallocated": unallocated,
        "mode": "options",
        "metrics": metrics,
        "threshold": None,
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
