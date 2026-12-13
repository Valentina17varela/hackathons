"""Snapshot selection and status mapping (D15 and the status table)."""

from __future__ import annotations

from agent import metrics
from agent.data_access import natural_key

# D15: a definition disqualifies the row when it names one of these
_DISQUALIFIERS = ("dashboard", "operational", "provisional", "placeholder", "planning")
# D15: a non-empty definition qualifies only when it names one of these
_QUALIFIERS = ("signed", "final", "reconciled", "qualifying")


def _definition_usable(definition):
    if definition is None or definition == "":
        return True
    lowered = definition.lower()
    if any(word in lowered for word in _DISQUALIFIERS):
        return False
    return any(word in lowered for word in _QUALIFIERS)


def pick_outcome(rows, success_event):
    """Pick the usable outcome snapshot for one delivery.

    Keeps stage ``outcome`` rows of the success event whose definition
    passes D15, takes the latest by ``reported_on`` then natural id, and
    maps to a status: ``pending`` when the count is NULL, else
    ``confirmed``.
    """
    usable = [
        row
        for row in rows
        if row["stage"] == "outcome"
        and row["event"] == success_event
        and _definition_usable(row["measurement_definition"])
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

    ``pending`` when the numerator is NULL, ``unavailable`` when the
    denominator is 0, else ``confirmed`` with the exact rate.
    """
    # TODO(D29): the secondary window rule is not implemented in this
    # slice. A row with a longer or different window than the reference
    # window must map to "not established" (meets_limit null, never
    # funded). See the xfail test in tests/test_slice_case01.py.
    usable = [row for row in rows if row["metric"] == metric]
    if not usable:
        return {"value": None, "status": "unavailable", "row": None}
    latest = max(
        usable, key=lambda row: (row["reported_on"], natural_key(row["report_id"]))
    )
    if latest["numerator"] is None:
        return {"value": None, "status": "pending", "row": latest}
    if latest["denominator"] is None or latest["denominator"] == 0:
        return {"value": None, "status": "unavailable", "row": latest}
    return {
        "value": metrics.rate_pct(latest["numerator"], latest["denominator"]),
        "status": "confirmed",
        "row": latest,
    }
