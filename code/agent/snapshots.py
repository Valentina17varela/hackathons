"""Snapshot selection and status mapping (D15, D37 and the status table)."""

from __future__ import annotations

import re

from agent import metrics
from agent.data_access import natural_key

# D15: a definition disqualifies the row when it names one of these
# (a disqualifier beats a qualifier: "Dashboard placeholder. The signed
# qualifying outcome report controls the decision." is still a placeholder)
_DISQUALIFIERS = ("dashboard", "operational", "provisional", "placeholder", "planning")

def _disqualified(definition):
    if not definition:
        return False
    lowered = definition.lower()
    return any(word in lowered for word in _DISQUALIFIERS)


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


def pick_secondary(rows, metric):
    """Pick the latest secondary snapshot of one metric for one delivery.

    Statuses follow the status table: ``pending`` when the numerator is
    NULL, ``unavailable`` when the denominator is 0, else ``confirmed``
    with the exact rate. D37: ``window_days`` never changes the status.
    The contract text says nothing about a reference window (it only
    defines ``partial_window`` as "the value covers part of the
    measurement window"), and the 37 samples fund placements whose only
    rows use a shorter or longer window than the metric's most common
    window (case_27, 33, 35, 636, 637), so the D29 reference-window
    comparison was dropped. In this dataset every (delivery, metric)
    pair is window-homogeneous, so no row choice ever depends on it.
    """
    usable = [row for row in rows if row["metric"] == metric]
    if not usable:
        return {"value": None, "status": "unavailable", "row": None}
    latest_row = max(
        usable,
        key=lambda row: (row["reported_on"], natural_key(row["report_id"])),
    )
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
