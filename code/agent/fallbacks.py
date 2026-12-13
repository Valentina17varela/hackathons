"""Unsupported-family detection and the D36 fallback row (FR-33).

The detector routes a request to the fallback row when its allocation
rule is not implemented in this run (D11 blocks and reservations, D10
contributions or incentives stated in the question, D19 shared caps
dated in the question, D28 ranking instructions that override the
default). Everything else goes through the normal allocation; a family
removed from the detector below is one that :mod:`agent.allocate`
implements (D16's "at least N confirmed outcomes" threshold is such a
family).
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


# ordered: the first matching family wins. D16 ("at least N confirmed
# outcomes") was removed once allocate() implemented the threshold; the
# remaining families are the ones no allocation rule covers yet.
_I = re.IGNORECASE
FAMILY_PATTERNS = (
    # D10: per-ad contributions or incentives stated in the question text
    (
        "contribution_in_question",
        re.compile(
            r"\$\d+(?:\.\d+)? per (?:qualifying )?(?:unit|order|basket)"
            r"|contribution per (?:qualifying )?unit"
            r"|signed contribution"
            r"|per-order contribution"
            r"|per-basket contribution"
            r"|whole-order contribution"
            r"|product mix contribution"
            r"|whole pickup basket"
            r"|offer credit"
            r"|first-order credit",
            _I,
        ),
    ),
    # D11: indivisible blocks and fixed booking options
    (
        "indivisible_block",
        re.compile(
            r"no partial blocks"
            r"|for each block, divide its quoted budget"
            r"|fixed booking options"
            r"|one more \$[\d,]+ block",
            _I,
        ),
    ),
    # D19: shared or combined cap dated in the question
    ("shared_cap", re.compile(r"the shared cap covers", _I)),
    # D28: a ranking instruction that overrides the default order
    (
        "ranking_override",
        re.compile(r"\brank\b|\bprefer(?:s)?\b|prioritiz", _I),
    ),
)


def detect_unsupported(request):
    """The unsupported-family label for the request, or None.

    The ``incentive_cost_usd`` column is a per-ad incentive stated in
    the request itself, so it routes to D10 without any text match.
    """
    if request.get("incentive_cost_usd") is not None:
        return "contribution_in_question"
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
