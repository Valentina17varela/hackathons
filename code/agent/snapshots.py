"""Snapshot selection and status mapping (D15, D29 and the status table)."""

from __future__ import annotations

import re

from agent import metrics
from agent.data_access import natural_key

# D15: a definition disqualifies the row when it names one of these
# (a disqualifier beats a qualifier: "Dashboard placeholder. The signed
# qualifying outcome report controls the decision." is still a placeholder)
_DISQUALIFIERS = ("dashboard", "operational", "provisional", "placeholder", "planning")
# D15: final, signed or reconciled rows win over plain rows
_QUALIFIERS = ("signed", "final", "reconciled", "qualifying")

# D29: a window named by the metric itself, e.g. "seven_day_uninstall_rate"
_DAY_WORD = re.compile(r"^([a-z0-9]+)_day")
_NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
}


def _disqualified(definition):
    if not definition:
        return False
    lowered = definition.lower()
    return any(word in lowered for word in _DISQUALIFIERS)


def window_from_metric_name(metric):
    """The window the metric's own name declares, or None.

    ``seven_day_uninstall_rate`` declares 7 days. Used before the
    metric's most common ``window_days`` (D29 reference window).
    """
    if not metric:
        return None
    match = _DAY_WORD.match(metric.lower())
    if match is None:
        return None
    word = match.group(1)
    if word.isdigit():
        return int(word)
    return _NUMBER_WORDS.get(word)


def pick_outcome(rows, success_event):
    """Pick the usable outcome snapshot for one delivery.

    Keeps stage ``outcome`` rows of the success event whose definition
    is not disqualified (D15: dashboard, operational, provisional,
    placeholder and planning rows never count; a settled zero is a
    confirmed value of 0), takes the latest by ``reported_on`` then
    natural id — measured on the data, the final/signed/reconciled row
    is the latest surviving row in every multi-snapshot delivery — and
    maps the status: ``pending`` when the count is NULL, else
    ``confirmed``. A count of NULL with ``settles_on`` set is the
    schema's pending row and stays pickable (status table).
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


def pick_secondary(rows, metric, reference_window=None):
    """Pick the latest secondary snapshot of one metric for one delivery.

    Statuses follow the status table: ``pending`` when the numerator is
    NULL, ``unavailable`` when the denominator is 0, else ``confirmed``
    with the exact rate. D29 window rule: among the metric's rows, a
    row with the reference window is preferred (latest first); with no
    matching row, a shorter window is ``partial_window`` and a longer
    or different window is not established — both with ``meets_limit``
    null, so neither is ever funded. When no reference window is known
    the window check is skipped.
    """
    usable = [row for row in rows if row["metric"] == metric]
    if not usable:
        return {"value": None, "status": "unavailable", "row": None}
    if reference_window is None:
        reference_window = window_from_metric_name(metric)

    def latest(candidates):
        return max(
            candidates,
            key=lambda row: (row["reported_on"], natural_key(row["report_id"])),
        )

    if reference_window is not None:
        matching = [
            row
            for row in usable
            if row["window_days"] is None
            or row["window_days"] == reference_window
        ]
        if matching:
            latest_row = latest(matching)
        else:
            latest_row = latest(usable)
            if latest_row["window_days"] < reference_window:
                return {"value": None, "status": "partial_window", "row": latest_row}
            # longer or different: not established, same treatment as
            # unavailable inside the contract's status vocabulary (D29)
            return {"value": None, "status": "unavailable", "row": latest_row}
    else:
        latest_row = latest(usable)

    if latest_row["numerator"] is None:
        return {"value": None, "status": "pending", "row": latest_row}
    if latest_row["denominator"] is None or latest_row["denominator"] == 0:
        return {"value": None, "status": "unavailable", "row": latest_row}
    return {
        "value": metrics.rate_pct(
            latest_row["numerator"], latest_row["denominator"]
        ),
        "status": "confirmed",
        "row": latest_row,
    }
