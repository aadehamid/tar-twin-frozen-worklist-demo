"""Natural-language Twin Explorer translating plain-English planning questions into safe named queries.

Never executes arbitrary Cypher or mutates state. Selects strictly from a fixed catalog of read-only
parameterized graph and planning intents, returning structured evidence, the exact named Relate
Cypher query, UI highlight directives, and one-click planning follow-up pivots.
"""

from __future__ import annotations

import os
import re
from typing import Any

from twin.clusters import in_scope
from twin.matcher import (
    AiClientConfig,
    call_live_decider,
    evict_decider_cache,
    call_live_ai_chat,
    store_validated_ai_cache,
)
from twin.synthetic_input import require_synthetic_input

ENV_RE = re.compile(r"\b(ENV-510-0[1-6])\b", re.IGNORECASE)
AREA_RE = re.compile(r"\b(510-[A-G])\b", re.IGNORECASE)
WR_RE = re.compile(r"\b(WR-5A-\d{4})\b", re.IGNORECASE)
TAG_RE = re.compile(r"\b((?:PSV|AIC|FL|KT|HV|XV|FV|LV|PV|PT|TT|FT|FI|LT|AT|AI|D|P|R|E|H|A|C|K)-5\d{3}[A-Z]?)\b", re.IGNORECASE)
BUDGET_M_RE = re.compile(r"\$?\s*(\d+(?:\.\d+)?)\s*(?:m|million)\b", re.IGNORECASE)
BUDGET_RAW_RE = re.compile(r"\$\s*(\d{1,3}(?:,\d{3})+|\d{6,9})\b")

AREA_NAME_HINTS: dict[str, str] = {
    "feed": "510-A",
    "reactor structure": "510-B",
    "reactor": "510-B",
    "exchanger bay": "510-C",
    "heater": "510-D",
    "separator": "510-E",
    "air cooler": "510-E",
    "gas compression": "510-F",
    "compressor": "510-F",
    "stripping": "510-G",
    "stripper": "510-G",
}

EXPLORE_INTENTS: list[str] = [
    "envelope_scope",
    "equipment_neighborhood",
    "duplicates",
    "cut_line_what_if",
    "clusters_and_bundling",
    "unmatched_or_findings",
    "area_scope",
    "post_freeze_changes",
    "equipment_search",
]

STARTER_PROMPTS: list[dict[str, str]] = [
    {"label": "Shared isolation on E-5101B", "query": "What shares isolation envelope ENV-510-02 with E-5101B?"},
    {"label": "Duplicates across source groups", "query": "Show all duplicate work requests and overlap hours"},
    {"label": "Test $20M cut line", "query": "What drops below a $20M budget cut line?"},
    {"label": "Wrong-unit and review findings", "query": "Show unmatched work requests and wrong-unit findings"},
    {"label": "C-5101 bundle opportunities", "query": "Where is C-5101 and what scaffold or isolation bundles with it?"},
    {"label": "Area 510-C scope breakdown", "query": "Summarize work requests, hours, and cost in area 510-C"},
]


def _extract_budget_usd(text: str) -> int | None:
    m_m = BUDGET_M_RE.search(text)
    if m_m:
        return int(round(float(m_m.group(1)) * 1_000_000))
    m_raw = BUDGET_RAW_RE.search(text)
    if m_raw:
        return int(m_raw.group(1).replace(",", ""))
    return None


def _classify_intent_deterministic(query: str, *, env_id: str | None, tag: str | None, area: str | None, budget: int | None) -> tuple[str, bool]:
    """Return (intent, confident). If not confident and external AI is allowed, Decider refines intent."""
    q = query.lower()
    if any(k in q for k in ("duplicate", "double", "overlap", "same work")):
        return "duplicates", True
    if budget is not None or any(k in q for k in ("cut line", "cutline", "budget", "defer", "below the line", "drop below")):
        return "cut_line_what_if", True
    if any(k in q for k in ("late scope", "post-freeze", "post freeze", "change request", "scope growth", "after freeze")):
        return "post_freeze_changes", True
    if any(k in q for k in ("unmatched", "review queue", "wrong unit", "wrong-unit", "retired", "finding", "instruction", "ambiguous")):
        return "unmatched_or_findings", True
    if env_id or any(k in q for k in ("envelope", "isolation", "blind", "boundary valve", "isolat")):
        return "envelope_scope", True
    if any(k in q for k in ("scaffold", "cluster", "bundle", "bundling", "crane", "access", "laydown", "shared cost")):
        return "clusters_and_bundling", True
    if tag or WR_RE.search(query):
        return "equipment_neighborhood", True
    if area or "area " in q:
        return "area_scope", True
    if any(k in q for k in ("exchanger", "pump", "compressor", "reactor", "heater", "column", "vessel", "psv", "relief")):
        return "equipment_search", True
    return "equipment_search", False


def _classify_intent_with_decider(query: str, ai_cfg: AiClientConfig) -> str | None:
    if not ai_cfg.decision_ready:
        return None
    payload = {
        "model": ai_cfg.decider_model,
        "state": f"Turnaround planner question about Unit 5A digital twin: {query}",
        "questions": {
            "intent": {
                "type": "choice",
                "instructions": "Select the single best read-only planning query intent for this question.",
                "criteria": {
                    "envelope_scope": "Isolation envelopes, boundary valves, blinding, or equipment sharing an isolation boundary",
                    "equipment_neighborhood": "Details, P&ID, plot location, or work requests on one specific equipment tag or work request",
                    "duplicates": "Duplicate work requests or overlapping scope across source groups",
                    "cut_line_what_if": "Budget cut line, deferring scope, mandatory floor, or cost target scenarios",
                    "clusters_and_bundling": "Shared scaffold, access, crane, laydown, or bundling opportunities",
                    "unmatched_or_findings": "Unmatched requests, review queue, wrong-unit/retired findings, or match rate gaps",
                    "area_scope": "Summary of work, hours, and equipment in a specific plant area (510-A to 510-G)",
                    "post_freeze_changes": "Post-freeze change requests, late scope additions, or scope growth hours",
                    "equipment_search": "Searching or listing equipment by class or type across Unit 5A",
                },
            }
        },
    }
    resp, _model, _lat = call_live_decider(ai_cfg, payload, timeout=10.0)
    if not isinstance(resp, dict):
        return None
    intent = resp["answers"].get("intent")
    choice = intent.get("choice") if isinstance(intent, dict) else None
    if isinstance(choice, str) and choice in EXPLORE_INTENTS:
        return choice
    evict_decider_cache(ai_cfg, payload)
    return None


def run_explore_query(
    *,
    query: str,
    exercise_id: str,
    plant_store: Any,
    sync_engine: Any,
    allow_external_ai: bool = False,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute a safe, read-only natural-language exploration over the plant graph and synced scope."""
    if allow_external_ai:
        require_synthetic_input(query)
    q_clean = (query or "").strip()
    if not q_clean:
        raise ValueError("Explore query cannot be empty")

    # Ensure exercise has synced scope if empty (sync_exercise still enforces exercise allow_external_ai)
    items = sync_engine.list_scope_items(exercise_id)
    if not items:
        sync_engine.sync_exercise(exercise_id, use_ai=True)
        items = sync_engine.list_scope_items(exercise_id)

    envelopes = plant_store.list_envelopes()
    equipment_list = plant_store.list_equipment()
    eq_by_tag = {e["tag"]: e for e in equipment_list}
    env_by_id = {e["id"]: e for e in envelopes}
    clusters = sync_engine.clusters_and_duplicates(exercise_id)

    m_env = ENV_RE.search(q_clean)
    m_area = AREA_RE.search(q_clean)
    m_wr = WR_RE.search(q_clean)
    m_tag = TAG_RE.search(q_clean)
    budget = _extract_budget_usd(q_clean)

    env_id = m_env.group(1).upper() if m_env else None
    area_code = m_area.group(1).upper() if m_area else None
    wr_id = m_wr.group(1).upper() if m_wr else None
    tag = m_tag.group(1).upper() if m_tag else None

    if area_code is None:
        q_low = q_clean.lower()
        for hint, code in AREA_NAME_HINTS.items():
            if hint in q_low and tag is None and env_id is None:
                area_code = code
                break

    if wr_id and tag is None:
        wr_obj = sync_engine.get_scope_item(exercise_id, wr_id)
        if wr_obj and wr_obj.get("resolved_tag"):
            tag = wr_obj["resolved_tag"]

    intent, confident = _classify_intent_deterministic(q_clean, env_id=env_id, tag=tag, area=area_code, budget=budget)
    if meta is not None:
        meta["confident"] = confident
    routed_by = "code"
    if not confident and allow_external_ai:
        ai_intent = _classify_intent_with_decider(q_clean, sync_engine.ai_config)
        if ai_intent:
            intent = ai_intent
            routed_by = "decider"

    active_items = [it for it in items if in_scope(it)]

    if intent == "envelope_scope":
        if env_id is None and tag and tag in eq_by_tag and eq_by_tag[tag]["envelopes"]:
            env_id = eq_by_tag[tag]["envelopes"][0]
        if env_id is None:
            env_id = "ENV-510-02"
        env = env_by_id.get(env_id) or envelopes[0]
        env_id = env["id"]
        eq_tags = env["equipment_tags"]
        matching_wrs = [it for it in active_items if it.get("resolved_tag") in set(eq_tags)]
        total_hrs = sum(it["estimate_hours"] for it in matching_wrs)
        first_sheet = (
            eq_by_tag[tag]["sheet"]
            if tag and tag in eq_by_tag and tag in eq_tags
            else (eq_by_tag[eq_tags[0]]["sheet"] if eq_tags and eq_tags[0] in eq_by_tag else "510-PID-002")
        )
        return {
            "query": q_clean,
            "intent": intent,
            "routed_by": routed_by,
            "headline": (
                f"{env_id} ({env['name']}) isolates {len(eq_tags)} major equipment items behind "
                f"{env['boundary_valve_count']} boundary valves with {len(matching_wrs)} matched active jobs ({total_hrs:,} hrs)."
            ),
            "recommended_action": (
                f"Bundle all {len(matching_wrs)} jobs inside {env_id} under a single blinding and isolation window "
                f"so these {env['boundary_valve_count']} boundary valves are isolated and cleared once instead of per job."
            ),
            "cypher_name": "envelope_scope",
            "cypher_params": {"envelope_id": env_id},
            "cypher_query": (
                f"MATCH (env:IsolationEnvelope {{id: '{env_id}'}})-[:CONTAINS]->(e:Equipment) "
                "OPTIONAL MATCH (env)-[:BOUNDED_BY]->(v:Valve) "
                "OPTIONAL MATCH (s:ScopeItem)-[:RESOLVES_TO]->(e) "
                "RETURN env.id, e.tag, collect(DISTINCT v.tag) AS boundary_valves, count(DISTINCT s) AS jobs"
            ),
            "highlight": {
                "view": "plot",
                "envelope_id": env_id,
                "equipment_tags": eq_tags,
                "boundary_valves": env["boundary_valves"],
                "request_ids": [w["request_id"] for w in matching_wrs],
                "sheet_no": first_sheet,
            },
            "rows": [
                {
                    "kind": "equipment",
                    "id": t,
                    "title": eq_by_tag[t]["description"] if t in eq_by_tag else t,
                    "area": eq_by_tag[t]["area"] if t in eq_by_tag else "",
                    "sheet": eq_by_tag[t]["sheet"] if t in eq_by_tag else "",
                    "jobs": sum(1 for w in matching_wrs if w.get("resolved_tag") == t),
                    "hours": sum(w["estimate_hours"] for w in matching_wrs if w.get("resolved_tag") == t),
                }
                for t in eq_tags
            ],
            "follow_ups": [
                {"label": f"Inspect {first_sheet} P&ID", "view": "pid", "sheet_no": first_sheet, "envelope_id": env_id},
                {"label": f"Open {env_id} in Relate graph", "view": "graph", "envelope_id": env_id},
                {"label": "Check shared scaffold clusters", "query": f"Show shared scaffold clusters touching {eq_tags[0]}"},
            ],
        }

    if intent == "duplicates":
        pairs = clusters["duplicate_pairs"]
        if tag:
            pairs = [p for p in pairs if p["equipment_tag"] == tag]
        elif area_code:
            area_tags = {e["tag"] for e in equipment_list if e["area"] == area_code}
            pairs = [p for p in pairs if p["equipment_tag"] in area_tags]
        tot_hrs = sum(p["overlap_hours"] for p in pairs)
        tot_cost = sum(p["overlap_cost_usd"] for p in pairs)
        req_ids = [rid for p in pairs for rid in p["request_ids"]]
        eq_tags = sorted({p["equipment_tag"] for p in pairs})
        return {
            "query": q_clean,
            "intent": intent,
            "routed_by": routed_by,
            "headline": (
                f"Found {len(pairs)} duplicate scope pairs representing {tot_hrs:,} overlapping hours "
                f"(${tot_cost:,}) across separate source groups."
            ),
            "recommended_action": (
                f"Recommended action: review these {len(pairs)} pairs with the submitting discipline teams and merge or "
                f"screen out duplicate entries in IMPACT Web before DRB freeze to streamline scope and reclaim up to "
                f"{tot_hrs:,} overlapping hours (${tot_cost:,})."
            ),
            "cypher_name": "duplicate_scope_pairs",
            "cypher_params": {"area": area_code or "", "tag": tag or ""},
            "cypher_query": (
                "MATCH (s1:ScopeItem)-[:RESOLVES_TO]->(e:Equipment)<-[:RESOLVES_TO]-(s2:ScopeItem) "
                "WHERE s1.request_id < s2.request_id AND s1.source_group <> s2.source_group "
                "RETURN e.tag, s1.request_id, s2.request_id, s1.source_group, s2.source_group"
            ),
            "highlight": {"view": "clusters", "equipment_tags": eq_tags, "request_ids": req_ids},
            "rows": [
                {
                    "kind": "duplicate",
                    "id": p["id"],
                    "equipment_tag": p["equipment_tag"],
                    "request_ids": p["request_ids"],
                    "source_groups": p["source_groups"],
                    "overlap_hours": p["overlap_hours"],
                    "overlap_cost_usd": p["overlap_cost_usd"],
                    "reason": p["reason"],
                }
                for p in pairs
            ],
            "follow_ups": [
                {"label": "Highlight duplicates on plot plan", "view": "plot", "equipment_tags": eq_tags},
                {"label": "Test $22M cut line", "query": "Evaluate the $22M budget cut line"},
            ],
        }

    if intent == "cut_line_what_if":
        target_budget = budget if budget is not None else 22_000_000
        res = sync_engine.evaluate_cut_line(exercise_id, target_budget)
        below_set = set(res["below_ids"])
        below_items = [it for it in active_items if it["request_id"] in below_set]
        below_items.sort(key=lambda x: (-x["estimate_cost_usd"], x["request_id"]))
        status_phrase = (
            f"Feasible: {res['above_count']} jobs stay above the line (${res['above_cost_usd']:,}) "
            f"and {res['below_count']} discretionary jobs (${res['below_cost_usd']:,}) drop below."
            if res["feasible"]
            else f"Infeasible: mandatory scope alone costs ${res['mandatory_cost_usd']:,}, leaving a ${res['shortfall_usd']:,} shortfall."
        )
        return {
            "query": q_clean,
            "intent": intent,
            "routed_by": routed_by,
            "headline": f"At ${target_budget:,} budget: {status_phrase} Pricing each job separately adds ${res['shared_cost_saved_usd']:,} in repeated setup estimates.",
            "recommended_action": (
                f"Recommended action: protect mandatory scope (${res['mandatory_cost_usd']:,}), review the {res['below_count']} "
                f"discretionary items below the line with DRB, and save this cut-line option for comparison before freeze."
                if res["feasible"]
                else f"Recommended action: mandatory scope exceeds ${target_budget:,} by ${res['shortfall_usd']:,}; challenge mandatory classifications or request a funding adjustment."
            ),
            "cypher_name": "cut_line_budget",
            "cypher_params": {"budget_usd": target_budget},
            "cypher_query": (
                "MATCH (s:ScopeItem)-[:RESOLVES_TO]->(e:Equipment) "
                "RETURN s.request_id, e.tag, s.ript, s.estimate_cost_usd ORDER BY s.ript DESC"
            ),
            "highlight": {
                "view": "clusters",
                "budget_usd": target_budget,
                "request_ids": res["below_ids"][:25],
                "equipment_tags": sorted({it["resolved_tag"] for it in below_items if it.get("resolved_tag")}),
            },
            "rows": [
                {
                    "kind": "work_request",
                    "id": it["request_id"],
                    "title": it["title"],
                    "equipment_tag": it.get("resolved_tag") or it["equipment_text"],
                    "area": it["area"],
                    "ript_score": it["ript_score"],
                    "estimate_hours": it["estimate_hours"],
                    "estimate_cost_usd": it["estimate_cost_usd"],
                    "placement": "below",
                }
                for it in below_items[:20]
            ],
            "follow_ups": [
                {"label": "Compare at $22M target", "query": "Test $22M budget cut line"},
                {"label": "Compare at $20M budget", "query": "What drops below a $20M cut line?"},
                {"label": "Show cut line on plot plan", "view": "plot", "layer": "cut_line"},
            ],
        }

    if intent == "clusters_and_bundling":
        all_cl = clusters["scaffold_clusters"] + clusters["isolation_clusters"] + clusters["access_clusters"]
        q_low = q_clean.lower()
        if "scaffold" in q_low:
            all_cl = clusters["scaffold_clusters"]
        elif "access" in q_low or "crane" in q_low or "laydown" in q_low:
            all_cl = clusters["access_clusters"]
        if tag:
            all_cl = [c for c in all_cl if tag in c["equipment_tags"]]
        elif area_code:
            all_cl = [c for c in all_cl if c.get("area") == area_code or any(eq_by_tag.get(t, {}).get("area") == area_code for t in c["equipment_tags"])]
        tot_shared_hrs = sum(c["shared_hours"] for c in all_cl)
        tot_shared_cost = sum(c["shared_cost_usd"] for c in all_cl)
        eq_tags = sorted({t for c in all_cl for t in c["equipment_tags"]})
        req_ids = sorted({r for c in all_cl for r in c["request_ids"]})
        return {
            "query": q_clean,
            "intent": intent,
            "routed_by": routed_by,
            "headline": (
                f"Found {len(all_cl)} shared clusters covering {len(eq_tags)} equipment tags and {len(req_ids)} jobs "
                f"({tot_shared_hrs:,} shared hours, ${tot_shared_cost:,} counted once)."
            ),
            "recommended_action": (
                f"Recommended action: package these {len(all_cl)} co-located clusters together in DRB scope challenge "
                f"so shared scaffold, isolation, and access setup (${tot_shared_cost:,}) is not double-counted across jobs."
            ),
            "cypher_name": "shared_clusters",
            "cypher_params": {"tag": tag or "", "area": area_code or ""},
            "cypher_query": (
                "MATCH (env:IsolationEnvelope)-[:CONTAINS]->(e:Equipment)<-[:RESOLVES_TO]-(s:ScopeItem) "
                "RETURN env.id, e.tag, count(DISTINCT s) AS bundled_jobs"
            ),
            "highlight": {"view": "clusters", "equipment_tags": eq_tags, "request_ids": req_ids},
            "rows": [
                {
                    "kind": "cluster",
                    "id": c["id"],
                    "type": c["type"],
                    "name": c["name"],
                    "equipment_tags": c["equipment_tags"],
                    "job_count": len(c["request_ids"]),
                    "shared_hours": c["shared_hours"],
                    "shared_cost_usd": c["shared_cost_usd"],
                }
                for c in all_cl
            ],
            "follow_ups": [
                {"label": "Show clusters on plot plan", "view": "plot", "layer": "clusters", "equipment_tags": eq_tags},
                {"label": "Check duplicate pairs", "query": "Show all duplicate work requests"},
            ],
        }

    if intent == "unmatched_or_findings":
        queue = sync_engine.review_queue(exercise_id)
        q_low = q_clean.lower()
        if "wrong" in q_low or "retired" in q_low or "finding" in q_low:
            rows_src = [it for it in items if it["mapping_trace"]["findings"]]
        elif "instruction" in q_low:
            rows_src = [it for it in items if it["mapping_trace"]["instruction_warning"]]
        else:
            rows_src = queue
        summary = sync_engine.matching_summary(exercise_id)
        return {
            "query": q_clean,
            "intent": intent,
            "routed_by": routed_by,
            "headline": (
                f"{len(rows_src)} items match this filter ({summary['accepted_count']}/{summary['total_active']} "
                f"accepted, {round((summary['match_rate'] or 0) * 100, 1)}% match rate vs 95% gate)."
            ),
            "cypher_name": "unmatched_scope",
            "cypher_params": {"exercise_id": exercise_id},
            "cypher_query": (
                f"MATCH (s:ScopeItem {{exercise_id: '{exercise_id}'}}) "
                "WHERE s.match_status <> 'accepted' "
                "RETURN s.request_id, s.title, s.area, s.match_status"
            ),
            "highlight": {"view": "review", "request_ids": [r["request_id"] for r in rows_src]},
            "rows": [
                {
                    "kind": "review_item",
                    "id": r["request_id"],
                    "title": r["title"],
                    "equipment_text": r["equipment_text"],
                    "proposed_tag": (r.get("proposal") or {}).get("tag") or "none",
                    "findings": [f["reason"] for f in r["mapping_trace"]["findings"]],
                    "instruction_warning": r["mapping_trace"]["instruction_warning"],
                }
                for r in rows_src[:25]
            ],
            "follow_ups": [
                {"label": "Open match review queue", "view": "review"},
                {"label": "Open Matching lab comparison", "view": "lab"},
            ],
        }

    if intent == "post_freeze_changes":
        state = sync_engine._get_state(exercise_id)
        crs = state.all_change_requests
        approved_hrs = sum(ev["hours_delta"] for ev in state.change_events.values())
        return {
            "query": q_clean,
            "intent": intent,
            "routed_by": routed_by,
            "headline": (
                f"{len(crs)} post-freeze change requests recorded ({len(state.change_events)} approved, "
                f"net growth {approved_hrs:+,} hrs; baseline has {len(state.baseline_items)} frozen items)."
            ),
            "cypher_name": "post_freeze_growth",
            "cypher_params": {"exercise_id": exercise_id},
            "cypher_query": (
                f"MATCH (s:ScopeItem {{exercise_id: '{exercise_id}'}}) "
                "RETURN count(s) AS active_scope, sum(s.estimate_hours) AS total_hours"
            ),
            "highlight": {"view": "kpis", "request_ids": [c["request_id"] for c in crs if c.get("request_id")]},
            "rows": [
                {
                    "kind": "change_request",
                    "id": c["id"],
                    "request_id": c.get("request_id") or "New scope",
                    "change_type": c["change_type"],
                    "title": c["title"],
                    "hours_delta": c["hours_delta"],
                    "raised_via": c["raised_via"],
                    "status": c["status"],
                }
                for c in crs[:25]
            ],
            "follow_ups": [
                {"label": "Open Baseline and KPIs", "view": "kpis"},
                {"label": "Test $22M cut line", "query": "Test $22M budget cut line"},
            ],
        }

    if intent == "area_scope" and area_code:
        area_eq = [e for e in equipment_list if e["area"] == area_code]
        area_wrs = [it for it in active_items if it["area"] == area_code]
        hrs = sum(it["estimate_hours"] for it in area_wrs)
        cost = sum(it["estimate_cost_usd"] for it in area_wrs)
        accepted = sum(1 for it in area_wrs if it["match_status"] == "accepted")
        return {
            "query": q_clean,
            "intent": intent,
            "routed_by": routed_by,
            "headline": (
                f"Area {area_code} contains {len(area_eq)} major equipment tags and {len(area_wrs)} active work requests "
                f"({hrs:,} hrs, ${cost:,}; {accepted}/{len(area_wrs)} matched)."
            ),
            "cypher_name": "area_equipment",
            "cypher_params": {"area": area_code},
            "cypher_query": (
                f"MATCH (e:Equipment)-[:LOCATED_IN]->(a:Area {{code: '{area_code}'}}) "
                "OPTIONAL MATCH (s:ScopeItem)-[:RESOLVES_TO]->(e) "
                "RETURN e.tag, e.sheet, count(DISTINCT s) AS jobs"
            ),
            "highlight": {
                "view": "plot",
                "area_code": area_code,
                "equipment_tags": [e["tag"] for e in area_eq],
                "request_ids": [w["request_id"] for w in area_wrs],
            },
            "rows": [
                {
                    "kind": "equipment",
                    "id": e["tag"],
                    "title": e["description"],
                    "area": e["area"],
                    "sheet": e["sheet"],
                    "envelopes": e["envelopes"],
                    "jobs": sum(1 for w in area_wrs if w.get("resolved_tag") == e["tag"]),
                }
                for e in area_eq
            ],
            "follow_ups": [
                {"label": f"Check duplicates in {area_code}", "query": f"Show duplicates in {area_code}"},
                {"label": f"Check clusters in {area_code}", "query": f"Show shared clusters in {area_code}"},
            ],
        }

    if intent == "equipment_neighborhood" and (tag or wr_id):
        target_tag = tag or "E-5101B"
        eq = eq_by_tag.get(target_tag)
        wrs = [it for it in active_items if it.get("resolved_tag") == target_tag or it["request_id"] == wr_id]
        if eq is None and wrs and wrs[0].get("resolved_tag") in eq_by_tag:
            target_tag = wrs[0]["resolved_tag"]
            eq = eq_by_tag[target_tag]
        sheet_no = eq["sheet"] if eq else "510-PID-002"
        env_ids = eq["envelopes"] if eq else []
        hrs = sum(w["estimate_hours"] for w in wrs)
        return {
            "query": q_clean,
            "intent": intent,
            "routed_by": routed_by,
            "headline": (
                f"{target_tag} ({eq['description'] if eq else 'Unit 5A asset'}) sits in area {eq['area'] if eq else ''}, "
                f"sheet {sheet_no}, envelope {', '.join(env_ids) or 'none'}, with {len(wrs)} active work requests ({hrs:,} hrs)."
            ),
            "cypher_name": "equipment_context",
            "cypher_params": {"tag": target_tag},
            "cypher_query": (
                f"MATCH (e:Equipment {{tag: '{target_tag}'}}) "
                "OPTIONAL MATCH (env:IsolationEnvelope)-[:CONTAINS]->(e) "
                "OPTIONAL MATCH (s:ScopeItem)-[:RESOLVES_TO]->(e) "
                "RETURN e.tag, e.sheet, collect(DISTINCT env.id) AS envelopes, collect(DISTINCT s.request_id) AS requests"
            ),
            "highlight": {
                "view": "pid",
                "equipment_tags": [target_tag],
                "sheet_no": sheet_no,
                "envelope_id": env_ids[0] if env_ids else None,
                "request_ids": [w["request_id"] for w in wrs],
            },
            "rows": [
                {
                    "kind": "work_request",
                    "id": w["request_id"],
                    "title": w["title"],
                    "source_group": w["source_group"],
                    "ript_score": w["ript_score"],
                    "estimate_hours": w["estimate_hours"],
                    "match_status": w["match_status"],
                }
                for w in wrs
            ],
            "follow_ups": [
                {"label": f"Show {target_tag} in Relate graph", "view": "graph", "equipment_tags": [target_tag]},
                {"label": f"Highlight {target_tag} on plot plan", "view": "plot", "equipment_tags": [target_tag]},
                *(
                    [{"label": f"Everything in {env_ids[0]}", "query": f"What shares {env_ids[0]} with {target_tag}?"}]
                    if env_ids
                    else []
                ),
            ],
        }

    # Default: equipment_search by class/keyword across Unit 5A
    q_low = q_clean.lower()
    class_filter = None
    for kw, cls in (
        ("exchanger", "exchanger"),
        ("pump", "pump"),
        ("compressor", "compressor"),
        ("reactor", "reactor"),
        ("heater", "heater"),
        ("column", "column"),
        ("vessel", "vessel"),
        ("drum", "vessel"),
        ("air cooler", "air_cooler"),
        ("filter", "filter"),
    ):
        if kw in q_low:
            class_filter = cls
            break
    matched_eq = [
        e for e in equipment_list if (class_filter is None or e["equipment_class"] == class_filter)
    ]
    return {
        "query": q_clean,
        "intent": "equipment_search",
        "routed_by": routed_by,
        "headline": f"Found {len(matched_eq)} matching Unit 5A major equipment tags" + (f" ({class_filter})." if class_filter else "."),
        "cypher_name": "equipment_list",
        "cypher_params": {"equipment_class": class_filter or ""},
        "cypher_query": (
            "MATCH (e:Equipment) "
            + (f"WHERE e.equipment_class = '{class_filter}' " if class_filter else "")
            + "RETURN e.tag, e.equipment_class, e.area, e.sheet ORDER BY e.tag"
        ),
        "highlight": {
            "view": "plot",
            "equipment_tags": [e["tag"] for e in matched_eq],
        },
        "rows": [
            {
                "kind": "equipment",
                "id": e["tag"],
                "title": e["description"],
                "area": e["area"],
                "sheet": e["sheet"],
                "envelopes": e["envelopes"],
                "jobs": sum(1 for w in active_items if w.get("resolved_tag") == e["tag"]),
            }
            for e in matched_eq[:20]
        ],
        "follow_ups": [
            {"label": "Check duplicate scope pairs", "query": "Show all duplicate work requests"},
            {"label": "Test $22M budget cut line", "query": "Test $22M budget cut line"},
        ],
    }


# ---------------------------------------------------------------------------
# PR C: Strict read-only Cypher validator, ad-hoc Cypher generation, & graph narrative
# ---------------------------------------------------------------------------

UNIT5A_RELATE_SCHEMA = """Unit 5A Relate WASM graph schema (read-only):
Node labels and key properties:
- Equipment: tag, description, area (510-A..510-G), sheet (510-PID-001..005), equipment_class
  Sub-labels: AirCooler, Column, Exchanger, Filter, FiredHeater, Reactor, RotatingEquipment, PumpingOrCompression, Vessel
- Nozzle: sub_tag, chamber, equipment_tag
- IsolationEnvelope: id (ENV-510-01..06), name, boundary_valve_count, blind_estimate, closed
- Valve: tag, role (block|control|relief), area, sheet, valve_type, set_pressure_barg
  Sub-labels: BlockValve (role='block'), ReliefValve (role='relief'); control valves (role='control') carry Valve only (no sub-label)
- Instrument: tag, instrument_type, area, sheet, unit
- PipingSegment: line_number, fluid_code, area, sheet, size_in, spec
- OffPageConnector: number, sheet, ref_sheet, direction, canonical_key
- Document: id, filename, title, doc_type, category, stage
- ScopeItem: request_id (WR-5A-xxxx), title, area, source_group, driver, ript (int 8..25), mandatory (bool), estimate_hours (int), estimate_cost_usd (int), status, match_status, resolved_tag
  Sub-labels: AirCoolerClean, BundlePull, CapitalTieIn, CatalystChangeout, GeneralCleanup, HeaterDecoke, InstrumentWork, LateScopeAdd, PipingInspection, PsvRecertification, Retube, RotatingOverhaul, TrayInspection, ValveOverhaul, VesselInspection; LateScopeAdd emitted on post-freeze approved add change requests
- PidSheet: number, title
- Area: code, name
- Activity: activity_id, name, area, primary_craft, current_start_shift, current_finish_shift, is_critical
- LogisticsObject: object_id, name, area, hazard_type, active_start_shift, active_end_shift, radius_m
- Permit: permit_id, permit_type, area, start_shift, end_shift, status
- PlotPosition: tag, area, x, y, width_m, depth_m, elevation

Relationships:
- (s:ScopeItem)-[:RESOLVES_TO]->(t:Equipment|Valve|Instrument|PipingSegment) (props: confidence, method, status; Valve covers BlockValve, control valves with role='control', and ReliefValve)
- (env:IsolationEnvelope)-[:CONTAINS]->(e:Equipment)
- (env:IsolationEnvelope)-[:BOUNDED_BY]->(v:Valve)
- (env:IsolationEnvelope)-[:SPANS_SHEET]->(sh:PidSheet)
- (e:Equipment)-[:HAS_NOZZLE]->(nz:Nozzle)
- (e:Equipment)-[:POSITIONED_AT]->(pp:PlotPosition)
- (e:Equipment)-[:SUCTION_VALVE]->(v:BlockValve) (on PumpingOrCompression)
- (e:Equipment)-[:DISCHARGE_VALVE]->(v:BlockValve) (on PumpingOrCompression)
- (e:Equipment|Valve|ReliefValve|Instrument|PipingSegment|OffPageConnector)-[:ON_SHEET]->(sh:PidSheet)
- (opc:OffPageConnector)-[:CONTINUES_ON_SHEET]->(sh:PidSheet)
- (sh1:PidSheet)-[:CONNECTS_TO_SHEET]->(sh2:PidSheet) (props: direction, via_opc)
- (d:Document)-[:DOCUMENTS_ASSET]->(a:Asset) (covers Equipment, Valve, ReliefValve, Instrument, PipingSegment)
- (d:Document)-[:DOCUMENTS_SHEET]->(sh:PidSheet)
- (p:ReliefValve)-[:PROTECTS]->(e:Equipment)
- (i:Instrument)-[:MEASURES]->(e:Equipment)
- (e:Equipment)-[:LOCATED_IN]->(a:Area)
- (act:Activity)-[:SCHEDULED_FOR]->(e:Equipment)
- (p:Permit)-[:PERMITTED_FOR]->(e:Equipment)
- (lo:LogisticsObject)-[:OCCUPIES_ZONE]->(a:Area)
- (a)-[:CONNECTED_TO]->(b)
"""
UNIT200_RELATE_SCHEMA = UNIT5A_RELATE_SCHEMA

_FORBIDDEN_CYPHER_RE = re.compile(
    r"(?<!\.)(?<!AS\s)\b("
    r"CREATE|MERGE|SET|DELETE|DETACH|REMOVE|DROP|ALTER|CALL|LOAD|FOREACH|"
    r"UNWIND|UNION|USING|YIELD|FINISH|SUBQUERY|"
    r"SHOW|USE|GRANT|REVOKE|DENY|START|INDEX|CONSTRAINT|PERIODIC|TRANSACTIONS|"
    r"APOC|PROFILE|EXPLAIN|TERMINATE"
    r")\b",
    re.IGNORECASE,
)
_STRING_LITERAL_RE = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"")
_LIMIT_ANY_RE = re.compile(r"\bLIMIT\s+([^\s,]+)", re.IGNORECASE)
_LIMIT_TAIL_RE = re.compile(r"\bLIMIT\s+(\d+)\s*$", re.IGNORECASE)
_RANGE_CALL_RE = re.compile(r"\brange\s*\(", re.IGNORECASE)


def _strip_cypher_fences(raw: str) -> str:
    txt = (raw or "").strip()
    if txt.startswith("```"):
        lines = txt.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        txt = "\n".join(lines).strip()
    return txt


def validate_readonly_cypher(raw: str) -> str:
    """Strictly validate a single read-only openCypher query for execution inside the browser Relate WASM worker.

    Allows ONLY MATCH / OPTIONAL MATCH / WHERE / WITH / RETURN / ORDER BY / SKIP / LIMIT.
    Refuses every write, DDL, UNWIND, UNION, range(), procedure call, comment-smuggling, or multi-statement query.
    Requires integer literal LIMITs and caps EVERY LIMIT anywhere in the query to <= 100 (defaulting to LIMIT 50 at end).
    """
    cleaned = _strip_cypher_fences(raw)
    if not cleaned:
        raise ValueError("Cypher query cannot be empty.")
    if len(cleaned) > 1200:
        raise ValueError("Cypher query exceeds 1,200 character safety limit.")
    if "//" in cleaned or "/*" in cleaned or "*/" in cleaned:
        raise ValueError("Cypher comments are not allowed in ad-hoc queries.")

    # Remove string literals before structural and keyword checks so e.g. WHERE s.title CONTAINS 'remove' works safely
    skeleton = _STRING_LITERAL_RE.sub(" '' ", cleaned)
    if "`" in skeleton:
        raise ValueError("Backtick-escaped identifiers are not allowed in ad-hoc queries.")
    if ";" in skeleton:
        raise ValueError("Multiple statements or semicolons are not allowed.")

    collapsed = " ".join(skeleton.split())
    if not re.match(r"^(OPTIONAL\s+)?MATCH\b", collapsed, re.IGNORECASE):
        raise ValueError("Read-only ad-hoc queries must start with MATCH or OPTIONAL MATCH.")
    if not re.search(r"\bRETURN\b", collapsed, re.IGNORECASE):
        raise ValueError("Read-only ad-hoc queries must include a RETURN clause.")
    m_forb = _FORBIDDEN_CYPHER_RE.search(skeleton)
    if m_forb:
        raise ValueError(f"Disallowed Cypher keyword: {m_forb.group(1).upper()}.")
    if _RANGE_CALL_RE.search(skeleton):
        raise ValueError("range() generator expressions are not allowed in ad-hoc queries.")
    if re.search(r"\bdb\.", skeleton, re.IGNORECASE):
        raise ValueError("Database procedure calls (db.*) are not allowed.")

    # Validate every LIMIT clause anywhere in the query (must be a plain integer literal)
    for m_lim in _LIMIT_ANY_RE.finditer(skeleton):
        tok = m_lim.group(1)
        if not re.fullmatch(r"\d+", tok):
            raise ValueError(f"Non-literal LIMIT expression is not allowed: {tok!r}.")

    # Cap EVERY LIMIT clause anywhere in the query (outside string literals) to <= 100
    normalized = " ".join(cleaned.splitlines()).strip()

    def _cap_limit_outside_literals(text: str) -> str:
        out_parts: list[str] = []
        last = 0
        for lit in _STRING_LITERAL_RE.finditer(text):
            chunk = text[last : lit.start()]
            chunk = re.sub(
                r"\bLIMIT\s+(\d+)\b",
                lambda m: f"LIMIT {max(1, min(100, int(m.group(1))))}",
                chunk,
                flags=re.IGNORECASE,
            )
            out_parts.append(chunk)
            out_parts.append(lit.group(0))
            last = lit.end()
        tail = re.sub(
            r"\bLIMIT\s+(\d+)\b",
            lambda m: f"LIMIT {max(1, min(100, int(m.group(1))))}",
            text[last:],
            flags=re.IGNORECASE,
        )
        out_parts.append(tail)
        return "".join(out_parts)

    normalized = _cap_limit_outside_literals(normalized)
    if not _LIMIT_TAIL_RE.search(normalized):
        normalized = f"{normalized} LIMIT 50"
    return normalized


_UNSAFE_ENGLISH_RE = re.compile(
    r"(?:^\s*(?:delete|drop|remove|destroy|wipe|truncate|create|merge|insert|alter|modify|update|detach|set)\b"
    r"|\b(?:delete|drop|destroy|wipe|truncate|detach)\s+(?:all|every|the|any|nodes?|edges?|relationships?|equipment|valves?|sheets?|graph|database)\b"
    r"|\b(?:create|merge|insert)\s+(?:a|an|new|\(|node|edge|relationship|fake|equipment)\b"
    r"|\b(?:DETACH\s+DELETE|DROP\s+INDEX|DROP\s+CONSTRAINT|LOAD\s+CSV|CALL\s+db\.)\b)",
    re.IGNORECASE,
)
_LOCAL_LEAD = r"(?:(?:show|list|find|get)(?:\s+all)?|what(?:\s+(?:is|are))?(?:\s+the)?|which)"
_LOCAL_SHEET = r"(?P<sheet>510-PID-00[1-5])"
_LOCAL_ENV = r"(?P<env>ENV-510-0[1-6])"
_LOCAL_AREA = r"(?P<area>510-[A-G])"
_LOCAL_EQ = r"(?P<eq>(?:FL|D|P|R|E|H|A|C|K|KT)-51\d{2}[A-Z]?)"
_LOCAL_VALVE = r"(?P<valve>(?:HV|XV|FV|LV|PV)-5\d{3}[A-Z]?)"
_LOCAL_PSV = r"(?P<psv>PSV-5\d{3}[A-Z]?)"
_LOCAL_INST = r"(?P<inst>(?:AIC|PT|TT|FT|LT|AT|PI|TI|FI|LI|AI)-5\d{3}[A-Z]?)"

_LOCAL_CLASS_MAP: dict[str, tuple[str, str | None]] = {
    "exchanger": ("Exchanger", "exchanger"),
    "exchangers": ("Exchanger", "exchanger"),
    "reactor": ("Reactor", "reactor"),
    "reactors": ("Reactor", "reactor"),
    "column": ("Column", "column"),
    "columns": ("Column", "column"),
    "tower": ("Column", "column"),
    "towers": ("Column", "column"),
    "heater": ("FiredHeater", "heater"),
    "heaters": ("FiredHeater", "heater"),
    "fired heater": ("FiredHeater", "heater"),
    "fired heaters": ("FiredHeater", "heater"),
    "furnace": ("FiredHeater", "heater"),
    "furnaces": ("FiredHeater", "heater"),
    "air cooler": ("AirCooler", "air_cooler"),
    "air coolers": ("AirCooler", "air_cooler"),
    "fin fan": ("AirCooler", "air_cooler"),
    "fin fans": ("AirCooler", "air_cooler"),
    "filter": ("Filter", "filter"),
    "filters": ("Filter", "filter"),
    "vessel": ("Vessel", "vessel"),
    "vessels": ("Vessel", "vessel"),
    "pump": ("RotatingEquipment", "pump"),
    "pumps": ("RotatingEquipment", "pump"),
    "compressor": ("RotatingEquipment", "compressor"),
    "compressors": ("RotatingEquipment", "compressor"),
    "turbine": ("RotatingEquipment", "turbine"),
    "turbines": ("RotatingEquipment", "turbine"),
    "rotating equipment": ("RotatingEquipment", None),
}
_LOCAL_CLASS_ALT = "|".join(sorted((re.escape(k) for k in _LOCAL_CLASS_MAP), key=len, reverse=True))
_LOCAL_CLASS = rf"(?P<cls>{_LOCAL_CLASS_ALT})"

_RIPT_EXACT_PATTERNS: tuple[tuple[re.Pattern[str], str | None], ...] = (
    # Prefix comparators placed before RIPT (e.g. "below RIPT 15", "above RIPT 20")
    (re.compile(r"^(?:greater than or equal to|at least)\s+ript(?:\s+score)?\s+(\d+)$", re.IGNORECASE), ">="),
    (re.compile(r"^(?:less than or equal to|at most)\s+ript(?:\s+score)?\s+(\d+)$", re.IGNORECASE), "<="),
    (re.compile(r"^(?:greater than|higher than|more than|above|over)\s+ript(?:\s+score)?\s+(\d+)$", re.IGNORECASE), ">"),
    (re.compile(r"^(?:less than|lower than|fewer than|below|under)\s+ript(?:\s+score)?\s+(\d+)$", re.IGNORECASE), "<"),
    # Postfix symbolic or word comparators placed after RIPT
    (re.compile(r"^ript(?:\s+score)?\s*(>=|=>|<=|=<|>|<|=)\s*(\d+)$", re.IGNORECASE), None),
    (re.compile(r"^ript(?:\s+score)?\s+(?:is\s+)?(?:greater than or equal to|at least|of at least)\s+(\d+)$", re.IGNORECASE), ">="),
    (re.compile(r"^ript(?:\s+score)?\s+(?:is\s+)?(?:less than or equal to|at most|of at most)\s+(\d+)$", re.IGNORECASE), "<="),
    (re.compile(r"^ript(?:\s+score)?\s+(?:is\s+)?(?:greater than|higher than|more than|above|over)\s+(\d+)$", re.IGNORECASE), ">"),
    (re.compile(r"^ript(?:\s+score)?\s+(?:is\s+)?(?:less than|lower than|fewer than|below|under)\s+(\d+)$", re.IGNORECASE), "<"),
    (re.compile(r"^ript(?:\s+score)?(?:\s+of)?\s+(\d+)\s*(?:\+|or higher|or more|or above|and up|and above|and higher)$", re.IGNORECASE), ">="),
    (re.compile(r"^ript(?:\s+score)?(?:\s+of)?\s+(\d+)\s*(?:or lower|or less|or fewer|or below|and down|and below)$", re.IGNORECASE), "<="),
    (re.compile(r"^ript(?:\s+score)?\s+(?:is|equals?|equal to|of)\s+(\d+)$", re.IGNORECASE), "="),
    (re.compile(r"^ript(?:\s+score)?\s+(\d+)$", re.IGNORECASE), "="),
    (re.compile(r"^high[- ]ript$", re.IGNORECASE), "HIGH"),
)

_RIPT_CLAUSE_CAPTURE = (
    r"(?:"
    r"(?:greater than or equal to|less than or equal to|at least|at most|greater than|higher than|more than|above|over|less than|lower than|fewer than|below|under)\s+ript(?:\s+score)?\s+\d+"
    r"|ript(?:\s+score)?\s*(?:>=|=>|<=|=<|>|<|=)\s*\d+"
    r"|ript(?:\s+score)?\s+(?:is\s+)?(?:greater than or equal to|less than or equal to|at least|of at least|at most|of at most|greater than|higher than|more than|above|over|less than|lower than|fewer than|below|under|is|equals?|equal to|of)\s+\d+"
    r"|ript(?:\s+score)?(?:\s+of)?\s+\d+\s*(?:\+|or higher|or more|or above|and up|and above|and higher|or lower|or less|or fewer|or below|and down|and below)"
    r"|ript(?:\s+score)?\s+\d+"
    r"|high[- ]ript"
    r")"
)

_SCOPE_TARGET = (
    rf"(?:(?:isolation\s+envelope\s+)?{_LOCAL_ENV}"
    rf"|(?:area\s+)?{_LOCAL_AREA}"
    rf"|(?:p&id\s+)?(?:sheet\s+)?{_LOCAL_SHEET}"
    rf"|{_LOCAL_EQ})"
)

_VALVE_ROLE = r"(?:(?P<vrole>boundary|block|isolation|control)\s+)"

_RULE_VALVE_ENV = re.compile(
    rf"^{_LOCAL_LEAD}\s+{_VALVE_ROLE}?valves?(?:\s+(?:on|in|for|of)\s+(?:isolation\s+envelope\s+)?{_LOCAL_ENV})?$",
    re.IGNORECASE,
)
_RULE_VALVE_SHEET = re.compile(
    rf"^{_LOCAL_LEAD}\s+{_VALVE_ROLE}?valves?\s+(?:on|in|for)\s+(?:p&id\s+)?(?:sheet\s+)?{_LOCAL_SHEET}$",
    re.IGNORECASE,
)
_RULE_VALVE_AREA = re.compile(
    rf"^{_LOCAL_LEAD}\s+{_VALVE_ROLE}?valves?\s+(?:in|for)\s+(?:area\s+)?{_LOCAL_AREA}$",
    re.IGNORECASE,
)
_RULE_VALVE_TAG = re.compile(rf"^{_LOCAL_LEAD}\s+(?:valve\s+)?{_LOCAL_VALVE}$", re.IGNORECASE)

_RULE_OPC_CONNECT = re.compile(
    rf"^{_LOCAL_LEAD}\s+(?:p&id\s+)?sheets?\s+(?:that\s+)?connect(?:ing)?\s+to\s+(?:sheet\s+)?{_LOCAL_SHEET}(?:\s+via\s+off[- ]page\s+connectors?)?$",
    re.IGNORECASE,
)
_RULE_OPC_LIST = re.compile(
    rf"^{_LOCAL_LEAD}\s+(?:p&id\s+)?off[- ]page\s+(?:links?|connectors?)(?:\s+(?:for|on|from)\s+(?:sheet\s+)?{_LOCAL_SHEET})?$",
    re.IGNORECASE,
)

_RULE_PSV = re.compile(
    rf"^{_LOCAL_LEAD}\s+(?:psvs?|relief\s+valves?)(?:\s+protecting\s+equipment)?"
    rf"(?:\s+(?:on|in|for)\s+{_SCOPE_TARGET})?$",
    re.IGNORECASE,
)
_RULE_PSV_TAG = re.compile(rf"^{_LOCAL_LEAD}\s+(?:(?:psv|relief\s+valve)\s+)?{_LOCAL_PSV}$", re.IGNORECASE)

_RULE_INST = re.compile(
    rf"^{_LOCAL_LEAD}\s+instruments?(?:\s+measuring(?:\s+equipment)?)?"
    rf"(?:\s+(?:(?:on|in|for)\s+)?{_SCOPE_TARGET})?$",
    re.IGNORECASE,
)
_RULE_INST_TAG = re.compile(rf"^{_LOCAL_LEAD}\s+(?:instrument\s+)?{_LOCAL_INST}$", re.IGNORECASE)

_RULE_DOC = re.compile(
    rf"^{_LOCAL_LEAD}\s+(?:supporting\s+)?documents?"
    rf"(?:\s+(?:referencing|reference|linked\s+to|for|on)\s+(?:(?:p&id\s+)?(?:sheet\s+)?{_LOCAL_SHEET}|{_LOCAL_EQ}|{_LOCAL_VALVE}|{_LOCAL_PSV}|{_LOCAL_INST}))?$",
    re.IGNORECASE,
)

_MAND_PRE = r"(?P<mand_pre>mandatory|discretionary|non[- ]mandatory)"
_MAND_POST = r"(?:that\s+are\s+(?P<mand_post>not\s+mandatory|mandatory|discretionary)|(?P<mand_without>without\s+(?:the\s+)?mandatory(?:\s+flag)?))"

_RULE_SCOPE = re.compile(
    rf"^{_LOCAL_LEAD}\s+(?:{_MAND_PRE}\s+)?(?:work\s+requests?|scope(?:\s+items?)?|jobs?)"
    rf"(?:\s+{_MAND_POST})?"
    rf"(?:\s+(?:with\s+)?(?P<ript1>{_RIPT_CLAUSE_CAPTURE}))?"
    rf"(?:\s+(?:that\s+are\s+(?P<mand_mid>not\s+mandatory|mandatory|discretionary)))?"
    rf"(?:\s+(?:in|inside|on|for)\s+{_SCOPE_TARGET})?"
    rf"(?:\s+(?:with\s+)?(?P<ript2>{_RIPT_CLAUSE_CAPTURE}))?$",
    re.IGNORECASE,
)
_RULE_SCOPE_SAMPLE5 = re.compile(
    rf"^which\s+(?:unit\s+5a\s+)?equipment(?:\s+tags?)?\s+(?:in|inside)\s+(?:isolation\s+envelope\s+)?{_LOCAL_ENV}"
    rf"\s+have\s+(?:{_MAND_PRE}\s+)?(?:work\s+requests?|scope(?:\s+items?)?|jobs?)"
    rf"(?:\s+(?:with\s+)?(?P<ript1>{_RIPT_CLAUSE_CAPTURE}))?$",
    re.IGNORECASE,
)

_RULE_ENV_SPAN = re.compile(
    rf"^{_LOCAL_LEAD}\s+(?:isolation\s+)?envelopes?\s+(?:that\s+)?(?:span|spanning)\s+(?:p&id\s+)?(?:sheet\s+)?{_LOCAL_SHEET}$",
    re.IGNORECASE,
)
_RULE_ENV_CONTAINS = re.compile(
    rf"^{_LOCAL_LEAD}\s+(?:isolation\s+)?envelopes?\s+(?:that\s+)?(?:contain|containing)\s+(?:the\s+)?(?:{_LOCAL_EQ}|{_LOCAL_CLASS})$",
    re.IGNORECASE,
)
_RULE_ENV_ALL = re.compile(
    rf"^{_LOCAL_LEAD}\s+(?:isolation\s+)?envelopes?(?:\s+in\s+unit\s+5a)?$",
    re.IGNORECASE,
)

_RULE_EQ_LIST = re.compile(
    rf"^{_LOCAL_LEAD}\s+(?:unit\s+5a\s+)?(?:equipment(?:\s+tags?)?|{_LOCAL_CLASS})"
    rf"(?:\s+(?:is\s+)?(?:in|inside|on|for)\s+(?:(?:isolation\s+envelope\s+)?{_LOCAL_ENV}|(?:p&id\s+)?(?:sheet\s+)?{_LOCAL_SHEET}|(?:area\s+)?{_LOCAL_AREA}|unit\s+5a))?$",
    re.IGNORECASE,
)
_RULE_EQ_TAG = re.compile(rf"^{_LOCAL_LEAD}\s+(?:equipment\s+)?{_LOCAL_EQ}$", re.IGNORECASE)


def _parse_ript_clause(clause: str | None) -> tuple[str, int] | None:
    """Parse a grammar-matched RIPT clause into (comparator, threshold)."""
    if not clause:
        return None
    text = re.sub(r"\s+", " ", clause.strip())
    for pat, fixed_op in _RIPT_EXACT_PATTERNS:
        m = pat.fullmatch(text)
        if m:
            if fixed_op == "HIGH":
                return ">=", 20
            if fixed_op is None:
                raw_op = m.group(1)
                op = ">=" if raw_op == "=>" else ("<=" if raw_op == "=<" else raw_op)
                return op, int(m.group(2))
            return fixed_op, int(m.group(1))
    return None


def _translate_text_to_cypher_local_detailed(question: str) -> tuple[str | None, str | None, bool]:
    """Deterministically translate supported Unit 5A TAR English questions into read-only openCypher.

    Returns ``(cypher, error, needs_external_ai)``. ``needs_external_ai`` is True only when
    the prompt fails due to a local grammar limitation (not a safety, input, or domain refusal).
    Uses strict full-string anchored grammars so every word in the question is accounted for;
    any mutation request, unsupported qualifier, negation, or compound phrasing fails closed.
    """
    q = (question or "").strip()
    if len(q) < 3:
        return None, "Question must be at least 3 characters.", False
    if _UNSAFE_ENGLISH_RE.search(q):
        return None, "Write or mutation requests are blocked. Text-to-Cypher only runs read-only queries.", False

    norm = re.sub(r"\s+", " ", q).rstrip("?.!").strip()
    cypher: str | None = None

    if m := _RULE_OPC_CONNECT.fullmatch(norm):
        sheet = m.group("sheet").upper()
        cypher = (
            f'MATCH (sh:PidSheet {{number: "{sheet}"}})-[r:CONNECTS_TO_SHEET]->(peer:PidSheet) '
            f"RETURN sh.number AS from_sheet, r.via_opc AS opc, r.direction AS direction, "
            f"peer.number AS to_sheet, peer.title AS peer_title ORDER BY peer.number LIMIT 50"
        )
    elif m := _RULE_OPC_LIST.fullmatch(norm):
        sheet = m.group("sheet").upper() if m.group("sheet") else None
        if sheet:
            cypher = (
                f'MATCH (sh:PidSheet {{number: "{sheet}"}})-[r:CONNECTS_TO_SHEET]->(peer:PidSheet) '
                f"RETURN sh.number AS from_sheet, r.via_opc AS opc, r.direction AS direction, "
                f"peer.number AS to_sheet, peer.title AS peer_title ORDER BY peer.number LIMIT 50"
            )
        else:
            cypher = (
                "MATCH (sh:PidSheet)-[r:CONNECTS_TO_SHEET]->(peer:PidSheet) "
                "RETURN sh.number AS from_sheet, r.via_opc AS opc, r.direction AS direction, "
                "peer.number AS to_sheet ORDER BY sh.number, peer.number LIMIT 50"
            )
    elif m := _RULE_DOC.fullmatch(norm):
        sheet = m.group("sheet").upper() if m.group("sheet") else None
        target_tag = (m.group("eq") or m.group("valve") or m.group("psv") or m.group("inst") or "").upper() or None
        if sheet:
            cypher = (
                f'MATCH (d:Document)-[:DOCUMENTS_SHEET]->(sh:PidSheet {{number: "{sheet}"}}) '
                f"RETURN d.id AS doc_id, d.doc_type AS doc_type, d.title AS title, sh.number AS sheet ORDER BY d.id LIMIT 50"
            )
        elif target_tag:
            cypher = (
                f'MATCH (d:Document)-[:DOCUMENTS_ASSET]->(a {{tag: "{target_tag}"}}) '
                f"RETURN d.id AS doc_id, d.doc_type AS doc_type, d.title AS title, a.tag AS tag ORDER BY d.id LIMIT 50"
            )
        else:
            cypher = (
                "MATCH (d:Document)-[:DOCUMENTS_SHEET]->(sh:PidSheet) "
                "RETURN d.id AS doc_id, d.doc_type AS doc_type, d.title AS title, sh.number AS sheet "
                "ORDER BY d.id, sh.number LIMIT 50"
            )
    elif m := _RULE_PSV_TAG.fullmatch(norm):
        psv = m.group("psv").upper()
        cypher = (
            f'MATCH (p:ReliefValve {{tag: "{psv}"}}) '
            f"OPTIONAL MATCH (p)-[:PROTECTS]->(e:Equipment) "
            f"RETURN p.tag AS psv_tag, e.tag AS tag, p.area AS area, p.sheet AS sheet LIMIT 50"
        )
    elif m := _RULE_PSV.fullmatch(norm):
        env = m.group("env").upper() if m.group("env") else None
        sheet = m.group("sheet").upper() if m.group("sheet") else None
        area = m.group("area").upper() if m.group("area") else None
        eq = m.group("eq").upper() if m.group("eq") else None
        if env:
            cypher = (
                f'MATCH (env:IsolationEnvelope {{id: "{env}"}})-[:CONTAINS]->(e:Equipment)<-[:PROTECTS]-(p:ReliefValve) '
                f"RETURN env.id AS envelope, p.tag AS psv_tag, e.tag AS tag, p.sheet AS sheet ORDER BY p.tag LIMIT 50"
            )
        elif sheet:
            cypher = (
                f'MATCH (p:ReliefValve)-[:PROTECTS]->(e:Equipment)-[:ON_SHEET]->(sh:PidSheet {{number: "{sheet}"}}) '
                f"RETURN p.tag AS psv_tag, e.tag AS tag, e.area AS area, sh.number AS sheet ORDER BY p.tag LIMIT 50"
            )
        elif eq:
            cypher = (
                f'MATCH (p:ReliefValve)-[:PROTECTS]->(e:Equipment {{tag: "{eq}"}}) '
                f"RETURN p.tag AS psv_tag, e.tag AS tag, p.sheet AS sheet ORDER BY p.tag LIMIT 50"
            )
        elif area:
            cypher = (
                f'MATCH (p:ReliefValve)-[:PROTECTS]->(e:Equipment) WHERE e.area = "{area}" '
                f"RETURN p.tag AS psv_tag, e.tag AS tag, e.area AS area, p.sheet AS sheet ORDER BY p.tag LIMIT 50"
            )
        else:
            cypher = (
                "MATCH (p:ReliefValve)-[:PROTECTS]->(e:Equipment) "
                "RETURN p.tag AS psv_tag, e.tag AS tag, e.area AS area, p.sheet AS sheet ORDER BY p.tag LIMIT 50"
            )
    elif m := _RULE_INST_TAG.fullmatch(norm):
        inst = m.group("inst").upper()
        cypher = (
            f'MATCH (i:Instrument {{tag: "{inst}"}}) '
            f"OPTIONAL MATCH (i)-[:MEASURES]->(e:Equipment) "
            f"RETURN i.tag AS instrument_tag, i.instrument_type AS type, e.tag AS tag, i.sheet AS sheet LIMIT 50"
        )
    elif m := _RULE_INST.fullmatch(norm):
        env = m.group("env").upper() if m.group("env") else None
        sheet = m.group("sheet").upper() if m.group("sheet") else None
        area = m.group("area").upper() if m.group("area") else None
        eq = m.group("eq").upper() if m.group("eq") else None
        if env:
            cypher = (
                f'MATCH (env:IsolationEnvelope {{id: "{env}"}})-[:CONTAINS]->(e:Equipment)<-[:MEASURES]-(i:Instrument) '
                f"RETURN env.id AS envelope, i.tag AS instrument_tag, i.instrument_type AS type, e.tag AS tag, i.sheet AS sheet ORDER BY i.tag LIMIT 50"
            )
        elif eq:
            cypher = (
                f'MATCH (i:Instrument)-[:MEASURES]->(e:Equipment {{tag: "{eq}"}}) '
                f"RETURN i.tag AS instrument_tag, i.instrument_type AS type, e.tag AS tag, i.sheet AS sheet ORDER BY i.tag LIMIT 50"
            )
        elif sheet:
            cypher = (
                f'MATCH (i:Instrument)-[:MEASURES]->(e:Equipment)-[:ON_SHEET]->(sh:PidSheet {{number: "{sheet}"}}) '
                f"RETURN i.tag AS instrument_tag, i.instrument_type AS type, e.tag AS tag, sh.number AS sheet ORDER BY i.tag LIMIT 50"
            )
        elif area:
            cypher = (
                f'MATCH (i:Instrument)-[:MEASURES]->(e:Equipment) WHERE e.area = "{area}" '
                f"RETURN i.tag AS instrument_tag, i.instrument_type AS type, e.tag AS tag, i.sheet AS sheet ORDER BY i.tag LIMIT 50"
            )
        else:
            cypher = (
                "MATCH (i:Instrument)-[:MEASURES]->(e:Equipment) "
                "RETURN i.tag AS instrument_tag, i.instrument_type AS type, e.tag AS tag, i.sheet AS sheet ORDER BY i.tag LIMIT 50"
            )
    elif m := _RULE_VALVE_TAG.fullmatch(norm):
        valve = m.group("valve").upper()
        cypher = (
            f'MATCH (v:Valve {{tag: "{valve}"}}) '
            f"OPTIONAL MATCH (env:IsolationEnvelope)-[:BOUNDED_BY]->(v) "
            f"RETURN v.tag AS tag, v.role AS role, v.area AS area, v.sheet AS sheet, env.id AS envelope LIMIT 50"
        )
    elif m := _RULE_VALVE_ENV.fullmatch(norm):
        vrole = (m.group("vrole") or "").lower() or None
        env = m.group("env").upper() if m.group("env") else None
        if env:
            if vrole == "control":
                return None, "Isolation envelopes are bounded by block valves, not control valves.", False
            v_label = "BlockValve" if vrole == "block" else "Valve"
            cypher = (
                f'MATCH (env:IsolationEnvelope {{id: "{env}"}})-[:BOUNDED_BY]->(v:{v_label}) '
                f"RETURN env.id AS envelope, v.tag AS tag, v.role AS role, v.sheet AS sheet ORDER BY v.tag LIMIT 50"
            )
        elif vrole in {"boundary", "isolation"}:
            cypher = (
                "MATCH (env:IsolationEnvelope)-[:BOUNDED_BY]->(v:Valve) "
                "RETURN env.id AS envelope, v.tag AS tag, v.role AS role, v.sheet AS sheet ORDER BY env.id, v.tag LIMIT 50"
            )
        elif vrole == "block":
            cypher = (
                "MATCH (v:BlockValve) "
                "RETURN v.tag AS tag, v.role AS role, v.area AS area, v.sheet AS sheet ORDER BY v.tag LIMIT 50"
            )
        elif vrole == "control":
            cypher = (
                'MATCH (v:Valve) WHERE v.role = "control" '
                "RETURN v.tag AS tag, v.role AS role, v.area AS area, v.sheet AS sheet ORDER BY v.tag LIMIT 50"
            )
        else:
            cypher = (
                "MATCH (v:Valve) "
                "RETURN v.tag AS tag, v.role AS role, v.area AS area, v.sheet AS sheet ORDER BY v.tag LIMIT 50"
            )
    elif m := _RULE_VALVE_SHEET.fullmatch(norm):
        vrole = (m.group("vrole") or "").lower() or None
        sheet = m.group("sheet").upper()
        if vrole in {"boundary", "isolation"}:
            cypher = (
                f'MATCH (env:IsolationEnvelope)-[:BOUNDED_BY]->(v:Valve)-[:ON_SHEET]->(sh:PidSheet {{number: "{sheet}"}}) '
                f"RETURN env.id AS envelope, v.tag AS tag, v.role AS role, sh.number AS sheet ORDER BY v.tag LIMIT 50"
            )
        elif vrole == "block":
            cypher = (
                f'MATCH (v:BlockValve)-[:ON_SHEET]->(sh:PidSheet {{number: "{sheet}"}}) '
                f"RETURN v.tag AS tag, v.role AS role, v.area AS area, sh.number AS sheet ORDER BY v.tag LIMIT 50"
            )
        elif vrole == "control":
            cypher = (
                f'MATCH (v:Valve)-[:ON_SHEET]->(sh:PidSheet {{number: "{sheet}"}}) WHERE v.role = "control" '
                f"RETURN v.tag AS tag, v.role AS role, v.area AS area, sh.number AS sheet ORDER BY v.tag LIMIT 50"
            )
        else:
            cypher = (
                f'MATCH (v:Valve)-[:ON_SHEET]->(sh:PidSheet {{number: "{sheet}"}}) '
                f"RETURN v.tag AS tag, v.role AS role, v.area AS area, sh.number AS sheet ORDER BY v.tag LIMIT 50"
            )
    elif m := _RULE_VALVE_AREA.fullmatch(norm):
        vrole = (m.group("vrole") or "").lower() or None
        area = m.group("area").upper()
        if vrole in {"boundary", "isolation"}:
            cypher = (
                f'MATCH (env:IsolationEnvelope)-[:BOUNDED_BY]->(v:Valve) WHERE v.area = "{area}" '
                f"RETURN env.id AS envelope, v.tag AS tag, v.role AS role, v.area AS area, v.sheet AS sheet ORDER BY v.tag LIMIT 50"
            )
        elif vrole == "block":
            cypher = (
                f'MATCH (v:BlockValve) WHERE v.area = "{area}" '
                f"RETURN v.tag AS tag, v.role AS role, v.area AS area, v.sheet AS sheet ORDER BY v.tag LIMIT 50"
            )
        elif vrole == "control":
            cypher = (
                f'MATCH (v:Valve) WHERE v.area = "{area}" AND v.role = "control" '
                f"RETURN v.tag AS tag, v.role AS role, v.area AS area, v.sheet AS sheet ORDER BY v.tag LIMIT 50"
            )
        else:
            cypher = (
                f'MATCH (v:Valve) WHERE v.area = "{area}" '
                f"RETURN v.tag AS tag, v.role AS role, v.area AS area, v.sheet AS sheet ORDER BY v.tag LIMIT 50"
            )
    elif (m := _RULE_SCOPE_SAMPLE5.fullmatch(norm)) or (m := _RULE_SCOPE.fullmatch(norm)):
        gd = m.groupdict()
        mand_tokens = [v for k in ("mand_pre", "mand_post", "mand_without", "mand_mid") if (v := gd.get(k))]
        if len(mand_tokens) > 1:
            return None, "Local Text-to-Cypher supports at most one mandatory/discretionary qualifier per query.", True
        ript_tokens = [v for k in ("ript1", "ript2") if (v := gd.get(k))]
        if len(ript_tokens) > 1:
            return None, "Compound RIPT ranges require an external AI chat endpoint.", True

        preds: list[str] = []
        if mand_tokens:
            mt = mand_tokens[0].lower()
            if "mandatory" in mt and not any(neg in mt for neg in ("not", "non", "without")):
                preds.append("s.mandatory = true")
            else:
                preds.append("s.mandatory = false")
        if ript_tokens:
            parsed_ript = _parse_ript_clause(ript_tokens[0])
            if parsed_ript is None:
                return None, "Could not parse the RIPT filter locally. Use a phrasing such as 'RIPT >= 20'.", True
            op, val = parsed_ript
            preds.append(f"s.ript {op} {val}")

        env = gd["env"].upper() if gd.get("env") else None
        area = gd["area"].upper() if gd.get("area") else None
        sheet = gd["sheet"].upper() if gd.get("sheet") else None
        eq = gd["eq"].upper() if gd.get("eq") else None
        if area:
            preds.insert(0, f'e.area = "{area}"')
        where_clause = f" WHERE {' AND '.join(preds)}" if preds else ""

        if env:
            cypher = (
                f'MATCH (env:IsolationEnvelope {{id: "{env}"}})-[:CONTAINS]->(e:Equipment)<-[:RESOLVES_TO]-(s:ScopeItem)'
                f"{where_clause} "
                f"RETURN env.id AS envelope, e.tag AS tag, s.request_id AS request_id, s.title AS title, "
                f"s.mandatory AS mandatory, s.ript AS ript, s.estimate_cost_usd AS cost_usd ORDER BY s.ript DESC LIMIT 50"
            )
        elif eq:
            cypher = (
                f'MATCH (s:ScopeItem)-[:RESOLVES_TO]->(e:Equipment {{tag: "{eq}"}})'
                f"{where_clause} "
                f"RETURN s.request_id AS request_id, e.tag AS tag, s.title AS title, s.mandatory AS mandatory, "
                f"s.ript AS ript, s.estimate_hours AS hours, s.estimate_cost_usd AS cost_usd ORDER BY s.ript DESC LIMIT 50"
            )
        elif area:
            cypher = (
                f"MATCH (s:ScopeItem)-[:RESOLVES_TO]->(e:Equipment){where_clause} "
                f"RETURN s.request_id AS request_id, e.tag AS tag, e.area AS area, s.title AS title, "
                f"s.mandatory AS mandatory, s.ript AS ript, s.estimate_cost_usd AS cost_usd ORDER BY s.ript DESC LIMIT 50"
            )
        elif sheet:
            cypher = (
                f'MATCH (s:ScopeItem)-[:RESOLVES_TO]->(e:Equipment)-[:ON_SHEET]->(sh:PidSheet {{number: "{sheet}"}})'
                f"{where_clause} "
                f"RETURN s.request_id AS request_id, e.tag AS tag, sh.number AS sheet, s.title AS title, "
                f"s.mandatory AS mandatory, s.ript AS ript ORDER BY s.ript DESC LIMIT 50"
            )
        else:
            cypher = (
                f"MATCH (s:ScopeItem)-[:RESOLVES_TO]->(e:Equipment){where_clause} "
                f"RETURN s.request_id AS request_id, e.tag AS tag, s.title AS title, s.mandatory AS mandatory, "
                f"s.ript AS ript, s.estimate_cost_usd AS cost_usd ORDER BY s.ript DESC LIMIT 50"
            )
    elif m := _RULE_ENV_SPAN.fullmatch(norm):
        sheet = m.group("sheet").upper()
        cypher = (
            f'MATCH (env:IsolationEnvelope)-[:SPANS_SHEET]->(sh:PidSheet {{number: "{sheet}"}}) '
            f"RETURN env.id AS envelope, env.name AS name, sh.number AS sheet ORDER BY env.id LIMIT 50"
        )
    elif m := _RULE_ENV_CONTAINS.fullmatch(norm):
        eq = m.group("eq").upper() if m.group("eq") else None
        cls_raw = m.group("cls").lower() if m.group("cls") else None
        if eq:
            cypher = (
                f'MATCH (env:IsolationEnvelope)-[:CONTAINS]->(e:Equipment {{tag: "{eq}"}}) '
                f"RETURN env.id AS envelope, env.name AS name, e.tag AS tag, e.sheet AS sheet ORDER BY env.id LIMIT 50"
            )
        elif cls_raw:
            cls_label, eq_class = _LOCAL_CLASS_MAP[cls_raw]
            cls_where = f' WHERE e.equipment_class = "{eq_class}"' if eq_class else ""
            cypher = (
                f"MATCH (env:IsolationEnvelope)-[:CONTAINS]->(e:{cls_label}){cls_where} "
                f"RETURN env.id AS envelope, env.name AS name, e.tag AS tag, e.sheet AS sheet ORDER BY env.id, e.tag LIMIT 50"
            )
    elif _RULE_ENV_ALL.fullmatch(norm):
        cypher = (
            "MATCH (env:IsolationEnvelope)-[:SPANS_SHEET]->(sh:PidSheet) "
            "RETURN env.id AS envelope, env.name AS name, sh.number AS sheet ORDER BY env.id, sh.number LIMIT 50"
        )
    elif m := _RULE_EQ_TAG.fullmatch(norm):
        eq = m.group("eq").upper()
        cypher = (
            f'MATCH (e:Equipment {{tag: "{eq}"}})-[:ON_SHEET]->(sh:PidSheet) '
            f"OPTIONAL MATCH (env:IsolationEnvelope)-[:CONTAINS]->(e) "
            f"RETURN e.tag AS tag, e.description AS description, e.area AS area, sh.number AS sheet, env.id AS envelope LIMIT 50"
        )
    elif m := _RULE_EQ_LIST.fullmatch(norm):
        cls_raw = m.group("cls").lower() if m.group("cls") else None
        eq_label, eq_class = _LOCAL_CLASS_MAP[cls_raw] if cls_raw else ("Equipment", None)
        cls_where = f' WHERE e.equipment_class = "{eq_class}"' if eq_class else ""
        env = m.group("env").upper() if m.group("env") else None
        sheet = m.group("sheet").upper() if m.group("sheet") else None
        area = m.group("area").upper() if m.group("area") else None
        if env:
            cypher = (
                f'MATCH (env:IsolationEnvelope {{id: "{env}"}})-[:CONTAINS]->(e:{eq_label}){cls_where} '
                f"RETURN env.id AS envelope, e.tag AS tag, e.description AS description, e.sheet AS sheet ORDER BY e.tag LIMIT 50"
            )
        elif sheet:
            cypher = (
                f'MATCH (e:{eq_label})-[:ON_SHEET]->(sh:PidSheet {{number: "{sheet}"}}){cls_where} '
                f"RETURN e.tag AS tag, e.description AS description, e.area AS area, sh.number AS sheet ORDER BY e.tag LIMIT 50"
            )
        elif area:
            cypher = (
                f'MATCH (e:{eq_label} {{area: "{area}"}}){cls_where} '
                f"RETURN e.tag AS tag, e.description AS description, e.area AS area, e.sheet AS sheet ORDER BY e.tag LIMIT 50"
            )
        else:
            cypher = (
                f"MATCH (e:{eq_label}){cls_where} "
                f"RETURN e.tag AS tag, e.description AS description, e.area AS area, e.sheet AS sheet ORDER BY e.tag LIMIT 50"
            )

    if cypher is None:
        return (
            None,
            (
                "Local Text-to-Cypher only translates standard single-filter Unit 5A patterns "
                "(for example, boundary valves on ENV-510-02, PSVs or documents on 510-PID-002, "
                "or mandatory/RIPT work requests in an envelope or area). "
                "For broader free-form questions, enable an external AI chat endpoint."
            ),
            True,
        )
    try:
        return validate_readonly_cypher(cypher), None, False
    except ValueError as exc:
        return None, f"Generated query failed read-only safety validation: {exc}", False


def translate_text_to_cypher_local(question: str) -> tuple[str | None, str | None]:
    """Deterministically translate supported Unit 5A TAR English questions into read-only openCypher."""
    cypher, err, _needs_ai = _translate_text_to_cypher_local_detailed(question)
    return cypher, err


def generate_adhoc_cypher(
    *,
    question: str,
    allow_external_ai: bool,
    allow_local_fallback: bool = False,
    ai_cfg: AiClientConfig | None = None,
) -> dict[str, Any]:
    """Translate a plain-English TAR question into a strictly validated read-only Cypher query for browser Relate WASM."""
    if allow_external_ai:
        require_synthetic_input(question)
    q_clean = (question or "").strip()
    if len(q_clean) < 3:
        raise ValueError("Question must be at least 3 characters.")

    def _local_result(fallback_note: str | None = None, failed_reason: str | None = None) -> dict[str, Any]:
        local_cypher, local_err, local_needs_ai = _translate_text_to_cypher_local_detailed(q_clean)
        if local_cypher:
            return {
                "question": q_clean,
                "cypher": local_cypher,
                "validated": True,
                "ai_required": False,
                "cached": False,
                "source": "local_deterministic",
                "fallback_note": fallback_note,
                "execution_target": "browser_relate_wasm",
                "model": None,
                "rejected_reason": None,
            }
        return {
            "question": q_clean,
            "cypher": None,
            "validated": False,
            "ai_required": bool(local_needs_ai and not failed_reason),
            "source": None,
            "fallback_note": None if failed_reason else fallback_note,
            "execution_target": "browser_relate_wasm",
            "model": None,
            "rejected_reason": failed_reason or local_err or fallback_note,
        }

    if not allow_external_ai:
        if _UNSAFE_ENGLISH_RE.search(q_clean):
            return {
                "question": q_clean,
                "cypher": None,
                "validated": False,
                "ai_required": False,
                "source": None,
                "fallback_note": None,
                "execution_target": "browser_relate_wasm",
                "model": None,
                "rejected_reason": "Write or mutation requests are blocked. Text-to-Cypher only runs read-only queries.",
            }
        if allow_local_fallback:
            return _local_result()
        return {
            "question": q_clean,
            "cypher": None,
            "validated": False,
            "ai_required": True,
            "source": None,
            "fallback_note": None,
            "execution_target": "browser_relate_wasm",
            "model": None,
            "rejected_reason": "External AI is disabled for this scenario. Enable external AI in TAR Controls or use the built-in quick queries.",
        }

    cfg = ai_cfg or AiClientConfig.from_env()
    if not cfg.api_key or not cfg.chat_url or not cfg.reason_model:
        if allow_local_fallback:
            return _local_result()
        return {
            "question": q_clean,
            "cypher": None,
            "validated": False,
            "ai_required": True,
            "source": None,
            "fallback_note": None,
            "execution_target": "browser_relate_wasm",
            "model": None,
            "rejected_reason": "External AI chat endpoint is not fully configured (requires DECIDER_API_KEY, DECIDER_CHAT_URL, and REASON_MODEL).",
        }

    cache_payload = {"question": q_clean.lower()}
    system_prompt = (
        "You translate turnaround planning questions into a SINGLE read-only openCypher query for an in-browser Relate WASM graph.\n"
        f"{UNIT5A_RELATE_SCHEMA}\n"
        "Rules:\n"
        "1. Output ONLY raw Cypher (no explanation). Start with MATCH and include RETURN and LIMIT <= 50.\n"
        "2. Use ONLY read-only clauses (MATCH, OPTIONAL MATCH, WHERE, WITH, RETURN, ORDER BY, LIMIT).\n"
        "3. Never use CREATE, MERGE, SET, DELETE, DETACH, REMOVE, DROP, CALL, LOAD, FOREACH, or semicolons.\n"
        "4. Prefer returning e.tag AS tag and s.request_id AS request_id when relevant so the UI can highlight equipment."
    )
    effort = (os.getenv("REASON_EFFORT") or "").strip() or None
    raw_text, from_cache = call_live_ai_chat(
        cfg,
        cache_kind="adhoc_cypher",
        cache_payload=cache_payload,
        system_prompt=system_prompt,
        user_prompt=f"Write one read-only Cypher query to answer: {q_clean}",
        max_tokens=6144 if effort else 1024,
        timeout=75.0 if effort else 20.0,
        reasoning_effort=effort,
        cache_result=False,  # Only cache AFTER strict read-only validation succeeds!
    )
    if not raw_text:
        no_reply_reason = "External AI did not return a query (transient error, rate limit, or output token limit)."
        if allow_local_fallback:
            return _local_result(
                "External AI was temporarily unavailable; used the local deterministic translator.",
                failed_reason=f"{no_reply_reason} Local Text-to-Cypher only translates standard single-filter Unit 5A patterns.",
            )
        return {
            "question": q_clean,
            "cypher": None,
            "validated": False,
            "ai_required": False,
            "source": None,
            "fallback_note": None,
            "execution_target": "browser_relate_wasm",
            "model": "external-chat-model",
            "rejected_reason": no_reply_reason,
        }

    try:
        safe_cypher = validate_readonly_cypher(raw_text)
    except ValueError as exc:
        return {
            "question": q_clean,
            "cypher": None,
            "validated": False,
            "ai_required": False,
            "source": None,
            "fallback_note": None,
            "execution_target": "browser_relate_wasm",
            "model": "external-chat-model",
            "rejected_reason": f"Generated query failed read-only safety validation: {exc}",
        }

    if not from_cache:
        store_validated_ai_cache(cfg, cache_kind="adhoc_cypher", cache_payload=cache_payload, value=safe_cypher)

    return {
        "question": q_clean,
        "cypher": safe_cypher,
        "validated": True,
        "ai_required": False,
        "cached": from_cache,
        "source": "external_ai",
        "fallback_note": None,
        "execution_target": "browser_relate_wasm",
        "model": "external-chat-model",
        "rejected_reason": None,
    }


ORIGIN_LABELS: dict[str, str] = {
    "plot": "Navigated from Plot Plan",
    "pid": "Navigated from P&ID Viewer",
    "trace": "Navigated from Mapping Trace",
    "review": "Navigated from Match Review Queue",
    "lab": "Navigated from Matching Lab",
    "clusters": "Navigated from Clusters & Cut Line",
    "explore": "Navigated from Explore Bar",
    "graph": "Direct Graph Explorer",
}


def explain_graph_view(
    *,
    mode: str,
    target_id: str,
    origin_view: str,
    node_count: int,
    edge_count: int,
    plant_store: Any,
    sync_engine: Any,
    exercise_id: str,
    use_ai: bool = False,
    ai_cfg: AiClientConfig | None = None,
) -> dict[str, Any]:
    """Return an instant deterministic 'What you are seeing' narrative and optional cached AI explanation."""
    origin_label = ORIGIN_LABELS.get(origin_view, "Direct Graph Explorer")
    items = sync_engine.list_scope_items(exercise_id)
    envelopes = {e["id"]: e for e in plant_store.list_envelopes()}
    facts: list[str] = [f"Origin: {origin_label}", f"Visible subgraph: {node_count} nodes and {edge_count} relationships"]

    if mode == "equipment_neighborhood":
        eq = plant_store.get_equipment(target_id)
        eq_jobs = [it for it in items if it.get("resolved_tag") == target_id and in_scope(it)]
        if eq:
            env_list = eq.get("envelopes", [])
            facts.append(f"Equipment {target_id}: {eq.get('description', '')} in area {eq.get('area', '')}, P&ID {eq.get('sheet', '')}")
            facts.append(f"Isolation envelopes: {', '.join(env_list) or 'None'}")
            facts.append(f"Active matched work requests on {target_id}: {len(eq_jobs)} ({sum(int(j.get('estimate_hours', 0)) for j in eq_jobs):,} hours)")
            det = (
                f"Showing the physical and scope neighborhood around {target_id} ({eq.get('description', '')}) in area {eq.get('area', '')}. "
                f"Blue circles mark {target_id} and peer equipment sharing isolation envelope {', '.join(env_list) or 'none'}, "
                f"amber circles mark isolation envelopes and boundary valves, and green circles mark {len(eq_jobs)} active turnaround work requests resolved to this tag."
            )
        else:
            det = f"Showing equipment neighborhood around {target_id} ({node_count} nodes, {edge_count} edges)."
    elif mode == "envelope_subgraph":
        env = envelopes.get(target_id)
        if env:
            tags = env.get("equipment_tags", [])
            tag_set = set(tags)
            env_jobs = [it for it in items if it.get("resolved_tag") in tag_set and in_scope(it)]
            facts.append(f"Envelope {target_id}: {env.get('name', '')}, {len(tags)} equipment tags, {len(env.get('boundary_valves', []))} boundary valves")
            facts.append(f"Active jobs sharing this blinding boundary: {len(env_jobs)}")
            det = (
                f"Showing isolation envelope {target_id} ({env.get('name', '')}) with {len(tags)} contained equipment items "
                f"({', '.join(tags[:5])}{'...' if len(tags) > 5 else ''}), {len(env.get('boundary_valves', []))} boundary valves, and {len(env_jobs)} active work requests. "
                f"Bundling these jobs under one blind-list setup avoids double-counting isolation labor."
            )
        else:
            det = f"Showing isolation envelope closure for {target_id} ({node_count} nodes, {edge_count} edges)."
    elif mode == "work_request_chain":
        wr = next((it for it in items if it.get("request_id") == target_id), None)
        if wr:
            rtag = wr.get("resolved_tag") or (wr.get("proposal") or {}).get("tag") or "unmatched"
            facts.append(f"Work request {target_id}: {wr.get('title', '')} ({wr.get('estimate_hours', 0)}h, RIPT {wr.get('ript_score', 0)}) -> {rtag}")
            det = (
                f"Tracing work request {target_id} ({wr.get('title', '')}) from its free-text discipline entry to equipment {rtag}, "
                f"its nozzles, shared isolation envelope, boundary valves, and peer jobs sharing the same shutdown window."
            )
        else:
            det = f"Tracing work request chain for {target_id} ({node_count} nodes, {edge_count} edges)."
    elif mode == "pid_sheet_context":
        sheets_by_num = {s["number"]: s for s in plant_store.list_sheets()}
        sheet = sheets_by_num.get(target_id)
        sheet_eq = [e for e in plant_store.list_equipment() if e.get("sheet") == target_id]
        sheet_tags = {e["tag"] for e in sheet_eq}
        sheet_envs = [env["id"] for env in envelopes.values() if set(env.get("equipment_tags", [])) & sheet_tags]
        sheet_jobs = [
            it
            for it in items
            if it.get("resolved_tag") in sheet_tags and in_scope(it)
        ]
        if sheet:
            facts.append(f"P&ID sheet {target_id}: {sheet.get('title', '')}")
            facts.append(f"Major equipment on sheet: {len(sheet_eq)} ({', '.join(sorted(sheet_tags)[:6])})")
            facts.append(f"Isolation envelopes spanning sheet: {', '.join(sorted(sheet_envs)) or 'None'}")
            facts.append(
                f"Active matched work requests on {target_id}: {len(sheet_jobs)} "
                f"({sum(int(j.get('estimate_hours', 0)) for j in sheet_jobs):,} hours)"
            )
            det = (
                f"Showing P&ID sheet {target_id} ({sheet.get('title', '')}) contextualized with {len(sheet_eq)} major equipment tags, "
                f"{len(sheet_envs)} spanning isolation envelopes ({', '.join(sorted(sheet_envs)) or 'none'}), connected peer P&ID sheets via off-page connectors, "
                f"linked supporting documents, and {len(sheet_jobs)} active turnaround work requests."
            )
        else:
            det = f"Showing P&ID sheet context for {target_id} ({node_count} nodes, {edge_count} edges)."
    else:
        det = f"Showing ad-hoc read-only Relate WASM query results ({node_count} nodes, {edge_count} edges) executed locally in the browser."

    ai_narrative: str | None = None
    ai_cached = False
    if use_ai:
        require_synthetic_input(target_id, origin_view, *facts)
        cfg = ai_cfg or AiClientConfig.from_env()
        if cfg.api_key and cfg.chat_url and cfg.reason_model:
            sys_prompt = (
                "You explain Unit 5A turnaround digital twin subgraphs to refinery turnaround planners. "
                "Write exactly two plain sentences (no em dashes, no bullet lists) grounded ONLY in the provided facts, "
                "highlighting the practical bundling, isolation, or scope-freeze takeaway."
            )
            ai_narrative, ai_cached = call_live_ai_chat(
                cfg,
                cache_kind="graph_narrative",
                cache_payload={"mode": mode, "target_id": target_id, "origin_view": origin_view, "facts": facts},
                system_prompt=sys_prompt,
                user_prompt="Facts:\n" + "\n".join(f"- {f}" for f in facts),
                max_tokens=180,
                reasoning_effort="none",
                timeout=20.0,
                cache_result=True,
            )

    return {
        "mode": mode,
        "target_id": target_id,
        "origin_view": origin_view,
        "origin_label": origin_label,
        "deterministic_summary": det,
        "ai_narrative": ai_narrative,
        "ai_cached": ai_cached,
    }
