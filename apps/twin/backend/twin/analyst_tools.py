"""Typed scenario, schedule, and brief tool argument schemas and direct execution engines (D25 PR 6)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from twin import analyst_briefs as briefs
from twin import analyst_network as network
from twin import analyst_scenarios as trials
from twin import planning_answers as simple
from twin.analyst_guards import HardGuardError, domain_impossibility_guard
from twin.analyst_plan import Context
from twin.analyst_query import InvalidRead, Result
from twin.analyst_schema import RELATIVE_SHIFT_RE
from twin.analyst_sources import Evidence, HISTORY_NOTE
from twin.observable import EvidenceUnavailable
from twin.planning_subject import OPTIONS, implicit_budget, scope_cost_case
from twin.unit5a_cpm import rotation as shift_rotation, solve

# Separate trade vocabularies matching the issued datasets:
# - _SCHEDULE_TRADES: P6 baseline primary_craft & daily roster coverage
# - _EVENT_TRADES: event-level trade capacity in scope comparison cases
_SCHEDULE_TRADES = Literal[
    "boilermaker", "inspector", "millwright", "operator",
    "pipefitter", "scaffolder", "welder",
]
_EVENT_TRADES = Literal[
    "boilermaker", "catalyst_specialist", "crane_rigging", "inspector_nde",
    "instrument_tech", "millwright", "pipefitter", "scaffolder",
]
_STAFFING_TRADES = Literal[
    "boilermaker", "catalyst_specialist", "crane_rigging", "inspector",
    "inspector_nde", "instrument_tech", "millwright", "operator",
    "pipefitter", "scaffolder", "welder",
]
_SCHEDULE_TRADE_SET = frozenset({
    "boilermaker", "inspector", "millwright", "operator",
    "pipefitter", "scaffolder", "welder",
})
_EVENT_TRADE_SET = frozenset({
    "boilermaker", "catalyst_specialist", "crane_rigging", "inspector_nde",
    "instrument_tech", "millwright", "pipefitter", "scaffolder",
})
_SCOPE_OPTION = Literal["original", "hold", "refill", "protect", "mandatory"]

_AREA_PATTERN = r"^510-[A-G]$"
_TAG_PATTERN = r"^[A-Z]{1,2}-\d{4}[A-Z]?$"
_ACT_PATTERN = r"^ACT-5A-\d+$"
_PO_PATTERN = r"^PO-REF-A-\d+-\d+$"
_ACTUAL_PATTERN = r"^ACT-2025-\d+$"

_TOOL_GUARD_SOURCE: dict[str, str | None] = {
    "delay": "activities",
    "staffing": "coverage",
    "supplier": "orders",
    "reprice": "work",
    "omissions": "work",
    "compare": "work",
    "path": "activities",
    "roster": "coverage",
    "timing": "activities",
    "asset": None,
    "huddle": "activities",
    "lessons": "history",
    "decisions": None,
    "resources": "activities",
    "safety_review": "handback",
    "freeze": "work",
    "discovery": None,
}


def _validate_wr_ids(ids: list[str]) -> None:
    seen: set[str] = set()
    for wid in ids:
        if not isinstance(wid, str) or not wid.startswith("WR-5A-") or not wid[6:].isdigit():
            raise ValueError(f"Invalid work request ID: {wid!r}")
        if wid in seen:
            raise ValueError(f"Duplicate work request ID: {wid!r}")
        seen.add(wid)


class DelayArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    activity: str | None = Field(default=None, pattern=_ACT_PATTERN)
    amount: int = Field(ge=1, le=672)
    unit: Literal["hour", "shift", "day"] = "shift"


class StaffingArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    trade: _STAFFING_TRADES
    direction: Literal["add", "lose"]
    crews: int = Field(ge=1, le=200)
    crew_size: int | None = Field(default=None, ge=1, le=200)
    shifts: int | None = Field(default=None, ge=1, le=56)
    rotation: Literal["", "day", "night", "both"] = ""
    basis: Literal["per crew", "total people", "total shifts"] = "per crew"

    @model_validator(mode="after")
    def _paired_capacity_fields(self) -> StaffingArgs:
        if (self.shifts is not None) != (self.crew_size is not None):
            raise ValueError("Provide both crew_size and shifts together for an event-capacity staffing trial.")
        return self


class SupplierArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    order_id: str | None = Field(default=None, pattern=_PO_PATTERN)
    tag: str | None = Field(default=None, pattern=_TAG_PATTERN)
    amount: int = Field(ge=1, le=365)
    unit: Literal["day", "week"] = "day"

    @model_validator(mode="after")
    def _has_target(self) -> SupplierArgs:
        if not self.order_id and not self.tag:
            raise ValueError("supplier tool requires order_id or tag")
        return self


class RepriceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    budget_usd: int | None = Field(default=None, ge=1, le=500_000_000)
    remove_ids: list[str] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def _single_mode(self) -> RepriceArgs:
        _validate_wr_ids(self.remove_ids)
        if self.budget_usd is not None and self.remove_ids:
            raise ValueError("Specify either budget_usd or remove_ids, not both")
        if self.budget_usd is None and not self.remove_ids:
            raise ValueError("reprice tool requires budget_usd or remove_ids")
        return self


class OmissionsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    option: _SCOPE_OPTION | None = None
    budget_usd: int | None = Field(default=None, ge=1, le=500_000_000)
    remove_ids: list[str] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def _single_mode(self) -> OmissionsArgs:
        _validate_wr_ids(self.remove_ids)
        modes = sum(bool(x) for x in (self.option is not None, self.budget_usd is not None, bool(self.remove_ids)))
        if modes > 1:
            raise ValueError("Specify at most one of option, budget_usd, or remove_ids")
        return self


class CompareArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    option: _SCOPE_OPTION | None = None


class PathArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    activity: str | None = Field(default=None, pattern=_ACT_PATTERN)
    tag: str | None = Field(default=None, pattern=_TAG_PATTERN)
    direction: Literal["all", "predecessors", "successors"] = "all"

    @model_validator(mode="after")
    def _direction_needs_activity(self) -> PathArgs:
        if self.direction != "all" and not self.activity:
            raise ValueError("direction requires an explicit activity ID")
        return self


class RosterArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    shift: int | None = Field(default=None, ge=1, le=56)
    trade: _SCHEDULE_TRADES | None = None
    rotation: Literal["", "day", "night"] = ""
    activity: str | None = Field(default=None, pattern=_ACT_PATTERN)
    tag: str | None = Field(default=None, pattern=_TAG_PATTERN)


class TimingArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    activity: str | None = Field(default=None, pattern=_ACT_PATTERN)
    tag: str | None = Field(default=None, pattern=_TAG_PATTERN)
    trade: _SCHEDULE_TRADES | None = None
    area: str | None = Field(default=None, pattern=_AREA_PATTERN)
    shift_start: int | None = Field(default=None, ge=1, le=56)
    shift_end: int | None = Field(default=None, ge=1, le=56)

    @model_validator(mode="after")
    def _valid_shift_window(self) -> TimingArgs:
        if self.shift_end is not None and self.shift_start is None:
            raise ValueError("shift_end requires shift_start")
        if self.shift_start is not None and self.shift_end is not None and self.shift_end < self.shift_start:
            raise ValueError("shift_end cannot be earlier than shift_start")
        return self


class AssetArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    tag: str = Field(pattern=_TAG_PATTERN)


class HuddleArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    shift: int | None = Field(default=None, ge=1, le=56)


class LessonsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    tag: str | None = Field(default=None, pattern=_TAG_PATTERN)
    actual_id: str | None = Field(default=None, pattern=_ACTUAL_PATTERN)


class EmptyToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


TYPED_TOOLS: dict[str, type[BaseModel]] = {
    "delay": DelayArgs,
    "staffing": StaffingArgs,
    "supplier": SupplierArgs,
    "reprice": RepriceArgs,
    "omissions": OmissionsArgs,
    "compare": CompareArgs,
    "path": PathArgs,
    "roster": RosterArgs,
    "timing": TimingArgs,
    "asset": AssetArgs,
    "huddle": HuddleArgs,
    "lessons": LessonsArgs,
    "decisions": EmptyToolArgs,
    "resources": EmptyToolArgs,
    "safety_review": EmptyToolArgs,
    "freeze": EmptyToolArgs,
    "discovery": EmptyToolArgs,
}


@dataclass(frozen=True)
class ValidatedToolCall:
    tool_name: str
    args: BaseModel
    question: str
    shift_hours: int | None = None


def _issued_shift_hours(schedule: dict[str, Any]) -> int:
    step = schedule.get("shift_hours")
    if not isinstance(step, int) or isinstance(step, bool) or step <= 0:
        raise EvidenceUnavailable("No issued shift length is recorded for this schedule.")
    return step


def _require_schedule(evidence: Evidence) -> dict[str, Any]:
    schedule = evidence.schedule
    if not schedule.get("schedule_available"):
        raise EvidenceUnavailable("No schedule is available at this date and access.")
    return schedule


_TOOL_ID_STRIP = re.compile(
    r"\b(?:WR-5A-\d+|ACT-5A-\d+|ACT-2025-\d+|PO-REF-A-\d+-\d+|510-[A-G]|"
    r"[A-Z]{1,2}-5\d{3}[A-Z]?|unit\s+5a|5a|2025|2027|2028)\b",
    re.I,
)
_WHOLE_OUTAGE_NOUN = (
    r"(?:(?:whole|entire|overall|full|unit\s*5a)\s+(?:outage|turnaround|shutdown|tar|event|schedule|plan)|"
    r"(?:outage|turnaround|shutdown|tar))"
)
_WHOLE_OUTAGE_DELAY_RE = re.compile(
    rf"\b(?:(?:what\s+if|suppose|assume|if)\s+(?:(?:the|this|that)\s+)?{_WHOLE_OUTAGE_NOUN}(?:\s+start)?\s+(?:starts?|slips?|moves?|shifts?|is\s+delayed|is\s+pushed|is\s+moved|is\s+shifted|begins?)|"
    rf"(?:what\s+if|suppose|assume|if)\s+(?:the\s+)?start\s+of\s+(?:(?:the|this|that)\s+)?{_WHOLE_OUTAGE_NOUN}\s+(?:slips?|moves?|shifts?|is\s+delayed|is\s+pushed|is\s+moved|is\s+shifted))\b|"
    rf"(?:^\s*(?:can\s+(?:i|we)\s+)?|\b(?:what\s+if|suppose|assume|if)\s+(?:i|we|the\s+team|they)\s+)(?:delay(?:ing)?|push(?:ing)?(?:\s+back)?|slip(?:ping)?|postpon(?:e|ing)|shift(?:ing)?|move|moving)\s+(?:the\s+start\s+of\s+)?(?:(?:the|this|that)\s+)?{_WHOLE_OUTAGE_NOUN}(?:\s+(?:start|finish|completion|handback))?(?=\s*(?:back\s+)?(?:(?:by|for)\s+)?(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|a|an)\s+(?:(?:day|night|full|extra|more)\s+)?(?:hours?|hrs?|shifts?|days?|weeks?)(?![\w-])|\s+(?:back|later|late)(?=\s*(?:[?.!,;]|$))|\s*[?.!,;]|\s*$)|"
    rf"^\s*(?:(?:the|this|that)\s+)?{_WHOLE_OUTAGE_NOUN}(?:\s+start)?\s+(?:starts?|slips?|moves?|shifts?|is\s+delayed|is\s+pushed|delayed)\b",
    re.I,
)
_TOOL_LATER_RE = re.compile(
    r"\b(?:late|later|delay\w*|slip\w*|postpone\w*|push\w*\s+(?:[a-z0-9-]+\s+){0,4}?back|behind|defer\w*)\b",
    re.I,
)
_TOOL_START_PREMISE_RE = re.compile(
    r"\b(?:start\w*|delay\w*|slip\w*|postpone\w*|push\w*\s+(?:[a-z0-9-]+\s+){0,4}?back)\b",
    re.I,
)
_TOOL_EARLIER_RE = re.compile(
    r"\b(?:early|earlier|ahead|before|beforehand|prior|in\s+advance|sooner|faster|quicker|speed\s+up|"
    r"accelerat\w*|advance\w*|recover\w*|shorten\w*|shorter|short|forward|"
    r"cut\w*|reduc\w*|avoid\w*|prevent\w*|save\w*|saving|less|fewer|"
    r"shrink\w*|shrank|shrunk|decreas\w*|drop\w*|trim\w*|lower\w*|recoup\w*|"
    r"make\s+up|made\s+up|regain\w*|reclaim\w*|win\s+back|claw\s+back|compress\w*|crash\w*|"
    r"(?:pull|bring|brought|move|push)\w*\s+(?:[a-z0-9-]+\s+){0,2}?(?:forward|up|in)|"
    r"instead\s+of|rather\s+than)\b",
    re.I,
)
_TOOL_QUALIFIER_RE = re.compile(
    r"\b(?:not|never|no|except|unless|at\s+least|at\s+most|up\s+to|"
    r"more\s+than|less\s+than|fewer\s+than|within|nearly|almost|"
    r"(?:over|under)\s+(?:\$|\d)|"
    r"about|around|roughly|approximately|plus|minus|negative|or|either|between|"
    r"maybe|perhaps|percent|half|quarter|couple|few|several|some|many|multiple|"
    r"dont|doesnt|didnt|isnt|arent|wasnt|werent|wont|cant|hasnt|havent|wouldnt|shouldnt)\b|"
    r"\b[a-z]+n['\u2019\u02bc]t\b|\b\d+\s*(?:to|-|\u2013)\s*\d+\b|"
    r"(?:^|[\s(])[-\u2212]\s*\d|[±%<>+]",
    re.I,
)
_LOOKUP_NEG_RE = re.compile(
    r"\b(?:not|never|no|except|excluding|without|other\s+than|outside|"
    r"dont|doesnt|didnt|isnt|arent|wasnt|werent|wont|cant|hasnt|havent)\b|"
    r"\b[a-z]+n['\u2019\u02bc]t\b",
    re.I,
)
_LOOKUP_NEG_OR_REL_RE = re.compile(
    r"\b(?:not|never|no|except|excluding|without|after\w*|before|until|till|til|since|prior\s+to|"
    r"beyond|past|later|earlier|thereafter|subsequent|remaining|rest\s+of|and\s+up|to\s+the\s+end|"
    r"up\s+to|at\s+least|at\s+most|above|below|starting|by\s+shift\s*#?\s*\d+|"
    r"forward|next|following|end|onwards?|other\s+than|outside|"
    r"through(?!\s*(?:shifts?\s*)?#?\s*\d)|"
    r"dont|doesnt|didnt|isnt|arent|wasnt|werent|wont|cant|hasnt|havent)\b|"
    r"\bshift\s*#?\s*\d+\s+on\b|"
    r"\b[a-z]+n['\u2019\u02bc]t\b|[+<>≥≤]",
    re.I,
)
_SPELLED_CARDINAL_RE = re.compile(
    r"\b(?:thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|dozen)\b",
    re.I,
)
_SPELLED_ORDINAL_RE = re.compile(
    r"\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
    r"eleventh|twelfth|thirteenth|fourteenth|fifteenth|sixteenth|seventeenth|"
    r"eighteenth|nineteenth|twentieth|thirtieth|fortieth|fiftieth)\b",
    re.I,
)
_SINGLE_SHIFT_ALLOW_PREV = frozenset({
    "", "on", "in", "for", "during", "at", "give", "show", "list",
    "get", "huddle", "brief", "roster", "work", "working", "works", "cover",
    "covering", "run", "running", "runs", "is", "are", "check", "summarize",
    "me",
})
_WINDOW_SHIFT_ALLOW_PREV = _SINGLE_SHIFT_ALLOW_PREV | frozenset({"from", "between"})
_DETERMINERS = frozenset({"the", "a", "an", "this", "that", "these", "those"})
_SINGLE_SHIFT_OF_NOUNS = frozenset({"roster", "huddle", "brief", "crews", "activities", "tasks"})
_SINGLE_SHIFT_ALLOW_NEXT = frozenset({
    "roster", "huddle", "brief", "crews", "crew", "activities", "activity",
    "tasks", "task", "by", "for", "in", "with", "headcount", "schedule",
})
_TOTAL_PEOPLE_RE = re.compile(
    r"\b(?:\d+\s*(?:people|persons?|workers?|members?)\s+"
    r"(?:in\s+total|total|altogether|combined|across\s+(?:both|all)\s+crews)|"
    r"(?:total\s+of|combined)\s+\d+\s*(?:people|persons?|workers?|members?))\b",
    re.I,
)
_TOTAL_SHIFTS_RE = re.compile(
    r"\b(?:\d+\s*shifts?\s+"
    r"(?:in\s+total|total|altogether|combined|across\s+(?:both|all)\s+crews)|"
    r"(?:total\s+of|combined)\s+\d+\s*shifts?)\b",
    re.I,
)
_TOOL_QUANT_RE = re.compile(
    r"(?:(?P<curr>\$|usd)\s*(?P<cn>\d[\d,]*(?:\.\d+)?)\s*(?P<cmult>k|m|million|thousand)?(?:\b|(?=\s|$|[.,?!]))|"
    r"\b(?:budget|cap|ceiling|limit)\s+(?:of|to|at)\s+(?P<bn>\d[\d,]*(?:\.\d+)?)\s*(?P<bmult>k|m|million|thousand)?(?:\b|(?=\s|$|[.,?!]))|"
    r"(?P<mn>\d[\d,]*(?:\.\d+)?)(?:\s*(?P<mmult>k|million|thousand)|(?P<mmult_t>m))(?:\s+(?:dollars?|usd))?(?:\b|(?=\s|$|[.,?!]))|"
    r"\bshifts?\s*#?\s*(?P<sw1>\d+)\s*(?:to|through|-|\u2013)\s*(?:shifts?\s*#?\s*)?(?P<sw2>\d+)\b|"
    r"\bshift\s*#?\s*(?P<snum>\d+)\b|"
    r"\b(?:crews?\s+of|size\s+of|size)\s+(?P<csize>\d+)\b|"
    r"(?P<qn>\d[\d,]*(?:\.\d+)?)[\s-]+(?:(?:full|extra|additional|more|fewer)\s+)?"
    r"(?:(?!(?:hundred|thousand|million|billion|dozen)\b)[a-z_]+[\s-]+){0,2}?"
    r"(?P<qunit>hours?|hrs?|h\b|shifts?|days?|weeks?|people|persons?|workers?|members?|crews?|usd|dollars?)\b"
    r"(?![\s-]+(?:hours?|hrs?|shifts?|days?|weeks?|people|persons?|workers?|members?)\b)|"
    r"(?P<qn_tight>\d[\d,]*(?:\.\d+)?)(?P<qunit_tight>h)\b)",
    re.I,
)
_INDEF_UNIT_RE = re.compile(
    r"\b(?:a|an|another)\s+"
    r"(?:(?!(?:hundred|thousand|million|billion|dozen|couple|few|several)\b)[a-z_]+[\s-]+){0,2}?"
    r"(?P<aunit>hour|shift|day|week)\b"
    r"(?![\s-]+(?:hours?|hrs?|shifts?|days?|weeks?)\b)",
    re.I,
)


def _norm_tool_unit(raw: str) -> str:
    u = raw.lower()
    if u in {"$", "usd", "dollar", "dollars"}:
        return "$"
    if u in {"h", "hr", "hrs", "hour", "hours"}:
        return "hour"
    if u in {"shift", "shifts"}:
        return "shift"
    if u in {"day", "days"}:
        return "day"
    if u in {"week", "weeks"}:
        return "week"
    if u in {"people", "person", "persons", "worker", "workers", "member", "members"}:
        return "people"
    if u in {"crew", "crews"}:
        return "crew"
    return u


def _extract_tool_quantities(norm_q: str, *, include_indefinite: bool = False) -> list[tuple[float, str]]:
    cleaned = _TOOL_ID_STRIP.sub(" ", norm_q)
    out: list[tuple[float, str]] = []
    mult_map = {"k": 1_000.0, "thousand": 1_000.0, "m": 1_000_000.0, "million": 1_000_000.0}
    matched_spans: list[tuple[int, int]] = []
    for m in _TOOL_QUANT_RE.finditer(cleaned):
        matched_spans.append((m.start(), m.end()))
        if m.group("curr"):
            n = float(m.group("cn").replace(",", "")) * mult_map.get((m.group("cmult") or "").lower(), 1.0)
            out.append((n, "$"))
        elif m.group("bn"):
            n = float(m.group("bn").replace(",", "")) * mult_map.get((m.group("bmult") or "").lower(), 1.0)
            out.append((n, "$"))
        elif m.group("mn"):
            mult = (m.group("mmult") or m.group("mmult_t") or "").lower()
            n = float(m.group("mn").replace(",", "")) * mult_map.get(mult, 1.0)
            out.append((n, "$"))
        elif m.group("sw1"):
            out.append((float(m.group("sw1")), "shift_index"))
            out.append((float(m.group("sw2")), "shift_index"))
        elif m.group("snum"):
            out.append((float(m.group("snum")), "shift_index"))
        elif m.group("csize"):
            out.append((float(m.group("csize")), "people"))
        elif m.group("qn"):
            out.append((float(m.group("qn").replace(",", "")), _norm_tool_unit(m.group("qunit"))))
        elif m.group("qn_tight"):
            out.append((float(m.group("qn_tight").replace(",", "")), "hour"))
    if include_indefinite:
        for m in _INDEF_UNIT_RE.finditer(cleaned):
            if any(s <= m.start() < e for s, e in matched_spans):
                continue
            out.append((1.0, _norm_tool_unit(m.group("aunit"))))
    return out


def _verify_tool_grounding(
    tool_name: str,
    args: BaseModel,
    question: str,
    evidence: Evidence,
    *,
    last: Context | None = None,
    resolved_prior_activity: str | None = None,
) -> None:
    """Verify every explicit ID, qualifier, basis, rotation, and numeric quantity/unit binds between question and args."""
    norm_q = trials.normalized(question)

    # 0. Reject hedged, bounded, percentage, or negated premises on numeric trial tools (on ID-stripped text
    #    so digits inside PO-REF-A-2027-0122 never match numeric ranges), reject earlier/recovery direction on
    #    delay & supplier trials, and reject negated/relational bounds on roster/timing lookups.
    cleaned_q = _TOOL_ID_STRIP.sub(" ", norm_q)
    if isinstance(args, (DelayArgs, StaffingArgs, SupplierArgs, RepriceArgs, OmissionsArgs)):
        if _TOOL_QUALIFIER_RE.search(cleaned_q):
            raise InvalidRead(
                "Give one exact positive trial assumption without negations, bounds, ranges, or percentages."
            )
        if _SPELLED_CARDINAL_RE.search(cleaned_q):
            raise InvalidRead("Use numeric digits for trial amounts rather than spelled-out numbers above twelve.")
    if isinstance(args, (RosterArgs, TimingArgs, HuddleArgs)):
        has_shift_filter = (
            getattr(args, "shift", None) is not None
            or getattr(args, "shift_start", None) is not None
            or getattr(args, "shift_end", None) is not None
            or bool(re.search(r"\bshifts?\b", cleaned_q, re.I))
        )
        rel_check_q = cleaned_q
        if not re.search(r"\bshift\s*#?\s*\d+\b", cleaned_q, re.I) and RELATIVE_SHIFT_RE.search(cleaned_q):
            rel_check_q = RELATIVE_SHIFT_RE.sub("this shift", cleaned_q, count=1)
        if _LOOKUP_NEG_RE.search(cleaned_q) or (has_shift_filter and _LOOKUP_NEG_OR_REL_RE.search(rel_check_q)):
            raise InvalidRead(
                "Roster, timing, and huddle lookups require positive shift or window filters without negations or before/after bounds."
            )
        if has_shift_filter and (_SPELLED_CARDINAL_RE.search(cleaned_q) or _SPELLED_ORDINAL_RE.search(cleaned_q)):
            raise InvalidRead("Use numeric shift digits rather than spelled-out numbers or ordinals.")
        # Strict allowlist check on BOTH sides for closed shift windows AND single-shift references
        # (skipping determiners like "the"/"this" so "as of the shift 20" or "ahead of shifts 10 to 20" cannot bypass).
        win_re = re.compile(r"\bshifts?\s*#?\s*\d+\s*(?:to|through|-|\u2013)\s*(?:shifts?\s*#?\s*)?\d+\b", re.I)

        def _check_shift_context(text: str, start: int, end: int, label: str, allow_prev: frozenset[str]) -> None:
            prev_words = re.findall(r"[a-z]+", text[:start].lower())
            while prev_words and prev_words[-1] in _DETERMINERS:
                prev_words.pop()
            prev_w = prev_words[-1] if prev_words else ""
            if prev_w == "of":
                prev2 = prev_words[-2] if len(prev_words) >= 2 else ""
                if prev2 not in _SINGLE_SHIFT_OF_NOUNS:
                    raise InvalidRead(f"Unsupported shift relation before '{label}' ('{prev2} of').")
            elif prev_w not in allow_prev:
                raise InvalidRead(f"Unsupported shift relation before '{label}' ('{prev_w}').")
            tail = text[end:].lstrip()
            if tail and not re.match(r"^[.,?!;:]", tail):
                next_m = re.match(r"([a-z]+)", tail.lower())
                next_w = next_m.group(1) if next_m else tail[:1]
                if next_w not in _SINGLE_SHIFT_ALLOW_NEXT:
                    raise InvalidRead(f"Unsupported shift relation after '{label}' ('{next_w}').")

        for wm in win_re.finditer(cleaned_q):
            _check_shift_context(cleaned_q, wm.start(), wm.end(), wm.group(0), _WINDOW_SHIFT_ALLOW_PREV)
        no_win = win_re.sub(" ", cleaned_q)
        for sm in re.finditer(r"\bshift\s*#?\s*\d+\b", no_win, re.I):
            _check_shift_context(no_win, sm.start(), sm.end(), sm.group(0), _SINGLE_SHIFT_ALLOW_PREV)
    if isinstance(args, (DelayArgs, SupplierArgs)):
        if _TOOL_EARLIER_RE.search(cleaned_q) or not _TOOL_LATER_RE.search(cleaned_q):
            raise InvalidRead("Delay and supplier trials model later starts or arrivals only, not earlier recovery.")

    # 1. Bidirectional ID grounding.
    act_ids = sorted(set(re.findall(r"\bACT-5A-\d+\b", question.upper())))
    if act_ids:
        if len(act_ids) > 1:
            raise InvalidRead("Test or inspect one scheduled activity at a time.")
        arg_act = getattr(args, "activity", None)
        if arg_act != act_ids[0]:
            raise InvalidRead(f"Activity ID {act_ids[0]} named in question must match tool activity argument.")
    elif getattr(args, "activity", None) is not None and getattr(args, "activity") != resolved_prior_activity:
        # Prevent the model from inventing or picking an ambiguous activity ID when no ACT-5A-NNN appears in question.
        arg_act = getattr(args, "activity")
        acts = evidence.schedule.get("activities", []) if evidence.schedule.get("schedule_available") else []
        task = next((a for a in acts if a["activity_id"] == arg_act), None)
        if not task:
            raise InvalidRead(f"Unknown activity ID: {arg_act!r}")
        q_words = set(re.findall(r"[a-z]{4,}", norm_q)) - {
            "what", "shift", "shifts", "start", "starts", "delay", "slip", "slips", "late", "later", "push", "back", "unit",
            "show", "list", "task", "activity", "predecessors", "successors", "schedule", "timing", "roster", "crew",
        }
        overlaps: list[tuple[int, str]] = []
        for a in acts:
            ov = len(q_words & set(re.findall(r"[a-z]{4,}", a["name"].lower())))
            if ov > 0:
                overlaps.append((ov, a["activity_id"]))
        if not overlaps:
            raise InvalidRead(f"Activity {arg_act} is not named or grounded in the question.")
        best_score = max(s for s, _ in overlaps)
        best_ids = [aid for s, aid in overlaps if s == best_score]
        if len(best_ids) != 1 or best_ids[0] != arg_act:
            raise InvalidRead(f"Activity {arg_act} is not uniquely identified by the question.")

    wr_ids = sorted(set(re.findall(r"\bWR-5A-\d+\b", question.upper())))
    arg_wrs = set(getattr(args, "remove_ids", []))
    if wr_ids or arg_wrs:
        if set(wr_ids) != arg_wrs:
            raise InvalidRead(f"Work request IDs {wr_ids} in question must match tool remove_ids argument.")
    po_ids = sorted(set(re.findall(r"\bPO-REF-A-\d+-\d+\b", question.upper())))
    if po_ids:
        if len(po_ids) > 1:
            raise InvalidRead("Test one purchase order at a time.")
        if getattr(args, "order_id", None) != po_ids[0]:
            raise InvalidRead(f"Purchase order {po_ids[0]} in question must match tool order_id argument.")
    elif isinstance(args, SupplierArgs) and not re.findall(r"\b[A-Z]{1,2}-5\d{3}[A-Z]?\b", question.upper()):
        # Reverse grounding for supplier tool when neither PO ID nor equipment tag appears in the question:
        # require the target order/tag to uniquely match order item words in the question.
        orders = evidence.dataset("orders").rows
        q_words = set(re.findall(r"[a-z]{4,}", norm_q)) - {
            "what", "order", "orders", "supplier", "vendor", "arrives", "arrive", "late", "later",
            "delay", "delayed", "slip", "slips", "days", "weeks", "week", "promise", "delivery",
        }
        overlaps: list[tuple[int, dict[str, Any]]] = []
        for o in orders:
            item_words = set(re.findall(r"[a-z]{4,}", str(o.get("item", "")).lower()))
            ov = len(q_words & item_words)
            if ov > 0:
                overlaps.append((ov, o))
        if not overlaps:
            raise InvalidRead("Supplier target is not named or grounded in the question.")
        best_score = max(s for s, _ in overlaps)
        best_orders = [o for s, o in overlaps if s == best_score]
        if args.order_id:
            if len(best_orders) != 1 or best_orders[0]["id"] != args.order_id:
                raise InvalidRead(f"Purchase order {args.order_id} is not uniquely identified by the question.")
        elif args.tag:
            best_tags = {o["tag"] for o in best_orders}
            if len(best_tags) != 1 or next(iter(best_tags)) != args.tag:
                raise InvalidRead(f"Equipment {args.tag} supplier order is not uniquely identified by the question.")
    actual_ids = sorted(set(re.findall(r"\bACT-2025-\d+\b", question.upper())))
    if actual_ids:
        if len(actual_ids) > 1 or getattr(args, "actual_id", None) != actual_ids[0]:
            raise InvalidRead(f"Historical actual ID {actual_ids} in question must match tool actual_id argument.")
    elif getattr(args, "actual_id", None) is not None:
        arg_actual = getattr(args, "actual_id")
        prior_actual_ok = bool(last is not None and last.assumptions.get("actual_id") == arg_actual)
        sel_actual_ok = False
        if evidence.q.tag and re.search(
            r"\b(?:this|selected|current|here|it|asset|equipment|drum|vessel|exchanger|pump|tower|column|compressor|heater|reactor|valve)\b",
            norm_q,
        ):
            hist_rows = evidence.dataset("history").rows if evidence.dataset("history").rows else []
            tag_actuals = [r["id"] for r in hist_rows if r.get("tag") == evidence.q.tag]
            sel_actual_ok = len(tag_actuals) == 1 and tag_actuals[0] == arg_actual
        if not (prior_actual_ok or sel_actual_ok):
            raise InvalidRead(
                f"Historical actual ID {arg_actual!r} is not grounded in the question, selected tag, or prior turn."
            )
    tag_ids = sorted(set(re.findall(r"\b[A-Z]{1,2}-5\d{3}[A-Z]?\b", question.upper())))
    if tag_ids:
        if hasattr(args, "tag"):
            if len(tag_ids) > 1 or getattr(args, "tag", None) != tag_ids[0]:
                raise InvalidRead(f"Equipment tag {tag_ids} in question must match tool tag argument.")
        elif isinstance(args, DelayArgs) and args.activity is not None:
            acts = evidence.schedule.get("activities", []) if evidence.schedule.get("schedule_available") else []
            task = next((a for a in acts if a["activity_id"] == args.activity), None)
            if not task or not set(tag_ids) <= set(task.get("equipment_tags", [])):
                raise InvalidRead(f"Equipment tag {tag_ids} is not linked to activity {args.activity}.")
        else:
            raise InvalidRead(f"Equipment tag {tag_ids[0]} cannot be dropped by {tool_name}.")
    elif getattr(args, "tag", None) is not None and not isinstance(args, SupplierArgs):
        sel_ok = bool(
            evidence.q.tag
            and getattr(args, "tag") == evidence.q.tag
            and re.search(r"\b(?:this|selected|current|here|it|asset|equipment|drum|vessel|exchanger|pump|tower|column|compressor|heater|reactor|valve)\b", norm_q)
        )
        if not sel_ok:
            raise InvalidRead(f"Equipment tag {args.tag!r} is not named in the question.")

    # 1b. Ground trade, area, and direction arguments against the question.
    _trade_cues = {
        "boilermaker": r"\bboilermaker\w*\b",
        "catalyst_specialist": r"\bcatalyst\w*\b",
        "crane_rigging": r"\b(?:crane\w*|rigg\w*|lift\w*)\b",
        "inspector": r"\b(?:inspectors?|inspection\s+(?:crews?|trades?|crafts?|teams?))\b",
        "inspector_nde": r"\b(?:inspect\w*|nde|ndt)\b",
        "instrument_tech": r"\b(?:instrument\w*|inst\b|i&c)\b",
        "millwright": r"\bmillwright\w*\b",
        "operator": r"\b(?:operators?|ops\s+crews?)\b",
        "pipefitter": r"\b(?:pipefitt\w*|piping\s+(?:crews?|trades?|crafts?|teams?))\b",
        "scaffolder": r"\b(?:scaffolder\w*|scaffold(?:ing)?\s+(?:crews?|trades?|crafts?|teams?))\b",
        "welder": r"\b(?:welders?|welding\s+(?:crews?|trades?|crafts?|teams?))\b",
    }
    _sched_trade_cues = {
        k: _trade_cues[k]
        for k in ("boilermaker", "inspector", "millwright", "operator", "pipefitter", "scaffolder", "welder")
    }
    arg_trade = getattr(args, "trade", None)
    if arg_trade:
        tcue = _trade_cues.get(arg_trade)
        if tcue and not re.search(tcue, norm_q):
            raise InvalidRead(f"Trade {arg_trade!r} is not named in the question.")
    elif isinstance(args, (RosterArgs, TimingArgs)):
        named_sched = [t for t, pat in _sched_trade_cues.items() if re.search(pat, norm_q)]
        if named_sched:
            raise InvalidRead(f"Named schedule trade {named_sched!r} was dropped from {tool_name} arguments.")
    if isinstance(args, TimingArgs) and args.area:
        if args.area.upper() not in question.upper():
            raise InvalidRead(f"Area {args.area!r} is not named in the question.")
    if isinstance(args, StaffingArgs):
        has_add = bool(re.search(r"\b(?:add\w*|extra|more|gain\w*|hire\w*|bring\s+in|increase\w*|plus|additional)\b", norm_q))
        has_lose = bool(re.search(r"\b(?:los(?:e|es|t|ing)|loss\w*|remov\w*|drop\w*|cut\w*|down|short|miss\w*|without|free\w*|minus|fewer|less|pull\w*|absent|unavailable)\b", norm_q))
        if args.direction == "add" and not has_add:
            raise InvalidRead("Staffing direction 'add' is not grounded in the question.")
        if args.direction == "lose" and not has_lose:
            raise InvalidRead("Staffing direction 'lose' is not grounded in the question.")
    if isinstance(args, PathArgs):
        has_what_depends_on = bool(
            re.search(
                r"\b(?:what|which)(?:\s+(?!does\b|do\b|did\b|act-5a-\d+\b)[a-z]+){0,4}\s+depend(?:s|ed|ing)?\s+on\b|"
                r"\bdepend(?:s|ed|ing)?\s+on\s+(?:act-5a-\d+|it|this|that)\b",
                norm_q,
                re.I,
            )
        )
        has_pred_cue = bool(
            re.search(r"\b(?:predecessor\w*|before|prior|upstream|prereq\w*|must\s+finish\s+before)\b", norm_q)
        ) or (bool(re.search(r"\bdepend\w*\s+on\b", norm_q)) and not has_what_depends_on)
        has_succ_cue = bool(
            re.search(r"\b(?:successor\w*|after|downstream|follow\w*|impact\w*|next)\b", norm_q)
        ) or has_what_depends_on
        if args.direction == "predecessors" and not has_pred_cue:
            raise InvalidRead("Path direction 'predecessors' is not grounded in the question.")
        if args.direction == "successors" and not has_succ_cue:
            raise InvalidRead("Path direction 'successors' is not grounded in the question.")
        if args.direction == "all":
            if has_pred_cue and not has_succ_cue:
                raise InvalidRead("Question asks for predecessors; path direction cannot be 'all'.")
            if has_succ_cue and not has_pred_cue:
                raise InvalidRead("Question asks for successors; path direction cannot be 'all'.")

    # 2. Whole-outage delay requires explicit whole-outage delay subject/object wording when activity is omitted.
    if isinstance(args, DelayArgs) and args.activity is None:
        if not _WHOLE_OUTAGE_DELAY_RE.search(question):
            raise InvalidRead("Whole-outage delay requires explicit whole-outage wording or a named activity ID.")

    # 2b. Staffing basis and rotation must match explicit wording bound to the quantity/rotation in the question.
    if isinstance(args, StaffingArgs):
        has_total_people = bool(_TOTAL_PEOPLE_RE.search(norm_q))
        has_total_shifts = bool(_TOTAL_SHIFTS_RE.search(norm_q))
        if args.crews > 1:
            if args.basis == "total people" and not has_total_people:
                raise InvalidRead("Staffing basis 'total people' requires total/combined wording next to people count.")
            if args.basis == "total shifts" and not has_total_shifts:
                raise InvalidRead("Staffing basis 'total shifts' requires total/combined wording next to shift count.")
            if args.basis == "per crew" and (has_total_people or has_total_shifts):
                raise InvalidRead("Question specifies a total across crews; staffing basis cannot be 'per crew'.")
        has_day = bool(re.search(r"\bdays?\b", norm_q))
        has_night = bool(re.search(r"\bnights?\b", norm_q))
        has_both = bool(re.search(r"\b(?:both\s+rotations?|all\s+shifts|every\s+shift)\b", norm_q)) or (has_day and has_night)
        if args.rotation == "day" and (not has_day or has_night):
            raise InvalidRead("Staffing rotation 'day' does not match day/night wording in the question.")
        if args.rotation == "night" and (not has_night or has_day):
            raise InvalidRead("Staffing rotation 'night' does not match day/night wording in the question.")
        if args.rotation == "both" and not has_both:
            raise InvalidRead("Staffing rotation 'both' requires explicit both-rotation or all-shifts wording.")

    # 3. Bidirectional quantity & unit grounding for numeric tools.
    arg_quants: list[tuple[float, str]] = []
    if isinstance(args, DelayArgs):
        arg_quants.append((float(args.amount), args.unit))
    elif isinstance(args, StaffingArgs):
        arg_quants.append((float(args.crews), "crew"))
        if args.crew_size is not None:
            arg_quants.append((float(args.crew_size), "people"))
        if args.shifts is not None:
            arg_quants.append((float(args.shifts), "shift"))
    elif isinstance(args, SupplierArgs):
        arg_quants.append((float(args.amount), args.unit))
    elif isinstance(args, (RepriceArgs, OmissionsArgs)):
        if args.budget_usd is not None:
            arg_quants.append((float(args.budget_usd), "$"))
    elif isinstance(args, RosterArgs):
        if args.shift is not None:
            arg_quants.append((float(args.shift), "shift_index"))
    elif isinstance(args, TimingArgs):
        if args.shift_start is not None:
            arg_quants.append((float(args.shift_start), "shift_index"))
        if args.shift_end is not None and args.shift_end != args.shift_start:
            arg_quants.append((float(args.shift_end), "shift_index"))
    elif isinstance(args, HuddleArgs):
        if args.shift is not None:
            arg_quants.append((float(args.shift), "shift_index"))

    include_indef = isinstance(args, (DelayArgs, SupplierArgs, StaffingArgs))
    quant_text = norm_q
    if isinstance(args, StaffingArgs) and args.shifts is None and args.rotation in {"day", "night"}:
        # Exempt only bare rotation location wording ("on/during a day/night shift"), never duration wording
        # ("for a single night shift", "for a night shift", "for 1 night shift").
        quant_text = re.sub(rf"\b(?:on|during)\s+a\s+{args.rotation}\s+shift\b", " ", quant_text, flags=re.I)
    q_quants = _extract_tool_quantities(quant_text, include_indefinite=include_indef)
    # Match one-to-one between question quantities and argument quantities (for parameterized tools),
    # and fail closed if any bare digit remains outside IDs and matched quantities (e.g. "shift 26 and 27").
    if isinstance(args, (DelayArgs, StaffingArgs, SupplierArgs, RepriceArgs, OmissionsArgs, RosterArgs, TimingArgs, HuddleArgs)):
        leftover_text = _TOOL_QUANT_RE.sub(" ", cleaned_q)
        leftover_digits = re.findall(r"\d+(?:\.\d+)?(?:st|nd|rd|th)?", leftover_text)
        if leftover_digits:
            raise InvalidRead(
                f"Unbound number(s) {', '.join(leftover_digits)} in question cannot be dropped by {tool_name}."
            )
        remaining_q = list(q_quants)
        for aval, aunit in arg_quants:
            idx = next((i for i, (qv, qu) in enumerate(remaining_q) if qu == aunit and abs(qv - aval) < 1e-4), None)
            if idx is None:
                raise InvalidRead(f"Tool argument {aval:g} {aunit} is not grounded in the question.")
            remaining_q.pop(idx)
        if remaining_q:
            raise InvalidRead(
                f"Question quantity {remaining_q[0][0]:g} {remaining_q[0][1]} was dropped from {tool_name} arguments."
            )


_TOOL_AREA_OR_EXCL_RE = re.compile(
    r"\b510-[a-g]\b|\b(?:outside|excluding|other\s+than|except(?:\s+for)?|not\s+in|besides|apart\s+from|"
    r"without(?!\s+refill\b))\b",
    re.I,
)
_TOOL_COUNT_RE = re.compile(r"\b(?:count|how\s+many|number\s+of)\b", re.I)
_TOOL_RANK_OR_STAT_RE = re.compile(
    r"\b(?:rank(?:ed|ing)?|top\s+\d+|bottom\s+\d+|highest|lowest|most|least|largest|smallest|"
    r"biggest|longest|shortest|average|mean|sorted\s+by|ordered\s+by)\b",
    re.I,
)
_SCOPE_TOOL_FIELD_QUAL_RE = re.compile(
    r"\b(?:high[- ]risk|medium[- ]risk|low[- ]risk|risk\s+(?:level|rating|tier)|score[ds]?|by\s+score|"
    r"boilermaker\w*|pipefitt\w*|weld\w*|millwright\w*|scaffold\w*|inspector\w*|operator\w*|rigg\w*|"
    r"crane\w*|instrument\w*|nde|electric\w*|mechanic\w*|catalyst\w*|shortfall\s+hours?)\b",
    re.I,
)
_COMPARE_NEG_OR_SUBSET_RE = re.compile(
    r"\b(?:not|no|never|none|discretionary|mandatory\s+(?:work|jobs?|requests?|items?))\b|n['’\u02bc]t\b",
    re.I,
)


def _named_scope_options(question: str) -> set[str]:
    """Return every canonical _SCOPE_OPTION key explicitly named in the question."""
    text = " ".join(question.lower().split())
    found: set[str] = set()
    if re.search(r"\b(?:original(?:\s+(?:scope|option|plan|scenario|trial|list))?|full\s+scope)\b", text):
        found.add("original")
    if re.search(
        r"\b(?:leave\s+space\s+open|no[- ]refill|without\s+refill|"
        r"hold\s+(?:scope|option|plan|scenario|trial|list)|"
        r"(?:under|for|with|does|would|summarize)\s+(?:the\s+)?hold\b)\b",
        text,
    ):
        found.add("hold")
    stripped = re.sub(r"\b(?:no[- ]refill|without\s+refill)\b", " ", text)
    if re.search(r"\b(?:refill\s+to\s+budget|refill(?:ing)?(?:\s+(?:scope|option|plan|scenario|trial|list))?)\b", stripped):
        found.add("refill")
    if re.search(r"\b(?:keep\s+review\s+items|protect(?:\s+(?:scope|option|plan|scenario|trial|list))?)\b", text):
        found.add("protect")
    if re.search(r"\b(?:mandatory[- ]only|mandatory\s+(?:scope|option|plan|scenario|trial|list))\b", text):
        found.add("mandatory")
    return found


def _validate_scope_option_arg(
    option: str | None,
    question: str,
    last: Context | None,
    *,
    is_compare: bool,
) -> set[str]:
    """Require bidirectional match between args.option and scope options named or referenced in the question."""
    named_opts = _named_scope_options(question)
    deictic_opt_ref = bool(
        re.search(
            r"\b(?:that|this)\s+(?:scope\s+)?option\b|\bdoes\s+(?:it|that)\s+(?:omit|cost|exceed|remove|cut)\b",
            question,
            re.I,
        )
    )
    prior_opt = last.assumptions.get("scope_option") if (last and deictic_opt_ref) else None
    multi_compare_cue = bool(
        re.search(
            r"\b(?:all|every|other|vs\.?|versus|compare|comparison|options|scenarios|alternatives)\b",
            question,
            re.I,
        )
    )
    if deictic_opt_ref and not prior_opt:
        raise InvalidRead("Name the scope option or restate the trial budget.")

    effective_opts = named_opts | ({prior_opt} if prior_opt else set())
    if effective_opts:
        if len(effective_opts) > 1:
            if not is_compare:
                raise InvalidRead("Omissions tool applies to one scope option at a time.")
            if option is not None:
                raise InvalidRead("Multiple scope options were named; leave option unset to compare them.")
        else:
            only_opt = next(iter(effective_opts))
            if option is not None and option != only_opt:
                if prior_opt and only_opt == prior_opt and not named_opts:
                    raise InvalidRead(
                        f"Scope option {option!r} does not match the prior turn's scope option ({prior_opt!r})."
                    )
                raise InvalidRead(
                    f"Scope option {option!r} does not match the option named in the question ({only_opt!r})."
                )
            if option is None and (not is_compare or not multi_compare_cue):
                if prior_opt and only_opt == prior_opt and not named_opts:
                    raise InvalidRead(
                        f"Question refers to the prior turn's scope option ({prior_opt!r}); option must match it."
                    )
                raise InvalidRead(f"Question names scope option {only_opt!r}; option must match it.")
    elif option is not None:
        raise InvalidRead(f"Scope option {option!r} was not named in the question; leave option unset.")
    return effective_opts


def validate_tool_call(
    tool_name: str,
    raw_args: dict[str, Any] | None,
    *,
    question: str,
    evidence: Evidence,
    last: Context,
    allow_or_clarify: bool = False,
    selected_shift: int | None = None,
) -> ValidatedToolCall:
    """Validate a model-proposed tool name and typed arguments against issued Unit 5A evidence."""
    if not question or not question.strip():
        raise InvalidRead("A non-empty user question is required for tool validation.")
    if tool_name not in TYPED_TOOLS:
        raise InvalidRead(f"Unknown tool: {tool_name!r}")

    model_cls = TYPED_TOOLS[tool_name]
    cleaned_raw = dict(raw_args or {})
    for fname, finfo in model_cls.model_fields.items():
        if fname in cleaned_raw and cleaned_raw[fname] == "" and finfo.default is None:
            cleaned_raw[fname] = None
    args = model_cls.model_validate(cleaned_raw)

    # Choose guard source after parsing args so event-capacity staffing uses "work" instead of "coverage".
    guard_source = _TOOL_GUARD_SOURCE.get(tool_name)
    if isinstance(args, StaffingArgs):
        guard_source = "work" if (args.crew_size and args.shifts) else "coverage"
    if refusal := domain_impossibility_guard(question, source=guard_source, allow_or_clarify=allow_or_clarify):
        raise HardGuardError(refusal)

    # Server-side equipment existence check before grounding so unknown tags (e.g. X-9999) fail with a clear message.
    valid_tags = {row["tag"] for row in evidence.dataset("equipment").rows if row.get("tag")}
    if hasattr(args, "tag") and getattr(args, "tag"):
        t = getattr(args, "tag")
        if t not in valid_tags:
            raise InvalidRead(f"Unknown equipment tag: {t!r}")

    resolved_prior_activity: str | None = None
    if isinstance(args, DelayArgs) and args.activity is None and not re.search(r"\bACT-5A-\d+\b", question, re.I):
        whole_m = _WHOLE_OUTAGE_DELAY_RE.search(question)
        explicit_act_ref_m = re.search(
            r"\b(?:that|this|same|previous|last)\s+(?:one|activity|task|job|work|item)\b",
            question,
            re.I,
        )
        _non_act_follow = (
            r"(?!\s+(?:(?:whole|entire|overall|full|unit\s*5a)\s+)?"
            r"(?:outage|turnaround|shutdown|tar|event|schedule|plan|shift|day|night|morning|evening|rotation|crew|hour|week)\b)"
        )
        prior_ref_m = (
            explicit_act_ref_m
            or re.search(r"\b(?:it|its)\b", question, re.I)
            or re.search(
                rf"\b(?:what\s+if|suppose|assume|if|delay|push|slip|postpone|move)\s+(?:this|that)\b{_non_act_follow}",
                question,
                re.I,
            )
            or re.search(
                rf"(?:^\s*|\b(?:we|i|they|team|to|can\s+we|could\s+we)\s+)shift\s+(?:this|that)\b{_non_act_follow}",
                question,
                re.I,
            )
        )
        has_any_outage_word = bool(re.search(r"\b(?:outage|turnaround|shutdown|tar)\b", question, re.I))
        if whole_m:
            if explicit_act_ref_m or (prior_ref_m and prior_ref_m.start() < whole_m.start()):
                raise InvalidRead("Specify whether the delay applies to the prior activity or to the whole outage.")
        elif prior_ref_m and has_any_outage_word:
            raise InvalidRead("Specify whether the delay applies to the prior activity or to the whole outage.")
        elif prior_ref_m:
            if last and (prior_act := last.activity()):
                args = args.model_copy(update={"activity": prior_act})
                resolved_prior_activity = prior_act
            else:
                raise InvalidRead("Name the activity ID to delay.")

    try:
        _verify_tool_grounding(
            tool_name,
            args,
            question,
            evidence,
            last=last,
            resolved_prior_activity=resolved_prior_activity,
        )
    except InvalidRead:
        if resolved_prior_activity is not None:
            raise InvalidRead("Tool arguments do not match the prior turn's activity.")
        raise

    shift_hours: int | None = None

    if isinstance(args, DelayArgs):
        # D23: delay trials apply strictly to explicit start delays, never finish, handback, completion, or overrun targets.
        norm_q = trials.normalized(question)
        explicit_start_premise = (
            (
                trials.assumed_start_delay(question)
                or bool(
                    re.search(
                        r"\bstarts?\s+(?:late|later|\d+\s+(?:shifts?|hours?|days?)\s+(?:late|later)|by\s+\d+\s+(?:shifts?|hours?|days?))\b",
                        norm_q,
                    )
                )
            )
            and not re.search(
                r"\b(?:finish(?:es|ed|ing)?\s+(?:\d+\s+(?:shifts?|hours?|days?)\s+)?(?:late|later)|"
                r"tak(?:es?|ing)\s+(?:\d+\s+(?:shifts?|hours?|days?)\s+)?longer|"
                r"extend(?:s|ed|ing)?\s+(?:the\s+)?duration|"
                r"\d+\s+(?:extra|more|additional)\s+(?:shifts?|hours?|days?)\s+(?:of\s+)?(?:duration|work))\b",
                norm_q,
            )
        )
        finish_premise = (
            (bool(trials.changes_finish(norm_q)) and not explicit_start_premise)
            or bool(re.search(
                r"\b(?:finish\w*|complet\w*|end(?:s|ed|ing)?|hand(?:ed|ing)?[\s-]*(?:back|over|off)|turnover|"
                r"return\s+to\s+service|restart\w*|startup|start\s*up|"
                r"overrun\w*|extend\w*|longer|(?:runs?|ran|running|goes|going|went)\s+long|"
                r"duration|takes?|taking|lasts?|lasting|"
                r"extra|more|additional|needs?|(?:outage|turnaround|shutdown)\s+(?:runs?|takes?))\b",
                norm_q,
                re.I,
            ))
            or not _TOOL_START_PREMISE_RE.search(norm_q)
        )
        if finish_premise:
            raise InvalidRead("D23 limits delay trials to explicit start delays, not finish or return-to-service dates.")
        schedule = _require_schedule(evidence)
        step = _issued_shift_hours(schedule)
        shift_hours = step
        if args.activity:
            valid_acts = {a["activity_id"] for a in schedule["activities"]}
            if args.activity not in valid_acts:
                raise InvalidRead(f"Unknown activity ID: {args.activity!r}")
        hours = args.amount * {"hour": 1, "shift": step, "day": 24}[args.unit]
        if hours > 672:
            raise InvalidRead("Delay trial cannot exceed 28 days (672 hours).")

    elif isinstance(args, StaffingArgs):
        schedule = _require_schedule(evidence)
        shift_hours = _issued_shift_hours(schedule)
        is_event_trial = bool(args.crew_size and args.shifts)
        is_ppc_loss = args.direction == "lose" and args.rotation in {"day", "night", "both"} and not is_event_trial
        if is_event_trial and args.trade not in _EVENT_TRADE_SET:
            raise InvalidRead(
                f"Trade {args.trade!r} has no issued event capacity record. "
                f"Event-capacity trades: {', '.join(sorted(_EVENT_TRADE_SET))}."
            )
        if is_ppc_loss and args.trade not in _SCHEDULE_TRADE_SET:
            raise InvalidRead(
                f"Trade {args.trade!r} is not on the issued daily shift roster. "
                f"Scheduled trades: {', '.join(sorted(_SCHEDULE_TRADE_SET))}."
            )

    elif isinstance(args, SupplierArgs):
        if re.search(r"\bfrom\s+(?:the\s+)?(?:step\s+)?need(?:\s+date)?\b", question, re.I):
            raise InvalidRead("Supplier slip trials shift from the issued supplier promise date, not from a step need date.")
        orders = evidence.dataset("orders").rows
        if args.order_id:
            matched_order = next((o for o in orders if o["id"] == args.order_id), None)
            if not matched_order:
                raise InvalidRead(f"Unknown purchase order ID: {args.order_id!r}")
            if args.tag and matched_order["tag"] != args.tag:
                raise InvalidRead(
                    f"Purchase order {args.order_id!r} belongs to {matched_order['tag']!r}, not {args.tag!r}."
                )
        elif args.tag:
            if not any(o["tag"] == args.tag for o in orders):
                raise InvalidRead(f"No issued purchase order found for equipment {args.tag!r}")

    elif isinstance(args, (RepriceArgs, OmissionsArgs)):
        if isinstance(args, OmissionsArgs):
            if not re.search(
                r"\b(?:omit(?:ted|s)?|omissions?|drop(?:ped|s)?|cut(?:s)?|remov(?:ed?|es|al)|defer(?:red|s)?|"
                r"left\s+out|not\s+included|uncovered|fail\s+to\s+cover|without\s+refill|"
                r"excluded\s+from\s+(?:the\s+)?(?:scope|option|scenario|budget|plan))\b",
                question,
                re.I,
            ):
                raise InvalidRead("Omissions tool requires a question about omitted, cut, dropped, or deferred scope.")
            if _TOOL_AREA_OR_EXCL_RE.search(question):
                raise InvalidRead("Omissions tool does not filter by plant area or exclusions.")
            if _SCOPE_TOOL_FIELD_QUAL_RE.search(question):
                raise InvalidRead("Omissions tool does not filter or sort by risk tier, score, or trade.")
            if _TOOL_RANK_OR_STAT_RE.search(question):
                raise InvalidRead("Omissions tool cannot replace a ranking, superlative, or sorted request.")
            named_opts = (
                _validate_scope_option_arg(args.option, question, last, is_compare=False)
                if not args.remove_ids and args.budget_usd is None
                else set()
            )
            if _TOOL_COUNT_RE.search(question):
                explicit_opt_ref = bool(named_opts) or bool(
                    re.search(r"\b(?:that|this|the\s+selected|the\s+current)\s+(?:scope\s+)?option\b", question, re.I)
                )
                is_option_cut_count = (
                    explicit_opt_ref
                    and bool(re.search(r"\b(?:repairs?|mandatory|requests?|jobs?)\b", question, re.I))
                    and not re.search(r"\bdiscretionary\b", question, re.I)
                )
                if not is_option_cut_count:
                    raise InvalidRead("Omissions tool cannot replace a general count request.")
        if args.remove_ids:
            active_ids = {i["request_id"] for i in evidence.active}
            unknown = [wid for wid in args.remove_ids if wid not in active_ids]
            if unknown:
                raise InvalidRead(f"Unknown work request ID(s): {', '.join(unknown)}")

    elif isinstance(args, CompareArgs):
        named_opts = _validate_scope_option_arg(args.option, question, last, is_compare=True)
        has_scope_option_cue = bool(named_opts) or bool(
            re.search(
                r"\b(?:(?:scope|turnaround|board)\s+(?:options?|alternatives?|scenarios?|cases?|plans?|estimates?)|"
                r"options?\s+(?:comparison|summary|cost|hours|scope)|"
                r"(?:that|this|the\s+selected|the\s+current)\s+(?:scope\s+)?option)\b",
                question,
                re.I,
            )
        ) or implicit_budget(question) or bool(scope_cost_case(question))
        if not has_scope_option_cue:
            raise InvalidRead("Compare tool requires explicit scope-option or board-option wording.")
        if _TOOL_AREA_OR_EXCL_RE.search(question):
            raise InvalidRead("Compare tool does not filter by plant area or exclusions.")
        if _SCOPE_TOOL_FIELD_QUAL_RE.search(question):
            raise InvalidRead("Compare tool does not filter or sort by risk tier, score, or trade.")
        stripped_compare = re.sub(r"\b(?:no[- ]refill|without\s+refill)\b", " ", question, flags=re.I)
        if _COMPARE_NEG_OR_SUBSET_RE.search(stripped_compare):
            raise InvalidRead("Compare tool does not support negation or subset filters on scope options.")
        if _TOOL_COUNT_RE.search(question) or _TOOL_RANK_OR_STAT_RE.search(question):
            raise InvalidRead("Compare tool cannot replace a count, ranking, superlative, or sorted request.")

    elif isinstance(args, (PathArgs, RosterArgs, TimingArgs)):
        schedule = _require_schedule(evidence)
        uses_selected_shift = bool(
            RELATIVE_SHIFT_RE.search(question)
            and not re.search(r"\bshift\s*#?\s*\d+\b", question, re.I)
        )
        raw_shift = selected_shift if selected_shift is not None else getattr(evidence.q, "shift", None)
        panel_shift = raw_shift if isinstance(raw_shift, int) and 1 <= raw_shift <= 56 else None
        if isinstance(args, RosterArgs) and args.shift is None and uses_selected_shift and panel_shift is not None:
            args = args.model_copy(update={"shift": panel_shift})
        elif isinstance(args, TimingArgs) and args.shift_start is None and uses_selected_shift and panel_shift is not None:
            args = args.model_copy(update={"shift_start": panel_shift, "shift_end": panel_shift})
        if getattr(args, "activity", None):
            valid_acts = {a["activity_id"] for a in schedule.get("activities", [])}
            if args.activity not in valid_acts:
                raise InvalidRead(f"Unknown activity ID: {args.activity!r}")
        if isinstance(args, PathArgs) and args.activity and args.tag:
            task = next(a for a in schedule["activities"] if a["activity_id"] == args.activity)
            if args.tag not in task.get("equipment_tags", []):
                raise InvalidRead(f"Activity {args.activity} is not linked to equipment {args.tag}.")
        if isinstance(args, RosterArgs) and args.shift is not None and args.rotation:
            actual_rot = shift_rotation(args.shift)
            if actual_rot != args.rotation:
                raise EvidenceUnavailable(
                    f"Shift {args.shift} is a {actual_rot} shift, not a {args.rotation} shift."
                )

    elif isinstance(args, HuddleArgs):
        _require_schedule(evidence)
        if args.shift is None:
            raw_shift = selected_shift if selected_shift is not None else getattr(evidence.q, "shift", None)
            panel_shift = raw_shift if isinstance(raw_shift, int) and 1 <= raw_shift <= 56 else None
            if panel_shift is None:
                raise InvalidRead("Huddle requires a shift number or a selected panel shift.")
            args = args.model_copy(update={"shift": panel_shift})

    elif isinstance(args, LessonsArgs):
        actuals = evidence.erp.get("historical_actuals_2025", [])
        if args.actual_id:
            if not any(r["actual_id"] == args.actual_id for r in actuals):
                raise InvalidRead(f"Unknown historical actual ID: {args.actual_id!r}")

    return ValidatedToolCall(tool_name=tool_name, args=args, question=question, shift_hours=shift_hours)


def render_tool_reading(call: ValidatedToolCall) -> str:
    """Render a deterministic plain-English reading of a validated tool call."""
    name, args = call.tool_name, call.args
    if isinstance(args, DelayArgs):
        if args.unit == "shift" and call.shift_hours is None:
            raise EvidenceUnavailable("No issued shift length is recorded for this schedule.")
        step = call.shift_hours or 0
        hours = args.amount * {"hour": 1, "shift": step, "day": 24}[args.unit]
        target = args.activity or "the outage"
        return f"Start-delay trial: shift {target} later by {args.amount} {args.unit}(s) ({hours} h)."
    if isinstance(args, StaffingArgs):
        verb = "Add" if args.direction == "add" else "Lose"
        extra = f" on {args.rotation} rotation" if args.rotation else ""
        if args.crew_size and args.shifts:
            extra += f" ({args.crew_size} people per crew across {args.shifts} shifts)"
        return f"Staffing trial: {verb} {args.crews} {args.trade} crew(s){extra}."
    if isinstance(args, SupplierArgs):
        target = args.order_id or f"orders for {args.tag}"
        return f"Supplier slip trial: delay {target} by {args.amount} {args.unit}(s) from issued promise."
    if isinstance(args, RepriceArgs):
        if args.remove_ids:
            return f"Scope reprice trial: omit {', '.join(args.remove_ids)} without refilling."
        return f"Scope reprice trial: re-rank active scope at ${args.budget_usd:,} budget (mandatory scope protected)."
    if isinstance(args, OmissionsArgs):
        if args.remove_ids:
            return f"Omissions impact check for {', '.join(args.remove_ids)}."
        if args.budget_usd is not None:
            return f"Omissions impact check at ${args.budget_usd:,} budget."
        if args.option:
            return f"Omissions impact check for scope option {OPTIONS[args.option]}."
        return "Compare omitted discretionary scope for the active turnaround option."
    if isinstance(args, CompareArgs):
        if args.option:
            return f"Scope option summary for {OPTIONS[args.option]}."
        return "Compare all board turnaround scope options."
    if isinstance(args, RosterArgs):
        parts = []
        if args.shift:
            parts.append(f"shift {args.shift}")
        if args.trade:
            parts.append(args.trade)
        if args.rotation:
            parts.append(f"{args.rotation} rotation")
        if args.activity:
            parts.append(args.activity)
        if args.tag:
            parts.append(args.tag)
        scope = ", ".join(parts) or "current schedule"
        return f"Crew roster lookup for {scope}."
    if isinstance(args, TimingArgs):
        parts = [p for p in (args.activity, args.tag, args.trade, args.area) if p]
        if args.shift_start is not None:
            parts.append(f"shifts {args.shift_start}..{args.shift_end or args.shift_start}")
        return f"Schedule timing lookup for {', '.join(parts) or 'scheduled activities'}."
    if isinstance(args, PathArgs):
        if args.activity:
            noun = {
                "predecessors": "Predecessors",
                "successors": "Successors",
                "all": "Direct dependencies",
            }[args.direction]
            return f"{noun} lookup for {args.activity}."
        target = args.tag or "Unit 5A turnaround"
        return f"Critical path lookup for {target}."
    if isinstance(args, LessonsArgs):
        target = " / ".join(p for p in (args.actual_id, args.tag) if p) or "2025 historical actuals"
        return f"Historical lessons lookup for {target}."
    if isinstance(args, AssetArgs):
        return f"Equipment dossier lookup for {args.tag}."
    if isinstance(args, HuddleArgs):
        return f"Shift huddle brief for shift {args.shift}."
    return f"Run validated {name.replace('_', ' ')} brief on issued Unit 5A records."


def _run_staffing(e: Evidence, out: Result, args: StaffingArgs, question: str) -> None:
    schedule = _require_schedule(e)
    step = _issued_shift_hours(schedule)
    add = args.direction == "add"
    if not add and args.rotation in {"day", "night", "both"} and not (args.crew_size and args.shifts):
        if network.crew_loss(schedule, out, args.trade, args.crews, question, None, args.rotation):
            out.assumptions = {"trade": args.trade, "crews": args.crews, "add": False, "rotation": args.rotation}
            return
    if not (args.crew_size and args.shifts):
        out.assumptions = {"trade": args.trade, "crews": args.crews, "add": add, "rotation": args.rotation}
        out.warn(
            "I need crew size (people per crew) and affected shift count to compute event capacity hours. "
            "No delay can be inferred from crew count alone."
        )
        return
    e.has_scope()
    case = e.comparison["cases"][e.q.scenario]
    rec = case["crafts"].get(args.trade)
    if not rec:
        raise EvidenceUnavailable(f"No issued event capacity is recorded for trade {args.trade!r}.")
    if args.basis == "total people":
        expression = f"{args.crew_size} people across {args.crews} crews × {args.shifts} shifts"
    elif args.basis == "total shifts":
        expression = f"{args.crew_size} people per crew × {args.shifts} crew shifts across {args.crews} crews"
    else:
        expression = f"{args.crews} crews × {args.crew_size} people per crew × {args.shifts} shifts"
    hours = (args.crews if args.basis == "per crew" else 1) * args.crew_size * args.shifts * step
    capacity = rec["capacity"] + (hours if add else -hours)
    if capacity < 0:
        raise EvidenceUnavailable("The assumed loss exceeds all available hours for this trade.")
    gap = max(0, rec["hours"] - capacity)
    source = f"{trials._scope_source(e)} · {schedule['baseline_id']}"
    verb = "Adding" if add else "Losing"
    out.fact(
        f"{OPTIONS[e.q.scenario]} · {args.trade.replace('_', ' ')}. The gap changes from {rec['excess_hours']:,} "
        f"to {gap:,} hours. {verb} {expression} × "
        f"{step} h changes capacity by {hours:,} h.",
        source,
    )
    out.table(
        "Staffing test",
        ["Event hours", "Plan", "Trial"],
        [
            ["Required", f"{rec['hours']:,}", f"{rec['hours']:,}"],
            ["Available", f"{rec['capacity']:,}", f"{capacity:,}"],
            ["Shortfall", f"{rec['excess_hours']:,}", f"{gap:,}"],
        ],
        source,
        "The assumed hours change event capacity only. Scope and shift assignments stay fixed.",
    )
    mapping = next((c["daily_trade"] for c in e.comparison["basis"]["crafts"] if c["craft"] == args.trade), None)
    if mapping:
        tasks = [a for a in schedule["activities"] if a["primary_craft"] == mapping]
        critical = [a["activity_id"] for a in tasks if a["is_critical"]]
        if tasks:
            out.fact(
                f"Check {len(tasks)} scheduled activities for this primary trade. "
                + ("Critical activities include " + ", ".join(critical) + "." if critical else "None is marked critical."),
                source,
            )
    out.assumptions = {
        "trade": args.trade, "crews": args.crews, "size": args.crew_size,
        "shifts": args.shifts, "add": add, "basis": args.basis,
    }
    out.warn("The assumed crew mix changes event capacity. It gives no specific activity delay or lost margin.")


def _run_supplier(e: Evidence, out: Result, args: SupplierArgs) -> None:
    days = args.amount * (7 if args.unit == "week" else 1)
    orders = e.dataset("orders").rows
    matched = [
        o for o in orders
        if (args.order_id and o["id"] == args.order_id) or (not args.order_id and o["tag"] == args.tag)
    ]
    if not matched:
        raise EvidenceUnavailable("No issued purchase order matched that selection.")
    source = e.dataset("orders").source
    table_rows = []
    rec_ids = []
    for o in matched:
        old_slack = o.get("slack_days")
        promise_str = str(o.get("promise") or "")
        new_promise = promise_str
        if promise_str:
            try:
                dt = datetime.fromisoformat(promise_str[:10]) + timedelta(days=days)
                new_promise = dt.strftime("%Y-%m-%d")
            except ValueError:
                pass
        if isinstance(old_slack, (int, float)) and not isinstance(old_slack, bool):
            new_slack: int | float | None = old_slack - days
            if new_slack < 0:
                status_note = "Late past outage start"
            elif new_slack == 0:
                status_note = "On outage start (zero slack)"
            else:
                status_note = "Ahead of outage start"
            slack_str = f"{int(new_slack):+d} d"
        else:
            new_slack = None
            status_note = "Unknown (no issued slack)"
            slack_str = "n/a"
        out.fact(
            f"{o['id']} ({o['tag']} · {o['item']}). Shifting promise from {promise_str} by {days} days moves arrival "
            f"to {new_promise} (trial slack {slack_str}; {status_note}).",
            source,
        )
        table_rows.append([o["id"], o["tag"], promise_str, new_promise, slack_str, status_note])
        rec_ids.append(o["id"])
    out.table(
        "Supplier slip trial",
        ["Order", "Equipment", "Issued promise", "Trial promise", "Trial slack", "Feasibility"],
        table_rows,
        source,
        f"Assumed +{days} day slip from issued supplier promise.",
        rec_ids,
    )
    out.assumptions = {"order_id": matched[0]["id"], "tag": matched[0]["tag"]}
    out.warn("Materials must confirm physical receipt and staging. A late step does not prove a later restart.")


def _run_compare(e: Evidence, out: Result, args: CompareArgs) -> None:
    e.has_scope()
    doc = e.comparison
    source = trials._scope_source(e)
    if args.option:
        key = args.option
        case = doc["cases"][key]
        out.assumptions = {"scope_option": key}
        out.fact(trials.budget_statement(key, doc), source)
        for repair in doc["repairs"]:
            if repair["repair_id"] in case["outside_repairs"]:
                out.fact(
                    f"This option omits {repair['request_id']}, the job that closes open repair "
                    f"{repair['repair_id']}.",
                    repair["repair_id"],
                    document=repair["source_document"],
                    pages=[repair["page"]],
                )
        out.table(
            "Scope estimate",
            ["Option", "Hours", "Estimate", "Budget", "Trades over", "Repairs omitted"],
            [[
                OPTIONS[key], f"{case['hours']:,}", trials._price(case["cost_usd"]),
                trials._price(doc["budget_usd"]), str(case["over_capacity_count"]),
                ", ".join(case["outside_repairs"]) or "None",
            ]],
            source,
            "Includes shared setups once. A budget margin does not establish available crews.",
            case["included_ids"],
        )
        trials._scope_warning(e, out)
        return
    rows = []
    for key, case in doc["cases"].items():
        rows.append([
            OPTIONS[key], f"{case['hours']:,}", trials._price(case["cost_usd"]),
            f"{case['over_capacity_count']}", ", ".join(case["outside_repairs"]) or "None",
        ])
    out.table(
        "Scope options",
        ["Option", "Hours", "Estimate", "Trades over", "Repairs omitted"],
        rows,
        source,
        f"Each option starts from the same list. Shared setups count once. Budget {trials._price(doc['budget_usd'])}.",
        doc["selected_ids"],
    )
    held, filled = doc["cases"]["hold"], doc["cases"]["refill"]
    out.fact(
        f"Refilling after {len(doc['selected_ids'])} cuts adds {len(filled['added_ids'])} jobs. "
        f"Compared with leaving space open, the change is {filled['hours'] - held['hours']:+,} hours "
        f"and {filled['cost_usd'] - held['cost_usd']:+,} USD.",
        source,
    )
    viable = [
        OPTIONS[k] for k, c in doc["cases"].items()
        if not c["outside_repairs"] and c["within_budget"] and not c["over_capacity_count"]
    ]
    if not viable:
        out.fact("No listed option fits every trade limit, stays within budget and includes every open repair job.", source)
    else:
        out.fact(f"Options with all repair jobs within budget and trade limits include {', '.join(viable)}.", source)
    trials._scope_warning(e, out)
    out.follow = ["Which trades exceed capacity?", "Which repairs are still open?"]


def _run_path(e: Evidence, out: Result, args: PathArgs) -> None:
    schedule = _require_schedule(e)
    net, ref = network._issue(schedule)
    step = _issued_shift_hours(schedule)
    plan = solve(net, schedule)
    if args.activity:
        key = args.activity
        task = next(a for a in schedule["activities"] if a["activity_id"] == key)
        slot = plan[key]
        out.assumptions = {"activity": key}
        out.fact(
            f"{key} · {task['name']}. Shifts {network._span(slot)}. Calculated float is "
            f"{slot.float_shifts * step} h. The scheduler lists {task['total_float_hours']} h.",
            ref,
        )
        if args.direction == "predecessors":
            links = [r for r in net["links"] if r["successor"] == key]
            label = "Predecessors"
        elif args.direction == "successors":
            links = [r for r in net["links"] if r["predecessor"] == key]
            label = "Successors"
        else:
            links = [r for r in net["links"] if r["successor"] == key or r["predecessor"] == key]
            label = "Direct dependencies"
        rows = [[l["predecessor"], l["successor"], l["kind"], str(l["lag"]), l["reason"]] for l in links]
        if rows:
            out.table(
                label,
                ["Before", "After", "Link", "Lag", "Reason"],
                rows,
                ref,
                "FS waits for finish. SS counts from start. Lag is in elapsed shifts.",
                [key],
            )
        else:
            out.fact(f"No matching {label.lower()} for {key}.", ref)
        out.follow = [f"What if {key} slips by 2 shifts?", f"Which crews cover {key}?"]
        if any(h["activity_id"] == key for h in net["source_holds"]):
            out.fact(
                "Operations hold. Three blind installations start before the sweep finishes. "
                "The dates reproduce the issued schedule only.",
                ref,
            )
    else:
        selected = schedule["activities"]
        if args.tag:
            selected = [a for a in selected if args.tag in a["equipment_tags"]]
        else:
            selected = [a for a in selected if plan[a["activity_id"]].float_shifts == 0]
        rows = []
        for a in selected:
            slot = plan[a["activity_id"]]
            rows.append([
                a["activity_id"], network._span(slot), ", ".join(slot.drivers) or "Start",
                str(slot.float_shifts * step), str(a["total_float_hours"]),
            ])
        out.fact(
            f"{len(rows)} matching activities. Handback is planned for the end of shift "
            f"{plan[net['handback_activity']].last}. An activity with zero calculated float can move that date.",
            ref,
        )
        if rows:
            out.table(
                "Route to handback",
                ["Activity", "Shifts", "Driving task", "Float (h)", "Listed (h)"],
                rows,
                ref,
                "Calculated float measures how late work can start before handback moves.",
                [r[0] for r in rows],
            )
        out.fact(
            "Operations hold. Three blind installations start before the sweep finishes. "
            "The dates reproduce the issued schedule only.",
            ref,
        )
        out.follow = ["What if ACT-5A-100 slips by 2 shifts?", "What if we lose two scaffolding crews?"]
    out.warn(network.LIMIT)


def _run_lessons(e: Evidence, out: Result, args: LessonsArgs) -> None:
    rows = e.erp["historical_actuals_2025"]
    choices = [
        r for r in rows
        if (not args.tag or r["equipment_tag"] == args.tag)
        and (not args.actual_id or r["actual_id"] == args.actual_id)
    ]
    if len(choices) != 1:
        raise EvidenceUnavailable("Select a single tag with a dated opening or give the prior actual ID.")
    row = choices[0]
    delta = row["actual_hours"] - row["planned_hours"]
    out.fact(
        f"{row['equipment_tag']} used {row['actual_hours']:,.0f} labor hours against {row['planned_hours']:,.0f} planned "
        f"({delta:+,.0f} h). Recorded cause · {row['variance_cause'].replace('_', ' ')}.",
        row["actual_id"],
    )
    order = next(
        (
            r for r in e.erp["review_records"]
            if r["kind"] == "work_order"
            and r["equipment_tag"] == row["equipment_tag"]
            and r["finding"]["actual_id"] == row["actual_id"]
        ),
        None,
    )
    if order:
        finding = order["finding"]
        out.fact(f"{finding['step_id']} · {finding['change']}", order["record_id"])
        if not finding.get("comparable_outcome_id"):
            out.warn("No comparable outcome has been issued for the change.")
    out.assumptions = {"tag": row["equipment_tag"], "actual_id": row["actual_id"]}
    out.warn(HISTORY_NOTE)


def _run_roster(e: Evidence, out: Result, args: RosterArgs) -> None:
    ds = e.dataset("coverage")
    rows = list(ds.rows)
    if args.shift is not None:
        rows = [r for r in rows if r["shift"] == args.shift]
    if args.trade:
        rows = [r for r in rows if r["trade"] == args.trade]
    if args.rotation:
        rows = [r for r in rows if r["rotation"] == args.rotation]
    if args.activity:
        rows = [r for r in rows if r["activity"] == args.activity]
    if args.tag:
        rows = [r for r in rows if args.tag in (r["tag"] if isinstance(r["tag"], list) else [r["tag"]])]
    if not rows:
        out.fact("No matching crew assignments in the issued roster.", ds.source)
        out.table("Shift roster", ["Crew", "Trade", "Activity", "Shift", "Rotation", "People"], [], ds.source, "0 matching assignments", [])
        out.warn(ds.limit)
        return
    total_people = sum(int(r["people"]) for r in rows)
    distinct_shifts = {r["shift"] for r in rows}
    table_rows = [
        [r["crew"], r["trade"], r["activity"], str(r["shift"]), r["rotation"], str(r["people"])]
        for r in rows[:30]
    ]
    if len(distinct_shifts) > 1:
        summary_text = (
            f"{len(rows)} crew assignments totaling {total_people:,} person-shifts "
            f"across {len(distinct_shifts)} shifts."
        )
    else:
        summary_text = f"{len(rows)} crew assignments totaling {total_people:,} assigned people."
    basis_note = (
        f"{len(rows)} matching crew assignments (showing 30 of {len(rows)} rows)"
        if len(rows) > 30
        else f"{len(rows)} matching crew assignments"
    )
    out.fact(summary_text, ds.source)
    out.table(
        "Shift roster",
        ["Crew", "Trade", "Activity", "Shift", "Rotation", "People"],
        table_rows,
        ds.source,
        basis_note,
        [r["id"] for r in rows],
    )
    out.warn(ds.limit)


def _run_timing(e: Evidence, out: Result, args: TimingArgs) -> None:
    ds = e.dataset("activities")
    rows = list(ds.rows)
    if args.activity:
        rows = [r for r in rows if r["activity"] == args.activity]
    if args.tag:
        rows = [r for r in rows if args.tag in (r["tag"] if isinstance(r["tag"], list) else [r["tag"]])]
    if args.trade:
        rows = [r for r in rows if r["trade"] == args.trade]
    if args.area:
        rows = [r for r in rows if r["area"] == args.area]
    if args.shift_start is not None:
        lo = args.shift_start
        hi = args.shift_end if args.shift_end is not None else lo
        wanted = set(range(lo, hi + 1))
        rows = [r for r in rows if wanted & set(r["shift"])]
    if not rows:
        out.fact("No matching scheduled activities for that timing filter.", ds.source)
        out.table("Activity timing", ["Activity", "Trade", "Area", "Start", "Finish", "Float (h)", "Critical"], [], ds.source, "0 matching activities", [])
        out.warn("Planned schedule only. It does not confirm field progress or approval.")
        return
    for r in rows[:5]:
        shifts_str = ", ".join(str(s) for s in r["shift"])
        out.fact(
            f"{r['activity']} ({r['trade']} · {r['area']}) starts on shift {r['start']}, finishes on shift {r['finish']}, "
            f"float {r['float_hours']} h ({'critical' if r['critical'] else 'noncritical'}), working shifts {shifts_str}.",
            ds.source,
        )
    table_rows = [
        [
            r["activity"],
            r["trade"],
            r["area"],
            str(r["start"]),
            str(r["finish"]),
            ", ".join(str(s) for s in r["shift"]),
            str(r["float_hours"]),
            "yes" if r["critical"] else "no",
        ]
        for r in rows[:30]
    ]
    basis_note = (
        f"{len(rows)} matching scheduled activities (showing 30 of {len(rows)} rows)"
        if len(rows) > 30
        else f"{len(rows)} matching scheduled activities"
    )
    out.table(
        "Activity timing",
        ["Activity", "Trade", "Area", "Start", "Finish", "Working shifts", "Float (h)", "Critical"],
        table_rows,
        ds.source,
        basis_note,
        [r["id"] for r in rows],
    )
    if len(rows) == 1:
        out.assumptions = {"activity": rows[0]["activity"]}
    out.warn("Planned schedule only. It does not confirm field progress or approval.")


def execute_typed_tool(
    e: Evidence,
    out: Result,
    call: ValidatedToolCall,
    *,
    last: Context,
) -> str:
    """Execute a validated typed tool call directly against the calculation engines and return its reading."""
    if (
        call.question != e.q.question
        and simple.resolve_relative_shift(e.q.model_copy(update={"question": call.question})).question != e.q.question
    ):
        raise InvalidRead("Validated tool call question does not match the active evidence request.")
    expected_cls = TYPED_TOOLS.get(call.tool_name)
    if expected_cls is None or not isinstance(call.args, expected_cls):
        raise InvalidRead(f"Tool call arguments do not match tool {call.tool_name!r}.")
    name, args = call.tool_name, call.args
    if isinstance(args, DelayArgs):
        schedule = _require_schedule(e)
        step = _issued_shift_hours(schedule)
        hours = args.amount * {"hour": 1, "shift": step, "day": 24}[args.unit]
        if args.activity:
            network.delay_activity(schedule, out, args.activity, hours, call.question)
        else:
            network.exposure(out, schedule, hours, "the change")
    elif isinstance(args, StaffingArgs):
        _run_staffing(e, out, args, call.question)
    elif isinstance(args, SupplierArgs):
        _run_supplier(e, out, args)
    elif isinstance(args, RepriceArgs):
        budget = args.budget_usd if args.budget_usd is not None else e.comparison["budget_usd"]
        trials.reprice(e, out, trial=trials.ScopeTrial(budget, tuple(args.remove_ids)))
    elif isinstance(args, OmissionsArgs):
        if args.remove_ids or args.budget_usd is not None:
            budget = args.budget_usd if args.budget_usd is not None else e.comparison["budget_usd"]
            trials.reprice(e, out, trial=trials.ScopeTrial(budget, tuple(args.remove_ids)), report=trials._cuts)
        else:
            e.has_scope()
            key = args.option or e.q.scenario
            case = e.comparison["cases"][key]
            out.assumptions = {"scope_option": key}
            trials._cuts(e, out, OPTIONS[key], case["outside_repairs"], case["removed_ids"])
    elif isinstance(args, CompareArgs):
        _run_compare(e, out, args)
    elif isinstance(args, PathArgs):
        _run_path(e, out, args)
    elif isinstance(args, RosterArgs):
        _run_roster(e, out, args)
    elif isinstance(args, TimingArgs):
        _run_timing(e, out, args)
    elif isinstance(args, AssetArgs):
        briefs.asset(e, out, args.tag)
    elif isinstance(args, HuddleArgs):
        briefs.huddle(e, out, args.shift if args.shift is not None else e.q.shift)
    elif isinstance(args, LessonsArgs):
        _run_lessons(e, out, args)
    else:
        {
            "decisions": briefs.decisions,
            "resources": network.resources,
            "safety_review": briefs.handback,
            "freeze": briefs.freeze,
            "discovery": briefs.discovery,
        }[name](e, out)
    return render_tool_reading(call)


def tool_schema_prompt() -> str:
    """Compact static reference of typed scenario/schedule tools for the live planner prompt."""
    return "\n".join([
        "Unit 5A Typed Scenario and Schedule Tools (route='tool'):",
        "- delay: {activity?: '<activity_id>' (omit for whole outage), amount: int 1..672, unit: 'hour'|'shift'|'day'}. Start-delay trial only (D23).",
        "- staffing: {trade, direction: 'add'|'lose', crews: int, crew_size?: int, shifts?: int, rotation?: 'day'|'night'|'both', basis?: 'per crew'|'total people'|'total shifts'}. For rotation crew loss ('lose 1 crew on night/day shifts'), set rotation and omit BOTH crew_size and shifts; for event-capacity trials, provide BOTH crew_size and shifts.",
        "- supplier: {order_id?: '<order_id>', tag?: '<equipment_tag>', amount: int, unit: 'day'|'week'}. Slip from issued supplier promise.",
        "- reprice: {budget_usd?: int} OR {remove_ids: ['<request_id>']}. Never both together; mandatory work stays protected.",
        "- omissions: {option?: 'original'|'hold'|'refill'|'protect'|'mandatory'} OR {budget_usd?: int} OR {remove_ids?: ['<request_id>']}. Check omitted discretionary scope and repair impact.",
        "- compare: {option?: 'original'|'hold'|'refill'|'protect'|'mandatory'}. Compare all board scope options or summarize one option.",
        "- path: {activity?: '<activity_id>', tag?: '<equipment_tag>', direction?: 'all'|'predecessors'|'successors'}. Critical path and direct links.",
        "- roster: {shift?: 1..56, trade?: boilermaker|inspector|millwright|operator|pipefitter|scaffolder|welder, rotation?: 'day'|'night', activity?, tag?}. Shift crew roster.",
        "- timing: {activity?, tag?, trade?: boilermaker|inspector|millwright|operator|pipefitter|scaffolder|welder, area?, shift_start?: 1..56, shift_end?: 1..56}. Activity timing, exact working shifts, and float.",
        "- asset: {tag} | huddle: {shift?} (omit shift when selected_shift is true) | lessons: {tag?, actual_id?} | decisions: {} | resources: {} | safety_review: {} | freeze: {} | discovery: {}.",
    ])
