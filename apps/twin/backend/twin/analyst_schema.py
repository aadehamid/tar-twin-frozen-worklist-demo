"""Typed table plans, closed schema enums, field classes, validators, and plain-language reading renderer (D25 PR 4)."""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from twin.analyst_guards import HardGuardError, _OR_IDIOMS, domain_impossibility_guard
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
        "status": frozenset({"review_required", "approved"}),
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

    @field_validator("value", mode="before")
    @classmethod
    def _coerce_json_value(cls, v: Any) -> Any:
        if v is None:
            raise ValueError("Filter value cannot be null; use Cypher IS NULL to check missing fields.")
        if isinstance(v, bool):
            return "yes" if v else "no"
        if isinstance(v, (list, tuple)):
            return ",".join(
                ("yes" if item else "no") if isinstance(item, bool) else str(item).strip()
                for item in v
            )
        return v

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

    @field_validator("link", mode="before")
    @classmethod
    def _coerce_link(cls, v: Any) -> Any:
        if v is None:
            return ""
        if isinstance(v, str):
            low = v.strip().lower()
            return {
                "equipment": "tag",
                "equipment_tag": "tag",
                "equipment_id": "tag",
                "tag_id": "tag",
                "asset": "tag",
                "work": "request",
                "work_request": "request",
                "work_id": "request",
                "request_id": "request",
                "job": "request",
                "job_id": "request",
                "task": "activity",
                "activity_id": "activity",
                "act_id": "activity",
                "area_code": "area",
                "id": "",
                "none": "",
                "null": "",
                "order": "",
                "permit": "",
                "review": "",
                "repair": "",
                "crew": "",
                "shift": "",
                "trade": "",
            }.get(low, low)
        return v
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

    @model_validator(mode="before")
    @classmethod
    def _normalize_first_read_link(cls, data: Any) -> Any:
        if isinstance(data, dict) and isinstance(data.get("reads"), list) and data["reads"]:
            reads = list(data["reads"])
            first = reads[0]
            if isinstance(first, dict) and first.get("link"):
                reads[0] = {**first, "link": ""}
                return {**data, "reads": reads}
            if isinstance(first, TypedRead) and first.link:
                reads[0] = first.model_copy(update={"link": ""})
                return {**data, "reads": reads}
        return data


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
        if f.op == "in":
            raise InvalidRead(f"'in' operator is not supported on boolean field {source}.{f.field}")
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


_CATEGORICAL_VALUE_CUES: dict[tuple[str, str], str] = {
    ("mandatory", "yes"): r"\b(?:mandatory|required|regulatory|statutory|must[- ]?do|safety[- ]?critical|compliance|non[- ]?discretionary)\b",
    ("mandatory", "no"): r"\b(?:optional|discretionary|elective|non[- ]?mandatory|not\s+mandatory|deferrable|unmandatory|non[- ]?regulatory|can\s+be\s+(?:defer\w*|cut))\b",
    ("risk", "high"): r"\b(?:high[- ]?risk|high\b|tier\s*1)\b",
    ("risk", "medium-high"): r"\b(?:medium[- ]?high|med[- ]?high)\b",
    ("risk", "medium"): r"\bmedium\b",
    ("risk", "low"): r"\blow\b",
    ("group", "fixed_equipment"): r"\bfixed\b",
    ("group", "inspection"): r"\b(?:inspect\w*|rbi|nde)\b",
    ("group", "instrumentation"): r"\b(?:instrument\w*|inst\b|controls?|i&c)\b",
    ("group", "operations"): r"\b(?:operat\w*|ops\b)\b",
    ("group", "projects"): r"\b(?:project\w*|capital|tie[- ]?in)\b",
    ("group", "rotating"): r"\brotat\w*\b",
    ("driver", "capital"): r"\b(?:capital|project\w*|tie[- ]?in)\b",
    ("driver", "inspection"): r"\b(?:inspect\w*|rbi|nde)\b",
    ("driver", "operations"): r"\b(?:operat\w*|ops\b)\b",
    ("driver", "regulatory"): r"\b(?:regulat\w*|statutory|compliance|mandatory)\b",
    ("driver", "reliability"): r"\breliab\w*\b",
    ("trade", "boilermaker"): r"\bboiler\w*\b",
    ("trade", "electrician"): r"\belectric\w*\b",
    ("trade", "inspector"): r"\binspect\w*\b",
    ("trade", "inspector_nde"): r"\b(?:inspect\w*|nde)\b",
    ("trade", "instrument_tech"): r"\b(?:instrument\w*|inst\b)\b",
    ("trade", "insulator"): r"\binsulat\w*\b",
    ("trade", "millwright"): r"\bmillwright\w*\b",
    ("trade", "operator"): r"\b(?:operat\w*|ops\b)\b",
    ("trade", "pipefitter"): r"\b(?:pipefit\w*|pipe\b|piping)\b",
    ("trade", "scaffolder"): r"\bscaffold\w*\b",
    ("trade", "welder"): r"\bweld\w*\b",
    ("match", "accepted"): r"\b(?:accept\w*|matched|confirm\w*|verif\w*|resolv\w*)\b",
    ("match", "needs_review"): r"\b(?:review|unmatch\w*|unresolv\w*|pending|needs?\s+review)\b",
    ("status", "review_required"): r"\b(?:pending|review\s+required|awaiting\s+review|unapproved|open|review)\b",
    ("status", "at risk"): r"\b(?:at[- ]?risk(?!\s+(?:iow|excursion|signal|discovery|operating))|delayed|late|slip\w*)\b",
    ("status", "on hand"): r"\b(?:on[- ]?hand|in\s+stock|stock\w*|received|available|staged)\b",
    ("status", "in transit"): r"\b(?:in[- ]?transit|transit|shipping|shipped|en\s+route|on\s+the\s+way)\b",
    ("status", "ordered"): r"\b(?:on\s+order|ordered)\b",
    ("status", "pending"): r"\b(?:pending|open|awaiting|unacknowledged|remaining|outstanding)\b",
    ("status", "acknowledged"): r"\b(?:acknowledg\w*|signed|reviewed)\b",
    ("status", "approved"): r"\b(?:approv\w*)\b",
    ("status", "draft_planned"): r"\b(?:draft|planned)\b",
    ("status", "issued"): r"\bissued\b",
    ("status", "normal"): r"\b(?:normal|ok|healthy|within(?:\s+limits?)?|no\s+excursions?|in\s+range)\b",
    ("status", "no_iow_stream"): r"\b(?:no\s+iow|without\s+(?:an?\s+)?iow|unmonitored|no\s+signal|no\s+stream|missing\s+iow|no\s+operating\s+signal|zero\s+excursion\w*|no\s+excursion\w*)\b",
    ("status", "critical_exceedance"): r"\b(?:critical|excursion\w*|exceed\w*|beyond|alarm\w*|alert\w*|abnormal|out\s+of\s+range|violat\w*|breach\w*|outside|off[- ]?normal|fault|non[- ]?normal|not\s+normal|iow)\b",
    ("status", "standard_exceedance"): r"\b(?:standard|excursion\w*|exceed\w*|beyond|alarm\w*|alert\w*|abnormal|out\s+of\s+range|violat\w*|breach\w*|outside|off[- ]?normal|fault|non[- ]?normal|not\s+normal|iow)\b",
    ("status", "informational_exceedance"): r"\b(?:informational|info|excursion\w*|exceed\w*|alarm\w*|alert\w*|abnormal|violat\w*|breach\w*|iow)\b",
    ("status", "evidence_incomplete"): r"\b(?:incomplete|missing\s+evidence|not\s+ready|unready|pending|open|evidence\s+incomplete)\b",
    ("status", "ready"): r"\b(?:ready|complete(?:d)?|cleared)\b",
    ("status", "candidate"): r"\bcandidate\b",
    ("hazard", "congestion"): r"\b(?:congestion|hazard\w*)\b",
    ("hazard", "heavy_lift"): r"\b(?:heavy[- ]?lift|crane|lift\w*|hazard\w*)\b",
    ("hazard", "radiography"): r"\b(?:radiography|radiation|x[- ]?ray|rt|hazard\w*)\b",
    ("hazard", "work_at_height"): r"\b(?:height|scaffold\w*|fall|hazard\w*)\b",
    ("proposed", "yes"): r"\b(?:propos\w*|suggest\w*|ai)\b",
    ("proposed", "no"): r"\b(?:not\s+propos\w*|non[- ]?propos\w*|exact|deterministic)\b",
    ("downtime", "yes"): r"\b(?:downtime|outage|shutdown|offline)\b",
    ("downtime", "no"): r"\b(?:no\s+downtime|non[- ]?downtime|online|without\s+downtime|not\s+requir\w*\s+downtime)\b",
    ("critical", "yes"): r"\b(?:critical|crit\b)\b",
    ("critical", "no"): r"\b(?:non[- ]?critical|not\s+critical)\b",
    ("rotation", "day"): r"\b(?:day|daytime|days)\b",
    ("rotation", "night"): r"\b(?:night|tonight|overnight|nights)\b",
    ("has_repair", "yes"): r"\b(?:repair\w*|clamp\w*|clip\w*|tr-510)\b",
    ("has_repair", "no"): r"\b(?:no\s+repairs?|without\s+(?:any\s+)?repairs?|non[- ]?repair)\b",
    ("open_repair", "yes"): r"\b(?:open\s+repair\w*|repair\w*|clamp\w*|clip\w*|tr-510)\b",
    ("open_repair", "no"): r"\b(?:closed?\s+repairs?|no\s+open\s+repairs?|without\s+open\s+repairs?|not\s+open)\b",
    ("closed_repair", "yes"): r"\b(?:closed?\s+repair\w*|repair\w*)\b",
    ("closed_repair", "no"): r"\b(?:open\s+repairs?|not\s+closed|unclosed|no\s+closed\s+repairs?)\b",
    ("closed", "yes"): r"\bclosed?\b",
    ("closed", "no"): r"\b(?:open|not\s+closed|unclosed)\b",
    ("late", "yes"): r"\b(?:late|overdue|delayed|behind|(?:after|past)\s+(?:the\s+)?(?:outage|tar|turnaround|need|start))\b",
    ("late", "no"): r"\b(?:on\s+time|not\s+late|early)\b",
    ("long_lead", "yes"): r"\blong[- ]?lead\b",
    ("long_lead", "no"): r"\b(?:not\s+long[- ]?lead|short[- ]?lead|non[- ]?long[- ]?lead)\b",
    ("punchlist", "yes"): r"\b(?:punch\w*\s+(?:complete(?:d)?|closed|done|cleared|signed|ready)|(?:closed|complete(?:d)?|cleared)\s+punch\w*)\b",
    ("punchlist", "no"): r"\b(?:(?:no|without|incomplete|open|pending|outstanding|missing|unclosed)\s+punch\w*|punch\w*\s+(?:incomplete|open|pending|outstanding|not\s+done|not\s+complete(?:d)?|unclosed|missing|remaining|items?))\b",
    ("mechanical", "yes"): r"\b(?:mechanical(?:\s+completion)?\s+(?:complete(?:d)?|done|signed|cleared|ready)|(?:complete(?:d)?|signed)\s+mechanical)\b",
    ("mechanical", "no"): r"\b(?:(?:no|without|incomplete|pending|missing)\s+mechanical|mechanical(?:\s+completion)?\s+(?:incomplete|not\s+complete(?:d)?|pending|open|missing))\b",
    ("blinds", "yes"): r"\b(?:blinds?\s+(?:removed|pulled|cleared|complete(?:d)?|done|signed)|de[- ]?blinded)\b",
    ("blinds", "no"): r"\b(?:(?:no|without|incomplete|open|pending|remaining)\s+blinds?|blinds?\s+(?:incomplete|open|pending|not\s+removed|still\s+installed|remaining|unpulled))\b",
    ("moc", "yes"): r"\b(?:moc\s+(?:closed|complete(?:d)?|approved|cleared|signed|done)|(?:closed|complete(?:d)?|approved)\s+moc)\b",
    ("moc", "no"): r"\b(?:(?:no|without|incomplete|open|pending|missing)\s+moc|moc\s+(?:incomplete|open|pending|not\s+closed|missing|unclosed))\b",
    ("kitting", "kitted"): r"\b(?:kitted|staged|staging|ready)\b",
    ("kitting", "backordered"): r"\b(?:back[- ]?order\w*|missing|not\s+kitt\w*|un[- ]?kitt\w*|not\s+staged)\b",
    ("kitting", "partial"): r"\bpartial\w*\b",
    ("kitting", "substitution pending"): r"\bsubstitut\w*\b",
    ("kind", "isolation"): r"\b(?:isolat\w*|loto|blind\w*)\b",
    ("kind", "loto_isolation"): r"\b(?:isolat\w*|loto|blind\w*)\b",
    ("kind", "heavy_lift"): r"\b(?:heavy[- ]?lift|crane|lift\w*)\b",
    ("kind", "radiography"): r"\b(?:radiography|radiation|x[- ]?ray|rt)\b",
    ("kind", "radiography_exclusion"): r"\b(?:radiography|radiation|x[- ]?ray|rt|exclusion)\b",
    ("kind", "access"): r"\b(?:access|manway|entry|platform)\b",
    ("kind", "laydown"): r"\b(?:laydown|staging|yard)\b",
    ("kind", "scaffold"): r"\bscaffold\w*\b",
    ("kind", "crane"): r"\bcrane\w*\b",
    ("kind", "hot_work"): r"\bhot[- ]?work\b",
    ("kind", "confined_space"): r"\bconfined[- ]?space\b",
    ("kind", "blind_list"): r"\b(?:blind\w*|loto|isolat\w*)\b",
    ("kind", "air_cooler"): r"\b(?:air[- ]?cooler\w*|fin[- ]?fan\w*|cooler\w*)\b",
    ("kind", "compressor"): r"\bcompressor\w*\b",
    ("kind", "heater"): r"\b(?:heater\w*|furnace\w*)\b",
    ("kind", "filter"): r"\b(?:filter\w*|strainer\w*)\b",
    ("kind", "turbine"): r"\bturbine\w*\b",
    ("kind", "exchanger"): r"\b(?:exchanger\w*|heat\s+exchanger)\b",
    ("kind", "vessel"): r"\b(?:vessel\w*|drum\w*)\b",
    ("kind", "column"): r"\b(?:column\w*|tower\w*)\b",
    ("kind", "reactor"): r"\breactor\w*\b",
    ("kind", "pump"): r"\bpump\w*\b",
    ("kind", "valve"): r"\bvalve\w*\b",
    ("kind", "piping"): r"\bpip(?:ing|e)\b",
    ("kind", "mechanical"): r"\bmechanical\b",
    ("kind", "inspection"): r"\binspect\w*\b",
    ("kind", "electrical"): r"\belectric\w*\b",
    ("kind", "instrument"): r"\binstrument\w*\b",
    ("kind", "cleaning"): r"\bclean\w*\b",
    ("direction", "upstream"): r"\b(?:upstream|feed\w*|fed\s+by|flows?\s+from|inlet|before|incoming|prior)\b",
    ("direction", "downstream"): r"\b(?:downstream|feeds?\s+into|flows?\s+to|outlet|after|outgoing|next)\b",
}

_GROUP_CUE = re.compile(
    r"\b(?:by|per|across|each|every|split|breakdown|break\s+down|group(?:ed|ing)?|distribution|"
    r"compare|comparison|versus|vs\.?|"
    r"(?:which|what|top|bottom|highest|lowest|most|least|largest|smallest)\s+(?:[\w-]+\s+){0,2}"
    r"(?:area|areas|zone|zones|trade|trades|craft|crafts|risk|driver|group|originator|"
    r"equipment|tag|tags|asset|assets|vessel|vessels|exchanger|exchangers|reactor|reactors|"
    r"pump|pumps|heater|heaters|tower|towers|column|columns|compressor|compressors|drum|drums|"
    r"shift|shifts|status|kind|kinds|type|types|rotation|cause|causes|downtime))\b",
    re.I,
)
_BY_DIM_CUES: dict[str, str] = {
    "area": r"\b(?:area|areas|zone|zones|location|locations|section|sections)\b",
    "trade": r"\b(?:trade|trades|craft|crafts|discipline|disciplines|crew|crews)\b",
    "risk": r"\b(?:risk|risks|tier|tiers|rbi)\b",
    "group": r"\b(?:group|groups|originator|originators|discipline|disciplines|source\s+group)\b",
    "driver": r"\b(?:driver|drivers)\b",
    "status": r"\b(?:status|statuses|state|states)\b",
    "tag": r"\b(?:tag|tags|equipment|asset|assets)\b",
    "shift": r"\b(?:shift|shifts)\b",
    "day": r"\b(?:day|days)\b",
    "kind": r"\b(?:kind|kinds|type|types|class|classes|category|categories)\b",
    "rotation": r"\b(?:rotation|rotations|day|night)\b",
    "cause": r"\b(?:cause|causes|reason|reasons)\b",
    "downtime": r"\b(?:downtime|outage|shutdown)\b",
    "mandatory": r"\b(?:mandatory|optional|discretionary|type|category)\b",
    "critical": r"\b(?:critical|criticality)\b",
    "match": r"\b(?:match|matching|status)\b",
    "owner": r"\b(?:owner|owners|role|roles)\b",
    "envelope": r"\b(?:envelope|envelopes|isolation)\b",
    "sheet": r"\b(?:sheet|sheets|drawing|drawings|p&id)\b",
    "direction": r"\b(?:direction|directions|upstream|downstream)\b",
    "activity": r"\b(?:activit(?:y|ies)|task|tasks)\b",
    "request": r"\b(?:request|requests|job|jobs|ticket|tickets)\b",
    "has_repair": r"\b(?:repair|repairs)\b",
    "open_repair": r"\b(?:repair|repairs)\b",
    "closed_repair": r"\b(?:repair|repairs)\b",
}
_MEASURE_UNIT_WORDS = re.compile(
    r"\b(?:hours?|hrs?|cost|costs|dollars?|\$|budget|spend|spending|spent|price|prices|money|"
    r"people|person|personnel|workers?|headcount|staff|crews?|days?|weeks?|shifts?|float|excess|"
    r"gap|shortfall|headroom|capacity|excursion|score|probability|effort|labor|labour|man[- ]?hours?)\b",
    re.I,
)
_ASC_CUE = re.compile(
    r"\b(?:asc(?:ending)?|lowest|least|fewest|smallest|shortest|cheapest|lightest|bottom|minimum|min|"
    r"earliest|first|chronological\w*|sequence|in\s+order|start(?:ing)?|by\s+shift|by\s+start|by\s+day|"
    r"slack|tightest|soonest|nearest|closest|next|most\s+negative|worst|behind|overdue|late|float|headroom)\b",
    re.I,
)
_KNOWN_SUBMISSION_MODS = frozenset({
    "high", "low", "medium", "risk", "mandatory", "optional", "discretionary", "active",
    "all", "many", "how", "which", "what", "show", "list", "get", "find", "give", "see",
    "the", "those", "these", "our", "their", "your", "any", "each", "every",
    "open", "inspection", "operations", "projects", "rotating", "fixed", "instrumentation",
    "turnaround", "unit", "area", "total", "work", "pile", "backlog", "number", "count",
    "of", "are", "is", "were", "was", "have", "has", "do", "does", "did", "for", "in",
    "on", "with", "without", "non", "not", "critical", "downtime", "new", "pending", "remaining",
})


def _prior_field_values(last: Context) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    if last.plan:
        for r in last.plan.reads:
            for c in r.where:
                fld, _, val = condition(c)
                for p in val.split(","):
                    pairs.add((fld, p.strip().upper()))
    return pairs


_BOOL_NEG_PREFIX = re.compile(
    r"(?:\b(?:no|not|without|out\s+of|never|excluding|exclude|except|other\s+than|besides|"
    r"aren'?t|isn'?t|weren'?t|don'?t|doesn'?t)\s+(?:any\s+|an?\s+|the\s+)?|\bnon[- ])$",
    re.I,
)
_TEXT_NEG_DIRECT = re.compile(
    r"(?:\b(?:not|except|excluding|exclude|without|other\s+than|outside|besides|"
    r"aren'?t|isn'?t|weren'?t|wasn'?t|don'?t|doesn'?t|haven'?t|hasn'?t|never|neither|nor)\b|"
    r"\bno\b(?!\s+(?:more|less)\s+than\b)|\bnon[- ]$)",
    re.I,
)
_TEXT_NEG_COORD = re.compile(
    r"\b(?:not|except|excluding|exclude|without|other\s+than|outside|neither)\b"
    r"[^.?!;]{0,50}\b(?:and|or|nor)\s+$",
    re.I,
)


def token_polarity(pattern: str, text: str) -> tuple[bool, bool]:
    """Return (has_positive_match, has_negated_match) for regex `pattern` in `text`."""
    q_low = re.sub(r"\s+", " ", text.lower())
    has_pos = False
    has_neg = False
    for m in re.finditer(pattern, q_low, re.I):
        short_pre = re.split(
            r"[.?!;,]|\bbut\b|(?<=slipped )\bwith\b|(?<=slipping )\bwith\b|(?<=delayed )\bwith\b",
            q_low[max(0, m.start() - 36):m.start()],
        )[-1]
        wide_pre = re.split(
            r"[.?!;]|\bbut\b|(?<=slipped )\bwith\b|(?<=slipping )\bwith\b|(?<=delayed )\bwith\b",
            q_low[max(0, m.start() - 64):m.start()],
        )[-1]
        if _TEXT_NEG_DIRECT.search(short_pre) or _TEXT_NEG_COORD.search(wide_pre):
            has_neg = True
        else:
            has_pos = True
    return has_pos, has_neg


def disjunctive_spans(text: str) -> list[tuple[int, int]]:
    """Return exact character spans of disjunctive 'or' operands (ignoring comparator idioms)."""
    masked_or = _OR_IDIOMS.sub(lambda m: " " * len(m.group(0)), text)
    left_bound = re.compile(
        r"[,;.?]|\b(?:are|is|were|was|have|has|that|which|where|having|who|whose|"
        r"and|with|in|for|from|of|by|per|across)\b",
        re.I,
    )
    right_bound = re.compile(
        r"[,;.?]|\b(?:and|by|per|across|with|that|which|where|having|in|"
        r"over|under|above|below|exceed\w*|more\s+than|less\s+than|at\s+least|at\s+most|top|bottom)\b",
        re.I,
    )
    spans: list[tuple[int, int]] = []
    for m_or in re.finditer(r"\bor\b", masked_or, re.I):
        left_words = list(re.finditer(r"\S+", masked_or[:m_or.start()]))
        left_search_end = left_words[-1].start() if left_words else m_or.start()
        l_matches = list(left_bound.finditer(masked_or, 0, left_search_end))
        l_start = l_matches[-1].end() if l_matches else 0
        first_word = re.search(r"\S+", masked_or[m_or.end():])
        search_from = (m_or.end() + first_word.end()) if first_word else m_or.end()
        r_match = right_bound.search(masked_or, search_from)
        r_end = r_match.start() if r_match else len(masked_or)
        spans.append((l_start, r_end))
    return spans


_OR_LEAD_STRIP = re.compile(
    r"^(?:(?:are|is|were|was|in|on|for|of|with|as|the|an?|area|status|risk|trade|craft|"
    r"kind|type|tier|group|driver|shift|kitting|severity|sheet|rotation)\s+){0,3}",
    re.I,
)
_OR_TRAIL_STRIP = re.compile(
    r"(?:\s+(?:risk|tier|status|area|trade|craft|kind|type|shift|group|driver|kitting|severity|rotation|jobs?|orders?|permits?|activities|tasks?|equipment))+$",
    re.I,
)
RELATIVE_SHIFT_RE = re.compile(
    r"\b(?:this|current|next|following|upcoming|coming|previous|prior)\s+shift\b",
    re.I,
)


def _value_cue_pattern(field: str, value: str) -> str:
    val_low = value.strip().lower()
    cue = _CATEGORICAL_VALUE_CUES.get((field, val_low))
    if cue:
        return cue
    camel_split = re.sub(r"([a-z])([A-Z])", r"\1 \2", value.strip()).lower()
    plain = camel_split.replace("_", " ").replace("-", " ")
    escaped = re.escape(plain).replace(r"\ ", r"[- ]?")
    return rf"(?<![A-Za-z0-9_-]){escaped}s?(?![A-Za-z0-9_-])"


def _match_value_at_end(text: str, cues: list[tuple[str, str]]) -> tuple[str, int] | None:
    """Match a field value cue at the end of `text`, returning (canonical_lower_value, start_index)."""
    trimmed = text.rstrip(" ,;:")
    stripped = _OR_TRAIL_STRIP.sub("", trimmed).rstrip(" ,;:")
    candidates = (trimmed, stripped) if stripped != trimmed else (trimmed,)
    best: tuple[str, int] | None = None
    for cand in candidates:
        for val_key, pat in cues:
            for m in re.finditer(pat, cand, re.I):
                if m.end() == len(cand):
                    if best is None or m.start() < best[1]:
                        best = (val_key, m.start())
        if best is not None:
            return best
    return None


def _match_value_at_start(text: str, cues: list[tuple[str, str]]) -> tuple[str, int] | None:
    """Match a field value cue at the start of `text`, returning (canonical_lower_value, end_index)."""
    trimmed = text.lstrip(" ,;:")
    no_verb = re.sub(r"^(?:(?:are|is|were|was|the|an?)\s+){1,2}", "", trimmed, flags=re.I)
    stripped = _OR_LEAD_STRIP.sub("", trimmed)
    candidates = tuple(dict.fromkeys((trimmed, no_verb, stripped)))
    best: tuple[str, int] | None = None
    for cand in candidates:
        for val_key, pat in cues:
            m = re.match(pat, cand, re.I)
            if m is not None:
                if best is None or m.end() > best[1]:
                    best = (val_key, m.end())
        if best is not None:
            return best
    return None


def _is_negated_in_cypher(norm: str, pos: int) -> bool:
    """Return True when `pos` in whitespace-collapsed Cypher is negated by NOT or an enclosing NOT (...)."""
    if re.search(r"\bNOT(?:\s*\()*\s*$", norm[:pos], re.I):
        return True
    depth = 0
    for i in range(pos - 1, -1, -1):
        ch = norm[i]
        if ch == ")":
            depth += 1
        elif ch == "(":
            if depth == 0:
                if re.search(r"\bNOT\s*$", norm[:i], re.I):
                    return True
            else:
                depth -= 1
    return False


def extract_cypher_in_lists(cypher: str) -> list[tuple[str, list[str]]]:
    """Extract positive `alias.field IN [...]` lists from Cypher (ignoring NOT IN and padded/enclosing NOT)."""
    norm = " ".join(cypher.split())
    out: list[tuple[str, list[str]]] = []
    for m in re.finditer(r"\b[A-Za-z_]\w*\.([A-Za-z_]\w*)\s+(?:(NOT)\s+)?IN\s*\[([^\]]*)\]", norm, re.I):
        if m.group(2) is not None or _is_negated_in_cypher(norm, m.start()):
            continue
        field = m.group(1).lower()
        raw_items = m.group(3)
        vals = [
            (im.group(1) if im.group(1) is not None else im.group(2) if im.group(2) is not None else im.group(3)).strip()
            for im in re.finditer(r"'([^']*)'|\"([^\"]*)\"|(-?\d+(?:\.\d+)?)", raw_items)
        ]
        if vals:
            out.append((field, vals))
    return out


def disjunction_covered_by_in(question: str, in_lists: list[tuple[str, list[str]]]) -> bool:
    """Return True only when every disjunctive 'or' in `question` is covered by one field's multi-value IN list."""
    q_low = re.sub(r"\s+", " ", question.lower())
    masked = _OR_IDIOMS.sub(lambda m: " " * len(m.group(0)), q_low)
    or_matches = list(re.finditer(r"\bor\b", masked))
    if not or_matches:
        return False

    prepared: list[tuple[str, list[tuple[str, str]]]] = []
    for field, raw_vals in in_lists:
        dedup: list[str] = []
        seen: set[str] = set()
        for rv in raw_vals:
            cleaned = rv.strip()
            low = cleaned.lower()
            if cleaned and low not in seen:
                seen.add(low)
                dedup.append(cleaned)
        if len(dedup) < 2:
            continue
        cues = [(v.lower(), _value_cue_pattern(field.lower(), v)) for v in dedup]
        prepared.append((field.lower(), cues))
    if not prepared:
        return False

    for m_or in or_matches:
        left_raw = masked[:m_or.start()]
        right_raw = masked[m_or.end():]
        covered = False
        for _field, cues in prepared:
            l_hit = _match_value_at_end(left_raw, cues)
            r_hit = _match_value_at_start(right_raw, cues)
            if not (l_hit and r_hit) or l_hit[0] == r_hit[0]:
                continue
            # Also verify every comma-separated sibling leading into the left disjunct is in this IN list
            # (e.g. "At Risk, Ordered, or In Transit" cannot drop "At Risk").
            prefix = left_raw.rstrip(" ,;:")[:l_hit[1]].rstrip()
            siblings_ok = True
            while prefix.endswith(","):
                prefix_before_comma = prefix[:-1].rstrip()
                sib_hit = _match_value_at_end(prefix_before_comma, cues)
                if sib_hit is None:
                    siblings_ok = False
                    break
                prefix = prefix_before_comma[:sib_hit[1]].rstrip()
            if siblings_ok:
                covered = True
                break
        if not covered:
            return False
    return True


def _is_categorical_grounded(
    field: str,
    norm_val: str,
    op: str,
    question: str,
    prior_pairs: set[tuple[str, str]],
    from_prior: str,
    *,
    is_bool: bool = False,
) -> bool:
    is_neg_op = op in {"!=", "not_in"}
    parts = [p.strip() for p in norm_val.split(",")] if op in {"in", "not_in"} else [norm_val]
    q_low = question.lower()
    # Curated enum fields where strict positive grounding is required to prevent invented subset filters on bare questions.
    _STRICT_ENUM_FIELDS = frozenset({"risk", "group", "driver", "trade", "rotation", "area"})
    # Closed-enum fields whose values are validated against SCHEMA_ENUMS and protected against explicit contradiction.
    _OPEN_SCHEMA_ENUM_FIELDS = frozenset({
        "status", "kitting", "feasibility", "kind", "hazard", "severity", "tier",
        "bucket", "failure", "direction", "issuer", "line", "sheet", "units", "match",
    })
    for part in parts:
        up = part.upper()
        # Only relax for exact inherited (field, value) pairs from the prior turn, never for swapped or negated values.
        if (field, up) in prior_pairs and not is_neg_op:
            continue
        val_low = part.lower()
        # Normalize boolean polarity first so "!= no" is checked identically to "= yes",
        # and "!= yes" is checked identically to "= no".
        eff_val = val_low
        if is_bool and op == "!=" and val_low in {"yes", "no"}:
            eff_val = "no" if val_low == "yes" else "yes"
        # Explicit contradiction guards on closed schema enums (Decision A1: enforce safety/contradiction, not brittle synonyms).
        if not is_bool and field in _OPEN_SCHEMA_ENUM_FIELDS:
            if is_neg_op:
                # Never negate an enum value that appears positively without negation in the question
                # (e.g. "Which reviews are pending?" cannot filter status <> 'pending').
                neg_pat = _CATEGORICAL_VALUE_CUES.get((field, val_low)) or rf"\b{re.escape(val_low.replace('_', ' '))}\b"
                has_p, has_n = token_polarity(neg_pat, q_low)
                if has_p and not has_n:
                    return False
                continue
            if field == "status" and val_low == "at risk" and not is_neg_op:
                # Never move "at-risk IOW excursions" or "discovery risk" onto orders.status='At Risk'.
                if not re.search(
                    r"\b(?:at[- ]?risk(?!\s+(?:iow|excursion|signal|discovery|operating))|delayed|late|slip\w*|overdue)\b",
                    q_low,
                ):
                    return False
            if field == "status" and val_low == "candidate":
                if not re.search(r"\bcandidate\b", q_low):
                    return False
            if field == "status" and val_low == "approved" and not is_neg_op:
                if not re.search(r"\bapprov\w*\b", q_low):
                    return False
            if field == "status" and val_low == "normal" and not is_neg_op:
                if re.search(r"\b(?:excursion\w*|exceed\w*|alarm\w*|alert\w*|abnormal|out\s+of\s+range|violat\w*|breach\w*)\b", q_low) and not re.search(
                    r"\b(?:no\s+excursion\w*|without\s+excursion\w*|normal|within\s+limits?|healthy)\b", q_low
                ):
                    return False
            if field == "kitting" and val_low == "kitted" and not is_neg_op:
                kit_pos, kit_neg = token_polarity(r"\b(?:kitted|staged|staging|ready)\b", q_low)
                if (
                    not kit_pos
                    or kit_neg
                    or re.search(
                        r"\b(?:un[- ]?kitt\w*|back[- ]?order\w*|missing|partial\w*|substitut\w*)\b",
                        q_low,
                    )
                ):
                    return False
            if field == "kitting" and val_low == "backordered" and not is_neg_op:
                if not re.search(r"\b(?:back[- ]?order\w*|missing|not\s+(?:yet\s+)?(?:kitt\w*|staged)|un[- ]?kitt\w*)\b", q_low):
                    return False
            if field == "kitting" and val_low == "partial" and not is_neg_op:
                if not re.search(r"\bpartial\w*\b", q_low):
                    return False
            if field == "kitting" and val_low == "substitution pending" and not is_neg_op:
                if not re.search(r"\bsubstitut\w*\b", q_low):
                    return False
            if field == "match" and val_low == "accepted" and not is_neg_op:
                if re.search(r"\b(?:needs?\s+review|unmatch\w*|unresolv\w*|pending\s+review)\b", q_low) and not re.search(
                    r"\b(?:accept\w*|matched|confirm\w*|verif\w*|resolv\w*)\b", q_low
                ):
                    return False
            if field == "match" and val_low == "needs_review" and not is_neg_op:
                if re.search(r"\b(?:accept\w*|confirm\w*|verif\w*)\b", q_low) and not re.search(
                    r"\b(?:review|unmatch\w*|unresolv\w*|pending|not\s+(?:accept\w*|confirm\w*|verif\w*))\b", q_low
                ):
                    return False
            if field == "direction" and val_low == "upstream" and not is_neg_op:
                if re.search(r"\bdownstream\b", q_low) and not re.search(r"\b(?:upstream|feed\w*|fed\s+by|inlet|before|incoming)\b", q_low):
                    return False
            if field == "direction" and val_low == "downstream" and not is_neg_op:
                if re.search(r"\bupstream\b", q_low) and not re.search(r"\b(?:downstream|feeds?\s+into|flows?\s+to|outlet|after|outgoing)\b", q_low):
                    return False
            continue
        cue = _CATEGORICAL_VALUE_CUES.get((field, eff_val))
        if cue:
            if is_bool:
                m_pos = re.search(cue, q_low, re.I)
                if m_pos:
                    if eff_val == "yes":
                        neg_cue = _CATEGORICAL_VALUE_CUES.get((field, "no"))
                        if neg_cue and re.search(neg_cue, q_low, re.I):
                            return False
                        prefix_before = q_low[max(0, m_pos.start() - 20):m_pos.start()]
                        if _BOOL_NEG_PREFIX.search(prefix_before):
                            return False
                    elif eff_val == "no":
                        # Mirror check: reject flipping an unnegated positive boolean ("how many are closed?",
                        # "which orders arrive late?") to effective "no".
                        pos_cue = _CATEGORICAL_VALUE_CUES.get((field, "yes"))
                        if pos_cue:
                            for pm in re.finditer(pos_cue, q_low, re.I):
                                p_before = q_low[max(0, pm.start() - 20):pm.start()]
                                if not _BOOL_NEG_PREFIX.search(p_before):
                                    return False
                    continue
            else:
                has_pos, has_neg = token_polarity(cue, q_low)
                if has_pos or has_neg:
                    if is_neg_op:
                        if has_neg:
                            continue
                        return False
                    if has_pos:
                        continue
                    return False
                # For binary/complement enums (e.g. match in {accepted, needs_review}, reviews.status in {approved, review_required},
                # signals.status != normal for excursions, orders.kitting != Kitted for unkitted/pending/backordered),
                # != value_A is logically equivalent to the complement value(s).
                if is_neg_op:
                    _binary_complement = {
                        ("match", "accepted"): "needs_review",
                        ("match", "needs_review"): "accepted",
                        ("status", "approved"): "review_required",
                        ("status", "review_required"): "approved",
                        ("status", "normal"): "critical_exceedance",
                        ("status", "ready"): "evidence_incomplete",
                        ("status", "evidence_incomplete"): "ready",
                        ("kitting", "kitted"): "backordered",
                        ("kitting", "backordered"): "kitted",
                    }
                    comp_val = _binary_complement.get((field, val_low))
                    comp_cue = _CATEGORICAL_VALUE_CUES.get((field, comp_val)) if comp_val else None
                    if comp_cue and token_polarity(comp_cue, q_low)[0]:
                        continue
                    if field == "kitting" and val_low == "kitted" and re.search(
                        r"\b(?:not\s+(?:yet\s+)?(?:kitt\w*|staged|ready)|un[- ]?kitt\w*|unprepared|awaiting|outstanding|open|short|missing|"
                        r"incomplete|pending|back[- ]?order\w*|partial\w*|substitut\w*|need\w*\s+kit\w*|still\s+waiting)\b",
                        q_low,
                    ):
                        continue
        # Fallback for uncurated enums (e.g. CamelCase WorkKind, failure codes): exact token or split words in question.
        if not cue and not is_bool and val_low not in {"yes", "no"}:
            camel_split = re.sub(r"([a-z])([A-Z])", r"\1 \2", part).lower()
            plain = camel_split.replace("_", " ").replace("-", " ")
            tokens = [t for t in plain.split() if len(t) >= 3]
            if plain:
                has_pos, has_neg = token_polarity(rf"\b{re.escape(plain)}\b", q_low)
                if has_pos or has_neg:
                    if is_neg_op:
                        if has_neg:
                            continue
                        return False
                    if has_pos:
                        continue
                    return False
            if tokens and all(re.search(rf"\b{re.escape(t[:5])}", q_low) for t in tokens):
                has_pos, has_neg = token_polarity(rf"\b{re.escape(tokens[0][:5])}", q_low)
                if (is_neg_op and has_neg) or (not is_neg_op and has_pos):
                    continue
                return False
        return False
    return True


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
    from_prior: str = "none",
) -> list[str]:
    clauses: list[str] = []
    entity_fields = ENTITY_ID_FIELDS.get(source, frozenset())
    enum_fields = SCHEMA_ENUMS.get(source, {})
    q_upper = question.upper()
    allow_prior = from_prior != "none"
    prior_vals = _prior_referenced_values(last) if allow_prior else set()
    prior_pairs = _prior_field_values(last) if allow_prior else set()
    refers_selected = bool(re.search(r"\b(?:this|selected|current|here)\b", question, re.I))
    for f in filters:
        if f.field not in allowed_fields:
            raise InvalidRead(f"Unknown field {f.field!r} on {source}")
        if f.op == "in":
            in_parts = [p.strip() for p in str(f.value).split(",") if p.strip()]
            if len(in_parts) == 1:
                f = f.model_copy(update={"op": "=", "value": in_parts[0]})
        if source == "repairs" and f.field == "condition" and str(f.value).strip().lower() in {"temporary", "temp"}:
            raise InvalidRead(
                "All records in 'repairs' are temporary repairs; filter closed=no for open repairs instead of condition='temporary'."
            )
        if f.op in {">", ">=", "<", "<="} and f.field not in numeric_fields:
            raise InvalidRead(f"Numeric comparator {f.op} is invalid on non-numeric field {source}.{f.field}")
        norm_val = _normalize_filter_value(source, f)
        if f.field == "area":
            candidates = [p.strip() for p in norm_val.split(",")] if f.op == "in" else [norm_val]
            for cand in candidates:
                up = cand.upper()
                if up not in q_upper and up not in prior_vals:
                    raise InvalidRead(f"Ungrounded area filter {cand!r} does not appear in question or prior context")
        elif f.field in entity_fields:
            authorized = _authorized_values(evidence, source, f.field)
            candidates = [p.strip() for p in norm_val.split(",")] if f.op == "in" else [norm_val]
            for cand in candidates:
                up = cand.upper()
                if up not in authorized:
                    raise InvalidRead(f"Unknown {f.field} value {cand!r} on {source}")
                # Entity IDs must trace to the user's question, explicit selected-equipment reference, or active from_prior.
                in_q = up in q_upper
                in_sel = bool(selected_tag and up == selected_tag.upper() and refers_selected)
                in_prior = up in prior_vals
                if not (in_q or in_sel or in_prior):
                    raise InvalidRead(f"Ungrounded entity identifier {cand!r} does not appear in question or context")
                if in_q:
                    has_pos, has_neg = token_polarity(
                        rf"(?<![A-Za-z0-9_-]){re.escape(cand.lower())}(?![A-Za-z0-9_-])",
                        question,
                    )
                    if f.op == "!=" and not has_neg:
                        raise InvalidRead(f"Negated entity filter {f.field}!={cand!r} is not negated in the question")
                    if f.op in {"=", "in"} and has_neg and not has_pos:
                        raise InvalidRead(
                            f"Positive entity filter {f.field}{f.op}{cand!r} contradicts negated entity in the question"
                        )
                elif f.op == "!=" and not _TEXT_NEG_DIRECT.search(question):
                    raise InvalidRead(f"Negated entity filter {f.field}!={cand!r} is not negated in the question")
        elif f.field in enum_fields:
            if not _is_categorical_grounded(
                f.field, norm_val, f.op, question, prior_pairs, from_prior,
                is_bool=(enum_fields[f.field] == _BOOL),
            ):
                raise InvalidRead(
                    f"Ungrounded filter {f.field}{f.op}{norm_val} does not trace to the question or prior context"
                )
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
    prior_num_clauses: set[tuple[str, str, float]] | None = None,
    allow_partial_branch: bool = False,
) -> None:
    """Verify every number, unit, stated size, and comparator direction in the question is bound."""
    normalized_q = question.replace("\u2019", "'").replace("\u2018", "'").replace("\u02bc", "'")
    cleaned = _ID_TOKEN.sub(" ", normalized_q)
    # Collect explicit rank-limit and row-limit numbers named in the question so default limit=8
    # can never absorb a dropped filter, and rank limits ("top 5") require ranking semantics.
    question_rank_limits: set[int] = set()
    question_row_limits: set[int] = set()
    for m in _RANK_LIMIT.finditer(cleaned):
        tok = m.group("n").lower()
        n = _SPELLED_NUMBERS.get(tok) if tok in _SPELLED_NUMBERS else int(tok)
        if n is not None:
            question_rank_limits.add(n)
            question_row_limits.add(n)
    for m in _ROW_LIMIT_PHRASE.finditer(cleaned):
        question_row_limits.add(int(m.group("n")))

    plan_filter_nums: list[tuple[str, str, float]] = []
    plan_filter_read_idxs: list[int] = []
    plan_ranked_reads: list[TypedRead] = []
    plan_limits: set[int] = set()
    plan_sizes: set[int] = set()
    for r_idx, tr in enumerate(typed_plan.reads):
        if tr.selection_mode in {"top", "bottom"} or bool(tr.rank_by):
            plan_ranked_reads.append(tr)
            if tr.limit in question_row_limits:
                plan_limits.add(tr.limit)
        elif tr.op == "list" and tr.limit in question_row_limits:
            plan_limits.add(tr.limit)
        if tr.expected_subject_size is not None:
            plan_sizes.add(tr.expected_subject_size)
        for f in tr.where:
            if f.op == "in":
                for part in str(f.value).split(","):
                    p = part.strip()
                    try:
                        plan_filter_nums.append((f.field, f.op, float(p)))
                        plan_filter_read_idxs.append(r_idx)
                    except ValueError:
                        pass
            else:
                raw = str(f.value).replace(",", "").strip()
                try:
                    plan_filter_nums.append((f.field, f.op, float(raw)))
                    plan_filter_read_idxs.append(r_idx)
                except ValueError:
                    pass

    # Compute exact character spans of disjunctive 'or' operands so ONLY tokens inside an 'or' branch
    # may be omitted on one side of a clarification; numbers/comparators/limits outside 'or' MUST still bind.
    disj_spans = disjunctive_spans(cleaned) if allow_partial_branch else []

    def _in_disj(pos: int) -> bool:
        return allow_partial_branch and any(s <= pos < e for s, e in disj_spans)

    # 1. Rank limits (digits or spelled numbers like "top three") must bind strictly to explicitly ranked reads
    #    (selection_mode in {'top', 'bottom'} or rank_by set) AND match any measure named after "by <measure>".
    all_num_fields: set[str] = set(source_num_fields or ())
    if not all_num_fields:
        all_num_fields = {fld for fld, _, _ in plan_filter_nums}
    rank_measure_hints: dict[str, tuple[str, ...]] = {
        **{k: v for k, v in _FIELD_HINTS.items() if k not in {"shift", "start", "finish"}},
        "gap": ("gap", "shortfall", "deficit"),
        "headroom": ("headroom", "spare capacity"),
        "excess": ("excess", "overload"),
        "excursion_hours": ("excursion", "excursion hours"),
        "variance_cost": ("cost variance", "cost overrun"),
    }
    def _eff_order(tr: TypedRead) -> str:
        if tr.selection_mode == "top":
            return "desc"
        if tr.selection_mode == "bottom":
            return "asc"
        return tr.order

    matched_rank_read_idxs: set[int] = set()
    for m in _RANK_LIMIT.finditer(cleaned):
        if _in_disj(m.start()):
            continue
        tok = m.group("n").lower()
        n = _SPELLED_NUMBERS.get(tok) if tok in _SPELLED_NUMBERS else int(tok)
        if n is None:
            continue
        matching_ranked = [(i, tr) for i, tr in enumerate(plan_ranked_reads) if tr.limit == n]
        if not matching_ranked:
            raise InvalidRead(f"Grounded rank limit {n} must bind to an explicitly ranked read (top/bottom or rank_by)")
        rank_word = m.group(0).split()[0].lower()
        if rank_word in {"bottom", "lowest", "last"}:
            dir_matched = [(i, tr) for i, tr in matching_ranked if _eff_order(tr) == "asc"]
            if not dir_matched:
                raise InvalidRead(f"Bottom/lowest rank limit {n} requires effective ascending order")
            matching_ranked = dir_matched
        elif rank_word in {"top", "highest", "first"}:
            dir_matched = [(i, tr) for i, tr in matching_ranked if _eff_order(tr) == "desc"]
            if not dir_matched:
                raise InvalidRead(f"Top/highest/first rank limit {n} requires effective descending order")
            matching_ranked = dir_matched
        clause_after = re.split(r"[,;.?]|\b(?:and|or|but|where|that|which)\b", cleaned[m.end():], maxsplit=1, flags=re.I)[0]
        m_by = re.search(r"\bby\s+([a-z][a-z0-9_ -]{0,32})", clause_after, re.I)
        if m_by:
            by_phrase = m_by.group(1).strip().lower()
            matched_measures: set[str] = set()
            best_len = 0
            for fld, hints in rank_measure_hints.items():
                for h in hints:
                    if h == "$":
                        continue
                    if re.match(rf"^(?:total\s+|estimated\s+|direct\s+)?{re.escape(h)}\b", by_phrase):
                        if len(h) > best_len:
                            best_len = len(h)
                            matched_measures = {fld}
                        elif len(h) == best_len:
                            matched_measures.add(fld)
            if matched_measures:
                meas_matched = [
                    (i, tr)
                    for i, tr in matching_ranked
                    if (tr.measure in matched_measures or tr.rank_by in matched_measures)
                ]
                if not meas_matched:
                    raise InvalidRead(
                        f"Rank limit {n} requested 'by {by_phrase}' ({sorted(matched_measures)}), "
                        f"which does not match plan measure/rank_by"
                    )
                matching_ranked = meas_matched
        for i, _ in matching_ranked:
            matched_rank_read_idxs.add(i)
    for i, tr in enumerate(plan_ranked_reads):
        if tr.limit in question_rank_limits and i not in matched_rank_read_idxs:
            raise InvalidRead(
                f"Ranked read with limit {tr.limit} and effective order {_eff_order(tr)!r} "
                f"does not match any rank phrase in the question"
            )

    # 2. Stated population sizes ("all 200 jobs", "all 46 jobs in 510-C") ALWAYS bind to expected_subject_size,
    #    even on disjunctive clarification options, and cannot be dropped by sibling unlinked aggregation reads.
    whole_plant_comp = bool(
        re.search(
            r"\b(?:share\s+of|percent(?:age)?\s+of|%\s+of|proportion\s+of|fraction\s+of|ratio|"
            r"compared\s+to\s+(?:the\s+)?(?:whole|entire|overall|all|unit|plant|total)|"
            r"vs\.?\s+(?:the\s+)?(?:whole|entire|overall|all|unit|plant|total)|"
            r"out\s+of\s+(?:the\s+)?(?:total|all|unit|plant)|rest\s+of\s+(?:the\s+)?(?:unit|plant)|"
            r"other\s+areas?)\b",
            question,
            re.I,
        )
    )
    stated_sizes: list[int] = []
    for m in _STATED_SIZE.finditer(cleaned):
        stated_n = int(m.group("n"))
        stated_sizes.append(stated_n)
        if stated_n not in plan_sizes:
            raise InvalidRead(f"Stated population size {stated_n} must be checked via expected_subject_size")
    if len(stated_sizes) == 1 and not whole_plant_comp:
        sole_size = stated_sizes[0]
        sized_sources = {tr.source for tr in typed_plan.reads if tr.expected_subject_size == sole_size}
        for tr in typed_plan.reads:
            if not tr.link and tr.source in sized_sources and tr.expected_subject_size != sole_size:
                raise InvalidRead(
                    f"Unlinked {tr.op} read on {tr.source!r} dropped stated population size {sole_size}"
                )

    # 3. Quantities with units ("exceed 1000 hours", "$500,000", "500k", "1.5 million", "500 thousand dollars")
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
        if not matched_any and not _in_disj(m.start()):
            if not (abs(val - round(val)) < 1e-6 and int(round(val)) in plan_sizes):
                raise InvalidRead(f"Grounded quantity {val} {unit} was dropped from plan")

    # 4. Exact comparator operator mapping (negated & postfix phrases first; two-pass field-aware binding;
    #    negation window enforced on every non-negated match; fail closed on ungrounded filters).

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
            raw_comps.append((m.start(), m.end(), want_op, val, comp_unit))

    # Collect row-limit spans and remaining unit/bare spans up front so prev_end reflects EVERY earlier numeric span.
    row_limit_spans: list[tuple[int, int]] = []
    for m in _ROW_LIMIT_PHRASE.finditer(cleaned):
        if any(s <= m.start() < e for s, e in matched_comp_spans):
            continue
        same_clause = _clause_prefix(m.start())
        if _nearest_field_hint(same_clause, all_num_fields) is not None and m.group(0).lower().startswith("up to"):
            continue
        if not _in_disj(m.start()):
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
    # Track consumption strictly per read so two reads on the same population can share a question predicate,
    # while within a single read every comparator/number binds one-to-one.
    consumed_per_read: dict[int, set[int]] = {i: set() for i in range(len(typed_plan.reads))}
    for require_hint in (True, False):
        for comp_start, want_op, val, comp_unit, hint_fld in parsed_comps:
            if (hint_fld is not None) != require_hint:
                continue
            matched_any_read = False
            for r_idx in range(len(typed_plan.reads)):
                candidates = [
                    (idx, fld, op)
                    for idx, (fld, op, fval) in enumerate(plan_filter_nums)
                    if plan_filter_read_idxs[idx] == r_idx
                    and idx not in consumed_per_read[r_idx]
                    and abs(fval - val) < 1e-4
                    and (comp_unit is None or _unit_compatible(comp_unit, fld))
                ]
                if not candidates:
                    continue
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
                consumed_per_read[r_idx].add(chosen[0])
                matched_any_read = True
            if not matched_any_read and not _in_disj(comp_start):
                raise InvalidRead(f"Comparator phrase {want_op} {val} was dropped from plan filters")

    # Fail closed: every inequality filter (>, >=, <, <=) in the plan MUST be grounded by a matched comparator phrase
    # (except un-negated implicit > 0 / < 0 domain predicates on trades.gap, overload.excess, history.variance_*, activities.slip).
    oc_gap_pos, oc_gap_neg = token_polarity(
        r"\b(?:over\s+capacity|above\s+capacity|exceed(?:s|ing)?\s+(?:capacity|available)|shortfall|deficit|shortage|"
        r"understaff\w*|bottleneck|constrain\w*|gap|overload\w*|insufficient|lack\w*|more\s+hours\s+than\s+capacity)\b",
        question,
    )
    oc_exc_pos, oc_exc_neg = token_polarity(
        r"\b(?:overload(?:ed|s)?|over\s+capacity|above\s+capacity|exceed(?:s|ing)?\s+capacity|shortage|deficit|bottleneck)\b",
        question,
    )
    overrun_pos, overrun_neg = token_polarity(
        r"\b(?:overrun\w*|overran|over\s+plan|over\s+budget|over\s+estimate|exceed(?:ed|s|ing)?\s+(?:plan(?:ned)?|budget|estimate)|"
        r"more\s+than\s+(?:planned|estimated)|above\s+(?:plan(?:ned)?|estimate)|higher\s+than\s+(?:planned|estimated)|"
        r"went\s+over|cost\s+more|took\s+longer|positive\s+variance)\b",
        question,
    )
    underrun_pos, underrun_neg = token_polarity(
        r"\b(?:underrun\w*|under\s+plan|under\s+budget|under\s+estimate|below\s+(?:plan(?:ned)?|estimate)|"
        r"less\s+than\s+(?:planned|estimated)|lower\s+than\s+(?:planned|estimated)|negative\s+variance)\b",
        question,
    )
    slip_pos, slip_neg = token_polarity(
        r"\b(?:slip(?:ped|ping|s)?|behind\s+schedule|late|delayed)\b",
        question,
    )
    exc_pos, exc_neg = token_polarity(
        r"\b(?:excursion\w*|exceed\w*|alarm\w*|alert\w*|abnormal|out\s+of\s+range|violat\w*|breach\w*|outside|off[- ]?normal|iow)\b",
        question,
    )
    slack_late_pos, slack_late_neg = token_polarity(
        r"\b(?:late|overdue|delayed|behind|negative(?:\s+slack)?|slip\w*|at[- ]?risk|missed|miss\s+the|"
        r"cannot\s+arrive|won'?t\s+arrive|arrive\s+after|(?:after|past)\s+(?:the\s+)?(?:outage|tar|turnaround|start))\b",
        question,
    )
    slack_ok_pos, slack_ok_neg = token_polarity(
        r"\b(?:on\s+time|ahead|positive\s+slack|before\s+(?:the\s+)?(?:outage|turnaround|start))\b",
        question,
    )
    zero_float_pos, zero_float_neg = token_polarity(
        r"\b(?:zero\s+float|no\s+float|critical(?:\s+path)?)\b",
        question,
    )
    pos_float_pos, pos_float_neg = token_polarity(
        r"\b(?:non[- ]?critical|positive\s+float|spare\s+float|with\s+float|has\s+float|have\s+float)\b",
        question,
    )
    headroom_pos, headroom_neg = token_polarity(
        r"\b(?:headroom|spare\s+capacity|available\s+capacity)\b",
        question,
    )
    _ZERO_LTE_RE = re.compile(
        rf"\b(?:at\s+most|up\s+to|at\s+or\s+below|(?:a\s+)?maximum(?:\s+of)?|{_NEG_PREFIX}{_GT_WORDS})\s+zero\b|"
        r"\bzero\s+(?:[a-z]+\s+)?or\s+(?:less|fewer|lower)\b",
        re.I,
    )
    _ZERO_GTE_RE = re.compile(
        rf"\b(?:at\s+least|at\s+or\s+above|(?:a\s+)?minimum(?:\s+of)?|{_NEG_PREFIX}{_LT_WORDS})\s+zero\b|"
        r"\bzero\s+(?:[a-z]+\s+)?or\s+(?:more|greater|higher)\b",
        re.I,
    )
    _ZERO_GT_RE = re.compile(rf"\b(?:{_GT_WORDS}\s+zero|non[- ]?zero|positive)\b", re.I)
    _ZERO_LT_RE = re.compile(rf"\b(?:{_LT_WORDS}\s+zero|negative)\b", re.I)
    _ZERO_EQ_PAT = r"\bzero\b"
    _NON_ZERO_PAT = r"\bnon[- ]?zero\b"
    _q_norm = re.sub(r"\s+", " ", question)
    _q_clauses = [
        c.strip()
        for c in re.split(
            r"[,;.?]|\b(?:and|but|while|whereas)\b|"
            r"(?<!\bat )(?<!\bzero )\bor\b(?!\s+(?:less|fewer|lower|more|greater|higher|below|above)\b)",
            _q_norm,
            flags=re.I,
        )
        if c.strip()
    ]
    _zero_field_hints: dict[str, tuple[str, ...]] = {
        **_FIELD_HINTS,
        "gap": ("gap", "shortfall", "deficit", "capacity"),
        "excess": ("excess", "overload", "capacity"),
        "headroom": ("headroom", "spare capacity", "available capacity"),
        "slip": ("slip", "slipped", "slipping"),
        "excursion_hours": ("excursion", "excursions"),
        "variance_cost": ("variance", "overrun", "underrun", "cost"),
        "balance_hours": ("balance", "hours"),
        "balance_cost": ("balance", "cost"),
        "probability": ("probability", "chance", "likelihood"),
    }

    def _clause_mentions_field(clause: str, fld: str) -> bool:
        cl = clause.lower()
        hints = _zero_field_hints.get(fld, (fld.replace("_", " "),))
        return any(
            (h in cl if h == "$" else bool(re.search(rf"\b{re.escape(h)}s?\b", cl)))
            for h in hints
        )

    def _field_zero_ops(fld: str) -> set[str]:
        """Classify zero-comparator phrases in clauses mentioning `fld` in strict precedence order."""
        ops: set[str] = set()
        for cl in _q_clauses:
            if not _clause_mentions_field(cl, fld):
                continue
            rem = cl
            for z_re, z_op in ((_ZERO_LTE_RE, "<="), (_ZERO_GTE_RE, ">=")):
                matched_any = False
                for zm in z_re.finditer(rem):
                    matched_any = True
                    if not re.match(_NEG_PREFIX, zm.group(0), re.I):
                        pre_w = " ".join(re.findall(r"[A-Za-z']+", rem[:zm.start()])[-4:])
                        if _NEG_TOKEN.search(pre_w):
                            continue
                    ops.add(z_op)
                if matched_any:
                    rem = z_re.sub(" ", rem)
            pos_gt, neg_gt = token_polarity(_ZERO_GT_RE.pattern, rem)
            if pos_gt and not neg_gt:
                ops.add(">")
                if re.search(_NON_ZERO_PAT, rem, re.I):
                    ops.add("!=")
            rem = _ZERO_GT_RE.sub(" ", rem)
            pos_lt, neg_lt = token_polarity(_ZERO_LT_RE.pattern, rem)
            if pos_lt and not neg_lt:
                ops.add("<")
            rem = _ZERO_LT_RE.sub(" ", rem)
            pos_eq, neg_eq = token_polarity(_ZERO_EQ_PAT, rem)
            if pos_eq and not neg_eq:
                ops.add("=")
            elif neg_eq and not pos_eq:
                ops.add("!=")
        return ops

    plan_sources = {tr.source for tr in typed_plan.reads}
    allow_gap_gt0 = oc_gap_pos and not oc_gap_neg and "trades" in plan_sources
    allow_gap_eq0 = oc_gap_neg and not oc_gap_pos and "trades" in plan_sources
    allow_exc_gt0 = oc_exc_pos and not oc_exc_neg and "overload" in plan_sources
    allow_var_gt0 = overrun_pos and not overrun_neg and "history" in plan_sources
    allow_var_lt0 = underrun_pos and not underrun_neg and "history" in plan_sources
    allow_slip_gt0 = slip_pos and not slip_neg and "activities" in plan_sources
    allow_exch_gt0 = exc_pos and not exc_neg and "signals" in plan_sources
    allow_exch_eq0 = (exc_neg or bool(re.search(r"\b(?:normal|no\s+excursion\w*|without\s+excursion\w*)\b", question, re.I))) and "signals" in plan_sources
    allow_slack_lt0 = slack_late_pos and not slack_late_neg and "orders" in plan_sources
    allow_slack_ge0 = slack_ok_pos and not slack_ok_neg and "orders" in plan_sources
    allow_float_eq0 = zero_float_pos and not zero_float_neg and "activities" in plan_sources
    allow_float_gt0 = pos_float_pos and not pos_float_neg and "activities" in plan_sources
    allow_headroom_gt0 = headroom_pos and not headroom_neg and "trades" in plan_sources
    allow_headroom_eq0 = headroom_neg and not headroom_pos and "trades" in plan_sources

    _ZERO_COMPARABLE_FIELDS = frozenset({
        "gap", "excess", "headroom", "variance_hours", "variance_cost",
        "balance_hours", "balance_cost", "slip", "float_hours", "excursion_hours",
        "slack_days", "hours", "cost", "people", "probability", "score",
    })

    def _is_implicit_over_cap_gt0(fld: str, op: str, fval: float) -> bool:
        if abs(fval) >= 1e-6:
            return False
        fld_ops = _field_zero_ops(fld)
        if fld not in _ZERO_COMPARABLE_FIELDS:
            return op == "=" and "=" in fld_ops
        # Contradiction guards: never flip explicit negations on zero-threshold predicates.
        if fld == "gap" and op == ">" and oc_gap_neg and not oc_gap_pos:
            return False
        if fld == "excess" and op == ">" and oc_exc_neg and not oc_exc_pos:
            return False
        if fld == "headroom" and op == ">" and headroom_neg and not headroom_pos:
            return False
        if fld == "slip" and op == ">" and slip_neg and not slip_pos:
            return False
        if fld in {"variance_hours", "variance_cost"} and op == ">" and overrun_neg and not overrun_pos:
            return False
        if fld in {"variance_hours", "variance_cost"} and op == "<" and underrun_neg and not underrun_pos:
            return False
        if fld == "slack_days" and op == "<" and slack_late_neg and not slack_late_pos:
            return False
        if fld == "excursion_hours" and op == ">" and exc_neg and not exc_pos:
            return False
        if fld == "float_hours" and op == "=" and zero_float_neg and not zero_float_pos:
            return False
        if fld == "float_hours" and op == ">" and pos_float_neg and not pos_float_pos:
            return False
        # Require a matching domain cue or precedence-parsed field-scoped zero comparator.
        if op in fld_ops:
            return True
        if fld == "gap":
            if op == ">":
                return allow_gap_gt0
            if op in {"=", "<="}:
                return allow_gap_eq0
            return False
        if fld == "excess":
            return op == ">" and allow_exc_gt0
        if fld in {"variance_hours", "variance_cost", "balance_hours", "balance_cost"}:
            if op == ">":
                return allow_var_gt0
            if op == "<":
                return allow_var_lt0
            return False
        if fld == "slip":
            return op == ">" and allow_slip_gt0
        if fld == "excursion_hours":
            if op == ">":
                return allow_exch_gt0
            if op == "=":
                return allow_exch_eq0
            return False
        if fld == "slack_days":
            if op == "<":
                return allow_slack_lt0
            if op in {">=", ">"}:
                return allow_slack_ge0
            return False
        if fld == "float_hours":
            if op == "=":
                return allow_float_eq0
            if op == ">":
                return allow_float_gt0
            return False
        if fld == "headroom":
            if op == ">":
                return allow_headroom_gt0
            if op == "=":
                return allow_headroom_eq0
            return False
        return False

    for idx, (fld, op, fval) in enumerate(plan_filter_nums):
        r_idx = plan_filter_read_idxs[idx]
        if op in {">", ">=", "<", "<="} and idx not in consumed_per_read[r_idx]:
            if _is_implicit_over_cap_gt0(fld, op, fval):
                continue
            if typed_plan.reads[r_idx].from_prior != "none" and prior_num_clauses and any(
                pf == fld and pop == op and abs(pv - fval) < 1e-4 for pf, pop, pv in prior_num_clauses
            ):
                continue
            raise InvalidRead(
                f"Inequality filter {fld} {op} {fval} is not grounded by a recognized comparator phrase in the question."
            )

    # 5. Consume remaining non-comparator unit quantities AND bare numbers one-to-one per read with field-hint binding.
    bare_consumed_per_read: dict[int, set[int]] = {r: set(idxs) for r, idxs in consumed_per_read.items()}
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
        matched_any_read = False
        for r_idx in range(len(typed_plan.reads)):
            match_idx = next(
                (
                    idx
                    for idx, (fld, op, fval) in enumerate(plan_filter_nums)
                    if plan_filter_read_idxs[idx] == r_idx
                    and idx not in bare_consumed_per_read[r_idx]
                    and op in {"=", "!=", "in"}
                    and abs(fval - val) < 1e-4
                    and _unit_compatible(unit, fld)
                    and (eq_hint is None or fld == eq_hint)
                ),
                None,
            )
            if match_idx is not None:
                bare_consumed_per_read[r_idx].add(match_idx)
                matched_any_read = True
        if not matched_any_read and not _in_disj(m.start()) and not (
            abs(val - round(val)) < 1e-6 and int(round(val)) in plan_sizes
        ):
            raise InvalidRead(f"Grounded quantity {val} {unit} was dropped or misbound in plan")
    for m in raw_bare_matches:
        val = _parse_float(m.group(0))
        prev_end = max((e for e in all_span_ends if e <= m.start()), default=0)
        clause_prefix = _clause_prefix(m.start(), prev_end)
        bare_hint = _nearest_field_hint(clause_prefix, all_num_fields) or _post_field_hint(cleaned[m.end():], all_num_fields)
        matched_any_read = False
        for r_idx in range(len(typed_plan.reads)):
            match_idx = next(
                (
                    idx
                    for idx, (fld, op, fval) in enumerate(plan_filter_nums)
                    if plan_filter_read_idxs[idx] == r_idx
                    and idx not in bare_consumed_per_read[r_idx]
                    and op in {"=", "!=", "in"}
                    and abs(fval - val) < 1e-4
                    and (bare_hint is None or fld == bare_hint)
                ),
                None,
            )
            if match_idx is not None:
                bare_consumed_per_read[r_idx].add(match_idx)
                matched_any_read = True
        if matched_any_read:
            continue
        int_val = int(round(val)) if abs(val - round(val)) < 1e-6 else None
        if int_val is not None and int_val in plan_sizes:
            continue
        if not _in_disj(m.start()):
            raise InvalidRead(f"Bare number {m.group(0)} in question was not bound in plan")

    # 5b. Reverse numeric grounding: EVERY numeric filter in the plan (including =, !=, and in) must be consumed
    #     one-to-one per read by a distinct question comparator/number or an exact inherited prior filter
    #     (except implicit zero-threshold domain predicates).
    prior_clause_pools: dict[int, list[tuple[str, str, float]]] = {}
    prior_val_pools: dict[int, list[float]] = {}
    for idx, (fld, op, fval) in enumerate(plan_filter_nums):
        r_idx = plan_filter_read_idxs[idx]
        if idx in bare_consumed_per_read[r_idx]:
            continue
        if _is_implicit_over_cap_gt0(fld, op, fval):
            continue
        if typed_plan.reads[r_idx].from_prior != "none":
            if prior_num_clauses is not None:
                cpool = prior_clause_pools.setdefault(r_idx, list(prior_num_clauses))
                cpos = next(
                    (pi for pi, (pf, pop, pv) in enumerate(cpool) if pf == fld and pop == op and abs(pv - fval) < 1e-4),
                    None,
                )
                if cpos is not None:
                    cpool.pop(cpos)
                    continue
            elif prior_num_vals:
                vpool = prior_val_pools.setdefault(r_idx, list(prior_num_vals))
                vpos = next((pi for pi, pv in enumerate(vpool) if abs(pv - fval) < 1e-4), None)
                if vpos is not None:
                    vpool.pop(vpos)
                    continue
        raise InvalidRead(f"Numeric filter {fld} {op} {fval:g} is not grounded in the question.")

    # 6. Bidirectional grounding: every area and explicit entity ID outside a disjunctive 'or' branch must bind,
    #    and unlinked aggregation reads cannot drop the area(s) named in the question.
    plan_vals_upper: set[str] = set()
    for tr in typed_plan.reads:
        for f in tr.where:
            for part in str(f.value).split(","):
                plan_vals_upper.add(part.strip().upper())
    # Identify tokens that sit strictly on one side of a disjunctive 'or' when allow_partial_branch is active.
    disj_tokens: set[str] = set()
    if allow_partial_branch:
        no_idioms = _OR_IDIOMS.sub(" ", question)
        for m_or in re.finditer(r"\bor\b", no_idioms, re.I):
            # Look at the immediate phrase on each side of 'or' (bounded by clause punctuation).
            left_frag = re.split(r"[,;.?]", no_idioms[:m_or.start()])[-1]
            right_frag = re.split(r"[,;.?]", no_idioms[m_or.end():])[0]
            left_areas = {a.upper() for a in _AREA_IN_TEXT.findall(left_frag)}
            right_areas = {a.upper() for a in _AREA_IN_TEXT.findall(right_frag)}
            if left_areas and right_areas:
                disj_tokens |= (left_areas ^ right_areas)
            left_ids = {t.upper() for t in _EXPLICIT_ID_IN_TEXT.findall(left_frag)}
            right_ids = {t.upper() for t in _EXPLICIT_ID_IN_TEXT.findall(right_frag)}
            if left_ids and right_ids:
                disj_tokens |= (left_ids ^ right_ids)
    required_areas: set[str] = set()
    for area_tok in _AREA_IN_TEXT.findall(question):
        area_up = area_tok.upper()
        if area_up not in disj_tokens:
            required_areas.add(area_up)
            if area_up not in plan_vals_upper:
                raise InvalidRead(f"Area {area_up} named in question was dropped from plan filters")
    if required_areas and not whole_plant_comp:
        for tr in typed_plan.reads:
            if tr.link or tr.by == "area" or "area" not in _SOURCE_FIELDS.get(tr.source, frozenset()):
                continue
            read_areas = {
                p.strip().upper()
                for f in tr.where
                if f.field == "area"
                for p in str(f.value).split(",")
            }
            if len(required_areas) == 1:
                if tr.op in {"sum", "avg", "max", "min", "count"} or len(typed_plan.reads) > 1:
                    if not (required_areas <= read_areas):
                        raise InvalidRead(
                            f"Unlinked {tr.op} read on {tr.source!r} dropped named area {sorted(required_areas)}"
                        )
            elif tr.op in {"sum", "avg", "max", "min"} and not (read_areas & required_areas):
                raise InvalidRead(
                    f"Unlinked {tr.op} read on {tr.source!r} must bind at least one named area {sorted(required_areas)}"
                )
    for id_tok in _EXPLICIT_ID_IN_TEXT.findall(question):
        if id_tok.upper() not in disj_tokens and id_tok.upper() not in plan_vals_upper:
            raise InvalidRead(f"Identifier {id_tok.upper()} named in question was dropped from plan filters")

    # 7. Reject arbitrary non-default limits (e.g., limit=1) not grounded by a rank/row limit in the question.
    has_superlative = bool(
        re.search(
            r"\b(?:most|highest|largest|biggest|longest|shortest|lowest|least|smallest|worst|best|"
            r"earliest|latest|maximum|minimum)\b",
            question,
            re.I,
        )
    )
    for tr in typed_plan.reads:
        if tr.show_all_rows and (tr.limit == 30 or tr.limit == tr.expected_subject_size):
            continue
        has_unique_id_eq = any(
            f.op == "=" and f.field in {"id", "request", "activity"} for f in tr.where
        )
        if tr.limit == 1 and (tr.op == "list" or bool(tr.by)) and (has_superlative or has_unique_id_eq):
            continue
        if tr.limit != 8 and tr.limit not in question_row_limits:
            if tr.selection_mode == "default" and not tr.rank_by:
                raise InvalidRead(f"Ungrounded limit {tr.limit} does not appear in question")


_RANK_CUE = re.compile(
    r"\b(?:top|bottom|first|last|highest|lowest|most|least|largest|smallest|biggest|"
    r"longest|shortest|leading|worst|best|maximum|minimum|max|min|expensive|cheapest|"
    r"heaviest|lightest|rank(?:ed|ing)?)\b",
    re.I,
)
_NEGATED_AREA_SPAN = re.compile(
    r"\b(?:but\s+not(?:\s+in)?|not(?:\s+in)?|outside(?:\s+of)?|excluding|except(?:\s+in)?|other\s+than)\s+"
    r"(?:areas?\s+)?((?:\d{3}-[A-Z])(?:\s*(?:,|and|&)\s*(?:area\s+)?\d{3}-[A-Z])*)\b",
    re.I,
)


def negated_areas(question: str) -> set[str]:
    """Extract all area codes governed by negation, including coordinated lists like 'excluding 510-A and 510-B'."""
    out: set[str] = set()
    for m in _NEGATED_AREA_SPAN.finditer(question):
        for area in re.findall(r"\d{3}-[A-Z]", m.group(1), re.I):
            out.add(area.upper())
    return out


_NEGATED_HIGH_RISK = re.compile(r"\b(?:not\s+|non[- ]?)high[- ]risk\b", re.I)
_NEGATED_MANDATORY = re.compile(r"\b(?:not\s+|non[- ]?)mandatory\b", re.I)


_TABLE_SOURCE_CUES: dict[str, str] = {
    "work": r"\b(?:work|jobs?|requests?|tickets?|scope|submissions?|items?|backlog|pile|notifications?|mandatory|optional|discretionary|downtime|high[- ]risk|medium[- ]risk|low[- ]risk|wr-5a|areas?|zones?|510-[a-g]|cost\w*|hours?|budget|originator|discipline|repairs?|score|match\w*)\b",
    "labor": r"\b(?:labor|labour|crafts?|trades?|boilermaker\w*|catalyst\w*|crane\w*|rigg\w*|inspector\w*|nde|instrument\w*|millwright\w*|pipefitt\w*|scaffolder\w*|welder\w*|insulator\w*|operator\w*|manhours?|hours?)\b",
    "equipment": r"\b(?:equip(?:ment)?|tags?|assets?|vessels?|drums?|exchangers?|pumps?|towers?|columns?|compressors?|heaters?|reactors?|turbines?|coolers?|furnaces?|filters?|pipes?|valves?|p&ids?|sheets?|profile|operating|design|envelopes?|[a-z]{1,2}-\d{4}[a-z]?)\b",
    "connections": r"\b(?:connections?|lines?|piping|pipes?|connect(?:ed|s|ing)?|p&ids?|upstream|downstream|neighbors?|neighbours?|sheets?|feeds?|fed\s+by|flows?)\b",
    "relief": r"\b(?:relief|psvs?|prvs?|safety\s+valves?|valves?|protect(?:s|ed|ing)?|set\s+pressure)\b",
    "setups": r"\b(?:setups?|scaffolds?|scaffolding|cranes?|blinds?|isolation|access|rigging|staging|support|bundles?|shared)\b",
    "repairs": r"\b(?:repairs?|clamps?|clips?|tr-510|temporary)\b",
    "orders": r"\b(?:orders?|po\b|pos\b|po-ref|spares?|parts?|materials?|suppliers?|vendors?|kits?|kitted|kitting|back[- ]?order\w*|transit|deliver\w*|lead|at[- ]risk|on[- ]hand|promise\w*|slack|long[- ]?lead|late|overdue|feasibilit\w*|stag(?:ed|ing))\b",
    "history": r"\b(?:2025|histor(?:y|ical)|last\s+(?:turnaround|outage|event)|prior\s+(?:turnaround|outage|event)|previous\s+(?:turnaround|outage|event)|actuals?|act-2025-\d+|lessons?|variance\w*|overrun\w*|underrun\w*|above\s+the\s+estimate)\b",
    "signals": r"\b(?:signals?|iow|excursions?|exceed\w*|monitoring|alarms?|alerts?|sensors?|instruments?|operating\s+limits?|limits?|windows?|tiers?|temperatures?|pressures?|readings?)\b",
    "risk": r"\b(?:risk\w*|discovery|likelihood|probability|failure\w*|extra\s+work|additional\s+work|excursions?|hazards?|openings?)\b",
    "activities": r"\b(?:activit(?:y|ies)|tasks?|schedule\w*|critical|float|slip\w*|act-5a|duration|milestones?|shifts?|days?|nights?|rotations?|hours?|people|crew\w*)\b",
    "permits": r"\b(?:permits?|ptw|loto|isolation|envelopes?|hot[- ]?work|confined[- ]?space|heavy[- ]?lift|radiography)\b",
    "logistics": r"\b(?:logistics?|cranes?|lifts?|staging|laydown|deliver\w*|hazards?|radiography|scaffold\w*|congestion|height|shifts?)\b",
    "conflicts": r"\b(?:conflicts?|simops|clashes?|blockers?|blocking|shifts?|severity)\b",
    "reviews": r"\b(?:reviews?|simops|pending|approved|shifts?|act-5a|ptw-5a|owners?)\b",
    "loading": r"\b(?:loading|headcount|staffing|manpower|people|workforce|workers?|shifts?|days?)\b",
    "coverage": r"\b(?:shifts?|crews?|rosters?|people|headcount|staff\w*|workers?|activit(?:y|ies)|tasks?|coverage|day|night|rotations?|hours?|trades?|crafts?)\b",
    "overload": r"\b(?:overloads?|overloaded|bottlenecks?|excess|over\s+capacity|capacity|trades?|crafts?|shifts?|days?)\b",
    "handback": r"\b(?:handbacks?|punches?|punchlist\w*|turnovers?|mechanical|blinds?|moc|ready|incomplete|pssr)\b",
    "trades": r"\b(?:trades?|crafts?|capacity|headroom|gap|shortfall\w*|labor|labour|hours?|over\s+capacity)\b",
}
_NAMED_TRADES = ("scaffolder", "pipefitter", "welder", "millwright", "insulator", "boilermaker")


_DOMAIN_NOUN_RE = re.compile(
    r"\b(?:work|jobs?|requests?|tickets?|scope|submissions?|items?|backlog|notifications?|"
    r"labor|labour|crafts?|trades?|boilermaker\w*|inspector\w*|millwright\w*|operator\w*|pipefitter\w*|scaffolder\w*|welder\w*|insulator\w*|catalyst\w*|"
    r"equip(?:ment)?|tags?|assets?|vessels?|drums?|exchangers?|pumps?|towers?|columns?|compressors?|heaters?|filters?|pipes?|piping|valves?|psvs?|prvs?|relief|"
    r"p&ids?|sheets?|connections?|lines?|upstream|downstream|neighbors?|neighbours?|"
    r"setups?|scaffolds?|scaffolding|cranes?|blinds?|rigging|staging|laydown|"
    r"repairs?|clamps?|clips?|temporary|tr-510|"
    r"orders?|pos?|po-ref|spares?|parts?|materials?|suppliers?|vendors?|kits?|kitting|back[- ]?order\w*|transit|deliver\w*|promise\w*|"
    r"2025|histor\w*|prior|previous|last\s+turnaround|actuals?|variance\w*|overrun\w*|underrun\w*|lessons?|"
    r"signals?|iow|excursion\w*|monitoring|alarms?|alerts?|sensors?|instruments?|operating|design|"
    r"risk\w*|discovery|likelihood|probability|failure\w*|hazards?|"
    r"activit(?:y|ies)|tasks?|schedule\w*|critical|float|slip\w*|milestones?|act-5a|"
    r"shifts?|days?|nights?|rotations?|crews?|roster\w*|headcount|people|person\w*|staff\w*|capacity|overload\w*|gap\w*|headroom|shortfall\w*|coverage|loading|"
    r"permits?|ptw|loto|isolation\w*|hot[- ]?work|confined[- ]?space|radiography|height|"
    r"simops|conflicts?|reviews?|handback\w*|envelopes?|punchlist\w*|mechanical|moc|pssr|turnover|"
    r"areas?|zones?|510-[a-g]|unit\s*5a|turnaround|outage|shutdown|cost\w*|hours?|manhours?|budget\w*|mandatory|optional|discretionary)\b",
    re.I,
)


def _validate_read_semantics(
    tr: TypedRead,
    clauses: list[str],
    *,
    question: str,
    q_low: str,
    allowed: frozenset[str],
    tag: str | None,
    last: Context,
    has_disjunction: bool,
) -> None:
    """Enforce domain grounding, selected-equipment binding, required predicates, ranking, and unit alignment."""
    if (
        tr.from_prior == "none"
        and not tr.where
        and not tr.by
        and not tr.rank_by
        and not tr.link
        and not _DOMAIN_NOUN_RE.search(q_low)
    ):
        raise InvalidRead(f"Unfiltered {tr.source!r} read is not grounded in any Unit 5A turnaround term")
    if tr.from_prior == "none" and not tr.link:
        src_cue = _TABLE_SOURCE_CUES.get(tr.source)
        if src_cue and not re.search(src_cue, q_low, re.I):
            raise InvalidRead(f"Table source {tr.source!r} is not grounded in the question")
    if tr.from_prior == "none":
        if (
            tr.source == "activities"
            and tr.measure in {"hours", "people"}
            and re.search(
                r"\b(?:(?:scheduled|assigned)\s+(?:to\s+\S+\s+)?on\s+(?:the\s+)?(?:shift\s*#?\s*\d+|(?:this|current|next|following|upcoming|coming|previous|prior)\s+shift)|"
                r"(?:worker|activity)\s+hours\b[^?]*\bon\s+(?:the\s+)?(?:shift\s*#?\s*\d+|(?:this|current|next|following|upcoming|coming|previous|prior)\s+shift)|"
                r"people\s+(?:are\s+)?assigned\b[^?]*\bon\s+(?:the\s+)?(?:shift\s*#?\s*\d+|(?:this|current|next|following|upcoming|coming|previous|prior)\s+shift))\b",
                q_low,
            )
        ):
            raise InvalidRead("Shift-scoped hours or staffing must read shift coverage, not full activity totals")

    # Explicit selected-equipment reference ("for this equipment", "for this drum", "the drum shown here")
    # must bind tag when available so a wider whole-unit read cannot drop the selected asset.
    if (
        tag
        and "tag" in allowed
        and (
            re.search(
                r"\b(?:for|on|of)\s+(?:this|the\s+selected|the\s+current)\s+"
                r"(?:knockout\s+)?(?:equipment|asset|tag|drum|vessel|exchanger|pump|tower|column|compressor|heater|filter|reactor|furnace|valve)\b",
                q_low,
            )
            or re.search(
                r"\bthe\s+(?:knockout\s+)?(?:equipment|asset|tag|drum|vessel|exchanger|pump|tower|column|compressor|heater|filter|reactor|furnace|valve)\s+shown\s+here\b",
                q_low,
            )
        )
        and not any(condition(c)[0] == "tag" and condition(c)[2].upper() == tag.upper() for c in clauses)
    ):
        raise InvalidRead(f"Selected equipment reference must filter tag={tag}")

    # Measure unit alignment: hours vs cost (strip numeric filter thresholds and planned-overrun predicates;
    # keep a leading unit word before the threshold unless another unit word still remains outside it).
    _unit_word_re = re.compile(r"\b(?:hours?|manhours?|costs?|budget|dollars?|spend|spent)\b|\$")
    _thresh_only = re.sub(
        r"\b(?:over|above|exceed(?:s|ed|ing)?|more\s+than|greater\s+than|higher\s+than|"
        r"under|below|less\s+than|fewer\s+than|lower\s+than|at\s+least|at\s+most)\s+"
        r"(?:\$?\s*\d[\d,]*(?:\.\d+)?\s*(?:k|m|million|thousand)?\s*(?:hours?|hrs?|usd|dollars?)?|"
        r"(?:the\s+)?(?:planned|estimated|baseline|actual)\s+(?:hours?|manhours?|costs?|budget))\b",
        " __THRESH__ ",
        q_low,
    )

    def _drop_lead_unit(m: re.Match[str]) -> str:
        outside = _thresh_only[:m.start()] + " " + _thresh_only[m.end():]
        return " " if _unit_word_re.search(outside) else m.group("lead")

    measure_text = re.sub(
        r"\b(?P<lead>(?:(?:a|the)\s+)?(?:costs?|hours?|manhours?|budget|spend)\s+)__THRESH__",
        _drop_lead_unit,
        _thresh_only,
    ).replace("__THRESH__", " ")
    if tr.op in {"sum", "avg", "max", "min"} and tr.measure:
        asks_hours = bool(re.search(r"\b(?:hours?|manhours?)\b", measure_text))
        asks_cost = bool(re.search(r"\b(?:costs?|budget|dollars?|spend|spent|\$)\b", measure_text))
        if asks_hours and not asks_cost and tr.measure in _COST_FIELDS:
            raise InvalidRead(f"Hours question cannot aggregate cost measure {tr.measure!r}")
        if asks_cost and not asks_hours and tr.measure in _HOUR_FIELDS:
            raise InvalidRead(f"Cost question cannot aggregate hours measure {tr.measure!r}")

    if tr.source == "history" and tr.measure:
        if (
            re.search(r"\b(?:above\s+the\s+estimate|variance|overrun|difference\s+between\s+planned\s+and\s+actual)\b", q_low)
            and not re.search(r"\bactual\s+(?:cost|hours?|manhours?|spend)\b", q_low)
            and not tr.measure.startswith("variance_")
        ):
            raise InvalidRead(f"Variance history question requires variance measure, got {tr.measure!r}")
        if (
            re.search(r"\bplan(?:ned)?\b", q_low)
            and not re.search(
                r"\b(?:actual|variance|above|difference|overrun\w*|overran|underrun\w*|"
                r"exceed\w*|over\s+plan|under\s+plan|shortfall|vs\.?|versus|gap|delta|slip)\b",
                q_low,
            )
            and not tr.measure.startswith("planned_")
        ):
            raise InvalidRead(f"Planned history question requires planned measure, got {tr.measure!r}")
        if (
            last.plan
            and last.plan.subject.source == "history"
            and last.plan.subject.measure.endswith("_cost")
            and not re.search(r"\b(?:hours?|manhours?)\b", q_low)
            and tr.measure.endswith("_hours")
        ):
            raise InvalidRead("Prior 2025 cost follow-up cannot switch to an hours measure")

    if has_disjunction:
        return

    # Forward predicate completeness on key domain qualifiers.
    if (
        re.search(r"\bhigh[- ]risk\b", q_low)
        and not _NEGATED_HIGH_RISK.search(question)
        and tr.by != "risk"
        and not re.search(r"\b(?:by\s+risk|risk\s+tier)\b", q_low)
    ):
        if tr.source != "work" or not any(
            f.field == "risk" and str(f.value).strip().lower() == "high" for f in tr.where
        ):
            raise InvalidRead("Named 'high risk' filter was dropped from work plan")

    if tr.source == "activities" and not has_disjunction and tr.by != "critical":
        pf_pos, pf_neg = token_polarity(
            r"\b(?:positive\s+float|spare\s+float|with\s+float(?!\s+(?:over|under|above|below|more|less|at\s+least|at\s+most|up\s+to|exceed\w*|of|\d)))\b",
            question,
        )
        if pf_pos and not pf_neg:
            has_pf = any(
                (f.field == "float_hours" and f.op == ">" and str(f.value).strip() in {"0", "0.0"})
                or (f.field == "critical" and f.op == "=" and str(f.value).strip().lower() in {"no", "false", "0"})
                for f in tr.where
            )
            if not has_pf:
                raise InvalidRead("Named positive-float filter was dropped from activities plan")

    if re.search(r"\b(?:due|promised)\s+(?:after|past)\s+(?:the\s+)?(?:outage|tar|turnaround)\s+start\b", q_low):
        if tr.source != "orders":
            raise InvalidRead("Promise-after-start order question must read the orders table")
        if not any(
            (f.field == "late" and str(f.value).strip().lower() in {"yes", "true", "1"})
            or (f.field == "slack_days" and f.op == "<" and str(f.value).strip() in {"0", "0.0"})
            for f in tr.where
        ):
            raise InvalidRead("Promise-after-start order question requires late=yes or slack_days<0 filter")

    if tr.source == "orders" and not has_disjunction:
        for pat, fld, want in (
            (r"\bback[- ]?ordered\b", "kitting", "backordered"),
            (r"(?<!partially\s)\bkitted\b", "kitting", "kitted"),
            (r"\bpartial(?:ly)?\s+kit", "kitting", "partial"),
            (r"\bsubstitution\s+pending\b", "kitting", "substitution pending"),
            (r"(?<!not\s)\bon\s+hand\b", "status", "on hand"),
            (r"\bin\s+transit\b", "status", "in transit"),
            (r"\bat[- ]risk\b", "status", "at risk"),
        ):
            if re.search(pat, q_low) and tr.by != fld:
                if not any(
                    f.field == fld
                    and (
                        want in {p.strip().lower() for p in str(f.value).split(",")}
                        if f.op == "in"
                        else str(f.value).strip().lower() == want
                    )
                    for f in tr.where
                ):
                    raise InvalidRead(f"Named order filter {fld}={want!r} was dropped from orders plan")
        if re.search(r"\b(?:longest\s+lead\s+time|by\s+lead\s+time)\b", q_low) and tr.measure != "weeks":
            raise InvalidRead("Lead-time ranking requires measure='weeks'")

    if tr.source == "labor" and tr.by != "trade":
        named_trades = [t for t in _NAMED_TRADES if re.search(rf"\b{t}s?\b", q_low)]
        if named_trades:
            filtered_trades = {
                p.strip().lower()
                for f in tr.where
                if f.field == "trade"
                for p in str(f.value).split(",")
            }
            for trade in named_trades:
                if trade not in filtered_trades:
                    raise InvalidRead(f"Named trade {trade!r} was dropped from labor filters")


def _validate_plan_completeness(typed_plan: TypedTablePlan, q_low: str) -> None:
    """Enforce multi-read and joint-register invariants across the compiled plan."""
    if (
        re.search(r"\band\s+how\s+many\b", q_low)
        and len(re.findall(r"\b(?:how\s+many|count(?:\s+of)?|number\s+of)\b", q_low)) >= 2
        and len(typed_plan.reads) < 2
    ):
        raise InvalidRead("Two separate count questions cannot collapse into one filtered read")
    if re.search(r"\b(?:purchase\s+orders?|pos?)\b", q_low) and re.search(
        r"\b(?:iow|excursions?|operating\s+signals?)\b", q_low
    ):
        sources = {r.source for r in typed_plan.reads}
        if not {"orders", "signals"} <= sources:
            raise InvalidRead("Joint purchase-order and IOW-signal question must read both tables")
        if re.search(r"\b(?:count|how\s+many|number\s+of)\b", q_low):
            if any(r.op != "count" for r in typed_plan.reads):
                raise InvalidRead("Joint count question requires op='count' on every read")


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
    allow_or_clarify: bool = False,
    selected_shift: int | None = None,
) -> Plan:
    """Validate a model-proposed TypedTablePlan and compile it into an executable Plan."""
    # Only allow partial-branch relaxation when the question actually contains a disjunctive 'or'.
    has_disjunction = bool(
        allow_or_clarify and re.search(r"\bor\b", _OR_IDIOMS.sub(" ", question.lower()))
    )
    # Check domain impossibility guard against every read's source.
    # Allow same-field multi-value `in` list filters (e.g. status in Ordered,In Transit) ONLY when one field's
    # IN list covers every disjunctive 'or' operand in the question (never a 1-branch drop or cross-field 'or').
    table_in_lists = [
        (f.field, [p.strip() for p in str(f.value).split(",") if p.strip()])
        for tr in typed_plan.reads
        for f in tr.where
        if f.op == "in"
    ]
    has_same_field_in = disjunction_covered_by_in(question, table_in_lists)
    for tr in typed_plan.reads:
        if refusal := domain_impossibility_guard(
            question, source=tr.source, allow_or_clarify=(has_disjunction or has_same_field_in)
        ):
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
    prior_num_clauses: set[tuple[str, str, float]] = set()
    if last.plan and any(tr.from_prior != "none" for tr in typed_plan.reads):
        for pr in last.plan.reads:
            for clause in pr.where:
                pf, pop, pval = condition(clause)
                if pop == "in":
                    for part in pval.split(","):
                        try:
                            prior_num_clauses.add((pf, "in", float(part.strip())))
                        except ValueError:
                            pass
                else:
                    try:
                        prior_num_clauses.add((pf, pop, float(pval.strip())))
                    except ValueError:
                        pass
    if last.focus and any(tr.from_prior != "none" for tr in typed_plan.reads):
        pf, pop, pval = condition(last.focus)
        try:
            prior_num_clauses.add((pf, pop, float(pval.strip())))
        except ValueError:
            pass
    _validate_grounded_numbers(
        question,
        typed_plan,
        source_num_fields=all_source_numeric,
        prior_num_clauses=prior_num_clauses,
        allow_partial_branch=has_disjunction,
    )

    if has_disjunction and all(not tr.where for tr in typed_plan.reads):
        raise InvalidRead("Disjunctive clarification option must bind at least one branch filter")

    deictic = bool(_DEICTIC_CUE.search(question))
    if deictic and last.plan and all(tr.from_prior == "none" for tr in typed_plan.reads):
        raise InvalidRead("Deictic follow-up must bind to prior context via from_prior")

    # Enforce area negation/positive polarity on every plan (aligned with Cypher grounding).
    neg_areas = negated_areas(question)
    for tr in typed_plan.reads:
        for f in tr.where:
            if f.field == "area":
                vals = [p.strip().upper() for p in str(f.value).split(",")]
                for v in vals:
                    if v in neg_areas and f.op != "!=":
                        raise InvalidRead(f"Negated area {v} in question requires '!=' operator.")
                    if v not in neg_areas and f.op == "!=" and not has_disjunction:
                        raise InvalidRead(f"Positive area {v} in question cannot use '!=' operator.")
    if not has_disjunction:
        if _NEGATED_HIGH_RISK.search(question):
            has_neg_risk = any(
                f.field == "risk" and (f.op == "!=" and str(f.value).strip().lower() == "high")
                for tr in typed_plan.reads
                for f in tr.where
            )
            if not has_neg_risk:
                raise InvalidRead("Negated 'not high risk' in question requires risk!=High filter.")
        if _NEGATED_MANDATORY.search(question):
            has_neg_mand = any(
                f.field == "mandatory"
                and (
                    (f.op == "=" and str(f.value).strip().lower() in {"no", "false", "0"})
                    or (f.op == "!=" and str(f.value).strip().lower() in {"yes", "true", "1"})
                )
                for tr in typed_plan.reads
                for f in tr.where
            )
            if not has_neg_mand:
                raise InvalidRead("Negated 'not mandatory' in question requires mandatory=no filter.")

    q_low = question.lower().strip()
    is_count_question = bool(
        re.search(r"\b(?:how\s+many|count(?:\s+of)?|number\s+of)\b", q_low)
        and not _MEASURE_UNIT_WORDS.search(q_low)
    )
    is_bare_list_question = bool(
        re.match(r"^(?:list|show\s+all)\b", q_low)
        and not re.search(r"\b(?:how\s+many|count|total|sum|average|mean|avg|max|min|highest|lowest|most|least|top|bottom)\b", q_low)
    )

    compiled: list[Read] = []
    for idx, tr in enumerate(typed_plan.reads):
        # Normalize count of record identifier ('id') to row count; reject counting by any other field (e.g. 'tag').
        eff_measure = "" if (tr.op == "count" and tr.measure == "id") else tr.measure
        if eff_measure != tr.measure:
            tr = tr.model_copy(update={"measure": eff_measure})

        if tr.selection_mode in {"top", "bottom"} and not _RANK_CUE.search(question):
            raise InvalidRead("selection_mode='top'/'bottom' requires a ranking cue in the question")
        if (
            tr.source == "work"
            and tr.op == "list"
            and tr.order == "asc"
            and tr.from_prior == "none"
            and not tr.measure
            and not tr.rank_by
            and tr.selection_mode == "default"
            and not _ASC_CUE.search(question)
        ):
            raise InvalidRead("Ascending list order requires an ascending or lowest cue in the question")
        if len(typed_plan.reads) == 1 and tr.from_prior == "none":
            if is_count_question and tr.op != "count":
                raise InvalidRead(f"Count question requires op='count', got {tr.op!r}")
            if is_bare_list_question and tr.op != "list":
                raise InvalidRead(f"List question requires op='list', got {tr.op!r}")
            if is_bare_list_question and tr.measure and not _MEASURE_UNIT_WORDS.search(q_low):
                raise InvalidRead(f"Unrequested measure {tr.measure!r} on bare list question")

        # Require grouping cue or dimension word whenever `by` is set without inheriting from prior,
        # unless the same field is multi-value filtered with `in` (e.g. "hours for pipefitter and instrument tech").
        if tr.by and tr.from_prior == "none":
            in_same_field = any(f.field == tr.by and f.op == "in" for f in tr.where)
            if not in_same_field:
                dim_cue = _BY_DIM_CUES.get(tr.by)
                has_dim = bool(dim_cue and re.search(dim_cue, q_low, re.I)) or bool(
                    re.search(rf"\b{re.escape(tr.by.replace('_', ' '))}s?\b", q_low)
                )
                if not _GROUP_CUE.search(question) and not has_dim:
                    raise InvalidRead(f"Ungrounded group-by {tr.by!r} without a grouping cue in question")
                if dim_cue and not has_dim and not _GROUP_CUE.search(question):
                    raise InvalidRead(f"Group-by dimension {tr.by!r} does not match the grouping named in question")

        # Bidirectional subject/qualifier checks: do not swap work requests for activities or drop inspection qualifier.
        if tr.source == "activities" and tr.from_prior == "none":
            if (
                re.search(r"\b(?:work\s+requests?|tickets?|notifications?)\b", q_low)
                and not re.search(r"\b(?:activit(?:y|ies)|tasks?|schedule|act-5a-\d+)\b", q_low)
            ):
                raise InvalidRead("Cannot substitute activities table for a work-requests question")
        if tr.source == "work":
            if re.search(r"\binspection\s+(?:submissions?|requests?|jobs?|tickets?|notifications?)\b", q_low):
                has_insp = any(
                    f.field in {"group", "driver"} and str(f.value).strip().lower() == "inspection"
                    for f in tr.where
                )
                if not has_insp:
                    raise InvalidRead("Named originator 'inspection' was dropped from work filters")
            for sub_m in re.finditer(r"\b([a-z]+(?:\s+[a-z]+)?)\s+submissions?\b", q_low):
                words = [w for w in sub_m.group(1).split() if w not in _KNOWN_SUBMISSION_MODS]
                if words:
                    raise InvalidRead(f"Unrecognized submission qualifier {sub_m.group(1)!r} cannot map to work")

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
            from_prior=tr.from_prior,
        )
        if (
            tr.source == "work"
            and not has_disjunction
            and re.search(r"\bmandatory\b", q_low)
            and not _NEGATED_MANDATORY.search(question)
            and not re.search(r"\b(?:optional|discretionary)\b", q_low)
            and tr.by != "mandatory"
        ):
            has_mand = any(
                f.field == "mandatory" and str(f.value).strip().lower() in {"yes", "true", "1"}
                for f in tr.where
            )
            if not has_mand:
                raise InvalidRead("Named 'mandatory' filter was dropped from work plan")
        if (
            tr.source == "work"
            and tr.by == "tag"
            and tr.exclude_unmatched
            and not any(condition(c)[0] == "match" for c in clauses)
        ):
            clauses.append("match=accepted")
        # Bind resolved shift server-side for relative shift questions ("this/current/next/previous shift")
        # so the panel shift ID is never sent to the external LLM.
        eff_shift = selected_shift if selected_shift is not None else getattr(getattr(evidence, "q", None), "shift", None)
        if (
            "shift" in allowed
            and tr.by != "shift"
            and RELATIVE_SHIFT_RE.search(q_low)
            and not re.search(r"\bshift\s*#?\s*\d+\b", q_low)
            and not any(condition(c)[0] == "shift" for c in clauses)
            and isinstance(eff_shift, int)
            and 1 <= eff_shift <= 56
        ):
            clauses.append(f"shift={eff_shift}")

        _validate_read_semantics(
            tr,
            clauses,
            question=question,
            q_low=q_low,
            allowed=allowed,
            tag=tag,
            last=last,
            has_disjunction=has_disjunction,
        )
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

        # Explicit prior-population narrowing ("of those", "among those", "of them", "within those")
        # must inherit the prior population (never drop or silently replace prior filters).
        if (
            idx == 0
            and last.plan
            and last.plan.subject.source == tr.source
            and re.search(r"\b(?:of|among|from|within)\s+(?:those|them)\b", q_low)
            and tr.from_prior not in {"same_population", "leading_group", "prior_basis"}
        ):
            raise InvalidRead(
                "Follow-up narrowing 'of those'/'of them' must preserve the prior population (from_prior='same_population')."
            )

        # Server-side expansion of prior turn context (never echoes prior IDs to the model).
        if tr.from_prior != "none":
            focus_field = last.focus.partition("=")[0] if last.focus else ""
            if not last.plan:
                if last.focus and focus_field in allowed:
                    read.where = list(dict.fromkeys([last.focus, *read.where]))
                else:
                    raise InvalidRead("from_prior requested without an active prior plan")
            else:
                prior = last.plan.subject
                if prior.source != tr.source:
                    if tr.from_prior in {"leading_group", "same_population"} and last.focus and focus_field in allowed:
                        read.where = list(dict.fromkeys([last.focus, *read.where]))
                    else:
                        raise InvalidRead(
                            f"from_prior cannot switch tables from {prior.source!r} to {tr.source!r}"
                        )
                else:
                    if (
                        tr.from_prior == "same_population"
                        and prior._within
                        and prior.op == "count"
                        and not tr.where
                        and tr.op in {"sum", "avg", "min", "max"}
                        and not re.search(
                            r"\b(?:of\s+(?:those|them)|optional|discretionary|mandatory|high[- ]risk)\b",
                            q_low,
                        )
                    ):
                        raise InvalidRead(
                            "Bare sibling measure after a narrowing count over a ranked population must use from_prior='prior_basis'."
                        )
                    if tr.from_prior == "prior_basis":
                        if prior._within and prior.op == "count":
                            read.where = list(dict.fromkeys([*prior._within[-1].where, *read.where]))
                            read._within = prior._within
                            read._events_requested |= prior._events_requested
                            read._link_after = prior._link_after
                        else:
                            read.where = list(dict.fromkeys([*prior.where, *read.where]))
                            read.follow(prior)
                    elif tr.from_prior in {"same_population", "regroup_leaders", "leading_group", "regroup_all"}:
                        read.where = list(dict.fromkeys([*prior.where, *read.where]))
                        read.follow(prior)
                        if (
                            tr.from_prior == "leading_group"
                            and last.focus
                            and focus_field in allowed
                            and not read._within
                        ):
                            read.where = list(dict.fromkeys([last.focus, *read.where]))
                        if tr.from_prior == "same_population" and read.op == "count" and (prior._explicit_rank or prior._within):
                            read._count_basis = tuple(prior.where)
                    elif tr.from_prior == "replace_filter":
                        new_keys = {condition(c)[0] for c in read.where}
                        kept = [c for c in prior.where if condition(c)[0] not in new_keys]
                        read.where = list(dict.fromkeys([*kept, *read.where]))
                        read.follow(prior)

        # Selection mode and rank-then-aggregate wiring.
        if tr.rank_by:
            if read.op == "list" and not read.by and (not read.measure or read.measure == tr.rank_by):
                read.measure = tr.rank_by
                read._explicit_rank = True
            else:
                read._rank_by = tr.rank_by
                read._explicit_rank = True
        elif tr.selection_mode in {"top", "bottom"}:
            read._explicit_rank = True
            if read.by:
                read._leading_groups = read.limit == 1
        elif tr.selection_mode == "default" and read.by and read.limit == 1:
            read._leading_groups = True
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
            if read.by and re.search(
                rf"\b(?:all|the|those)\s+{tr.expected_subject_size}\s+"
                r"(?:areas?|trades?|crafts?|shifts?|kinds?|statuses?|buckets?|groups?|rotations?)\b",
                q_low,
            ):
                read._size_on_groups = True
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

    seen_sigs: set[tuple[Any, ...]] = set()
    for r in compiled:
        sig = (r.source, r.op, r.measure, r.by, tuple(sorted(r.where)), r.link, r.order, r.limit)
        if sig in seen_sigs:
            raise InvalidRead(f"Duplicate read in plan for {r.source!r} ({r.op})")
        seen_sigs.add(sig)

    _validate_plan_completeness(typed_plan, q_low)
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
            conds = " and ".join(re.sub(r"\s*(!=|>=|<=|=|>|<)\s*", r" \1 ", c) for c in r.where)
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
        "boolean filters use yes/no; valid zero-match enums (work.risk=Low, repairs.closed=yes, reviews.status=approved) return 0. "
        "Table semantics: 'work' is the current/2028 active work list (do NOT add status=candidate for 'active work requests'; "
        "'high risk' means risk='High' only, never 'in High,Medium-High'; proposed=yes means AI-proposed/suggested equipment match, "
        "and match=needs_review means unconfirmed/pending match); "
        "use 'history' ONLY when the question explicitly mentions 2025 or prior/last turnaround (2025 actual/planned hours and costs); "
        "'repairs' holds temporary repairs (closed=no is open, closed=yes is closed; never filter condition='temporary'); "
        "'reviews' pending shift reviews use status='review_required' (never 'pending'); "
        "for single-shift headcount ('how many people work on shift N') use 'coverage' op='sum' measure='people' where shift=N (NOT op='list', never 'loading'); "
        "for total planned shift labor hours on a shift, critical coverage, or rotation use 'coverage' op='sum' measure='hours' (add by='trade' ONLY when asked by trade); "
        "'risk' covers ALL equipment including status='no_iow_stream' (equipment with no IOW stream); 'signals' only holds the 11 monitored instruments; "
        "'work' has boolean fields has_repair, open_repair, closed_repair (for counting/listing work requests with or without repairs, prefer route='table' on 'work'); "
        "for day/night shifts filter rotation='day'/'night' (never list shift numbers in shift= or shift in); "
        "in 'trades', gap is excess hours over capacity (gap > 0 means over capacity) and headroom is spare hours (headroom >= 0); if asked explicitly for negative headroom (< 0), filter headroom < 0 honestly to return 0; "
        "handback fields mechanical/punchlist/blinds/moc are booleans (yes/no, e.g. punchlist=no for incomplete punchlists, never > 0); "
        "conflicts.severity is a string enum (not numeric, never put in rank_by); "
        "activities.shift is a list (filter shift=N, never aggregate shift); permits has no rotation field; "
        "use rank_by ONLY for rank-then-aggregate ('top 10 jobs by cost, summed by area'), while group rankings ('top 3 areas by cost') use by='area', selection_mode='top', limit=3 with rank_by=''."
    )
    return "\n".join(lines)
