"""Two-path extraction of allocation inputs from question text.

D10/FR-18: every number read from prose is extracted by two independent
paths (a structured parser and a second, differently-built regex); when
the two disagree the case keeps its fallback row (D36) instead of
allocating on an unreliable number. D19: the shared cap is the stated
row in effect at ``as_of``. D11: the block and reservation modes are
detected from the question text, never from ``objective`` alone.
"""

from __future__ import annotations

import re
from decimal import Decimal

from agent.fallbacks import UnsupportedFamily

# ----------------------------------------------------------------------
# D19: the shared cap ("The shared cap covers ad_135 and ad_136
# together. The shared cap published and effective on 2026-09-29 was
# $133. The shared cap published and effective on 2026-10-05 is $110.")

# path A: one structured pattern over the whole sentence
_SHARED_ADS_A = re.compile(
    r"the shared cap covers (ad_\d+) and (ad_\d+) together", re.IGNORECASE
)
_SHARED_ROWS_A = re.compile(
    r"the shared cap published and effective on (\d{4}-\d{2}-\d{2})"
    r" (?:was|is) \$([\d,]+(?:\.\d+)?)",
    re.IGNORECASE,
)

# path B: a sentence scanner; every sentence that names the shared cap
# and an effective date contributes its date and dollar amount, and the
# "covers ... together" sentence contributes its ad ids
_DATE_B = re.compile(r"(\d{4}-\d{2}-\d{2})")
_MONEY_B = re.compile(r"\$([\d,]+(?:\.\d+)?)")
_ADS_B = re.compile(r"ad_\d+")


def _money(text):
    return Decimal(text.replace(",", ""))


def _shared_cap_b(question):
    """Path B: {ads, rows} from a plain sentence scan."""
    sentences = [s.strip() for s in re.split(r"[.\n]", question) if s.strip()]
    ads = None
    rows = []
    for sentence in sentences:
        if "shared cap" not in sentence.lower():
            continue
        if "together" in sentence.lower():
            found = _ADS_B.findall(sentence)
            if len(found) >= 2:
                ads = tuple(found[:2])
            continue
        date = _DATE_B.search(sentence)
        amount = _MONEY_B.search(sentence)
        if date and amount:
            rows.append((date.group(1), _money(amount.group(1))))
    return ads, rows


def parse_shared_cap(question, as_of):
    """The shared cap in effect at ``as_of``: {ads, amount} or None.

    Raises :class:`UnsupportedFamily` (label ``shared_cap``) when the
    two extraction paths disagree, so the case keeps its fallback row
    instead of allocating on one path's guess. With no stated row in
    effect at ``as_of`` there is no shared cap to apply and the case
    also falls back (no sample covers that shape).
    """
    ads_match = _SHARED_ADS_A.search(question or "")
    if ads_match is None:
        return None
    ads_a = (ads_match.group(1), ads_match.group(2))
    rows_a = [
        (date, _money(amount))
        for date, amount in _SHARED_ROWS_A.findall(question or "")
    ]
    ads_b, rows_b = _shared_cap_b(question or "")
    if ads_a != ads_b or sorted(rows_a) != sorted(rows_b):
        raise UnsupportedFamily(
            "shared_cap",
            "the two shared-cap extraction paths disagree: %r vs %r"
            % ((ads_a, rows_a), (ads_b, rows_b)),
        )
    in_effect = [row for row in rows_a if row[0] <= as_of]
    if not in_effect:
        raise UnsupportedFamily(
            "shared_cap",
            "no shared cap row is in effect at as_of %s" % (as_of,)
        )
    # latest effective date not after as_of wins (D19); a unique date
    # per row was verified on every shared-cap question
    latest_date = max(row[0] for row in in_effect)
    amount = [row[1] for row in in_effect if row[0] == latest_date]
    if len(amount) != 1:
        raise UnsupportedFamily(
            "shared_cap",
            "shared cap rows on one effective date disagree: %r" % (amount,)
        )
    return {"ads": list(ads_a), "amount": amount[0], "effective_on": latest_date}


# ----------------------------------------------------------------------
# D11: indivisible blocks and fixed booking options

# the generic block wording ("Book at most one complete block at its
# signed amount. No partial blocks. For each block, divide its quoted
# budget by the historical spend ...")
_BLOCK_MODE = re.compile(r"no partial blocks", re.IGNORECASE)

# the Starbucks-style wording ("The signed media plan offers three
# fixed booking options. ... cannot be prorated.")
_OPTIONS_MODE = re.compile(
    r"fixed booking options|cannot be prorated", re.IGNORECASE
)

# path A: one structured pattern per option sentence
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

# path B: keyword-anchored mini-patterns over each sentence
_INT_AFTER = {
    "orders": re.compile(r"(\d+)\s+qualifying orders", re.IGNORECASE),
    "installs": re.compile(r"from\s+(\d+)\s+installs", re.IGNORECASE),
    "uninstalls": re.compile(r"(\d+)\s+expected uninstall", re.IGNORECASE),
}
_AD_AFTER = re.compile(r"on\s+(ad_\d+)", re.IGNORECASE)
_MARKET_AFTER = re.compile(r"in\s+([A-Za-z][\w\- ]*?)\s+for", re.IGNORECASE)
_BUNDLE_RATE_INTS = re.compile(r"(\d+)\s+uninstall|\bfrom\s+(\d+)\s+installs")


def _sentences(question):
    return [s.strip() for s in re.split(r"[.\n]", question) if s.strip()]


def _option_leg_b(sentence):
    """Path B for one standalone option sentence, or None."""
    spend = _MONEY_B.search(sentence)
    ad = _AD_AFTER.search(sentence)
    market = _MARKET_AFTER.search(sentence)
    if not (spend and ad and market):
        return None
    numbers = {}
    for key, pattern in _INT_AFTER.items():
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


def _fixed_options_b(question):
    """Path B: the same options from keyword-anchored mini-regexes.

    Returns (standalone legs, bundle legs, bundle rates by market).
    """
    options = []
    bundle_sentence = None
    rates_sentence = None
    for sentence in _sentences(question):
        lowered = sentence.lower()
        if "qualifying orders" in lowered and "bundle" in lowered:
            bundle_sentence = sentence
        elif "qualifying orders" in lowered:
            leg = _option_leg_b(sentence)
            if leg is not None:
                options.append(leg)
        elif "bundle projects" in lowered:
            rates_sentence = sentence
    legs = []
    if bundle_sentence is not None:
        for fragment in re.split(r"\band\b", bundle_sentence, flags=re.IGNORECASE):
            spend = _MONEY_B.search(fragment)
            ad = _ADS_B.search(fragment)
            orders = _INT_AFTER["orders"].search(fragment) or re.search(
                r"for\s+(\d+)\s*$", fragment.strip(), re.IGNORECASE
            )
            market = re.search(
                r"on\s+([A-Za-z][\w\- ]*?)\s+ad_\d+", fragment, re.IGNORECASE
            )
            if spend and ad and orders and market:
                legs.append(
                    {
                        "ad": ad.group(0),
                        "market": market.group(1).strip(),
                        "spend": _money(spend.group(1)),
                        "orders": int(orders.group(1)),
                    }
                )
    rates = {}
    if rates_sentence is not None:
        for fragment in re.split(
            r"\band\b", rates_sentence, flags=re.IGNORECASE
        ):
            uninstalls = re.search(
                r"(\d+)\s+uninstall", fragment, re.IGNORECASE
            ) or re.search(r"(\d+)\s+from", fragment, re.IGNORECASE)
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
    return options, legs, rates


def parse_fixed_options(question):
    """The fixed booking options stated in the question (D11), or None.

    Returns a list of options; a standalone option is one leg, the
    two-market bundle is two legs plus its projected uninstall and
    install counts per leg. Raises :class:`UnsupportedFamily`
    (label ``indivisible_block``) when the two extraction paths
    disagree, so the case keeps its fallback row.
    """
    if _OPTIONS_MODE.search(question or "") is None:
        return None
    # path A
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
    bundle_rates_a = {}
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
    # path B
    standalone_b, bundle_legs_b, rates_b = _fixed_options_b(question or "")
    # compare: same standalone legs (order-insensitive by ad+market)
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
        raise UnsupportedFamily(
            "indivisible_block",
            "the two booking-option extraction paths disagree on the "
            "standalone options: %r vs %r" % (key_a, key_b),
        )
    bundle_key_a = sorted(
        (leg["ad"], leg["market"].lower(), leg["spend"], leg["orders"])
        for leg in bundle_legs_a
    )
    bundle_key_b = sorted(
        (leg["ad"], leg["market"].lower(), leg["spend"], leg["orders"])
        for leg in (bundle_legs_b or [])
    )
    if bundle_key_a != bundle_key_b:
        raise UnsupportedFamily(
            "indivisible_block",
            "the two booking-option extraction paths disagree on the "
            "bundle: %r vs %r" % (bundle_key_a, bundle_key_b),
        )
    if {k: list(v) for k, v in bundle_rates_a.items()} != {
        k: list(v) for k, v in rates_b.items()
    }:
        raise UnsupportedFamily(
            "indivisible_block",
            "the two booking-option extraction paths disagree on the "
            "projected uninstall counts: %r vs %r"
            % (bundle_rates_a, rates_b),
        )
    if not options_a or not bundle_legs_a or not bundle_rates_a:
        raise UnsupportedFamily(
            "indivisible_block",
            "the booking-option wording is not the expected shape"
        )
    # attach the projected uninstall/install counts to the bundle legs
    legs = []
    for leg in bundle_legs_a:
        market = leg["market"].lower()
        if market not in bundle_rates_a:
            raise UnsupportedFamily(
                "indivisible_block",
                "no projected uninstall counts for bundle market %r"
                % (leg["market"],),
            )
        uninstalls, installs = bundle_rates_a[market]
        legs.append(dict(leg, uninstalls=uninstalls, installs=installs))
    return options_a + [{"name": "bundle", "legs": legs}]


# case_442 wording: "There is also a 12% uninstall cap in every funded
# market" (an extra per-market ceiling on top of the request's limit)
_MARKET_CAP = re.compile(
    r"(\d+(?:\.\d+)?)% (\w+) cap in every funded market", re.IGNORECASE
)


def parse(request):
    """The parsed question inputs for one request (may be empty).

    Raises :class:`UnsupportedFamily` for an extraction disagreement;
    the caller turns that into the D36 fallback row.
    """
    question = request.get("question") or ""
    fixed_options = parse_fixed_options(question)
    market_cap = _MARKET_CAP.search(question)
    return {
        "shared_cap": parse_shared_cap(question, request["as_of"]),
        "block_mode": bool(
            fixed_options is None and _BLOCK_MODE.search(question)
        ),
        "fixed_options": fixed_options,
        # the per-market ceiling name is checked against the request's
        # secondary metric by the caller before it is applied
        "market_cap_pct": (
            Decimal(market_cap.group(1)) if market_cap else None
        ),
        "market_cap_metric_word": market_cap.group(2).lower() if market_cap else None,
    }
