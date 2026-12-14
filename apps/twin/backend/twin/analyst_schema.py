"""Typed table plans, closed schema enums, field classes, validators, and plain-language reading renderer (D25 PR 4)."""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from twin.analyst_guards import HardGuardError, domain_impossibility_guard
from twin.analyst_plan import Context
from twin.analyst_query import (
    ADDITIVE,
    MAX_CONDITIONS,
    InvalidRead,
    Plan,
    Read,
    Result,
    condition,
    name as display_name,
)
from twin.analyst_sources import FIELDS

# Closed categorical enums across all 21 FIELDS tables. Includes valid zero-match
# values (for example work.risk="Low", repairs.closed="yes", reviews.status="approved")
# so honest zero answers are distinguished from unknown domain terms.
_BOOL = frozenset({"yes", "no"})
_AREAS = frozenset({"510-A", "510-B", "510-C", "510-D", "510-E", "510-F", "510-G"})
_SCHED_TRADES = frozenset({"boilermaker", "inspector", "millwright", "operator", "pipefitter", "scaffolder", "welder"})
_LABOR_TRADES = frozenset({
    "boilermaker", "catalyst_specialist", "crane_rigging", "inspector_nde",
    "instrument_tech", "millwright", "pipefitter", "scaffolder",
})
_EQUIP_KINDS = frozenset({
    "air_cooler", "column", "compressor", "exchanger", "filter",
    "heater", "pump", "reactor", "turbine", "vessel",
})
_WORK_KINDS = frozenset({
    "AirCoolerClean", "BundlePull", "CapitalTieIn", "CatalystChangeout",
    "GeneralCleanup", "HeaterDecoke", "InstrumentWork", "PipingInspection",
    "PsvRecertification", "Retube", "RotatingOverhaul", "TrayInspection",
    "ValveOverhaul", "VesselInspection",
})
_SHEETS = frozenset({"510-PID-001", "510-PID-002", "510-PID-003", "510-PID-004", "510-PID-005"})
_FAILURES = frozenset({"COR", "ELP", "FOU", "NOF", "OHT", "PLU", "VIB"})
_ROTATIONS = frozenset({"day", "night"})

SCHEMA_ENUMS: dict[str, dict[str, frozenset[str]]] = {
    "work": {
        "area": _AREAS,
        "kind": _WORK_KINDS,
        "driver": frozenset({"capital", "inspection", "operations", "regulatory", "reliability"}),
        "group": frozenset({"fixed_equipment", "inspection", "instrumentation", "operations", "projects", "rotating"}),
        "match": frozenset({"accepted", "needs_review"}),
        "proposed": _BOOL,
        "risk": frozenset({"High", "Medium-High", "Medium", "Low"}),
        "mandatory": _BOOL,
        "downtime": _BOOL,
        "critical": _BOOL,
        "status": frozenset({"candidate"}),
        "has_repair": _BOOL,
        "open_repair": _BOOL,
        "closed_repair": _BOOL,
    },
    "activities": {
        "area": _AREAS,
        "trade": _SCHED_TRADES,
        "critical": _BOOL,
        "rotation": _ROTATIONS,
    },
    "labor": {
        "area": _AREAS,
        "trade": _LABOR_TRADES,
        "mandatory": _BOOL,
    },
    "trades": {
        "trade": _LABOR_TRADES,
    },
    "equipment": {
        "area": _AREAS,
        "kind": _EQUIP_KINDS,
        "sheet": _SHEETS,
    },
    "connections": {
        "direction": frozenset({"upstream", "downstream"}),
        "line": frozenset({"S1", "S2"}),
        "sheet": _SHEETS,
    },
    "setups": {
        "kind": frozenset({"access", "isolation", "scaffold"}),
        "area": _AREAS,
    },
    "repairs": {
        "closed": _BOOL,
    },
    "orders": {
        "status": frozenset({"On Hand", "In Transit", "At Risk", "Ordered"}),
        "kitting": frozenset({"Kitted", "Backordered", "Partial", "Substitution Pending"}),
        "long_lead": _BOOL,
        "late": _BOOL,
        "feasibility": frozenset({
            "feasible_on_hand", "feasible_in_transit",
            "critical_slip_past_tar_start", "pending_technical_substitution",
        }),
    },
    "history": {
        "kind": _EQUIP_KINDS,
        "bucket": frozenset({"Base", "Discovery", "Emergent"}),
        "failure": _FAILURES,
    },
    "signals": {
        "units": frozenset({"bar", "degC", "ppmw"}),
        "status": frozenset({"normal", "standard_exceedance", "critical_exceedance"}),
        "tier": frozenset({"informational", "standard", "critical"}),
    },
    "risk": {
        "kind": _EQUIP_KINDS,
        "failure": _FAILURES,
        "status": frozenset({"normal", "no_iow_stream", "standard_exceedance", "critical_exceedance"}),
    },
    "permits": {
        "area": _AREAS,
        "kind": frozenset({"confined_space", "heavy_lift", "hot_work", "loto_isolation", "radiography"}),
        "status": frozenset({"draft_planned", "issued"}),
        "issuer": frozenset({"Area Operations Authority", "Process Safety Lead"}),
    },
    "logistics": {
        "area": _AREAS,
        "kind": frozenset({"crane", "laydown", "radiography_exclusion", "scaffold"}),
        "hazard": frozenset({"congestion", "heavy_lift", "radiography", "work_at_height"}),
    },
    "conflicts": {
        "area": _AREAS,
        "severity": frozenset({"critical", "high", "medium", "low"}),
    },
    "reviews": {
        "status": frozenset({"review_required", "approved", "pending"}),
    },
    "coverage": {
        "area": _AREAS,
        "rotation": _ROTATIONS,
        "trade": _SCHED_TRADES,
        "critical": _BOOL,
    },
    "overload": {
        "trade": _SCHED_TRADES,
    },
    "handback": {
        "status": frozenset({"evidence_incomplete", "ready"}),
        "mechanical": _BOOL,
        "punchlist": _BOOL,
        "blinds": _BOOL,
        "moc": _BOOL,
    },
}

# Calendar/index keys that can be filtered, grouped, or ordered, never summed or averaged.
FILTERABLE_ONLY_NUMERIC = frozenset({"shift", "day", "start", "finish", "revision"})

# Numeric fields that may be averaged across rows.
AVERAGABLE_FIELDS = frozenset({
    "hours", "cost", "people", "float_hours", "slip", "score", "probability",
    "excursion_hours", "design_barg", "operating_barg", "temperature_c",
    "weeks", "slack_days", "planned_hours", "actual_hours", "variance_hours",
    "balance_hours", "planned_cost", "actual_cost", "variance_cost", "balance_cost",
    "capacity", "gap", "headroom", "excess",
})

# Fields that narrow a population scope (bounds). subject_where may never drop a bound that
# appears in where, preventing stated-size cheating on e.g. "all 200 510-C jobs" or "all 26 activities on shift 3".
_SCOPE_BOUND_FIELDS = frozenset({"area", "shift", "day", "tag", "id", "request", "activity", "rotation", "trade"})

# Fields carrying entity identifiers whose values must exist in authorized evidence and trace to the question/context.
ENTITY_ID_FIELDS: dict[str, frozenset[str]] = {
    "work": frozenset({"id", "request", "tag"}),
    "activities": frozenset({"id", "activity", "tag"}),
    "labor": frozenset({"request", "tag"}),
    "equipment": frozenset({"id", "tag", "envelope"}),
    "connections": frozenset({"origin", "tag"}),
    "relief": frozenset({"id", "tag"}),
    "setups": frozenset({"id", "tag", "request"}),
    "repairs": frozenset({"id", "request", "tag"}),
    "orders": frozenset({"id", "tag"}),
    "history": frozenset({"id", "tag"}),
    "signals": frozenset({"id", "tag", "instrument"}),
    "risk": frozenset({"id", "tag"}),
    "permits": frozenset({"id", "activity", "tag"}),
    "logistics": frozenset({"id"}),
    "conflicts": frozenset({"id"}),
    "reviews": frozenset({"id", "activity", "permit", "resource"}),
    "coverage": frozenset({"crew", "activity", "tag"}),
    "handback": frozenset({"id", "tag"}),
}

_SOURCE_FIELDS: dict[str, frozenset[str]] = {
    src: frozenset(cols.split()) for src, cols in FIELDS.items()
}

_SPELLED_NUMBERS: dict[str, int] = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
}

_HOUR_FIELDS = frozenset({
    "hours", "planned_hours", "actual_hours", "variance_hours",
    "balance_hours", "float_hours", "excursion_hours", "gap", "headroom", "capacity",
})
_COST_FIELDS = frozenset({
    "cost", "planned_cost", "actual_cost", "variance_cost", "balance_cost",
})
_SHIFT_FIELDS = frozenset({"shift", "start", "finish", "slip"})
_DAY_FIELDS = frozenset({"day", "slack_days"})
_WEEK_FIELDS = frozenset({"weeks"})
_TEMP_FIELDS = frozenset({"temperature_c"})
_PRESSURE_FIELDS = frozenset({"design_barg", "operating_barg"})

_DEICTIC_CUE = re.compile(
    r"\b(?:those|them|their|these|that subset|the same|from those|of those|among those|for those)\b",
    re.I,
)
_ID_TOKEN = re.compile(
    r"\b(?:WR-5A-\d+|ACT-5A-\d+|ACT-2025-\d+|PO-REF-A-[\d-]+|PTW-5A-\d+|"
    r"LOTO-5A-\w+|TR-510-\d+|ENV-510-\d+|SIMOPS-(?:5A-)?\d+|IOW-5A-[\w-]+|"
    r"PSV-\d+[A-Z]?|CR-5A-\d+|LAY-5A-\d+|RT-ZONE-5A-\d+|SCF-5A-\d+|"
    r"CL-[A-Z]+-510-[A-Z]-[\w-]+|510-PID-\d+|510-[A-Z]|"
    r"[A-Z]{1,2}-5\d{3}[A-Z]?|U5A-[\w-]+|Unit\s+5A|5A|2025|2027|2028)\b",
    re.I,
)
_UNIT_QUANTITY = re.compile(
    r"(?:(?P<currency>\$)\s*(?P<cnum>\d[\d,]*(?:\.\d+)?)\s*(?P<cmult>k|m|million|thousand)?(?:\b|(?=\s|$|[.,?!]))|"
    r"(?P<mnum>\d[\d,]*(?:\.\d+)?)(?:\s*(?P<mmult>k|million|thousand)|(?P<mmult_tight>m))(?:\s+(?P<munit>hours?|hrs?|h\b|usd|dollars?|shifts?|days?|weeks?|barg|degc|people|crews?))?(?:\b|(?=\s|$|[.,?!]))|"
    r"(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>hours?|hrs?|h\b|usd|dollars?|shifts?|days?|weeks?|barg|degc|people|crews?))",
    re.I,
)
_RANK_LIMIT = re.compile(
    r"\b(?:top|bottom|first|last|highest|lowest)\s+(?P<n>\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty)\b",
    re.I,
)
_STATED_SIZE = re.compile(
    r"\ball\s+(?P<n>\d+)\s+(?:[a-z0-9_-]+\s+){0,3}?"
    r"(?:jobs?|(?:work\s+)?requests?|tasks?|activit(?:y|ies)|orders?|permits?|"
    r"repairs?|areas?|shifts?|trades?|records?|items?|envelopes?|signals?|conflicts?|reviews?|setups?)\b",
    re.I,
)
_BARE_NUMBER = re.compile(r"\b\d[\d,]*(?:\.\d+)?\b")
_MULT_NUM = (
    r"(?:(?P<curr>\$)\s*(?P<cn>\d[\d,]*(?:\.\d+)?)\s*(?P<cmult>k|m|million|thousand)?|"
    r"(?P<n>\d[\d,]*(?:\.\d+)?)(?:\s*(?P<mult>k|million|thousand)|(?P<mult_tight>m))?)"
    r"(?:\s+(?P<unit>hours?|hrs?|h\b|usd|dollars?|shifts?|days?|weeks?|barg|degc|people|crews?))?"
    r"(?:\b|(?=\s|$|[.,?!]))"
)
_GT_WORDS = r"(?:(?:go(?:es|ing)?\s+)?(?:over|above)|more than|greater than|exceed(?:s|ed|ing)?|higher than)"
_LT_WORDS = r"(?:(?:(?:drop|fall|go)(?:s|ping|ing)?\s+)?(?:under|below)|less than|fewer than|lower than)"
_BARE_NEG_CONTR = r"dont|doesnt|didnt|isnt|arent|wasnt|werent|wont|cant|hasnt|havent|wouldnt|shouldnt|couldnt"
_NEG_PREFIX = rf"(?:not\s+to|without|no|not|never|cannot|[a-z]+n't|{_BARE_NEG_CONTR})\s+"
_NEG_TOKEN = re.compile(
    rf"\b(?:no|not|never|without|cannot|excluding|exclude|except|besides|{_BARE_NEG_CONTR})\b|"
    r"\b[a-z]+n't\b|\bother\s+than\b|\bapart\s+from\b",
    re.I,
)
_FILLER_ADJ = (
    r"(?:(?!(?:on|in|for|across|at|by|during|per|with|all|of|from|to|under|over|the|a|an)\b)[a-z0-9_-]+\s+){0,2}?"
)
_ROW_NOUN_FOLLOW = re.compile(
    rf"^\s+{_FILLER_ADJ}"
    r"(?:jobs?|(?:work\s+)?requests?|tasks?|activit(?:y|ies)|orders?|permits?|"
    r"repairs?|areas?|trades?|records?|items?|rows?|results?|entries|lines?)\b",
    re.I,
)
_DIR_LTE = re.compile(
    rf"\b(?:at most|up to|at or below|(?:a\s+)?maximum(?:\s+of)?|{_NEG_PREFIX}{_GT_WORDS})\s+{_MULT_NUM}",
    re.I,
)
_DIR_GTE = re.compile(
    rf"\b(?:at least|at or above|(?:a\s+)?minimum(?:\s+of)?|{_NEG_PREFIX}{_LT_WORDS})\s+{_MULT_NUM}",
    re.I,
)
_DIR_POST_LTE = re.compile(rf"{_MULT_NUM}\s+or\s+(?:less|fewer|lower)\b", re.I)
_DIR_POST_GTE = re.compile(rf"{_MULT_NUM}\s+or\s+(?:more|greater|higher)\b", re.I)
_DIR_STRICT_GT = re.compile(rf"\b{_GT_WORDS}\s+{_MULT_NUM}", re.I)
_DIR_STRICT_LT = re.compile(rf"\b{_LT_WORDS}\s+{_MULT_NUM}", re.I)

_FIELD_HINTS: dict[str, tuple[str, ...]] = {
    "float_hours": ("float", "slack"),
    "hours": ("hours", "hour", "hrs", "duration", "labor", "labour", "effort"),
    "actual_hours": ("actual hours", "actual"),
    "planned_hours": ("planned hours", "planned"),
    "variance_hours": ("variance", "overrun"),
    "cost": ("cost", "dollars", "usd", "budget", "spend", "price", "estimate", "$"),
    "actual_cost": ("actual cost", "actual spend"),
    "planned_cost": ("planned cost", "planned"),
    "score": ("score", "priority"),
    "shift": ("shift", "shifts"),
    "start": ("start", "starts"),
    "finish": ("finish", "finishes", "end"),
    "slack_days": ("slack", "days"),
    "weeks": ("weeks", "week", "lead"),
    "people": ("people", "headcount", "crew"),
    "headcount": ("headcount", "people"),
    "total_people": ("people", "headcount"),
    "design_barg": ("design", "pressure", "barg"),
    "operating_barg": ("operating", "pressure", "barg"),
}
_ROW_LIMIT_PHRASE = re.compile(
    rf"\b(?:up\s+to|show|list|return|give(?:\s+me)?|first|last)\s+(?P<n>\d+)\s+{_FILLER_ADJ}"
    r"(?:jobs?|(?:work\s+)?requests?|tasks?|activit(?:y|ies)|orders?|permits?|"
    r"repairs?|areas?|trades?|records?|items?|rows?|results?|entries|lines?)\b",
    re.I,
)
_UNIT_DEFAULT_FIELD: dict[str, str] = {
    "h": "hours",
    "hr": "hours",
    "hrs": "hours",
    "hour": "hours",
    "hours": "hours",
    "$": "cost",
    "usd": "cost",
    "dollar": "cost",
    "dollars": "cost",
    "shift": "shift",
    "shifts": "shift",
    "week": "weeks",
    "weeks": "weeks",
}
_AREA_IN_TEXT = re.compile(r"\b510-[A-G]\b", re.I)
_EXPLICIT_ID_IN_TEXT = re.compile(
    r"\b(?:WR-5A-\d+|ACT-5A-\d+|ACT-2025-\d+|PO-REF-A-[\d-]+|PTW-5A-\d+|"
    r"LOTO-5A-\w+|TR-510-\d+|ENV-510-\d+|SIMOPS-(?:5A-)?\d+|IOW-5A-[\w-]+|"
    r"PSV-\d+[A-Z]?|[A-Z]{1,2}-5\d{3}[A-Z]?)\b",
    re.I,
)

FromPriorMode = Literal[
    "none",
    "same_population",
    "replace_filter",
    "leading_group",
    "prior_basis",
    "regroup_leaders",
    "regroup_all",
]


class Filter(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    field: str = Field(pattern=r"^[a-z_]{1,24}$")
    op: Literal["=", "!=", ">", ">=", "<", "<=", "in"]
    value: str | int | float

    def to_clause(self) -> str:
        val = str(self.value).strip()
        if self.op == "in":
            return f"{self.field} in {val}"
        return f"{self.field}{self.op}{val}"


class TypedRead(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    source: str = Field(pattern=r"^[a-z_]{1,24}$")
    op: Literal["list", "count", "sum", "avg", "max", "min"] = "list"
    measure: str = Field(default="", pattern=r"^[a-z_]{0,24}$")
    by: str = Field(default="", pattern=r"^[a-z_]{0,24}$")
    where: list[Filter] = Field(default_factory=list, max_length=MAX_CONDITIONS)
    subject_where: list[Filter] | None = None
    expected_subject_size: int | None = Field(default=None, ge=0, le=10000)
    rank_by: str = Field(default="", pattern=r"^[a-z_]{0,24}$")
    selection_mode: Literal["default", "top", "bottom", "extreme"] = "default"
    limit: int = Field(default=8, ge=1, le=30)
    order: Literal["asc", "desc"] = "desc"
    link: Literal["", "tag", "area", "activity", "request"] = ""
    from_prior: FromPriorMode = "none"
    exclude_unmatched: bool = True
    show_all_rows: bool = False

    @field_validator("source")
    @classmethod
    def _known_source(cls, value: str) -> str:
        if value not in _SOURCE_FIELDS:
            raise ValueError(f"Unknown table source: {value}")
        return value


class TypedTablePlan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    reads: list[TypedRead] = Field(min_length=1, max_length=5)


class ClarificationDraft(BaseModel):
    """Structured clarification candidate. Zero model prose: code renders option labels."""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    route: Literal["table", "cypher", "tool"] = "table"
    table_plan: TypedTablePlan | None = None
    cypher: str | None = Field(default=None, max_length=1200)
    tool_name: str | None = Field(default=None, pattern=r"^[a-z_]{1,24}$")
    tool_args: dict[str, str | int | float | bool | list[str] | list[int]] | None = None

    @model_validator(mode="after")
    def _exactly_one_payload(self) -> ClarificationDraft:
        if self.route == "table" and (self.table_plan is None or self.cypher is not None or self.tool_name is not None):
            raise ValueError("table clarification option requires table_plan only")
        if self.route == "cypher" and (not self.cypher or self.table_plan is not None or self.tool_name is not None):
            raise ValueError("cypher clarification option requires cypher only")
        if self.route == "tool" and (not self.tool_name or self.table_plan is not None or self.cypher is not None):
            raise ValueError("tool clarification option requires tool_name only")
        return self


class ModelEnvelope(BaseModel):
    """Structured zero-prose planner envelope returned by the live LLM."""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    action: Literal["execute", "clarify", "unsupported"]
    route: Literal["table", "cypher", "tool", "none"] = "none"
    table_plan: TypedTablePlan | None = None
    cypher: str | None = Field(default=None, max_length=1200)
    tool_name: str | None = Field(default=None, pattern=r"^[a-z_]{1,24}$")
    tool_args: dict[str, str | int | float | bool | list[str] | list[int]] | None = None
    options: list[ClarificationDraft] | None = None
    reason_code: Literal[
        "", "out_of_scope", "ambiguous", "unsupported_operation", "missing_evidence"
    ] = ""

    @model_validator(mode="after")
    def _discriminated_shape(self) -> ModelEnvelope:
        if self.action == "execute":
            if self.options is not None:
                raise ValueError("execute action must not include clarification options")
            if self.route == "table":
                if self.table_plan is None or self.cypher is not None or self.tool_name is not None:
                    raise ValueError("execute route='table' requires table_plan only")
            elif self.route == "cypher":
                if not self.cypher or self.table_plan is not None or self.tool_name is not None:
                    raise ValueError("execute route='cypher' requires cypher only")
            elif self.route == "tool":
                if not self.tool_name or self.table_plan is not None or self.cypher is not None:
                    raise ValueError("execute route='tool' requires tool_name only")
            else:
                raise ValueError("execute action requires route in {'table', 'cypher', 'tool'}")
        elif self.action == "clarify":
            if not self.options or not (2 <= len(self.options) <= 3):
                raise ValueError("clarify action requires 2 to 3 structured options")
            if self.table_plan is not None or self.cypher is not None or self.tool_name is not None:
                raise ValueError("clarify action must carry plans inside options only")
        elif self.action == "unsupported":
            if (
                self.route != "none"
                or self.table_plan is not None
                or self.cypher is not None
                or self.tool_name is not None
                or self.options is not None
            ):
                raise ValueError("unsupported action must not carry a plan, query, tool, or options")
        return self


def _normalize_filter_value(source: str, f: Filter) -> str:
    raw = str(f.value).strip()
    enums = SCHEMA_ENUMS.get(source, {}).get(f.field)
    if enums == _BOOL:
        low = raw.lower()
        if low in {"true", "yes", "1"}:
            return "yes"
        if low in {"false", "no", "0"}:
            return "no"
        raise InvalidRead(f"Invalid boolean value {raw!r} for {source}.{f.field}")
    if enums is not None:
        if f.op == "in":
            parts = [p.strip() for p in raw.split(",") if p.strip()]
            if len(parts) < 2 or len(parts) > 8:
                raise InvalidRead(f"'in' list must contain 2 to 8 values for {source}.{f.field}")
            resolved = []
            lookup = {v.lower(): v for v in enums}
            for p in parts:
                if p.lower() not in lookup:
                    raise InvalidRead(f"Unknown enum value {p!r} for {source}.{f.field}")
                resolved.append(lookup[p.lower()])
            return ",".join(resolved)
        lookup = {v.lower(): v for v in enums}
        if raw.lower() not in lookup:
            raise InvalidRead(f"Unknown enum value {raw!r} for {source}.{f.field}")
        return lookup[raw.lower()]
    if f.op == "in":
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        if len(parts) < 2 or len(parts) > 8:
            raise InvalidRead(f"'in' list must contain 2 to 8 values for {source}.{f.field}")
        return ",".join(parts)
    return raw


def _authorized_values(evidence: Any, source: str, field: str) -> set[str]:
    vals: set[str] = set()
    ds = evidence.dataset(source)
    for row in ds.rows:
        v = row.get(field)
        if isinstance(v, list):
            for item in v:
                if item is not None:
                    vals.add(str(item).upper())
        elif v is not None:
            vals.add(str(v).upper())
    if field in {"tag", "origin"}:
        for row in evidence.dataset("equipment").rows:
            if row.get("tag"):
                vals.add(str(row["tag"]).upper())
    return vals


def _prior_referenced_values(last: Context) -> set[str]:
    vals: set[str] = set()
    if last.plan:
        for r in last.plan.reads:
            for c in r.where:
                _, _, v = condition(c)
                for p in v.split(","):
                    vals.add(p.strip().upper())
    for v in last.assumptions.values():
        if isinstance(v, str):
            vals.add(v.upper())
    return vals


def _validate_filters(
    source: str,
    filters: list[Filter],
    *,
    evidence: Any,
    allowed_fields: frozenset[str],
    numeric_fields: frozenset[str],
    question: str,
    selected_tag: str | None,
    last: Context,
) -> list[str]:
    clauses: list[str] = []
    entity_fields = ENTITY_ID_FIELDS.get(source, frozenset())
    q_upper = question.upper()
    prior_vals = _prior_referenced_values(last)
    for f in filters:
        if f.field not in allowed_fields:
            raise InvalidRead(f"Unknown field {f.field!r} on {source}")
        if f.op in {">", ">=", "<", "<="} and f.field not in numeric_fields:
            raise InvalidRead(f"Numeric comparator {f.op} is invalid on non-numeric field {source}.{f.field}")
        norm_val = _normalize_filter_value(source, f)
        if f.field == "area":
            candidates = [p.strip() for p in norm_val.split(",")] if f.op == "in" else [norm_val]
            for cand in candidates:
                up = cand.upper()
                if up not in q_upper and up not in prior_vals:
                    raise InvalidRead(f"Ungrounded area filter {cand!r} does not appear in question or prior context")
        if f.field in entity_fields:
            authorized = _authorized_values(evidence, source, f.field)
            candidates = [p.strip() for p in norm_val.split(",")] if f.op == "in" else [norm_val]
            for cand in candidates:
                up = cand.upper()
                if up not in authorized:
                    raise InvalidRead(f"Unknown {f.field} value {cand!r} on {source}")
                # Entity IDs must trace to the user's question, the selected tag, or the prior turn.
                in_q = up in q_upper
                in_sel = bool(selected_tag and up == selected_tag.upper())
                in_prior = up in prior_vals
                if not (in_q or in_sel or in_prior):
                    raise InvalidRead(f"Ungrounded entity identifier {cand!r} does not appear in question or context")
        if f.op == "in":
            clauses.append(f"{f.field} in {norm_val}")
        else:
            clauses.append(f"{f.field}{f.op}{norm_val}")
    return clauses


def _parse_float(raw: str, mult: str | None = None) -> float:
    val = float(raw.replace(",", ""))
    if mult:
        m = mult.lower()
        if m in {"k", "thousand"}:
            val *= 1_000.0
        elif m in {"m", "million"}:
            val *= 1_000_000.0
    return val


def _unit_compatible(unit: str, field: str) -> bool:
    u = unit.lower()
    if u in {"$", "usd", "dollar", "dollars"}:
        return field in _COST_FIELDS
    if u in {"h", "hr", "hrs", "hour", "hours"}:
        return field in _HOUR_FIELDS
    if u in {"shift", "shifts"}:
        return field in _SHIFT_FIELDS
    if u in {"day", "days"}:
        return field in _DAY_FIELDS
    if u in {"week", "weeks"}:
        return field in _WEEK_FIELDS
    if u == "barg":
        return field in _PRESSURE_FIELDS
    if u == "degc":
        return field in _TEMP_FIELDS
    if u in {"people", "crew", "crews"}:
        return field in {"people", "excess", "capacity"}
    return True


def _validate_grounded_numbers(
    question: str,
    typed_plan: TypedTablePlan,
    source_num_fields: set[str] | None = None,
    prior_num_vals: set[float] | None = None,
) -> None:
    """Verify every number, unit, stated size, and comparator direction in the question is bound."""
    normalized_q = question.replace("\u2019", "'").replace("\u2018", "'").replace("\u02bc", "'")
    cleaned = _ID_TOKEN.sub(" ", normalized_q)
    # Collect explicit row-limit numbers named in the question so default limit=8 can never absorb a dropped filter.
    question_row_limits: set[int] = set()
    for m in _RANK_LIMIT.finditer(cleaned):
        tok = m.group("n").lower()
        n = _SPELLED_NUMBERS.get(tok) if tok in _SPELLED_NUMBERS else int(tok)
        if n is not None:
            question_row_limits.add(n)
    for m in _ROW_LIMIT_PHRASE.finditer(cleaned):
        question_row_limits.add(int(m.group("n")))

    plan_filter_nums: list[tuple[str, str, float]] = []
    plan_limits: set[int] = set()
    plan_sizes: set[int] = set()
    for tr in typed_plan.reads:
        if tr.selection_mode in {"top", "bottom"} or tr.rank_by:
            if tr.limit in question_row_limits:
                plan_limits.add(tr.limit)
        elif tr.op == "list" and tr.limit in question_row_limits:
            plan_limits.add(tr.limit)
        if tr.expected_subject_size is not None:
            plan_sizes.add(tr.expected_subject_size)
        for f in tr.where:
            raw = str(f.value).replace(",", "").strip()
            try:
                plan_filter_nums.append((f.field, f.op, float(raw)))
            except ValueError:
                pass

    # 1. Rank limits (digits or spelled numbers like "top three") must bind strictly to plan_limits (never to filters).
    for m in _RANK_LIMIT.finditer(cleaned):
        tok = m.group("n").lower()
        n = _SPELLED_NUMBERS.get(tok) if tok in _SPELLED_NUMBERS else int(tok)
        if n is not None and n not in plan_limits:
            raise InvalidRead(f"Grounded rank limit {n} is missing from plan")

    # 2. Stated population sizes ("all 200 jobs", "all 46 jobs in 510-C") must bind to expected_subject_size.
    for m in _STATED_SIZE.finditer(cleaned):
        stated_n = int(m.group("n"))
        if stated_n not in plan_sizes:
            raise InvalidRead(f"Stated population size {stated_n} must be checked via expected_subject_size")

    # 3. Quantities with units ("exceed 1000 hours", "$500,000", "500k", "1.5 million", "500 thousand dollars")
    question_filter_vals: list[float] = list(prior_num_vals or ())
    for m in _UNIT_QUANTITY.finditer(cleaned):
        if m.group("currency"):
            val = _parse_float(m.group("cnum"), m.group("cmult"))
            unit = "$"
        elif m.group("mnum"):
            mult = m.group("mmult") or m.group("mmult_tight")
            val = _parse_float(m.group("mnum"), mult)
            unit = m.group("munit") or "$"
        else:
            val = _parse_float(m.group("num"))
            unit = m.group("unit")
        question_filter_vals.append(val)
        matched_any = False
        matched_unit = False
        for fld, _, fval in plan_filter_nums:
            if abs(fval - val) < 1e-4:
                matched_any = True
                if _unit_compatible(unit, fld):
                    matched_unit = True
                    break
        if matched_any and not matched_unit:
            raise InvalidRead(f"Unit mismatch for {val} {unit}: bound to incompatible field")
        if not matched_any:
            if not (abs(val - round(val)) < 1e-6 and int(round(val)) in plan_sizes):
                raise InvalidRead(f"Grounded quantity {val} {unit} was dropped from plan")

    # 4. Exact comparator operator mapping (negated & postfix phrases first; two-pass field-aware binding;
    #    negation window enforced on every non-negated match; fail closed on ungrounded inequality filters).
    all_num_fields: set[str] = set(source_num_fields or ())
    if not all_num_fields:
        all_num_fields = {fld for fld, _, _ in plan_filter_nums}

    def _nearest_field_hint(prefix_text: str, candidate_fields: set[str]) -> str | None:
        window = prefix_text[-48:].lower()
        best_key: tuple[int, int] = (-1, -1)
        best_flds: set[str] = set()
        for fld in sorted(candidate_fields):
            hints = _FIELD_HINTS.get(fld, (fld.replace("_", " "),))
            for h in hints:
                pat = re.escape(h) if h == "$" else rf"\b{re.escape(h)}\b"
                for hm in re.finditer(pat, window):
                    key = (hm.end(), len(h))
                    if key > best_key:
                        best_key = key
                        best_flds = {fld}
                    elif key == best_key:
                        best_flds.add(fld)
        if not best_flds:
            return None
        if len(best_flds) > 1:
            raise InvalidRead(f"Ambiguous field hint tie across fields {sorted(best_flds)}")
        return next(iter(best_flds))

    def _post_field_hint(suffix_text: str, candidate_fields: set[str]) -> str | None:
        # Inspect up to 4 words immediately after the comparator match within the SAME noun phrase
        # (stop at clause/preposition boundaries like "with", "on", "in", "for", "during", "and", ",", "?").
        clause = re.split(
            r"[,;.?]|\b(?:with|on|in|for|during|per|at|by|and|or|but|where|that|which|having|who|whose|when|while)\b",
            suffix_text,
            maxsplit=1,
            flags=re.I,
        )[0]
        words = re.findall(r"[A-Za-z0-9_$']+", clause)[:4]
        window = " ".join(words).lower()
        if not window:
            return None
        best_key: tuple[int, int] = (10**9, 0)
        best_flds: set[str] = set()
        for fld in sorted(candidate_fields):
            hints = _FIELD_HINTS.get(fld, (fld.replace("_", " "),))
            for h in hints:
                pat = re.escape(h) if h == "$" else rf"\b{re.escape(h)}\b"
                hm = re.search(pat, window)
                if hm:
                    # Prefer earliest start, then longest hint
                    key = (hm.start(), -len(h))
                    if key < best_key:
                        best_key = key
                        best_flds = {fld}
                    elif key == best_key:
                        best_flds.add(fld)
        if not best_flds:
            return None
        if len(best_flds) > 1:
            raise InvalidRead(f"Ambiguous post-comparator field hint tie across fields {sorted(best_flds)}")
        return next(iter(best_flds))

    def _clause_prefix(pos: int, prev_end: int = 0) -> str:
        raw = cleaned[prev_end:pos]
        return re.split(r"[,;.?]|\b(?:and|but|or|with|vs|versus|while|whereas)\b", raw, flags=re.I)[-1]

    # Collect all comparator spans across all families first, then resolve hints in strict left-to-right positional order.
    matched_comp_spans: list[tuple[int, int]] = []
    raw_comps: list[tuple[int, int, str, float, str | None]] = []
    for regex, want_op in (
        (_DIR_LTE, "<="),
        (_DIR_GTE, ">="),
        (_DIR_POST_LTE, "<="),
        (_DIR_POST_GTE, ">="),
        (_DIR_STRICT_GT, ">"),
        (_DIR_STRICT_LT, "<"),
    ):
        for m in regex.finditer(cleaned):
            if any(s <= m.start() < e for s, e in matched_comp_spans):
                continue
            # Do not mistake a row-limit phrase like "up to 5 jobs" for a numeric <= filter,
            # EXCEPT when a numeric field hint precedes "up to" within the same clause (e.g. "score up to 12 ...").
            if m.group(0).lower().startswith("up to") and not m.group("curr") and not m.group("unit"):
                same_clause = _clause_prefix(m.start())
                if (
                    _ROW_NOUN_FOLLOW.match(cleaned[m.end():])
                    and _nearest_field_hint(same_clause, all_num_fields) is None
                ):
                    continue
            # Apply the 4-word negation/exclusion window to EVERY match unless it starts with _NEG_PREFIX.
            if not re.match(_NEG_PREFIX, m.group(0), re.I):
                prefix_window = " ".join(re.findall(r"[A-Za-z']+", cleaned[:m.start()])[-4:])
                if _NEG_TOKEN.search(prefix_window):
                    raise InvalidRead(
                        f"Negated comparator near '{m.group(0)}' could not be bound unambiguously."
                    )
            matched_comp_spans.append((m.start(), m.end()))
            if m.group("curr"):
                val = _parse_float(m.group("cn"), m.group("cmult"))
                comp_unit: str | None = "$"
            else:
                mult = m.group("mult") or m.group("mult_tight")
                val = _parse_float(m.group("n"), mult)
                comp_unit = m.group("unit") or ("$" if mult else None)
            question_filter_vals.append(val)
            raw_comps.append((m.start(), m.end(), want_op, val, comp_unit))

    # Collect row-limit spans and remaining unit/bare spans up front so prev_end reflects EVERY earlier numeric span.
    row_limit_spans: list[tuple[int, int]] = []
    for m in _ROW_LIMIT_PHRASE.finditer(cleaned):
        if any(s <= m.start() < e for s, e in matched_comp_spans):
            continue
        same_clause = _clause_prefix(m.start())
        if _nearest_field_hint(same_clause, all_num_fields) is not None and m.group(0).lower().startswith("up to"):
            continue
        n = int(m.group("n"))
        if n not in plan_limits:
            raise InvalidRead(f"Grounded row limit {n} is missing from plan")
        row_limit_spans.append((m.start(), m.end()))

    chars = list(cleaned)
    for s, e in matched_comp_spans + row_limit_spans:
        for i in range(s, min(e, len(chars))):
            chars[i] = " "
    masked = "".join(chars)
    raw_unit_matches = list(_UNIT_QUANTITY.finditer(masked))
    unit_spans = [(m.start(), m.end()) for m in raw_unit_matches]
    for s, e in unit_spans:
        for i in range(s, min(e, len(chars))):
            chars[i] = " "
    for rm in _RANK_LIMIT.finditer("".join(chars)):
        for i in range(rm.start(), rm.end()):
            chars[i] = " "
    remaining = "".join(chars)
    raw_bare_matches = list(_BARE_NUMBER.finditer(remaining))
    bare_spans = [(m.start(), m.end()) for m in raw_bare_matches]
    all_span_ends = [e for _, e in matched_comp_spans + row_limit_spans + unit_spans + bare_spans]

    # Resolve comparator field hints in strict left-to-right positional order.
    raw_comps.sort(key=lambda item: item[0])
    parsed_comps: list[tuple[int, str, float, str | None, str | None]] = []
    prev_comp_info: tuple[int, str | None] | None = None
    for start, end, want_op, val, comp_unit in raw_comps:
        prev_end = max((e for e in all_span_ends if e <= start), default=0)
        compatible_source_fields = {
            fld for fld in all_num_fields
            if comp_unit is None or _unit_compatible(comp_unit, fld)
        }
        comp_prefix = _clause_prefix(start, prev_end)
        prefix_hint = _nearest_field_hint(comp_prefix, compatible_source_fields)
        post_hint = _post_field_hint(cleaned[end:], compatible_source_fields)
        hint_fld = post_hint if (post_hint and not prefix_hint) else (prefix_hint or post_hint)
        # Single-field range inheritance: "score at least 5 and at most 9" or "planned cost over $5k and under $8k".
        if hint_fld is None and prev_comp_info is not None:
            p_end, p_hint = prev_comp_info
            between = cleaned[p_end:start].strip().lower()
            if p_hint in compatible_source_fields and between in {"and", "but", ","}:
                hint_fld = p_hint
        # When no field word appears on either side and multiple source fields share the unit,
        # default to the unit's base field (e.g. hours -> hours, $ -> cost) or fail closed.
        if hint_fld is None and len(compatible_source_fields) > 1:
            base_fld = _UNIT_DEFAULT_FIELD.get((comp_unit or "").lower())
            if base_fld and base_fld in compatible_source_fields:
                hint_fld = base_fld
            else:
                raise InvalidRead(
                    f"Ambiguous unhinted comparator for {want_op} {val} across fields {sorted(compatible_source_fields)}"
                )
        parsed_comps.append((start, want_op, val, comp_unit, hint_fld))
        prev_comp_info = (end, hint_fld)

    # Pass A: bind explicitly hinted comparators first; Pass B: bind unhinted comparators to remaining filters.
    consumed_filter_idxs: set[int] = set()
    for require_hint in (True, False):
        for _, want_op, val, comp_unit, hint_fld in parsed_comps:
            if (hint_fld is not None) != require_hint:
                continue
            candidates = [
                (idx, fld, op)
                for idx, (fld, op, fval) in enumerate(plan_filter_nums)
                if idx not in consumed_filter_idxs
                and abs(fval - val) < 1e-4
                and (comp_unit is None or _unit_compatible(comp_unit, fld))
            ]
            if not candidates:
                raise InvalidRead(f"Comparator phrase {want_op} {val} was dropped from plan filters")
            if hint_fld is not None:
                narrowed = [c for c in candidates if c[1] == hint_fld]
                if not narrowed:
                    raise InvalidRead(
                        f"Comparator field mismatch: question named {hint_fld} for {want_op} {val}, "
                        f"but plan filtered {[c[1] for c in candidates]}"
                    )
                candidates = narrowed
            elif len({op for _, _, op in candidates}) > 1:
                raise InvalidRead(
                    f"Ambiguous comparator binding for {want_op} {val} across fields {[f for _, f, _ in candidates]}"
                )
            chosen = next((c for c in candidates if c[2] == want_op), None)
            if chosen is None:
                raise InvalidRead(f"Comparator mismatch for {want_op} {val}: got {[c[2] for c in candidates]}")
            consumed_filter_idxs.add(chosen[0])

    # Fail closed: every inequality filter (>, >=, <, <=) in the plan MUST be grounded by a matched comparator phrase.
    for idx, (fld, op, fval) in enumerate(plan_filter_nums):
        if op in {">", ">=", "<", "<="} and idx not in consumed_filter_idxs:
            raise InvalidRead(
                f"Inequality filter {fld} {op} {fval} is not grounded by a recognized comparator phrase in the question."
            )

    # 5. Consume remaining non-comparator unit quantities AND bare numbers one-to-one with positional field-hint binding.
    bare_consumed = set(consumed_filter_idxs)
    for m in raw_unit_matches:
        if m.group("currency"):
            val = _parse_float(m.group("cnum"), m.group("cmult"))
            unit = "$"
        elif m.group("mnum"):
            mult = m.group("mmult") or m.group("mmult_tight")
            val = _parse_float(m.group("mnum"), mult)
            unit = m.group("munit") or "$"
        else:
            val = _parse_float(m.group("num"))
            unit = m.group("unit")
        compat = {fld for fld in all_num_fields if _unit_compatible(unit, fld)}
        prev_end = max((e for e in all_span_ends if e <= m.start()), default=0)
        clause_prefix = _clause_prefix(m.start(), prev_end)
        post_hint = _post_field_hint(cleaned[m.end():], compat)
        prefix_hint = _nearest_field_hint(clause_prefix, compat)
        eq_hint = post_hint if (post_hint and not prefix_hint) else (prefix_hint or post_hint)
        if eq_hint is None and len(compat) > 1:
            base_fld = _UNIT_DEFAULT_FIELD.get(unit.lower())
            if base_fld and base_fld in compat:
                eq_hint = base_fld
            elif not (abs(val - round(val)) < 1e-6 and int(round(val)) in plan_sizes):
                raise InvalidRead(f"Ambiguous unhinted quantity {val} {unit} across fields {sorted(compat)}")
        match_idx = next(
            (
                idx
                for idx, (fld, _, fval) in enumerate(plan_filter_nums)
                if idx not in bare_consumed
                and abs(fval - val) < 1e-4
                and _unit_compatible(unit, fld)
                and (eq_hint is None or fld == eq_hint)
            ),
            None,
        )
        if match_idx is not None:
            bare_consumed.add(match_idx)
        elif not (abs(val - round(val)) < 1e-6 and int(round(val)) in plan_sizes):
            raise InvalidRead(f"Grounded quantity {val} {unit} was dropped or misbound in plan")
    for m in raw_bare_matches:
        val = _parse_float(m.group(0))
        question_filter_vals.append(val)
        prev_end = max((e for e in all_span_ends if e <= m.start()), default=0)
        clause_prefix = _clause_prefix(m.start(), prev_end)
        bare_hint = _nearest_field_hint(clause_prefix, all_num_fields) or _post_field_hint(cleaned[m.end():], all_num_fields)
        match_idx = next(
            (
                idx
                for idx, (fld, _, fval) in enumerate(plan_filter_nums)
                if idx not in bare_consumed
                and abs(fval - val) < 1e-4
                and (bare_hint is None or fld == bare_hint)
            ),
            None,
        )
        if match_idx is not None:
            bare_consumed.add(match_idx)
            continue
        int_val = int(round(val)) if abs(val - round(val)) < 1e-6 else None
        if int_val is not None and int_val in plan_sizes:
            continue
        raise InvalidRead(f"Bare number {m.group(0)} in question was not bound in plan")

    # 5b. Reverse numeric grounding: every numeric filter value in the plan (including = and !=) must trace
    #     to a number in the question or inherited prior context.
    for fld, op, fval in plan_filter_nums:
        if not any(abs(qv - fval) < 1e-4 for qv in question_filter_vals):
            raise InvalidRead(f"Numeric filter {fld} {op} {fval:g} is not grounded in the question.")

    # 6. Bidirectional grounding: every area and explicit entity ID in the question must bind to a filter.
    plan_vals_upper: set[str] = set()
    for tr in typed_plan.reads:
        for f in tr.where:
            for part in str(f.value).split(","):
                plan_vals_upper.add(part.strip().upper())
    for area_tok in _AREA_IN_TEXT.findall(question):
        if area_tok.upper() not in plan_vals_upper:
            raise InvalidRead(f"Area {area_tok.upper()} named in question was dropped from plan filters")
    for id_tok in _EXPLICIT_ID_IN_TEXT.findall(question):
        if id_tok.upper() not in plan_vals_upper:
            raise InvalidRead(f"Identifier {id_tok.upper()} named in question was dropped from plan filters")


def _validate_field_classes(tr: TypedRead, clauses: list[str], numeric_fields: frozenset[str]) -> None:
    if tr.op == "count" and tr.measure:
        raise InvalidRead("Count reads must not set a measure")
    if tr.op in {"sum", "avg", "max", "min"} and not tr.measure:
        raise InvalidRead(f"Operation {tr.op} requires a numeric measure")
    if tr.measure and tr.measure not in numeric_fields:
        raise InvalidRead(f"Measure {tr.measure!r} is not numeric on {tr.source}")
    if tr.rank_by and tr.rank_by not in numeric_fields:
        raise InvalidRead(f"rank_by {tr.rank_by!r} is not numeric on {tr.source}")
    if tr.op in {"sum", "avg"} and tr.measure in FILTERABLE_ONLY_NUMERIC:
        raise InvalidRead(f"Cannot {tr.op} calendar or index field {tr.measure!r}")
    if tr.op == "avg" and tr.measure not in AVERAGABLE_FIELDS:
        raise InvalidRead(f"Field {tr.measure!r} cannot be averaged")
    if tr.op == "sum":
        single_shift = any(re.fullmatch(r"shift=\d+", c) for c in clauses)
        can_people = tr.source == "coverage" and tr.measure == "people" and single_shift
        can_cap = tr.source == "trades" and tr.measure == "capacity"
        can_sig = tr.source == "signals" and tr.measure == "excursion_hours"
        if tr.measure not in ADDITIVE and not (can_people or can_cap or can_sig):
            raise InvalidRead(f"Field {tr.measure!r} is not additive on {tr.source}")


def validate_typed_plan(
    typed_plan: TypedTablePlan,
    question: str,
    *,
    evidence: Any,
    last: Context,
    tag: str | None,
) -> Plan:
    """Validate a model-proposed TypedTablePlan and compile it into an executable Plan."""
    # Check domain impossibility guard against every read's source.
    for tr in typed_plan.reads:
        if refusal := domain_impossibility_guard(question, source=tr.source):
            raise HardGuardError(refusal)

    all_source_numeric: set[str] = set()
    for tr in typed_plan.reads:
        try:
            ds_obj = evidence.dataset(tr.source)
            all_source_numeric |= set(ds_obj.numeric)
        except Exception:
            pass
        if "shift" in FIELDS.get(tr.source, "").split():
            all_source_numeric.add("shift")
    prior_nums: set[float] = set()
    if last.plan and any(tr.from_prior != "none" for tr in typed_plan.reads):
        for pr in last.plan.reads:
            for clause in pr.where:
                m_val = re.search(r"(-?\d+(?:\.\d+)?)$", clause.strip())
                if m_val:
                    prior_nums.add(float(m_val.group(1)))
    _validate_grounded_numbers(question, typed_plan, source_num_fields=all_source_numeric, prior_num_vals=prior_nums)

    deictic = bool(_DEICTIC_CUE.search(question))
    if deictic and last.plan and all(tr.from_prior == "none" for tr in typed_plan.reads):
        raise InvalidRead("Deictic follow-up must bind to prior context via from_prior")

    compiled: list[Read] = []
    for idx, tr in enumerate(typed_plan.reads):
        allowed = _SOURCE_FIELDS[tr.source]
        ds = evidence.dataset(tr.source)
        numeric_fields = frozenset(ds.numeric)

        if tr.by and tr.by not in allowed:
            raise InvalidRead(f"Unknown group-by field {tr.by!r} on {tr.source}")
        if tr.measure and tr.measure not in allowed:
            raise InvalidRead(f"Unknown measure field {tr.measure!r} on {tr.source}")
        if tr.rank_by and tr.rank_by not in allowed:
            raise InvalidRead(f"Unknown rank_by field {tr.rank_by!r} on {tr.source}")

        clauses = _validate_filters(
            tr.source,
            tr.where,
            evidence=evidence,
            allowed_fields=allowed,
            numeric_fields=numeric_fields,
            question=question,
            selected_tag=tag,
            last=last,
        )
        if (
            tr.source == "work"
            and tr.by == "tag"
            and tr.exclude_unmatched
            and not any(condition(c)[0] == "match" for c in clauses)
        ):
            clauses.append("match=accepted")

        _validate_field_classes(tr, clauses, numeric_fields)

        order = tr.order
        if tr.selection_mode == "top":
            order = "desc"
        elif tr.selection_mode == "bottom":
            order = "asc"

        read = Read(
            source=tr.source,
            op=tr.op,
            measure=tr.measure,
            by=tr.by,
            where=clauses,
            limit=tr.limit,
            order=order,
            link=tr.link if idx > 0 else "",
        )

        # Server-side expansion of prior turn context (always same source; never echoes prior IDs).
        if tr.from_prior != "none":
            if not last.plan:
                raise InvalidRead("from_prior requested without an active prior plan")
            prior = last.plan.subject
            if prior.source != tr.source:
                raise InvalidRead(
                    f"from_prior cannot switch tables from {prior.source!r} to {tr.source!r}"
                )
            if tr.from_prior in {"same_population", "prior_basis", "regroup_leaders", "leading_group", "regroup_all"}:
                read.where = list(dict.fromkeys([*prior.where, *read.where]))
                read.follow(prior)
            elif tr.from_prior == "replace_filter":
                new_keys = {condition(c)[0] for c in read.where}
                kept = [c for c in prior.where if condition(c)[0] not in new_keys]
                read.where = list(dict.fromkeys([*kept, *read.where]))
                read.follow(prior)

        # Selection mode and rank-then-aggregate wiring.
        if tr.rank_by:
            read._rank_by = tr.rank_by
            read._explicit_rank = True
        elif tr.selection_mode in {"top", "bottom"}:
            read._explicit_rank = True
            if read.by:
                read._leading_groups = False
        elif tr.selection_mode == "extreme":
            if not read.measure:
                raise InvalidRead("selection_mode='extreme' requires a measure")
            read.keep_extreme(read.order == "desc", read.measure)

        if tr.show_all_rows:
            read._all_rows = True

        # Stated subject size and anti-cheat subject_where enforcement:
        # subject_where must be a subset of where AND may never drop structural scope bounds
        # (area, shift, day, tag, id, request, activity, rotation, trade) present in where.
        if tr.expected_subject_size is not None:
            read._expected_size = tr.expected_subject_size
            if tr.subject_where is not None:
                sub_clauses = _validate_filters(
                    tr.source,
                    tr.subject_where,
                    evidence=evidence,
                    allowed_fields=allowed,
                    numeric_fields=numeric_fields,
                    question=question,
                    selected_tag=tag,
                    last=last,
                )
                if not set(sub_clauses) <= set(read.where):
                    raise InvalidRead("subject_where must be a subset of where")
                dropped_clauses = set(read.where) - set(sub_clauses)
                dropped_bounds = [
                    c for c in dropped_clauses if condition(c)[0] in _SCOPE_BOUND_FIELDS
                ]
                if dropped_bounds:
                    # Refuse to ignore scope bounds: check stated size against read.where instead.
                    read._size_filters = None
                else:
                    read._size_filters = tuple(sub_clauses)

        compiled.append(read)

    return Plan(reads=compiled)


def render_plan_sentence(plan: Plan, result: Result | None = None) -> str:
    """Render a deterministic plain-English reading of a validated Plan, including inherited rankings and size checks."""
    parts: list[str] = []
    op_words = {
        "list": "List",
        "count": "Count",
        "sum": "Total",
        "avg": "Average",
        "max": "Maximum",
        "min": "Minimum",
    }
    for idx, r in enumerate(plan.reads):
        verb = op_words[r.op]
        noun = r.source.replace("_", " ")
        head = f"{verb} {display_name(r.measure).lower()} of" if r.measure else verb
        if r._rank_by:
            direction = "top" if r.order == "desc" else "bottom"
            scope = f"the {direction} {r.limit} {noun} ranked by {display_name(r._rank_by).lower()}"
        elif r._explicit_rank and r.measure:
            direction = "top" if r.order == "desc" else "bottom"
            scope = f"the {direction} {r.limit} {noun} by {display_name(r.measure).lower()}"
        else:
            scope = noun
        sentence = f"{head} {scope}"
        if r.by:
            sentence += f" grouped by {display_name(r.by).lower()}"
        for step in r._within:
            dir_word = "highest" if step.descending else "lowest"
            m_label = display_name(step.measure).lower() if step.measure else "record ID"
            if step.include_ties and step.limit == 1:
                sentence += f" within the {dir_word} {m_label} (including ties)"
            else:
                sentence += f" within the top {step.limit} {dir_word} by {m_label}"
        if r.where:
            conds = " and ".join(c.replace("=", " = ").replace("!=", " != ") for c in r.where)
            sentence += f" where {conds}"
        if r._expected_size is not None:
            sentence += f" (checking {r._expected_size} subject records)"
        if r.link and idx > 0:
            sentence += f" linked by {r.link}"
        parts.append(sentence)
    text = "; ".join(parts) + "."
    if result is not None and result.tables:
        n_rows = len(result.tables[0].get("records") or [])
        if n_rows:
            text = text[:-1] + f" ({n_rows} matching records)."
    return text


def canonical_plan(plan: Plan) -> tuple:
    """Return a canonical semantic key for comparing two validated Plans."""
    sig = []
    for r in plan.reads:
        ranked = r._explicit_rank or bool(r._rank_by) or r._leading_groups
        eff_limit = r.limit if ranked else None
        eff_order = r.order if (ranked or (r.op == "list" and r.measure)) else None
        sig.append((
            r.source,
            r.op,
            r.measure,
            r.by,
            frozenset(r.where),
            r.link,
            r._within,
            r._rank_by,
            eff_limit,
            eff_order,
        ))
    return tuple(sig)


def schema_prompt_summary() -> str:
    """Build a compact static table, field, and enum reference with zero row data."""
    lines = ["Unit 5A tables and fields (21 tables):"]
    for src in sorted(FIELDS):
        cols = FIELDS[src]
        enum_bits = []
        for fld, vals in sorted(SCHEMA_ENUMS.get(src, {}).items()):
            if vals != _BOOL:
                enum_bits.append(f"{fld} in {{{', '.join(sorted(vals))}}}")
        line = f"- {src}: {cols}"
        if enum_bits:
            line += " | enums: " + "; ".join(enum_bits)
        lines.append(line)
    lines.append(
        "Field rules: never sum or average calendar/index keys (shift, day, start, finish, revision); "
        "only sum additive quantities (hours, cost, gap, headroom, excess, history hours/cost, single-shift coverage people); "
        "boolean filters use yes/no; valid zero-match enums (work.risk=Low, repairs.closed=yes, reviews.status=approved) return 0."
    )
    return "\n".join(lines)
