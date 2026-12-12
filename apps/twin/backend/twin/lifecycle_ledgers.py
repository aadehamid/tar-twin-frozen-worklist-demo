"""Slice C3: Multi-cycle bow-wave ledger, ISO 14224 + 31-n6 variance calibration, RBWS no-defect flags, and EPM ValueClaim ledger."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from twin.discovery_risk import DiscoveryRiskEngine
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
            if stream is None or not stream.get("points"):
                # Missing telemetry = insufficient evidence (fail-closed: NOT NII-eligible!)
                telemetry_status = "missing_insufficient_evidence"
                cum_iow: int | None = None
                nii_eligible = False
                recommendation = (
                    "Historical no-defect opening, but OT IOW telemetry evidence is missing or unavailable as of "
                    f"{as_of_month}; retain baseline inspection until operating context is verified."
                )
            else:
                cum_iow = int(stream["cumulative_excursion_hours_as_of"])
                nii_eligible = bool(stream["nii_eligible_as_of"])
                if nii_eligible:
                    telemetry_status = "verified_clean_iow"
                    recommendation = (
                        "Repeat no-defect historical opening with verified zero API RP 584 IOW excursions as of "
                        f"{as_of_month}; candidate for HOIS-RP-103 NII review pending Lead Inspection Engineer RBI approval."
                    )
                else:
                    telemetry_status = "adverse_iow_excursions_recorded"
                    recommendation = (
                        f"Historical no-defect opening, but NOT NII-eligible due to {cum_iow} h API RP 584 IOW "
                        f"excursions as of {as_of_month}; retain intrusive inspection."
                    )

            rbws_candidates.append(
                {
                    "equipment_tag": tag,
                    "equipment_class": act["equipment_class"],
                    "iso14224_failure_mode": mode,
                    "prior_2025_actual_hours": ah,
                    "prior_2025_actual_cost_usd": au,
                    "telemetry_evidence_status": telemetry_status,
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
    active_items = [
        it
        for it in (active_scope_items or [])
        if str(it.get("status", "")).lower() not in {"deleted", "rejected", "screened_out", "deferred"}
    ]
    deferred_items = [
        it
        for it in (active_scope_items or [])
        if str(it.get("status", "")).lower() == "deferred"
    ]
    if active_items:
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
            "notes": "Completed 2025 Unit 5A turnaround actuals from PPC ERPNext 31-n6 history (20 asset records).",
        },
        {
            "cycle_id": "TAR-5A-2028",
            "cycle_year": 2028,
            "status": "active_planning_cycle",
            "planned_hours": round(base_2028_h, 1),
            "actual_or_forecast_hours": round(base_2028_h + float(mc["p80_hours"]), 1),
            "planned_cost_usd": round(base_2028_usd, 2),
            "actual_or_forecast_cost_usd": round(base_2028_usd + float(mc["p80_cost_usd"]), 2),
            "notes": f"{basis_2028} + AACE RP 112R-20 P80 discovery contingency ({mc['p80_hours']} h) as of {as_of_month}.",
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
                f"Prospective 2032 bow-wave assumption: {len(deferred_items)} explicitly deferred request(s) "
                f"({round(explicit_deferred_h, 1)} h) plus {len(eligible_nii_candidates)} verified NII-eligible "
                f"candidates ({round(eligible_nii_h, 1)} h) pending formal deferral sign-off."
            ),
        },
    ]

    # 3) EPM-aligned ValueClaim ledger with INDEPENDENT `valuation_basis` and `review_status` fields
    auths = {a["role"]: a["display_name"] for a in people_doc.get("authorities", [])}
    finance_owner = auths.get("Finance Controller", "Finance Controller")
    lp_daily = float(economics[0]["lp_daily_outage_margin_usd"]) if economics else 0.0

    value_claims = [
        {
            "claim_id": "VC-5A-BENCH-01",
            "valuation_basis": "published_industry_benchmark",
            "review_status": "reference_only_not_bookable",
            "provenance": "PUBLISHED_REFERENCE",
            "title": "IPA / Solomon scope-freeze & RBWS industry benchmark range",
            "basis_description": (
                "Published refining turnaround benchmarks report 8% to 15% scope reduction from Risk-Based Work "
                "Selection (RBWS) and early freeze governance. Cited as external reference only; NOT claimed as realized Pearland savings."
            ),
            "estimated_value_usd": None,
            "finance_controller": finance_owner,
        },
        {
            "claim_id": "VC-5A-LP-01",
            "valuation_basis": "synthetic_lp_outage_margin",
            "review_status": "pending_finance_controller_review",
            "provenance": "SYNTHETIC",
            "title": "1-day Unit 5A critical-path protection via 4D SIMOPS & long-lead de-risking",
            "basis_description": (
                f"Grounded in PPC ADR-0079 Pyomo LP Unit 5A outage opportunity margin (${lp_daily:,.2f}/day) from "
                "ART-U5A-03-XLSX. Synthetic scenario valuation contingent on avoiding critical-path delay on R-5102 / E-5101B."
            ),
            "estimated_value_usd": round(lp_daily, 2),
            "finance_controller": finance_owner,
        },
        {
            "claim_id": "VC-5A-DIRECT-01",
            "valuation_basis": "modeled_direct_cost_avoidance",
            "review_status": "pending_finance_controller_review",
            "provenance": "SYNTHETIC",
            "title": f"HOIS-RP-103 NII substitution on {len(eligible_nii_candidates)} verified clean vessels",
            "basis_description": (
                "Modeled direct mechanical/scaffolding/confined-space cost avoidance calibrated strictly from "
                "verified NII-eligible assets (excluding adverse-IOW or unverified assets)."
            ),
            "estimated_value_usd": round(eligible_nii_usd * 0.65, 2),
            "finance_controller": finance_owner,
        },
        {
            "claim_id": "VC-5A-DIRECT-02",
            "valuation_basis": "modeled_direct_cost_avoidance",
            "review_status": "pending_finance_controller_review",
            "provenance": "SYNTHETIC",
            "title": "Shared scaffold, blind, and crane bundle direct cost avoidance (Area 510-B/C)",
            "basis_description": (
                "Modeled direct contractor cost avoidance from confirmed DEXPI envelope & scaffold bundling, "
                "tracked separately from LP opportunity margin and pending Finance Controller review."
            ),
            "estimated_value_usd": 142500.0,
            "finance_controller": finance_owner,
        },
    ]

    return {
        "unit_id": "5A",
        "as_of_month": as_of_month,
        "bow_wave_cycles": bow_wave_cycles,
        "iso14224_calibration": {
            "requirement_ref": "31-n6",
            "source_cycle": "TAR-5A-2025",
            "total_records": len(actuals),
            "by_scope_bucket": by_bucket,
            "by_failure_mode": by_failure_mode,
            "by_variance_cause": by_variance_cause,
        },
        "rbws_repeat_no_defect_candidates": rbws_candidates,
        "value_claims": value_claims if economics and actuals else [],
        "epm_governance_note": (
            "Value claims store valuation basis (published benchmark, synthetic LP outage margin, modeled direct "
            "cost avoidance) independently from Finance Controller review status. No claim is booked until approved."
        ),
    }
