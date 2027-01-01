"""Cluster computation (scaffold, isolation, access), duplicate pairs, and RIPT cut-line optimizer.

Implements docs/design.md section 5.5 and docs/verification.md section 3 (including BOTH halves of the
shared-cost invariant from docs/spikes/bend-cost.md).
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

# Craft billing rates ($/hr) matching data/scenario/work-requests.json craft_rates_usd_per_hr
_DEFAULT_CRAFT_RATES: dict[str, int] = {
    "pipefitter": 225,
    "scaffolder": 195,
    "crane_rigging": 275,
}
_HEAVY_LIFT_CLASSES: frozenset[str] = frozenset({"reactor", "exchanger", "compressor", "turbine"})
_SCAFFOLD_PROXIMITY_M: float = 14.0
_SCAFFOLD_ELEVATION_BAND_M: float = 3.0
_SCAFFOLD_MIN_CLUSTER_HOURS: int = 1000
_ACCESS_MIN_CLUSTER_HOURS: int = 1500
_BLIND_HOURS_PER_BLIND: int = 36
_BAY_TOKEN_RE = re.compile(r"\bBAY\s+(\d+)\b", re.IGNORECASE)

# Physical scaffold erection/dismantle base hours by equipment class (docs/design.md section 5.5, D19).
# Each equipment tag contributes: class_base + 4 h/m^2 footprint + 40 h/m elevation, rounded to 10 h.
_SCAFFOLD_CLASS_BASE_HRS: dict[str, int] = {
    "reactor": 600,
    "column": 420,
    "heater": 410,
    "air_cooler": 290,
    "exchanger": 290,
    "vessel": 170,
}
_SCAFFOLD_DEFAULT_BASE_HRS: int = 250
_SCAFFOLD_HRS_PER_M2: float = 4.0
_SCAFFOLD_HRS_PER_ELEV_M: float = 40.0

# Physical heavy-lift crane-bay mobilization + per-unit rigging norms by class (docs/design.md section 5.5, D19).
_ACCESS_BAY_MOBILIZATION_HRS: int = 300
_ACCESS_CLASS_RIGGING_HRS: dict[str, int] = {
    "reactor": 540,
    "exchanger": 264,
    "compressor": 160,
    "turbine": 160,
}
_ACCESS_DEFAULT_RIGGING_HRS: int = 200


def in_scope(item: dict[str, Any]) -> bool:
    """Use the current IMPACT Web disposition, independent of tag confidence."""
    return item.get("status") in {"candidate", "accepted"}


def inactive_mandatory(items: list[dict]) -> list[dict]:
    """Keep obligations outside the price visible for board reconciliation."""
    return [
        {"request_id": item["request_id"], "status": item.get("status") or "unknown"}
        for item in items if item.get("mandatory") and not in_scope(item) and not item.get("merged_duplicate")
    ]


def scaffold_shared_hours(
    tags: list[str],
    pos_by_tag: dict[str, dict[str, Any]],
    eq_by_tag: dict[str, dict[str, Any]],
) -> int:
    """Compute shared scaffold setup hours purely from physical equipment class, footprint area, and elevation."""
    raw = 0.0
    for tg in tags:
        eq_cls = str(eq_by_tag.get(tg, {}).get("equipment_class", ""))
        base = _SCAFFOLD_CLASS_BASE_HRS.get(eq_cls, _SCAFFOLD_DEFAULT_BASE_HRS)
        pos = pos_by_tag.get(tg, {})
        footprint_m2 = float(pos.get("width_m", 4.0)) * float(pos.get("depth_m", 4.0))
        elev_m = float(pos.get("elevation_m", 0.0))
        raw += base + _SCAFFOLD_HRS_PER_M2 * footprint_m2 + _SCAFFOLD_HRS_PER_ELEV_M * elev_m
    return int(round(raw / 10.0) * 10)


def load_craft_rates(scenario_dir: Path) -> dict[str, int]:
    """Load craft billing rates from scenario work-requests.json with fallback to defaults."""
    craft_rates = dict(_DEFAULT_CRAFT_RATES)
    wr_path = scenario_dir / "work-requests.json"
    if wr_path.is_file():
        wr_rates = json.loads(wr_path.read_text(encoding="utf-8")).get("craft_rates_usd_per_hr") or {}
        for k in ("pipefitter", "scaffolder", "crane_rigging"):
            if k in wr_rates:
                craft_rates[k] = int(wr_rates[k])
    return craft_rates


def isolation_shared_hours(env: dict[str, Any]) -> int:
    """Compute shared isolation blinding hours directly from a DEXPI isolation envelope."""
    blinds = int(env.get("blind_estimate") or len(env.get("boundary_valves", [])) or 1)
    return blinds * _BLIND_HOURS_PER_BLIND


def access_shared_hours(
    tags: list[str],
    eq_by_tag: dict[str, dict[str, Any]],
) -> int:
    """Compute shared crane-bay mobilization and heavy-lift rigging hours purely from equipment classes."""
    return _ACCESS_BAY_MOBILIZATION_HRS + sum(
        _ACCESS_CLASS_RIGGING_HRS.get(str(eq_by_tag.get(tg, {}).get("equipment_class", "")), _ACCESS_DEFAULT_RIGGING_HRS)
        for tg in tags
    )


def compute_clustered_cost(
    jobs: list[tuple[int, str | None]],
    cluster_shared_costs: dict[str, int],
) -> tuple[int, int]:
    """Return (total_clustered_cost, shared_cost_component) counting each active cluster's shared cost once."""
    direct_sum = sum(int(direct) for direct, _ in jobs)
    active_clusters = {cid for _, cid in jobs if cid is not None and cid in cluster_shared_costs}
    shared_sum = sum(int(cluster_shared_costs[cid]) for cid in active_clusters)
    return direct_sum + shared_sum, shared_sum


def _item_target_tag(it: dict[str, Any]) -> str | None:
    resolved = it.get("resolved_tag")
    if resolved:
        return str(resolved)
    prop = it.get("proposal") or {}
    if isinstance(prop, dict) and prop.get("tag"):
        return str(prop["tag"])
    return None


from twin.upstream_paths import resolve_equipment_master_path


def _craft_hours(it: dict[str, Any], craft: str) -> int:
    by_craft = it.get("estimate_hours_by_craft") or {}
    if isinstance(by_craft, dict):
        return int(by_craft.get(craft, 0) or 0)
    return 0


def _bay_token(title: str) -> str | None:
    m = _BAY_TOKEN_RE.search(title or "")
    return m.group(1) if m else None


def compute_clusters_and_duplicates(
    *,
    scope_items: list[dict[str, Any]],
    scenario_dir: Path,
) -> dict[str, Any]:
    """Dynamically compute isolation, scaffold, and crane-access clusters plus cross-discipline duplicates.

    Computed directly from DEXPI isolation envelopes (isolation-envelopes.json), 2D plot-plan
    coordinates (plot-plan.json), equipment master classes (equipment-master.json), and live active
    scope items rather than reading clusters-and-duplicates.json at runtime.
    """
    active_items = [it for it in scope_items if in_scope(it)]

    # Load physical plant basis files (never clusters-and-duplicates.json)
    envelopes_doc = json.loads((scenario_dir / "isolation-envelopes.json").read_text(encoding="utf-8"))
    plot_doc = json.loads((scenario_dir / "plot-plan.json").read_text(encoding="utf-8"))
    eq_master_doc = json.loads(resolve_equipment_master_path(scenario_dir).read_text(encoding="utf-8"))

    # Use scenario craft rates if present in work-requests.json, else defaults
    craft_rates = load_craft_rates(scenario_dir)

    pos_by_tag: dict[str, dict[str, Any]] = {str(e["tag"]): e for e in plot_doc.get("equipment", [])}
    area_name_by_code: dict[str, str] = {str(a["code"]): str(a["name"]) for a in plot_doc.get("areas", [])}
    eq_by_tag: dict[str, dict[str, Any]] = {str(e["tag"]): e for e in eq_master_doc.get("major_equipment", [])}

    # Index active items by resolved/proposed equipment tag
    items_by_tag: dict[str, list[dict[str, Any]]] = defaultdict(list)
    scaf_items_by_tag: dict[str, list[dict[str, Any]]] = defaultdict(list)
    crane_items_by_tag: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in active_items:
        tag = _item_target_tag(it)
        if not tag:
            continue
        items_by_tag[tag].append(it)
        if _craft_hours(it, "scaffolder") > 0:
            scaf_items_by_tag[tag].append(it)
        if _craft_hours(it, "crane_rigging") > 0:
            crane_items_by_tag[tag].append(it)

    def _req_ids_for_tags(tags: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for tg in tags:
            for it in items_by_tag.get(tg, []):
                rid = str(it["request_id"])
                if rid not in seen:
                    seen.add(rid)
                    out.append(rid)
        return sorted(out)

    # 1. Isolation clusters: directly from DEXPI-derived isolation envelopes
    isolation_clusters: list[dict[str, Any]] = []
    for env in envelopes_doc.get("envelopes", []):
        etags = [str(t) for t in env.get("equipment_tags", [])]
        req_ids = _req_ids_for_tags(etags)
        shared_hrs = isolation_shared_hours(env)
        shared_cost = shared_hrs * craft_rates["pipefitter"]
        first_area = str(pos_by_tag.get(etags[0], {}).get("area", "")) if etags else ""
        isolation_clusters.append(
            {
                "id": str(env["id"]),
                "type": "isolation",
                "name": f"{env['id']} {env['name']} shared blind list",
                "area": first_area,
                "equipment_tags": etags,
                "boundary_valve_count": len(env.get("boundary_valves", [])),
                "request_ids": req_ids,
                "shared_hours": shared_hrs,
                "shared_cost_usd": shared_cost,
                "computed_from": "dexpi_isolation_envelopes",
            }
        )

    # 2. Scaffold clusters: connected components on 2D plot plan within same area (<= 14.0 m)
    # and elevation band (<= 3.0 m) across tags with >= 1 scaffolder job each, requiring >= 2 total
    # scaffolder jobs and >= 1,000 h across the component (so 1 job on each of two adjacent assets bundles).
    # IDs are keyed deterministically by physical location (area + first tag) so stored planner
    # validations never re-target when new work requests change craft hour totals.
    eligible_scaf_tags = sorted(
        tg for tg, items in scaf_items_by_tag.items() if tg in pos_by_tag and len(items) >= 1
    )
    visited: set[str] = set()
    raw_scaf: list[tuple[str, list[str], int]] = []
    for start_tag in eligible_scaf_tags:
        if start_tag in visited:
            continue
        comp: list[str] = []
        stack = [start_tag]
        visited.add(start_tag)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            p_cur = pos_by_tag[cur]
            for nxt in eligible_scaf_tags:
                if nxt in visited:
                    continue
                p_nxt = pos_by_tag[nxt]
                if p_cur["area"] == p_nxt["area"]:
                    dist = math.hypot(
                        float(p_cur["x_m"]) - float(p_nxt["x_m"]),
                        float(p_cur["y_m"]) - float(p_nxt["y_m"]),
                    )
                    el_cur = p_cur.get("elevation_m")
                    el_nxt = p_nxt.get("elevation_m")
                    if (
                        el_cur is not None
                        and el_nxt is not None
                        and dist <= _SCAFFOLD_PROXIMITY_M
                        and abs(float(el_cur) - float(el_nxt)) <= _SCAFFOLD_ELEVATION_BAND_M
                    ):
                        visited.add(nxt)
                        stack.append(nxt)
        comp_sorted = sorted(comp)
        total_scaf_jobs = sum(len(scaf_items_by_tag[tg]) for tg in comp_sorted)
        total_scaf_h = sum(_craft_hours(it, "scaffolder") for tg in comp_sorted for it in scaf_items_by_tag[tg])
        if total_scaf_jobs < 2 or total_scaf_h < _SCAFFOLD_MIN_CLUSTER_HOURS:
            continue
        area_code = str(pos_by_tag[comp_sorted[0]]["area"])
        shared_hrs = scaffold_shared_hours(comp_sorted, pos_by_tag, eq_by_tag)
        raw_scaf.append((area_code, comp_sorted, shared_hrs))

    raw_scaf.sort(key=lambda row: (row[0], row[1][0]))
    scaffold_clusters: list[dict[str, Any]] = []
    for area_code, etags, shared_hrs in raw_scaf:
        area_label = area_name_by_code.get(area_code, area_code)
        tag_summary = ", ".join(etags[:3]) + (f" +{len(etags) - 3}" if len(etags) > 3 else "")
        scaffold_clusters.append(
            {
                "id": f"CL-SCAF-{area_code}-{etags[0]}",
                "type": "scaffold",
                "name": f"{area_label} scaffold zone ({tag_summary})",
                "area": area_code,
                "equipment_tags": etags,
                "request_ids": _req_ids_for_tags(etags),
                "shared_hours": shared_hrs,
                "shared_cost_usd": shared_hrs * craft_rates["scaffolder"],
                "computed_from": "plot_plan_proximity",
            }
        )

    # 3. Access / crane clusters: heavy-lift equipment classes grouped by plot-plan area bay
    heavy_by_area: dict[str, list[str]] = defaultdict(list)
    for tg in sorted(crane_items_by_tag.keys()):
        if tg not in pos_by_tag:
            continue
        eq_cls = str(eq_by_tag.get(tg, {}).get("equipment_class", ""))
        if eq_cls in _HEAVY_LIFT_CLASSES:
            heavy_by_area[str(pos_by_tag[tg]["area"])].append(tg)

    raw_acc: list[tuple[str, list[str], int]] = []
    for area_code, tags in sorted(heavy_by_area.items()):
        etags = sorted(tags)
        total_crane_h = sum(_craft_hours(it, "crane_rigging") for tg in etags for it in crane_items_by_tag[tg])
        if len(etags) < 2 or total_crane_h < _ACCESS_MIN_CLUSTER_HOURS:
            continue
        shared_hrs = access_shared_hours(etags, eq_by_tag)
        raw_acc.append((area_code, etags, shared_hrs))

    raw_acc.sort(key=lambda row: row[0])
    access_clusters: list[dict[str, Any]] = []
    for area_code, etags, shared_hrs in raw_acc:
        area_label = area_name_by_code.get(area_code, area_code)
        tag_summary = ", ".join(etags[:3]) + (f" +{len(etags) - 3}" if len(etags) > 3 else "")
        access_clusters.append(
            {
                "id": f"CL-ACC-{area_code}",
                "type": "access",
                "name": f"{area_label} crane & rigging bay ({tag_summary})",
                "area": area_code,
                "equipment_tags": etags,
                "request_ids": _req_ids_for_tags(etags),
                "shared_hours": shared_hrs,
                "shared_cost_usd": shared_hrs * craft_rates["crane_rigging"],
                "computed_from": "plot_plan_heavy_lift_bay",
            }
        )

    # 4. Duplicate pairs: dynamically detect cross-discipline overlapping work on the same equipment & work type
    by_work_key: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for it in active_items:
        tag = _item_target_tag(it)
        wtype = str(it.get("work_type_label") or it.get("category") or "").strip()
        if tag and wtype:
            by_work_key[(tag, wtype)].append(it)

    duplicate_pairs: list[dict[str, Any]] = []
    used_in_dup: set[str] = set()
    for (tag, wtype), items in sorted(by_work_key.items()):
        ordered_items = sorted(items, key=lambda x: str(x["request_id"]))
        for i in range(len(ordered_items)):
            a = ordered_items[i]
            aid = str(a["request_id"])
            if aid in used_in_dup:
                continue
            a_bay = _bay_token(str(a.get("title", "")))
            for j in range(i + 1, len(ordered_items)):
                b = ordered_items[j]
                bid = str(b["request_id"])
                if bid in used_in_dup:
                    continue
                if a.get("source_group") == b.get("source_group"):
                    continue
                b_bay = _bay_token(str(b.get("title", "")))
                if a_bay is not None and b_bay is not None and a_bay != b_bay:
                    continue
                rids = [aid, bid]
                overlap_hrs = min(int(a["estimate_hours"]), int(b["estimate_hours"]))
                overlap_cost = min(int(a["estimate_cost_usd"]), int(b["estimate_cost_usd"]))
                cat_label = str(a.get("category") or wtype).lower()
                duplicate_pairs.append(
                    {
                        "id": f"DUP-{len(duplicate_pairs) + 1:02d}",
                        "equipment_tag": tag,
                        "request_ids": rids,
                        "source_groups": [str(a["source_group"]), str(b["source_group"])],
                        "overlap_hours": overlap_hrs,
                        "overlap_cost_usd": overlap_cost,
                        "reason": (
                            f"Overlapping {cat_label} scope on {tag} submitted by "
                            f"{a['source_group']} and {b['source_group']}."
                        ),
                        "titles": [str(a.get("title", "")), str(b.get("title", ""))],
                    }
                )
                used_in_dup.update(rids)
                break

    return {
        "scaffold_clusters": scaffold_clusters,
        "isolation_clusters": isolation_clusters,
        "access_clusters": access_clusters,
        "duplicate_pairs": duplicate_pairs,
    }


CRAFT_CAPACITY_HOURS: dict[str, int] = {
    "boilermaker": 14000,
    "pipefitter": 12000,
    "scaffolder": 6500,
    "millwright": 4500,
    "instrument_tech": 4000,
    "inspector_nde": 3500,
    "crane_rigging": 2500,
    "catalyst_specialist": 3000,
}


def evaluate_cut_line(
    *,
    scope_items: list[dict[str, Any]],
    clusters_payload: dict[str, Any],
    budget_usd: int,
    budget_mode: str = "usd",
    hours_target: int | None = None,
    force_include_ids: list[str] | None = None,
    force_exclude_ids: list[str] | None = None,
    equipment_adjacency: dict[str, dict[str, list[dict[str, str]]]] | None = None,
    envelopes: list[dict[str, Any]] | None = None,
    temporary_repairs: list[dict[str, Any]] | None = None,
    lpo_usd_per_day: float | None = None,
) -> dict[str, Any]:
    """Rank active scope by USD or man-hours with craft bottlenecks, set-based what-if toggles, and direct vs shared setup breakdown."""
    rank = prepare_cut_line(
        scope_items=scope_items, clusters_payload=clusters_payload, budget_usd=budget_usd, budget_mode=budget_mode,
        hours_target=hours_target, equipment_adjacency=equipment_adjacency, envelopes=envelopes,
        temporary_repairs=temporary_repairs, lpo_usd_per_day=lpo_usd_per_day,
    )
    return rank(force_include_ids, force_exclude_ids)


def prepare_cut_line(
    *,
    scope_items: list[dict[str, Any]],
    clusters_payload: dict[str, Any],
    budget_usd: int,
    budget_mode: str = "usd",
    hours_target: int | None = None,
    equipment_adjacency: dict[str, dict[str, list[dict[str, str]]]] | None = None,
    envelopes: list[dict[str, Any]] | None = None,
    temporary_repairs: list[dict[str, Any]] | None = None,
    lpo_usd_per_day: float | None = None,
) -> Callable[..., dict[str, Any]]:
    """Prepare a single ranking and its unmodified reference for one request."""
    mode = "hours" if budget_mode == "hours" else "usd"
    eff_hours_target = int(hours_target) if hours_target is not None else 45000

    active = [it for it in scope_items if in_scope(it)]
    omitted = [f"{row['request_id']} is {row['status']}. Check this mandatory item with the board."
               for row in inactive_mandatory(scope_items)]
    by_id = {it["request_id"]: it for it in active}

    all_clusters = (
        clusters_payload["scaffold_clusters"]
        + clusters_payload["isolation_clusters"]
        + clusters_payload["access_clusters"]
    )
    cluster_by_id: dict[str, dict[str, Any]] = {c["id"]: c for c in all_clusters}
    cluster_cost: dict[str, int] = {c["id"]: int(c["shared_cost_usd"]) for c in all_clusters}
    cluster_hours: dict[str, int] = {c["id"]: int(c["shared_hours"]) for c in all_clusters}
    clusters_of_req: dict[str, list[str]] = defaultdict(list)
    for cl in all_clusters:
        for rid in cl["request_ids"]:
            clusters_of_req[rid].append(cl["id"])

    # Exact Bend shared-cost rule (spikes/bend-cost/cost.py):
    # Each job carries its own direct execution cost (estimate_cost_usd).
    # Unclustered cost adds each cluster's shared setup cost to every job in that cluster;
    # clustered cost counts each active cluster's shared setup cost once.
    direct_cost: dict[str, int] = {it["request_id"]: int(it["estimate_cost_usd"]) for it in active}
    direct_hours: dict[str, int] = {it["request_id"]: int(it["estimate_hours"]) for it in active}
    unclustered_cost: dict[str, int] = {
        it["request_id"]: direct_cost[it["request_id"]]
        + sum(cluster_cost[cid] for cid in clusters_of_req.get(it["request_id"], []))
        for it in active
    }

    def _rank_key(it: dict[str, Any]) -> tuple[int, int, float, str]:
        rid = it["request_id"]
        ript = max(1, int(it.get("ript_score", 1)))
        metric = direct_hours[rid] if mode == "hours" else direct_cost[rid]
        return (
            0 if it.get("mandatory") else 1,
            -ript,
            metric / float(ript),
            rid,
        )

    ordered = sorted(active, key=_rank_key)
    mandatory_items = [it for it in ordered if it.get("mandatory")]
    discretionary_items = [it for it in ordered if not it.get("mandatory")]

    def _run_selection(inc_set: set[str], exc_set: set[str]) -> tuple[list[str], list[str], set[str], int, int, int, int, int, int, bool, int, list[str]]:
        above_ids: list[str] = []
        below_ids: list[str] = []
        paid_clusters: set[str] = set()
        running_cost = 0
        mandatory_cost = 0
        running_direct_hours = 0
        running_total_hours = 0
        below_hours = 0
        above_unclustered = 0
        mand_warnings: list[str] = []

        def _add_above(it: dict[str, Any]) -> None:
            nonlocal running_cost, running_direct_hours, running_total_hours, above_unclustered
            rid = it["request_id"]
            new_clusters = [cid for cid in clusters_of_req.get(rid, []) if cid not in paid_clusters]
            inc_cost = direct_cost[rid] + sum(cluster_cost[cid] for cid in new_clusters)
            inc_total_hrs = direct_hours[rid] + sum(cluster_hours[cid] for cid in new_clusters)
            paid_clusters.update(new_clusters)
            running_cost += inc_cost
            above_ids.append(rid)
            running_direct_hours += direct_hours[rid]
            running_total_hours += inc_total_hrs
            above_unclustered += unclustered_cost[rid]

        # First pass: mandatory items (unless explicitly forced out in what-if exploration)
        for it in mandatory_items:
            rid = it["request_id"]
            if rid in exc_set:
                below_ids.append(rid)
                below_hours += direct_hours[rid]
                mand_warnings.append(
                    f"{rid} ({it.get('title', '')}) is marked mandatory ({it.get('driver', 'regulatory')}); deferring it requires formal TAR Manager and safety/regulatory sign-off."
                )
                continue
            _add_above(it)
            mandatory_cost = running_cost

        # Second pass: explicitly force-included discretionary items
        forced_in_items = [it for it in discretionary_items if it["request_id"] in inc_set and it["request_id"] not in exc_set]
        for it in forced_in_items:
            _add_above(it)

        if mode == "hours":
            feasible = running_total_hours <= eff_hours_target
            shortfall = max(0, running_total_hours - eff_hours_target)
        else:
            feasible = running_cost <= budget_usd
            shortfall = max(0, running_cost - budget_usd)

        remaining_disc = [it for it in discretionary_items if it["request_id"] not in inc_set]
        if feasible:
            for it in remaining_disc:
                rid = it["request_id"]
                if rid in exc_set:
                    below_ids.append(rid)
                    below_hours += direct_hours[rid]
                    continue
                new_clusters = [cid for cid in clusters_of_req.get(rid, []) if cid not in paid_clusters]
                inc_cost = direct_cost[rid] + sum(cluster_cost[cid] for cid in new_clusters)
                inc_total_hrs = direct_hours[rid] + sum(cluster_hours[cid] for cid in new_clusters)
                fits = (
                    (running_total_hours + inc_total_hrs <= eff_hours_target)
                    if mode == "hours"
                    else (running_cost + inc_cost <= budget_usd)
                )
                if fits:
                    paid_clusters.update(new_clusters)
                    running_cost += inc_cost
                    above_ids.append(rid)
                    running_direct_hours += direct_hours[rid]
                    running_total_hours += inc_total_hrs
                    above_unclustered += unclustered_cost[rid]
                else:
                    below_ids.append(rid)
                    below_hours += direct_hours[rid]
        else:
            for it in remaining_disc:
                below_ids.append(it["request_id"])
                below_hours += direct_hours[it["request_id"]]

        return (
            above_ids,
            below_ids,
            paid_clusters,
            running_cost,
            mandatory_cost,
            running_direct_hours,
            running_total_hours,
            below_hours,
            above_unclustered,
            feasible,
            shortfall,
            mand_warnings,
        )

    base_res = _run_selection(set(), set())

    def evaluate(include=None, exclude=None, *, compact: bool = False) -> dict:
        f_inc = set(include or ())
        f_exc = set(exclude or ())
        if f_inc or f_exc:
            sel = _run_selection(f_inc, f_exc)
        else:
            sel = base_res

        (
            above_ids,
            below_ids,
            paid_clusters,
            running_cost,
            mandatory_cost,
            above_hours,
            above_total_hours,
            below_hours,
            above_unclustered,
            feasible,
            shortfall,
            mandatory_override_warnings,
        ) = sel

        above_set = set(above_ids)
        below_cost = sum(direct_cost[rid] for rid in below_ids)
        shared_saved = above_unclustered - running_cost
        assert shared_saved >= 0

        # Separable direct vs shared setup (scaffold, blinding, access) hours & cost
        direct_hours_above = sum(direct_hours[rid] for rid in above_ids)
        direct_cost_above_usd = sum(direct_cost[rid] for rid in above_ids)
        shared_setup_hours_unclustered = sum(
            sum(cluster_hours[cid] for cid in clusters_of_req.get(rid, []))
            for rid in above_ids
        )
        shared_setup_hours_clustered = sum(cluster_hours[cid] for cid in paid_clusters)
        setup_hours_saved = max(0, shared_setup_hours_unclustered - shared_setup_hours_clustered)

        shared_setup_cost_unclustered_usd = sum(
            sum(cluster_cost[cid] for cid in clusters_of_req.get(rid, []))
            for rid in above_ids
        )
        shared_setup_cost_clustered_usd = sum(cluster_cost[cid] for cid in paid_clusters)
        setup_cost_saved_usd = max(0, shared_setup_cost_unclustered_usd - shared_setup_cost_clustered_usd)

        # Active count per cluster (for pro-rata bundled setup display)
        active_in_cluster: dict[str, int] = defaultdict(int)
        for rid in above_ids:
            for cid in clusters_of_req.get(rid, []):
                active_in_cluster[cid] += 1

        # Craft bottleneck rollup across above-the-line direct work + active clustered shared setup (charged once per cluster)
        craft_hours_above: dict[str, int] = defaultdict(int)
        for rid in above_ids:
            it = by_id[rid]
            by_craft = it.get("estimate_hours_by_craft") or {}
            if isinstance(by_craft, dict) and by_craft:
                for craft, hrs in by_craft.items():
                    craft_hours_above[str(craft)] += int(hrs)
            else:
                craft_hours_above["boilermaker"] += direct_hours[rid]
        cluster_craft_map = {"scaffold": "scaffolder", "isolation": "pipefitter", "access": "crane_rigging"}
        for cid in paid_clusters:
            cl = cluster_by_id[cid]
            craft_key = cluster_craft_map.get(str(cl.get("type", "")), "scaffolder")
            craft_hours_above[craft_key] += int(cl["shared_hours"])

        summary = {
            "feasible": feasible,
            "above_count": len(above_ids),
            "above_cost_usd": int(running_cost),
            "above_total_hours": int(above_total_hours),
            "direct_hours_above": int(direct_hours_above),
            "shared_setup_hours_clustered": int(shared_setup_hours_clustered),
            "shared_setup_cost_clustered_usd": int(shared_setup_cost_clustered_usd),
            "craft_hours_above": dict(craft_hours_above),
            "set_delta_hours": int(above_total_hours - base_res[6]),
            "set_delta_cost_usd": int(running_cost - base_res[3]),
            "active_clusters": sorted(paid_clusters),
            "above_ids": above_ids,
        }
        if compact:
            return summary

        craft_bottlenecks: list[dict[str, Any]] = []
        for craft, hrs in sorted(craft_hours_above.items(), key=lambda kv: kv[1], reverse=True):
            cap = CRAFT_CAPACITY_HOURS.get(craft, 5000)
            util_pct = round((hrs / max(1, cap)) * 100.0, 1)
            if util_pct >= 85.0:
                craft_bottlenecks.append(
                    {
                        "craft": craft,
                        "hours_required": int(hrs),
                        "capacity_hours": int(cap),
                        "utilization_pct": util_pct,
                        "excess_hours": max(0, int(hrs) - int(cap)),
                        "severity": "over_capacity" if hrs > cap else "near_capacity",
                    }
                )
        craft_bottlenecks.sort(key=lambda x: (-x["utilization_pct"], x["craft"]))

        # Broken-bundle warnings for any excluded job whose cluster still remains active above the line
        broken_bundle_warnings: list[dict[str, Any]] = []
        for rid in below_ids:
            if f_exc and rid not in f_exc:
                continue
            for cid in clusters_of_req.get(rid, []):
                rem = active_in_cluster.get(cid, 0)
                if rem > 0:
                    cl = cluster_by_id[cid]
                    broken_bundle_warnings.append(
                        {
                            "request_id": rid,
                            "cluster_id": cid,
                            "cluster_name": cl["name"],
                            "cluster_type": cl["type"],
                            "remaining_above_count": rem,
                            "unrecovered_shared_hours": int(cl["shared_hours"]),
                            "unrecovered_shared_cost_usd": int(cl["shared_cost_usd"]),
                            "message": (
                                f"Dropping {rid} does not save {cl['shared_hours']}h (${cl['shared_cost_usd']:,}) on {cid} ({cl['name']}) "
                                f"because {rem} peer job(s) in that bundle stay above the cut line."
                            ),
                        }
                    )

        # Knock-on warnings when an excluded job sits on equipment connected to active above-line equipment or shared envelopes
        knock_on_warnings: list[dict[str, Any]] = []
        above_tags: set[str] = set()
        for rid in above_ids:
            it = by_id[rid]
            t = it.get("resolved_tag") or (it.get("proposal") or {}).get("tag")
            if t:
                above_tags.add(str(t))

        envs_by_tag: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for env in envelopes or []:
            for t in env.get("equipment_tags", []):
                envs_by_tag[str(t)].append(env)

        for rid in below_ids:
            if f_exc and rid not in f_exc:
                continue
            it = by_id[rid]
            tag = it.get("resolved_tag") or (it.get("proposal") or {}).get("tag")
            if not tag:
                continue
            topo = (equipment_adjacency or {}).get(str(tag), {"upstream": [], "downstream": []})
            neighbor_tags = sorted(
                {nb["tag"] for nb in topo.get("upstream", []) + topo.get("downstream", []) if nb["tag"] in above_tags and nb["tag"] != tag}
            )
            shared_env_ids = sorted(
                {
                    env["id"]
                    for env in envs_by_tag.get(str(tag), [])
                    if any(pt in above_tags and pt != tag for pt in env.get("equipment_tags", []))
                }
            )
            if neighbor_tags or shared_env_ids:
                parts = []
                if neighbor_tags:
                    parts.append(f"connected DEXPI equipment ({', '.join(neighbor_tags[:4])}) still has active TAR work")
                if shared_env_ids:
                    parts.append(f"shared isolation envelope {', '.join(shared_env_ids)} still requires full blinding")
                knock_on_warnings.append(
                    {
                        "request_id": rid,
                        "tag": str(tag),
                        "connected_above_tags": neighbor_tags,
                        "shared_envelope_ids": shared_env_ids,
                        "message": f"Cutting {rid} on {tag}: " + "; ".join(parts) + ".",
                    }
                )

        # Critical-path protection warnings (Enhancement #3: R-5101/R-5102 catalyst reload path + PPC LP LPO/day)
        critical_path_warnings: list[dict[str, Any]] = []
        for rid in below_ids:
            it = by_id[rid]
            if it.get("critical_path"):
                tag = it.get("resolved_tag") or (it.get("proposal") or {}).get("tag") or "Unit 5A"
                critical_path_warnings.append(
                    {
                        "request_id": rid,
                        "tag": str(tag),
                        "title": it.get("title", ""),
                        "lpo_usd_per_day": lpo_usd_per_day,
                        "message": (
                            f"Deferring critical-path scope {rid} ({it.get('title', '')}) on {tag} threatens the "
                            "R-5101/R-5102 catalyst reload window. "
                            + (f"The PPC LP estimates ${lpo_usd_per_day:,.2f}/day of lost profit opportunity."
                               if lpo_usd_per_day is not None else "Lost profit opportunity is not established.")
                        ),
                    }
                )

        # 2025 Phase 7 Lookback temporary repair expiry lock warnings (Enhancement #5)
        lookback_expiry_warnings: list[dict[str, Any]] = []
        for tr in temporary_repairs or []:
            rid = tr.get("request_id")
            if tr.get("status", "").startswith("open") and rid not in above_ids:
                lookback_expiry_warnings.append({
                    "request_id": rid, "tag": tr["tag"], "temp_repair_id": tr["repair_id"],
                    "repair_type": tr["repair_type"], "expiry": tr["expiry_target"],
                    "message": f"{rid} is outside this selection. Confirm which request will carry {tr['repair_id']}.",
                })

        # Per-item direct vs shared setup breakdown (ordered by cut-line rank)
        item_breakdowns: list[dict[str, Any]] = []
        for it in ordered:
            rid = it["request_id"]
            cids = clusters_of_req.get(rid, [])
            is_above = rid in above_set
            setup_uncl_h = sum(cluster_hours[cid] for cid in cids)
            setup_uncl_c = sum(cluster_cost[cid] for cid in cids)
            setup_bund_h = (
                round(sum(cluster_hours[cid] / max(1, active_in_cluster[cid]) for cid in cids), 1)
                if is_above and cids
                else 0.0
            )
            setup_bund_c = (
                int(round(sum(cluster_cost[cid] / max(1, active_in_cluster[cid]) for cid in cids)))
                if is_above and cids
                else 0
            )
            item_breakdowns.append(
                {
                    "request_id": rid,
                    "title": it.get("title", ""),
                    "resolved_tag": it.get("resolved_tag") or (it.get("proposal") or {}).get("tag"),
                    "source_group": it.get("source_group", ""),
                    "mandatory": bool(it.get("mandatory")),
                    "requires_downtime": bool(it.get("requires_downtime", True)),
                    "ript_score": int(it.get("ript_score", 0)),
                    "damage_mechanism": it.get("damage_mechanism", ""),
                    "rbi_tier": it.get("rbi_tier", "medium"),
                    "nii_candidate": bool(it.get("nii_candidate", False)),
                    "critical_path": bool(it.get("critical_path", False)),
                    "ifc_gate_status": it.get("ifc_gate_status", "n/a"),
                    "lookback_temp_repair_id": it.get("lookback_temp_repair_id"),
                    "prior_tar_2025_hours": int(it.get("prior_tar_2025_hours") or 0),
                    "direct_hours": direct_hours[rid],
                    "shared_setup_hours_unclustered": setup_uncl_h,
                    "shared_setup_hours_bundled": setup_bund_h,
                    "direct_cost_usd": direct_cost[rid],
                    "shared_setup_cost_unclustered_usd": setup_uncl_c,
                    "shared_setup_cost_bundled_usd": setup_bund_c,
                    "cluster_ids": cids,
                    "above_line": is_above,
                    "forced": "exclude" if rid in f_exc else ("include" if rid in f_inc else None),
                }
            )

        return {
            **summary,
            "budget_usd": int(budget_usd),
            "budget_mode": mode,
            "hours_target": eff_hours_target,
            "shortfall_usd": int(shortfall) if mode == "usd" else 0,
            "shortfall_hours": int(shortfall) if mode == "hours" else 0,
            "mandatory_cost_usd": int(mandatory_cost),
            "below_count": len(below_ids),
            "above_unclustered_cost_usd": int(above_unclustered),
            "shared_cost_saved_usd": int(shared_saved),
            "below_cost_usd": int(below_cost),
            "above_hours": int(above_hours),
            "below_hours": int(below_hours),
            "shared_setup_hours_unclustered": int(shared_setup_hours_unclustered),
            "setup_hours_saved": int(setup_hours_saved),
            "direct_cost_above_usd": int(direct_cost_above_usd),
            "shared_setup_cost_unclustered_usd": int(shared_setup_cost_unclustered_usd),
            "setup_cost_saved_usd": int(setup_cost_saved_usd),
            "craft_caps_hours": dict(CRAFT_CAPACITY_HOURS),
            "craft_bottlenecks": craft_bottlenecks,
            "force_include_ids": sorted(f_inc),
            "force_exclude_ids": sorted(f_exc),
            "broken_bundle_warnings": broken_bundle_warnings,
            "knock_on_warnings": knock_on_warnings,
            "critical_path_warnings": critical_path_warnings,
            "lookback_expiry_warnings": lookback_expiry_warnings,
            "mandatory_override_warnings": omitted + mandatory_override_warnings,
            "item_breakdowns": item_breakdowns,
            "below_ids": below_ids,
        }

    return evaluate
