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
from twin.analyst_guards import HardGuardError, domain_impossibility_guard
from twin.analyst_plan import Context
from twin.analyst_query import InvalidRead, Result
from twin.analyst_sources import Evidence
from twin.observable import EvidenceUnavailable
from twin.planning_subject import OPTIONS

_ALL_TRADES = Literal[
    "boilermaker", "catalyst_specialist", "crane_rigging", "inspector_nde",
    "instrument_tech", "millwright", "pipefitter", "scaffolder",
    "welder", "inspector", "operator",
]
_AREA_PATTERN = r"^510-[A-G]$"
_TAG_PATTERN = r"^[A-Z]{1,2}-\d{4}[A-Z]?$"
_ACT_PATTERN = r"^ACT-5A-\d+$"
_WR_PATTERN = r"^WR-5A-\d+$"
_PO_PATTERN = r"^PO-REF-A-\d+-\d+$"


class DelayArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    activity: str | None = Field(default=None, pattern=_ACT_PATTERN)
    amount: int = Field(ge=1, le=672)
    unit: Literal["hour", "shift", "day"] = "shift"


class StaffingArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    trade: _ALL_TRADES
    direction: Literal["add", "lose"]
    crews: int = Field(ge=1, le=200)
    crew_size: int | None = Field(default=None, ge=1, le=200)
    shifts: int | None = Field(default=None, ge=1, le=56)
    rotation: Literal["", "day", "night", "both"] = ""
    basis: Literal["per crew", "total people", "total shifts"] = "per crew"


class SupplierArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    order_id: str | None = Field(default=None, pattern=_PO_PATTERN)
    tag: str | None = Field(default=None, pattern=_TAG_PATTERN)
    amount: int = Field(ge=1, le=365)
    unit: Literal["day", "week"] = "day"
    basis: Literal["promise", "need"] = "promise"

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
        for wid in self.remove_ids:
            if not isinstance(wid, str) or not wid.startswith("WR-5A-") or not wid[6:].isdigit():
                raise ValueError(f"Invalid work request ID: {wid!r}")
        if self.budget_usd is not None and self.remove_ids:
            raise ValueError("Specify either budget_usd or remove_ids, not both")
        if self.budget_usd is None and not self.remove_ids:
            raise ValueError("reprice tool requires budget_usd or remove_ids")
        return self


class OmissionsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    budget_usd: int | None = Field(default=None, ge=1, le=500_000_000)
    remove_ids: list[str] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def _valid_ids(self) -> OmissionsArgs:
        for wid in self.remove_ids:
            if not isinstance(wid, str) or not wid.startswith("WR-5A-") or not wid[6:].isdigit():
                raise ValueError(f"Invalid work request ID: {wid!r}")
        if self.budget_usd is not None and self.remove_ids:
            raise ValueError("Specify either budget_usd or remove_ids, not both")
        return self


class CompareArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PathArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    activity: str | None = Field(default=None, pattern=_ACT_PATTERN)
    tag: str | None = Field(default=None, pattern=_TAG_PATTERN)


class RosterArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    shift: int | None = Field(default=None, ge=1, le=56)
    trade: _ALL_TRADES | None = None
    rotation: Literal["", "day", "night"] = ""
    activity: str | None = Field(default=None, pattern=_ACT_PATTERN)
    tag: str | None = Field(default=None, pattern=_TAG_PATTERN)


class TimingArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    activity: str | None = Field(default=None, pattern=_ACT_PATTERN)
    tag: str | None = Field(default=None, pattern=_TAG_PATTERN)
    trade: _ALL_TRADES | None = None
    area: str | None = Field(default=None, pattern=_AREA_PATTERN)
    shift_start: int | None = Field(default=None, ge=1, le=56)
    shift_end: int | None = Field(default=None, ge=1, le=56)


class AssetArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    tag: str = Field(pattern=_TAG_PATTERN)


class HuddleArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    shift: int = Field(ge=1, le=56)


class LessonsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    tag: str | None = Field(default=None, pattern=_TAG_PATTERN)
    actual_id: str | None = Field(default=None, pattern=r"^ACT-2025-\d+$")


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


def validate_tool_call(
    tool_name: str,
    raw_args: dict[str, Any] | None,
    *,
    question: str,
    evidence: Evidence,
    last: Context,
) -> ValidatedToolCall:
    """Validate a model-proposed tool name and typed arguments against issued Unit 5A evidence."""
    if not question or not question.strip():
        raise InvalidRead("A non-empty user question is required for tool validation.")
    if tool_name not in TYPED_TOOLS:
        raise InvalidRead(f"Unknown tool: {tool_name!r}")

    if refusal := domain_impossibility_guard(question, source=None, allow_or_clarify=True):
        if refusal.code != "disjunction":
            raise HardGuardError(refusal)

    model_cls = TYPED_TOOLS[tool_name]
    args = model_cls.model_validate(raw_args or {})

    # Server-side domain & entity existence validation
    valid_tags = {row["tag"] for row in evidence.dataset("equipment").rows if row.get("tag")}
    if hasattr(args, "tag") and getattr(args, "tag"):
        t = getattr(args, "tag")
        if t not in valid_tags:
            raise InvalidRead(f"Unknown equipment tag: {t!r}")

    if isinstance(args, DelayArgs):
        # D23: delay trials apply strictly to explicit start delays, never finish/return-to-service targets.
        finish_premise = (
            trials.changes_finish(question)
            or bool(re.search(
                r"\b(?:late to (?:finish|complete|return to service|hand ?back)|"
                r"return to service\b.*\blate|finish(?:es)?\b.*\blate)\b",
                question,
                re.I,
            ))
        )
        if finish_premise:
            raise InvalidRead("D23 limits delay trials to explicit start delays, not finish or return-to-service dates.")
        schedule = evidence.schedule
        if not schedule.get("schedule_available"):
            raise EvidenceUnavailable("No schedule is available at this date and access.")
        if args.activity:
            valid_acts = {a["activity_id"] for a in schedule["activities"]}
            if args.activity not in valid_acts:
                raise InvalidRead(f"Unknown activity ID: {args.activity!r}")
        step = schedule.get("shift_hours") or 12
        hours = args.amount * {"hour": 1, "shift": step, "day": 24}[args.unit]
        if hours > 672:
            raise InvalidRead("Delay trial cannot exceed 28 days (672 hours).")

    elif isinstance(args, SupplierArgs):
        orders = evidence.dataset("orders").rows
        if args.order_id:
            if not any(o["id"] == args.order_id for o in orders):
                raise InvalidRead(f"Unknown purchase order ID: {args.order_id!r}")
        elif args.tag:
            if not any(o["tag"] == args.tag for o in orders):
                raise InvalidRead(f"No issued purchase order found for equipment {args.tag!r}")

    elif isinstance(args, (RepriceArgs, OmissionsArgs)):
        if args.remove_ids:
            active_ids = {i["request_id"] for i in evidence.active}
            unknown = [wid for wid in args.remove_ids if wid not in active_ids]
            if unknown:
                raise InvalidRead(f"Unknown work request ID(s): {', '.join(unknown)}")

    elif isinstance(args, (PathArgs, RosterArgs, TimingArgs)):
        if getattr(args, "activity", None):
            valid_acts = {a["activity_id"] for a in evidence.schedule.get("activities", [])}
            if args.activity not in valid_acts:
                raise InvalidRead(f"Unknown activity ID: {args.activity!r}")

    return ValidatedToolCall(tool_name=tool_name, args=args, question=question)


def render_tool_reading(call: ValidatedToolCall) -> str:
    """Render a deterministic plain-English reading of a validated tool call."""
    name, args = call.tool_name, call.args
    if isinstance(args, DelayArgs):
        step = 12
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
        return f"Supplier slip trial: delay {target} by {args.amount} {args.unit}(s) from {args.basis}."
    if isinstance(args, RepriceArgs):
        if args.remove_ids:
            return f"Scope reprice trial: omit {', '.join(args.remove_ids)} without refilling."
        return f"Scope reprice trial: re-rank active scope at ${args.budget_usd:,} budget (mandatory scope protected)."
    if isinstance(args, OmissionsArgs):
        if args.remove_ids:
            return f"Omissions impact check for {', '.join(args.remove_ids)}."
        return "Compare omitted discretionary scope across turnaround options."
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
        scope = ", ".join(parts) or "current schedule"
        return f"Crew roster lookup for {scope}."
    if isinstance(args, TimingArgs):
        parts = [p for p in (args.activity, args.tag, args.trade, args.area) if p]
        if args.shift_start is not None:
            parts.append(f"shifts {args.shift_start}..{args.shift_end or args.shift_start}")
        return f"Schedule timing lookup for {', '.join(parts) or 'scheduled activities'}."
    if isinstance(args, PathArgs):
        target = args.activity or args.tag or "Unit 5A turnaround"
        return f"Critical path lookup for {target}."
    return f"Run validated {name.replace('_', ' ')} brief on issued Unit 5A records."


def _run_staffing(e: Evidence, out: Result, args: StaffingArgs, question: str) -> None:
    schedule = e.schedule
    if not schedule.get("schedule_available"):
        raise EvidenceUnavailable("No schedule is available at this date and access.")
    add = args.direction == "add"
    if not add and args.rotation in {"day", "night", "both"} and not (args.crew_size and args.shifts):
        if network.crew_loss(schedule, out, args.trade, args.crews, question, None, args.rotation):
            out.assumptions = {"trade": args.trade, "crews": args.crews, "add": False, "rotation": args.rotation}
            return
    if not (args.crew_size and args.shifts):
        # Default to event capacity notice if crew_size/shifts omitted on an addition or unrotated loss
        out.assumptions = {"trade": args.trade, "crews": args.crews, "add": add, "rotation": args.rotation}
        out.warn(
            "I need crew size (people per crew) and affected shift count to compute event capacity hours. "
            "No delay can be inferred from crew count alone."
        )
        return
    e.has_scope()
    case = e.comparison["cases"][e.q.scenario]
    rec = case["crafts"].get(args.trade)
    if not rec or not schedule.get("shift_hours"):
        raise EvidenceUnavailable(f"No issued event capacity is recorded for trade {args.trade!r}.")
    hours = (args.crews if args.basis == "per crew" else 1) * args.crew_size * args.shifts * schedule["shift_hours"]
    capacity = rec["capacity"] + (hours if add else -hours)
    if capacity < 0:
        raise EvidenceUnavailable("The assumed loss exceeds all available hours for this trade.")
    gap = max(0, rec["hours"] - capacity)
    source = f"{trials._scope_source(e)} · {schedule['baseline_id']}"
    verb = "Adding" if add else "Losing"
    out.fact(
        f"{OPTIONS[e.q.scenario]} · {args.trade.replace('_', ' ')}. The gap changes from {rec['excess_hours']:,} "
        f"to {gap:,} hours. {verb} {args.crews} crew(s) × {args.crew_size} people × {args.shifts} shifts × "
        f"{schedule['shift_hours']} h changes capacity by {hours:,} h.",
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
        new_slack = (old_slack - days) if isinstance(old_slack, (int, float)) else None
        status_note = "Late past outage start" if (new_slack is not None and new_slack < 0) else "Ahead of outage start"
        slack_str = f"{int(new_slack):+d} d" if new_slack is not None else "n/a"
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
    out.assumptions = {"order_id": matched[0]["id"], "tag": matched[0]["tag"], "basis": args.basis}
    out.warn("Materials must confirm physical receipt and staging. A late step does not prove a later restart.")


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
    table_rows = [
        [r["crew"], r["trade"], r["activity"], str(r["shift"]), r["rotation"], str(r["people"])]
        for r in rows[:30]
    ]
    out.fact(
        f"{len(rows)} crew assignments totaling {total_people:,} assigned people.",
        ds.source,
    )
    out.table(
        "Shift roster",
        ["Crew", "Trade", "Activity", "Shift", "Rotation", "People"],
        table_rows,
        ds.source,
        f"{len(rows)} matching crew assignments",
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
        out.warn(ds.limit)
        return
    for r in rows[:5]:
        out.fact(
            f"{r['activity']} ({r['trade']} · {r['area']}) starts on shift {r['start']}, finishes on shift {r['finish']}, "
            f"float {r['float_hours']} h ({'critical' if r['critical'] else 'noncritical'}).",
            ds.source,
        )
    table_rows = [
        [r["activity"], r["trade"], r["area"], str(r["start"]), str(r["finish"]), str(r["float_hours"]), "yes" if r["critical"] else "no"]
        for r in rows[:30]
    ]
    out.table(
        "Activity timing",
        ["Activity", "Trade", "Area", "Start", "Finish", "Float (h)", "Critical"],
        table_rows,
        ds.source,
        f"{len(rows)} matching scheduled activities",
        [r["id"] for r in rows],
    )
    if len(rows) == 1:
        out.assumptions = {"activity": rows[0]["activity"]}
    out.warn(ds.limit)


def execute_typed_tool(
    e: Evidence,
    out: Result,
    call: ValidatedToolCall,
    *,
    last: Context,
) -> str:
    """Execute a validated typed tool call directly against the calculation engines and return its reading."""
    name, args = call.tool_name, call.args
    if isinstance(args, DelayArgs):
        schedule = e.schedule
        step = schedule.get("shift_hours") or 12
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
            prior = last.assumptions if (last.plan and last.plan.reads[0].source in {"compare", "reprice", "omissions"}) else None
            trials.compare(e, out, prior, cuts=True)
    elif isinstance(args, CompareArgs):
        prior = last.assumptions if (last.plan and last.plan.reads[0].source in {"compare", "reprice", "omissions"}) else None
        trials.compare(e, out, prior, cuts=False)
    elif isinstance(args, PathArgs):
        prev = {"activity": args.activity} if args.activity else {}
        network.path(e, out, prev, args.tag)
    elif isinstance(args, RosterArgs):
        _run_roster(e, out, args)
    elif isinstance(args, TimingArgs):
        _run_timing(e, out, args)
    elif isinstance(args, AssetArgs):
        briefs.asset(e, out, args.tag)
    elif isinstance(args, HuddleArgs):
        briefs.huddle(e, out, args.shift)
    elif isinstance(args, LessonsArgs):
        briefs.lessons(e, out, args.tag)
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
        "- staffing: {trade, direction: 'add'|'lose', crews: int, crew_size?: int, shifts?: int, rotation?: 'day'|'night'|'both', basis?: 'per crew'|'total people'|'total shifts'}.",
        "- supplier: {order_id?: '<order_id>', tag?: '<equipment_tag>', amount: int, unit: 'day'|'week', basis?: 'promise'|'need'}.",
        "- reprice: {budget_usd?: int} OR {remove_ids: ['<request_id>']}. Never both together; mandatory work stays protected.",
        "- omissions: {budget_usd?: int} OR {remove_ids?: ['<request_id>']}. Check omitted discretionary scope and repair impact.",
        "- compare: {}. Compare board scope options.",
        "- path: {activity?: '<activity_id>', tag?: '<equipment_tag>'}. Critical path and predecessor/successor chain.",
        "- roster: {shift?: 1..56, trade?, rotation?: 'day'|'night', activity?, tag?}. Shift crew roster.",
        "- timing: {activity?, tag?, trade?, area?, shift_start?: 1..56, shift_end?: 1..56}. Activity start, finish, and float.",
        "- asset: {tag} | huddle: {shift} | lessons: {tag?, actual_id?} | decisions: {} | resources: {} | safety_review: {} | freeze: {} | discovery: {}.",
    ])
