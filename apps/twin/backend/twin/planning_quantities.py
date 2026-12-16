"""Read quantities once for cutoff validation, record filters and delay scenarios."""
from __future__ import annotations

import re

# A dated shift is one calendar constraint. Count references, including
# "this shift", before turning a phrase into a filter or a roster request.
SHIFT_POINT = re.compile(
    r"\b(?:the )?(?:(?:day|night) )?(?:this shift|shift\s*#?\s*(?P<number>\d+))\b", re.I)


# An explicit quantity of records is not a clock reading. Four-digit
# years retain their date meaning, as in "all 2025 jobs".
ALL_RECORDS = re.compile(
    r"\ball\s+(?P<size>(?!(?:19|20)\d\d\b)[1-9]\d*)\s+(?P<subject>(?:(?:high[- ]risk|mandatory|optional|active|critical) )*"
    r"(?:(?P<work>(?:work )?(?:requests|notifications)|jobs|tickets|submissions)|activities|tasks))\b", re.I)


OPERATORS = {"more than": ">", "over": ">", "above": ">", "exceeding": ">", "exceed": ">",
              "less than": "<", "fewer than": "<", "under": "<", "below": "<",
              "at least": ">=", "at most": "<=", "no more than": "<=", "no less than": ">="}
_COMPARE = re.compile(r"(?:\b(" + "|".join(sorted(OPERATORS, key=len, reverse=True))
                      + r")\b|(>=|<=|>|<|≥|≤))")
_AMOUNT = re.compile(r"\s*(\$|usd)?\s*(\d[\d,]*(?:\.\d+)?)\s*(%|[a-z]+|[^\w\s.,?!])?")
_FIELD_AT_BOUND = re.compile(
    r"\b(costs?|costing|price|dollars?|hours?|effort|float(?: hours?)?|scores?|weeks?|people|"
    r"probability|gaps?|shortfalls?|capacity)(?: (?:is|are|was|were|of))?\s*$")


def bounds(text):
    for match in _COMPARE.finditer(text):
        yield match, _AMOUNT.match(text, match.end()), _FIELD_AT_BOUND.search(text[:match.start()])


DELAY_VERB = r"(?:slip\w*|later?|defer\w*|delay\w*|push\w*|move\w*|postpone\w*)"
DURATION = re.compile(r"([\d.]+)\s*(?:(?:extra|additional)\s+)?(shift|hour|day)s?\b")


def quantity_starts(text: str) -> set[int]:
    """Positions consumed by comparisons or durations, before interpreting clock times.

    'By 120 hours' supplies a magnitude only with a change. 'Until 1200
    hours' asks for an observation. The scenario checks direction and size.
    """
    text = text.lower()
    starts = {value.start(2) for _, value, _ in bounds(text) if value}
    starts.update(match.start("size") for match in ALL_RECORDS.finditer(text))
    for value in DURATION.finditer(text):
        if value[1].startswith("0"):
            continue
        before = text[:value.start()].strip()
        after = text[value.end():].lstrip()
        if (re.search(rf"\b{DELAY_VERB}(?: back)?(?: by| for| of)?$", before)
                or re.match(r"(?:late|later|longer|shorter|delay|slip)\b", after)
                or re.fullmatch(r"(?:and|now|make it|how about|what if|what about)?", before)):
            starts.add(value.start())
    return starts
