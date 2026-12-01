"""Cluster computation (scaffold, isolation, access), duplicate pairs, and RIPT cut-line optimizer.

Implements docs/design.md section 5.5 and docs/verification.md section 3 (including BOTH halves of the
shared-cost invariant from docs/spikes/bend-cost.md).
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any


def compute_clustered_cost(
    jobs: list[tuple[int, str | None]],
    cluster_shared_costs: dict[str, int],
) -> tuple[int, int]:
    """Return (total_clustered_cost, shared_cost_component) counting each active cluster's shared cost once."""
    direct_sum = sum(int(direct) for direct, _ in jobs)
    active_clusters = {cid for _, cid in jobs if cid is not None and cid in cluster_shared_costs}
    shared_sum = sum(int(cluster_shared_costs[cid]) for cid in active_clusters)
    return direct_sum + shared_sum, shared_sum


def compute_clusters_and_duplicates(
    *,
    scope_items: list[dict[str, Any]],
    scenario_dir: Path,
) -> dict[str, Any]:
    """Map active scope items into the 7 scaffold, 6 isolation, and 3 access clusters + 9 duplicate pairs."""
    cd_doc = json.loads((scenario_dir / "clusters-and-duplicates.json").read_text(encoding="utf-8"))
    by_id = {it["request_id"]: it for it in scope_items}
    active_items = [it for it in scope_items if it.get("status") not in {"deleted", "rejected", "screened_out"}]

    def _by_tag(tags: set[str]) -> list[str]:
        hits = []
        for it in active_items:
            resolved = it.get("resolved_tag")
            prop_tag = (it.get("proposal") or {}).get("tag")
            if resolved in tags or (resolved is None and prop_tag in tags):
                hits.append(it["request_id"])
        return sorted(hits)

    scaffold_clusters = []
    for cl in cd_doc["scaffold_clusters"]:
        req_ids = [rid for rid in cl.get("request_ids", []) if rid in by_id] or _by_tag(set(cl["equipment_tags"]))
        scaffold_clusters.append(
            {
                "id": cl["id"],
                "type": "scaffold",
                "name": cl["name"],
                "area": cl["area"],
                "equipment_tags": cl["equipment_tags"],
                "request_ids": req_ids,
                "shared_hours": int(cl["shared_hours"]),
                "shared_cost_usd": int(cl["shared_cost_usd"]),
            }
        )

    isolation_clusters = []
    for cl in cd_doc["isolation_clusters"]:
        req_ids = [rid for rid in cl.get("request_ids", []) if rid in by_id] or _by_tag(set(cl["equipment_tags"]))
        isolation_clusters.append(
            {
                "id": cl["id"],
                "type": "isolation",
                "name": cl["name"],
                "equipment_tags": cl["equipment_tags"],
                "boundary_valve_count": int(cl.get("boundary_valve_count", len(cl.get("boundary_valves", [])))),
                "request_ids": req_ids,
                "shared_hours": int(cl["shared_hours"]),
                "shared_cost_usd": int(cl["shared_cost_usd"]),
            }
        )

    access_clusters = []
    for cl in cd_doc["access_clusters"]:
        req_ids = [rid for rid in cl.get("request_ids", []) if rid in by_id] or _by_tag(set(cl["equipment_tags"]))
        access_clusters.append(
            {
                "id": cl["id"],
                "type": "access",
                "name": cl["name"],
                "area": cl.get("area", ""),
                "equipment_tags": cl["equipment_tags"],
                "request_ids": req_ids,
                "shared_hours": int(cl["shared_hours"]),
                "shared_cost_usd": int(cl["shared_cost_usd"]),
            }
        )

    duplicate_pairs = []
    for pair in cd_doc["duplicate_pairs"]:
        rids = [rid for rid in pair["request_ids"] if rid in by_id]
        overlap_hrs = int(pair.get("overlap_hours", min((by_id[r]["estimate_hours"] for r in rids), default=0)))
        overlap_cost = int(pair.get("overlap_cost_usd", min((by_id[r]["estimate_cost_usd"] for r in rids), default=0)))
        duplicate_pairs.append(
            {
                "id": pair["id"],
                "equipment_tag": pair["equipment_tag"],
                "request_ids": rids,
                "source_groups": [by_id[r]["source_group"] for r in rids],
                "overlap_hours": overlap_hrs,
                "overlap_cost_usd": overlap_cost,
                "reason": pair.get("reason", ""),
                "titles": [by_id[r]["title"] for r in rids],
            }
        )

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
    lpo_usd_per_day: int = 1_979_059,
) -> dict[str, Any]:
    """Rank active scope by USD or man-hours with craft bottlenecks, set-based what-if toggles, and direct vs shared setup breakdown."""
    mode = "hours" if budget_mode == "hours" else "usd"
    eff_hours_target = int(hours_target) if hours_target is not None else 45000
    f_inc = set(force_include_ids or [])
    f_exc = set(force_exclude_ids or [])

    active = [it for it in scope_items if it.get("status") not in {"deleted", "rejected", "screened_out"}]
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

        mandatory_items = [it for it in ordered if it.get("mandatory")]
        discretionary_items = [it for it in ordered if not it.get("mandatory")]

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
        if not f_exc and len(broken_bundle_warnings) >= 12:
            break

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

    check_below = [rid for rid in below_ids if (rid in f_exc if f_exc else True)][:15]
    for rid in check_below:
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
                    "lpo_usd_per_day": int(lpo_usd_per_day),
                    "message": (
                        f"Deferring critical-path scope {rid} ({it.get('title', '')}) on {tag} threatens the "
                        f"R-5101/R-5102 catalyst reload window; each day of slip exposes ${int(lpo_usd_per_day):,}/day "
                        "in PPC LP lost profit opportunity."
                    ),
                }
            )

    # 2025 Phase 7 Lookback temporary repair expiry lock warnings (Enhancement #5)
    open_tr_by_id: dict[str, dict[str, Any]] = {}
    open_tr_by_tag: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for tr in temporary_repairs or []:
        st = str(tr.get("status", ""))
        if st.startswith("open"):
            tr_id_key = str(tr.get("repair_id") or tr.get("id") or "")
            if tr_id_key:
                open_tr_by_id[tr_id_key] = tr
            open_tr_by_tag[str(tr["tag"])].append(tr)
            if tr.get("parent_equipment") and tr["parent_equipment"] != tr["tag"]:
                open_tr_by_tag[str(tr["parent_equipment"])].append(tr)

    lookback_expiry_warnings: list[dict[str, Any]] = []
    for rid in below_ids:
        it = by_id[rid]
        tag = str(it.get("resolved_tag") or (it.get("proposal") or {}).get("tag") or "")
        tr_id = it.get("lookback_temp_repair_id")
        matched_tr = open_tr_by_id.get(str(tr_id)) if tr_id else None
        if matched_tr is None and tag and tag in open_tr_by_tag and it.get("driver") in {"inspection", "reliability", "regulatory"}:
            cand_tr = open_tr_by_tag[tag][0]
            cand_tr_id = str(cand_tr.get("repair_id") or cand_tr.get("id") or "")
            covered_above = any(
                (by_id[arid].get("lookback_temp_repair_id") == cand_tr_id)
                or (
                    (by_id[arid].get("resolved_tag") or (by_id[arid].get("proposal") or {}).get("tag")) == tag
                    and by_id[arid].get("driver") in {"inspection", "reliability", "regulatory"}
                )
                for arid in above_ids
            )
            if not covered_above:
                matched_tr = cand_tr
        if matched_tr is not None:
            m_tr_id = str(matched_tr.get("repair_id") or matched_tr.get("id") or "")
            m_exp = str(matched_tr.get("expiry_target") or matched_tr.get("expiry") or "TAR-5A-2028")
            lookback_expiry_warnings.append(
                {
                    "request_id": rid,
                    "tag": tag or str(matched_tr.get("tag", "")),
                    "temp_repair_id": m_tr_id,
                    "repair_type": str(matched_tr.get("repair_type", "")),
                    "expiry": m_exp,
                    "message": (
                        f"Cutting {rid} on {tag or matched_tr['tag']} leaves 2025 Phase 7 Lookback temporary repair "
                        f"{m_tr_id} ({matched_tr.get('repair_type', '')}) unresolved past its "
                        f"{m_exp} expiry lock."
                    ),
                }
            )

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
        "budget_usd": int(budget_usd),
        "budget_mode": mode,
        "hours_target": eff_hours_target,
        "feasible": feasible,
        "shortfall_usd": int(shortfall) if mode == "usd" else 0,
        "shortfall_hours": int(shortfall) if mode == "hours" else 0,
        "mandatory_cost_usd": int(mandatory_cost),
        "above_count": len(above_ids),
        "below_count": len(below_ids),
        "above_cost_usd": int(running_cost),
        "above_unclustered_cost_usd": int(above_unclustered),
        "shared_cost_saved_usd": int(shared_saved),
        "below_cost_usd": int(below_cost),
        "above_hours": int(above_hours),
        "above_total_hours": int(above_total_hours),
        "below_hours": int(below_hours),
        "direct_hours_above": int(direct_hours_above),
        "shared_setup_hours_unclustered": int(shared_setup_hours_unclustered),
        "shared_setup_hours_clustered": int(shared_setup_hours_clustered),
        "setup_hours_saved": int(setup_hours_saved),
        "direct_cost_above_usd": int(direct_cost_above_usd),
        "shared_setup_cost_unclustered_usd": int(shared_setup_cost_unclustered_usd),
        "shared_setup_cost_clustered_usd": int(shared_setup_cost_clustered_usd),
        "setup_cost_saved_usd": int(setup_cost_saved_usd),
        "craft_hours_above": dict(craft_hours_above),
        "craft_caps_hours": dict(CRAFT_CAPACITY_HOURS),
        "craft_bottlenecks": craft_bottlenecks,
        "force_include_ids": sorted(f_inc),
        "force_exclude_ids": sorted(f_exc),
        "set_delta_hours": int(above_total_hours - base_res[6]),
        "set_delta_cost_usd": int(running_cost - base_res[3]),
        "broken_bundle_warnings": broken_bundle_warnings,
        "knock_on_warnings": knock_on_warnings,
        "critical_path_warnings": critical_path_warnings,
        "lookback_expiry_warnings": lookback_expiry_warnings,
        "mandatory_override_warnings": mandatory_override_warnings,
        "item_breakdowns": item_breakdowns,
        "active_clusters": sorted(paid_clusters),
        "above_ids": above_ids,
        "below_ids": below_ids,
    }
