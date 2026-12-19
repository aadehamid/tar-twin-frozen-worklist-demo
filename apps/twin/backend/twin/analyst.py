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
    _check_cypher_param_refs, cypher_schema_prompt, extract_prior_cypher_params, record_prior_tags,
    render_cypher_reading, render_cypher_result, run_cypher, validate_turnaround_cypher,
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
    ClarificationDraft, ModelEnvelope, RELATIVE_SHIFT_RE,
    render_plan_sentence, schema_prompt_summary, validate_typed_plan,
)
from twin.analyst_sources import Evidence, FIELDS
from twin.analyst_tools import (
    ValidatedToolCall, execute_typed_tool, render_tool_reading, tool_schema_prompt, validate_tool_call,
)
from twin.observable import EvidenceUnavailable
from twin.planning_evidence import pack_brief, scope_brief
from twin.planning_materials import order_reference
from twin.planning_subject import (
    SELECTED_REQUEST,
    SELECTED_TAG,
    past_event,
    prior_price,
    request_lookup,
    unknown_margin,
)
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
            '"drop_fields": [], '
            '"selection_mode": "default|top|bottom|extreme", "rank_by": "<numeric field or empty string>", '
            '"expected_subject_size": null, "subject_where": null, "exclude_unmatched": true, "show_all_rows": false}]}\n'
            '  (Rules: ALWAYS set measure="" and rank_by="" for op="count"; NEVER put "id", "tag", or "request" in measure or rank_by. '
            'On op="list", set measure="<numeric field>" when sorting/ranking or displaying a specific numeric column (e.g. trades op="list" measure="gap" for over-capacity trades, coverage op="list" measure="people" for headcount rosters), and set measure="" for plain ID/status lists. '
            'ALWAYS set order="desc" unless the question explicitly asks for lowest, least, smallest, minimum, fewest, shortest, earliest, tightest, most constrained, or ascending order. '
            'Keep limit=8 unless the question states a rank count like "top 3" or "top 20" (ALWAYS set selection_mode="top" or "bottom" with limit=N for top/bottom N rankings), or limit=1 for a single superlative; '
            'set show_all_rows=true (with limit=30) on op="list" whenever listing all matching records ("Which work requests/jobs/activities/trades/orders/equipment...", "List...", "Show all...") without a top-N rank count so rows past #8 are not truncated (NEVER switch op="count" to op="list"). '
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
            "1. ALWAYS use route='table' for single-table queries (counts, sums, averages, min/max, lists, rankings, "
            "rank-then-aggregate via rank_by + selection_mode='top'|'bottom' + limit, and same-table follow-ups with from_prior, including setups — for shared setup/isolation/scaffold cost and hours totals by area use route='table' on 'setups' with op='sum' by='area' using two reads in table_plan.reads when both cost and hours are asked — work with has_repair/open_repair/closed_repair, repairs, permits, reviews, activities, orders, signals, risk, logistics, conflicts) — EXCEPT (a) when a single-table question specifically asks to COUNT distinct/unique values (such as 'how many distinct/unique crews...'), use route='cypher' with count(DISTINCT ...) (keep permit/repair listings and counts by kind/issuer/status on route='table'), and (b) when a follow-up references the prior turn's entity/tag set on a DIFFERENT table than prior[0].source (use route='cypher' per Rule 2).\n"
            "2. ALWAYS use route='cypher' when a question joins two or more tables (such as Setup + Work via :FOR_REQUEST, work + orders, equipment + repairs + signals, permits + activities, conflicts + logistics + activities, connections + relief, reviews + permits, history + work, risk + activities, handback + repairs, signals + risk), traverses P&ID :CONNECTED_TO paths, asks for count(DISTINCT ...), asks NOT-EXISTS across tables, OR switches to a DIFFERENT table than prior[0].source while referencing the prior turn's entity/tag set (reference ONLY bound names in prior_params, e.g. $prior_tag, $prior_tags via e.tag IN $prior_tags, $prior_area, $prior_activity, $prior_setup_id, $prior_order_id; for example after a signals turn, querying discovery risk for that equipment MUST use route='cypher' with MATCH (s:Signal)-[:ON_EQUIPMENT]-(e:Equipment {tag: $prior_tag})-[:ON_EQUIPMENT]-(rk:Risk) ...; NEVER invent raw IDs or placeholders).\n"
            "3. Use route='tool' for what-if scenarios (delay, staffing, supplier, reprice), scope comparisons/omissions, "
            "schedule network (path, roster, timing, resources — prefer tool_name='timing' for 'When is ACT-5A-xxx scheduled?' or activity timing/float), "
            "and structured briefs (asset, huddle, lessons, decisions, safety_review, freeze, discovery).\n"
            "4. Use action='clarify' ONLY when the question is genuinely ambiguous (an OR between different filter fields, "
            "an unmapped subjective qualifier like 'best'/'worst'/'most urgent'/'highest priority'/'fix first'/'need attention'/'most critical' on a table that lacks that column, an ambiguous reference without a prior focus, or asking which temporary repairs/clamps are in scope/covered/omitted/addressed/need removal without naming a scope option or concrete schema column) and provide 2 to 3 concrete structured options instead of guessing or listing all repairs/clamps. "
            "NEVER clarify questions with a clear schema measure or follow-ups on an existing list (especially follow-ups on prior signals/risk/trades/overload) when the filter or measure is in the schema (biggest/highest overload -> overload op='list' measure='excess' order='desc' limit=1, signals -> excursion_hours, pending reviews -> status='review_required', 2025 -> history, shared setups -> setups, area cost -> work).\n"
            "5. Use action='unsupported' for out-of-scope, write/approval, forecast, or impossible requests, or questions asking for fields, judgments, or confirmations absent from the schema (a linked work request NEVER proves a temporary repair is closed, fixed, completed, cleared, removed, remediated, safe, permanent, or no longer needed — NEVER run Cypher over Repair+Work for such questions; return action='unsupported' or 'clarify').\n"
            "6. Never drop any number, comparator direction (>, >=, <, <=), area code, or entity ID named in the question, and never answer an ambiguous or unmapped subjective qualifier (such as 'urgent', 'priority', 'best', 'worst', or a requested approval/field absent from the table) by silently returning an unfiltered list (use action='clarify' or action='unsupported' instead). "
            "When looking up a work request with an open temporary repair on route='table' (including follow-ups after a repairs/Repair turn), ALWAYS include BOTH the request filter AND where open_repair='yes' so repair status is verified. "
            "Never invent unrequested filters. For stated population sizes ('all N jobs', 'of the N jobs in <area>', 'all N areas'), "
            "set expected_subject_size (and subject_where=[] when filtering a subset of all N records).\n"
            "7. For single-table follow-up questions referring to the prior turn's subset, ranking, or focus, use route='table' with from_prior; NEVER use a 2-read table plan or table switch when joining a DIFFERENT table onto the prior turn's records (e.g. handback -> repairs, history -> work, risk -> activities, signals -> risk: after a signals turn, asking about discovery risk for that equipment MUST use route='cypher' joining (:Signal)-[:ON_EQUIPMENT]-(e:Equipment {tag: $prior_tag})-[:ON_EQUIPMENT]-(:Risk)) — ALWAYS use route='cypher' with $prior_tags / $prior_tag / $prior_area / $prior_activity from prior_params: "
            "ALWAYS use 'same_population' for 'of those'/'of them' narrowing, bare follow-up measures after a ranked/filtered list when has_prior_basis is false (e.g. 'What is the total estimated cost in USD?' after 'top 3 jobs by cost'), or grouping/breaking down those same records by a field (e.g. 'break down their cost by area' -> from_prior='same_population', by='area'), EVEN if a new filter contradicts a prior filter on the same field (so the intersection honestly returns 0, never 'replace_filter'); "
            "when prior has has_prior_basis=true (the previous turn narrowed a ranked set, e.g. 'How many of those are optional?'), "
            "use 'prior_basis' for a bare sibling measure like 'How many direct hours?' or 'What is the total cost?' to measure the base ranked set; "
            "use 'replace_filter' for 'instead' or widening a prior filter (set drop_fields=['area'] when widening 'across all areas' while keeping other prior filters); use 'regroup_leaders' when prior has ranked=true and by is set (e.g. 'which of all 3 areas has the most optional jobs?' after 'top 3 areas by cost'); use 'leading_group' when prior has focus_field or has_activity set (e.g. 'in that area', 'on that equipment', 'for that activity', even across tables) — note leading_group binds the #1 group in prior.order ('desc'=highest, 'asc'=lowest), so if a follow-up asks for the opposite extreme do NOT use leading_group. "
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
            "order": r.order,
            "filtered_fields": [condition(c)[0] for c in r.where],
            "ranked": bool(r._explicit_rank or r._rank_by or r._leading_groups),
            "has_prior_basis": bool(r._within and r.op == "count"),
            "focus_field": focus_field,
            "has_activity": bool(last.activity()),
            "link": r.link,
        }
        for r in last.plan.reads
    ]


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text).strip()
    brace = text.find("{")
    if brace >= 0:
        try:
            _, end = json.JSONDecoder().raw_decode(text, brace)
            return text[brace:end]
        except ValueError:
            pass
    return text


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
            elif etype == "string_pattern_mismatch" and loc in {"order_id", "tag", "activity"}:
                parts.append(f"{loc}: invalid Unit 5A ID format; if no valid ID/tag is in the question (not a follow-up), emit action='unsupported' instead of passing a non-matching {loc}")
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
    if prior_params := sorted(extract_prior_cypher_params(last)):
        request["prior_params"] = prior_params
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
    token_cap = 6144 if effort else 1400
    raw, cached = simple.call_live_ai_chat(
        cfg,
        cache_kind=kind,
        cache_payload=request,
        system_prompt=_d25_system_prompt(),
        user_prompt=prompt,
        max_tokens=token_cap,
        timeout=75.0 if effort else 25.0,
        cache_result=False,
        temperature=0.0,
        reasoning_effort=effort,
        response_mode="json_object",
        cache_system_prompt=True,
    )
    if not raw or len(raw) > 12000:
        raise _EmptyPlannerReply("Planner returned an empty or oversized reply.")
    cleaned = _strip_json_fences(raw)
    envelope = ModelEnvelope.model_validate_json(cleaned)
    return envelope, request, kind, cleaned, cached


def _tool(e, out, key, tag, shift, last):
    previous_tool = last.plan.reads[0].source if last.plan and len(last.plan.reads) == 1 else None
    prev = last.assumptions if previous_tool == key else {}
    if key == "path" and "critical path" in e.q.question.lower() and not network.has_positive_link_cue(e.q.question):
        prev = {}
    elif key in {"delay", "roster", "path"} and (subject := last.activity()):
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
                record_prior_tags(out, selected)
                if read._supports_previous:
                    out.focus = focus
                if read.source == "orders" and len(selected) == 1 and read.op == "list" and not read.by:
                    out.assumptions["order_id"] = selected[0]["id"]
                if read.source == "setups" and len(selected) == 1 and read.op == "list" and not read.by:
                    out.assumptions["setup_id"] = selected[0]["id"]
                if read.source in {"activities", "reviews"} and len(selected) == 1 and selected[0].get("activity"):
                    out.assumptions["activity"] = selected[0]["activity"]
                if read.source == "permits" and selected:
                    for clause in read.where:
                        if match := re.fullmatch(r"activity=(ACT-5A-\d+)", clause, re.I):
                            out.assumptions["activity"] = match[1].upper()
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


_CYPHER_ID_RE = re.compile(
    r"\b(?:WR-5A-\d+|ACT-5A-\d+|PTW-5A-\d+|LOTO-5A-ENV\d+|ENV-510-\d+|PO-REF-A-\d+-\d+|"
    r"TR-510-\d+|ACT-2025-\d+|PSV-\d+|SIMOPS-(?:5A-)?\d+|CR-5A-\d+|RT-ZONE-[A-Z0-9-]+|"
    r"IOW-5A-[A-Z0-9-]+|CL-[A-Z]+-\d{3}-[A-Z]-[A-Z0-9-]+|[A-Z]{1,2}-\d{4}[A-Z]?)\b"
)
_CYPHER_IN_LIST_RE = re.compile(r"\b(?:NOT\s+)?\w+\.\w+\s+IN\s*\[([^\]]+)\]", re.I)


def _split_cypher_list_items(raw_items: str) -> list[str]:
    """Split a Cypher IN [...] body on commas outside single/double quotes."""
    items: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    escaped = False
    for ch in raw_items:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if quote is not None:
            if ch == "\\":
                escaped = True
                buf.append(ch)
            elif ch == quote:
                quote = None
            else:
                buf.append(ch)
            continue
        if ch in {"'", '"'}:
            quote = ch
        elif ch == ",":
            tok = "".join(buf).strip().lower()
            if tok:
                items.append(tok)
            buf = []
        else:
            buf.append(ch)
    tok = "".join(buf).strip().lower()
    if tok:
        items.append(tok)
    return items


def _mask_cypher_strings(cypher: str) -> str:
    """Replace Cypher string literal contents with spaces of equal length, preserving offsets."""
    out: list[str] = []
    quote: str | None = None
    i = 0
    n = len(cypher)
    while i < n:
        ch = cypher[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n:
                out.append("  ")
                i += 2
                continue
            if ch == quote and i + 1 < n and cypher[i + 1] == quote:
                out.append("  ")
                i += 2
                continue
            if ch == quote:
                quote = None
                out.append(ch)
            else:
                out.append(" ")
            i += 1
            continue
        if ch in {"'", '"'}:
            quote = ch
            out.append(ch)
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _enclosing_not_count(masked_prefix: str) -> int:
    """Count NOT operators on parenthesis frames still open at the end of a string-masked prefix."""
    open_frames: list[bool] = []
    for idx, ch in enumerate(masked_prefix):
        if ch == "(":
            before = masked_prefix[:idx].rstrip()
            open_frames.append(bool(re.search(r"\bNOT$", before, re.I)))
        elif ch == ")" and open_frames:
            open_frames.pop()
    return sum(1 for is_not in open_frames if is_not)


def _has_cypher_multi_in(cypher: str) -> bool:
    """Return True when a Cypher query uses an unnegated IN [...] list with at least two distinct values."""
    masked = _mask_cypher_strings(cypher)
    for m in _CYPHER_IN_LIST_RE.finditer(masked):
        if re.match(r"NOT\b", m.group(0).lstrip(), re.I):
            continue
        if _enclosing_not_count(masked[: m.start()]) > 0:
            continue
        raw_items = cypher[m.start(1) : m.end(1)]
        items = set(_split_cypher_list_items(raw_items))
        if len(items) >= 2:
            return True
    return False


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
        _check_cypher_param_refs(validated, extract_prior_cypher_params(last))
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
        label = render_tool_reading(call)
        return _ClarificationChoice(
            route="tool",
            label=label,
            plan_meta=_serialize_tool(call),
            tool_call=call,
            question=q_text,
        )
    raise InvalidRead("Invalid clarification option payload.")


def _record_tool_context(out: Result, call) -> None:
    for ak, attr in (("activity", "activity"), ("scope_option", "option"), ("trade", "trade"), ("order_id", "order_id"), ("shift", "shift")):
        if av := getattr(call.args, attr, None):
            out.assumptions.setdefault(ak, av)
    if not out.focus:
        for fk, fv in (("tag", getattr(call.args, "tag", None)), ("area", getattr(call.args, "area", None)),
                       ("activity", out.assumptions.get("activity")), ("trade", out.assumptions.get("trade"))):
            if fv:
                out.focus = f"{fk}={fv}"
                break


def _run_contextual_cypher(e: Evidence, out: Result, cypher: str, question: str, last: Context) -> tuple[str, dict[str, Any]]:
    """Bind prior-turn values and preserve the same focus for direct and stored reads."""
    cypher_params = extract_prior_cypher_params(last)
    validated, rows, reading = run_cypher(e, cypher, question=question, params=cypher_params or None)
    render_cypher_result(out, validated, rows)
    if rows:
        # Record single-value area/tag/activity/setup focus from returned rows for multi-turn follow-ups.
        vals = [s for r in rows for v in r.values() for s in (v if isinstance(v, list) else [v]) if isinstance(s, str)]
        area_vals = {v for v in vals if re.fullmatch(r"\d{3}-[A-Z]", v)}
        tag_vals = {v for v in vals if re.fullmatch(r"[A-Z]{1,2}-\d{4}[A-Z]?", v)}
        act_vals = {v for v in vals if re.fullmatch(r"ACT-5A-\d+", v)}
        setup_vals = {v for v in vals if v.startswith(("CL-", "ENV-510-"))}
        if len(act_vals) == 1:
            out.assumptions.setdefault("activity", next(iter(act_vals)))
        if len(setup_vals) == 1:
            out.assumptions.setdefault("setup_id", next(iter(setup_vals)))
        if 1 <= len(tag_vals) <= 40:
            out.assumptions["tags"] = sorted(tag_vals)
        if len(tag_vals) == 1:
            out.focus = f"tag={next(iter(tag_vals))}"
        elif len(area_vals) == 1:
            out.focus = f"area={next(iter(area_vals))}"
        elif len(act_vals) == 1:
            out.focus = f"activity={next(iter(act_vals))}"
    emitted = {"route": "cypher", "cypher": validated, **({"params": cypher_params} if cypher_params else {})}
    return reading, emitted


def _execute_clarification_choice(
    e: Evidence, picked: _ClarificationChoice | Plan, last: Context, tag: str | None, shift: int
) -> tuple[Plan | None, Result, str, dict[str, Any] | None]:
    """Execute a stored clarification choice with zero LLM calls."""
    out = Result()
    table_plan = picked if isinstance(picked, Plan) else (picked.plan if picked.route == "table" else None)
    if table_plan is not None:
        out = _run(e, table_plan, last, tag, shift)
        has_data = bool(out.brief.facts or out.tables)
        return table_plan, out, (render_plan_sentence(table_plan, out) if has_data else ""), (_serialize_plan(table_plan) if has_data else None)
    if picked.route == "cypher" and picked.cypher:
        try:
            reading, emitted = _run_contextual_cypher(e, out, picked.cypher, picked.question or e.q.question, last)
        except (EvidenceUnavailable, RuntimeError) as exc:
            out.warn(str(exc) if isinstance(exc, EvidenceUnavailable) else "I could not run that stored option on the current plan.")
            reading, emitted = "", None
        ctx_plan = Plan(reads=[Read(source="cypher")]) if (out.brief.facts or out.tables) else None
        return ctx_plan, out, reading, emitted
    if picked.route == "tool" and picked.tool_call is not None:
        if picked.question and e.q.question != picked.question:
            e.q = e.q.model_copy(update={"question": picked.question})
        try:
            reading = execute_typed_tool(e, out, picked.tool_call, last=last)
            has_data = bool(out.brief.facts or out.tables)
            emitted = _serialize_tool(picked.tool_call) if has_data else None
            ctx_plan = Plan(reads=[Read(source=picked.tool_call.tool_name)]) if has_data else None
            if has_data:
                _record_tool_context(out, picked.tool_call)
        except (EvidenceUnavailable, RuntimeError) as exc:
            out.warn(str(exc) if isinstance(exc, EvidenceUnavailable) else "I could not run that stored option on the current plan.")
            reading, emitted, ctx_plan = "", None, None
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
            sup_toks = [t for t in re.findall(r"\b[A-Za-z]+-[A-Za-z0-9-]*\d[A-Za-z0-9-]*\b", q_model) if not (t.upper().startswith("T-") and t[2:].isdigit())]
            sup_ok = all(t.upper() in {r["tag"].upper() for r in e.equipment} or re.fullmatch(r"PO-REF-A-\d+-\d+", t, re.I) for t in sup_toks) and bool(sup_toks or (tag and SELECTED_TAG.search(q_model.lower())) or (e.q.panel == "pack" and e.q.request_id) or last.assumptions.get("order_id") or last.focus.startswith("tag=") or (extract_prior_cypher_params(last).keys() & {"prior_order_id", "prior_tag"}))
            local_ok = (local and local.reads and not all(r.source == "unsupported" for r in local.reads) and not (any(r.source == "supplier" for r in local.reads) and not sup_ok) and not any(r.op in {"sum", "avg", "min", "max"} and (not r.measure or r.measure in {"shift", "day", "start", "finish", "revision"}) for r in local.reads))
            if local_ok and "emit action='unsupported'" not in (retry_error or ""):
                if attempt < 2 and not cached and not repeated_raw and "emit action='execute'" not in (retry_error or ""):
                    retry_error = ((retry_error + " ") if retry_error else "") + "A valid read-only execute plan exists on the issued Unit 5A schema; emit action='execute' (not unsupported or clarify)."
                    continue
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
                model_result = _run(e, model_plan, last, tag, shift)
                reading = render_plan_sentence(model_plan, model_result) if (model_result.brief.facts or model_result.tables) else ""
                emitted = _serialize_plan(model_plan) if (model_result.brief.facts or model_result.tables) else None
                if not cached and not retry_error:
                    simple.store_validated_ai_cache(cfg, cache_kind=kind, cache_payload=payload, value=raw)
                return model_plan, model_result, ("cached" if cached else "live"), reading, emitted, {}

            if envelope.route == "cypher" and envelope.cypher:
                has_cypher_in = _has_cypher_multi_in(envelope.cypher)
                if refusal := domain_impossibility_guard(q_model, source=None, allow_or_clarify=has_cypher_in):
                    raise HardGuardError(refusal)
                validate_turnaround_cypher(envelope.cypher)
                out = Result()
                try:
                    reading, emitted = _run_contextual_cypher(e, out, envelope.cypher, q_model, last)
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
                    reading = execute_typed_tool(e, out, call, last=last)
                    if not out.brief.limit:
                        out.warn("Planning evidence only.")
                    emitted = _serialize_tool(call) if (out.brief.facts or out.tables) else None
                    ctx_plan = Plan(reads=[Read(source=call.tool_name)]) if (out.brief.facts or out.tables) else None
                    if out.brief.facts or out.tables:
                        _record_tool_context(out, call)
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
            raise HTTPException(409, "That clarification choice expired, was already used, or does not match this selection. Ask again.")
        ctx_plan, out, reading, emitted_plan = None, Result(), "", None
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
        clar_shift: int | None = None
        if out.brief.facts or out.tables:
            sh = out.assumptions.get("shift")
            if isinstance(sh, int) and not isinstance(sh, bool) and 1 <= sh <= 56:
                clar_shift = sh
            elif ctx_plan and len(ctx_plan.reads) == 1 and ctx_plan.subject.source in {"roster", "coverage", "activities", "permits", "reviews", "loading"}:
                pts = [int(c[6:]) for c in ctx_plan.subject.where if c.startswith("shift=") and c[6:].isdigit()]
                clar_shift = pts[0] if len(pts) == 1 and 1 <= pts[0] <= 56 else None
        ctx = Context(ctx_plan, out.focus, out.assumptions, "analysis" if ok else "unknown", shift=clar_shift)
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
            or re.search(
                r"\b(?:omit(?:ted|s)?|omissions?|drop(?:ped|s)?|cut(?:s)?|remov(?:ed?|es)|"
                r"equipment|tags?|work\s+requests?|activit(?:y|ies)|permits?|repairs?|reviews?|"
                r"conflicts?|setups?|signals?|handbacks?|trades?|crews?|critical\s+path|"
                r"upstream|downstream|predecessors?|successors?|shortfalls?|over\s+capacity|"
                r"headroom|2025|history|historical|lessons?|reprice|scope\s+options?|"
                r"wr-5a-\d+|act-5a-\d+|po-ref-a-\d+|510-[a-g]|[a-z]{1,2}-5\d{3})\b",
                q.question.lower(),
            )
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
        q_words = set(re.findall(r"\w+", q.question.lower()))
        live_unresolved_cost = not historical and (
            (past_event(q.question) and bool(q_words & {"did", "was", "were", "had", "spent", "actual"}) and not (q_words & {"which", "list", "show", "count", "jobs", "work", "requests", "activities", "equipment", "orders", "setups"}))
            or prior_price(q.question)
            or (unknown_margin(q.question) and not (q_words & {"trade", "trades", "craft", "crafts", "area", "areas", "job", "jobs", "work", "request", "requests", "setup", "setups", "order", "orders", "history", "2025", "equipment", "tag", "tags", "mandatory", "optional", "risk", "activity", "activities", "repair", "repairs", "variance", "planned", "actual", "direct"}))
            or ("2028" in q_words and bool(q_words & {"did", "actual", "spent", "spend"}) and bool(q_words & {"cost", "spend", "spent"}))
        )
        if out.brief.limit:
            # An unresolved choice of records cannot be delegated.
            choice = "unknown"
        elif not local and missing and not table_request and not (live_model_ready and (query_request or last.plan is not None)):
            out.warn(missing)
        elif not local and (
            live_unresolved_cost
            if live_model_ready
            else simple.unresolved_cost(q.question, after_scope=prior_source in {"compare", "reprice", "omissions"})
        ):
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
                            e, last, local, choice, cfg, tag, shift,
                            local_raised_invalid=local_raised_invalid, model_question=model_question,
                        )
                    except SizeMismatch:
                        plan, out, explanation, reading, emitted_plan, clarification_choices = None, Result(), "refused", "", None, {}
                        hard_refused = True
                        out.warn("That number does not match the selected records. Check the list, year and filters.")
                    except HardGuardError as exc:
                        plan, out, explanation, reading, emitted_plan, clarification_choices = None, Result(), "refused", "", None, {}
                        hard_refused = True
                        out.warn(exc.refusal.message)
                        if exc.refusal.follow:
                            out.follow = list(exc.refusal.follow)
            if pending_disjunction is not None and not clarification_choices:
                # A held disjunction refusal is released ONLY when the planner returns validated
                # clarification options OR executes a multi-value IN [...] union.
                resolved_by_in = False
                if explanation in {"live", "cached"} and emitted_plan:
                    if emitted_plan.get("route") == "table":
                        resolved_by_in = any(
                            condition(c)[1] == "in" and len({p.strip().lower() for p in condition(c)[2].split(",") if p.strip()}) >= 2
                            for r in (emitted_plan.get("reads") or [])
                            for c in (r.get("where") or [])
                        )
                    elif emitted_plan.get("route") == "cypher":
                        resolved_by_in = _has_cypher_multi_in(str(emitted_plan.get("cypher") or ""))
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
