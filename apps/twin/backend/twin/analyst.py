"""Short-lived follow-ups and validated, read-only, multi-source planning questions."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import os
import re
import secrets
from threading import Lock
import time
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import ValidationError

from twin import analyst_history as history
from twin import analyst_briefs as briefs, analyst_network as network, analyst_scenarios as trials, planning_answers as simple
from twin.analyst_cypher import (
    _COLON_TOKEN_RE,
    _REL_PATTERN_RE,
    _VARLEN_RE,
    _strip_brace_maps,
    cypher_schema_prompt,
    extract_rel_types,
    render_cypher_reading,
    render_cypher_result,
    run_cypher,
    validate_turnaround_cypher,
)
from twin.analyst_guards import (
    HardGuardError,
    asks_field_status as _field_status,
    averages_counts as _averages_counts,
    domain_impossibility_guard,
    is_blocked as _blocked,
    pre_model_guard,
    propose_local_result,
    unsupported_message,
)
from twin.analyst_plan import (
    Context, INSTRUCTIONS, TOOLS, propose_local, proposes_trial, validate_plan,
)
from twin.analyst_query import MAX_CONDITIONS, InvalidRead, Plan, Read, Result, SizeMismatch, condition, matching_rows, query
from twin.analyst_schema import (
    ClarificationDraft,
    Filter,
    ModelEnvelope,
    RELATIVE_SHIFT_RE,
    TypedRead,
    TypedTablePlan,
    _DIR_GTE,
    _DIR_LTE,
    _DIR_POST_GTE,
    _DIR_POST_LTE,
    _DIR_STRICT_GT,
    _DIR_STRICT_LT,
    _ID_TOKEN,
    _NEGATED_HIGH_RISK,
    _NEGATED_MANDATORY,
    _RANK_LIMIT,
    _ROW_LIMIT_PHRASE,
    _SPELLED_NUMBERS,
    _TEXT_NEG_DIRECT,
    _is_categorical_grounded,
    _is_negated_in_cypher,
    _parse_float,
    _unit_compatible,
    canonical_plan,
    disjunctive_spans,
    disjunction_covered_by_in,
    extract_cypher_in_lists,
    negated_areas,
    render_plan_sentence,
    token_polarity,
    schema_prompt_summary,
    validate_typed_plan,
)
from twin.analyst_sources import Evidence, FIELDS
from twin.analyst_tools import (
    ValidatedToolCall,
    execute_typed_tool,
    render_tool_reading,
    tool_schema_prompt,
    validate_tool_call,
)
from twin.observable import EvidenceUnavailable
from twin.planning_evidence import pack_brief, scope_brief
from twin.planning_materials import order_reference
from twin.planning_subject import SELECTED_REQUEST, SELECTED_TAG, request_lookup
from twin.synthetic_input import require_synthetic_input


@dataclass(frozen=True)
class _ClarificationChoice:
    """Validated clarification option stored server-side for zero-LLM click execution."""

    route: Literal["table", "cypher", "tool"]
    label: str
    plan_meta: dict[str, Any]
    plan: Plan | None = None
    cypher: str | None = None
    tool_call: ValidatedToolCall | None = None
    question: str = ""

_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["reads"], "properties": {
        "reads": {"type": "array", "minItems": 1, "maxItems": 5, "items": {"anyOf": [
            {"type": "object", "required": ["source"], "additionalProperties": False, "properties": {
                "source": {"type": "string", "enum": ["candidate", *TOOLS]}}},
            {
            "type": "object", "additionalProperties": False,
            "required": list(Read.model_fields),
            "properties": {
                "source": {"type": "string", "enum": list(FIELDS)},
                "op": {"type": "string", "enum": ["list", "count", "sum", "avg", "min", "max"]},
                "measure": {"type": "string"}, "by": {"type": "string"},
                "where": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_CONDITIONS},
                "order": {"type": "string", "enum": ["asc", "desc"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30},
                "link": {"type": "string", "enum": ["", "activity", "request", "area", "tag"]},
            },
        }] }},
    },
}


class Threads:
    """A token only refers to a validated read plan. Never store the transcript or answer rows."""
    def __init__(self):
        self._lock = Lock()
        self._entries = OrderedDict()
        self._clarifications = OrderedDict()

    def load(self, token, scope):
        if not token:
            return Context()
        with self._lock:
            entry = self._entries.get(token)
            if entry and entry[0] > time.monotonic() and entry[1] == scope:
                return entry[2]
        raise HTTPException(409, "The conversation expired or the selection changed. Start over on the current plan.")

    def save(self, scope, context):
        key = secrets.token_hex(16)
        with self._lock:
            now = time.monotonic()
            while self._entries and (len(self._entries) >= 256 or next(iter(self._entries.values()))[0] <= now):
                self._entries.popitem(last=False)
            self._entries[key] = (now + 1200, scope, context)
        return key

    def store_clarifications(
        self, token: str, scope, choices: dict[str, _ClarificationChoice | Plan]
    ) -> None:
        """Store validated clarification choices keyed by (token, scope) without touching prior Context."""
        with self._lock:
            now = time.monotonic()
            while self._clarifications and (
                len(self._clarifications) >= 256 or next(iter(self._clarifications.values()))[0] <= now
            ):
                self._clarifications.popitem(last=False)
            self._clarifications[token] = (now + 1200, scope, dict(choices))

    def take_clarification(
        self, token: str, scope, choice_id: str
    ) -> _ClarificationChoice | Plan | None:
        """Consume and return a stored clarification choice for this turn token and exact scope."""
        if not token or not choice_id:
            return None
        with self._lock:
            entry = self._clarifications.get(token)
            if entry and entry[0] > time.monotonic() and entry[1] == scope:
                picked = entry[2].get(choice_id)
                if picked is not None:
                    self._clarifications.pop(token, None)
                return picked
        return None


_REPAIR_FIELDS = frozenset({"has_repair", "open_repair", "closed_repair"})


def _needs_repairs(read: Read) -> bool:
    """Return True when a work read references any repair flag in where, by, or _within."""
    if read.source != "work":
        return False
    if read.by in _REPAIR_FIELDS:
        return True
    if any(condition(c)[0] in _REPAIR_FIELDS for c in read.where):
        return True
    for step in read._within:
        if step.by in _REPAIR_FIELDS or any(condition(c)[0] in _REPAIR_FIELDS for c in step.where):
            return True
    return False


@lru_cache(maxsize=1)
def _d25_system_prompt() -> str:
    """Build the static zero-row system prompt for the D25 structured planner."""
    return "\n\n".join([
        (
            "You translate a Unit 5A turnaround planner's question into one strict JSON object "
            "(ModelEnvelope). Output ONLY valid JSON. No prose, no markdown fences, no explanations."
        ),
        (
            "ModelEnvelope JSON schema:\n"
            '- action: "execute" | "clarify" | "unsupported"\n'
            '- route: "table" | "cypher" | "tool" | "none" (use "none" for clarify/unsupported)\n'
            '- table_plan (only when action="execute" and route="table"): '
            '{"reads": [{"source": "<table>", "op": "list|count|sum|avg|min|max", '
            '"measure": "<numeric field or empty string>", "by": "<field or empty string, never null>", '
            '"where": [{"field": "<f>", "op": "=|!=|>|>=|<|<=|in", "value": "<v>"}], '
            '"order": "desc|asc", "limit": 8, "link": "", '
            '"from_prior": "none|same_population|leading_group|prior_basis|replace_filter|regroup_leaders|regroup_all", '
            '"selection_mode": "default|top|bottom|extreme", "rank_by": "<numeric field or empty string>", '
            '"expected_subject_size": null, "subject_where": null, "exclude_unmatched": true, "show_all_rows": false}]}\n'
            '  (Rules: ALWAYS set measure="" and rank_by="" for op="count" and unranked op="list"; NEVER put "id", "tag", or "request" in measure or rank_by. '
            'ALWAYS set order="desc" unless the question explicitly asks for lowest, fewest, shortest, earliest, tightest, or ascending order. '
            'Keep limit=8 unless the question states a rank count like "top 3" or "top 20", or limit=1 for a single superlative; '
            'set show_all_rows=true (with limit=30) ONLY on op="list" when asking for "all" records or listing every matching trade/area/equipment (NEVER switch op="count" to op="list"). '
            'link is "" unless joining a second read via "activity", "request", "area", or "tag". '
            'by must be "" (never null). Omit expected_subject_size/subject_where or set null unless the question states an explicit count '
            'like "all 200 jobs" or "all 20 jobs in 2025". For partitive "Which of all N jobs are <filter>?", set expected_subject_size=N '
            'and subject_where=[] (or subject bounds) while putting the subset filter in where.)\n'
            '- cypher (only when action="execute" and route="cypher"): single read-only openCypher query string.\n'
            '- tool_name & tool_args (only when action="execute" and route="tool"): typed tool name and argument object.\n'
            '- options (only when action="clarify"): 2 to 3 objects, each {"route": "table", "table_plan": {...}} or '
            '{"route": "cypher", "cypher": "..."} or {"route": "tool", "tool_name": "...", "tool_args": {...}}. No prose labels.\n'
            '- reason_code: "" | "out_of_scope" | "ambiguous" | "unsupported_operation" | "missing_evidence"'
        ),
        (
            "Routing and accuracy rules:\n"
            "1. Prefer route='table' for single-table counts, sums, averages, min/max, lists, rankings, "
            "rank-then-aggregate (use rank_by + selection_mode='top'|'bottom' + limit), and follow-ups (set from_prior).\n"
            "2. Use route='cypher' for cross-table multi-hop joins, P&ID :CONNECTED_TO traversal, or NOT-EXISTS questions.\n"
            "3. Use route='tool' for what-if scenarios (delay, staffing, supplier, reprice), scope comparisons/omissions, "
            "schedule network (path, roster, timing, resources — prefer tool_name='timing' for 'When is ACT-5A-xxx scheduled?' or activity timing/float), "
            "and structured briefs (asset, huddle, lessons, decisions, safety_review, freeze, discovery).\n"
            "4. Use action='clarify' ONLY when the question is genuinely ambiguous (such as an OR between different filter "
            "fields or an unnamed measure) and provide 2 to 3 concrete structured options. Do NOT clarify unambiguous questions "
            "(2025 job cost/hours always use 'history'; shared setups always use 'setups'; top areas by cost always use 'work').\n"
            "5. Use action='unsupported' for out-of-scope, write/approval, forecast, or impossible requests.\n"
            "6. Never drop any number, comparator direction (>, >=, <, <=), area code, or entity ID named in the question. "
            "Never invent unrequested filters. For stated population sizes ('all N jobs', 'of the N jobs in <area>', 'all N areas'), "
            "set expected_subject_size (and subject_where=[] when filtering a subset of all N records).\n"
            "7. For follow-up questions referring to the prior turn's equipment, area, or subset, ALWAYS use route='table' with from_prior "
            "(NEVER write placeholders like '{{prior.tag}}' in Cypher; the server injects the prior focus automatically on route='table' with from_prior='leading_group' even across tables): "
            "use 'same_population' for 'of those'/'of them' narrowing or direct follow-up measures when has_prior_basis is false; "
            "when prior has has_prior_basis=true (the previous turn narrowed a ranked set, e.g. 'How many of those are optional?'), "
            "use 'prior_basis' for a bare sibling measure like 'How many direct hours?' or 'What is the total cost?' to measure the base ranked set; "
            "use 'replace_filter' for 'instead'; use 'leading_group' for 'which of all N areas' or when prior has focus_field set (e.g. 'in that area', 'on that equipment', even across tables). "
            "When selected_shift is true ('this/current/next/previous shift'), omit the shift filter or shift argument and the server binds the resolved panel shift automatically. Never invent earlier filter values."
        ),
        schema_prompt_summary(),
        cypher_schema_prompt(),
        tool_schema_prompt(),
    ])


def _redacted_prior(last: Context) -> list[dict[str, Any]] | str:
    """Return strictly shape-only metadata for the previous turn (zero values, zero IDs)."""
    if not last.plan:
        return last.topic
    focus_field = last.focus.partition("=")[0] if last.focus else ""
    return [
        {
            "source": r.source,
            "op": r.op,
            "measure": r.measure,
            "by": r.by,
            "filtered_fields": [condition(c)[0] for c in r.where],
            "ranked": bool(r._explicit_rank or r._rank_by or r._leading_groups),
            "has_prior_basis": bool(r._within and r.op == "count"),
            "focus_field": focus_field,
            "link": r.link,
        }
        for r in last.plan.reads
    ]


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


class _EmptyPlannerReply(InvalidRead):
    """Raised when the live planner returns an empty or oversized reply (not retried)."""


def _sanitize_retry_error(exc: Exception) -> str | None:
    """Return a zero-row-data, synthetic-safe error summary for retry, or None to abort retry."""
    if isinstance(exc, ValidationError):
        parts = []
        for err in exc.errors()[:3]:
            loc = ".".join(str(p) for p in err.get("loc", ()))
            etype = str(err.get("type", "invalid"))
            if loc == "table_plan.reads" and etype == "too_long":
                parts.append("table_plan.reads max 5; use one read with by='<field>' instead of separate reads per group")
            elif etype == "value_error" and err.get("msg"):
                msg_clean = str(err["msg"]).removeprefix("Value error, ").strip()[:100]
                parts.append(f"{loc}: {msg_clean}" if loc else msg_clean)
            else:
                parts.append(f"{loc}: {etype}" if loc else etype)
        text = "Schema error on " + "; ".join(parts)
    else:
        text = f"{type(exc).__name__}: {exc}"
    text = _CYPHER_ID_RE.sub("<id>", " ".join(text.split()))[:220]
    try:
        require_synthetic_input(text)
    except Exception:
        return None
    return text


def _plan_envelope(
    q,
    last: Context,
    local,
    choice: str,
    cfg,
    tag: str | None,
    *,
    model_question: str | None = None,
    retry_error: str | None = None,
) -> tuple[ModelEnvelope, dict, str, str, bool]:
    """Call the live planner model with zero row data and parse a strict ModelEnvelope."""
    q_text = model_question if model_question is not None else q.question
    request: dict[str, Any] = {
        "question": q_text,
        "view": q.panel,
        "intent": "analysis" if local else choice,
        "prior": _redacted_prior(last),
        "leading_group": last.focus.partition("=")[0] if "=" in last.focus else "",
    }
    if SELECTED_TAG.search(q_text.lower()):
        request["selected_tag"] = True
    if RELATIVE_SHIFT_RE.search(q_text):
        request["selected_shift"] = True
    if retry_error:
        request["previous_validation_error"] = retry_error
    prompt = json.dumps(request, ensure_ascii=False)
    require_synthetic_input(q_text)
    kind = "turnaround-d25-v1"
    effort = (os.getenv("REASON_EFFORT") or "").strip() or None
    raw, cached = simple.call_live_ai_chat(
        cfg,
        cache_kind=kind,
        cache_payload=request,
        system_prompt=_d25_system_prompt(),
        user_prompt=prompt,
        max_tokens=1400,
        timeout=25.0,
        cache_result=False,
        temperature=0.0,
        reasoning_effort=effort,
        response_mode="json_object",
    )
    if not raw or len(raw) > 12000:
        raise _EmptyPlannerReply("Planner returned an empty or oversized reply.")
    cleaned = _strip_json_fences(raw)
    envelope = ModelEnvelope.model_validate_json(cleaned)
    return envelope, request, kind, cleaned, cached


def _tool(e, out, key, tag, shift, last):
    previous_tool = last.plan.reads[0].source if last.plan and len(last.plan.reads) == 1 else None
    prev = last.assumptions if previous_tool == key else {}
    if key in {"delay", "roster", "path"} and (subject := last.activity()):
        # Only a change to the amount replays the original intervention.
        # All readers of a record use the same inspected activity.
        prev = last.assumptions if key == "delay" and trials.delay_correction(e.q.question) else {"activity": subject}
    if key == "unsupported":
        refusal = unsupported_message(e.q.question)
        out.warn(refusal.message)
        if refusal.follow:
            out.follow = list(refusal.follow)
    elif key in {"compare", "omissions"}:
        prior = last.assumptions if previous_tool in {"compare", "reprice", "omissions"} else None
        trials.compare(e, out, prior, cuts=key == "omissions")
    elif key == "timing":
        network.timing(e, out, shift, last.assumptions if last.activity() else {}, tag)
    elif key == "asset":
        briefs.asset(e, out, tag or e.q.tag)
    elif key in {"roster", "path"}:
        {"roster": network.roster, "path": network.path}[key](e, out, prev, tag)
    elif key == "lessons":
        briefs.lessons(e, out, tag or (None if "ACT-2025-" in e.q.question.upper() else e.q.tag))
    elif key == "huddle":
        briefs.huddle(e, out, shift)
    elif key == "delay":
        trials.delay(e, out, prev, tag)
    elif key == "staffing":
        trials.staffing(e, out, prev, tag)
    elif key == "supplier":
        trials.supplier(e, out, prev)
    elif key in {"pack", "scope"}:
        q = e.q if not tag or tag == e.q.tag else e.q.model_copy(update={"tag": tag, "request_id": None})
        if key == "pack":
            section = pack_brief(q, e.package(q.tag), e.schedule, "pack", e.erp["historical_actuals_2025"])
        else:
            section = scope_brief(q, e.comparison, "scope", e.snapshot["items"])
        out.warn(section.limit)
        for fact in section.facts:
            if fact["key"] in section.required:
                out.fact(fact["text"], fact["source"], **{k: fact[k] for k in ("document", "sheet", "pages") if k in fact})
    else:
        {"reprice": trials.reprice, "decisions": briefs.decisions,
         "resources": network.resources, "safety_review": briefs.handback,
         "history_limit": briefs.history_limit,
         "freeze": briefs.freeze, "discovery": briefs.discovery}[key](e, out)


def _run(e, plan, last, tag, shift):
    out = Result()
    selected = None
    for i, read in enumerate(plan.reads):
        try:
            if read.source in TOOLS:
                _tool(e, out, read.source, tag, shift, last)
                selected = None
            else:
                data = e.dataset(read.source)
                if _needs_repairs(read):
                    e.attach_repairs(data)
                following = plan.reads[i + 1] if i + 1 < len(plan.reads) else None
                if (read.source == "activities" and following and following.source == "permits"
                        and following.link == "activity"):
                    if not e.schedule.get("network"):
                        raise EvidenceUnavailable("The activity-to-permit links are unavailable for this issue.")
                    if any(c.startswith(("shift=", "start=", "finish=")) for c in read.where):
                        out.warn("This selection requires scheduled work and a matching draft permit window on that shift.")
                    # A task qualifies only if at least one requested permit checks it.
                    permits = matching_rows(e.dataset("permits"), following.where)
                    linked = {a for p in permits for a in p["activity"]}
                    data.rows = [a for a in data.rows if a["activity"] in linked]
                    data.title = "Activities with matching permit checks"
                    data.source += " · " + e.schedule["network"]["id"]
                if (read.source == "permits" and not e.schedule.get("network")
                        and (read.link or any(c.startswith("activity=") for c in read.where))):
                    raise EvidenceUnavailable("The activity-to-permit links are unavailable for this issue.")
                focus = out.focus
                selected = query(out, read, data, selected)
                if read._supports_previous:
                    out.focus = focus
                if read.source == "orders" and len(selected) == 1 and read.op == "list" and not read.by:
                    out.assumptions = {"order_id": selected[0]["id"]}
                if read.source == "activities" and len(selected) == 1:
                    out.assumptions = {"activity": selected[0]["activity"]}
                if read.source == "permits" and selected:
                    for clause in read.where:
                        if match := re.fullmatch(r"activity=(ACT-5A-\d+)", clause, re.I):
                            out.assumptions = {"activity": match[1].upper()}
        except EvidenceUnavailable as exc:
            selected = []
            out.warn(str(exc))
    if not out.brief.limit:
        out.warn("Planning evidence only.")
    if out.focus and not out.follow:
        out.follow = ["Show the top 3 jobs there by hours"] if out.focus.startswith("area=") else []
    return out


def _serialize_plan(plan: Plan | None) -> dict | None:
    if not plan:
        return None
    route = "tool" if len(plan.reads) == 1 and plan.reads[0].source in TOOLS else "table"
    return {
        "route": route,
        "reads": [
            {
                "source": r.source,
                "op": r.op,
                "measure": r.measure,
                "by": r.by,
                "where": list(r.where),
                "link": r.link,
            }
            for r in plan.reads
        ],
    }


def _serialize_tool(call: ValidatedToolCall) -> dict[str, Any]:
    return {
        "route": "tool",
        "tool": call.tool_name,
        "args": call.args.model_dump(),
    }


def _plan_to_typed(plan: Plan) -> TypedTablePlan | None:
    """Convert a pure-table legacy Plan into a TypedTablePlan for D25 grounding cross-checks."""
    if not plan.reads or any(r.source in TOOLS or r.source not in FIELDS for r in plan.reads):
        return None
    typed_reads: list[TypedRead] = []
    for r in plan.reads:
        filters: list[Filter] = []
        for clause in r.where:
            fld, op, val = condition(clause)
            if op == "~":
                return None
            filters.append(Filter(field=fld, op=op, value=val))
        mode: Literal["default", "top", "bottom", "extreme"] = "default"
        if r._explicit_rank:
            mode = "top" if r.order == "desc" else "bottom"
        typed_reads.append(
            TypedRead(
                source=r.source,
                op=r.op,
                measure=r.measure,
                by=r.by,
                where=filters,
                order=r.order,
                limit=r.limit,
                link=r.link,
                from_prior="same_population" if r._within else "none",
                selection_mode=mode,
                rank_by=r._rank_by,
                expected_subject_size=r._expected_size,
                show_all_rows=bool(r._all_rows),
            )
        )
    return TypedTablePlan(reads=typed_reads)


def _local_passes_d25_grounding(
    local: Plan | None, question: str, evidence: Evidence, last: Context, tag: str | None
) -> bool:
    """Return True only when a legacy local table Plan also passes D25 grounding validation."""
    if not local:
        return False
    typed = _plan_to_typed(local)
    if typed is None:
        return False
    try:
        validate_typed_plan(typed, question, evidence=evidence, last=last, tag=tag)
    except (InvalidRead, ValidationError, HardGuardError):
        return False
    return True


def _result_signature(res: Result) -> tuple:
    facts = tuple(f.get("text", "") for f in res.brief.facts)
    tables = tuple(
        (
            t.get("title", ""),
            tuple(t.get("columns") or ()),
            tuple(tuple(row) for row in (t.get("rows") or ())),
        )
        for t in res.tables
    )
    return (facts, tables)


_CYPHER_ID_RE = re.compile(
    r"\b(?:WR-5A-\d+|ACT-5A-\d+|PTW-5A-\d+|LOTO-5A-ENV\d+|ENV-510-\d+|PO-REF-A-\d+-\d+|"
    r"TR-510-\d+|ACT-2025-\d+|PSV-\d+|SIMOPS-(?:5A-)?\d+|CR-5A-\d+|RT-ZONE-[A-Z0-9-]+|"
    r"IOW-5A-[A-Z0-9-]+|CL-[A-Z]+-\d{3}-[A-Z]-[A-Z0-9-]+|[A-Z]{1,2}-\d{4}[A-Z]?)\b"
)
_CYPHER_IGNORE_NUM_RE = re.compile(
    r"\b(?:5A|T-\d+|P\d{2}|2025|2028|WR-5A-\d+|ACT-5A-\d+|PTW-5A-\d+|LOTO-5A-ENV\d+|ENV-510-\d+|"
    r"PO-REF-A-\d+-\d+|TR-510-\d+|ACT-2025-\d+|PSV-\d+|SIMOPS-(?:5A-)?\d+|CR-5A-\d+|"
    r"RT-ZONE-[A-Z0-9-]+|IOW-5A-[A-Z0-9-]+|CL-[A-Z]+-\d{3}-[A-Z]-[A-Z0-9-]+|\d{3}-[A-Z]|[A-Z]{1,2}-\d{4}[A-Z]?)\b",
    re.I,
)


_CYPHER_BOOL_PROPS = frozenset({
    "mandatory", "critical", "downtime", "proposed",
    "has_repair", "open_repair", "closed_repair", "closed",
    "late", "long_lead",
    "mechanical", "punchlist", "blinds", "moc",
})


_CYPHER_ENTITY_PROPS = frozenset({"id", "tag", "request", "activity", "origin", "envelope"})
_CYPHER_PATTERN_PRED_RE = re.compile(
    r"^(NOT\s+)?(?:EXISTS\s*\(\s*)?\(\s*([^()]*)\)\s*(?:<-\[|-\[)\s*([^\[\]]*)\](?:->|-)\s*\(\s*([^()]*)\)(?:\s*\))?$",
    re.I,
)
_CYPHER_NULL_PRED_RE = re.compile(r"^\w+\.(\w+)\s+IS\s+(NOT\s+)?NULL$", re.I)
_CYPHER_PROP_JOIN_RE = re.compile(r"^(\w+)\.(\w+)\s*(=|<>|!=|<|>|<=|>=)\s*(\w+)\.(\w+)$", re.I)
_CYPHER_PROP_VAR_RE = re.compile(r"^(\w+)\.(\w+)\s*(=|<>|!=|<|>|<=|>=)\s*(\w+)$", re.I)
_CYPHER_VAR_PROP_RE = re.compile(r"^(\w+)\s*(=|<>|!=|<|>|<=|>=)\s*(\w+)\.(\w+)$", re.I)
_CYPHER_VAR_NEQ_RE = re.compile(r"^(\w+)\s*(?:<>|!=)\s*(\w+)$", re.I)
_CYPHER_ALIAS_NUM_RE = re.compile(r"^(\w+)\s*(=|<>|!=|>|>=|<|<=)\s*(-?\d+(?:\.\d+)?)$", re.I)
_CYPHER_FUNC_NUM_RE = re.compile(r"^(?:size|length|count)\s*\([^()]+\)\s*(=|<>|!=|>|>=|<|<=)\s*(-?\d+(?:\.\d+)?)$", re.I)
_CYPHER_LIT_IN_PROP_RE = re.compile(
    r"^(NOT\s+)?(?:'([^']*)'|(-?\d+(?:\.\d+)?)|([A-Za-z_][A-Za-z0-9_]*))\s+IN\s+(\w+)\.(\w+)$",
    re.I,
)
_CYPHER_STR_PRED_RE = re.compile(r"^(NOT\s+)?(?:(?:toLower|toUpper)\s*\(\s*)?\w+\.(\w+)(?:\s*\))?\s*(=|<>|!=)\s*'([^']*)'$", re.I)
_CYPHER_STR_REV_RE = re.compile(r"^(NOT\s+)?'([^']*)'\s*(=|<>|!=)\s*(?:(?:toLower|toUpper)\s*\(\s*)?\w+\.(\w+)(?:\s*\))?$", re.I)
_CYPHER_STR_MATCH_RE = re.compile(r"^(NOT\s+)?\w+\.(\w+)\s+(STARTS\s+WITH|ENDS\s+WITH|CONTAINS)\s+'([^']*)'$", re.I)
_CYPHER_IN_PRED_RE = re.compile(r"^(NOT\s+)?\w+\.(\w+)\s+IN\s*\[([^\]]*)\]$", re.I)
_CYPHER_NUM_PRED_RE = re.compile(r"^\w+\.(\w+)\s*(=|<>|!=|>|>=|<|<=)\s*(-?\d+(?:\.\d+)?)$", re.I)
_CYPHER_NUM_REV_RE = re.compile(r"^(-?\d+(?:\.\d+)?)\s*(=|<>|!=|>|>=|<|<=)\s*\w+\.(\w+)$", re.I)
_CYPHER_BOOL_PRED_RE = re.compile(r"^(NOT\s+)?\w+\.(\w+)\s*(=|<>|!=)\s*(true|false)$", re.I)
_CYPHER_BOOL_BARE_RE = re.compile(r"^(NOT\s+)?\w+\.(\w+)$", re.I)
_SPELLED_HOP_WORDS = "|".join(sorted(_SPELLED_NUMBERS, key=len, reverse=True))
_HOP_LIMIT_RE = re.compile(
    rf"\b(?:(?P<qual>within|up\s+to|at\s+most|no\s+more\s+than)\s+)?"
    rf"(?P<n>\d+|{_SPELLED_HOP_WORDS})\s+(?:hops?|steps?)\b",
    re.I,
)
_MATCH_EDGE_RE = re.compile(
    r"\(([^()]*)\)\s*(?:<-\[|-\[)([^\[\]]*)\](?:->|-)\s*(?=\(([^()]*)\))",
    re.I,
)
_MATCH_NODE_RE = re.compile(r"\(\s*(\w*)\s*((?::\s*\w+\s*)+)\)", re.I)
_NULL_SUBJ_MOD = (
    r"(?:(?:open|active|critical|mandatory|high[- ]risk|scheduled|planned|"
    r"shift|area|temporary|field|simops|unit)\s+)?"
)
_NULL_SUBJ_NOUN = (
    r"(?:work(?:\s+requests?)?|jobs?|requests?|tickets?|scope(?:\s+items?)?|items?|"
    r"activit(?:y|ies)|tasks?|orders?|parts?|materials?|permits?|reviews?|conflicts?|"
    r"repairs?|equip(?:ment)?|assets?|tags?|setups?|labor|trades?|crafts?|signals?|"
    r"risks?|handbacks?|punches?|logistics?|overloads?|coverage|connections?|"
    r"relief(?:\s+valves?)?|records?|rows?|entries)"
)
_NULL_Q_HEAD = re.compile(
    rf"^\s*(?:which|what|how\s+many|list(?:\s+all|\s+the)?|show(?:\s+all|\s+the)?|"
    rf"find(?:\s+all|\s+the)?|count(?:\s+all|\s+the)?|get(?:\s+all|\s+the)?)"
    rf"(?:\s+(?:of\s+the|the|all))?"
    rf"\s+{_NULL_SUBJ_MOD}{_NULL_SUBJ_NOUN}"
    rf"(?:\s+(?:in\s+\d{{3}}-[a-z]|on\s+shift\s*#?\s*\d+))?"
    rf"\s+(?:have|has|had|are|is|were|was|do|does|did|"
    rf"don['\u2019]?t|doesn['\u2019]?t|didn['\u2019]?t|aren['\u2019]?t|isn['\u2019]?t|haven['\u2019]?t|hasn['\u2019]?t|"
    rf"with|without|lacking|lack|lacks|missing|whose|where)\b",
    re.I,
)
_NULL_BRIDGE = re.compile(
    r"^(?:\s*(?:not|never|no|without|lacking|lack|lacks|missing|blank|empty|null|"
    r"unassigned|unknown|tbd|none|absent|omitted|unset|yet|still|currently|"
    r"have|has|had|got|having|assigned|confirmed|named|listed|known|recorded|"
    r"set|designated|valid|active|specified|a|an|the|any|their|its|our)\b)*\s*$",
    re.I,
)
_NULL_DET = r"(?:an?\s+|the\s+|any\s+|their\s+|its\s+|our\s+)?"
_NULL_ADV = r"(?:(?:yet|still|currently)\s+)?"
_NULL_MOD = r"(?:(?:assigned|confirmed|named|listed|known|recorded|set|designated|valid|active|specified)\s+)?"
_NULL_VERB = rf"(?:{_NULL_ADV}(?:have|has|had|got|having|assigned|carrying|list(?:ed|ing)?|show(?:n|ing)?|include(?:d|s)?|contain(?:s|ing)?)\s+)?"
_MISSING_NULL_PRE = re.compile(
    rf"(?:"
    rf"\b(?:not|without|never)\s+{_NULL_VERB}{_NULL_DET}{_NULL_MOD}|"
    rf"\b(?:no|missing|blank|empty|null|unassigned|unknown|tbd|none|absent|omitted|unset|lack(?:s|ing)?)\s+{_NULL_DET}{_NULL_MOD}|"
    rf"\b(?:aren['\u2019]?t|isn['\u2019]?t|weren['\u2019]?t|wasn['\u2019]?t|don['\u2019]?t|doesn['\u2019]?t|didn['\u2019]?t|haven['\u2019]?t|hasn['\u2019]?t)\s+{_NULL_VERB}{_NULL_DET}{_NULL_MOD}|"
    rf"\bnon[- ]"
    rf")$",
    re.I,
)
_NULL_SCOPE_TAIL = re.compile(
    r"^\s*(?:(?:in\s+\d{3}-[a-z]|on\s+shift\s*#?\s*\d+)\s*)*$",
    re.I,
)
_CLAUSE_NEG_TOKEN = re.compile(
    r"(?:\b(?:not|never|no|without|neither|nor|"
    r"aren['\u2019]?t|isn['\u2019]?t|weren['\u2019]?t|wasn['\u2019]?t|"
    r"don['\u2019]?t|doesn['\u2019]?t|didn['\u2019]?t|haven['\u2019]?t|hasn['\u2019]?t|"
    r"won['\u2019]?t|can['\u2019]?t|cannot|couldn['\u2019]?t|wouldn['\u2019]?t|shouldn['\u2019]?t|"
    r"missing|blank|empty|null|unassigned|unknown|tbd|none|absent|omitted|unset|lack(?:s|ing)?|"
    r"except|excluding|exclude|other\s+than|free\s+of|zero|apart\s+from|besides|"
    r"instead\s+of|rather\s+than|nothing|nobody|"
    r"need(?:s|ing)?|await(?:s|ing)?|pending|yet\s+to)\b|"
    r"\w+n['\u2019]t\b|\bnon[- ])",
    re.I,
)
_MISSING_NULL_POST = re.compile(
    r"^\s*(?:"
    r"(?:(?:field|value|name|column|date)\s+)?(?:"
    r"(?:is|are|was|were)(?:\s+not|n['\u2019]t)\s+(?:(?:yet|still|currently)\s+)?(?:set|assigned|listed|named|recorded|known|filled|provided)|"
    r"(?:has|have)(?:\s+not|n['\u2019]t)\s+(?:(?:yet|still)\s+)?been\s+(?:set|assigned|listed|named|recorded|provided)|"
    r"(?:is|are|was|were)\s+(?:(?:still|currently)\s+)?(?:missing|blank|empty|null|unassigned|unknown|tbd|none|absent|omitted|unset)|"
    r"not\s+(?:yet\s+)?(?:set|assigned|listed|named|recorded|known|filled|provided))|"
    r"(?:missing|blank|empty|null|unassigned|unknown|tbd|absent|omitted|unset))\b",
    re.I,
)
_PRESENT_NULL_PRE = re.compile(
    rf"(?:^|\s)(?:have|has|had|having|with|carry|carries|carrying|list|lists|listing|show|shows|showing|"
    rf"assigned|named|recorded)\s+(?:an?\s+|the\s+|some\s+|their\s+|its\s+)?{_NULL_MOD}$",
    re.I,
)
_PRESENT_NULL_POST = re.compile(
    r"^\s*(?:(?:field|value|name|column)\s+)?(?:"
    r"(?:is|are|was|were)\s+(?:set|assigned|present|listed|named|recorded|known|filled|provided|non[- ]?empty)|"
    r"(?:has|have)\s+been\s+(?:set|assigned|listed|named|recorded|provided)|"
    r"(?:assigned|set|present|recorded|known))\b",
    re.I,
)


def _match_null_clause(body: str, cue_pat: str, full_prefix: str) -> tuple[bool, bool, bool]:
    """Check whether `body` fullmatches `<_NULL_BRIDGE><cue>[post-pred]<_NULL_SCOPE_TAIL>`.

    Returns (valid_shape, is_present_form, is_missing_form).
    """
    neg_hits = len(_CLAUSE_NEG_TOKEN.findall(full_prefix + body))
    for m in re.finditer(cue_pat, body, re.I):
        pre = body[:m.start()]
        if not _NULL_BRIDGE.fullmatch(pre):
            continue
        after = body[m.end():]
        m_miss_post = _MISSING_NULL_POST.match(after)
        m_pres_post = _PRESENT_NULL_POST.match(after)
        full_pre = full_prefix + pre
        if m_miss_post and _NULL_SCOPE_TAIL.fullmatch(after[m_miss_post.end():]):
            return True, False, (neg_hits == 1)
        if m_pres_post and _NULL_SCOPE_TAIL.fullmatch(after[m_pres_post.end():]):
            return True, (neg_hits == 0), False
        after_np = re.sub(r"^\s*(?:field|value|name|column)\b", "", after, count=1, flags=re.I)
        if _NULL_SCOPE_TAIL.fullmatch(after_np):
            is_miss = bool(neg_hits == 1 and _MISSING_NULL_PRE.search(full_pre))
            is_pres = bool(neg_hits == 0 and _PRESENT_NULL_PRE.search(full_pre))
            return True, is_pres, is_miss
    return False, False, False


def _prop_null_polarity(prop_cue: str, question: str) -> tuple[bool, bool]:
    """Return (allow_is_not_null, allow_is_null) bound to `prop_cue`.

    Whole-question closed-grammar allowlist:
    - Rejects multi-sentence / semicolon instructions (zero unchecked text after the clause).
    - Requires `_NULL_Q_HEAD` at position 0.
    - Allows 1 clause, or 2 clauses joined by `but`, where EVERY clause must fullmatch the
      closed `<_NULL_BRIDGE><property-cue>[post-pred]<_NULL_SCOPE_TAIL>` grammar (so no
      exclusion or inversion text can hide before `but` or after the cue).
    - `IS NULL` requires `neg_hits == 1`; `IS NOT NULL` requires `neg_hits == 0`.
    """
    q_low = re.sub(r"\s*[?.]\s*$", "", question.strip().lower())
    if not q_low or re.search(r"[.?!;,]", q_low):
        return False, False
    head_m = _NULL_Q_HEAD.match(q_low)
    if not head_m:
        return False, False
    parts = re.split(r"\bbut\b", q_low[head_m.end():])
    if len(parts) > 2:
        return False, False
    any_cue = "|".join(f"(?:{p})" for p in _CYPHER_NULL_PROP_CUES.values())
    if len(parts) == 2:
        # Both halves around "but" must strictly fullmatch the closed property-predicate shape.
        ok0, _, _ = _match_null_clause(parts[0], any_cue, q_low[:head_m.end()])
        ok1, _, _ = _match_null_clause(parts[1], any_cue, "")
        if not (ok0 and ok1):
            return False, False

    allow_not_null = False
    allow_null = False
    for idx, part in enumerate(parts):
        prefix = q_low[:head_m.end()] if idx == 0 else ""
        valid, is_pres, is_miss = _match_null_clause(part, prop_cue, prefix)
        if valid:
            if is_pres:
                allow_not_null = True
            if is_miss:
                allow_null = True
    return (allow_not_null and not allow_null), allow_null
_CYPHER_LABEL_CUES: dict[str, str] = {
    "repair": r"\b(?:repairs?|clamps?|clips?|leaks?|patches?|temporary|tr-510-\d+)\b",
    "permit": r"\b(?:permits?|ptw-5a-\d+|loto|isolation|envelopes?)\b",
    "order": r"\b(?:orders?|pos?|po-ref|materials?|parts?|spares?|deliver(?:y|ies)|suppliers?|vendors?|kits?|kitted|kitting|back[- ]?order\w*|long[- ]lead|promised|lead\s+time|slack)\b",
    "activity": r"\b(?:activit(?:y|ies)|tasks?|schedule|scheduled|act-5a-\d+|shifts?)\b",
    "review": r"\b(?:reviews?|simops)\b",
    "signal": r"\b(?:signals?|monitoring|alarms?|alerts?|sensors?|vibration|telemetry|instruments?|excursions?|iows?|readings?|operating\s+windows?)\b",
    "risk": r"\b(?:risks?|mitigations?|hazards?|discovery|likelihood|probabilit(?:y|ies)|openings?|extra\s+work)\b",
    "history": r"\b(?:histor(?:y|ical)|2025|last\s+(?:turnaround|outage|event)|prior\s+(?:turnaround|outage|event)|previous\s+(?:turnaround|outage|event)|actuals?|act-2025-\d+|lessons?|overruns?)\b",
    "relief": r"\b(?:relief|psv|prvs?|valves?|safety\s+valves?)\b",
    "equipment": r"\b(?:equip(?:ment)?|tags?|assets?|vessels?|exchangers?|pumps?|towers?|columns?|drums?|compressors?|heaters?|reactors?|separators?|coolers?|furnaces?|strippers?|valves?|fin[- ]fans?|items?|units?|systems?|machines?|lines?|connect(?:ed|s|ion)?|neighbors?|neighbours?|upstream|downstream|hops?|steps?|[a-z]{1,2}-\d{4}[a-z]?)\b",
    "setup": r"\b(?:setups?|scaffolds?|cranes?|blinds?|rigging|staging|support)\b",
    "labor": r"\b(?:labor|labour|crafts?|trades?|crews?|hours?|manhours?)\b",
    "trade": r"\b(?:trades?|crafts?|disciplines?|crews?)\b",
    "coverage": r"\b(?:shifts?|crews?|rosters?|people|headcount|staff|workers?|activit(?:y|ies)|tasks?|coverage|day|night|hours?)\b",
    "handback": r"\b(?:handbacks?|punches?|punchlist|turnovers?|mechanical\s+completion|packages?)\b",
    "work": r"\b(?:work|jobs?|requests?|tickets?|scope|items?|notifications?|submissions?|wr-5a-\d+)\b",
    "conflict": r"\b(?:conflicts?|simops|clashes?)\b",
    "logistics": r"\b(?:logistics?|cranes?|lifts?|staging|laydown|deliver(?:y|ies)|hazards?)\b",
    "loading": r"\b(?:loading|headcount|staffing|manpower|people|workforce)\b",
    "overload": r"\b(?:overloads?|overloaded|bottlenecks?|excess|over\s+capacity)\b",
    "connection": r"\b(?:connections?|lines?|piping|pipes?|connect(?:ed|s|ing)?|p&ids?|pid|sheets?|schematics?|upstream|downstream|neighbors?|neighbours?|flow(?:s|ing)?)\b",
}
_CYPHER_REL_CUES: dict[str, str] = {
    "CONNECTED_TO": r"\b(?:connect(?:ed|s|ion|ing)?|neighbors?|neighbours?|upstream|downstream|hops?|steps?|links?|reach(?:able)?|adjacent|p&ids?|pid|feeds?|fed\s+by|lines?|piping|pipes?|process|flow(?:s|ing)?|sheets?|schematics?|paths?|network|topology)\b",
    "HAS_REPAIR": _CYPHER_LABEL_CUES["repair"],
    "PROTECTS": _CYPHER_LABEL_CUES["relief"],
    "COVERS": _CYPHER_LABEL_CUES["handback"],
    "FOR_PERMIT": _CYPHER_LABEL_CUES["permit"],
    "FOR_ACTIVITY": _CYPHER_LABEL_CUES["activity"],
    "OF_TRADE": _CYPHER_LABEL_CUES["trade"],
    "FOR_REQUEST": _CYPHER_LABEL_CUES["work"],
    "ON_EQUIPMENT": _CYPHER_LABEL_CUES["equipment"],
    "FOR_EQUIPMENT": _CYPHER_LABEL_CUES["equipment"],
}
_CYPHER_NULL_PROP_CUES: dict[str, str] = {
    "owner": r"\b(?:owners?|leads?|responsible)\b",
    "issuer": r"\b(?:issuers?|issued\s+by|authorities?)\b",
    "promise": r"\b(?:promise(?:\s+dates?)?|promised|delivery\s+dates?|dates?|eta)\b",
    "envelope": r"\b(?:envelopes?|loto|isolations?)\b",
    "reviewers": r"\b(?:reviewers?)\b",
    "tag": r"\b(?:equipment\s+tags?|tags?|equip(?:ment)?|assets?)\b",
    "area": r"\b(?:areas?|zones?|units?)\b",
    "status": r"\b(?:status(?:es)?|states?)\b",
    "trade": r"\b(?:trades?|crafts?|disciplines?)\b",
    "group": r"\b(?:groups?|originators?|departments?)\b",
    "line": r"\b(?:lines?|piping)\b",
    "sheet": r"\b(?:sheets?|p&ids?|drawings?)\b",
    "hours": r"\b(?:hours?|manhours?|estimates?)\b",
    "cost": r"\b(?:costs?|budget|dollars?|\$)\b",
    "float_hours": r"\b(?:float|slack)\b",
    "hazard": r"\b(?:hazards?)\b",
}


def _check_cypher_entity(prop: str, val: str, is_neg: bool, question: str, q_ids: set[str], sel_upper: str) -> None:
    up = val.upper()
    if up not in q_ids and up != sel_upper:
        raise InvalidRead(f"Invented {prop} {val!r} in Cypher filter.")
    if up in q_ids:
        has_pos, has_neg = token_polarity(rf"(?<![A-Za-z0-9_-]){re.escape(val.lower())}(?![A-Za-z0-9_-])", question)
        if is_neg and not has_neg:
            raise InvalidRead(f"Negated entity filter {prop} != {val!r} is not negated in the question.")
        if not is_neg and has_neg and not has_pos:
            raise InvalidRead(f"Positive entity filter {prop} = {val!r} contradicts negated entity in the question.")
    elif is_neg and not _TEXT_NEG_DIRECT.search(question):
        raise InvalidRead(f"Negated entity filter {prop} != {val!r} is not negated in the question.")


def _verify_cypher_grounding(
    question: str,
    validated_cypher: str,
    *,
    allow_or_clarify: bool,
    selected_tag: str | None = None,
) -> None:
    """Fail-closed grounding of Cypher MATCH maps and WHERE conjuncts against the user question."""
    lim_match = re.search(r"\bLIMIT\s+(\d+)\s*$", validated_cypher, flags=re.I)
    limit_val = int(lim_match.group(1)) if lim_match else None
    filter_clause = re.split(r"\bRETURN\b", validated_cypher, maxsplit=1, flags=re.I)[0]
    filter_clause = re.sub(r"\b(?:LIMIT|SKIP)\s+\d+\b", " ", filter_clause, flags=re.I)
    filter_no_str = re.sub(r"'[^']*'|\"[^\"]*\"", "''", filter_clause)
    if re.search(r"\b(?:OR|XOR)\b", filter_no_str, re.I):
        raise InvalidRead("Cypher WHERE clause may not use OR or XOR combinators; use IN [...] or clarify.")
    # Allow pattern predicates like NOT (w)-[:HAS_REPAIR]->(:Repair), but refuse grouped boolean NOT (...).
    for nm in re.finditer(r"\bNOT\s*\(", filter_no_str, re.I):
        tail = filter_no_str[nm.start():]
        if not re.match(r"NOT\s*\(\s*\w*(?::\w+)?\s*\)\s*(?:<-\[|-\[)", tail, re.I):
            raise InvalidRead("Grouped NOT (...) in Cypher WHERE clause is not supported.")

    # Split MATCH head vs WHERE clauses cleanly without swallowing trailing WITH / MATCH / ORDER BY clauses
    # (never split on STARTS WITH / ENDS WITH or property accesses like w.match).
    with_aliases = {m.group(1).lower() for m in re.finditer(r"\bAS\s+([A-Za-z_][A-Za-z0-9_]*)\b", filter_clause, re.I)}
    for wm in re.finditer(
        r"(?<!STARTS\s)(?<!ENDS\s)\bWITH\b\s+(.*?)(?=(?<!\.)(?<!STARTS\s)(?<!ENDS\s)\b(?:WHERE|OPTIONAL\s+MATCH|MATCH|ORDER\s+BY|RETURN|LIMIT|SKIP)\b|$)",
        filter_clause,
        re.I | re.S,
    ):
        for seg in wm.group(1).split(","):
            seg = seg.strip()
            if m_as := re.search(r"\bAS\s+([A-Za-z_][A-Za-z0-9_]*)\s*$", seg, re.I):
                with_aliases.add(m_as.group(1).lower())
            elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", seg):
                with_aliases.add(seg.lower())
    where_parts = re.split(r"\bWHERE\b", filter_clause, flags=re.I)
    match_head = where_parts[0]
    conjuncts: list[str] = []
    for part in where_parts[1:]:
        body = re.split(
            r"(?<!\.)(?<!STARTS\s)(?<!ENDS\s)\b(?:WITH|OPTIONAL\s+MATCH|MATCH|ORDER\s+BY|RETURN|LIMIT|SKIP)\b",
            part,
            maxsplit=1,
            flags=re.I,
        )[0]
        for c in re.split(r"\bAND\b", body, flags=re.I):
            c = c.strip()
            if c:
                conjuncts.append(c)
    q_upper = question.upper()
    sel_upper = selected_tag.upper() if selected_tag else ""
    c_upper = filter_clause.upper()
    spans = disjunctive_spans(question) if allow_or_clarify else []
    has_disj = bool(spans)

    def _in_disj(pos: int) -> bool:
        return has_disj and any(s <= pos < e for s, e in spans)

    # 1. Forward & reverse area grounding: every area in question (outside 'or') must appear with matching polarity,
    #    and every area literal in MATCH maps or WHERE must appear in the question.
    neg_areas = negated_areas(question)
    q_areas: set[str] = set()
    disj_areas: list[str] = []
    for m_area in re.finditer(r"\b\d{3}-[A-Z]\b", question, re.I):
        area = m_area.group(0).upper()
        q_areas.add(area)
        if _in_disj(m_area.start()):
            disj_areas.append(area)
        elif area not in c_upper:
            raise InvalidRead(f"Cypher query dropped area {area} from MATCH/WHERE filters.")
    if disj_areas and not any(a in c_upper for a in disj_areas):
        raise InvalidRead("Cypher clarification option dropped all disjunctive areas named in the question.")
    for cypher_area in set(re.findall(r"\b\d{3}-[A-Z]\b", c_upper)):
        if cypher_area not in q_areas:
            raise InvalidRead(f"Invented area {cypher_area} in Cypher query does not appear in question.")
    for area in q_areas:
        if area not in c_upper:
            continue
        area_esc = re.escape(area)
        direct_neg = any(
            re.fullmatch(rf"\w+\.AREA\s*(?:<>|!=)\s*['\"]{area_esc}['\"]", cj.upper())
            or re.fullmatch(rf"['\"]{area_esc}['\"]\s*(?:<>|!=)\s*\w+\.AREA", cj.upper())
            or re.fullmatch(
                rf"NOT\s+\w+\.AREA\s*(?:=\s*['\"]{area_esc}['\"]|IN\s*\[[^\]]*['\"]{area_esc}['\"][^\]]*\])",
                cj.upper(),
            )
            for cj in conjuncts
        )
        direct_pos_map = bool(re.search(rf"\bAREA\s*:\s*['\"]{area_esc}['\"]", match_head.upper()))
        direct_pos_conj = any(
            re.fullmatch(rf"\w+\.AREA\s*=\s*['\"]{area_esc}['\"]", cj.upper())
            or re.fullmatch(rf"['\"]{area_esc}['\"]\s*=\s*\w+\.AREA", cj.upper())
            or re.fullmatch(rf"\w+\.AREA\s+IN\s*\[[^\]]*['\"]{area_esc}['\"][^\]]*\]", cj.upper())
            for cj in conjuncts
        )
        if area in neg_areas:
            if not direct_neg or direct_pos_map or direct_pos_conj:
                raise InvalidRead(f"Negated area {area} requires a negated area conjunct in Cypher WHERE.")
        else:
            if direct_neg or not (direct_pos_map or direct_pos_conj):
                raise InvalidRead(f"Positive area {area} requires a positive MATCH/WHERE area conjunct in Cypher.")

    # 2. Forward & reverse entity ID grounding: IDs in question (outside 'or') must appear in filters,
    #    and IDs in MATCH/WHERE must come from the question or selected_tag.
    q_ids: set[str] = set()
    disj_ids: list[str] = []
    for m_id in _CYPHER_ID_RE.finditer(q_upper):
        ident = m_id.group(0).upper()
        q_ids.add(ident)
        if _in_disj(m_id.start()):
            disj_ids.append(ident)
        elif ident not in c_upper:
            raise InvalidRead(f"Cypher query dropped identifier {ident} from MATCH/WHERE filters.")
    if disj_ids and not any(t in c_upper for t in disj_ids):
        raise InvalidRead("Cypher clarification option dropped all disjunctive identifiers named in the question.")
    for cypher_id in set(_CYPHER_ID_RE.findall(c_upper)):
        if cypher_id not in q_ids and cypher_id != sel_upper:
            raise InvalidRead(f"Invented entity identifier {cypher_id} in Cypher query does not appear in question.")

    # 3. Inspect MATCH nodes/paths/map literals and EVERY WHERE conjunct through a fail-closed allowlist.
    #    Collect cypher_nums from WHERE numeric conjuncts and MATCH map values; derive hop ranges from -[...]-.
    cypher_nums: set[float] = set()
    hop_ranges: list[tuple[int, int]] = []
    for rel_inner in _REL_PATTERN_RE.findall(filter_no_str):
        if "*" not in rel_inner:
            continue
        vm = _VARLEN_RE.search(rel_inner)
        if not vm:
            raise InvalidRead(f"Unsupported variable-length Cypher relationship: {rel_inner!r}")
        low_s, high_s = vm.group(1), vm.group(2)
        if ".." in rel_inner:
            if not high_s:
                raise InvalidRead("Unbounded variable-length paths are not allowed.")
            hop_ranges.append((int(low_s) if low_s else 1, int(high_s)))
        else:
            if not low_s:
                raise InvalidRead("Unbounded variable-length paths are not allowed.")
            n_ex = int(low_s)
            hop_ranges.append((n_ex, n_ex))
    if filter_no_str.count("*") != len(hop_ranges):
        raise InvalidRead("Unparsed '*' operator or variable-length path in Cypher MATCH/WHERE.")
    found_bools: set[tuple[str, str]] = set()

    # Allow :Equipment as a structural schema hub when it bridges two grounded non-equipment labels.
    all_match_labels = {
        lbl.lower()
        for cl in re.split(r"(?=\b(?:OPTIONAL\s+)?MATCH\b)", match_head, flags=re.I)
        if cl.strip()
        for lbl in _COLON_TOKEN_RE.findall(_REL_PATTERN_RE.sub(" ", _strip_brace_maps(cl)[0]))
    }
    grounded_non_eq = {
        lbl for lbl in all_match_labels
        if lbl != "equipment" and lbl in _CYPHER_LABEL_CUES and token_polarity(_CYPHER_LABEL_CUES[lbl], question)[0]
    }
    eq_acts_as_bridge = "equipment" in all_match_labels and len(all_match_labels) >= 2 and bool(grounded_non_eq)

    def _label_grounded_pos(lbl: str) -> bool:
        if lbl not in _CYPHER_LABEL_CUES:
            return False
        if token_polarity(_CYPHER_LABEL_CUES[lbl], question)[0]:
            return True
        if lbl == "equipment" and eq_acts_as_bridge:
            return True
        if lbl == "equipment" and sel_upper and sel_upper in c_upper and re.search(
            r"\b(?:this|selected|current|here|it)\b", question, re.I
        ):
            return True
        return False

    # 3a. Validate MATCH node labels, required MATCH paths, and inline map literals {prop: val, ...}.
    match_clauses = [
        cl.strip() for cl in re.split(r"(?=\b(?:OPTIONAL\s+)?MATCH\b)", match_head, flags=re.I) if cl.strip()
    ]
    var_labels: dict[str, set[str]] = {}

    def _node_labels_from_text(node_txt: str) -> set[str]:
        ls = {lbl.lower() for lbl in _COLON_TOKEN_RE.findall(node_txt)}
        vm = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\b", node_txt)
        if vm:
            ls |= var_labels.get(vm.group(1).lower(), set())
        return ls

    for cl in match_clauses:
        cl_no_maps, _ = _strip_brace_maps(cl)
        for nm in _MATCH_NODE_RE.finditer(cl_no_maps):
            var_name = nm.group(1).lower()
            lbls = {lbl.lower() for lbl in _COLON_TOKEN_RE.findall(nm.group(2))}
            if var_name and lbls:
                var_labels.setdefault(var_name, set()).update(lbls)
        if re.match(r"^OPTIONAL\s+MATCH\b", cl_no_maps, re.I):
            continue
        cl_no_rels = _REL_PATTERN_RE.sub(" ", cl_no_maps)
        for lbl_name in _COLON_TOKEN_RE.findall(cl_no_rels):
            if not _label_grounded_pos(lbl_name.lower()):
                raise InvalidRead(f"Ungrounded MATCH node label :{lbl_name} does not match the question.")
        rel_bodies = _REL_PATTERN_RE.findall(cl_no_maps)
        edge_matches = list(_MATCH_EDGE_RE.finditer(cl_no_maps))
        if len(edge_matches) != len(rel_bodies):
            raise InvalidRead("Unparsed relationship pattern in Cypher MATCH clause.")
        for em in edge_matches:
            lhs_lbls = _node_labels_from_text(em.group(1))
            rhs_lbls = _node_labels_from_text(em.group(3))
            rel_types = extract_rel_types(em.group(2))
            if not rel_types:
                raise InvalidRead(f"Unsupported MATCH relationship specification: {em.group(2)!r}")
            for rel_type in rel_types:
                rt_up = rel_type.upper()
                if rt_up == "CONNECTED_TO":
                    if not token_polarity(_CYPHER_REL_CUES["CONNECTED_TO"], question)[0]:
                        raise InvalidRead(f"Ungrounded MATCH relationship :{rt_up} does not match the question.")
                else:
                    for lbl in lhs_lbls | rhs_lbls:
                        if not _label_grounded_pos(lbl):
                            raise InvalidRead(f"Ungrounded MATCH path label :{lbl} on :{rt_up}.")
                    if rt_up not in _CYPHER_REL_CUES:
                        raise InvalidRead(f"Unsupported MATCH relationship :{rt_up}.")
                    if len(rel_types) > 1 or not rhs_lbls:
                        if not token_polarity(_CYPHER_REL_CUES[rt_up], question)[0]:
                            raise InvalidRead(f"Ungrounded MATCH relationship :{rt_up} does not match the question.")

    for map_m in re.finditer(r"\{([^}]*)\}", match_head):
        for entry in map_m.group(1).split(","):
            entry = entry.strip()
            if not entry:
                continue
            kv = re.fullmatch(r"(\w+)\s*:\s*(?:'([^']*)'|(true|false)|(-?\d+(?:\.\d+)?))", entry, re.I)
            if not kv:
                raise InvalidRead(f"Unsupported MATCH property map literal in Cypher: {entry!r}")
            prop = kv.group(1).lower()
            if kv.group(2) is not None:
                val = kv.group(2)
                if prop == "area":
                    if val.upper() not in q_areas:
                        raise InvalidRead(f"Invented area {val!r} in Cypher MATCH map.")
                elif prop in _CYPHER_ENTITY_PROPS:
                    _check_cypher_entity(prop, val, False, question, q_ids, sel_upper)
                else:
                    if not _is_categorical_grounded(prop, val, "=", question, set(), "none", is_bool=False):
                        raise InvalidRead(f"Ungrounded Cypher MATCH filter {prop}={val!r}.")
            elif kv.group(3) is not None:
                eff_val = "yes" if kv.group(3).lower() == "true" else "no"
                found_bools.add((prop, eff_val))
            elif kv.group(4) is not None:
                cypher_nums.add(float(kv.group(4)))

    # 3b. Validate EVERY WHERE conjunct fail-closed.
    for cj in conjuncts:
        cj = cj.strip()
        # Strip redundant outer parens only on non-boolean-literal comparisons (preserve grouped NOT / (w.critical = false) rejection).
        if (
            cj.startswith("(")
            and cj.endswith(")")
            and not re.match(r"^\(\s*\w*(?::\w+)?\s*\)\s*(?:<-\[|-\[)", cj)
            and not re.search(r"\b(?:true|false)\b", cj, re.I)
        ):
            inner = cj[1:-1].strip()
            if inner.count("(") == inner.count(")"):
                cj = inner
        cj_no_maps, _ = _strip_brace_maps(cj)
        if pm := _CYPHER_PATTERN_PRED_RE.fullmatch(cj_no_maps):
            is_not = bool(pm.group(1))
            start_lbls = [lbl.lower() for lbl in _COLON_TOKEN_RE.findall(pm.group(2))]
            end_lbls = [lbl.lower() for lbl in _COLON_TOKEN_RE.findall(pm.group(4))]
            rel_types = extract_rel_types(pm.group(3))
            if not rel_types:
                raise InvalidRead(f"Unsupported Cypher pattern predicate: {cj!r}")
            for lbl in end_lbls:
                if lbl not in _CYPHER_LABEL_CUES:
                    raise InvalidRead(f"Unknown label :{lbl} in Cypher pattern predicate.")
                has_pos_l, has_neg_l = token_polarity(_CYPHER_LABEL_CUES[lbl], question)
                if is_not and not has_neg_l:
                    raise InvalidRead(f"Negated Cypher pattern label :{lbl} is not grounded in the question.")
                if not is_not and not has_pos_l:
                    raise InvalidRead(f"Cypher pattern label :{lbl} is not grounded in the question.")
            for rel_type in rel_types:
                rt_up = rel_type.upper()
                if rt_up == "CONNECTED_TO":
                    cue = _CYPHER_REL_CUES["CONNECTED_TO"]
                elif len(rel_types) > 1 and rt_up in _CYPHER_REL_CUES:
                    cue = _CYPHER_REL_CUES[rt_up]
                elif end_lbls and end_lbls[0] in _CYPHER_LABEL_CUES:
                    cue = _CYPHER_LABEL_CUES[end_lbls[0]]
                elif rt_up in _CYPHER_REL_CUES:
                    cue = _CYPHER_REL_CUES[rt_up]
                elif start_lbls and start_lbls[0] in _CYPHER_LABEL_CUES:
                    cue = _CYPHER_LABEL_CUES[start_lbls[0]]
                else:
                    raise InvalidRead(f"Unsupported Cypher pattern predicate: {cj!r}")
                has_pos, has_neg = token_polarity(cue, question)
                if is_not:
                    if not has_neg:
                        raise InvalidRead(f"Negated Cypher pattern predicate {cj!r} is not grounded in the question.")
                else:
                    if not has_pos:
                        raise InvalidRead(f"Cypher pattern predicate {cj!r} is not grounded in the question.")
            continue
        if nm_null := _CYPHER_NULL_PRED_RE.fullmatch(cj):
            prop = nm_null.group(1).lower()
            is_not_null = bool(nm_null.group(2))
            prop_cue = _CYPHER_NULL_PROP_CUES.get(prop, rf"\b{re.escape(prop.replace('_', ' '))}\b")
            allow_not_null, allow_null = _prop_null_polarity(prop_cue, question)
            if not is_not_null:
                if not allow_null:
                    raise InvalidRead(f"Cypher IS NULL filter on {prop!r} is not grounded as missing in the question.")
            else:
                if not allow_not_null:
                    raise InvalidRead(f"Cypher IS NOT NULL filter on {prop!r} lacks explicit unnegated presence cue.")
            continue
        if jm := _CYPHER_PROP_JOIN_RE.fullmatch(cj):
            lhs_var, lhs_prop, op_str, rhs_var, rhs_prop = (
                jm.group(1).lower(), jm.group(2).lower(), jm.group(3), jm.group(4).lower(), jm.group(5).lower()
            )
            lhs_lbls = var_labels.get(lhs_var, set())
            rhs_lbls = var_labels.get(rhs_var, set())
            if lhs_var == rhs_var:
                # Allow grounded same-node actual vs planned comparison on :History (e.g. h.actual_hours > h.planned_hours).
                is_hist_cmp = (
                    "history" in lhs_lbls
                    and {lhs_prop, rhs_prop} in ({"actual_hours", "planned_hours"}, {"actual_cost", "planned_cost"})
                    and op_str in {">", "<", ">=", "<="}
                )
                if not is_hist_cmp:
                    raise InvalidRead(f"Same-variable property comparison {cj!r} is not grounded.")
                actual_gt = (lhs_prop.startswith("actual_") and op_str in {">", ">="}) or (rhs_prop.startswith("actual_") and op_str in {"<", "<="})
                over_re = (
                    r"\b(?:overrun\w*|overran|over\s+plan|over\s+budget|over\s+estimate|exceed\w*|"
                    r"more\s+than\s+(?:planned|estimated)|above\s+(?:plan(?:ned)?|estimate)|"
                    r"higher\s+than\s+(?:planned|estimated)|went\s+over|cost\s+more|took\s+longer)\b"
                )
                under_re = (
                    r"\b(?:underrun\w*|under\s+plan|under\s+budget|under\s+estimate|below\s+(?:plan(?:ned)?|estimate)|"
                    r"less\s+than\s+(?:planned|estimated)|lower\s+than\s+(?:planned|estimated))\b"
                )
                want_re = over_re if actual_gt else under_re
                if not token_polarity(want_re, question)[0]:
                    raise InvalidRead(f"Same-variable history comparison {cj!r} is not grounded in the question.")
                continue
            if not (lhs_lbls and rhs_lbls and all(_label_grounded_pos(l) for l in lhs_lbls | rhs_lbls)):
                raise InvalidRead(f"Ungrounded cross-variable join {cj!r} references an unmentioned label.")
            if op_str != "=" and not (
                (lhs_lbls == rhs_lbls and lhs_prop == rhs_prop and lhs_prop in {"id", "tag", "activity", "request", "crew"})
                or ({lhs_prop, rhs_prop} <= {"start", "finish", "shift", "day"})
            ):
                raise InvalidRead(f"Cross-variable inequality comparison {cj!r} is only allowed for distinct-ID pair deduplication or schedule/measure comparison.")
            continue
        if vm := _CYPHER_VAR_NEQ_RE.fullmatch(cj):
            lhs_var, rhs_var = vm.group(1).lower(), vm.group(2).lower()
            lhs_lbls = var_labels.get(lhs_var, set())
            rhs_lbls = var_labels.get(rhs_var, set())
            if lhs_var == rhs_var or not (lhs_lbls and lhs_lbls == rhs_lbls and all(_label_grounded_pos(l) for l in lhs_lbls)):
                raise InvalidRead(f"Unsupported variable inequality {cj!r} in Cypher WHERE.")
            continue
        if fm := _CYPHER_FUNC_NUM_RE.fullmatch(cj):
            cypher_nums.add(float(fm.group(2)))
            continue
        if lim := _CYPHER_LIT_IN_PROP_RE.fullmatch(cj):
            is_not = bool(lim.group(1))
            s_val, n_val, v_val, rhs_prop = lim.group(2), lim.group(3), lim.group(4), lim.group(6).lower()
            if n_val is not None:
                cypher_nums.add(float(n_val))
                continue
            if s_val is not None:
                if rhs_prop == "area":
                    if s_val.upper() not in q_areas:
                        raise InvalidRead(f"Invented area {s_val!r} in Cypher IN predicate.")
                elif rhs_prop in _CYPHER_ENTITY_PROPS:
                    _check_cypher_entity(rhs_prop, s_val, is_not, question, q_ids, sel_upper)
                else:
                    eff_op = "!=" if is_not else "="
                    if not _is_categorical_grounded(rhs_prop, s_val, eff_op, question, set(), "none", is_bool=False):
                        raise InvalidRead(f"Ungrounded Cypher list membership {s_val!r} IN {rhs_prop}.")
                continue
            if v_val is not None and v_val.lower() in with_aliases:
                continue
        if am := _CYPHER_ALIAS_NUM_RE.fullmatch(cj):
            alias = am.group(1).lower()
            if alias not in with_aliases:
                raise InvalidRead(f"Unknown alias {alias!r} in Cypher WHERE conjunct: {cj!r}")
            cypher_nums.add(float(am.group(3)))
            continue
        if pvm := _CYPHER_PROP_VAR_RE.fullmatch(cj):
            rhs_v = pvm.group(3).lower()
            if rhs_v in with_aliases:
                continue
        if vpm := _CYPHER_VAR_PROP_RE.fullmatch(cj):
            lhs_v = vpm.group(1).lower()
            if lhs_v in with_aliases:
                continue
        if bm := _CYPHER_BOOL_PRED_RE.fullmatch(cj):
            prop = bm.group(2).lower()
            if prop not in _CYPHER_BOOL_PROPS:
                raise InvalidRead(f"Unknown boolean property {prop!r} in Cypher WHERE.")
            is_neg = bool(bm.group(1)) ^ (bm.group(3) in {"<>", "!="})
            eff_val = "yes" if ((bm.group(4).lower() == "true") ^ is_neg) else "no"
            found_bools.add((prop, eff_val))
            continue
        if bm := _CYPHER_BOOL_BARE_RE.fullmatch(cj):
            prop = bm.group(2).lower()
            if prop not in _CYPHER_BOOL_PROPS:
                raise InvalidRead(f"Unsupported bare property predicate {cj!r} in Cypher WHERE.")
            found_bools.add((prop, "no" if bm.group(1) else "yes"))
            continue
        if nm := _CYPHER_NUM_PRED_RE.fullmatch(cj):
            cypher_nums.add(float(nm.group(3)))
            continue
        if nm := _CYPHER_NUM_REV_RE.fullmatch(cj):
            cypher_nums.add(float(nm.group(1)))
            continue
        if sm := _CYPHER_STR_PRED_RE.fullmatch(cj):
            prop, op_str, val = sm.group(2).lower(), sm.group(3), sm.group(4)
            is_neg = bool(sm.group(1)) ^ (op_str in {"<>", "!="})
            if prop == "area":
                if val.upper() not in q_areas:
                    raise InvalidRead(f"Invented area {val!r} in Cypher WHERE.")
            elif prop in _CYPHER_ENTITY_PROPS:
                _check_cypher_entity(prop, val, is_neg, question, q_ids, sel_upper)
            else:
                eff_op = "!=" if is_neg else "="
                if not _is_categorical_grounded(prop, val, eff_op, question, set(), "none", is_bool=False):
                    raise InvalidRead(f"Ungrounded Cypher WHERE enum filter {prop}{eff_op}{val!r}.")
            continue
        if sm := _CYPHER_STR_REV_RE.fullmatch(cj):
            val, op_str, prop = sm.group(2), sm.group(3), sm.group(4).lower()
            is_neg = bool(sm.group(1)) ^ (op_str in {"<>", "!="})
            if prop == "area":
                if val.upper() not in q_areas:
                    raise InvalidRead(f"Invented area {val!r} in Cypher WHERE.")
            elif prop in _CYPHER_ENTITY_PROPS:
                _check_cypher_entity(prop, val, is_neg, question, q_ids, sel_upper)
            else:
                eff_op = "!=" if is_neg else "="
                if not _is_categorical_grounded(prop, val, eff_op, question, set(), "none", is_bool=False):
                    raise InvalidRead(f"Ungrounded Cypher WHERE enum filter {prop}{eff_op}{val!r}.")
            continue
        if sm_m := _CYPHER_STR_MATCH_RE.fullmatch(cj):
            val = sm_m.group(4)
            if val and val.lower() not in question.lower():
                raise InvalidRead(f"Ungrounded Cypher string match {cj!r} does not appear in question.")
            continue
        if im := _CYPHER_IN_PRED_RE.fullmatch(cj):
            is_not = bool(im.group(1))
            prop = im.group(2).lower()
            eff_op = "not_in" if is_not else "in"
            items = [it.strip() for it in im.group(3).split(",") if it.strip()]
            if not items:
                raise InvalidRead(f"Empty IN list in Cypher WHERE: {cj!r}")
            for it in items:
                if re.fullmatch(r"'[^']*'", it):
                    val = it[1:-1]
                    if prop == "area":
                        if val.upper() not in q_areas:
                            raise InvalidRead(f"Invented area {val!r} in Cypher IN list.")
                    elif prop in _CYPHER_ENTITY_PROPS:
                        _check_cypher_entity(prop, val, is_not, question, q_ids, sel_upper)
                    else:
                        if not _is_categorical_grounded(prop, val, eff_op, question, set(), "none", is_bool=False):
                            raise InvalidRead(f"Ungrounded Cypher IN enum value {prop} {eff_op} {val!r}.")
                elif re.fullmatch(r"-?\d+(?:\.\d+)?", it):
                    cypher_nums.add(float(it))
                else:
                    raise InvalidRead(f"Unsupported Cypher IN element {it!r}.")
            continue
        raise InvalidRead(f"Unsupported or ungrounded Cypher WHERE conjunct: {cj!r}")

    # 4. Mask rank-limit ("top 5"), row-limit ("up to 20 permits"), and hop-depth ("within 3 hops") phrases
    #    and bind each directly to LIMIT N or *a..b hop upper bounds.
    stripped = _CYPHER_IGNORE_NUM_RE.sub(lambda m: " " * len(m.group(0)), question)
    limit_masked = list(stripped)
    for m_lim in _RANK_LIMIT.finditer(stripped):
        if not _in_disj(m_lim.start()):
            tok = m_lim.group("n").lower()
            n = _SPELLED_NUMBERS.get(tok) if tok in _SPELLED_NUMBERS else int(tok)
            if n is not None and limit_val != n:
                raise InvalidRead(f"Cypher query LIMIT {limit_val} does not match rank limit {n}.")
        for i in range(m_lim.start(), m_lim.end()):
            limit_masked[i] = " "
    stripped_no_rank = "".join(limit_masked)
    for m_row in _ROW_LIMIT_PHRASE.finditer(stripped_no_rank):
        if not _in_disj(m_row.start()):
            n = int(m_row.group("n"))
            if limit_val != n:
                raise InvalidRead(f"Cypher query LIMIT {limit_val} does not match row limit {n}.")
        for i in range(m_row.start(), m_row.end()):
            limit_masked[i] = " "
    stripped_no_row = "".join(limit_masked)
    q_hop_reqs: list[tuple[bool, int]] = []
    for m_hop in _HOP_LIMIT_RE.finditer(stripped_no_row):
        tok = m_hop.group("n").lower()
        n = _SPELLED_NUMBERS[tok] if tok in _SPELLED_NUMBERS else int(tok)
        is_up_to = bool(m_hop.group("qual"))
        q_hop_reqs.append((is_up_to, n))
        if not _in_disj(m_hop.start()):
            if is_up_to:
                if not any(lo == 1 and hi == n for lo, hi in hop_ranges):
                    raise InvalidRead(
                        f"Cypher multi-hop range {hop_ranges} must start at 1 and end at {n} for up-to/within {n} hops."
                    )
            else:
                if not any(hi == n and lo in {1, n} for lo, hi in hop_ranges):
                    raise InvalidRead(f"Cypher multi-hop range {hop_ranges} does not match requested {n} hops.")
        for i in range(m_hop.start(), m_hop.end()):
            limit_masked[i] = " "
    if hop_ranges:
        if not q_hop_reqs:
            if any(lo != 1 or hi != 1 for lo, hi in hop_ranges):
                raise InvalidRead(
                    f"Cypher variable-length hop range {hop_ranges} requires an explicit hop count in the question."
                )
        else:
            for lo, hi in hop_ranges:
                if not any(
                    (lo == 1 and hi == n) if is_up_to else (hi == n and lo in {1, n})
                    for is_up_to, n in q_hop_reqs
                ):
                    raise InvalidRead(
                        f"Cypher hop range ({lo}..{hi}) does not match requested hop depth {q_hop_reqs}."
                    )
    threshold_text = "".join(limit_masked)

    # 5. Unit-bound comparator direction (as top-level unnegated conjuncts) and bidirectional numeric grounding.
    question_nums: list[float] = []
    matched_comp_spans: list[tuple[int, int]] = []
    _flip = {">": "<", ">=": "<=", "<": ">", "<=": ">="}
    for regex, want_op in (
        (_DIR_LTE, "<="),
        (_DIR_GTE, ">="),
        (_DIR_POST_LTE, "<="),
        (_DIR_POST_GTE, ">="),
        (_DIR_STRICT_GT, ">"),
        (_DIR_STRICT_LT, "<"),
    ):
        for m in regex.finditer(threshold_text):
            if any(s <= m.start() < e for s, e in matched_comp_spans):
                continue
            matched_comp_spans.append((m.start(), m.end()))
            if m.group("curr"):
                val = _parse_float(m.group("cn"), m.group("cmult"))
                comp_unit: str | None = "$"
            else:
                mult = m.group("mult") or m.group("mult_tight")
                val = _parse_float(m.group("n"), mult)
                comp_unit = m.group("unit") or ("$" if mult else None)
            question_nums.append(val)
            if _in_disj(m.start()):
                continue
            val_pat = re.escape(f"{int(round(val))}") if abs(val - round(val)) < 1e-6 else re.escape(f"{val:g}")
            num_lit = rf"{val_pat}(?:\.0+)?"
            op_esc = re.escape(want_op)
            flip_esc = re.escape(_flip[want_op])
            fwd = rf"^\w+\.(\w+)\s*{op_esc}\s*{num_lit}$"
            rev = rf"^{num_lit}\s*{flip_esc}\s*\w+\.(\w+)$"
            matched_prop: str | None = None
            for cj in conjuncts:
                cm = re.fullmatch(fwd, cj) or re.fullmatch(rev, cj)
                if cm:
                    prop = cm.group(1).lower()
                    if comp_unit is None or _unit_compatible(comp_unit, prop):
                        matched_prop = prop
                        break
            if matched_prop is None:
                raise InvalidRead(
                    f"Cypher query must match unit-compatible comparator '{want_op} {val:g}' as a WHERE conjunct."
                )

    for m_num in re.finditer(
        r"(?<![A-Za-z0-9_])\$?(\d+(?:,\d{3})*(?:\.\d+)?)\s*(k|thousand|m|million)?\b",
        threshold_text,
        re.I,
    ):
        if any(s <= m_num.start() < e for s, e in matched_comp_spans):
            continue
        val = float(m_num.group(1).replace(",", ""))
        mult = (m_num.group(2) or "").lower()
        if mult in {"k", "thousand"}:
            val *= 1_000.0
        elif mult in {"m", "million"}:
            val *= 1_000_000.0
        question_nums.append(val)
        if _in_disj(m_num.start()):
            continue
        if not any(abs(cn - val) < 1e-4 for cn in cypher_nums):
            raise InvalidRead(f"Cypher query dropped numeric value {val:g} from MATCH/WHERE filters.")

    allow_implicit_zero = True
    allow_implicit_one = bool(
        re.search(
            r"\b(?:more\s+than\s+one|multiple|at\s+least\s+one|shared|duplicate\w*|several|repeat\w*|"
            r"two\s+or\s+more|both|same\s+(?:equipment|tag|area|shift|group|trade)|both\s+of|more\s+than\s+1)\b",
            question,
            re.I,
        )
    )
    allow_implicit_two = bool(
        re.search(
            r"\b(?:two\s+or\s+more|at\s+least\s+two|more\s+than\s+one|multiple|shared|both|pair|pairs)\b",
            question,
            re.I,
        )
    )
    for cn in cypher_nums:
        if abs(cn) < 1e-6 and allow_implicit_zero:
            continue
        if abs(cn - 1.0) < 1e-6 and allow_implicit_one:
            continue
        if abs(cn - 2.0) < 1e-6 and allow_implicit_two:
            continue
        if not any(abs(qn - cn) < 1e-4 for qn in question_nums):
            raise InvalidRead(f"Ungrounded numeric literal {cn:g} in Cypher MATCH/WHERE does not appear in question.")

    if any("repair" in ls for ls in var_labels.values()) and re.search(
        r"\bcondition\s*(?:=|:)\s*['\"](?:temporary|temp)['\"]",
        validated_cypher,
        re.I,
    ):
        raise InvalidRead(
            "Repair nodes are already temporary repairs; filter closed = false for open repairs instead of condition = 'temporary'."
        )

    # 6. Bidirectional boolean and risk grounding.
    for prop, eff_val in found_bools:
        if not _is_categorical_grounded(prop, eff_val, "=", question, set(), "none", is_bool=True):
            raise InvalidRead(f"Cypher boolean filter {prop}={eff_val} does not match question polarity.")

    q_low = question.lower()
    if not has_disj:
        if (
            re.search(r"\bmandatory\b", q_low)
            and not _NEGATED_MANDATORY.search(question)
            and not re.search(r"\b(?:optional|discretionary)\b", q_low)
        ):
            if ("mandatory", "yes") not in found_bools:
                raise InvalidRead("Named 'mandatory' filter was dropped from Cypher WHERE.")
        if _NEGATED_MANDATORY.search(question):
            if ("mandatory", "no") not in found_bools:
                raise InvalidRead("Named 'not mandatory' filter was dropped from Cypher WHERE.")
        if _NEGATED_HIGH_RISK.search(question):
            has_neg_risk = any(
                re.fullmatch(r"\w+\.RISK\s*(?:<>|!=)\s*['\"]HIGH['\"]", cj.upper())
                or re.fullmatch(r"NOT\s+\w+\.RISK\s*=\s*['\"]HIGH['\"]", cj.upper())
                for cj in conjuncts
            )
            if not has_neg_risk:
                raise InvalidRead("Named 'not high risk' filter was dropped from Cypher WHERE.")
        elif re.search(r"\bhigh[- ]risk\b", q_low):
            has_pos_risk = bool(re.search(r"\bRISK\s*:\s*['\"]HIGH['\"]", match_head.upper())) or any(
                re.fullmatch(r"\w+\.RISK\s*=\s*['\"]HIGH['\"]", cj.upper()) for cj in conjuncts
            )
            if not has_pos_risk:
                raise InvalidRead("Named 'high risk' filter was dropped from Cypher WHERE.")


_ALLOWED_HYPHEN_COMPOUNDS = frozenset({
    "ad-hoc", "air-cooler", "air-coolers", "at-least", "at-risk", "back-ordered", "blind-list",
    "bundle-pull", "by-area", "carry-forward", "change-out", "confined-space", "critical-iow",
    "critical-path", "cross-area", "cut-line", "day-shift", "day-shifts", "de-blinded",
    "end-to-end", "feed-effluent", "fin-fan", "fin-fans", "fixed-equipment", "follow-up",
    "hand-over", "heavy-lift", "high-risk", "hot-work", "in-flight", "in-place", "in-transit",
    "knock-on", "labor-hours", "labour-hours", "late-add", "late-finishing", "long-lead",
    "look-ahead", "low-risk", "man-hour", "man-hours", "mandatory-only", "medium-high",
    "medium-risk", "more-than", "multi-shift", "night-shift", "night-shifts", "no-refill",
    "non-critical", "non-downtime", "non-high-risk", "non-mandatory", "non-normal",
    "non-repair", "non-zero", "off-normal", "off-page", "on-demand", "on-hand", "one-shift",
    "out-of-area", "out-of-range", "over-capacity", "per-shift", "person-days", "person-hours",
    "person-hrs", "person-shifts", "post-freeze", "pre-freeze", "re-added", "recycle-gas",
    "return-to-service", "round-trip", "self-service", "shell-and-tube", "shell-side",
    "short-lead", "sign-off", "single-shift", "six-thirty", "stand-up", "start-delay",
    "start-up", "steam-out", "sub-critical-path", "three-shell", "tie-in", "tie-ins",
    "two-day", "un-kitted", "what-if", "whole-outage", "whole-plant", "work-at-height",
    "work-hours", "work-list", "work-request", "work-requests", "worker-hours", "x-ray",
})
_ALLOWED_HYPHEN_RE = re.compile(
    r"^(?:"
    r"(?:highest|lowest|largest|smallest|longest|shortest|top|bottom|zero|positive|negative|"
    r"most|least|direct|total|planned|actual|estimated|man|craft|labor|trade|shift)-"
    r"(?:hours?|costs?|float|risk|score|lead|slip|slack|gap|headroom|excess|duration|people|shifts?)|"
    r"(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)-"
    r"(?:one|two|three|four|five|six|seven|eight|nine|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth)"
    r")$",
    re.I,
)
_EQUIP_NOUN_TO_KIND: tuple[tuple[str, str | None], ...] = (
    (r"\bair[- ]?coolers?\b", "air_cooler"),
    (r"\b(?:columns?|towers?)\b", "column"),
    (r"\bcompressors?\b", "compressor"),
    (r"\bexchangers?\b", "exchanger"),
    (r"\b(?:filters?|strainers?)\b", "filter"),
    (r"\b(?:heaters?|furnaces?)\b", "heater"),
    (r"\bpumps?\b", "pump"),
    (r"\breactors?\b", "reactor"),
    (r"\bturbines?\b", "turbine"),
    (r"\b(?:vessels?|drums?)\b", "vessel"),
    (r"\b(?:pipes?|flanges?|tanks?|boilers?|motors?|valves?)\b", None),
)


def _check_unknown_qualifiers(
    question: str,
    *,
    route: str,
    evidence: Evidence | None = None,
    plan: Plan | None = None,
    cypher: str | None = None,
    tool_call: ValidatedToolCall | None = None,
) -> None:
    """Reject unmodeled hyphen compounds, unresolved deictic objects, or unbound equipment nouns on every route."""
    cleaned_ids = _ID_TOKEN.sub(" ", question)
    for m_h in re.finditer(r"\b([a-z]+(?:-[a-z]+)+)\b", cleaned_ids, re.I):
        tok = m_h.group(1).lower()
        if tok not in _ALLOWED_HYPHEN_COMPOUNDS and not _ALLOWED_HYPHEN_RE.fullmatch(tok):
            raise InvalidRead(f"Unmodeled qualifier {m_h.group(1)!r} cannot be dropped from the {route} plan.")

    if re.search(
        r"\b(?:this|that|the\s+selected|the\s+current)\s+"
        r"(?:assembly|unit\s+section|skid|package\s+unit|loop)|"
        r"\bthe\s+item\s+I\s+selected\b",
        question,
        re.I,
    ):
        raise InvalidRead("Unresolved equipment reference cannot read the whole unit.")

    refers_col_filt_tower = bool(
        re.search(r"\b(?:this|that|the\s+selected|the\s+current)\s+(?:column|filter|tower)\b", question, re.I)
    )
    if refers_col_filt_tower:
        if route == "table" and plan is not None:
            if not any(condition(c)[0] == "tag" for r in plan.reads for c in r.where):
                raise InvalidRead("Selected equipment reference must bind a tag filter.")
        elif route == "cypher" and cypher is not None:
            if not re.search(r"['\"][A-Z]{1,2}-5\d{3}[A-Z]?['\"]", cypher):
                raise InvalidRead("Selected equipment reference must bind a tag filter in Cypher.")
        elif route == "tool" and tool_call is not None:
            if not getattr(tool_call.args, "tag", None):
                raise InvalidRead("Selected equipment reference must bind a tag argument.")

    named_nouns = [
        kind for pat, kind in _EQUIP_NOUN_TO_KIND if re.search(pat, question, re.I)
    ]
    if not named_nouns:
        return

    equip_kind_by_tag: dict[str, str] = {}
    if evidence is not None:
        for row in evidence.equipment:
            t_key = str(row.get("tag") or "").upper()
            k_val = str(row.get("kind") or "").strip().lower()
            if t_key and k_val:
                equip_kind_by_tag[t_key] = k_val

    has_unmodeled_noun = any(k is None for k in named_nouns)
    expected_kinds = {k for k in named_nouns if k is not None}
    asks_signals = bool(
        re.search(r"\b(?:signals?|iow\s+(?:excursions?|limits?|readings?|streams?)|operating\s+limits?)\b", question, re.I)
    )
    _risk_scrubbed = re.sub(
        r"\b(?:(?:high|medium-high|medium|low|at)[- ]risks?|risks?\s+(?:tier|level|rating|category))\b",
        " ",
        question,
        flags=re.I,
    )
    asks_discovery_risk = bool(re.search(r"\brisks?\b", _risk_scrubbed, re.I))

    def _read_bound_kinds(r: Read) -> set[str]:
        return {
            p.strip().lower()
            for c in r.where
            if condition(c)[0] == "kind" and condition(c)[1] in {"=", "in"}
            for p in condition(c)[2].split(",")
            if p.strip()
        }

    def _tags_match_nouns(tags: set[str]) -> bool:
        if not tags or has_unmodeled_noun:
            return False
        return all(
            (t_kind := equip_kind_by_tag.get(t.upper())) is not None and t_kind in expected_kinds
            for t in tags
        ) and ({equip_kind_by_tag[t.upper()] for t in tags} == expected_kinds)

    def _read_tag_matches(r: Read) -> bool:
        bound_tags = {
            p.strip().upper()
            for c in r.where
            if condition(c)[0] == "tag" and condition(c)[1] in {"=", "in"}
            for p in condition(c)[2].split(",")
            if p.strip()
        }
        return _tags_match_nouns(bound_tags)

    def _linked_equip_covers(idx: int, reads: list[Read]) -> bool:
        if idx <= 0 or reads[idx].link != "tag":
            return False
        prev = reads[idx - 1]
        if prev.source != "equipment":
            return False
        if _read_tag_matches(prev):
            return True
        return not has_unmodeled_noun and _read_bound_kinds(prev) == expected_kinds

    if route == "table" and plan is not None:
        if asks_signals and not any(r.source == "signals" for r in plan.reads):
            raise InvalidRead("Signal question cannot be answered without reading signals.")
        if asks_discovery_risk and not any(r.source == "risk" for r in plan.reads):
            raise InvalidRead("Risk question cannot be answered without reading risk.")
        if asks_signals or asks_discovery_risk:
            allowed_target = ({"signals"} if asks_signals else set()) | ({"risk"} if asks_discovery_risk else set())
            for idx, r in enumerate(plan.reads):
                if r.source == "equipment":
                    is_linked_helper = (
                        idx + 1 < len(plan.reads)
                        and plan.reads[idx + 1].link == "tag"
                        and plan.reads[idx + 1].source in allowed_target
                    )
                    if not is_linked_helper:
                        raise InvalidRead("Unlinked equipment read cannot answer a signals or discovery-risk question.")
        for idx, r in enumerate(plan.reads):
            if r.source == "signals":
                if _read_tag_matches(r) or _linked_equip_covers(idx, plan.reads):
                    continue
                raise InvalidRead("Equipment-kind qualifier cannot be dropped from signals read.")
            if r.source == "risk":
                if _read_tag_matches(r) or _linked_equip_covers(idx, plan.reads):
                    continue
                if has_unmodeled_noun or _read_bound_kinds(r) != expected_kinds:
                    raise InvalidRead("Equipment-kind qualifier must be bound by a matching kind or tag filter on risk.")
    elif route == "cypher" and cypher is not None:
        norm_cyp = " ".join(cypher.split())

        def _mask_cypher_strings(text: str) -> str:
            """Replace string literal contents with spaces while keeping opening/closing quotes as sentinels."""
            chars = list(text)
            in_q: str | None = None
            i = 0
            while i < len(chars):
                ch = chars[i]
                if in_q is not None:
                    if ch == "\\" and i + 1 < len(chars):
                        chars[i] = " "
                        chars[i + 1] = " "
                        i += 2
                        continue
                    if ch == in_q:
                        in_q = None
                    else:
                        chars[i] = " "
                elif ch in {"'", '"'}:
                    in_q = ch
                i += 1
            return "".join(chars)

        def _depth_at_positions(masked: str) -> list[int]:
            depths: list[int] = []
            d = 0
            for ch in masked:
                depths.append(d)
                if ch in "([{":
                    d += 1
                elif ch in ")]}":
                    d = max(0, d - 1)
            return depths

        # Same-length masked copy: every string literal is '   ' or "   " so keywords/patterns inside quotes
        # are invisible while exact 1-to-1 character offsets still recover real literal values from `norm_cyp`.
        masked_cyp = _mask_cypher_strings(norm_cyp)
        cyp_depths = _depth_at_positions(masked_cyp)
        top_clauses = [
            m
            for m in re.finditer(
                r"(?i)\b(?:OPTIONAL MATCH|MATCH|(?<!STARTS )(?<!ENDS )WITH|WHERE|ORDER BY|LIMIT|SKIP|RETURN)\b",
                masked_cyp,
            )
            if cyp_depths[m.start()] == 0
        ]

        # Build same-length mandatory_masked (keeping only mandatory MATCH + its attached WHERE, blanking
        # OPTIONAL MATCH, WITH, RETURN, and NOT EXISTS { ... } subqueries with spaces).
        mandatory_chars = [" "] * len(masked_cyp)
        for idx_cl, cm in enumerate(top_clauses):
            if cm.group(0).upper() != "MATCH":
                continue
            seg_end = top_clauses[idx_cl + 1].start() if idx_cl + 1 < len(top_clauses) else len(masked_cyp)
            # Include an immediately attached WHERE clause belonging to this mandatory MATCH.
            if idx_cl + 1 < len(top_clauses) and top_clauses[idx_cl + 1].group(0).upper() == "WHERE":
                seg_end = top_clauses[idx_cl + 2].start() if idx_cl + 2 < len(top_clauses) else len(masked_cyp)
            for pos in range(cm.start(), seg_end):
                mandatory_chars[pos] = masked_cyp[pos]
        mandatory_masked = re.sub(
            r"\bNOT\s+EXISTS\s*\{[^}]*\}",
            lambda m: " " * len(m.group(0)),
            "".join(mandatory_chars),
            flags=re.I,
        )

        if asks_signals and not re.search(r":\s*Signal\b", mandatory_masked):
            raise InvalidRead("Signal question cannot be answered without querying :Signal.")
        if asks_discovery_risk and not re.search(r":\s*Risk\b", mandatory_masked):
            raise InvalidRead("Risk question cannot be answered without querying :Risk.")

        def _extract_unmasked_str(start: int, end: int) -> str:
            raw = norm_cyp[start:end]
            if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in {"'", '"'}:
                return raw[1:-1].strip().lower()
            return raw.strip().lower()

        def _alias_bound_values(alias: str, label: str, prop: str) -> set[str]:
            found: set[str] = set()
            for m_in_map in re.finditer(
                rf"\(\s*{re.escape(alias)}\s*:\s*{label}\b[^{{)]*\{{([^}}]*)\}}", mandatory_masked
            ):
                if _is_negated_in_cypher(mandatory_masked, m_in_map.start()):
                    continue
                body_off = m_in_map.start(1)
                for m_kv in re.finditer(rf"\b{prop}\s*:\s*('[^']*'|\"[^\"]*\")", m_in_map.group(1), re.I):
                    found.add(_extract_unmasked_str(body_off + m_kv.start(1), body_off + m_kv.end(1)))
            for m_eq in re.finditer(
                rf"\b{re.escape(alias)}\.{prop}\s*=\s*('[^']*'|\"[^\"]*\")", mandatory_masked, re.I
            ):
                if not _is_negated_in_cypher(mandatory_masked, m_eq.start()):
                    found.add(_extract_unmasked_str(m_eq.start(1), m_eq.end(1)))
            for m_in in re.finditer(
                rf"\b{re.escape(alias)}\.{prop}\s+(?:(NOT)\s+)?IN\s*\[([^\]]*)\]", mandatory_masked, re.I
            ):
                if m_in.group(1) is None and not _is_negated_in_cypher(mandatory_masked, m_in.start()):
                    list_off = m_in.start(2)
                    for m_iv in re.finditer(r"'[^']*'|\"[^\"]*\"", m_in.group(2)):
                        found.add(_extract_unmasked_str(list_off + m_iv.start(), list_off + m_iv.end()))
            return found

        def _alias_satisfies(alias: str, label: str) -> bool:
            if has_unmodeled_noun:
                return False
            if label != "Signal":
                if _alias_bound_values(alias, label, "kind") == expected_kinds:
                    return True
            tags = {t.upper() for t in _alias_bound_values(alias, label, "tag")}
            return _tags_match_nouns(tags)

        def _aliases_joined(eq_alias: str, tgt_alias: str) -> bool:
            rel_pats = (
                rf"\(\s*{re.escape(eq_alias)}\b[^)]*\)\s*<?(?:-\[[^\]]*\]-|--)>?\s*\(\s*{re.escape(tgt_alias)}\b",
                rf"\(\s*{re.escape(tgt_alias)}\b[^)]*\)\s*<?(?:-\[[^\]]*\]-|--)>?\s*\(\s*{re.escape(eq_alias)}\b",
            )
            for pat in rel_pats:
                for m_rel in re.finditer(pat, mandatory_masked):
                    if not _is_negated_in_cypher(mandatory_masked, m_rel.start()):
                        return True
            eq_pat = (
                rf"\b(?:{re.escape(eq_alias)}\.tag\s*=\s*{re.escape(tgt_alias)}\.tag|"
                rf"{re.escape(tgt_alias)}\.tag\s*=\s*{re.escape(eq_alias)}\.tag)\b"
            )
            for m_eq in re.finditer(eq_pat, mandatory_masked):
                if not _is_negated_in_cypher(mandatory_masked, m_eq.start()):
                    return True
            return False

        eq_aliases = sorted(set(re.findall(r"\(\s*(\w+)\s*:\s*Equipment\b", mandatory_masked)))
        all_eq_aliases = set(re.findall(r"\(\s*(\w+)\s*:\s*Equipment\b", masked_cyp))
        ret_clause = ""
        for cm in top_clauses:
            if cm.group(0).upper() == "RETURN":
                ret_clause = masked_cyp[cm.end():]
                break
        agg_fn_re = re.compile(r"\b(?:count|sum|avg|min|max|size|collect)\s*\(", re.I)

        def _agg_uses_alias(text: str, aliases: set[str]) -> bool:
            if not aliases:
                return False
            al_pat = re.compile(r"\b(?:" + "|".join(re.escape(a) for a in aliases) + r")\b")
            for m_fn in agg_fn_re.finditer(text):
                depth = 1
                pos = m_fn.end()
                while pos < len(text) and depth > 0:
                    if text[pos] == "(":
                        depth += 1
                    elif text[pos] == ")":
                        depth -= 1
                    pos += 1
                if al_pat.search(text[m_fn.end():pos]):
                    return True
            return False

        def _split_top_commas(text: str) -> list[str]:
            parts: list[str] = []
            buf: list[str] = []
            depth = 0
            for ch in text:
                if ch in "([{":
                    depth += 1
                    buf.append(ch)
                elif ch in ")]}":
                    depth = max(0, depth - 1)
                    buf.append(ch)
                elif ch == "," and depth == 0:
                    parts.append("".join(buf))
                    buf = []
                else:
                    buf.append(ch)
            if buf:
                parts.append("".join(buf))
            return parts

        eq_agg_in_with = False
        for idx_cl, cm in enumerate(top_clauses):
            if cm.group(0).upper() != "WITH":
                continue
            body_end = top_clauses[idx_cl + 1].start() if idx_cl + 1 < len(top_clauses) else len(masked_cyp)
            with_body = masked_cyp[cm.end():body_end]
            changed = True
            while changed:
                changed = False
                for item in _split_top_commas(with_body):
                    as_m = re.search(r"^(.*?)\bAS\s+(\w+)\s*$", item.strip(), re.I)
                    if as_m:
                        expr, new_al = as_m.group(1), as_m.group(2)
                        if new_al not in all_eq_aliases and any(
                            re.search(rf"\b{re.escape(ea)}\b", expr) for ea in all_eq_aliases
                        ):
                            all_eq_aliases.add(new_al)
                            changed = True
            if _agg_uses_alias(with_body, all_eq_aliases):
                eq_agg_in_with = True
        for target_label, err_msg in (
            ("Signal", "Equipment-kind qualifier cannot be dropped from Signal Cypher query."),
            ("Risk", "Equipment-kind qualifier must be bound by a matching kind or tag filter on Risk Cypher query."),
        ):
            if not re.search(rf":\s*{target_label}\b", masked_cyp):
                continue
            # Reject anonymous (:Signal) / (:Risk) unless every node of that label is bound by alias.
            if re.search(rf"\(\s*:\s*{target_label}\b", masked_cyp):
                raise InvalidRead(err_msg)
            tgt_aliases = sorted(set(re.findall(rf"\(\s*(\w+)\s*:\s*{target_label}\b", masked_cyp)))
            if not tgt_aliases:
                raise InvalidRead(err_msg)
            for ta in tgt_aliases:
                if _alias_satisfies(ta, target_label):
                    continue
                if any(_alias_satisfies(ea, "Equipment") and _aliases_joined(ea, ta) for ea in eq_aliases):
                    continue
                raise InvalidRead(err_msg)
            if (target_label == "Signal" and asks_signals) or (target_label == "Risk" and asks_discovery_risk):
                # Reject unjoined Cartesian :Equipment alongside :Signal/:Risk, and require RETURN to project/aggregate the target alias.
                for ea in eq_aliases:
                    if not any(_aliases_joined(ea, ta) for ta in tgt_aliases):
                        raise InvalidRead(err_msg)
                if not any(re.search(rf"\b{re.escape(ta)}\b", ret_clause) for ta in tgt_aliases):
                    raise InvalidRead(f"RETURN clause must project or aggregate {target_label} rather than Equipment.")
                if eq_agg_in_with or _agg_uses_alias(ret_clause, all_eq_aliases):
                    raise InvalidRead(f"Aggregate query must aggregate {target_label}, not Equipment.")
    elif route == "tool" and tool_call is not None:
        if asks_signals or asks_discovery_risk:
            raise InvalidRead("Signal or discovery-risk questions about equipment kinds must query signals or risk directly.")
        arg_tag = getattr(tool_call.args, "tag", None)
        arg_act = getattr(tool_call.args, "activity", None)
        bound_ok = False
        if arg_tag:
            t_kind = equip_kind_by_tag.get(str(arg_tag).upper())
            if t_kind and all(k == t_kind for k in named_nouns):
                bound_ok = True
        elif arg_act and evidence is not None and evidence.schedule.get("schedule_available"):
            task = next(
                (a for a in evidence.schedule.get("activities", []) if a.get("activity_id") == arg_act),
                None,
            )
            if task:
                act_kinds = {
                    equip_kind_by_tag.get(str(t).upper())
                    for t in task.get("equipment_tags", [])
                    if equip_kind_by_tag.get(str(t).upper())
                }
                if act_kinds and all(k in act_kinds for k in named_nouns):
                    bound_ok = True
        if not bound_ok:
            raise InvalidRead("Equipment-kind qualifier requires a matching equipment tag or filtered query.")


def _compile_clarification_option(
    e: Evidence,
    opt: ClarificationDraft,
    last: Context,
    tag: str | None,
    *,
    model_question: str | None = None,
    selected_shift: int | None = None,
) -> _ClarificationChoice:
    q_text = model_question if model_question is not None else e.q.question
    if opt.route == "table" and opt.table_plan is not None:
        plan = validate_typed_plan(
            opt.table_plan,
            q_text,
            evidence=e,
            last=last,
            tag=tag,
            allow_or_clarify=True,
            selected_shift=selected_shift,
        )
        _check_unknown_qualifiers(q_text, route="table", evidence=e, plan=plan)
        label = render_plan_sentence(plan)
        return _ClarificationChoice(
            route="table",
            label=label,
            plan_meta=_serialize_plan(plan) or {"route": "table", "reads": []},
            plan=plan,
            question=q_text,
        )
    if opt.route == "cypher" and opt.cypher:
        if refusal := domain_impossibility_guard(q_text, source=None, allow_or_clarify=True):
            raise HardGuardError(refusal)
        validated = validate_turnaround_cypher(opt.cypher)
        _verify_cypher_grounding(q_text, validated, allow_or_clarify=True, selected_tag=tag)
        _check_unknown_qualifiers(q_text, route="cypher", evidence=e, cypher=validated)
        label = render_cypher_reading(validated)
        return _ClarificationChoice(
            route="cypher",
            label=label,
            plan_meta={"route": "cypher", "cypher": validated},
            cypher=validated,
            question=q_text,
        )
    if opt.route == "tool" and opt.tool_name:
        call = validate_tool_call(
            opt.tool_name,
            opt.tool_args,
            question=q_text,
            evidence=e,
            last=last,
            allow_or_clarify=True,
            selected_shift=selected_shift,
        )
        _check_unknown_qualifiers(q_text, route="tool", evidence=e, tool_call=call)
        label = render_tool_reading(call)
        return _ClarificationChoice(
            route="tool",
            label=label,
            plan_meta=_serialize_tool(call),
            tool_call=call,
            question=q_text,
        )
    raise InvalidRead("Invalid clarification option payload.")


def _execute_clarification_choice(
    e: Evidence, picked: _ClarificationChoice | Plan, last: Context, tag: str | None, shift: int
) -> tuple[Plan | None, Result, str, dict[str, Any] | None]:
    """Execute a stored clarification choice with zero LLM calls."""
    out = Result()
    if isinstance(picked, Plan):
        out = _run(e, picked, last, tag, shift)
        reading = render_plan_sentence(picked, out) if (out.brief.facts or out.tables) else ""
        emitted = _serialize_plan(picked) if (out.brief.facts or out.tables) else None
        return picked, out, reading, emitted
    if picked.route == "table" and picked.plan is not None:
        out = _run(e, picked.plan, last, tag, shift)
        reading = render_plan_sentence(picked.plan, out) if (out.brief.facts or out.tables) else ""
        emitted = _serialize_plan(picked.plan) if (out.brief.facts or out.tables) else None
        return picked.plan, out, reading, emitted
    if picked.route == "cypher" and picked.cypher:
        try:
            validated, rows, reading = run_cypher(
                e, picked.cypher, question=picked.question or e.q.question
            )
            render_cypher_result(out, validated, rows)
            emitted = {"route": "cypher", "cypher": validated}
        except EvidenceUnavailable as exc:
            out.warn(str(exc))
            reading = ""
            emitted = None
        return None, out, reading, emitted
    if picked.route == "tool" and picked.tool_call is not None:
        if picked.question and e.q.question != picked.question:
            e.q = e.q.model_copy(update={"question": picked.question})
        try:
            reading = execute_typed_tool(e, out, picked.tool_call, last=last)
            emitted = _serialize_tool(picked.tool_call) if (out.brief.facts or out.tables) else None
            ctx_plan = Plan(reads=[Read(source=picked.tool_call.tool_name)])
        except EvidenceUnavailable as exc:
            out.warn(str(exc))
            reading = ""
            emitted = None
            ctx_plan = None
        return ctx_plan, out, reading, emitted
    raise InvalidRead("Stored clarification choice has no executable payload.")


def _parse_miss_message(live_access: str) -> str:
    if live_access == "available":
        return "I could not parse that wording locally. Try Ask with AI for this wording."
    if live_access == "sign_in":
        return "I could not parse that wording locally. Sign in as an administrator to use Ask with AI."
    return "I could not parse that wording locally. Rephrase with a named measure, area, trade or record."


def _live_read(
    e: Evidence,
    last: Context,
    local: Plan | None,
    choice: str,
    cfg,
    tag: str | None,
    shift: int,
    *,
    local_raised_invalid: bool = False,
    model_question: str | None = None,
) -> tuple[Plan | None, Result, str, str, dict[str, Any] | None, dict[str, _ClarificationChoice]]:
    """Run the D25 model-first planner, validate strictly, and execute locally.

    Returns (context_plan, result, explanation, reading, validated_plan, clarification_choices).
    """
    q_model = model_question if model_question is not None else e.q.question
    retry_error: str | None = None
    prev_raw: str | None = None
    for attempt in (0, 1, 2):
        try:
            envelope, payload, kind, raw, cached = _plan_envelope(
                e.q, last, local, choice, cfg, tag, model_question=q_model, retry_error=retry_error
            )
        except (SizeMismatch, HardGuardError):
            raise
        except _EmptyPlannerReply:
            return local, Result(), "fallback", "", None, {}
        except (InvalidRead, ValidationError) as exc:
            next_err = _sanitize_retry_error(exc)
            if attempt < 2 and next_err and next_err != retry_error:
                retry_error = next_err
                continue
            return local, Result(), "fallback", "", None, {}
        except RecursionError:
            return local, Result(), "fallback", "", None, {}
        repeated_raw = prev_raw is not None and raw == prev_raw
        prev_raw = raw

        if envelope.action == "unsupported":
            # If the local reader already produced a valid grounded plan, fall back to it instead of declining.
            if local is not None and (
                (len(local.reads) == 1 and local.reads[0].source in TOOLS and local.reads[0].source != "unsupported")
                or _local_passes_d25_grounding(local, e.q.question, e, last, tag)
            ):
                return local, Result(), "fallback", "", None, {}
            out = Result()
            refusal = unsupported_message(e.q.question)
            out.warn(refusal.message)
            if refusal.follow:
                out.follow = list(refusal.follow)
            if not cached and not retry_error:
                simple.store_validated_ai_cache(cfg, cache_kind=kind, cache_payload=payload, value=raw)
            return None, out, "refused", "", None, {}

        if envelope.action == "clarify":
            choices: dict[str, _ClarificationChoice] = {}
            seen_labels: set[str] = set()
            for opt in envelope.options or ():
                try:
                    compiled = _compile_clarification_option(
                        e, opt, last, tag, model_question=q_model, selected_shift=shift
                    )
                except (SizeMismatch, HardGuardError):
                    raise
                except (InvalidRead, ValidationError, RecursionError):
                    continue
                if compiled.label in seen_labels:
                    continue
                seen_labels.add(compiled.label)
                choices[f"choice_{len(choices) + 1}"] = compiled
            if len(choices) < 2:
                if attempt < 2 and not cached and not repeated_raw:
                    retry_error = "Clarification options failed validation; return a valid execute plan or 2 distinct grounded options."
                    continue
                return local, Result(), "fallback", "", None, {}
            out = Result()
            out.warn("Choose the reading you want me to run.")
            if not cached and not retry_error:
                simple.store_validated_ai_cache(cfg, cache_kind=kind, cache_payload=payload, value=raw)
            return None, out, "clarified", "", None, choices

        # action == "execute"
        try:
            if envelope.route == "table" and envelope.table_plan is not None:
                model_plan = validate_typed_plan(
                    envelope.table_plan, q_model, evidence=e, last=last, tag=tag, selected_shift=shift
                )
                local_rejected = local_raised_invalid or (
                    local is not None and bool(local.reads) and all(r.source == "unsupported" for r in local.reads)
                )
                _avg_m = re.fullmatch(
                    r"\s*(?:what\s+(?:is|are)\s+(?:the\s+)?|show\s+(?:the\s+)?|give\s+(?:me\s+)?(?:the\s+)?)?"
                    r"(?:average|avg|mean)\s+"
                    r"(?P<measure>(?:number\s+of\s+)?(?:people|headcount|crew\s+size)|float(?:\s+hours?)?|(?:planned\s+)?hours?)\s+"
                    r"(?:per|for\s+each|across(?:\s+all)?|of(?:\s+all)?)\s+"
                    r"(?:scheduled\s+)?(?:tasks?|activit(?:y|ies))\s*[.?!]*\s*",
                    q_model,
                    re.I,
                )
                _expected_avg_measure: str | None = None
                if _avg_m is not None:
                    _avg_noun = _avg_m.group("measure").lower()
                    if "float" in _avg_noun:
                        _expected_avg_measure = "float_hours"
                    elif "hour" in _avg_noun:
                        _expected_avg_measure = "hours"
                    else:
                        _expected_avg_measure = "people"
                is_explicit_activity_avg = (
                    _expected_avg_measure is not None
                    and len(model_plan.reads) == 1
                    and model_plan.reads[0].source == "activities"
                    and model_plan.reads[0].op == "avg"
                    and model_plan.reads[0].measure == _expected_avg_measure
                    and not model_plan.reads[0].where
                    and not model_plan.reads[0].by
                    and not model_plan.reads[0]._explicit_rank
                )
                _check_unknown_qualifiers(q_model, route="table", evidence=e, plan=model_plan)
                if (
                    _expected_avg_measure is not None
                    and len(model_plan.reads) == 1
                    and model_plan.reads[0].source == "activities"
                    and model_plan.reads[0].op == "avg"
                    and model_plan.reads[0].measure != _expected_avg_measure
                ):
                    raise InvalidRead("Activity average measure does not match the question.")
                if local_rejected and not is_explicit_activity_avg and all(
                    not r.where and not r.by and not r._explicit_rank and not (r.op == "list" and r.measure)
                    for r in model_plan.reads
                ):
                    raise InvalidRead("Unfiltered table scan cannot answer a question whose qualifier was rejected.")
                model_result = _run(e, model_plan, last, tag, shift)
                # Two-reader cross-check: if the regex fallback ALSO produced a valid D25 table plan
                # that differs semantically AND returns different data, let the human planner choose.
                if (
                    local is not None
                    and _local_passes_d25_grounding(local, e.q.question, e, last, tag)
                    and canonical_plan(local) != canonical_plan(model_plan)
                ):
                    try:
                        local_result = _run(e, local, last, tag, shift)
                    except (InvalidRead, ValidationError):
                        local_result = None
                    if local_result is not None and _result_signature(local_result) != _result_signature(model_result):
                        label_model = render_plan_sentence(model_plan)
                        label_local = render_plan_sentence(local)
                        if label_model != label_local:
                            choices = {
                                "choice_1": _ClarificationChoice(
                                    route="table",
                                    label=label_model,
                                    plan_meta=_serialize_plan(model_plan) or {"route": "table", "reads": []},
                                    plan=model_plan,
                                    question=e.q.question,
                                ),
                                "choice_2": _ClarificationChoice(
                                    route="table",
                                    label=label_local,
                                    plan_meta=_serialize_plan(local) or {"route": "table", "reads": []},
                                    plan=local,
                                    question=e.q.question,
                                ),
                            }
                            out = Result()
                            out.warn("Two readings fit this question. Choose the one you want me to run.")
                            if not cached and not retry_error:
                                simple.store_validated_ai_cache(cfg, cache_kind=kind, cache_payload=payload, value=raw)
                            return None, out, "clarified", "", None, choices
                reading = render_plan_sentence(model_plan, model_result) if (model_result.brief.facts or model_result.tables) else ""
                emitted = _serialize_plan(model_plan) if (model_result.brief.facts or model_result.tables) else None
                if not cached and not retry_error:
                    simple.store_validated_ai_cache(cfg, cache_kind=kind, cache_payload=payload, value=raw)
                return model_plan, model_result, ("cached" if cached else "live"), reading, emitted, {}

            if envelope.route == "cypher" and envelope.cypher:
                has_cypher_in = disjunction_covered_by_in(q_model, extract_cypher_in_lists(envelope.cypher))
                if refusal := domain_impossibility_guard(q_model, source=None, allow_or_clarify=has_cypher_in):
                    raise HardGuardError(refusal)
                pre_validated = validate_turnaround_cypher(envelope.cypher)
                _verify_cypher_grounding(q_model, pre_validated, allow_or_clarify=False, selected_tag=tag)
                _check_unknown_qualifiers(q_model, route="cypher", evidence=e, cypher=pre_validated)
                out = Result()
                try:
                    validated, rows, reading = run_cypher(e, envelope.cypher, question=q_model)
                    render_cypher_result(out, validated, rows)
                    if rows:
                        # Record a single-value area/tag focus from the returned rows for multi-turn follow-ups.
                        area_vals = {str(r[k]) for r in rows for k in r if k.lower().endswith("area") and isinstance(r[k], str) and re.fullmatch(r"\d{3}-[A-Z]", str(r[k]))}
                        tag_vals = {str(r[k]) for r in rows for k in r if k.lower().endswith("tag") and isinstance(r[k], str) and re.fullmatch(r"[A-Z]{1,2}-\d{4}[A-Z]?", str(r[k]))}
                        if len(tag_vals) == 1:
                            out.focus = f"tag={next(iter(tag_vals))}"
                        elif len(area_vals) == 1:
                            out.focus = f"area={next(iter(area_vals))}"
                    emitted = {"route": "cypher", "cypher": validated}
                    expl = "cached" if cached else "live"
                except EvidenceUnavailable as exc:
                    out.warn(str(exc))
                    reading = ""
                    emitted = None
                    expl = "refused"
                except RuntimeError as exc:
                    raise InvalidRead(f"Cypher execution failed: {exc}") from exc
                if not cached and not retry_error:
                    simple.store_validated_ai_cache(cfg, cache_kind=kind, cache_payload=payload, value=raw)
                ctx_plan = Plan(reads=[Read(source="cypher")]) if (out.brief.facts or out.tables) else None
                return ctx_plan, out, expl, reading, emitted, {}

            if envelope.route == "tool" and envelope.tool_name:
                out = Result()
                try:
                    call = validate_tool_call(
                        envelope.tool_name,
                        envelope.tool_args,
                        question=q_model,
                        evidence=e,
                        last=last,
                        selected_shift=shift,
                    )
                    _check_unknown_qualifiers(q_model, route="tool", evidence=e, tool_call=call)
                    reading = execute_typed_tool(e, out, call, last=last)
                    if not out.brief.limit:
                        out.warn("Planning evidence only.")
                    emitted = _serialize_tool(call) if (out.brief.facts or out.tables) else None
                    ctx_plan = Plan(reads=[Read(source=call.tool_name)]) if (out.brief.facts or out.tables) else None
                    if out.brief.facts or out.tables:
                        if act_arg := getattr(call.args, "activity", None):
                            out.assumptions.setdefault("activity", act_arg)
                        if opt_arg := getattr(call.args, "option", None):
                            out.assumptions.setdefault("scope_option", opt_arg)
                        if not out.focus:
                            if tag_arg := getattr(call.args, "tag", None):
                                out.focus = f"tag={tag_arg}"
                            elif area_arg := getattr(call.args, "area", None):
                                out.focus = f"area={area_arg}"
                    expl = "cached" if cached else "live"
                except EvidenceUnavailable as exc:
                    out.warn(str(exc))
                    reading = ""
                    emitted = None
                    ctx_plan = None
                    expl = "refused"
                if not cached and not retry_error:
                    simple.store_validated_ai_cache(cfg, cache_kind=kind, cache_payload=payload, value=raw)
                return ctx_plan, out, expl, reading, emitted, {}

            raise InvalidRead("Planner execute action had no supported route payload.")
        except (SizeMismatch, HardGuardError):
            raise
        except (InvalidRead, ValidationError) as exc:
            next_err = _sanitize_retry_error(exc)
            if attempt < 2 and not cached and not repeated_raw and next_err and next_err != retry_error:
                retry_error = next_err
                continue
            return local, Result(), "fallback", "", None, {}
        except RecursionError:
            return local, Result(), "fallback", "", None, {}
    return local, Result(), "fallback", "", None, {}


def _scope(e, member):
    q = e.q
    versions = [(r["request_id"], r["version"], r["match_status"], r["resolved_tag"], r["status"])
                for r in e.snapshot["items"]]
    revision = hashlib.sha256(json.dumps(versions, separators=(",", ":")).encode()).hexdigest()
    return (q.exercise_id, member.user_id, member.effective_role, member.is_admin, e.state.erp_client.ppc_role,
            e.state.schedule_client.ppc_role, e.state.ot_client.ppc_role,
            q.as_of_month, q.panel, q.tag, q.shift, q.request_id, q.scenario, q.preset, tuple(q.remove_ids or ()),
            q.remove_ids is None, e.snapshot["epoch"], e.snapshot["frozen"], revision)


_BRIEF_COMMON_WORDS = frozenset({
    "show", "list", "what", "which", "give", "tell", "check", "summarize", "summary", "overview",
    "brief", "status", "report", "me", "my", "our", "us", "the", "a", "an", "this", "that",
    "current", "selected", "for", "of", "on", "in", "to", "at", "is", "are", "be", "do", "does",
    "any", "all", "open", "active", "please", "can", "you", "and",
})
_BRIEF_TOPIC_WORDS: dict[str, frozenset[str]] = {
    "shift": frozenset({
        "shift", "shifts", "blocker", "blockers", "blocking", "blocked", "simops", "conflict",
        "conflicts", "huddle", "plan", "handoff", "next", "previous", "prior", "following",
        "upcoming", "coming",
    }),
    "materials": frozenset({
        "material", "materials", "po", "order", "orders", "purchase", "spare", "spares", "part",
        "parts", "staging", "staged", "kit", "kitting", "delivery", "promised", "ready", "readiness",
        "supply", "supplier",
    }),
    "handover": frozenset({
        "handover", "handback", "signoff", "sign", "off", "punch", "punchlist", "review", "reviews",
        "pending", "ready", "readiness", "release",
    }),
    "pack": frozenset({
        "pack", "package", "work", "request", "job", "equipment", "asset", "tag", "inspection",
        "history", "scope", "notes", "details",
    }),
    "capacity": frozenset({
        "capacity", "craft", "crafts", "trade", "trades", "crew", "crews", "shortfall",
        "shortfalls", "overload", "overloads", "loading", "hours", "limit", "limits",
    }),
    "setups": frozenset({
        "setup", "setups", "shared", "bundle", "bundles", "group", "groups", "savings",
    }),
    "value": frozenset({
        "value", "finance", "cost", "costs", "budget", "savings", "spend", "estimate", "estimates",
        "usd",
    }),
    "brief": frozenset({
        "turnaround", "manager", "executive", "unit", "5a", "plan", "scope", "schedule", "readiness",
    }),
}


def _brief_fallback_allowed(
    question: str, topic: str, *, tag: str | None, request_id: str | None, shift: int | None
) -> bool:
    """Allow named-brief fallback only when every question word belongs to the brief's closed vocabulary."""
    allowed = _BRIEF_TOPIC_WORDS.get(topic)
    if allowed is None:
        return False
    vocab = _BRIEF_COMMON_WORDS | allowed
    shift_str = str(shift) if shift is not None else None
    ids = {tok for raw in (tag, request_id, shift_str) if raw for tok in re.findall(r"[a-z0-9]+", raw.lower())}
    tokens = re.findall(r"[a-z0-9]+", question.lower())
    return bool(tokens) and all(tok in vocab or tok in ids for tok in tokens)


def _reference(q, last: Context):
    """Resolve references locally, while keeping the panel selection as the conversation key."""
    if request_lookup(q.question):
        if not re.fullmatch(r"WR-5A-\d+", q.request_id or "") or last.plan and "this " in q.question.lower():
            return q, "Name the work request or select one and ask about the displayed request."
        return q.model_copy(update={"question": SELECTED_REQUEST.sub(q.request_id, q.question)}), ""
    if re.search(r"\bthat shift\b", q.question, re.I):
        if last.shift is None or re.search(r"\b(?:this shift|shift\s*#?\s*\d+)\b", q.question, re.I):
            return q, "Name the shift number. The previous answer did not identify one unambiguous shift."
        text = re.sub(r"\bthat shift\b", f"shift {last.shift}", q.question, flags=re.I)
        return q.model_copy(update={"question": text, "shift": last.shift}), ""
    if match := re.fullmatch(r"what(?: is|['’]s) blocking shift\s*#?\s*(\d{1,2})[.?!]*", q.question, re.I):
        number = int(match[1])
        if 1 <= number <= 56:
            return q.model_copy(update={"shift": number}), ""
    if last.plan and any(r.source == "orders" for r in last.plan.reads):
        if lookup := order_reference(q.question):
            key = last.assumptions.get("order_id")
            if not key or len(last.plan.reads) != 1:
                return q, "Name one purchase order and ask for its issued status or kitting state."
            if lookup == "requirement":
                # Require this exact PO to appear in the pack evidence. The
                # selected equipment may have another order for another item.
                return q.model_copy(update={"question": f"Check staging for {key}"}), ""
            if lookup == "unknown":
                return q, ("The order shows stock, kitting and a supplier promise. Check the matching work pack "
                           "for staging and the step need date. For a timing comparison, name the deadline.")
            return q.model_copy(update={"question": f"Show the status of {key}"}), ""
    return q, ""


def investigate(e: Evidence, *, threads, member, access, cfg, at, read):
    q = e.q
    live_access = access()
    live = q.use_live_ai and live_access == "available"
    if live:
        require_synthetic_input(q.question)
    # Resolve once for every tool, table and date guard. Keep the panel's
    # selected shift in the conversation identity.
    scope = _scope(e, member)
    last = threads.load(q.turn, scope)
    if q.choice_id:
        if q.expected_snapshot and q.expected_snapshot != e.comparison.get("snapshot"):
            raise HTTPException(409, "The work list changed. Refresh the preview before asking again.")
        picked = threads.take_clarification(q.turn or "", scope, q.choice_id)
        if picked is None:
            raise HTTPException(
                409,
                "That clarification choice expired, was already used, or does not match this selection. Ask again.",
            )
        ctx_plan = None
        out = Result()
        reading = ""
        emitted_plan = None
        try:
            ctx_plan, out, reading, emitted_plan = _execute_clarification_choice(e, picked, last, q.tag, q.shift)
        except SizeMismatch:
            out.warn("That number does not match the selected records. Check the list, year and filters.")
        except HardGuardError as exc:
            out.warn(exc.refusal.message)
            if exc.refusal.follow:
                out.follow = list(exc.refusal.follow)
        except (InvalidRead, ValidationError):
            out.warn("I could not run that stored option on the current plan.")
        if not out.brief.limit:
            out.warn("Planning evidence only.")
        if e.snapshot["epoch"] != e.state.sync_engine.get_exercise_epoch(q.exercise_id):
            raise HTTPException(409, "The exercise changed. Refresh the plan.")
        ok = bool(ctx_plan or emitted_plan)
        ctx = Context(ctx_plan, out.focus, out.assumptions, "analysis" if ok else "unknown", shift=q.shift)
        return {
            "topic": "analysis" if ok else "unknown",
            "turn": threads.save(scope, ctx),
            "as_of_utc": at,
            "live_access": live_access,
            "decision": "local",
            "explanation": "clarified",
            "limit": out.brief.limit,
            "reading": reading,
            "facts": out.brief.facts,
            "visible": out.brief.present(),
            "tables": out.tables,
            "follow_ups": out.follow,
            "clarifications": [],
            "validated_plan": emitted_plan,
            "reference_resolved": False,
        }
    resolved, reference_limit = _reference(q, last)
    resolved_locally = False
    if resolved is not q:
        # Never send a record identifier inferred from an earlier turn.
        live = False
        resolved_locally = True
        q = resolved
    q, pack_limit, bound_pack = simple.pack_observation(q, last.topic)
    # Keep relative shift wording ("current/next/previous shift") intact for external LLM prompts
    # while resolving the panel offset locally for deterministic guards, fallback, and server-side binding.
    model_question = q.question
    q = e.q = simple.resolve_relative_shift(q)
    incomplete = last.missing_trial(q.question)
    previous = last.plan.subject if last.plan else None
    prior_source = previous.source if previous else None
    historical = history.refers_to_history(q.question, previous)
    if q.expected_snapshot and q.expected_snapshot != e.comparison.get("snapshot"):
        raise HTTPException(409, "The work list changed. Refresh the preview before asking again.")
    equipment = {row["tag"]: row for row in e.equipment}
    tags = set(equipment)
    refs = simple._references(q.question)
    # The panel supplies another reference, never a fallback for an
    # explicit one. Resolve the whole set before any reader or model runs.
    selected = refs & tags
    if SELECTED_TAG.search(q.question):
        selected.add(q.tag)
    tag = next(iter(selected)) if len(selected) == 1 else None
    match = re.search(r"\bshift\s*#?\s*(\d+)", q.question.lower())
    shift = int(match[1]) if match else q.shift
    decision = explanation = "local"
    out = Result()
    plan = None
    reading = ""
    emitted_plan = None
    clarification_choices: dict[str, _ClarificationChoice] = {}
    hard_refused = False
    pending_disjunction = None
    local_parse_miss = False
    local_raised_invalid = False
    topic = "unknown"
    ids = set(re.findall(r"\bWR-5A-\d+\b", q.question.upper()))
    missing_job = ids and not ids <= {r["request_id"] for r in e.snapshot["items"]}
    areas = set(re.findall(r"\b\d{3}-[A-Z]\b", q.question.upper()))
    live_model_ready = live and simple.chat_ready(cfg)
    if refusal := pre_model_guard(
        e=e, q=q, last=last, at=at, tags=tags, equipment=equipment, selected=selected,
        ids=ids, areas=areas, missing_job=missing_job, incomplete=incomplete,
        bound_pack=bound_pack, reference_limit=reference_limit, pack_limit=pack_limit,
        historical=historical, previous=previous, prior_source=prior_source,
        live=live_model_ready,
    ):
        hard_refused = True
        out.warn(refusal.message)
        if refusal.follow:
            out.follow = list(refusal.follow)
    else:
        local = None
        if not (bound_pack or simple.handover_question(q.question)):
            local_res = propose_local_result(q, last, tag, live=live_model_ready)
            local_parse_miss = local_res.parse_miss
            local_raised_invalid = local_res.raised_invalid
            if local_res.refusal:
                if local_res.refusal.code == "disjunction" and live and simple.chat_ready(cfg):
                    # Hold the disjunction refusal until the live planner clarifies or executes cleanly.
                    pending_disjunction = local_res.refusal
                else:
                    hard_refused = True
                    out.warn(local_res.refusal.message)
                    if local_res.refusal.follow:
                        out.follow = list(local_res.refusal.follow)
            elif local_res.plan is not None:
                if len(local_res.plan.reads) == 1 and local_res.plan.reads[0].source == "history_limit":
                    _tool(e, out, "history_limit", tag, shift, last)
                    hard_refused = True
                else:
                    local = local_res.plan
                    # A wrong size invalidates the whole question before either
                    # provider sees it. The reader uses the dated, filtered rows.
                    if any(r._expected_size is not None for r in local.reads):
                        try:
                            _run(e, local, last, tag, shift)
                        except SizeMismatch:
                            local = None
                            hard_refused = True
                            out.warn("That number does not match the selected records. Check the list, year and filters.")
                        except (InvalidRead, ValidationError):
                            local = None if (live and simple.chat_ready(cfg)) else Plan(reads=[Read(source="unsupported")])
            elif local_res.raised_invalid and not (live and simple.chat_ready(cfg)):
                local = Plan(reads=[Read(source="unsupported")])
        hint, missing = simple.brief_topic(q, bound_pack)
        choice = hint
        direct = q.question in {"Can we free a crew?", "What can Finance count?", "What changes next shift?",
                                "What still needs review?", "Is the spare ready?", "What changed since the last turnaround?",
                                "Brief the turnaround manager"}
        table_request = not direct and re.search(
            r"\b(how many|count|number of|longest|shortest|rank|average|submissions?)\b", q.question.lower())
        query_request = not direct and not bound_pack and bool(
            re.match(
                r"^\s*(?:which|list|show|find|compare|summarize|"
                r"what\s+(?:equipment|tags?|activit(?:y|ies)|jobs?|work|orders?|permits?|repairs?|"
                r"reviews?|conflicts?|setups?|signals?|risks?|trades?|handbacks?|connects?))\b",
                q.question.lower(),
            )
            or re.search(r"\b(?:omit(?:ted|s)?|omissions?|drop(?:ped|s)?|cut(?:s)?|remov(?:ed?|es))\b", q.question.lower())
        )
        # A count of inspection submissions can still use a validated table
        # read. The word inspection alone cannot open an equipment pack.
        is_live_rotation_table_q = (
            live_model_ready
            and bool(
                re.search(
                    r"\b(?:how\s+many|count|total|sum|average|hours?|people|crews?|trades?|overloads?|reviews?|conflicts?)\b",
                    q.question,
                    re.I,
                )
            )
            and not re.search(
                r"\b(?:brief|huddle|handover|blockers?|changes?|shift\s*#?\s*\d+)\b",
                q.question,
                re.I,
            )
        )
        if out.brief.limit:
            # An unresolved choice of records cannot be delegated.
            choice = "unknown"
        elif not local and missing and not table_request and not (live_model_ready and query_request):
            out.warn(missing)
        elif not local and simple.unresolved_cost(
                q.question, after_scope=prior_source in {"compare", "reprice", "omissions"}):
            choice = "unknown"
            hard_refused = True
            out.warn("Name a scope option for an estimate, or choose the records you want to compare.")
            out.follow = ["Compare the scope options", "What was the actual cost in 2025?"]
        elif ((not local or any(r.source == "huddle" for r in local.reads))
              and simple.unbound_rotation(q.question)
              and (not is_live_rotation_table_q or (local is not None and any(r.source == "huddle" for r in local.reads)))):
            choice, local = "unknown", None
            hard_refused = True
            out.warn("Choose one shift by number for a brief. Check whether it is a day or night shift.")
        elif live and cfg.decision_ready:
            # Only offer a table/graph read if it has a candidate, an explicit request,
            # or an unknown subject. A named brief already has its issued reader.
            analytical = not direct and not bound_pack and not simple.handover_question(q.question) and bool(
                local or local_raised_invalid or table_request or query_request or hint == "unknown"
            )
            choice, decision = simple._choose(q, model_question, cfg, analytical=analytical, bound_pack=bound_pack)
        # A broad classification (e.g. "scope") is not evidence for an unfamiliar question.
        # Request an explicit read instead of showing an unrelated panel summary.
        unfamiliar = not direct and hint == "unknown" and choice != "unknown"
        # When live D25 is active without a separate decider model, route any non-direct,
        # non-pack, non-handover question directly to D25 (while keeping named brief tools inside D25).
        live_direct_planner = (
            live_model_ready
            and not out.brief.limit
            and not direct
            and not bound_pack
            and not simple.handover_question(q.question)
            and bool(q.question.strip())
            and (
                not cfg.decision_ready
                or choice == "analysis"
                and bool(local or local_raised_invalid or table_request or query_request or hint == "unknown")
            )
        )
        if not out.brief.limit and (
            local or local_raised_invalid or choice == "analysis" or unfamiliar or table_request or live_direct_planner or pending_disjunction
        ):
            plan = local
            can_call_planner = live_model_ready and (
                not cfg.decision_ready or decision in {"live", "cached"}
            )
            if can_call_planner:
                live_access = access()
                if live_access == "available":
                    try:
                        plan, out, explanation, reading, emitted_plan, clarification_choices = _live_read(
                            e,
                            last,
                            local,
                            choice,
                            cfg,
                            tag,
                            shift,
                            local_raised_invalid=local_raised_invalid,
                            model_question=model_question,
                        )
                    except SizeMismatch:
                        plan, out, explanation, reading, emitted_plan, clarification_choices = (
                            None, Result(), "refused", "", None, {}
                        )
                        hard_refused = True
                        out.warn("That number does not match the selected records. Check the list, year and filters.")
                    except HardGuardError as exc:
                        plan, out, explanation, reading, emitted_plan, clarification_choices = (
                            None, Result(), "refused", "", None, {}
                        )
                        hard_refused = True
                        out.warn(exc.refusal.message)
                        if exc.refusal.follow:
                            out.follow = list(exc.refusal.follow)
            if pending_disjunction is not None and not clarification_choices:
                # A held disjunction refusal is released ONLY when the planner returns validated
                # clarification options OR executes a grounded same-field multi-value IN [...] union covering every disjunct.
                resolved_by_in = False
                if explanation in {"live", "cached"} and emitted_plan:
                    if emitted_plan.get("route") == "table":
                        table_in_lists = []
                        for r in emitted_plan.get("reads") or []:
                            for c in r.get("where") or []:
                                fld, op, val = condition(c)
                                if op == "in":
                                    table_in_lists.append((fld, [p.strip() for p in val.split(",") if p.strip()]))
                        resolved_by_in = disjunction_covered_by_in(q.question, table_in_lists)
                    elif emitted_plan.get("route") == "cypher":
                        resolved_by_in = disjunction_covered_by_in(
                            q.question, extract_cypher_in_lists(str(emitted_plan.get("cypher") or ""))
                        )
                if not resolved_by_in:
                    plan, out, explanation, reading, emitted_plan, clarification_choices = (
                        None, Result(), "refused", "", None, {}
                    )
                    hard_refused = True
                    out.warn(pending_disjunction.message)
                    if pending_disjunction.follow:
                        out.follow = list(pending_disjunction.follow)
            elif explanation in {"local", "fallback"}:
                if plan is None and local_raised_invalid and not out.brief.limit:
                    plan = Plan(reads=[Read(source="unsupported")])
                if plan:
                    try:
                        out = _run(e, plan, last, tag, shift)
                        if (out.brief.facts or out.tables) and all(r.source not in TOOLS for r in plan.reads):
                            reading = render_plan_sentence(plan, out)
                    except InvalidRead:
                        plan = None
            topic = "analysis" if (plan or emitted_plan) else "unknown"
            generic_unsup = unsupported_message(q.question)
            is_generic_planner_decline = (
                explanation == "refused"
                and generic_unsup.code == "unsupported"
                and out.brief.limit == generic_unsup.message
            )
            brief_fallback = (
                topic == "unknown"
                and (explanation == "fallback" or is_generic_planner_decline)
                and not clarification_choices
                and not hard_refused
                and not local_raised_invalid
                and not table_request
                and hint in _BRIEF_TOPIC_WORDS
                and choice == hint
                and _brief_fallback_allowed(q.question, choice, tag=q.tag, request_id=q.request_id, shift=shift)
                and not simple._outside_selection(q, at, refs - {q.tag, q.request_id}, tags)
            )
            if brief_fallback:
                topic = choice
                explanation = "fallback"
                out = Result()
                out.brief = read(topic)
                if not simple._pin_sources(out.brief, refs - {q.tag, q.request_id}):
                    topic = "unknown"
                    out = Result()
        elif not out.brief.limit and choice != "unknown" and not simple._outside_selection(q, at, refs - {q.tag, q.request_id}, tags):
            topic = choice
            out.brief = read(topic)
            if not simple._pin_sources(out.brief, refs - {q.tag, q.request_id}):
                topic = "unknown"
                out = Result()
                if q.question.startswith("Check staging for "):
                    out.warn("The selected pack has no visible staging requirement for that order. "
                             "Its supplier promise cannot establish the step need date.")
            elif (
                live
                and decision != "fallback"
                and len(out.brief.facts) >= 2
                and simple.chat_ready(cfg)
                and not RELATIVE_SHIFT_RE.search(model_question)
                and not simple.handover_question(model_question)
            ):
                live_access = access()
                if live_access == "available":
                    explanation = simple._compose(model_question, choice, out.brief, cfg)
    if not out.brief.limit:
        if not live and local_parse_miss and not hard_refused:
            out.warn(_parse_miss_message(live_access))
        else:
            out.warn("I need a clearer question. Name a record or ask for a measure by area, trade or equipment.")
    if e.snapshot["epoch"] != e.state.sync_engine.get_exercise_epoch(q.exercise_id):
        raise HTTPException(409, "The exercise changed. Refresh the plan.")
    # Store only the failed intent, never the rejected wording. A failed
    # trial cannot lend its direction to the next question.
    declined = (not out.assumptions and not out.brief.facts and not clarification_choices
                and (proposes_trial(q.question) or incomplete))
    # Keep the actually executed plan for validated_plan telemetry before
    # substituting a follow-up Context plan for single-opening actual_id lookups.
    executed_plan = plan
    # A follow-up about money after a single opening belongs to that exact
    # issued record. Recheck access and read the fields again on the next turn.
    if actual_id := out.assumptions.get("actual_id"):
        plan = Plan(reads=[Read(source="history", op="sum", measure="actual_hours", where=[f"id={actual_id}"])])
    # Only a successful lookup about one shift can give "that shift" a meaning.
    point = None
    if out.brief.facts and (topic in {"shift", "brief"} or plan and plan.subject.source in {
            "roster", "coverage", "activities", "permits", "reviews", "loading"}):
        if match or re.search(r"\bthis shift\b", q.question, re.I):
            point = shift
        elif plan and len(plan.reads) == 1 and plan.subject.source == "coverage":
            points = [int(c.split("=")[1]) for c in plan.subject.where if re.fullmatch(r"shift=\d+", c)]
            if len(points) == 1:
                point = points[0]
    shown = 0
    if plan and len(plan.reads) == len(out.tables) == 1:
        # The first page of an ordinary list is not a selected subset.
        # An explicit ranking, or a complete list, can be named by size.
        table = out.tables[0]
        if plan.subject._explicit_rank or (plan.subject.op == "list" and len(table["records"]) == len(table["rows"])):
            shown = len(table["rows"])
    save_plan = None if (plan is not None and all(r.source == "unsupported" for r in plan.reads)) else plan
    if clarification_choices:
        context = last
    else:
        context = Context(save_plan, out.focus, out.assumptions, topic, declined_trial=declined, shift=point, shown=shown)
    turn_token = threads.save(scope, context)
    if clarification_choices:
        threads.store_clarifications(turn_token, scope, clarification_choices)
    if emitted_plan is None and executed_plan and (out.brief.facts or out.tables):
        emitted_plan = _serialize_plan(executed_plan)
    clarifications_payload = [
        {"choice_id": cid, "label": ch.label, "plan": ch.plan_meta}
        for cid, ch in clarification_choices.items()
    ]
    return {"topic": topic, "turn": turn_token, "as_of_utc": at,
            "live_access": live_access, "decision": decision, "explanation": explanation,
            "limit": out.brief.limit, "reading": reading, "facts": out.brief.facts,
            "visible": out.brief.present(), "tables": out.tables, "follow_ups": out.follow,
            "clarifications": clarifications_payload, "validated_plan": emitted_plan,
            "reference_resolved": resolved_locally}
