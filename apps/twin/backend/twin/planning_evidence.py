"""Read a dated Unit 5A projection. Only these cited statements may appear in a planning answer."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from pydantic import ConfigDict, Field, field_validator

from twin.observable import EvidenceUnavailable, _parse_aware_utc
from twin.scope_comparison import ComparisonRequest
from twin.planning_subject import OPTIONS, budget_statement, scope_cost_case


class PlanningQuestion(ComparisonRequest):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    exercise_id: str = Field(default="EX-DEMO", pattern=r"^[A-Za-z0-9_.-]{1,80}$")
    view: Literal["plot", "clusters", "pid", "graph"] | None = None
    panel: Literal["scope", "shift", "pack"]
    tag: str | None = Field(default=None, pattern=r"^[A-Z0-9_.-]{1,80}$")
    sheet: str | None = Field(default=None, pattern=r"^510-PID-00[1-5]$")
    envelope: str | None = Field(default=None, pattern=r"^ENV-510-0[1-6]$")
    request_id: str | None = Field(default=None, pattern=r"^WR-[A-Za-z0-9-]{1,60}$")
    scenario: Literal["hold", "refill", "protect", "mandatory"] = "hold"
    shift: int = Field(default=24, ge=1, le=56)
    budget_usd: int | None = Field(default=None, ge=1, le=500_000_000)
    question: str = Field(default="", max_length=400)
    use_live_ai: bool = False
    # Omitted keeps the original, selection-only contract. Empty starts a fresh analysis.
    turn: str | None = Field(default=None, pattern=r"^(?:[0-9a-f]{32})?$")
    choice_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,32}$")
    expected_snapshot: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @field_validator("tag", "sheet", "envelope", mode="before")
    @classmethod
    def _empty_context_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value


@dataclass
class Brief:
    limit: str
    facts: list[dict] = field(default_factory=list)
    required: set[str] = field(default_factory=set)

    def add(self, key: str, text: str, source: str, *, required: bool = False, **refs):
        if required:
            self.required.add(key)
        self.facts.append({"key": key, "text": text, "source": source, **refs})

    def present(self) -> int:
        """Keep every blocker in view, even if the model selected other statements."""
        self.facts.sort(key=lambda row: row["key"] not in self.required)
        return min(len(self.facts), max(3, len(self.required)))


SCOPE_LIMIT = "No verified savings or change in outage length."
SHIFT_LIMIT = "No field clearance. Check the permit with Operations."
PACK_LIMIT = "Planning review only. No work release."


def manager_brief(scope: Brief, shift: Brief, pack: Brief) -> Brief:
    notes = [
        scope.limit.removesuffix(SCOPE_LIMIT),
        shift.limit.removesuffix(SHIFT_LIMIT),
        pack.limit.removesuffix(PACK_LIMIT),
    ]
    notes.append("No verified savings, outage reduction, work release or field clearance.")
    combined = Brief(" ".join(note.strip() for note in notes if note.strip()))
    for section in (scope, shift, pack):
        combined.facts.extend(section.facts)
        combined.required.update(section.required)
    return combined


def _change(value: int, unit: str = "") -> str:
    if value == 0:
        return "unchanged from"
    amount = f"${abs(value):,}" if not unit else f"{abs(value):,} {unit}"
    return f"{amount} {'below' if value < 0 else 'above'}"


def _ref(issue: dict) -> str:
    return f"{issue['record_id']} · rev {issue['revision']}"


def scope_brief(q: PlanningQuestion, data: dict, topic: str, items: list[dict]) -> Brief:
    if not data["cases"]:
        return Brief({
            "historical": "Historical evidence only. The current work list cannot be used at this date.",
            "reconcile_decision": "Reconcile the board decision with IMPACT Web before comparing scope.",
            "awaiting_sync": "Sync IMPACT Web before comparing work requests.",
            "no_active_scope": "No active work remains in this exercise.",
        }.get(data["snapshot_status"], "No estimate basis is available for this role and date."))

    basis, cases = data["basis"], data["cases"]
    selected, original = cases[q.scenario], cases["original"]
    source = f"{_ref(basis)} · {q.exercise_id} · {data['snapshot'][:10]}"
    name = OPTIONS[q.scenario]
    brief = Brief(SCOPE_LIMIT)
    if data["snapshot_status"] == "frozen_preview":
        brief.limit = "The frozen list stays unchanged. " + brief.limit
    if data["inactive_mandatory"]:
        ids = ", ".join(row["request_id"] for row in data["inactive_mandatory"])
        brief.add("mandatory", f"Check the board decision for mandatory work outside the list. Affected requests include {ids}.",
                  f"IMPACT Web · {q.exercise_id}", required=True)
        brief.limit = "Mandatory work is outside the active list. " + brief.limit
    if q.request_id:
        item = next((row for row in items if row["request_id"] == q.request_id), None)
        linked = item and (item["resolved_tag"] or (
            (item.get("proposal") or {}).get("tag") if item["match_status"] == "needs_review" else None
        ))
        if not item:
            return Brief("The selected request is not in the current work list.")
        if q.tag is not None and linked != q.tag:
            return Brief("The selected request does not match this equipment. Check its tag in Review.")
        if not item["active"]:
            brief.limit = "The selected request is outside active scope. " + brief.limit
        elif item["mandatory"]:
            brief.limit = "Keep the mandatory request in every option. " + brief.limit
        status = "included" if q.request_id in selected["included_ids"] else "outside this option"
        duty = "mandatory" if item["mandatory"] else "discretionary"
        brief.add("request", f"{q.request_id} is {duty} and {status}. Its direct estimate is {item['estimate_hours']:,} h.",
                  f"IMPACT Web · {q.request_id} · v{item['version']}")
    challenge = data["challenge"]
    if challenge and (challenge["request_id"] == q.request_id or challenge["request_id"] in selected["removed_ids"]):
        brief.add("board", f"Ask the {challenge['owner_role']} for the board decision on {challenge['request_id']}. "
                  f"{challenge['reason'].rstrip('.')}.", _ref(challenge),
                  document=challenge["source_id"], pages=[challenge["page"]], required=True)
    for r in data["repairs"]:
        repair, request = r["repair_id"], r["request_id"]
        if repair in selected["outside_repairs"]:
            effect = f"This option omits {request}, the job that closes open repair {repair}."
        elif repair in q.question.upper():
            status = "closed" if r["closed"] else "open"
            action = "retains" if request in selected["included_ids"] else "omits"
            effect = f"This option {action} {request}. The register lists repair {repair} as {status}."
        else:
            continue
        brief.add("repair_" + repair, effect, repair, document=r["source_document"], pages=[r["page"]], required=True)

    added = (f" {len(selected['added_ids'])} replacement jobs add {selected['added_direct_hours']:,} direct hours."
             if selected["added_ids"] else "")
    removed = len(selected["removed_ids"])
    option = f"“{name}” ({removed} cut{'s' if removed != 1 else ''})"
    brief.add("workload", f"{option} needs {selected['hours']:,} h, "
              f"{_change(selected['delta_hours'], 'h')} the original {original['hours']:,} h.{added}", source)
    excess = sorted(((c["excess_hours"], k) for k, c in selected["crafts"].items() if c["excess_hours"]), reverse=True)
    if excess:
        gap, trade = excess[0]
        count = "One trade exceeds" if len(excess) == 1 else f"{len(excess)} trades exceed"
        brief.add("capacity", f"{count} capacity. The largest shortfall is {gap:,} {trade.replace('_', ' ')} hours. "
                  f"Check staffing with the {basis['owner_role']}.", source)
    else:
        brief.add("capacity", "The estimate fits the listed craft limits. Verify crew commitments.", source)
    estimate = (budget_statement(q.scenario, data) if scope_cost_case(q.question)
                else f"{option} costs an estimated ${selected['cost_usd']:,}, {_change(selected['delta_usd'])} the original.")
    brief.add("estimate", f"{estimate} Finance needs a signed basis and actual spend.", source)
    brief.add("setups", f"{selected['setup_count']} shared setups remain. Their estimated cost is "
              f"{_change(selected['delta_shared_usd'])} the original.", source)
    board = data["register"]
    if board and board["estimate_usd"] is not None:
        diff = board["estimate_usd"] - board["allocation_usd"]
        target_budget = data["budget_usd"] if data.get("budget_usd") is not None else basis["budget_usd"]
        margin = target_budget - original["cost_usd"]
        brief.add("basis", f"Setup estimates differ by ${abs(diff):,}. The original is ${abs(margin):,} "
                  f"{'under' if margin >= 0 else 'over'} budget. Reconcile the two bases before booking savings.",
                  f"{board['source_id']} · {_ref(board)} · {_ref(basis)}", document=board["source_id"],
                  pages=sorted({r["page"] for r in board["allocations"]}))
    if topic == "setups":
        _shared_user(brief, q, selected, source)
    first = {"scope": "workload", "capacity": "capacity", "value": "estimate", "setups": "setups"}[topic]
    brief.required.add(first)
    if topic == "value" and board and board["estimate_usd"] is not None:
        brief.required.add("basis")
    if topic == "capacity":
        brief.required.add("workload")
    brief.facts.sort(key=lambda row: row["key"] != first)
    return brief


def _shared_user(brief: Brief, q: PlanningQuestion, selected: dict, source: str):
    words = q.question.lower()
    kind = ("scaffold" if "scaffold" in words else "access" if "crane" in words or "rigging" in words
            else "isolation" if "isolation" in words else None)
    groups = [g for g in selected["affected_setups"] if not kind or g["type"] == kind]
    if not groups:
        brief.add("users", "The selected changes have no affected setups of this kind.", source, required=True)
        return
    group = next((g for g in groups if q.request_id in g["removed_ids"]), groups[0])
    users = group["retained_ids"] + group["new_ids"]
    who = f"{len(users)} jobs still use it, including {users[0]}." if users else "No job in this option still uses it."
    brief.add("users", f"{group['name']} · {who}", f"{group['id']} · {source}", required=True)


def _day(utc: datetime | None) -> str:
    return utc.strftime("%b %d").replace(" 0", " ") if utc else "unknown"


def _inspection(brief: Brief, basis: dict, schedule: dict, tag: str):
    links = basis["assignments"]
    if not links:
        brief.add("method", "No dated activity link. Ask the scheduler for the assignment.", _ref(basis["order"]))
        return
    if not schedule["schedule_available"] or schedule["baseline_id"] != links["baseline_id"]:
        brief.add("method", "No matching schedule baseline. Confirm the link before comparing inspection methods.", _ref(links))
        return
    tasks = {a["activity_id"]: a for a in schedule["activities"]}
    for link in links["links"]:
        task, issue = tasks.get(link["activity_id"]), link.get("method_review")
        if not task or tag not in task["equipment_tags"]:
            brief.add("activity_" + link["activity_id"], f"{link['step_id']} has no matching activity for {tag}. "
                      f"Check the link with {links['owner_role']}.", _ref(links))
        elif issue and issue["status"] == "unresolved":
            brief.add("method_" + link["activity_id"], f"{link['step_id']} · {issue['owner_role']} to review. {issue['issue']}",
                      f"{_ref(links)} · {task['activity_id']} · {links['baseline_id']}")


def _materials(brief: Brief, basis: dict):
    supply = basis["materials"]
    required = [r for r in supply["lines"] if r["required"]] if supply else []
    if not required:
        brief.add("spare", "No dated requirement or staging record. Ask Materials for confirmation.", _ref(basis["order"]))
    for row in required:
        pending = row["staged_qty"] < row["quantity"]
        action = f"{supply['owner_role']} to verify staging." if pending else "Check actual availability before issue."
        promise, need = _parse_aware_utc(row.get("promise_at_utc")), _parse_aware_utc(row.get("need_at_utc"))
        if promise and need and promise > need:
            action = "The promise is after the need date. " + action
        brief.add("spare_" + row["item_code"], f"{row['step_id']} · {row['name']}. "
                  f"{row['staged_qty']} of {row['quantity']} staged. "
                  f"Promised {_day(promise)}, needed {_day(need)}. {action}",
                  f"{_ref(supply)} · {row['po_number']} · {row['item_code']}", required=pending)


def pack_brief(q: PlanningQuestion, pack: dict | None, schedule: dict, topic: str, history: list[dict]) -> Brief:
    if not q.tag:
        return Brief("No equipment tag is selected. Select an equipment tag to review its work pack, materials or prior opening.")
    if not pack or not pack["current_revision"]:
        return Brief("No issued work pack is visible for this equipment and date.")
    rev, basis = pack["current_revision"], pack["planning_basis"]
    if not basis:
        brief = Brief("No linked planning order. The revision alone cannot authorize release.")
        for gate in pack["cold_eyes_gates"]:
            brief.add(gate["gate_id"], f"{gate['gate_name']} · {gate['status'].replace('_', ' ')}. "
                      f"Check with {gate['owner_role']}.", rev["revision_id"])
        return brief
    order = basis["order"]
    if basis["request_status"] == "outside_active_scope":
        return Brief("This order is outside active scope. Check the board decision before using the reference pack.")
    if q.request_id and q.request_id not in order["request_ids"]:
        return Brief("Different request selected. Choose the request linked to this equipment order.")

    brief = Brief(PACK_LIMIT)
    confirm_link = basis["request_status"] == "confirmation_required"
    same_revision = rev["revision_id"] == order["revision_id"]
    review_revision = rev["stale"] or not same_revision or not basis["approval_applies_to_current_revision"]
    if review_revision:
        brief.limit = "Reconcile the current revision. The issued order is for reference only. No work release."
    _inspection(brief, basis, schedule, q.tag)
    _materials(brief, basis)
    if topic == "materials" and re.search(r"\bwill\b", q.question, re.I):
        brief.limit = "The issued quantities cannot establish future staging. " + brief.limit
    who = ", ".join(order["request_ids"])
    link = (f"A planner must confirm the link to {who}." if confirm_link
            else f"Confirmed link to {who}.")
    check = (f"The order cites this revision, {rev['revision_id']}." if same_revision
             else f"Compare {rev['revision_id']} with the order for {order['revision_id']}.")
    brief.add("revision", f"{link} {check}", _ref(order), required=confirm_link or review_revision)
    drawing = order["drawing"]
    sheets = {pack["sheet"], *(x["sheet"] for x in rev["redlines"])}
    match = sheets == {drawing["sheet"]}
    detail = ("The sheet numbers match. Verify the drawing revision separately." if match else
              f"Drawing mismatch with {', '.join(sorted(sheets))}. Refer to {order['owner_role']}.")
    brief.add("drawing", f"The order cites {drawing['sheet']} rev {drawing['revision']}. {detail}",
              f"{_ref(order)} · {rev['revision_id']}", sheet=drawing["sheet"] if match else None, required=not match)
    procedure = order["procedure"]
    brief.add("procedure", f"The order specifies {procedure['id']} rev {procedure['revision']}. {procedure['title']}.",
              _ref(order))
    if pack["standards"]:
        brief.add("standards", f"The pack template lists {', '.join(pack['standards'])}. "
                  "Confirm applicability with Engineering.", pack["package_id"])
    finding = order["finding"]
    outcome = (f"Review outcome {finding['comparable_outcome_id']}." if finding["comparable_outcome_id"]
               else "No comparable outcome yet.")
    previous = next((r for r in history if r["actual_id"] == finding["actual_id"] and r["equipment_tag"] == q.tag), None)
    variance = (f"{previous['cycle_id']} took {previous['actual_hours']:,g} h against "
                f"{previous['planned_hours']:,g} h planned. " if previous else "No matching actuals are visible. ")
    brief.add("lesson", f"{variance}{finding['step_id']} changed in {finding['adopted_in']}. {finding['change']} {outcome}",
              f"{finding['actual_id']} · {_ref(order)}")
    focus = {"materials": "spare", "lesson": "lesson", "pack": "method"}[topic]
    if topic == "pack":
        for keyword, match in (("drawing", "drawing|sheet|pid"), ("procedure", "procedure"),
                               ("standards", "standards?|api"), ("revision", "revision|request")):
            if re.search(rf"\b(?:{match})\b", q.question, re.IGNORECASE):
                focus = keyword
                break
    for row in brief.facts:
        if row["key"].startswith(("method", "activity_", focus)):
            brief.required.add(row["key"])
    brief.facts.sort(key=lambda row: not row["key"].startswith(focus))
    return brief


def shift_section(q: PlanningQuestion, schedule: dict) -> Brief:
    """In a manager brief, a gap in the schedule must not hide the other two reviews."""
    try:
        return shift_brief(q, schedule, "shift")
    except EvidenceUnavailable as exc:
        gap = Brief(f"{exc} {SHIFT_LIMIT}")
        gap.add("shift_gap", str(exc), f"{schedule['baseline_id']} · shift {q.shift}", required=True)
        return gap


def shift_brief(q: PlanningQuestion, schedule: dict, topic: str) -> Brief:
    if not schedule["schedule_available"]:
        return Brief("No issued schedule available for this role and date. No field clearance.")
    shift = q.shift
    baseline = schedule["baseline_id"]
    plans = [r for r in schedule["shift_reviews"] if r["baseline_id"] == baseline]
    brief = Brief(SHIFT_LIMIT)
    if topic == "handover":
        if shift >= schedule["total_shifts"]:
            return Brief("This is the final scheduled shift. No later shift or field clearance is available.")
        loads = {r["shift"]: r["total_headcount"] for r in schedule["shift_loading"]}
        if shift not in loads or shift + 1 not in loads:
            raise EvidenceUnavailable("Missing shift load. Review the schedule before comparing headcount.")
        brief.add("handover", f"Planned headcount changes from {loads[shift]} on shift {shift} to "
                  f"{loads[shift + 1]} on shift {shift + 1}. No actual handover is recorded.", baseline, required=True)
        shift += 1
        for plan in plans:
            for row in plan["overlaps"]:
                if row["end_shift"] == q.shift:
                    brief.add("leaves_" + row["activity_id"], f"{row['activity_id']} leaves the listed overlaps after "
                              f"shift {q.shift}. Completion is unconfirmed.", _ref(plan))

    open_plans = [p for p in plans if p["start_shift"] <= shift <= p["end_shift"]]
    if not open_plans:
        brief.add("window", f"Shift {shift} has no listed area review in this baseline. Check the current field status.", baseline, required=True)
        return brief
    tasks = {a["activity_id"]: a for a in schedule["activities"]}
    for r in open_plans:
        sweep = tasks.get(r["activity_id"])
        if not sweep or set(sweep["scheduled_shifts"]) != set(r["active_shifts"]):
            raise EvidenceUnavailable("The crew calendar and the review disagree.")
        crew = f"{sweep['headcount_per_shift']} people" if shift in r["active_shifts"] else "no crew"
        reviewers = " and ".join(r["reviewers"])
        permit = next((p for p in schedule["permits"] if p["permit_id"] == r["permit_id"]), None)
        state = permit["status"].replace("_", " ") if permit else "status unknown"
        brief.add(r["record_id"], f"Shift {shift} has {crew} on the sweep. Review {' / '.join(r['affected_areas'])} "
                  f"for shifts {r['start_shift']} to {r['end_shift']} with the {reviewers}.",
                  f"{_ref(r)} · {r['activity_id']} · {r['permit_id']} · {state}", required=True)
        overlaps = [a["activity_id"] for a in r["overlaps"] if a["start_shift"] <= shift <= a["end_shift"]]
        if any(key not in tasks for key in overlaps):
            raise EvidenceUnavailable("The area review references a missing activity. Check the schedule baseline.")
        if q.tag:
            related = [key for key in overlaps if q.tag in tasks[key]["equipment_tags"]]
            status = f"{', '.join(related)} involves {q.tag}" if related else f"None lists {q.tag}"
        else:
            status = "No equipment tag selected"
        hazards = [key for key in overlaps if "radiography" in tasks[key]["hazard_flags"]]
        if hazards:
            brief.add(f"hazards_{r['record_id']}", f"{', '.join(hazards)} still lists radiography as a hazard. "
                      "A gap in the sweep schedule cannot resolve that review.", baseline, required=True)
        brief.add(f"overlap_{r['record_id']}", f"Shift {shift} has {len(overlaps)} listed overlaps. {status}. "
                  f"Permit {r['permit_id']} · {state}.",
                  f"{baseline} · {_ref(r)}")
    return brief
