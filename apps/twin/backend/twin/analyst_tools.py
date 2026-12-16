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
from twin.planning_subject import OPTIONS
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
    # Server-side prior entity binding and input hygiene before schema validation.
    if tool_name == "supplier":
        q_tokens = {tok.strip(".,?!:;()[]\"'") for tok in question.upper().split()}
        if isinstance(cleaned_raw.get("order_id"), str):
            oid = cleaned_raw["order_id"].strip().upper()
            cleaned_raw["order_id"] = oid
            if oid.startswith("PO-") and not oid.startswith("PO-REF-A-") and oid in q_tokens:
                raise EvidenceUnavailable(f"Unknown purchase order ID: {oid!r}")
        if isinstance(cleaned_raw.get("tag"), str):
            t_up = cleaned_raw["tag"].strip().upper()
            cleaned_raw["tag"] = t_up
            if t_up.startswith("PO-") and not t_up.startswith("PO-REF-A-") and t_up in q_tokens:
                raise EvidenceUnavailable(f"Unknown purchase order ID: {t_up!r}")
    raw_use_prior = cleaned_raw.pop("use_prior", False)
    if not isinstance(raw_use_prior, bool):
        raise InvalidRead("use_prior must be a boolean (true or false).")
    use_prior = raw_use_prior is True
    if last:
        prior_po = last.assumptions.get("order_id") if isinstance(last.assumptions, dict) else None
        prior_tag = (
            last.focus.partition("=")[2]
            if last.focus.startswith("tag=")
            else (last.assumptions.get("tag") if isinstance(last.assumptions, dict) else None)
        )
        if tool_name == "supplier" and not cleaned_raw.get("order_id") and not cleaned_raw.get("tag"):
            if prior_po:
                cleaned_raw["order_id"] = prior_po
            elif prior_tag:
                cleaned_raw["tag"] = prior_tag
        elif tool_name == "asset" and not cleaned_raw.get("tag") and prior_tag:
            cleaned_raw["tag"] = prior_tag
        elif tool_name == "path" and use_prior and not cleaned_raw.get("activity") and not cleaned_raw.get("tag"):
            if prior_act := last.activity():
                cleaned_raw["activity"] = prior_act
            elif prior_tag and cleaned_raw.get("direction") not in {"predecessors", "successors"}:
                cleaned_raw["tag"] = prior_tag
    args = model_cls.model_validate(cleaned_raw)

    # Choose guard source after parsing args so event-capacity staffing uses "work" instead of "coverage".
    guard_source = _TOOL_GUARD_SOURCE.get(tool_name)
    if isinstance(args, StaffingArgs):
        guard_source = "work" if (args.crew_size and args.shifts) else "coverage"
    if refusal := domain_impossibility_guard(question, source=guard_source, allow_or_clarify=allow_or_clarify):
        raise HardGuardError(refusal)

    # Server-side equipment existence check so unknown tags (e.g. X-9999) fail with a clear message.
    valid_tags = {row["tag"] for row in evidence.dataset("equipment").rows if row.get("tag")}
    if hasattr(args, "tag") and getattr(args, "tag"):
        t = getattr(args, "tag")
        if t not in valid_tags:
            raise InvalidRead(f"Unknown equipment tag: {t!r}")

    # Server-side prior-activity binding for deictic delay follow-ups (zero row data sent to model).
    if (
        isinstance(args, DelayArgs)
        and args.activity is None
        and not re.search(r"\bACT-5A-\d+\b", question, re.I)
        and not re.search(r"\b(?:outage|turnaround|shutdown|tar)\b", question, re.I)
    ):
        if last and (prior_act := last.activity()):
            args = args.model_copy(update={"activity": prior_act})

    shift_hours: int | None = None

    if isinstance(args, DelayArgs):
        # D23: delay trials apply strictly to explicit start delays, never finish, handback, or return-to-service targets.
        norm_q = trials.normalized(question)
        if (
            trials.changes_finish(norm_q)
            or re.search(
                r"\b(?:return\s+to\s+service|hand(?:ed|ing)?[\s-]*(?:back|over)|overrun\w*|earlier|ahead|shorten\w*|accelerat\w*)\b",
                norm_q,
                re.I,
            )
        ) and not trials.assumed_start_delay(question):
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
        if (
            isinstance(args, OmissionsArgs)
            and args.option is None
            and not args.remove_ids
            and args.budget_usd is None
            and last
            and (prior_opt := last.assumptions.get("scope_option"))
        ):
            args = args.model_copy(update={"option": prior_opt})
        if args.remove_ids:
            active_ids = {i["request_id"] for i in evidence.active}
            unknown = [wid for wid in args.remove_ids if wid not in active_ids]
            if unknown:
                raise InvalidRead(f"Unknown work request ID(s): {', '.join(unknown)}")

    elif isinstance(args, CompareArgs):
        if args.option is None and re.search(r"\b(?:that|this)\s+(?:scope\s+)?option\b", question, re.I):
            if last and (prior_opt := last.assumptions.get("scope_option")):
                args = args.model_copy(update={"option": prior_opt})
            else:
                raise InvalidRead("Name the scope option or restate the trial budget.")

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
        # Server-side prior-turn shift/activity/tag binding for roster/timing follow-ups when
        # the model sets use_prior=true and omits the inherited field.
        bound_prior_shift = False
        if isinstance(args, RosterArgs) and use_prior and last:
            if args.shift is None:
                prior_sh = last.assumptions.get("shift")
                if not (isinstance(prior_sh, int) and not isinstance(prior_sh, bool) and 1 <= prior_sh <= 56):
                    prior_sh = None
                    if last.focus.startswith("shift=") and last.focus[6:].isdigit():
                        v = int(last.focus[6:])
                        prior_sh = v if 1 <= v <= 56 else None
                    elif last.plan:
                        for pr in last.plan.reads:
                            for wc in pr.where:
                                fk, sep, fv = wc.partition("=")
                                if sep and fk.strip().lower() == "shift" and fv.strip().isdigit():
                                    v = int(fv.strip())
                                    if 1 <= v <= 56:
                                        prior_sh = v
                                        break
                            if prior_sh is not None:
                                break
                if prior_sh is not None:
                    args = args.model_copy(update={"shift": prior_sh})
                    bound_prior_shift = True
            if args.trade is None and (prior_tr := last.assumptions.get("trade")) in _SCHEDULE_TRADE_SET:
                args = args.model_copy(update={"trade": prior_tr})
        if (
            isinstance(args, (RosterArgs, TimingArgs))
            and use_prior
            and not bound_prior_shift
            and args.activity is None
            and args.tag is None
            and last
        ):
            if prior_act := last.activity():
                args = args.model_copy(update={"activity": prior_act})
            elif last.focus.startswith("tag="):
                args = args.model_copy(update={"tag": last.focus.partition("=")[2]})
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
        "- delay: {activity?: '<activity_id>' (omit for whole outage or on a follow-up after an activity turn; server binds prior activity automatically), amount: int 1..672, unit: 'hour'|'shift'|'day'}. Start-delay trial only (D23).",
        "- staffing: {trade, direction: 'add'|'lose', crews: int, crew_size?: int, shifts?: int, rotation?: 'day'|'night'|'both', basis?: 'per crew'|'total people'|'total shifts'}. Event-capacity trades (provide BOTH crew_size and shifts): boilermaker|catalyst_specialist|crane_rigging|inspector_nde|instrument_tech|millwright|pipefitter|scaffolder. Rotation crew-loss trades (set rotation, omit crew_size and shifts): boilermaker|inspector|millwright|operator|pipefitter|scaffolder|welder.",
        "- supplier: {order_id?: '<order_id>', tag?: '<equipment_tag>', amount: int, unit: 'day'|'week'}. Slip from issued supplier promise. On a follow-up after an order or equipment turn, OMIT both order_id and tag (pass ONLY amount and unit; server binds prior order/tag automatically) — NEVER pass placeholder text or equipment tags in order_id.",
        "- reprice: {budget_usd?: int} OR {remove_ids: ['<request_id>']}. Never both together; ALWAYS call 'reprice' for budget-cap repricing or removing specific WR IDs (even if the budget cap is below the mandatory floor or a named WR is mandatory — NEVER return unsupported; the tool computes the mandatory floor and protects mandatory work).",
        "- omissions: {option?: 'original'|'hold'|'refill'|'protect'|'mandatory'} OR {budget_usd?: int} OR {remove_ids?: ['<request_id>']}. Use 'omissions' ONLY when specifically asking which jobs get omitted/cut/dropped or which repairs lose coverage under a named option or budget cap (use 'reprice' for cost/headroom/scope-count trials or removing specific WR IDs).",
        "- compare: {option?: 'original'|'hold'|'refill'|'protect'|'mandatory'}. Compare all board scope options or summarize one option.",
        "- path: {activity?: '<activity_id>', tag?: '<equipment_tag>', direction?: 'all'|'predecessors'|'successors', use_prior?: bool}. Critical path and direct links (set use_prior: true ONLY when referring back to the prior turn's activity/tag, never for standalone critical-path queries).",
        "- roster: {shift?: 1..56, trade?: boilermaker|inspector|millwright|operator|pipefitter|scaffolder|welder, rotation?: 'day'|'night', activity?, tag?, use_prior?: bool}. Shift crew roster (set use_prior: true ONLY when referring back to the prior turn's shift/activity/tag; omit shift to inherit the prior turn's shift automatically).",
        "- timing: {activity?, tag?, trade?: boilermaker|inspector|millwright|operator|pipefitter|scaffolder|welder, area?, shift_start?: 1..56, shift_end?: 1..56, use_prior?: bool}. Activity timing, exact working shifts, and float (set use_prior: true ONLY when referring back to the prior turn's activity/tag).",
        "- asset: {tag} | huddle: {shift?} (omit shift when selected_shift is true) | lessons: {tag?, actual_id?} | decisions: {} | resources: {} | safety_review: {} | freeze: {} | discovery: {} (ONLY for the turnaround-wide illustrative discovery allowance brief; for equipment discovery probabilities, status, or excursion_hours ALWAYS use route='table' on 'risk').",
    ])
