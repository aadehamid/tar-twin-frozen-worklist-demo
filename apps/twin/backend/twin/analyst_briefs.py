"""Decision prompts, shift briefs and dated evidence gaps. None of these functions record actions."""
from __future__ import annotations

import re

from twin.analyst_query import Read, Result, query
from twin.analyst_sources import Evidence, HISTORY_NOTE, SCHEDULE_NOTE
from twin.analyst_scenarios import OPTIONS, _scope_source, _scope_warning
from twin.observable import EvidenceUnavailable
from twin.planning_evidence import pack_brief, shift_brief


def asset(e: Evidence, out: Result, tag: str):
    """Use only exact, issued equipment keys. One unavailable record does not hide the others."""
    equipment = e.dataset("equipment")
    row = next((r for r in equipment.rows if r["tag"] == tag), None)
    if not row:
        raise EvidenceUnavailable("Choose an equipment tag from the current plant.")
    out.fact(f"{tag} · {row['description']}. Area {row['area']} on {row['sheet']}.",
             equipment.source, sheet=row["sheet"])
    for source in ("activities", "orders", "history", "work"):
        try:
            data = e.dataset(source)
            section = Result()
            rows = query(section, Read(source=source, where=[f"tag={tag}"], limit=30), data)
        except EvidenceUnavailable as exc:
            out.warn(str(exc))
            continue
        if not rows:
            out.warn(f"No confirmed {data.title.lower()} linked to {tag} in this view.")
            continue
        out.tables.extend(section.tables)
        out.fact(section.brief.facts[0]["text"], data.source)
    out.assumptions = {"tag": tag}
    out.follow = [f"Which activities use {tag} and what permits do they need?",
                  f"Show discovery risk for {tag}"]
    out.warn("Only confirmed links. Activity dates are planned. The view does not release work.")


def discovery(e: Evidence, out: Result):
    simulation = e.risk["monte_carlo"]
    source = f"Discovery model · {simulation['trials']:,} runs · seed {simulation['seed']} · TAR-5A-2025"
    rows = [[f"P{p}", f"{simulation[f'p{p}_hours']:,.1f}", f"${simulation[f'p{p}_cost_usd']:,.2f}"]
            for p in (10, 50, 80, 90)]
    out.table("Discovery allowance", ["Percentile", "Hours", "Estimate"], rows, source,
              "Simulated additional work after opening equipment. Each column has its own distribution.")
    requested = re.search(r"\bp(10|50|80|90)\b", e.q.question.lower())
    level = "P" + requested[1] if requested else "P80"
    _, hours, estimate = next(row for row in rows if row[0] == level)
    out.fact(f"The {level} discovery allowance is {hours} hours and {estimate}. "
             f"About {level[1:]}% of simulated outcomes fall at or below each figure separately.", source)
    out.warn("An illustrative allowance. Discovery hours cannot predict the startup date.")
    out.follow = ["Rank equipment by discovery risk", "Which assets have the most excursion hours?"]


def freeze(e: Evidence, out: Result):
    if e.month != "T-0":
        raise EvidenceUnavailable("Historical freeze snapshots are unavailable.")
    base = e.state.sync_engine.baseline_summary(e.q.exercise_id)
    if not base["frozen"]:
        raise EvidenceUnavailable("No baseline is frozen. Growth needs an actual freeze and a later list.")
    # A frozen summary carries totals and IDs. It has no comparable
    # per-record attributes for a filtered before-and-after calculation.
    text = re.sub(r"\bwhat['’]s\b", "what is", e.q.question.lower())
    words = set(re.findall(r"[\w-]+", text))
    neutral = set("""a all are baseline been change changed changes compare count creep current did do does
        event freeze frozen full growth has have hours how ids in is job jobs list many much new of original
        our overall request requests scope see seen since status the to total we were what whole work added
        after from now this any was show please me""".split())
    if words - neutral:
        raise EvidenceUnavailable("The freeze comparison covers the full work list. "
                                  "Check changes for a subset or an approval separately.")
    added = {r["request_id"] for r in e.active} - {r["request_id"] for r in base["items"]}
    hours = sum(r["estimate_hours"] for r in e.active)
    out.fact(f"{base['baseline_item_count']} frozen requests and {len(e.active)} active now. "
             f"{len(added)} new IDs. Direct work changed by {hours - base['baseline_hours']:+,} hours.",
             f"IMPACT Web · {base['freeze_id']} · {e.q.exercise_id}")
    out.warn("A net change includes revisions and removals. Check approvals separately.")


def huddle(e: Evidence, out: Result, shift: int):
    question = e.q.model_copy(update={"shift": shift})
    issue = shift_brief(question, e.schedule, "shift")
    for fact in issue.facts:
        if fact["key"] in issue.required or fact["key"].startswith("overlap_"):
            out.fact(fact["text"], fact["source"])
    loads = {r["shift"]: r["total_headcount"] for r in e.schedule["shift_loading"]}
    rows = []
    for n in range(shift, min(e.schedule["total_shifts"], shift + 2) + 1):
        tasks = [a for a in e.schedule["activities"] if n in a["scheduled_shifts"]]
        conflicts = [c for c in e.schedule["simops_clashes"] if c["overlap_start_shift"] <= n <= c["overlap_end_shift"]]
        rows.append([str(n), str(loads.get(n, "Unknown")), str(len(tasks)), str(len(conflicts))])
    out.table("Shift lookahead", ["Shift", "People", "Activities", "Conflicts"], rows, e.schedule["baseline_id"],
              "People follow assigned shifts. Conflict windows can span unstaffed shifts.")
    out.warn(SCHEDULE_NOTE)
    out.assumptions = {"shift": shift}
    out.follow = [f"List conflicts on shift {shift}", f"Which permits cover shift {shift}?"]


def lessons(e: Evidence, out: Result, tag):
    rows = e.erp["historical_actuals_2025"]
    ref = re.search(r"\bACT-2025-\d+\b", e.q.question.upper())
    choices = [r for r in rows if (not tag or r["equipment_tag"] == tag) and (not ref or r["actual_id"] == ref[0])]
    if len(choices) != 1:
        raise EvidenceUnavailable("Select a single tag with a dated opening or give the prior actual ID.")
    row, = choices
    delta = row["actual_hours"] - row["planned_hours"]
    out.fact(f"{row['equipment_tag']} used {row['actual_hours']:,.0f} labor hours against {row['planned_hours']:,.0f} planned "
             f"({delta:+,.0f} h). Recorded cause · {row['variance_cause'].replace('_', ' ')}.", row["actual_id"])
    order = next((r for r in e.erp["review_records"] if r["kind"] == "work_order"
                  and r["equipment_tag"] == row["equipment_tag"] and r["finding"]["actual_id"] == row["actual_id"]), None)
    if order:
        finding = order["finding"]
        out.fact(f"{finding['step_id']} · {finding['change']}", order["record_id"])
        if not finding.get("comparable_outcome_id"):
            out.warn("No comparable outcome has been issued for the change.")
    out.assumptions = {"tag": row["equipment_tag"], "actual_id": row["actual_id"]}
    out.warn(HISTORY_NOTE)


def decisions(e: Evidence, out: Result):
    """Surface independent meeting decisions. An unavailable dossier must not hide the other reviews."""
    try:
        review = shift_brief(e.q, e.schedule, "shift")
        for row in review.facts:
            if row["key"] in review.required and not row["key"].startswith("hazards_"):
                out.fact(row["text"], row["source"])
        if any(row["key"].startswith("hazards_") for row in review.facts):
            out.warn("Radiography still needs area review.")
    except EvidenceUnavailable as exc:
        out.warn(str(exc))
    try:
        e.has_scope()
        case = e.comparison["cases"][e.q.scenario]
        issue = e.comparison["challenge"]
        if issue:
            out.fact(f"{issue['owner_role']} · Obtain the board disposition for {issue['request_id']} before "
                     f"settling scope. {issue['reason'].rstrip('.')}.", issue["record_id"],
                     document=issue["source_id"], pages=[issue["page"]])
        omitted = case["outside_repairs"]
        if omitted:
            register = e.record("repairs")
            out.fact(f"{register['authority']} · Review jobs missing for {', '.join(omitted)} under "
                     f"“{OPTIONS[e.q.scenario]}”. Verify the closure record before removing the obligation.", register["record_id"])
        gaps = {t: v["excess_hours"] for t, v in case["crafts"].items() if v["excess_hours"]}
        if gaps:
            trade = max(gaps, key=gaps.get)
            out.fact(f"{e.comparison['basis']['owner_role']} · Resolve the largest shortage first. {trade.replace('_', ' ')} "
                     f"needs {gaps[trade]:,} more hours. Verify the roster for all {len(gaps)} over-limit trades.", _scope_source(e))
        _scope_warning(e, out)
    except EvidenceUnavailable as exc:
        out.warn(str(exc))
    try:
        order = e.record("work_order")
        tag = order["equipment_tag"]
        q = e.q.model_copy(update={"tag": tag, "request_id": None})
        pack = pack_brief(q, e.package(tag), e.schedule, "pack", e.erp["historical_actuals_2025"])
        checks = [r for r in pack.facts if r["key"] in pack.required and r["key"].startswith(("method_", "spare_"))]
        if checks:
            out.fact(f"{tag} · " + " ".join(r["text"] for r in checks), " · ".join(r["source"] for r in checks))
        out.warn(pack.limit)
    except EvidenceUnavailable as exc:
        out.warn(str(exc))
    out.warn("Review decisions only. No field clearance.")
    out.follow = ["Compare all scope options", "Give me the shift huddle"]


def omissions(e, out: Result):
    e.has_scope()
    case = e.comparison["cases"][e.q.scenario]
    removed = set(case["removed_ids"])
    repairs = [r for r in e.comparison["repairs"] if not r["closed"] and r["request_id"] in removed]
    mandatory = [r["request_id"] for r in e.active if r["mandatory"] and r["request_id"] in removed]
    out.fact(f"{OPTIONS[e.q.scenario]} removes {len(removed)} requests from the original option. "
             f"{len(mandatory)} are mandatory. {len(repairs)} cover open temporary repairs.", _scope_source(e))
    for r in e.comparison["repairs"]:
        if r["repair_id"] not in case["outside_repairs"]:
            continue
        why = ("The option removes" if r["request_id"] in removed else "The original option already omitted")
        out.fact(f"Review {r['repair_id']} with the board. {why} {r['request_id']}.",
                 r["source_document"], document=r["source_document"], pages=[r["page"]])
    out.warn("These are scope options. A cut cannot close a repair.")
    _scope_warning(e, out)


def history_limit(e, out: Result):
    data = e.dataset("history")
    if not data.rows:
        raise EvidenceUnavailable("No earlier actuals are available to this reader.")
    detail = ("a leading cause of rework" if "rework" in e.q.question.lower() else "recurring failures")
    out.fact(f"The records cover {len(data.rows)} prior jobs. Variance causes alone cannot establish "
             f"{detail} across events.", data.source)
    out.warn(data.limit)
    out.follow = ["Show the top 3 overruns in 2025 by hours"]


def handback(e, out: Result):
    data = e.dataset("handback")
    out.fact("PSSR means pre-startup safety review. This exercise tracks mechanical completion, punch list, "
             "blind removal and management of change evidence. Operations owns startup acceptance.", data.source)
    query(out, Read(source="handback"), data)
