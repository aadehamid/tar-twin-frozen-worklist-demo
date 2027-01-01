"""Slice A2: Positive-isolation graph verification, child-scope cascades, EngineeringBasis, DeferralAssessment & MOC."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from twin.asset_context import list_temporary_repairs
from twin.telemetry_iow import OtHistorianClient, VALID_MONTH_LABELS
from twin.unit5a_history import ASSUMPTION

WorkTypeKey = Literal[
    "bundle_pull",
    "catalyst_reload",
    "heater_repair",
    "column_entry",
    "vessel_inspection",
    "compressor_overhaul",
    "psv_recert",
    "general_mechanical",
]

SAFETY_ADVISORY_LABEL = "graph-derived candidate isolation envelope"

_CASCADE_NORMS: dict[str, dict[str, tuple[str, float, str]]] = {
    "catalyst_reload": {
        "scaffold": ("scaffolder", 96.0, "Multi-level reactor head and manway access deck"),
        "insulation": ("insulator", 64.0, "Strip and reinstall reactor head/nozzle mineral wool"),
        "blinding": ("pipefitter", 12.0, "Install/verify/remove positive isolation blinds per boundary valve"),
        "nde": ("inspector", 72.0, "Internal shear-wave UT / HTHA verification on reactor shell welds"),
        "asme_pcc1_bolting": ("boilermaker", 48.0, "ASME PCC-1 controlled hydraulic torque and tensioning on reactor closure"),
    },
    "bundle_pull": {
        "scaffold": ("scaffolder", 64.0, "Channel/shell access and pull-rigging platform"),
        "insulation": ("insulator", 40.0, "Remove/reinstall exchanger channel and shell flange insulation"),
        "blinding": ("pipefitter", 8.0, "Install/remove positive isolation blinds across exchanger boundary valves"),
        "nde": ("inspector", 44.0, "IRIS / eddy-current tube inspection and shell nozzle UT"),
        "asme_pcc1_bolting": ("boilermaker", 36.0, "ASME PCC-1 star-pattern flange bolt-up with Inconel 625 gaskets"),
    },
    "heater_repair": {
        "scaffold": ("scaffolder", 110.0, "Radiant firebox interior scaffold and convection deck"),
        "insulation": ("insulator", 52.0, "Refractory/insulation strip at radiant return bends"),
        "blinding": ("pipefitter", 10.0, "Process coil and fuel-gas double-block positive blinding"),
        "nde": ("inspector", 68.0, "Smart-pig UT, PMI, and PWHT weld radiography on P91 coils"),
        "asme_pcc1_bolting": ("boilermaker", 32.0, "ASME PCC-1 crossover and terminal flange closure"),
    },
    "column_entry": {
        "scaffold": ("scaffolder", 88.0, "Column manway landings and top-tray internal platform"),
        "insulation": ("insulator", 48.0, "Strip/reinstall manway and overhead nozzle insulation"),
        "blinding": ("pipefitter", 9.0, "Install/remove overhead, reflux, and bottoms positive blinds"),
        "nde": ("inspector", 56.0, "Top-section HCl dew-point UT grid and tray-support weld MT"),
        "asme_pcc1_bolting": ("boilermaker", 34.0, "ASME PCC-1 manway and overhead vapor flange torque closure"),
    },
    "vessel_inspection": {
        "scaffold": ("scaffolder", 42.0, "Manway access platform"),
        "insulation": ("insulator", 28.0, "Manway and nozzle insulation removal/reinstall"),
        "blinding": ("pipefitter", 7.0, "Vessel process and drain positive blinding"),
        "nde": ("inspector", 32.0, "Internal visual + WFMT / external PAUT thickness grid"),
        "asme_pcc1_bolting": ("boilermaker", 22.0, "ASME PCC-1 manway closure and gasket check"),
    },
    "compressor_overhaul": {
        "scaffold": ("scaffolder", 36.0, "Casing and suction/discharge spool access"),
        "insulation": ("insulator", 20.0, "Acoustic/thermal jacket removal and reinstall"),
        "blinding": ("pipefitter", 8.0, "Suction, discharge, and seal-gas positive blinding"),
        "nde": ("inspector", 28.0, "Shaft journal runout, bearing UT, and casing NDE"),
        "asme_pcc1_bolting": ("millwright", 30.0, "ASME PCC-1 casing split-line and API 617 seal cartridge torque"),
    },
    "psv_recert": {
        "scaffold": ("scaffolder", 24.0, "Elevated relief-valve access platform"),
        "insulation": ("insulator", 12.0, "Relief inlet/outlet flange jacket strip"),
        "blinding": ("pipefitter", 4.0, "Inlet/outlet car-seal block and temporary test blind"),
        "nde": ("inspector", 14.0, "Bench pop-test verification and nozzle flange seating check"),
        "asme_pcc1_bolting": ("pipefitter", 16.0, "ASME PCC-1 inlet/outlet flange bolt-up"),
    },
    "general_mechanical": {
        "scaffold": ("scaffolder", 32.0, "Standard work-at-height access"),
        "insulation": ("insulator", 20.0, "Local flange/nozzle insulation strip and reinstall"),
        "blinding": ("pipefitter", 6.0, "Envelope boundary positive blinding"),
        "nde": ("inspector", 24.0, "Baseline UT thickness verification"),
        "asme_pcc1_bolting": ("boilermaker", 20.0, "ASME PCC-1 flange torque verification"),
    },
}


class EngineeringAssessRequest(BaseModel):
    """Engineering basis, deferral, and OSHA 1910.119(l) MOC screening inputs.

    The five MOC screening flags default to None so omitted inputs never produce an
    automatic Replacement-in-Kind pass.
    """

    model_config = ConfigDict(extra="forbid")

    equipment_tag: str = Field(min_length=2, max_length=32)
    request_id: str | None = Field(default=None, max_length=40)
    proposed_deferral_cycle: str = Field(default="TAR-5A-2032", max_length=32)
    replacement_in_kind: bool | None = None
    changes_metallurgy: bool | None = None
    modifies_psv_or_safety_device: bool | None = None
    changes_operating_envelope: bool | None = None
    temporary_repair_extension: bool | None = None
    as_of_month: str = Field(default="T-0", max_length=8)


def _infer_work_type(equipment_class: str) -> WorkTypeKey:
    mapping: dict[str, WorkTypeKey] = {
        "reactor": "catalyst_reload",
        "exchanger": "bundle_pull",
        "heater": "heater_repair",
        "column": "column_entry",
        "vessel": "vessel_inspection",
        "compressor": "compressor_overhaul",
        "turbine": "compressor_overhaul",
    }
    return mapping.get(equipment_class, "general_mechanical")


def _query_graph_protects_links(
    plant_store: Any,
    enveloped_equipment: set[str],
) -> tuple[str, dict[str, set[str]]]:
    """Query `:ReliefValve -[:PROTECTS]-> :Equipment` via the plant-store interface.

    Returns `(query_status, links_by_psv)` where `query_status` distinguishes:
    - `graph_queried`: store queried graph edges cleanly (links may be empty if zero matches exist)
    - `graph_unavailable`: store does not expose the query interface or the graph backend failed
    """
    fn = getattr(plant_store, "list_relief_protections", None)
    if callable(fn):
        try:
            res = fn(enveloped_equipment)
            if isinstance(res, dict) and res.get("queried") is True and isinstance(res.get("links"), list):
                links: dict[str, set[str]] = {}
                for row in res["links"]:
                    psv_tag = str(row.get("psv_tag") or "")
                    eq_tag = str(row.get("protects_tag") or "")
                    if psv_tag and eq_tag:
                        links.setdefault(psv_tag, set()).add(eq_tag)
                return "graph_queried", links
        except Exception:
            return "graph_unavailable", {}
    return "graph_unavailable", {}


def verify_positive_isolation(
    *,
    equipment_tag: str,
    plant_store: Any,
    data_dir: Path,
    work_type: WorkTypeKey | None = None,
) -> dict[str, Any]:
    """Derive candidate isolation envelope, graph closure check, PSV PROTECTS links, and child-scope cascade."""
    eq = plant_store.get_equipment(equipment_tag)
    if eq is None:
        raise KeyError(f"Unknown Unit 5A equipment tag: {equipment_tag}")

    master_path = Path(data_dir) / "upstream" / "unit5a-v1" / "plant" / "equipment-master.json"
    master = json.loads(master_path.read_text(encoding="utf-8"))
    all_envelopes = plant_store.list_envelopes()

    matching_envs = [env for env in all_envelopes if equipment_tag in env.get("equipment_tags", [])]
    candidate_env_ids = sorted(env["id"] for env in matching_envs)
    boundary_valves: list[str] = sorted(
        {v for env in matching_envs for v in env.get("boundary_valves", [])}
    )
    enveloped_equipment: set[str] = {
        tag for env in matching_envs for tag in env.get("equipment_tags", [])
    } or {equipment_tag}

    # Evaluate explicit graph closure and leaked_targets for every matching envelope
    envelope_closures: list[dict[str, Any]] = []
    closure_failed = False
    for env in sorted(matching_envs, key=lambda e: str(e.get("id", ""))):
        is_closed = bool(env.get("closed", False))
        leaked = list(env.get("leaked_targets", []) or [])
        if (not is_closed) or bool(leaked):
            closure_failed = True
        envelope_closures.append(
            {
                "envelope_id": env["id"],
                "closed": is_closed,
                "leaked_targets": leaked,
                "boundary_valve_count": len(env.get("boundary_valves", [])),
            }
        )

    if not matching_envs:
        closure_status = "no_hydrocarbon_envelope"
    elif closure_failed:
        closure_status = "closure_failed"
    else:
        closure_status = "graph_closed"

    # Query :ReliefValve -[:PROTECTS]-> :Equipment through the plant-store interface (works on MemoryPlantStore & Neo4jPlantStore)
    graph_query_status, graph_protects = _query_graph_protects_links(plant_store, enveloped_equipment)
    master_psv_by_tag = {p["tag"]: p for p in master.get("psvs", [])}
    protected_psvs: list[dict[str, Any]] = []

    if graph_query_status == "graph_queried":
        if graph_protects:
            psv_graph_status = "graph_protects_link"
            for psv_tag, targets in sorted(graph_protects.items()):
                for target_eq in sorted(targets):
                    if target_eq in enveloped_equipment:
                        meta = master_psv_by_tag.get(psv_tag, {})
                        protected_psvs.append(
                            {
                                "psv_tag": psv_tag,
                                "protects_tag": target_eq,
                                "protects_selected_equipment": target_eq == equipment_tag,
                                "set_pressure_barg": meta.get("set_pressure_barg"),
                                "sheet": meta.get("sheet"),
                                "relief_path_evidence": "graph_protects_link",
                                "isolation_check": (
                                    "Graph :ReliefValve PROTECTS link found; verify relief path stays unblocked while "
                                    "pressurized and isolate only under Area Operations Authority LOTO sign-off."
                                ),
                            }
                        )
        else:
            psv_graph_status = "graph_queried_no_matches"
            for psv in master.get("psvs", []):
                target_eq = psv.get("protects_tag") or psv.get("parent_tag")
                if target_eq in enveloped_equipment:
                    protected_psvs.append(
                        {
                            "psv_tag": psv["tag"],
                            "protects_tag": target_eq,
                            "protects_selected_equipment": target_eq == equipment_tag,
                            "set_pressure_barg": psv.get("set_pressure_barg"),
                            "sheet": psv.get("sheet"),
                            "relief_path_evidence": "master_registry_only_no_graph_edge",
                            "isolation_check": (
                                "Plant graph queried cleanly with no matching :ReliefValve PROTECTS edge; "
                                "master registry entry requires field P&ID reconciliation."
                            ),
                        }
                    )
    else:
        psv_graph_status = "graph_unavailable"
        for psv in master.get("psvs", []):
            target_eq = psv.get("protects_tag") or psv.get("parent_tag")
            if target_eq in enveloped_equipment:
                protected_psvs.append(
                    {
                        "psv_tag": psv["tag"],
                        "protects_tag": target_eq,
                        "protects_selected_equipment": target_eq == equipment_tag,
                        "set_pressure_barg": psv.get("set_pressure_barg"),
                        "sheet": psv.get("sheet"),
                        "relief_path_evidence": "unknown_graph_connectivity_master_only",
                        "isolation_check": (
                            "Graph connectivity unavailable; master registry entry shown as unverified until "
                            "graph/P&ID verification with Area Operations Authority."
                        ),
                    }
                )

    # Sort so PSVs protecting the selected equipment appear first, then by tag
    protected_psvs.sort(key=lambda r: (not r["protects_selected_equipment"], r["protects_tag"], r["psv_tag"]))

    effective_work_type: WorkTypeKey = work_type or _infer_work_type(str(eq.get("equipment_class", "")))

    if closure_failed:
        child_scope_cascade: dict[str, Any] = {
            "withheld": True,
            "reason": (
                "Graph envelope closure failed or reported leaked targets; resolve unclosed boundary paths "
                "with Area Operations Authority before using automated blinding and child-scope estimates."
            ),
            "total_cascade_hours": 0.0,
            "tasks": [],
        }
    elif not matching_envs or not boundary_valves:
        child_scope_cascade = {
            "withheld": True,
            "reason": (
                "No candidate hydrocarbon isolation envelope or boundary valves exist in the plant graph for this "
                "asset (utility/steam driver). Withhold process blinding and child-scope cascade estimates until "
                "utility-specific isolation basis is defined with Area Operations Authority."
            ),
            "total_cascade_hours": 0.0,
            "tasks": [],
        }
    else:
        norms = _CASCADE_NORMS[effective_work_type]
        valve_scale = max(1, min(len(boundary_valves), 24))
        cascade_tasks: list[dict[str, Any]] = []
        for category, (craft, base_hours, summary) in norms.items():
            hours = round(base_hours * (valve_scale * 0.25 if category == "blinding" else 1.0), 1)
            cascade_tasks.append(
                {
                    "category": category,
                    "craft": craft,
                    "estimated_hours": hours,
                    "summary": summary,
                }
            )
        child_scope_cascade = {
            "withheld": False,
            "reason": None,
            "total_cascade_hours": round(sum(t["estimated_hours"] for t in cascade_tasks), 1),
            "tasks": cascade_tasks,
        }

    if not candidate_env_ids:
        advisory_note = (
            "Non-hydrocarbon steam/utility driver outside hydrocarbon process isolation envelopes; "
            "apply electrical/mechanical steam-header LOTO with Area Operations Authority."
        )
    elif closure_failed:
        advisory_note = (
            "Graph closure check FAILED on one or more candidate isolation envelopes (open path or leaked targets). "
            "Child-scope cascade estimates are withheld pending Area Operations Authority boundary resolution."
        )
    else:
        advisory_note = (
            "Candidate isolation boundary derived from DEXPI connectivity. "
            "Requires Area Operations Authority physical field verification, blind-list check, "
            "and formal site LOTO/PTW authorization before line breaking."
        )

    return {
        "equipment_tag": equipment_tag,
        "description": eq.get("description", ""),
        "equipment_class": eq.get("equipment_class", ""),
        "area": eq.get("area", ""),
        "sheet": eq.get("sheet", ""),
        "safety_advisory_label": SAFETY_ADVISORY_LABEL,
        "human_authority_role": "Area Operations Authority",
        "advisory_note": advisory_note,
        "closure_status": closure_status,
        "envelope_closures": envelope_closures,
        "candidate_envelopes": candidate_env_ids,
        "shared_envelope_equipment": sorted(enveloped_equipment),
        "boundary_valve_count": len(boundary_valves),
        "boundary_valves": boundary_valves,
        "psv_graph_query_status": psv_graph_status,
        "protected_relief_valves": protected_psvs,
        "psv_relief_path_warning": bool(protected_psvs),
        "work_type": effective_work_type,
        "child_scope_cascade": child_scope_cascade,
    }


def evaluate_engineering_assessment(
    *,
    payload: EngineeringAssessRequest,
    plant_store: Any,
    ot_client: OtHistorianClient,
    scope_items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Produce structured EngineeringBasis, DeferralAssessment, and OSHA 29 CFR 1910.119(l) MOC screening."""
    eq = plant_store.get_equipment(payload.equipment_tag)
    if eq is None:
        raise KeyError(f"Unknown Unit 5A equipment tag: {payload.equipment_tag}")
    if payload.as_of_month not in VALID_MONTH_LABELS:
        raise ValueError(f"Invalid as_of_month {payload.as_of_month!r}")

    iow_report = ot_client.get_iow_drift(as_of_month=payload.as_of_month, equipment_tag=payload.equipment_tag)
    streams = iow_report["streams"]
    primary_stream = streams[0] if streams else None

    excursion_hours = primary_stream["cumulative_excursion_hours_as_of"] if primary_stream else None
    latest_status = primary_stream["latest_iow_status_as_of"] if primary_stream else "no_iow_stream"
    iow_tier = primary_stream["iow_tier"] if primary_stream else None
    damage_mechanism = (
        primary_stream["damage_mechanism"]
        if primary_stream
        else "General mechanical integrity / API 510/570 routine inspection"
    )
    nii_eligible = bool(primary_stream["nii_eligible_as_of"]) if primary_stream else False

    # Cross-check the live temporary-repair register on this asset (e.g., D-5102 open 2028 repair)
    active_temp_repairs = [
        r
        for r in list_temporary_repairs(scope_items if payload.as_of_month == "T-0" else None, equipment=plant_store.list_equipment(),
                                          records=ot_client.sections("erp", payload.as_of_month)["review_records"])
        if payload.equipment_tag in {r.get("tag"), r.get("parent_equipment")}
    ]
    has_registered_temp_repair = bool(active_temp_repairs)

    # Check whether all five MOC screening inputs were explicitly supplied
    screening_fields = {
        "replacement_in_kind": payload.replacement_in_kind,
        "changes_metallurgy": payload.changes_metallurgy,
        "modifies_psv_or_safety_device": payload.modifies_psv_or_safety_device,
        "changes_operating_envelope": payload.changes_operating_envelope,
        "temporary_repair_extension": payload.temporary_repair_extension,
    }
    missing_fields = [name for name, val in screening_fields.items() if val is None]

    # Hours above the standard limit do not establish a critical reading.
    inherited = primary_stream and primary_stream["value_basis"] == ASSUMPTION
    reasons = []
    if latest_status == "critical_exceedance":
        reasons.append("The selected reading exceeds the critical operating limit.")
    if iow_tier == "critical" and excursion_hours is not None and excursion_hours >= 400:
        if inherited:
            reasons.append("This critical-tier stream carries at least 400 assumed excursion hours.")
        else:
            reasons.append("This critical-tier stream records at least 400 hours above the standard limit.")
    if payload.temporary_repair_extension is True or has_registered_temp_repair:
        reasons.append("An open temporary repair or a proposed extension requires review.")
    if reasons:
        disposition = "not_deferrable_without_rbi_exception"
        rationale = " ".join([*reasons, "Request a formal RBI exception and review by the Process Safety Lead "
                              "and Lead Inspection Engineer before deferring."])
        required_signoffs = ["Lead Inspection Engineer", "Process Safety Lead", "Area Operations Authority", "TAR Manager"]
    elif missing_fields:
        disposition = "incomplete_inputs_review_required"
        rationale = (
            f"Deferral screening incomplete because required engineering inputs were omitted ({', '.join(missing_fields)}). "
            "Complete all screening inputs before proposing cycle deferral."
        )
        required_signoffs = ["Lead Inspection Engineer", "Process Safety Lead", "TAR Manager"]
    elif not primary_stream or not primary_stream["publication_evidence_complete"]:
        disposition = "incomplete_inputs_review_required"
        rationale = "Operating history is not established for this window. Retain the inspection pending review."
        required_signoffs = ["Lead Inspection Engineer", "Area Operations Authority"]
    elif latest_status == "standard_exceedance":
        disposition = "conditional_deferral_requires_rbi_reassessment"
        rationale = (
            "Standard IOW exceedances recorded; deferral requires API 580/581 remaining-life recalculation "
            "and mitigating operating controls signed off by Lead Inspection Engineer."
        )
        required_signoffs = ["Lead Inspection Engineer", "Area Operations Authority", "TAR Manager"]
    elif nii_eligible:
        disposition = "candidate_for_nii_or_deferral_review"
        rationale = (
            "The history reports zero excursion hours. No open temporary repair is listed. "
            "Refer for HOIS-RP-103 non-intrusive inspection or deferral review by the Lead Inspection Engineer."
        )
        required_signoffs = ["Lead Inspection Engineer", "Area Operations Authority"]
    else:
        disposition = "standard_drb_deferral_review"
        rationale = "The latest reading is below the critical limit. Route through standard DRB risk ranking."
        required_signoffs = ["Lead Inspection Engineer", "TAR Manager"]

    if inherited:
        rationale += " The readings and excursion hours are inherited assumptions."

    # OSHA 29 CFR 1910.119(l) Management of Change screening
    moc_triggers: list[str] = []
    if payload.replacement_in_kind is False:
        moc_triggers.append("Not a Replacement-in-Kind (RIK)")
    if payload.changes_metallurgy is True:
        moc_triggers.append("Metallurgy or material-of-construction change")
    if payload.modifies_psv_or_safety_device is True:
        moc_triggers.append("Pressure-relief or safety-instrumented device modification")
    if payload.changes_operating_envelope is True:
        moc_triggers.append("Operating temperature, pressure, or IOW envelope change")
    if payload.temporary_repair_extension is True:
        moc_triggers.append("Temporary repair extended beyond approved interval")
    if has_registered_temp_repair:
        tr_ids = ", ".join(str(r.get("repair_id") or r.get("id") or "TR") for r in active_temp_repairs)
        moc_triggers.append(f"Open temporary repair on asset register ({tr_ids}) requires formal closure or MOC extension")

    if moc_triggers:
        moc_status = "moc_required"
        moc_required: bool | None = True
        routing_role = "Process Safety Lead"
        screening_summary = "MOC package required prior to execution or deferral; route to Process Safety Lead."
    elif missing_fields:
        moc_status = "incomplete_inputs_pending_review"
        moc_required = None
        routing_role = "Process Safety Lead"
        screening_summary = (
            f"MOC screening incomplete ({', '.join(missing_fields)} omitted). "
            "Answer all five engineering change questions before clearing Replacement-in-Kind."
        )
    else:
        moc_status = "rik_screened"
        moc_required = False
        routing_role = "Lead Inspection Engineer"
        screening_summary = "Replacement-in-Kind screening passed; no MOC trigger detected from supplied inputs."

    return {
        "advisory_role": "engineering_decision_support_only",
        "human_authority_note": (
            "Advisory screening output only. Named site authorities retain sole approval for RBI basis, "
            "deferrals, and OSHA 29 CFR 1910.119(l) Management of Change."
        ),
        "engineering_basis": {
            "equipment_tag": payload.equipment_tag,
            "request_id": payload.request_id,
            "equipment_class": eq.get("equipment_class", ""),
            "as_of_month": payload.as_of_month,
            "damage_mechanism": damage_mechanism,
            "latest_iow_status": latest_status,
            "value_basis": primary_stream["value_basis"] if primary_stream else None,
            "limits_basis": primary_stream["limits_basis"] if primary_stream else None,
            "cumulative_iow_excursion_hours": excursion_hours,
            "nii_eligible_operating_context": nii_eligible,
            "active_temporary_repairs": active_temp_repairs,
        },
        "deferral_assessment": {
            "proposed_deferral_cycle": payload.proposed_deferral_cycle,
            "disposition": disposition,
            "rationale": rationale,
            "required_signoff_roles": required_signoffs,
        },
        "moc_screening": {
            "regulation_ref": "OSHA 29 CFR 1910.119(l)",
            "status": moc_status,
            "moc_required": moc_required,
            "missing_inputs": missing_fields,
            "triggers": moc_triggers,
            "routing_role": routing_role,
            "screening_summary": screening_summary,
        },
    }
