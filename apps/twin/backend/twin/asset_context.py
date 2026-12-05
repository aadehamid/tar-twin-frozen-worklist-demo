"""Synthetic Pearland Refinery A Unit 5A (510-series) asset context, Norms benchmarks,
2025 Phase 7 temporary repairs, API 571 damage mechanisms, and DEXPI knock-on impact.
"""

from __future__ import annotations

from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from twin.plant_loader import parse_dexpi_sheets
from twin.upstream_paths import resolve_dexpi_svg_dir, resolve_dexpi_xml_dir

# 100% synthetic Unit 5A Phase 7 lookback temporary repairs installed between TAR-5A-2025 and TAR-5A-2028.
SYNTHETIC_TEMPORARY_REPAIRS: list[dict[str, Any]] = [
    {
        "repair_id": "TR-510-01",
        "tag": "510-P-0412",
        "parent_equipment": "E-5101C",
        "area": "510-C",
        "installed_date": "2026-07-18",
        "repair_type": "Engineered leak clamp (ASME PCC-2)",
        "expiry_target": "TAR-5A-2028 (mandatory permanent fix)",
        "summary": "Temporary engineered leak clamp on high-temperature transfer line 510-P-0412 near E-5101C; requires permanent 10-inch alloy spool replacement in 2028 TAR.",
        "status": "open_temp_repair",
        "source_document": "lookback-2025-unit5a-phase7.pdf",
        "provenance": "SYNTHETIC",
    },
    {
        "repair_id": "TR-510-02",
        "tag": "E-5101B",
        "parent_equipment": "E-5101B",
        "area": "510-C",
        "installed_date": "2026-08-14",
        "repair_type": "Engineered flange leak clamp",
        "expiry_target": "TAR-5A-2028 (mandatory permanent fix)",
        "summary": "Bolted injection clamp on E-5101B shell-side inlet flange weep; requires permanent gasket face machining and stud replacement during 2028 TAR.",
        "status": "open_temp_repair",
        "source_document": "lookback-2025-unit5a-phase7.pdf",
        "provenance": "SYNTHETIC",
    },
    {
        "repair_id": "TR-510-03",
        "tag": "E-5104",
        "parent_equipment": "E-5104",
        "area": "510-C",
        "installed_date": "2026-11-03",
        "repair_type": "Tube plug cluster (temporary)",
        "expiry_target": "TAR-5A-2028",
        "summary": "Sixteen leaking tubes plugged during short pit-stop; bundle heat-transfer duty down 7% and scheduled for full retube/bundle pull in TAR.",
        "status": "open_temp_repair",
        "source_document": "lookback-2025-unit5a-phase7.pdf",
        "provenance": "SYNTHETIC",
    },
    {
        "repair_id": "TR-510-04",
        "tag": "H-5101",
        "parent_equipment": "H-5101",
        "area": "510-D",
        "installed_date": "2027-02-19",
        "repair_type": "Refractory patch & skin thermocouple band",
        "expiry_target": "TAR-5A-2028",
        "summary": "Temporary refractory hot-spot patch on convection wall north panel with external IR monitoring until TAR decoke and refractory rebuild.",
        "status": "open_temp_repair",
        "source_document": "lookback-2025-unit5a-phase7.pdf",
        "provenance": "SYNTHETIC",
    },
    {
        "repair_id": "TR-510-05",
        "tag": "C-5101",
        "parent_equipment": "C-5101",
        "area": "510-G",
        "installed_date": "2027-01-11",
        "repair_type": "Deferred tray clip & engineered weld box clamp",
        "expiry_target": "TAR-5A-2028 (mandatory permanent fix)",
        "summary": "Deferred tray hold-down clip from 2025 lookback plus temporary enclosure clamp on stripper overhead reflux nozzle thermowell weld; permanent replacement required in 2028 TAR.",
        "status": "open_temp_repair",
        "source_document": "lookback-2025-unit5a-phase7.pdf",
        "provenance": "SYNTHETIC",
    },
    {
        "repair_id": "TR-510-06",
        "tag": "D-5102",
        "parent_equipment": "D-5102",
        "area": "510-E",
        "installed_date": "2026-05-22",
        "repair_type": "Composite wrap (ASME PCC-2)",
        "expiry_target": "TAR-5A-2028",
        "summary": "Carbon-fiber composite wrap on cold high-pressure separator boot drain piping due to localized NH4HS sour-water thinning; replace spool in TAR.",
        "status": "open_temp_repair",
        "source_document": "lookback-2025-unit5a-phase7.pdf",
        "provenance": "SYNTHETIC",
    },
    {
        "repair_id": "TR-510-07",
        "tag": "K-5101",
        "parent_equipment": "K-5101",
        "area": "510-F",
        "installed_date": "2027-03-09",
        "repair_type": "Temporary interstage drain clamp",
        "expiry_target": "TAR-5A-2028",
        "summary": "Low-pressure saddle clamp on recycle compressor suction knock-out drain valve body; permanent valve body replacement queued for TAR.",
        "status": "open_temp_repair",
        "source_document": "lookback-2025-unit5a-phase7.pdf",
        "provenance": "SYNTHETIC",
    },
    {
        "repair_id": "TR-510-08",
        "tag": "A-5101",
        "parent_equipment": "A-5101",
        "area": "510-E",
        "installed_date": "2026-10-17",
        "repair_type": "Header box temporary gasket seal injection",
        "expiry_target": "TAR-5A-2028",
        "summary": "Compound injection on effluent air cooler Bay 2 plug-sheet leak; permanent plug re-tapping and hydrotest required during 2028 TAR.",
        "status": "open_temp_repair",
        "source_document": "lookback-2025-unit5a-phase7.pdf",
        "provenance": "SYNTHETIC",
    },
]

API571_BY_TAG: dict[str, dict[str, Any]] = {
    "R-5101": {"mechanism": "API 571 HTHA (Nelson curve) & catalyst crusting", "rbi_tier": "High", "nii_candidate": False},
    "R-5102": {"mechanism": "API 571 HTHA (Nelson curve) & interbed thermal fatigue", "rbi_tier": "High", "nii_candidate": False},
    "H-5101": {"mechanism": "API 571 High-temp sulfidation & radiant coil coking", "rbi_tier": "High", "nii_candidate": False},
    "E-5101A": {"mechanism": "API 571 High-temp sulfidation & Ebert-Panchal fouling", "rbi_tier": "High", "nii_candidate": False},
    "E-5101B": {"mechanism": "API 571 High-temp sulfidation & flange gasket creep", "rbi_tier": "High", "nii_candidate": False},
    "E-5101C": {"mechanism": "API 571 High-temp sulfidation & H2/H2S hot corrosion", "rbi_tier": "High", "nii_candidate": False},
    "A-5101": {"mechanism": "API 571 NH4HS ammonium bisulfide erosion-corrosion", "rbi_tier": "High", "nii_candidate": False},
    "E-5102": {"mechanism": "API 571 NH4HS & cooling-water under-deposit corrosion", "rbi_tier": "Medium-High", "nii_candidate": False},
    "D-5102": {"mechanism": "API 571 NH4HS sour-water & wet H2S HIC/SOHIC", "rbi_tier": "High", "nii_candidate": False},
    "C-5102": {"mechanism": "API 571 Amine stress corrosion cracking (ASCC)", "rbi_tier": "High", "nii_candidate": False},
    "C-5101": {"mechanism": "API 571 Wet H2S overhead corrosion & tray uplift wear", "rbi_tier": "High", "nii_candidate": False},
    "D-5105": {"mechanism": "API 571 Mild wet-H2S vapor space corrosion (NII PAUT eligible)", "rbi_tier": "Medium", "nii_candidate": True},
}

NORMS_BY_CLASS: dict[str, list[dict[str, Any]]] = {
    "exchanger": [
        {"task": "Bundle pull, hydroblast, and re-insert (TEMA AES/BEU)", "norm_hours": 420, "primary_craft": "boilermaker", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
        {"task": "Channel head & shell flange blinding/unblinding", "norm_hours": 110, "primary_craft": "pipefitter", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
        {"task": "Eddy-current tube inspection (full bundle)", "norm_hours": 64, "primary_craft": "inspector_nde", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
    ],
    "reactor": [
        {"task": "Catalyst unload/reload and dense-loading supervision (WM-3 EOR)", "norm_hours": 1480, "primary_craft": "catalyst_specialist", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
        {"task": "Internal distributor tray removal & quench box inspection", "norm_hours": 520, "primary_craft": "boilermaker", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
    ],
    "heater": [
        {"task": "Pigging / mechanical decoke (2-pass radiant coils)", "norm_hours": 680, "primary_craft": "boilermaker", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
        {"task": "Convection & radiant tube UT thickness + refractory repair", "norm_hours": 340, "primary_craft": "inspector_nde", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
    ],
    "column": [
        {"task": "Tower blind, steam-out, manway open, and tray wash/inspection", "norm_hours": 540, "primary_craft": "boilermaker", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
        {"task": "Overhead condenser & reflux nozzle NDE", "norm_hours": 160, "primary_craft": "inspector_nde", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
    ],
    "vessel": [
        {"task": "Confined-space entry, internal clean, and API 510 inspection", "norm_hours": 290, "primary_craft": "boilermaker", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
        {"task": "Boot level-bridle and nozzle NDE verification", "norm_hours": 95, "primary_craft": "inspector_nde", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
    ],
    "pump": [
        {"task": "API 610 mechanical seal, bearing housing, and laser alignment", "norm_hours": 145, "primary_craft": "millwright", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
        {"task": "Suction/discharge spool & strainer clean", "norm_hours": 55, "primary_craft": "pipefitter", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
    ],
    "compressor": [
        {"task": "Dry-gas seal, rotor bearings, and alignment overhaul", "norm_hours": 410, "primary_craft": "millwright", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
        {"task": "Pulsation dampener & suction piping NDE", "norm_hours": 120, "primary_craft": "inspector_nde", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
    ],
    "turbine": [
        {"task": "Steam turbine governor valve, trip-throttle, and bearing overhaul", "norm_hours": 320, "primary_craft": "millwright", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
    ],
    "air_cooler": [
        {"task": "Fin-fan bank wash, NH4HS plug-sheet leak test, and fan balance", "norm_hours": 260, "primary_craft": "boilermaker", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
    ],
    "filter": [
        {"task": "Filter basket changeout, cover gasket, and internal inspection", "norm_hours": 75, "primary_craft": "pipefitter", "basis": "Synthetic Pearland SITE-REF-A Norms v2027"},
    ],
}


def build_equipment_adjacency(scenario_dir: Path) -> dict[str, dict[str, list[dict[str, str]]]]:
    """Trace directed DEXPI piping edges from every equipment tag to immediate upstream/downstream equipment."""
    dexpi_dir = resolve_dexpi_xml_dir(scenario_dir)
    if not dexpi_dir.is_dir():
        return {}
    parsed = parse_dexpi_sheets(dexpi_dir, svg_dir=resolve_dexpi_svg_dir(scenario_dir))
    dexpi_eq = parsed["dexpi_eq"]
    nozzles_by_eq = parsed["nozzles_by_eq"]
    pipe_edges = parsed["pipe_edges"]

    owner_eq: dict[str, str] = {}
    for tag, nzs in nozzles_by_eq.items():
        eq_key = f"eq:{tag}"
        owner_eq[eq_key] = tag
        for nz in nzs:
            owner_eq[nz["key"]] = tag

    fwd: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    rev: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for edge in pipe_edges:
        u = edge["from"]
        v = edge["to"]
        line_no = edge.get("line_number", "")
        sheet = edge.get("sheet", "")
        fwd[u].append((v, line_no, sheet))
        rev[v].append((u, line_no, sheet))

    def _walk(start_tag: str, graph: dict[str, list[tuple[str, str, str]]]) -> list[dict[str, str]]:
        starts = [f"eq:{start_tag}"] + [nz["key"] for nz in nozzles_by_eq.get(start_tag, [])]
        visited: set[str] = set(starts)
        q: deque[tuple[str, str, str]] = deque((s, "", "") for s in starts)
        found: dict[str, dict[str, str]] = {}
        while q:
            cur, first_line, first_sheet = q.popleft()
            for nxt, line_no, sheet in graph.get(cur, ()):
                use_line = first_line or line_no
                use_sheet = first_sheet or sheet
                hit_tag = owner_eq.get(nxt)
                if hit_tag is not None:
                    if hit_tag != start_tag and hit_tag not in found:
                        found[hit_tag] = {
                            "tag": hit_tag,
                            "line_number": use_line,
                            "sheet": dexpi_eq.get(hit_tag, {}).get("sheet", use_sheet),
                        }
                    continue
                if nxt not in visited:
                    visited.add(nxt)
                    q.append((nxt, use_line, use_sheet))
        return sorted(found.values(), key=lambda x: x["tag"])

    adjacency: dict[str, dict[str, list[dict[str, str]]]] = {}
    for tag in sorted(dexpi_eq):
        adjacency[tag] = {
            "upstream": _walk(tag, rev),
            "downstream": _walk(tag, fwd),
        }
    return adjacency


def _requests_for_tag(scope_items: list[dict[str, Any]], tag: str) -> list[dict[str, Any]]:
    hits = []
    for it in scope_items:
        if it.get("status") in {"deleted", "rejected", "screened_out"}:
            continue
        resolved = it.get("resolved_tag")
        prop_tag = (it.get("proposal") or {}).get("tag")
        if resolved == tag or (resolved is None and prop_tag == tag):
            hits.append(it)
    return hits


def compute_equipment_knock_on_impact(
    *,
    tag: str,
    equipment_detail: dict[str, Any],
    envelopes: list[dict[str, Any]],
    scope_items: list[dict[str, Any]],
    clusters_payload: dict[str, Any],
    adjacency: dict[str, dict[str, list[dict[str, str]]]],
) -> dict[str, Any]:
    """Build upstream/downstream and shared isolation/cluster knock-on impact for a selected equipment tag."""
    topo = adjacency.get(tag, {"upstream": [], "downstream": []})
    upstream_tags = []
    for nb in topo["upstream"]:
        nb_reqs = _requests_for_tag(scope_items, nb["tag"])
        upstream_tags.append(
            {
                **nb,
                "active_request_count": len(nb_reqs),
                "active_request_ids": [r["request_id"] for r in nb_reqs],
                "total_hours": sum(int(r.get("estimate_hours", 0)) for r in nb_reqs),
            }
        )

    downstream_tags = []
    for nb in topo["downstream"]:
        nb_reqs = _requests_for_tag(scope_items, nb["tag"])
        downstream_tags.append(
            {
                **nb,
                "active_request_count": len(nb_reqs),
                "active_request_ids": [r["request_id"] for r in nb_reqs],
                "total_hours": sum(int(r.get("estimate_hours", 0)) for r in nb_reqs),
            }
        )

    shared_envelopes = []
    for env in envelopes:
        eq_tags = list(env.get("equipment_tags", []))
        if tag in eq_tags:
            peers = [t for t in eq_tags if t != tag]
            peer_req_ids = sorted(
                {r["request_id"] for p in peers for r in _requests_for_tag(scope_items, p)}
            )
            shared_envelopes.append(
                {
                    "id": env["id"],
                    "name": env.get("name", env["id"]),
                    "peer_equipment_tags": peers,
                    "peer_request_ids": peer_req_ids,
                    "boundary_valve_count": len(env.get("boundary_valves", [])),
                }
            )

    all_clusters = (
        clusters_payload.get("scaffold_clusters", [])
        + clusters_payload.get("isolation_clusters", [])
        + clusters_payload.get("access_clusters", [])
    )
    shared_clusters = []
    for cl in all_clusters:
        if tag in cl.get("equipment_tags", []):
            shared_clusters.append(
                {
                    "id": cl["id"],
                    "type": cl["type"],
                    "name": cl["name"],
                    "shared_hours": int(cl.get("shared_hours", 0)),
                    "shared_cost_usd": int(cl.get("shared_cost_usd", 0)),
                    "request_count": len(cl.get("request_ids", [])),
                    "request_ids": list(cl.get("request_ids", [])),
                }
            )

    tag_reqs = _requests_for_tag(scope_items, tag)
    up_names = ", ".join(u["tag"] for u in upstream_tags[:4]) or "unit battery limit"
    dn_names = ", ".join(d["tag"] for d in downstream_tags[:4]) or "unit battery limit"
    env_clause = (
        f"Shares isolation envelope {', '.join(e['id'] for e in shared_envelopes)} with "
        f"{sum(len(e['peer_request_ids']) for e in shared_envelopes)} peer work requests."
        if shared_envelopes
        else "No shared isolation envelope peers."
    )
    cluster_clause = (
        f"Cutting {tag} alone will not save shared setup on {', '.join(c['id'] for c in shared_clusters[:3])} while peer jobs remain active."
        if shared_clusters
        else f"No shared scaffold or crane cluster lock-in on {tag}."
    )
    summary = (
        f"{tag} ({equipment_detail.get('description', '')}) receives flow from {up_names} and feeds {dn_names}. "
        f"{env_clause} {cluster_clause}"
    )

    return {
        "tag": tag,
        "description": equipment_detail.get("description", ""),
        "area": equipment_detail.get("area", ""),
        "sheet": equipment_detail.get("sheet", ""),
        "upstream_tags": upstream_tags,
        "downstream_tags": downstream_tags,
        "shared_envelopes": shared_envelopes,
        "shared_clusters": shared_clusters,
        "active_requests_on_tag": [
            {
                "request_id": r["request_id"],
                "title": r["title"],
                "estimate_hours": r["estimate_hours"],
                "estimate_cost_usd": r["estimate_cost_usd"],
                "mandatory": r["mandatory"],
                "ript_score": r["ript_score"],
            }
            for r in tag_reqs
        ],
        "knock_on_summary": summary,
    }


def list_temporary_repairs(scope_items: list[dict[str, Any]], q: str = "") -> list[dict[str, Any]]:
    """Return searchable 2025 Phase 7 lookback temporary-repair register enriched with covering work requests."""
    needle = q.strip().lower()
    out = []
    for tr in SYNTHETIC_TEMPORARY_REPAIRS:
        haystack = f"{tr['repair_id']} {tr['tag']} {tr.get('parent_equipment', '')} {tr['area']} {tr['repair_type']} {tr['summary']} {tr['status']}".lower()
        if needle and needle not in haystack:
            continue
        reqs = _requests_for_tag(scope_items, tr["tag"])
        if not reqs:
            reqs = [
                it for it in scope_items
                if it.get("status") not in {"deleted", "rejected", "screened_out"}
                and it.get("lookback_temp_repair_id") == tr["repair_id"]
            ]
        out.append(
            {
                **tr,
                "covered_by_request_ids": [r["request_id"] for r in reqs],
                "covered": len(reqs) > 0,
            }
        )
    return out


def build_asset_context(
    *,
    tag: str,
    equipment_detail: dict[str, Any],
    scope_items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Return synthetic prior 2025 TAR history, Norms man-hour benchmarks, API 571 RBSR, and Phase 7 temp repairs."""
    eq_class = str(equipment_detail.get("equipment_class", "vessel")).lower()
    norms = NORMS_BY_CLASS.get(eq_class, NORMS_BY_CLASS["vessel"])
    temp_repairs = [
        t for t in list_temporary_repairs(scope_items)
        if t["tag"] == tag or t.get("parent_equipment") == tag
    ]
    active_reqs = _requests_for_tag(scope_items, tag)

    base_norm = norms[0]["norm_hours"] if norms else 200
    est_2025 = int(round(base_norm * 0.92))
    actual_2025 = int(round(base_norm * (1.14 if temp_repairs else 1.04)))
    variance_pct = round(((actual_2025 - est_2025) / max(1, est_2025)) * 100.0, 1)

    prior_tar_history = [
        {
            "tar_event": "TAR-5A-2025",
            "work_summary": f"2025 scheduled turnaround execution on {tag} ({equipment_detail.get('description', eq_class)})",
            "estimated_hours": est_2025,
            "actual_hours": actual_2025,
            "variance_pct": variance_pct,
            "lesson_learned": (
                f"Flange stud galling and corrosion findings added {actual_2025 - est_2025} hours; pre-stage replacement bolting and bundle/scaffold access early."
                if temp_repairs
                else f"Executed within {variance_pct}% of estimate when blinding and scaffold were shared across area {equipment_detail.get('area', '510')}."
            ),
        }
    ]

    api571 = API571_BY_TAG.get(tag)
    condition_grade = "C - Watch (open temporary repair)" if temp_repairs else "B - Normal turnaround maintenance"
    inspection_summary = {
        "condition_grade": condition_grade,
        "rbi_risk_tier": (
            api571["rbi_tier"]
            if api571
            else ("High" if temp_repairs or eq_class in {"reactor", "heater", "exchanger"} else "Medium")
        ),
        "last_inspection_date": "2027-04-12" if temp_repairs else "2026-10-08",
        "corrosion_mechanism": (
            api571["mechanism"]
            if api571
            else (
                "API 571 Ammonium bisulfide / sour-water thinning and high-temp sulfidation"
                if eq_class in {"exchanger", "heater", "column", "vessel", "reactor"}
                else "API 571 Mechanical wear and cyclic thermal fatigue"
            )
        ),
        "nii_candidate": bool(api571["nii_candidate"]) if api571 else False,
        "remaining_life_years": 3.5 if temp_repairs else 9.0,
        "statutory_window_due": "2028-Q4 TAR-5A-2028 window",
    }

    planned_days = max(2.0, round(est_2025 / 96.0, 1))
    actual_days = round(planned_days * (1.2 if temp_repairs else 1.05), 1)
    critical_float = 0.0 if eq_class in {"reactor", "heater", "column"} or temp_repairs else 1.5
    p6_schedule_history = {
        "provenance": "SYNTHETIC",
        "prior_tar": "TAR-5A-2025",
        "activity_id": f"P6-5A-{tag.replace('-', '')}",
        "wbs_phase": "Mechanical Execution & Inspection",
        "planned_duration_days": planned_days,
        "actual_duration_days": actual_days,
        "total_float_days": critical_float,
        "critical_path": critical_float <= 0.5,
        "note": (
            f"Ran {round(actual_days - planned_days, 1)}d over P6 baseline in 2025 due to discovery findings; float was {critical_float}d."
            if actual_days > planned_days
            else f"Finished on P6 baseline ({actual_days}d) with {critical_float}d float."
        ),
    }

    blended_rate = 235
    epcc_est_usd = int(est_2025 * blended_rate)
    epcc_act_usd = int(actual_2025 * blended_rate)
    epcc_var_pct = round(((epcc_act_usd - epcc_est_usd) / max(1, epcc_est_usd)) * 100.0, 1)
    epcc_cost_history = {
        "provenance": "SYNTHETIC",
        "prior_tar": "TAR-5A-2025",
        "cost_code": f"EPCC-5A-{str(equipment_detail.get('area', '510')).replace('-', '')}",
        "estimated_cost_usd": epcc_est_usd,
        "actual_cost_usd": epcc_act_usd,
        "actual_hours": actual_2025,
        "variance_pct": epcc_var_pct,
        "variance_driver": (
            "Unplanned bolting/corrosion repair plus extra scaffold hold days"
            if temp_repairs
            else "Minor craft overtime offset by shared area setup"
        ),
    }

    return {
        "tag": tag,
        "description": equipment_detail.get("description", ""),
        "equipment_class": eq_class,
        "area": equipment_detail.get("area", ""),
        "sheet": equipment_detail.get("sheet", ""),
        "operating_pressure_barg": equipment_detail.get("operating_pressure_barg"),
        "operating_temp_c": equipment_detail.get("operating_temp_c"),
        "provenance": "SYNTHETIC",
        "prior_tar_history": prior_tar_history,
        "p6_schedule_history": p6_schedule_history,
        "epcc_cost_history": epcc_cost_history,
        "norms_benchmarks": norms,
        "inspection_summary": inspection_summary,
        "temporary_repairs": temp_repairs,
        "active_request_count": len(active_reqs),
        "active_total_hours": sum(int(r.get("estimate_hours", 0)) for r in active_reqs),
        "active_total_cost_usd": sum(int(r.get("estimate_cost_usd", 0)) for r in active_reqs),
    }
