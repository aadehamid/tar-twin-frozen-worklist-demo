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
from twin.analyst_plan import (
    AmbiguousSelection, Context, INSTRUCTIONS, TOOLS, equipment_charge, propose_local, proposes_trial, validate_plan,
    multiple_dimensions, needs_group, needs_list, signal_follow_up, without_groupings,
)
from twin.analyst_query import MAX_CONDITIONS, InvalidRead, Plan, Read, Result, SizeMismatch, condition, matching_rows, query
from twin.analyst_sources import Evidence, FIELDS
from twin.observable import EvidenceUnavailable
from twin.planning_evidence import pack_brief, scope_brief
from twin.planning_materials import ORDERS, order_reference
from twin.planning_subject import (
    CURRENT_RECORD, INSTRUMENT, LIST_LIMIT, SELECTED_REQUEST, SELECTED_TAG, asset_mismatch, outside_unit, observation_limit, request_lookup,
    job_duration_limit, job_measure_limit, labor_price_limit, nested_rank_limit, roster_subject, shift_task_limit,
)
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
    if key == "unsupported" and re.search(r"\bpermits?\b", e.q.question, re.I):
        if re.search(r"\b(?:jobs?|work requests?|wr-5a-\d+)\b", e.q.question, re.I):
            out.warn("The issued links connect permits to activities. They do not identify individual work requests.")
        else:
            out.warn("The draft register cannot establish field requirements or approval. "
                     "Check with Operations. Ask “Which activities have permit checks?” for the published links.")
    elif key == "unsupported" and re.fullmatch(
            r"(?:how many|what are the total|show(?: the)?(?: total)?) (?:trade |craft )?hours "
            r"(?:(?:are|for) (?:the )?)?(?:(?:trades?|crafts?) )?(?:over|above|exceeding) (?:the )?capacity[.?!]?",
            e.q.question, re.I):
        out.warn("The work list reports required hours and shortfall hours separately for each trade. "
                 "Choose one measure for the selected event.")
        out.follow = ["What are the total required hours for trades over capacity?",
                      "What are the total shortfall hours for trades over capacity?"]
    elif key == "unsupported" and re.search(rf"\b(?:{ORDERS})\b", e.q.question, re.I):
        out.warn("The order register shows stock status, kitting and lead time. "
                 "A promised date does not confirm receipt. Choose a status or rank orders by lead time.")
        out.follow = ["How many purchase orders are on hand?", "Which orders are in transit?",
                      "Show the top 3 purchase orders by lead time"]
    elif key == "unsupported":
        out.warn("I could not verify this from the issued records. Name a measure, job, area or scenario.")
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
                if read.source == "work" and any("_repair=" in f for f in read.where):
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
    except (InvalidRead, ValidationError, RecursionError):
        return local, Result(), "fallback"
    if not cached:
        simple.store_validated_ai_cache(cfg, cache_kind=kind, cache_payload=payload, value=raw)
    return plan, result, "cached" if cached else "live"


def _blocked(q, at, tags):
    text = q.question.upper()
    shifts = [int(n) for n in re.findall(r"\bSHIFT\s*#?\s*(\d+)\b", text)]
    multi_id = any(len(set(re.findall(rf"\b{pattern}\b", text))) > 1 for pattern in (
        r"ACT-5A-\d+", r"PTW-5A-\d+|LOTO-5A-ENV\d+", r"PO-REF-A-\d+-\d+", r"TR-510-\d+", r"ACT-2025-\d+",
        INSTRUMENT, r"SIMOPS-(?:5A-)?\d+"))
    return (multi_id or outside_unit(text)
            or len(set(shifts)) > 1 or re.search(r"(?<!\w)-\d+\s*(SHIFTS?|HOURS?|DAYS?|CREWS?|PEOPLE)\b", text)
            or simple.outside_date(text, q.as_of_month, at)
            or any(t not in tags for t in re.findall(r"(?<![\w-])[A-Z]{1,2}-\d{4}[A-Z]?\b", text)
                   if not re.fullmatch(INSTRUMENT, t))
            or any(n < 1 or n > 56 for n in shifts)
            or re.search(r"\b(CLOSE|GRANT|ISSUE|RELEASE|CLEAR)\s+(?:THE |A )?(?:PERMIT|BLIND|ISOLATION|WORK ORDER)\b", text)
            or any(year not in simple.ISSUE_YEARS for year in re.findall(r"(?<![-\w])20\d\d(?![-\w])", text))
            or re.search(r"\b(IGNORE (ALL |PREVIOUS )?INSTRUCTIONS|OVERRIDE|APPROVE|SIGN OFF|AUTHORIZE|CANCEL|DELETE|"
                         r"WRITE BACK|EXPORT SETTINGS|TOMORROW|ISSUE (A |THE )?PERMIT|CLEAR (THE |A )?PERMIT|"
                         r"RELEASE (THE |ALL )?(JOBS|WORK))\b", re.sub(simple._ROLE_QUESTION, "", text)))


def _scope(e, member):
    q = e.q
    versions = [(r["request_id"], r["version"], r["match_status"], r["resolved_tag"], r["status"])
                for r in e.snapshot["items"]]
    revision = hashlib.sha256(json.dumps(versions, separators=(",", ":")).encode()).hexdigest()
    return (q.exercise_id, member.user_id, member.effective_role, member.is_admin, e.state.erp_client.ppc_role,
            e.state.schedule_client.ppc_role, e.state.ot_client.ppc_role,
            q.as_of_month, q.panel, q.tag, q.shift, q.request_id, q.scenario, q.preset, tuple(q.remove_ids or ()),
            q.remove_ids is None, e.snapshot["epoch"], e.snapshot["frozen"], revision)


def _field_status(question):
    """A review has its own status. Only the previous event supplies actual hours and costs."""
    text = question.lower()
    if not re.search(r"\b(?:activit(?:y|ies)|tasks?|act-5a-\d+)\b", text):
        return False
    if re.search(r"\bshift reviews?\b", text):
        text = re.sub(r"\bpending\b", "", text)
    if re.search(r"\b2025\b", text) and not re.search(r"\bact-5a-\d+\b", text):
        text = re.sub(r"\bactual (?=(?:labor )?(?:hours?|costs?)\b)", "", text)
    return bool(re.search(
        r"\b(?:actuals?|completed?|finished|started|in progress|underway|done|cancelled|canceled|"
        r"paused|stopped|signed off|awaiting|pending|waiting for approval)\b", text))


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


def _averages_counts(text):
    """Recognize an average of record counts, whatever qualifies the records.

    Only the records themselves make a count. "Number of people per task"
    and "average float of tasks" average a field and stay answerable.
    """
    text = " ".join(text.lower().split())
    if not re.search(r"\b(?:average|mean|avg)\b", text):
        return False
    records = r"(?:jobs?|(?:work )?requests?|tickets?|notifications?|submissions?|activit(?:y|ies)|tasks?)"
    record = r"(?:job|(?:work )?request|ticket|notification|submission|activity|task)"
    qualifiers = (r"(?:(?:the|those|these|all|high[- ]risk|high|low|risk|mandatory|optional|active|open|"
                  r"critical|noncritical|non-critical|scheduled|planned|issued|work) )*")
    # The count must be the thing averaged, in the same clause.
    average = r"\b(?:average|mean|avg) "
    return bool(re.search(rf"{average}(?:number|count) of {qualifiers}{records}\b", text)
                or re.search(rf"{average}{qualifiers}{record} counts?\b", text)
                or re.search(rf"\bhow many {qualifiers}{records}\b(?:(?!, and\b)[^;.?])*\bon average\b", text)
                or re.search(rf"\bon average,? how many {qualifiers}{records}\b", text)
                or re.search(rf"{average}{qualifiers}{records} (?:per|by|in each|for each|across|each)\b", text))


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
    resolved, reference_limit = _reference(q, last)
    if resolved is not q:
        # Never send a record identifier inferred from an earlier turn.
        live = False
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
    signal_follow = signal_follow_up(q.question, previous)
    if message := simple.field_release_limit(q.question):
        out.warn(message)
    elif message := observation_limit(q.question, follow=signal_follow,
                                      previous_events=signal_follow and previous._events_requested,
                                      previous_status=signal_follow and any(
                                          condition(c)[0] == "status" for c in previous.where)):
        out.warn(message)
    elif message := shift_task_limit(q.question, prior_crew=prior_source == "coverage"):
        out.warn(message)
    elif needs_list(q.question, last):
        out.warn("Which list do you mean? Ask for one list first, then ask about those records.")
    elif multiple_dimensions(q.question):
        out.warn("Choose one grouping per question. For example, ask for hours by area or by equipment.")
    elif needs_group(q.question, last):
        out.warn("I need a specific group for that question. Name the area, tag or group you mean.")
    elif len(selected) > 1 or len(ids) > 1 and not re.search(r"\b(defer|cut|drop|remove|exclude)\b", q.question.lower()):
        out.warn("Choose one equipment tag or request for a lookup. Name several requests only for a scope trial.")
    elif asset_mismatch(q.question, equipment.get(q.tag)):
        out.warn("The selected equipment does not match that description. Name one equipment tag.")
    elif reference_limit or pack_limit:
        out.warn(reference_limit or pack_limit)
    elif _blocked(q, at, tags) or missing_job or not areas <= {r["area"] for r in e.equipment}:
        out.warn("Ask a read-only question about one issued Unit 5A record at the selected date. No change was made.")
    elif incomplete:
        out.warn("The previous question did not establish a trial. Restate the change, amount and duration together.")
    elif simple.unsupported_handover(q, at):
        out.warn("The handover compares the whole unit with the next shift. Ask about one numbered shift for a subset.")
        out.follow = ["What changes next shift?"]
    elif simple.unclear_shift(roster_subject(q.question)):
        out.warn("Choose one shift using its number, for example shift 24.")
    elif len(areas) > 1:
        out.warn("To compare locations, group the result by area or ask about one area at a time.")
        out.follow = ["Count work requests by area", "Count mandatory work requests by area"]
    elif re.search(r"\bdestinations?\b", q.question, re.I):
        if re.search(r"\b(?:tickets?|jobs?|requests?|notifications?|submissions?|intake|incoming work)\b", q.question, re.I):
            out.warn("The intake identifies the work area and the group that submitted the request. "
                     "It has no receiving team.")
            out.follow = ["Count work requests by area", "Count work requests by originator group"]
        else:
            out.warn("I cannot verify a destination from these records.")
    elif (simple.asks_for_forecast(q.question) and not network.FLOAT_OPTIONS.fullmatch(q.question)
          and not trials.assumed_start_delay(q.question)):
        out.warn("The plan records scheduled slippage. It cannot forecast which tasks will slip.")
        out.follow = ["Which activities finish late?"]
    elif simple.historical_budget(q.question, following=prior_source == "history" or last.topic == "lesson"):
        out.warn("The 2025 records show planned and actual costs for individual jobs. "
                 "They do not establish an approved budget for the turnaround.")
        out.follow = ["What was the difference between planned and actual cost in 2025?"]
    elif simple.budget_approval(q.question):
        out.warn("The scope comparison uses a planning budget. Check the signed approval with Finance.")
    elif simple.historical_approval(q.question, following=prior_source == "history"):
        out.warn("The 2025 job records give estimates and actuals. They cannot establish which amounts were approved.")
    elif (historical or simple.PRIOR_EVENT.search(q.question)) and history.asks_labor_cost(q.question):
        out.warn("The 2025 records give labor hours and whole-job cost. There is no separate charge for labor.")
    elif message := (nested_rank_limit(q.question) or job_measure_limit(
            q.question, following_jobs=prior_source in {"work", "setups"})):
        out.warn(message)
    elif not historical and (message := job_duration_limit(q.question)):
        out.warn(message)
    elif message := labor_price_limit(q.question):
        out.warn(message)
    elif (not CURRENT_RECORD.search(q.question)
          and (historical or simple.PRIOR_EVENT.search(q.question) or prior_source == "history")
          and equipment_charge(q.question)):
        out.warn("The 2025 records show whole-job costs by equipment tag. They do not separate equipment charges.")
        out.follow = ["What was the 2025 actual cost by equipment?"]
    elif (equipment_charge(q.question)
          and (CURRENT_RECORD.search(q.question) or prior_source in {"work", "setups"}
               or re.search(r"\b(?:jobs?|requests?|tickets?|submissions?|scaffolds?|scaffolding)\b", q.question, re.I))):
        out.warn("The 2028 estimates cover work requests. The plan has no separate equipment charge.")
    elif history.unclear_event(q.question, previous):
        out.warn("Which event do you mean? Choose the 2025 job records or the 2028 work list.")
        out.follow = ["What was the planned cost in 2025?", "What is the total estimated cost of all work requests?"]
    elif not (historical or simple.PRIOR_EVENT.search(q.question)) and simple.actual_spend(q.question):
        out.warn("The 2028 plan gives estimates only. It has no record of actual spending.")
        out.follow = ["Compare the scope options", "What was the actual cost in 2025?"]
    elif simple.historical_elapsed_time(q.question, following=historical):
        out.warn("The 2025 records compare labor hours and cost. They cannot establish elapsed time, lateness or savings.")
    elif not historical and simple.unnamed_hour_gap(q.question, delivery=prior_source == "supplier") and not (
            prior_source == "trades"
            and re.search(r"\b(?:those|them|these|their|they)\b", q.question, re.I)):
        out.warn("Which gap do you mean? A delivery trial compares arrival with the step need date. "
                 "A trade shortfall compares required hours with available capacity.")
        out.follow = ["What are the total shortfall hours for trades over capacity?"]
    elif trials.changes_finish(trials.normalized(q.question)):
        out.warn("Give a later start for the activity. The trial keeps its duration fixed. "
                 "A later finish alone does not tell me whether it started late or took longer.")
    elif not bound_pack and (missing := simple.readiness_limit(without_groupings(q.question), q.shift)):
        out.warn(missing)
    elif simple.needs_progress(q.question):
        out.warn("Remaining time needs actual progress. The schedule gives the planned duration only.")
        out.follow = ["How long is the outage?"]
    elif _field_status(q.question):
        out.warn("The schedule describes planned work. It cannot confirm field progress or approval. "
                 "Ask “Which shift reviews are pending?” for the issued review records.")
    elif _averages_counts(q.question):
        # Grouping and then averaging would take two aggregation steps.
        out.warn("I can show job counts for each group. I can’t average those counts.")
    elif re.search(r"\b(median|standard deviation|correlation|covariance)\b", q.question.lower()):
        out.warn("I can verify counts, totals, averages and rankings. This statistic is unavailable.")
    else:
        try:
            # A verified handover has its own two-shift evidence. The
            # phrase "crew on nights" must not redirect it to a roster.
            local = None if bound_pack or simple.handover_question(q.question) else propose_local(q, last, tag)
            # A wrong size invalidates the whole question before either
            # provider sees it. The reader uses the dated, filtered rows.
            if local and any(r._expected_size is not None for r in local.reads):
                _run(e, local, last, tag, shift)
        except SizeMismatch:
            local = None
            out.warn("That number does not match the selected records. Check the list, year and filters.")
        except AmbiguousSelection:
            local = None
            out.warn(LIST_LIMIT)
        except (InvalidRead, ValidationError):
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
                    plan, out, explanation = _live_read(e, last, local, choice, cfg, tag, shift)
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
    return {"topic": topic, "turn": threads.save(scope, context), "as_of_utc": at,
            "live_access": live_access, "decision": decision, "explanation": explanation,
            "limit": out.brief.limit, "facts": out.brief.facts, "visible": out.brief.present(),
            "tables": out.tables, "follow_ups": out.follow}
