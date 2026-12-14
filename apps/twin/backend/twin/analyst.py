"""Short-lived follow-ups and validated, read-only, multi-source planning questions."""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import re
import secrets
from threading import Lock
import time

from fastapi import HTTPException
from pydantic import ValidationError

from twin import analyst_history as history
from twin import analyst_briefs as briefs, analyst_network as network, analyst_scenarios as trials, planning_answers as simple
from twin.analyst_guards import (
    HardGuardError,
    asks_field_status as _field_status,
    averages_counts as _averages_counts,
    is_blocked as _blocked,
    pre_model_guard,
    propose_local_result,
    unsupported_message,
)
from twin.analyst_plan import (
    Context, INSTRUCTIONS, TOOLS, propose_local, proposes_trial, validate_plan,
)
from twin.analyst_query import MAX_CONDITIONS, InvalidRead, Plan, Read, Result, SizeMismatch, condition, matching_rows, query
from twin.analyst_sources import Evidence, FIELDS
from twin.observable import EvidenceUnavailable
from twin.planning_evidence import pack_brief, scope_brief
from twin.planning_materials import order_reference
from twin.planning_subject import SELECTED_REQUEST, SELECTED_TAG, request_lookup
from twin.synthetic_input import require_synthetic_input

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

    def store_clarifications(self, token: str, scope, choices: dict[str, Plan]) -> None:
        """Store validated clarification plans keyed by (token, scope) without touching prior Context."""
        with self._lock:
            now = time.monotonic()
            while self._clarifications and (
                len(self._clarifications) >= 256 or next(iter(self._clarifications.values()))[0] <= now
            ):
                self._clarifications.popitem(last=False)
            self._clarifications[token] = (now + 1200, scope, dict(choices))

    def take_clarification(self, token: str, scope, choice_id: str) -> Plan | None:
        """Consume and return a stored clarification plan for this turn token and exact scope."""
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


def _plan(q, last, local, choice, cfg, tag):
    # Schema and field names only. Do not transmit result rows, prior text, access tokens or identity.
    def candidate(read):
        if read.source in TOOLS:
            return dict(source=read.source)
        description = read.model_dump()
        # The model sees the shape of a filter. Its value may identify a
        # record from an earlier answer or a selection the user never typed.
        description["where"] = [field + (" in " if op == "in" else op) + "?"
                                for field, op, _ in map(condition, read.where)]
        return description

    request = {
        "question": q.question, "view": q.panel, "tables": FIELDS, "tools": TOOLS,
        "intent": "analysis" if local else choice,
        "prior": [{"source": r.source, "op": r.op, "measure": r.measure, "by": r.by}
                  for r in last.plan.reads] if last.plan else last.topic,
        "leading_group": last.focus.partition("=")[0] if "=" in last.focus else "",
        "candidate": {"reads": [candidate(r) for r in local.reads]} if local else None,
    }
    if SELECTED_TAG.search(q.question.lower()):
        request["selected_tag"] = True
    if "this shift" in q.question.lower():
        request["selected_shift"] = q.shift
    prompt = json.dumps(request, ensure_ascii=False)
    require_synthetic_input(q.question)
    kind = "turnaround-reads-v7"
    raw, cached = simple.call_live_ai_chat(
        cfg, cache_kind=kind, cache_payload=request, system_prompt=INSTRUCTIONS, user_prompt=prompt,
        max_tokens=720, timeout=14.0, cache_result=False, plan_schema=_SCHEMA,
    )
    if not raw or len(raw) > 8000:
        raise InvalidRead
    plan = validate_plan(Plan.model_validate_json(raw), q, tag, last, local)
    return plan, request, kind, raw, cached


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


def _live_read(e, last, local, choice, cfg, tag, shift):
    try:
        plan, payload, kind, raw, cached = _plan(e.q, last, local, choice, cfg, tag)
        result = _run(e, plan, last, tag, shift)
    except (SizeMismatch, HardGuardError):
        raise
    except (InvalidRead, ValidationError, RecursionError):
        return local, Result(), "fallback"
    if not cached:
        simple.store_validated_ai_cache(cfg, cache_kind=kind, cache_payload=payload, value=raw)
    return plan, result, "cached" if cached else "live"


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


def _scope(e, member):
    q = e.q
    versions = [(r["request_id"], r["version"], r["match_status"], r["resolved_tag"], r["status"])
                for r in e.snapshot["items"]]
    revision = hashlib.sha256(json.dumps(versions, separators=(",", ":")).encode()).hexdigest()
    return (q.exercise_id, member.user_id, member.effective_role, member.is_admin, e.state.erp_client.ppc_role,
            e.state.schedule_client.ppc_role, e.state.ot_client.ppc_role,
            q.as_of_month, q.panel, q.tag, q.shift, q.request_id, q.scenario, q.preset, tuple(q.remove_ids or ()),
            q.remove_ids is None, e.snapshot["epoch"], e.snapshot["frozen"], revision)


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
        picked = threads.take_clarification(q.turn or "", scope, q.choice_id)
        if picked is None:
            raise HTTPException(
                409,
                "That clarification choice expired, was already used, or does not match this selection. Ask again.",
            )
        if q.expected_snapshot and q.expected_snapshot != e.comparison.get("snapshot"):
            raise HTTPException(409, "The work list changed. Refresh the preview before asking again.")
        out = Result()
        try:
            out = _run(e, picked, last, q.tag, q.shift)
        except SizeMismatch:
            out.warn("That number does not match the selected records. Check the list, year and filters.")
            picked = None
        except InvalidRead:
            out.warn("I could not run that stored option on the current plan.")
            picked = None
        if not out.brief.limit:
            out.warn("Planning evidence only.")
        if e.snapshot["epoch"] != e.state.sync_engine.get_exercise_epoch(q.exercise_id):
            raise HTTPException(409, "The exercise changed. Refresh the plan.")
        emitted_plan = _serialize_plan(picked) if (picked and (out.brief.facts or out.tables)) else None
        ctx = Context(picked, out.focus, out.assumptions, "analysis" if picked else "unknown", shift=q.shift)
        return {
            "topic": "analysis" if picked else "unknown",
            "turn": threads.save(scope, ctx),
            "as_of_utc": at,
            "live_access": live_access,
            "decision": "local",
            "explanation": "clarified",
            "limit": out.brief.limit,
            "facts": out.brief.facts,
            "visible": out.brief.present(),
            "tables": out.tables,
            "follow_ups": out.follow,
            "validated_plan": emitted_plan,
        }
    resolved, reference_limit = _reference(q, last)
    resolved_locally = False
    if resolved is not q:
        # Never send a record identifier inferred from an earlier turn.
        live = False
        resolved_locally = True
        q = resolved
    q, pack_limit, bound_pack = simple.pack_observation(q, last.topic)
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
    topic = "unknown"
    ids = set(re.findall(r"\bWR-5A-\d+\b", q.question.upper()))
    missing_job = ids and not ids <= {r["request_id"] for r in e.snapshot["items"]}
    areas = set(re.findall(r"\b\d{3}-[A-Z]\b", q.question.upper()))
    if refusal := pre_model_guard(
        e=e, q=q, last=last, at=at, tags=tags, equipment=equipment, selected=selected,
        ids=ids, areas=areas, missing_job=missing_job, incomplete=incomplete,
        bound_pack=bound_pack, reference_limit=reference_limit, pack_limit=pack_limit,
        historical=historical, previous=previous, prior_source=prior_source,
    ):
        out.warn(refusal.message)
        if refusal.follow:
            out.follow = list(refusal.follow)
    else:
        local = None
        if not (bound_pack or simple.handover_question(q.question)):
            local_res = propose_local_result(q, last, tag)
            if local_res.refusal and local_res.refusal.code in {"size_mismatch", "ambiguous_selection"}:
                out.warn(local_res.refusal.message)
            elif local_res.plan is not None:
                local = local_res.plan
                # A wrong size invalidates the whole question before either
                # provider sees it. The reader uses the dated, filtered rows.
                if any(r._expected_size is not None for r in local.reads):
                    try:
                        _run(e, local, last, tag, shift)
                    except SizeMismatch:
                        local = None
                        out.warn("That number does not match the selected records. Check the list, year and filters.")
                    except (InvalidRead, ValidationError):
                        local = Plan(reads=[Read(source="unsupported")])
            elif local_res.raised_invalid:
                # Preserve exact pre-D25 behavior until PR 7 enables the model-first live route.
                # When propose_local returns None (not InvalidRead), local stays None so brief
                # routing and model-assisted paths behave identically.
                local = Plan(reads=[Read(source="unsupported")])
        hint, missing = simple.brief_topic(q, bound_pack)
        choice = hint
        direct = q.question in {"Can we free a crew?", "What can Finance count?", "What changes next shift?",
                                "What still needs review?", "Is the spare ready?", "What changed since the last turnaround?",
                                "Brief the turnaround manager"}
        table_request = not direct and re.search(
            r"\b(how many|count|number of|longest|shortest|rank|average|submissions?)\b", q.question.lower())
        # A count of inspection submissions can still use a validated table
        # read. The word inspection alone cannot open an equipment pack.
        if out.brief.limit:
            # An unresolved choice of records cannot be delegated.
            choice = "unknown"
        elif not local and missing and not table_request:
            out.warn(missing)
        elif not local and simple.unresolved_cost(
                q.question, after_scope=prior_source in {"compare", "reprice", "omissions"}):
            choice = "unknown"
            out.warn("Name a scope option for an estimate, or choose the records you want to compare.")
            out.follow = ["Compare the scope options", "What was the actual cost in 2025?"]
        elif (not local or any(r.source == "huddle" for r in local.reads)) and simple.unbound_rotation(q.question):
            choice, local = "unknown", None
            out.warn("Choose one shift by number for a brief. Check whether it is a day or night shift.")
        elif live and cfg.decision_ready:
            # Only offer a table read if it has a candidate, an explicit request
            # or an unknown subject. A named brief already has its reader.
            analytical = not direct and bool(local or table_request or hint == "unknown")
            choice, decision = simple._choose(q, q.question, cfg, analytical=analytical, bound_pack=bound_pack)
        # A broad classification (e.g. "scope") is not evidence for an unfamiliar question.
        # Request an explicit read instead of showing an unrelated panel summary.
        unfamiliar = not direct and hint == "unknown" and choice != "unknown"
        if local or choice == "analysis" or unfamiliar or table_request:
            plan = local
            if live and decision in {"live", "cached"} and simple.chat_ready(cfg):
                live_access = access()
                if live_access == "available":
                    try:
                        plan, out, explanation = _live_read(e, last, local, choice, cfg, tag, shift)
                    except SizeMismatch:
                        plan, out, explanation = None, Result(), "refused"
                        out.warn("That number does not match the selected records. Check the list, year and filters.")
                    except HardGuardError as exc:
                        plan, out, explanation = None, Result(), "refused"
                        out.warn(exc.refusal.message)
                        if exc.refusal.follow:
                            out.follow = list(exc.refusal.follow)
            if plan and explanation in {"local", "fallback"}:
                try:
                    out = _run(e, plan, last, tag, shift)
                except InvalidRead:
                    plan = None
            topic = "analysis" if plan else "unknown"
        elif choice != "unknown" and not simple._outside_selection(q, at, refs - {q.tag, q.request_id}, tags):
            topic = choice
            out.brief = read(topic)
            if not simple._pin_sources(out.brief, refs - {q.tag, q.request_id}):
                topic = "unknown"
                out = Result()
                if q.question.startswith("Check staging for "):
                    out.warn("The selected pack has no visible staging requirement for that order. "
                             "Its supplier promise cannot establish the step need date.")
            elif live and decision != "fallback" and len(out.brief.facts) >= 2 and simple.chat_ready(cfg):
                live_access = access()
                if live_access == "available":
                    explanation = simple._compose(q.question, choice, out.brief, cfg)
    if not out.brief.limit:
        out.warn("I need a clearer question. Name a record or ask for a measure by area, trade or equipment.")
    if e.snapshot["epoch"] != e.state.sync_engine.get_exercise_epoch(q.exercise_id):
        raise HTTPException(409, "The exercise changed. Refresh the plan.")
    # Store only the failed intent, never the rejected wording. A failed
    # trial cannot lend its direction to the next question.
    declined = (not out.assumptions and not out.brief.facts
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
    context = Context(plan, out.focus, out.assumptions, topic, declined_trial=declined, shift=point, shown=shown)
    emitted_plan = _serialize_plan(executed_plan) if (executed_plan and (out.brief.facts or out.tables)) else None
    return {"topic": topic, "turn": threads.save(scope, context), "as_of_utc": at,
            "live_access": live_access, "decision": decision, "explanation": explanation,
            "limit": out.brief.limit, "facts": out.brief.facts, "visible": out.brief.present(),
            "tables": out.tables, "follow_ups": out.follow, "validated_plan": emitted_plan,
            "reference_resolved": resolved_locally}
