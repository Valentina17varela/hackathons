"""Unsupported-family detection and the D36 fallback row (FR-33).

Every allocation family of this dataset is implemented
(:mod:`agent.allocate`): D16's "at least N confirmed outcomes"
threshold, D19's shared caps, D11's indivisible blocks and fixed
booking options, D10's question-stated contributions and finance-terms
reservations, and D28's ranking wording (a cost-per wording that
matches the default ranking). The detector below therefore matches
nothing on the scored requests; it stays because a case whose
question states a ranking that is NOT its objective's default, or
whose two extraction paths disagree on a prose number, still falls
back through :class:`UnsupportedFamily` raised from
:mod:`agent.question_parse` or :mod:`agent.allocate`.
"""

from __future__ import annotations

import re


class UnsupportedFamily(Exception):
    """The request's allocation rule is not implemented (D36).

    ``label`` is the family name reported in the run summary and in the
    fallback rationale; ``detail`` explains what was unsupported.
    """

    def __init__(self, label, detail):
        super().__init__(detail)
        self.label = label
        self.detail = detail


# ordered: the first matching family wins. D16, D19, D11 and D10 were
# removed once allocate() implemented them, and D28's wording turned
# out to state the default ranking on every scored request, so it was
# removed too; only genuinely unimplemented rules remain here.
_I = re.IGNORECASE
FAMILY_PATTERNS = ()


def detect_unsupported(request):
    """The unsupported-family label for the request, or None.

    The ``incentive_cost_usd`` column no longer routes anywhere: D10's
    finance-terms reservations are implemented and every request that
    carries an incentive is one of them.
    """
    question = request["question"]
    for label, pattern in FAMILY_PATTERNS:
        if pattern.search(question):
            return label
    return None


def fallback_row(request, label):
    """The D36 fallback row: nothing funded, everything documented."""
    budget = request["budget_usd"]
    if budget == budget.to_integral_value():
        unallocated = int(budget)
    else:
        unallocated = budget
    rationale = (
        "Request not analyzed: the %s allocation rule is not implemented "
        "in this run, so nothing was funded and the full budget is "
        "unallocated." % (label,)
    )
    return {
        "case_id": request["case_id"],
        "allocations_json": "[]",
        "unallocated_budget_usd": unallocated,
        "decision_metrics_json": "[]",
        "creative_recommendations_json": "[]",
        "comparisons_json": "[]",
        "evidence_refs_json": "[]",
        "rationale": rationale,
    }
