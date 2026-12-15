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
from twin.planning_subject import SELECTED_TAG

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

# Fields carrying entity identifiers whose values must exist in authorized evidence.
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

RELATIVE_SHIFT_RE = re.compile(
    r"\b(?:this|current|next|following|upcoming|coming|previous|prior)\s+shift\b",
    re.I,
)

_STATED_SIZE = re.compile(
    r"\ball\s+(?P<n>\d+)\s+(?:[a-z0-9_-]+\s+){0,3}?"
    r"(?:jobs?|(?:work\s+)?requests?|tasks?|activit(?:y|ies)|orders?|permits?|"
    r"repairs?|areas?|shifts?|trades?|records?|items?|envelopes?|signals?|conflicts?|reviews?|setups?)\b",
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
    drop_fields: list[str] = Field(default_factory=list, max_length=4)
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


def _validate_filters(
    source: str,
    filters: list[Filter],
    *,
    evidence: Any,
    allowed_fields: frozenset[str],
    numeric_fields: frozenset[str],
) -> list[str]:
    """Validate closed schema, enum vocabulary, numeric comparators, and authorized entity IDs."""
    clauses: list[str] = []
    entity_fields = ENTITY_ID_FIELDS.get(source, frozenset())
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
        if f.field in entity_fields:
            authorized = _authorized_values(evidence, source, f.field)
            candidates = [p.strip() for p in norm_val.split(",")] if f.op == "in" else [norm_val]
            for cand in candidates:
                if cand.upper() not in authorized:
                    raise InvalidRead(f"Unknown {f.field} value {cand!r} on {source}")
        if f.op == "in":
            clauses.append(f"{f.field} in {norm_val}")
        else:
            clauses.append(f"{f.field}{f.op}{norm_val}")
    return clauses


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
    """Validate a model-proposed TypedTablePlan against deterministic schema, math, existence, and privacy rules."""
    has_multi_in = any(
        f.op == "in" and len({p.strip().lower() for p in str(f.value).split(",") if p.strip()}) >= 2
        for tr in typed_plan.reads
        for f in tr.where
    )
    for tr in typed_plan.reads:
        if refusal := domain_impossibility_guard(
            question, source=tr.source, allow_or_clarify=(allow_or_clarify or has_multi_in)
        ):
            raise HardGuardError(refusal)

    q_low = question.lower().strip()

    # Enforce explicit stated subject size ("all N jobs", "all N areas", etc.) against real rows.
    if not allow_or_clarify:
        stated_matches = [int(m.group("n")) for m in _STATED_SIZE.finditer(q_low)]
        if stated_matches:
            plan_sizes = {tr.expected_subject_size for tr in typed_plan.reads if tr.expected_subject_size is not None}
            for stated_n in stated_matches:
                if stated_n not in plan_sizes:
                    raise InvalidRead(
                        f"Stated subject size {stated_n} must be verified via expected_subject_size={stated_n}."
                    )

    compiled: list[Read] = []
    for idx, tr in enumerate(typed_plan.reads):
        eff_measure = "" if (tr.op == "count" and tr.measure == "id") else tr.measure
        if eff_measure != tr.measure:
            tr = tr.model_copy(update={"measure": eff_measure})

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
        )
        if (
            tr.source == "work"
            and tr.by == "tag"
            and tr.exclude_unmatched
            and not any(condition(c)[0] == "match" for c in clauses)
        ):
            clauses.append("match=accepted")

        # Bind selected equipment tag server-side so panel selection never leaks to external models.
        if (
            tag
            and "tag" in allowed
            and SELECTED_TAG.search(q_low)
            and not any(condition(c)[0] == "tag" for c in clauses)
            and tr.by != "tag"
        ):
            clauses.append(f"tag={tag}")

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

        # Server-side expansion of prior turn context (never echoes prior IDs or values to the model).
        if tr.from_prior != "none":
            focus_field = last.focus.partition("=")[0] if last.focus else ""
            prior_act = last.activity()
            prior_po = last.assumptions.get("order_id") if isinstance(last.assumptions, dict) else None
            def _cross_table_binding() -> str | None:
                if last.focus and focus_field in allowed:
                    return last.focus
                if prior_act and "activity" in allowed:
                    return f"activity={prior_act}"
                if prior_po and tr.source == "orders":
                    return f"id={prior_po}"
                return None
            if not last.plan:
                if binding := _cross_table_binding():
                    read.where = list(dict.fromkeys([binding, *read.where]))
                else:
                    raise InvalidRead("from_prior requested without an active prior plan")
            else:
                prior = last.plan.subject
                if prior.source != tr.source:
                    if tr.from_prior in {"leading_group", "same_population", "prior_basis"} and (binding := _cross_table_binding()):
                        read.where = list(dict.fromkeys([binding, *read.where]))
                    else:
                        raise InvalidRead(
                            f"from_prior cannot switch tables from {prior.source!r} to {tr.source!r}"
                        )
                else:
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
                        if idx == 0 and prior.link and len(last.plan.reads) > 1:
                            # Replay the preceding linked semi-join chain against current evidence.
                            start = len(last.plan.reads) - 1
                            while start and last.plan.reads[start].link:
                                start -= 1
                            compiled.extend(last.plan.reads[start:-1])
                            read.link = prior.link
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
                        drop_keys = {condition(c)[0] for c in read.where} | {f.strip() for f in tr.drop_fields if f.strip()}
                        kept = [c for c in prior.where if condition(c)[0] not in drop_keys]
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
        elif tr.selection_mode == "default" and read.by and 1 < read.limit < 8:
            read._explicit_rank = True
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
                )
                if not set(sub_clauses) <= set(read.where):
                    raise InvalidRead("subject_where must be a subset of where")
                dropped_clauses = set(read.where) - set(sub_clauses)
                dropped_bounds = [
                    c for c in dropped_clauses if condition(c)[0] in _SCOPE_BOUND_FIELDS
                ]
                if dropped_bounds:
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
        "Table semantics: 'work' is the current/2028 active work list — ALL questions about 'direct hours', 'direct labor', or 'direct cost' by area/risk/mandatory use 'work' (NEVER 'activities'); do NOT add status=candidate for 'active work requests'; "
        "'high risk' means risk='High' only, never 'in High,Medium-High'; proposed=yes means AI-proposed/suggested equipment match, "
        "and match=needs_review means unconfirmed/pending match; "
        "use 'history' ONLY when the question explicitly mentions 2025 or prior/last turnaround (2025 actual_hours/planned_hours/actual_cost/planned_cost; total 2025 actual cost uses op='sum', measure='actual_cost', by=''); "
        "'repairs' holds temporary repairs (closed=no is open, closed=yes is closed; never filter condition='temporary'; "
        "to count temporary repairs per equipment tag use 'repairs' op='count' by='tag'); "
        "'reviews' pending shift reviews use status='review_required' (never 'pending'); "
        "for single-shift headcount ('how many people work on shift N') use 'coverage' op='sum' measure='people' where shift=N (never 'loading'); "
        "for listing crews/people on a shift or ranking shifts by people use 'coverage' op='list' measure='people'; "
        "for scheduled activity hours by trade/area/criticality use 'activities' op='sum' measure='hours' (use 'coverage' for shift-by-shift crew rosters, rotation hours, or per-shift people); "
        "'risk' covers ALL equipment including status='no_iow_stream' (equipment with no IOW stream); 'signals' only holds the 11 monitored instruments; "
        "for single-row superlatives without grouping ('Which equipment has the highest discovery probability?', 'Which job has the lowest score?') use op='max' or op='min' with measure='<field>', by='' so tied leaders are preserved; "
        "'work' has boolean fields has_repair, open_repair, closed_repair (for counting/listing work requests with or without repairs, prefer route='table' on 'work'); "
        "for day/night shifts filter rotation='day'/'night' (never list shift numbers in shift= or shift in); "
        "in 'trades', gap is excess hours over capacity (to list over-capacity trades use 'trades' op='list' measure='gap' where gap > 0) and headroom is spare hours (headroom >= 0); if asked explicitly for negative headroom (< 0), filter headroom < 0 honestly to return 0; "
        "handback fields mechanical/punchlist/blinds/moc are booleans (yes/no, e.g. punchlist=no for incomplete punchlists, never > 0); "
        "conflicts.severity is a string enum (not numeric, never put in rank_by); "
        "activities.shift is a list (filter shift=N, never aggregate shift); permits has no rotation field; "
        "use rank_by ONLY for rank-then-aggregate ('top 10 jobs by cost, summed by area'), while group rankings ('top 3 areas by cost') use by='area', selection_mode='top', limit=3 with rank_by=''."
    )
    return "\n".join(lines)
