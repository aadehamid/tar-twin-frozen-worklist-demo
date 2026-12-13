"""Resolve a named record or a priced scope option before applying conversation context."""
from __future__ import annotations

import re

CURRENT_RECORD = re.compile(r"\b(?:act-5a-\d+|wr-5a-\d+|2028|current)\b", re.I)
PAST_JOB = re.compile(r"\bact-2025-\d+\b", re.I)

# Only a singular reference can borrow a previous activity. In
# "the activity ACT-5A-100", the issued ID supplies its own subject.
ACTIVITY_NOUN = (r"(?:(?:this|that|the)(?: same)?|same) (?:activity|task|job)"
                 r"(?! (?:act-|wr-))")
ACTIVITY_REFERENCE = re.compile(rf"\b(?:{ACTIVITY_NOUN}|it|its)\b")

OPTIONS = {"original": "Original", "hold": "Leave space open", "refill": "Refill to budget",
           "protect": "Keep review items", "mandatory": "Mandatory only"}
_ALIASES = {label.lower(): key for key, label in OPTIONS.items()} | {
    "hold": "hold", "refill": "refill", "protect": "protect", "mandatory": "mandatory",
    "selected": "selected", "current": "selected", "this": "this", "that": "that",
}
_CASE = re.compile(r"\b(?:the )?(" + "|".join(_ALIASES) + r")(?: (?:scope )?(?:option|plan|scenario))?\b")
_RELATION = r"(?:over|under|above|below|within|on) (?:the |our |its )?budget"
_QUESTION = re.compile(
    rf"(?:(?:how (?:much|far) )?{_RELATION} (?:is|was) @|"
    rf"(?:is|was) @ {_RELATION}(?: and (?:if so )?by how much)?|"
    rf"(?:how (?:much|far) )?(?:are we {_RELATION}|{_RELATION} are we) (?:for|with|in|on) @|"
    r"(?:how much|what) (?:does|did|would) @ cost|how much is @|"
    r"(?:does|did|would) @ exceed (?:the |our |its )?budget|"
    r"what (?:is|was) (?:the )?(?:total )?(?:estimate|estimated cost|cost|budget headroom) (?:for|of) @|"
    r"how much (?:budget|headroom) (?:is left|remains|is available) (?:for|with|in) @)")


_UNNAMED = re.compile(
    rf"(?:how much budget (?:is left|remains|is available)|how (?:much|far) {_RELATION} are we|are we {_RELATION})[.?!]*",
    re.I)


def implicit_budget(text: str) -> bool:
    return bool(_UNNAMED.fullmatch(text))


_REPAIRS = r"(?:which|what|how many|list|show|count) (?:of )?(?:the )?(?:open )?(?:temporary )?repairs?(?: jobs?)?"
_OMITTED = re.compile(
    rf"(?:{_REPAIRS} (?:does|did|will|would) @ (?:omit|miss|exclude|leave out|leave open|leave uncovered|skip)|"
    rf"{_REPAIRS} (?:are |were |remain |would be )?(?:omitted|excluded|missing|left out|uncovered|outside)"
    r"(?: by| from| of| under| in| for)? @|"
    r"what (?:open )?(?:temporary )?repairs? (?:does|would) @ fail to cover)")


def _clean(text: str) -> str:
    return " ".join(text.lower().split()).rstrip(".?!").replace("mandatory-only", "mandatory only")


def scope_repair_case(text: str) -> str | None:
    """Omissions from an option include open repairs missing from Original itself."""
    text = _clean(text)
    if re.fullmatch(rf"{_REPAIRS} (?:are |were )?(?:omitted|excluded|left out|uncovered)", text):
        return "this"
    if _OMITTED.fullmatch(re.sub(r"\bit\b", "@", text)):
        return "that"
    match = _CASE.search(text)
    if match and _OMITTED.fullmatch(text[:match.start()] + "@" + text[match.end():]):
        return _ALIASES[match[1]]
    return None


def targeted_repairs(text: str) -> bool:
    """Unsupported option filters cannot fall through to the whole repair register."""
    text = _clean(text)
    return bool(re.search(r"\brepairs?\b", text) and (
        scope_repair_case(text) or re.search(
            r"\b(?:option|scenario|plan|keep review items|leave space open|refill to budget|mandatory only|"
            r"omits?|omitted|uncovered|missing from|left out|leave out)\b", text)))


def actual_spend(text: str) -> bool:
    """An estimate cannot answer an actual payment or expense question."""
    text = _clean(text)
    if (re.search(r"\b(?:time|longest|hours?|minutes?|days?|shifts?)\b", text)
            and not re.search(r"\b(?:costs?|dollars?|money|budget|option|scenario|plan|how much)\b|\$", text)):
        return False
    if re.search(r"\b(?:spend(?:ing)?|spent|expenditures?|expenses?|paid|pay|payments?|invoices?|incurred)\b", text):
        return not re.search(r"(?:\$|\d\s*m(?:illion)?\b)", text) or bool(
            re.search(r"\b(?:did|actual|spent|paid|incurred|option|scenario|plan)\b", text))
    return bool(re.search(r"\bactual(?:s|ly)?\b", text) and re.search(
        r"\b(?:costs?|money|budget|dollars?|expenses?|charges?|amounts?|how much)\b", text))


def prior_price(text: str) -> bool:
    """An elliptical price question needs a single previously priced case."""
    text = _clean(text)
    if re.fullmatch(r"what (?:is|was|would be) its (?:total )?(?:estimated )?(?:cost|estimate|budget headroom)", text):
        return True
    return bool(_QUESTION.fullmatch(re.sub(r"\b(?:it|that|this)\b", "@", text)))


def scope_cost_case(text: str) -> str | None:
    """Accept one complete question. A trial or a comparison needs its own calculation."""
    text = _clean(text)
    if implicit_budget(text):
        return "selected"
    match = _CASE.search(text)
    if not match or not _QUESTION.fullmatch(text[:match.start()] + "@" + text[match.end():]):
        return None
    key = _ALIASES[match[1]]
    # A bare "this" can refer to equipment, a job or the prior answer.
    if key in {"selected", "this", "that"} and match[0].endswith(match[1]):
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
