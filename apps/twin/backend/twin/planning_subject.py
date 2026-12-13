"""Resolve a named record or a priced scope option before applying conversation context."""
from __future__ import annotations

import re

CURRENT_RECORD = re.compile(r"\b(?:act-5a-\d+|wr-5a-\d+|2028|current)\b", re.I)
PAST_JOB = re.compile(r"\bact-2025-\d+\b", re.I)

OPTIONS = {"original": "Original", "hold": "Leave space open", "refill": "Refill to budget",
           "protect": "Keep review items", "mandatory": "Mandatory only"}
_ALIASES = {label.lower(): key for key, label in OPTIONS.items()} | {
    "hold": "hold", "refill": "refill", "protect": "protect", "mandatory": "mandatory",
    "selected": "selected", "current": "selected", "this": "selected",
}
_CASE = re.compile(r"\b(?:the )?(" + "|".join(_ALIASES) + r")(?: (?:scope )?(?:option|plan|scenario))?\b")
_RELATION = r"(?:over|under|above|below|within|on) (?:the |our |its )?budget"
_QUESTION = re.compile(
    rf"(?:(?:how (?:much|far) )?{_RELATION} (?:is|was) @|"
    rf"(?:is|was) @ {_RELATION}(?: and (?:if so )?by how much)?|"
    r"(?:how much|what) (?:does|did|would) @ cost|how much is @|"
    r"(?:does|did|would) @ exceed (?:the |our |its )?budget|"
    r"what (?:is|was) (?:the )?(?:total )?(?:estimate|estimated cost|cost|budget headroom) (?:for|of) @|"
    r"how much (?:budget|headroom) (?:is left|remains|is available) (?:for|with|in) @)")


_UNNAMED = re.compile(
    rf"(?:how much budget (?:is left|remains|is available)|how (?:much|far) {_RELATION} are we|are we {_RELATION})[.?!]*",
    re.I)


def implicit_budget(text: str) -> bool:
    return bool(_UNNAMED.fullmatch(text))


def scope_cost_case(text: str) -> str | None:
    """Accept one complete question. A trial or a comparison needs its own calculation."""
    text = " ".join(text.lower().split()).rstrip(".?!").replace("mandatory-only", "mandatory only")
    if implicit_budget(text):
        return "selected"
    match = _CASE.search(text)
    if not match or not _QUESTION.fullmatch(text[:match.start()] + "@" + text[match.end():]):
        return None
    key = _ALIASES[match[1]]
    # A bare "this" can refer to equipment, a job or the prior answer.
    if key == "selected" and match[0].endswith(match[1]):
        return None
    # After a lookback, "what did the original plan cost?" asks for
    # that event's estimate. "The Original option" selects the scope case.
    if (match[1] in {"original", "current", "this"} and re.search(r"\b(?:did|was)\b", text)
            and not match[0].endswith(("option", "scenario"))):
        return None
    return key


def unresolved_cost(text: str) -> bool:
    """A generic selection brief cannot stand in for an unrecognized price request."""
    if scope_cost_case(text):
        return False
    words = set(re.findall(r"\w+", text.lower()))
    return bool((words & {"option", "scenario", "plan"} and words & {"cost", "costs", "estimate", "budget", "much"})
                or (words & {"did", "actual", "spent", "spend"} and "2028" in words
                    and words & {"cost", "spend", "spent"}))


def budget_statement(key: str, comparison: dict) -> str:
    """Price the requested case and identify the reference list when showing a trial."""
    budget = comparison["budget_usd"]

    def amount(case: str) -> str:
        estimate = comparison["cases"][case]["cost_usd"]
        remaining = budget - estimate
        relation = "on" if not remaining else f"${abs(remaining):,} {'under' if remaining > 0 else 'over'}"
        label = "Original" if case == "original" else f"The “{OPTIONS[case]}” scenario"
        return f"{label} is estimated at ${estimate:,}, {relation} the ${budget:,} budget."

    return amount(key) if key == "original" else f"{amount(key)} {amount('original')}"
