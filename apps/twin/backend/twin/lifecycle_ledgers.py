"""Slice C3: Multi-cycle bow-wave ledger, ISO 14224 + 31-n6 variance calibration, RBWS no-defect flags, and EPM ValueClaim ledger."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from twin.clusters import in_scope
from twin.discovery_risk import DiscoveryRiskEngine
from twin.unit5a_history import ASSUMPTION
from twin.telemetry_iow import OtHistorianClient, VALID_MONTH_LABELS


def build_lifecycle_ledgers(
    *,
    data_dir: Path,
    ot_client: OtHistorianClient,
    discovery_engine: DiscoveryRiskEngine,
    as_of_month: str = "T-0",
    exercise_id: str = "EX-DEMO",
    exercise_epoch: int = 1,
    active_scope_items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Assemble multi-cycle bow-wave, ISO 14224 / 31-n6 calibration, honest RBWS flags, and separated EPM ValueClaim ledger."""
    if as_of_month not in VALID_MONTH_LABELS:
        raise ValueError(f"Invalid as_of_month {as_of_month!r}")

    source = discovery_engine.erp_client
    erp_doc = source.sections("erp", as_of_month)
    actuals = erp_doc["historical_actuals_2025"]
    people_doc = source.people(as_of_month)
    economics = source.sections("schedule", as_of_month)["economics"]

    iow_report = ot_client.get_iow_drift(as_of_month=as_of_month)
    iow_by_eq = {s["equipment_tag"]: s for s in iow_report["streams"]}
    risk_report = discovery_engine.get_discovery_risk(
        exercise_id=exercise_id,
        exercise_epoch=exercise_epoch,
        as_of_month=as_of_month, erp_doc=erp_doc, iow_report=iow_report,
    )

    # 1) ISO 14224 + 31-n6 calibration by scope_bucket, failure mode, and variance cause
    by_bucket: dict[str, dict[str, Any]] = {}
    by_failure_mode: dict[str, dict[str, Any]] = {}
    by_variance_cause: dict[str, dict[str, Any]] = {}
    rbws_candidates: list[dict[str, Any]] = []

    total_2025_planned_h = 0.0
    total_2025_actual_h = 0.0
    total_2025_planned_usd = 0.0
    total_2025_actual_usd = 0.0

    for act in actuals:
        bucket = str(act["scope_bucket"])
        mode = str(act["iso14224_failure_mode"])
        cause = str(act["variance_cause"])
        ph = float(act["planned_hours"])
        ah = float(act["actual_hours"])
        pu = float(act["planned_cost_usd"])
        au = float(act["actual_cost_usd"])

        total_2025_planned_h += ph
        total_2025_actual_h += ah
        total_2025_planned_usd += pu
        total_2025_actual_usd += au

        for group, key in ((by_bucket, bucket), (by_failure_mode, mode), (by_variance_cause, cause)):
            rec = group.setdefault(
                key,
                {
                    "record_count": 0,
                    "planned_hours": 0.0,
                    "actual_hours": 0.0,
                    "planned_cost_usd": 0.0,
                    "actual_cost_usd": 0.0,
                },
            )
            rec["record_count"] += 1
            rec["planned_hours"] = round(rec["planned_hours"] + ph, 1)
            rec["actual_hours"] = round(rec["actual_hours"] + ah, 1)
            rec["planned_cost_usd"] = round(rec["planned_cost_usd"] + pu, 2)
            rec["actual_cost_usd"] = round(rec["actual_cost_usd"] + au, 2)

        if bool(act.get("no_defect_found")):
            tag = str(act["equipment_tag"])
            stream = iow_by_eq.get(tag)
            if stream is None or not stream.get("publication_evidence_complete"):
                # Missing telemetry = insufficient evidence (fail-closed: NOT NII-eligible!)
                telemetry_status = "missing_insufficient_evidence"
                cum_iow: float | None = None
                nii_eligible = False
                recommendation = (
                    "Historical no-defect opening, but OT IOW telemetry evidence is missing or unavailable as of "
                    f"{as_of_month}; retain baseline inspection until operating context is verified."
                )
            else:
                cum_iow = stream["cumulative_excursion_hours_as_of"]
                nii_eligible = bool(stream["nii_eligible_as_of"])
                if nii_eligible:
                    telemetry_status = "no_reported_excursion_hours"
                    recommendation = (
                        f"The history reports zero excursion hours through {as_of_month}. "
                        "Refer for HOIS-RP-103 NII review and Lead Inspection Engineer approval."
                    )
                elif cum_iow > 0:
                    telemetry_status = "adverse_iow_excursions_recorded"
                    recommendation = (
                        f"The history reports {cum_iow} excursion hours through {as_of_month}. "
                        "Retain intrusive inspection."
                    )
                else:
                    telemetry_status = "inspection_required"
                    recommendation = "Zero reported hours alone cannot clear this opening. Retain intrusive inspection."
                if stream["value_basis"] == ASSUMPTION:
                    recommendation += " The readings and hours are inherited assumptions."

            rbws_candidates.append(
                {
                    "equipment_tag": tag,
                    "equipment_class": act["equipment_class"],
                    "iso14224_failure_mode": mode,
                    "prior_2025_actual_hours": ah,
                    "prior_2025_actual_cost_usd": au,
                    "telemetry_evidence_status": telemetry_status,
                    "value_basis": stream.get("value_basis") if stream else None,
                    "iow_excursion_hours_as_of": cum_iow,
                    "nii_eligible_as_of": nii_eligible,
                    "rbws_recommendation": recommendation,
                }
            )

    for grp in (by_bucket, by_failure_mode, by_variance_cause):
        for rec in grp.values():
            rec["hours_variance_pct"] = round(
                ((rec["actual_hours"] - rec["planned_hours"]) / max(rec["planned_hours"], 1.0)) * 100.0, 1
            )
            rec["cost_variance_pct"] = round(
                ((rec["actual_cost_usd"] - rec["planned_cost_usd"]) / max(rec["planned_cost_usd"], 1.0)) * 100.0, 1
            )

    # 2) Multi-cycle bow-wave ledger grounded in active exercise scope (when synced) + eligible NII assumptions
    mc = risk_report["monte_carlo"]
    active_items = [it for it in (active_scope_items or []) if in_scope(it)]
    deferred_items = [
        it
        for it in (active_scope_items or [])
        if str(it.get("status", "")).lower() == "deferred"
    ]
    if active_scope_items:
        # If every request left the plan, the baseline is zero. Do not borrow last cycle's hours.
        base_2028_h = sum(float(it.get("estimate_hours") or 0.0) for it in active_items)
        base_2028_usd = sum(float(it.get("estimate_cost_usd") or 0.0) for it in active_items)
        basis_2028 = f"Active exercise {exercise_id} worklist ({len(active_items)} active requests)"
    else:
        base_2028_h = float(risk_report["deterministic_base_scope"]["planned_hours"])
        base_2028_usd = float(risk_report["deterministic_base_scope"]["planned_cost_usd"])
        basis_2028 = "TAR-5A-2025 31-n6 Base-bucket planning baseline (pre-sync)"

    eligible_nii_candidates = [c for c in rbws_candidates if c["nii_eligible_as_of"]]
    explicit_deferred_h = sum(float(it.get("estimate_hours") or 0.0) for it in deferred_items)
    explicit_deferred_usd = sum(float(it.get("estimate_cost_usd") or 0.0) for it in deferred_items)
    eligible_nii_h = sum(c["prior_2025_actual_hours"] for c in eligible_nii_candidates)
    eligible_nii_usd = sum(c["prior_2025_actual_cost_usd"] for c in eligible_nii_candidates)

    carryover_h = explicit_deferred_h + eligible_nii_h
    carryover_usd = explicit_deferred_usd + eligible_nii_usd

    bow_wave_cycles = [
        {
            "cycle_id": "TAR-5A-2025",
            "cycle_year": 2025,
            "status": "completed_actuals",
            "planned_hours": round(total_2025_planned_h, 1),
            "actual_or_forecast_hours": round(total_2025_actual_h, 1),
            "planned_cost_usd": round(total_2025_planned_usd, 2),
            "actual_or_forecast_cost_usd": round(total_2025_actual_usd, 2),
             "notes": f"Unit 5A ERP history covers {len(actuals)} asset records. It is a sample of the 2025 event.",
        },
        {
            "cycle_id": "TAR-5A-2028",
            "cycle_year": 2028,
            "status": "active_planning_cycle",
            "planned_hours": round(base_2028_h, 1),
            "actual_or_forecast_hours": round(base_2028_h + float(mc["p80_hours"]), 1) if mc else None,
            "planned_cost_usd": round(base_2028_usd, 2),
            "actual_or_forecast_cost_usd": round(base_2028_usd + float(mc["p80_cost_usd"]), 2) if mc else None,
            "notes": (f"{basis_2028} plus P80 discovery contingency ({mc['p80_hours']} h) as of {as_of_month}. "
                      f"{risk_report['operating_basis']}" if mc else f"{basis_2028}. Discovery is not established."),
        },
        {
            "cycle_id": "TAR-5A-2032",
            "cycle_year": 2032,
            "status": "prospective_planning_assumption",
            "planned_hours": round(base_2028_h + carryover_h, 1),
            "actual_or_forecast_hours": round((base_2028_h + carryover_h) * 1.12, 1),
            "planned_cost_usd": round(base_2028_usd + carryover_usd, 2),
            "actual_or_forecast_cost_usd": round((base_2028_usd + carryover_usd) * 1.15, 2),
            "notes": (
                f"The 2032 estimate includes {len(deferred_items)} explicitly deferred requests "
                f"({round(explicit_deferred_h, 1)} h) and {len(eligible_nii_candidates)} candidates for NII review "
                f"({round(eligible_nii_h, 1)} h) pending formal sign-off. {risk_report['operating_basis']}"
            ),
        },
    ]

    # 3) EPM-aligned ValueClaim ledger with INDEPENDENT `valuation_basis` and `review_status` fields
    auths = {a["role"]: a["display_name"] for a in people_doc.get("authorities", [])}
    finance_owner = auths.get("Finance Controller", "Finance Controller")
    lp_daily = float(economics[0]["lp_daily_outage_margin_usd"]) if economics else None
    # There is no comparable follow-up or approval in the issued records.
    # Report opportunities, even when the former site-wide multipliers are unavailable.
    common = {"stage": "identified", "estimated_value_usd": None, "approved_usd": None, "realized_usd": None,
              "finance_controller": finance_owner, "provenance": "SYNTHETIC"}
    value_claims = [
        {
            **common, "claim_id": "VC-5A-BENCH-01", "source_id": "scenario-config.json#ap_networks_benchmarks",
            "valuation_basis": "published_industry_benchmark", "review_status": "reference_only_not_bookable",
            "title": "Find a comparable peer group",
            "basis_description": "Workshop reference only. The source and peer group have not been verified.",
        },
        {
            **common, "claim_id": "VC-5A-DIRECT-01", "source_id": "TAR-5A-2025",
            "valuation_basis": "modeled_direct_cost_avoidance", "review_status": "pending_finance_controller_review",
            "title": f"Review {len(eligible_nii_candidates)} inspection candidates",
            "basis_description": "Prior work cost does not establish the cost of an alternative inspection.",
        },
    ] if actuals else []
    if lp_daily is not None:
        value_claims.append({
            **common, "claim_id": "VC-5A-LP-01", "source_id": economics[0]["lp_source"],
            "valuation_basis": "synthetic_lp_outage_margin", "review_status": "reference_only_not_bookable",
            "title": "Check whether the outage finish changes",
            "basis_description": "The model gives daily exposure. No change in the finish date has been established.",
        })
    basis = next((r for r in erp_doc["review_records"] if r["kind"] == "estimate_basis"), None)
    if basis:
        value_claims.append({
            **common, "claim_id": "VC-5A-DIRECT-02", "source_id": basis["record_id"],
            "valuation_basis": "modeled_direct_cost_avoidance", "review_status": "pending_finance_controller_review",
            "title": "Compare the setups still needed",
            "basis_description": "A charge disappears only when the last user of a setup leaves. Compare one option at a time.",
        })

    return {
        "unit_id": "5A",
        "as_of_month": as_of_month,
        "bow_wave_cycles": bow_wave_cycles if actuals else [],
        "iso14224_calibration": {
            "requirement_ref": "31-n6",
            "source_cycle": "TAR-5A-2025",
            "total_records": len(actuals),
            "by_scope_bucket": by_bucket,
            "by_failure_mode": by_failure_mode,
            "by_variance_cause": by_variance_cause,
        },
        "rbws_repeat_no_defect_candidates": rbws_candidates,
        "value_claims": value_claims,
        "margin_usd_per_day": lp_daily,
        "epm_governance_note": (
            "Identified opportunities need a source. Estimate one alternative against the same base. "
            "Approval requires a Finance Controller decision on that estimate. A realized benefit also needs "
            "a comparable outcome. No approval or outcome is recorded."
        ),
    }
