"""Creative recommendations, deterministic (D18, D25; no vision in this slice).

Emit only when the question asks for one (D25). Kinds, in priority
order, all derived without a model:

- ``video_opener`` (F13's timestamp asks): among the target ad's
  deliveries, the video segment with the highest CTA clicks per 100
  playbacks at its start becomes the recommended opener, cited with its
  timestamp from the start of the video and its
  ``video_segment_metrics`` id (D3's citation rule, minus the vision
  step: the frame content itself is not read in this slice).
- ``copy_sentence`` (F6/F11 wording asks, ``case_30``/``case_636``):
  the target ad's recorded catalog copy is the reference; the change is
  to replace the named sentence with one that states the required
  action.
- ``peer_angle`` (F3 peer-creative asks, ``case_33``): borrow the peer
  ad's line as an idea only, tested against the client's own audience,
  price and offer (D6: peers never set a benchmark).
- ``isolate_claim`` (``case_32``): a follow-up that changes only the
  element the recorded comparison varied, holding the rest fixed
  (D20: credit an element only when a comparison isolates it).
- ``d18_rule`` (F9): the creative requirement recorded in
  ``ad_limits.reason`` is a hard requirement (D18); the recommendation
  restates it so the buyer can check the artwork against it. Whether an
  artwork truly shows the required element needs an image/video read
  (D3) and stays ``unverified`` in this slice — it does not gate
  funding here because the vision step is out of scope.
"""

from __future__ import annotations

import re
from decimal import Decimal
from fractions import Fraction

from agent import metrics
from agent.comparisons import _target_ad as comparisons_target
from agent.data_access import natural_key

# ----------------------------------------------------------------------
# triggers (D25: the question must ask)

_TIMESTAMP_ASK = re.compile(
    r"timestamp|CTA clicks per|opening edit|opening shot|opener", re.IGNORECASE
)
_SENTENCE_ASK = re.compile(
    r"testable sentence|sentence about|write a testable|second sentence|"
    r"wording of the|copy experiment|switching the copy|verify your",
    re.IGNORECASE,
)
_PEER_ASK = re.compile(r"peer|borrow", re.IGNORECASE)
_ISOLATE_ASK = re.compile(r"isolate|isolates|framing claim", re.IGNORECASE)
_D18_ASK = re.compile(
    r"compl\w+ with|which (ad|version|creative)|what can go live|"
    r"line of copy|image detail|cite the specific|creative rule|must show",
    re.IGNORECASE,
)
# a limit-row reason states a creative requirement when it reads like one
_REQUIREMENT = re.compile(
    r"\bmust\b|\bcannot\b|\bonly\b|requires|excluded|reserved for|accepts exactly"
    r"|keep the|top \d+%|needs the",
    re.IGNORECASE,
)


def _money_text(value):
    if value is None:
        return "none"
    if value == value.to_integral_value():
        return str(int(value))
    return str(value)


def _timestamp(milliseconds):
    """Milliseconds from the video start as MM:SS(.d), sample style
    ("00:03", "00:07.8")."""
    seconds = Fraction(milliseconds, 1000)
    whole = int(seconds)
    remainder = seconds - whole
    if remainder == 0:
        return "%02d:%02d" % (whole // 60, whole % 60)
    return "%02d:%04.1f" % (whole // 60, whole % 60 + float(remainder))


def _segment_window(segment):
    return "%s–%s" % (
        _timestamp(segment["segment_start_ms"]),
        _timestamp(segment["segment_end_ms"]),
    )


def _target_placements(placements, allocation):
    """Funded placements first (rank order), then the rest (natural order)."""
    funded = []
    rest = []
    funded_keys = set()
    if allocation:
        for entry in allocation.get("allocations", []):
            funded_keys.add((entry["ad_variant_id"], entry["scope_id"]))
    for placement in placements:
        if (placement["ad_id"], placement["scope_id"]) in funded_keys:
            funded.append(placement)
        else:
            rest.append(placement)
    rest.sort(
        key=lambda placement: (
            natural_key(placement["ad_id"]),
            natural_key(placement["scope_id"]),
        )
    )
    return funded + rest


def _best_segment(access, request, placements, allocation):
    """The segment with the highest CTA clicks per 100 playbacks at its
    start, over the target ad's deliveries visible at the cutoff."""
    for placement in _target_placements(placements, allocation):
        segments = []
        for delivery in placement["deliveries"]:
            segments.extend(
                access.video_segments(delivery["delivery_id"], request["as_of"])
            )
        usable = [
            segment
            for segment in segments
            if segment["playbacks_at_start"] and segment["cta_clicks"] is not None
        ]
        if not usable:
            continue
        best = max(
            usable,
            key=lambda segment: (
                Fraction(segment["cta_clicks"]) * 100
                / Fraction(segment["playbacks_at_start"]),
                natural_key(segment["segment_report_id"]),
            ),
        )
        rate = (
            Fraction(best["cta_clicks"]) * 100 / Fraction(best["playbacks_at_start"])
        )
        return placement, best, rate, usable
    return None


def _ad_catalog(access, request, ad_id):
    for ad in access.ads_for_campaign(request["campaign_id"]):
        if ad["ad_id"] == ad_id:
            return ad
    return None


def _target_ad(placements, allocation, request=None):
    """The ad a creative edit builds on: the best-secondary funded ad
    (same heuristic as :func:`agent.comparisons._target_ad`, verified on
    the samples), else the first placement in target order."""
    return comparisons_target(placements, allocation, request)


# ----------------------------------------------------------------------
# kinds


def _video_opener(access, request, placements, allocation):
    found = _best_segment(access, request, placements, allocation)
    if found is None:
        return None, []
    placement, best, rate, usable = found
    window = _segment_window(best)
    entry = {
        "ad_variant_id": placement["ad_id"],
        "element": "video opening",
        "reference": window,
        "proposed_change": (
            "Open with the segment at %s, the strongest CTA point of the "
            "current cut." % (window,)
        ),
        "reason": (
            "%s CTA clicks from %s playbacks at that point, %s per 100, "
            "against %s per 100 across the other segments."
            % (
                best["cta_clicks"],
                best["playbacks_at_start"],
                _money_text(_round(rate)),
                _money_text(
                    _round(
                        _average_rate(usable, best["segment_report_id"])
                    )
                ),
            )
        ),
        "source_id": best["segment_report_id"],
    }
    evidence = [
        {
            "source_id": best["segment_report_id"],
            "detail": "CTA clicks %s from %s playbacks at %s in %s"
            % (
                best["cta_clicks"],
                best["playbacks_at_start"],
                window,
                best["delivery_id"],
            ),
        }
    ]
    return entry, evidence


def _round(value):
    """A Fraction rate to 2 decimals as Decimal (display only)."""
    return metrics.display(value)


def _average_rate(usable, exclude_id):
    """Clicks per 100 playbacks over the other segments (display only)."""
    others = [
        segment
        for segment in usable
        if segment["segment_report_id"] != exclude_id
    ]
    if not others:
        return Fraction(0)
    clicks = sum(segment["cta_clicks"] for segment in others)
    starts = sum(segment["playbacks_at_start"] for segment in others)
    if starts == 0:
        return Fraction(0)
    return Fraction(clicks) * 100 / Fraction(starts)


def _copy_sentence(access, request, placements, allocation):
    ad_id = _target_ad(placements, allocation, request)
    if ad_id is None:
        return None, []
    ad = _ad_catalog(access, request, ad_id)
    if ad is None or not ad["ad_copy"]:
        return None, []
    lowered = request["question"].lower()
    element = (
        "second sentence of the copy"
        if "second sentence" in lowered
        else "primary copy"
    )
    entry = {
        "ad_variant_id": ad_id,
        "element": element,
        "reference": ad["ad_copy"],
        "proposed_change": (
            "Replace the %s with one sentence that states the action the "
            "reader must complete." % (element,)
        ),
        "source_id": ad_id,
    }
    return entry, [
        {
            "source_id": ad_id,
            "detail": "current catalog copy: %s" % (ad["ad_copy"],),
        }
    ]


_WORD = re.compile(r"[a-z]{4,}")


def _pick_peer(request, peers):
    """The peer the question describes, deterministically.

    Scores each peer ad by the distinctive words (4+ letters) its copy
    shares with the question and takes the best; ties go to the first
    peer in natural ad order. case_33's question ("first-order",
    "free delivery", "incentives") picks the Meesho first-order ad
    (ad_91) over the generic price ad (ad_88) this way.
    """
    question_words = set(_WORD.findall((request["question"] or "").lower()))
    ordered = sorted(peers, key=lambda ad: natural_key(ad["ad_id"]))
    best = None
    best_score = -1
    for ad in ordered:
        copy_words = set(_WORD.findall((ad["ad_copy"] or "").lower()))
        score = len(question_words & copy_words)
        if score > best_score:
            best = ad
            best_score = score
    return best


def _peer_angle(access, request, placements, allocation):
    peers = [
        ad
        for ad in access.ads_for_campaign(request["campaign_id"])
        if ad["ad_source"] == "peer" and ad["ad_copy"]
    ]
    if not peers:
        return None, []
    client_ad = _target_ad(placements, allocation, request)
    peer = _pick_peer(request, peers)
    entry = {
        "ad_variant_id": client_ad,
        "element": "primary copy",
        "proposed_change": (
            "Test the peer's %s line with this campaign's own audience, "
            "price and offer held fixed; the peer's numbers never set a "
            "benchmark (it ran with different incentives)."
            % (peer["brand"],)
        ),
    }
    return entry, [
        {
            "source_id": peer["ad_id"],
            "detail": "peer creative idea only: %s" % (peer["ad_copy"],),
        }
    ]


def _isolate_claim(access, request, placements, allocation, comparisons):
    entries = (comparisons or {}).get("entries", [])
    analyzed = [
        entry for entry in entries if entry.get("status") == "analyzed"
    ]
    if not analyzed:
        return None, []
    ad_id = _target_ad(placements, allocation, request)
    if ad_id is None:
        return None, []
    ad = _ad_catalog(access, request, ad_id)
    varied = analyzed[0]["varied"]
    entry = {
        "ad_variant_id": ad_id,
        "element": varied[0],
        "reference": (ad or {}).get("ad_copy"),
        "proposed_change": (
            "Make a variant that changes only the %s, holding every other "
            "element of the current ad fixed, so the follow-up isolates "
            "the claim." % (varied[0],)
        ),
    }
    return entry, []


def _d18_rule(placements, allocation):
    """The creative requirement recorded in ad_limits.reason (D18)."""
    for placement in _target_placements(placements, allocation):
        reason = placement.get("ad_limit_reason")
        if reason and _REQUIREMENT.search(reason):
            entry = {
                "ad_variant_id": placement["ad_id"],
                "element": "artwork",
                "proposed_change": (
                    "Check the creative against the placement requirement "
                    "before booking: %s" % (reason,)
                ),
                "reason": reason,
                "source_id": placement["ad_limit_id"],
            }
            return entry, [
                {
                    "source_id": placement["ad_limit_id"],
                    "detail": "creative requirement for %s: %s"
                    % (placement["ad_id"], reason),
                }
            ]
    return None, []


# ----------------------------------------------------------------------
# entry point


def build_creative(access, request, placements, allocation=None, comparisons=None):
    """The creative_recommendations_json entries and evidence for one case.

    At most one recommendation per case (every sample case has exactly
    one), chosen by the first kind whose trigger the question matches
    and whose data exists.
    """
    question = request["question"] or ""
    for ask, build in (
        (_TIMESTAMP_ASK, lambda: _video_opener(access, request, placements, allocation)),
        (_SENTENCE_ASK, lambda: _copy_sentence(access, request, placements, allocation)),
        (_PEER_ASK, lambda: _peer_angle(access, request, placements, allocation)),
        (
            _ISOLATE_ASK,
            lambda: _isolate_claim(
                access, request, placements, allocation, comparisons
            ),
        ),
        (_D18_ASK, lambda: _d18_rule(placements, allocation)),
    ):
        if ask.search(question):
            entry, evidence = build()
            if entry is not None:
                return {"entries": [entry], "evidence": evidence}
    return {"entries": [], "evidence": []}
