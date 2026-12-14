"""Typed table plans, closed schema enums, field classes, validators, and plain-language reading renderer (D25 PR 4)."""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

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
_SHEETS = frozenset({"510-PID-001", "510-PID-002", "510-PID-003", "510-PID-004", "510-PID-005"})
_FAILURES = frozenset({"COR", "ELP", "FOU", "NOF", "OHT", "PLU", "VIB"})
_ROTATIONS = frozenset({"day", "night"})

SCHEMA_ENUMS: dict[str, dict[str, frozenset[str]]] = {
    "work": {
        "area": _AREAS,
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
_PARTITIVE_ALL = re.compile(
    r"\b(?:which|how many|what)\s+(?:ones?\s+)?of\s+all\s+\d+\b|"
    r"\bof\s+all\s+\d+\s+[a-z][a-z\s-]{1,30},",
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
    r"(?:(?P<currency>\$)\s*(?P<cnum>\d[\d,]*(?:\.\d+)?)\s*(?P<cmult>k|m|million|thousand)?\b|"
    r"(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>hours?|hrs?|h\b|usd|dollars?|shifts?|days?|weeks?|barg|degc|people|crews?))",
    re.I,
)
_RANK_LIMIT = re.compile(
    r"\b(?:top|bottom|first|last|highest|lowest)\s+(?P<n>\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty)\b",
    re.I,
)
_BOUND_IN_SUBJECT = re.compile(
    r"\ball\s+(?P<n>\d+)\s+(?:[a-z_-]+\s+){0,3}?(?:in|for|on)\s+(?P<bound>510-[A-Z]|shift\s+\d+)\b",
    re.I,
)
_STATED_SIZE = re.compile(
    r"\ball\s+(?P<n>\d+)\s+(?:[a-z0-9_-]+\s+){0,3}?"
    r"(?:jobs?|(?:work\s+)?requests?|tasks?|activit(?:y|ies)|orders?|permits?|"
    r"repairs?|areas?|shifts?|trades?|records?|items?|envelopes?|signals?|conflicts?|reviews?|setups?)\b",
    re.I,
)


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
    from_prior: Literal["none", "same_population", "narrow", "replace_filter", "regroup"] = "none"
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
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    label: str = Field(min_length=3, max_length=160)
    table_plan: TypedTablePlan | None = None


class ModelEnvelope(BaseModel):
    """Structured zero-prose planner envelope returned by the live LLM."""

    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    action: Literal["execute", "clarify", "unsupported"]
    route: Literal["table", "cypher", "tool", "none"] = "none"
    table_plan: TypedTablePlan | None = None
    cypher: str | None = None
    tool_name: str | None = None
    tool_args: dict[str, Any] | None = None
    options: list[ClarificationDraft] | None = None
    reason_code: str | None = None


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
            if not parts:
                raise InvalidRead(f"Empty 'in' list for {source}.{f.field}")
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
    clauses: list[str] = []
    entity_fields = ENTITY_ID_FIELDS.get(source, frozenset())
    for f in filters:
        if f.field not in allowed_fields:
            raise InvalidRead(f"Unknown field {f.field!r} on {source}")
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


def _validate_grounded_numbers(question: str, typed_plan: TypedTablePlan) -> None:
    """Verify numbers and units stated in the question are bound, not dropped or unit-swapped."""
    cleaned = _ID_TOKEN.sub(" ", question)
    plan_filter_nums: list[tuple[str, float]] = []
    plan_limits: set[int] = set()
    plan_sizes: set[int] = set()
    for tr in typed_plan.reads:
        if tr.selection_mode in {"top", "bottom"} or tr.rank_by:
            plan_limits.add(tr.limit)
        if tr.expected_subject_size is not None:
            plan_sizes.add(tr.expected_subject_size)
        for f in tr.where:
            raw = str(f.value).replace(",", "").strip()
            try:
                plan_filter_nums.append((f.field, float(raw)))
            except ValueError:
                pass

    # 1. Rank limits (digits or spelled numbers like "top three")
    for m in _RANK_LIMIT.finditer(cleaned):
        tok = m.group("n").lower()
        n = _SPELLED_NUMBERS.get(tok) if tok in _SPELLED_NUMBERS else int(tok)
        if n is not None and n not in plan_limits and not any(abs(v - n) < 1e-6 for _, v in plan_filter_nums):
            raise InvalidRead(f"Grounded rank limit {n} is missing from plan")

    # 1b. Stated population sizes ("all 200 jobs", "all 46 jobs in 510-C") must bind to expected_subject_size.
    for m in _STATED_SIZE.finditer(cleaned):
        stated_n = int(m.group("n"))
        if stated_n not in plan_sizes:
            raise InvalidRead(f"Stated population size {stated_n} must be checked via expected_subject_size")

    # 2. Quantities with units ("exceed 1000 hours", "over 400 hours", "$500,000")
    for m in _UNIT_QUANTITY.finditer(cleaned):
        if m.group("currency"):
            val = _parse_float(m.group("cnum"), m.group("cmult"))
            unit = "$"
        else:
            val = _parse_float(m.group("num"))
            unit = m.group("unit")
        matched_any = False
        matched_unit = False
        for fld, fval in plan_filter_nums:
            if abs(fval - val) < 1e-4:
                matched_any = True
                if _unit_compatible(unit, fld):
                    matched_unit = True
                    break
        if matched_any and not matched_unit:
            raise InvalidRead(f"Unit mismatch for {val} {unit}: bound to incompatible field")
        if not matched_any:
            # Allow shift/day counts to bind to expected_subject_size or limit when applicable
            if not (abs(val - round(val)) < 1e-6 and (int(round(val)) in plan_sizes or int(round(val)) in plan_limits)):
                raise InvalidRead(f"Grounded quantity {val} {unit} was dropped from plan")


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
    first_source = typed_plan.reads[0].source
    if refusal := domain_impossibility_guard(question, source=first_source):
        raise HardGuardError(refusal)

    _validate_grounded_numbers(question, typed_plan)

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
            tr.source, tr.where, evidence=evidence, allowed_fields=allowed, numeric_fields=numeric_fields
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

        # Server-side expansion of prior turn context (model never echoes prior IDs or filter values).
        if tr.from_prior != "none":
            if not last.plan:
                raise InvalidRead("from_prior requested without an active prior plan")
            prior = last.plan.subject
            if prior.source != tr.source and tr.from_prior != "regroup":
                raise InvalidRead("from_prior source mismatch with prior plan")
            if tr.from_prior == "same_population":
                merged = list(dict.fromkeys([*prior.where, *read.where]))
                read.where = merged
                read.follow(prior)
            elif tr.from_prior == "narrow":
                merged = list(dict.fromkeys([*prior.where, *read.where]))
                read.where = merged
                read.follow(prior)
            elif tr.from_prior == "replace_filter":
                new_keys = {condition(c)[0] for c in read.where}
                kept = [c for c in prior.where if condition(c)[0] not in new_keys]
                read.where = list(dict.fromkeys([*kept, *read.where]))
                read.follow(prior)
            elif tr.from_prior == "regroup":
                merged = list(dict.fromkeys([*prior.where, *read.where]))
                read.where = merged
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

        # Stated subject size and anti-cheat subject_where enforcement.
        if tr.expected_subject_size is not None:
            read._expected_size = tr.expected_subject_size
            if tr.subject_where is not None:
                sub_clauses = _validate_filters(
                    tr.source, tr.subject_where, evidence=evidence,
                    allowed_fields=allowed, numeric_fields=numeric_fields,
                )
                if not set(sub_clauses) <= set(read.where):
                    raise InvalidRead("subject_where must be a subset of where")
                # Prevent cheating: if subject_where drops a bound attached directly to
                # "all N <noun> in 510-C" (or drops filters on a non-partitive question),
                # check the stated size against read.where instead.
                bound_match = _BOUND_IN_SUBJECT.search(question)
                if bound_match:
                    bound = bound_match.group("bound").upper()
                    if bound.startswith("510-") and f"area={bound}" not in sub_clauses:
                        read._size_filters = None
                    else:
                        read._size_filters = tuple(sub_clauses)
                elif not sub_clauses and read.where and not _PARTITIVE_ALL.search(question):
                    read._size_filters = None
                else:
                    read._size_filters = tuple(sub_clauses)

        compiled.append(read)

    return Plan(reads=compiled)


def render_plan_sentence(plan: Plan, result: Result | None = None) -> str:
    """Render a deterministic plain-English reading of a validated Plan."""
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
        if r.measure:
            head = f"{verb} {display_name(r.measure).lower()} of"
        else:
            head = f"{verb}"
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
        if r.where:
            conds = " and ".join(c.replace("=", " = ").replace("!=", " != ") for c in r.where)
            sentence += f" where {conds}"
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
