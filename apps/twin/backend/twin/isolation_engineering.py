"""Slice A2: Positive-isolation graph verification, child-scope cascades, EngineeringBasis, DeferralAssessment & MOC."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from twin.telemetry_iow import OtHistorianClient, VALID_MONTH_LABELS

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

# Deterministic child-scope cascade norms (base craft hours per category by work type)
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
    model_config = ConfigDict(extra="forbid")

    equipment_tag: str = Field(min_length=2, max_length=32)
    request_id: str | None = Field(default=None, max_length=40)
    proposed_deferral_cycle: str = Field(default="TAR-5A-2032", max_length=32)
    replacement_in_kind: bool = True
    changes_metallurgy: bool = False
    modifies_psv_or_safety_device: bool = False
    changes_operating_envelope: bool = False
    temporary_repair_extension: bool = False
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


def verify_positive_isolation(
    *,
    equipment_tag: str,
    plant_store: Any,
    data_dir: Path,
    work_type: WorkTypeKey | None = None,
) -> dict[str, Any]:
    """Derive candidate isolation envelope, PSV relief path checks, and child-scope cascade from DEXPI topology."""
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

    # Check :ReliefValve PROTECTS links from canonical DEXPI/equipment-master PSV registry
    protected_psvs: list[dict[str, Any]] = []
    for psv in master.get("psvs", []):
        target_eq = psv.get("protects_tag") or psv.get("parent_tag")
        if target_eq in enveloped_equipment:
            protected_psvs.append(
                {
                    "psv_tag": psv["tag"],
                    "protects_tag": target_eq,
                    "set_pressure_barg": psv.get("set_pressure_barg"),
                    "sheet": psv.get("sheet"),
                    "isolation_check": (
                        "Verify relief path stays unblocked while pressurized; isolate only after full depressurization "
                        "and Area Operations Authority LOTO sign-off."
                    ),
                }
            )

    effective_work_type: WorkTypeKey = work_type or _infer_work_type(str(eq.get("equipment_class", "")))
    norms = _CASCADE_NORMS[effective_work_type]
    valve_scale = max(1, min(len(boundary_valves), 24)) if boundary_valves else 1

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

    non_envelope_note = (
        "Non-hydrocarbon steam/utility driver outside hydrocarbon process isolation envelopes; "
        "apply electrical/mechanical steam-header LOTO with Area Operations Authority."
        if not candidate_env_ids
        else (
            "Candidate isolation boundary derived from DEXPI connectivity. "
            "Requires Area Operations Authority physical field verification, blind-list check, "
            "and formal site LOTO/PTW authorization before line breaking."
        )
    )

    return {
        "equipment_tag": equipment_tag,
        "description": eq.get("description", ""),
        "equipment_class": eq.get("equipment_class", ""),
        "area": eq.get("area", ""),
        "sheet": eq.get("sheet", ""),
        "safety_advisory_label": SAFETY_ADVISORY_LABEL,
        "human_authority_role": "Area Operations Authority",
        "advisory_note": non_envelope_note,
        "candidate_envelopes": candidate_env_ids,
        "shared_envelope_equipment": sorted(enveloped_equipment),
        "boundary_valve_count": len(boundary_valves),
        "boundary_valves": boundary_valves,
        "protected_relief_valves": protected_psvs,
        "psv_relief_path_warning": bool(protected_psvs),
        "work_type": effective_work_type,
        "child_scope_cascade": {
            "total_cascade_hours": round(sum(t["estimated_hours"] for t in cascade_tasks), 1),
            "tasks": cascade_tasks,
        },
    }


def evaluate_engineering_assessment(
    *,
    payload: EngineeringAssessRequest,
    plant_store: Any,
    ot_client: OtHistorianClient,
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

    excursion_hours = primary_stream["cumulative_excursion_hours_as_of"] if primary_stream else 0
    latest_status = primary_stream["latest_iow_status_as_of"] if primary_stream else "no_iow_stream"
    damage_mechanism = (
        primary_stream["damage_mechanism"]
        if primary_stream
        else "General mechanical integrity / API 510/570 routine inspection"
    )
    nii_eligible = bool(primary_stream["nii_eligible_as_of"]) if primary_stream else False

    iow_tier = primary_stream["iow_tier"] if primary_stream else "informational"

    # Deferral assessment grounded in IOW status, cumulative critical-tier exposure, and temporary-repair exposure
    if (
        latest_status == "critical_exceedance"
        or (iow_tier == "critical" and excursion_hours >= 400)
        or payload.temporary_repair_extension
    ):
        disposition = "not_deferrable_without_rbi_exception"
        rationale = (
            "Critical API RP 584 IOW exceedance or temporary-repair extension precludes routine deferral; "
            "requires formal RBI exception and Process Safety Lead + Lead Inspection Engineer review."
        )
        required_signoffs = ["Lead Inspection Engineer", "Process Safety Lead", "Area Operations Authority", "TAR Manager"]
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
            "Zero IOW excursions across observed operating window; eligible for HOIS-RP-103 Non-Intrusive "
            "Inspection or cycle deferral review by Lead Inspection Engineer."
        )
        required_signoffs = ["Lead Inspection Engineer", "Area Operations Authority"]
    else:
        disposition = "standard_drb_deferral_review"
        rationale = "No critical IOW exceedances observed; route through standard DRB risk ranking."
        required_signoffs = ["Lead Inspection Engineer", "TAR Manager"]

    # OSHA 29 CFR 1910.119(l) Management of Change screening
    moc_triggers: list[str] = []
    if not payload.replacement_in_kind:
        moc_triggers.append("Not a Replacement-in-Kind (RIK)")
    if payload.changes_metallurgy:
        moc_triggers.append("Metallurgy or material-of-construction change")
    if payload.modifies_psv_or_safety_device:
        moc_triggers.append("Pressure-relief or safety-instrumented device modification")
    if payload.changes_operating_envelope:
        moc_triggers.append("Operating temperature, pressure, or IOW envelope change")
    if payload.temporary_repair_extension:
        moc_triggers.append("Temporary repair extended beyond approved interval")

    moc_required = bool(moc_triggers)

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
            "cumulative_iow_excursion_hours": excursion_hours,
            "nii_eligible_operating_context": nii_eligible,
        },
        "deferral_assessment": {
            "proposed_deferral_cycle": payload.proposed_deferral_cycle,
            "disposition": disposition,
            "rationale": rationale,
            "required_signoff_roles": required_signoffs,
        },
        "moc_screening": {
            "regulation_ref": "OSHA 29 CFR 1910.119(l)",
            "moc_required": moc_required,
            "triggers": moc_triggers,
            "routing_role": "Process Safety Lead" if moc_required else "Lead Inspection Engineer",
            "screening_summary": (
                "MOC package required prior to execution; route to Process Safety Lead."
                if moc_required
                else "Replacement-in-Kind screening passed; no MOC trigger detected from supplied inputs."
            ),
        },
    }
