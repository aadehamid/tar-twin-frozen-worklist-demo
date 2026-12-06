"""Slice C3: Multi-cycle bow-wave ledger, ISO 14224 + 31-n6 variance calibration, RBWS no-defect flags, and EPM ValueClaim ledger."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from twin.contracts import UpstreamV2BundleLoader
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
) -> dict[str, Any]:
    """Assemble multi-cycle bow-wave, ISO 14224 / 31-n6 calibration, RBWS repeat no-defect flags, and EPM ValueClaim ledger."""
    if as_of_month not in VALID_MONTH_LABELS:
        raise ValueError(f"Invalid as_of_month {as_of_month!r}")

    loader = UpstreamV2BundleLoader(Path(data_dir) / "upstream" / "unit5a-v2")
    erp_doc = loader.erp
    sched_doc = loader.schedule
    people_doc = loader.people
    actuals = erp_doc.get("historical_actuals_2025", [])

    iow_report = ot_client.get_iow_drift(as_of_month=as_of_month)
    iow_by_eq = {s["equipment_tag"]: s for s in iow_report["streams"]}
    risk_report = discovery_engine.get_discovery_risk(
        exercise_id=exercise_id,
        exercise_epoch=exercise_epoch,
        as_of_month=as_of_month,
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
            cum_iow = int(stream["cumulative_excursion_hours_as_of"]) if stream else 0
            rbws_candidates.append(
                {
                    "equipment_tag": tag,
                    "equipment_class": act["equipment_class"],
                    "iso14224_failure_mode": mode,
                    "prior_2025_actual_hours": ah,
                    "prior_2025_actual_cost_usd": au,
                    "iow_excursion_hours_as_of": cum_iow,
                    "nii_eligible_as_of": bool(stream["nii_eligible_as_of"]) if stream else (cum_iow == 0),
                    "rbws_recommendation": (
                        "Repeat no-defect historical opening with zero IOW excursions; candidate for HOIS-RP-103 "
                        "Non-Intrusive Inspection or interval extension pending Lead Inspection Engineer RBI approval."
                    ),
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

    # 2) Multi-cycle bow-wave ledger (TAR-5A-2025 actuals -> TAR-5A-2028 frozen + P80 -> TAR-5A-2032 deferred bow wave)
    mc = risk_report["monte_carlo"]
    base_2028_h = float(risk_report["deterministic_base_scope"]["planned_hours"]) + float(
        risk_report["historical_growth_buckets_2025"]["Emergent"]["planned_hours"]
    )
    base_2028_usd = float(risk_report["deterministic_base_scope"]["planned_cost_usd"]) + float(
        risk_report["historical_growth_buckets_2025"]["Emergent"]["planned_cost_usd"]
    )
    nii_deferrable_h = sum(c["prior_2025_actual_hours"] for c in rbws_candidates if c["nii_eligible_as_of"])
    nii_deferrable_usd = sum(c["prior_2025_actual_cost_usd"] for c in rbws_candidates if c["nii_eligible_as_of"])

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
            "notes": f"2028 planned base + AACE RP 112R-20 P80 discovery contingency ({mc['p80_hours']} h) as of {as_of_month}.",
        },
        {
            "cycle_id": "TAR-5A-2032",
            "cycle_year": 2032,
            "status": "projected_bow_wave",
            "planned_hours": round(base_2028_h + nii_deferrable_h, 1),
            "actual_or_forecast_hours": round((base_2028_h + nii_deferrable_h) * 1.12, 1),
            "planned_cost_usd": round(base_2028_usd + nii_deferrable_usd, 2),
            "actual_or_forecast_cost_usd": round((base_2028_usd + nii_deferrable_usd) * 1.15, 2),
            "notes": (
                f"Projected 2032 cycle carrying {len(rbws_candidates)} deferred RBWS/NII candidates "
                f"({round(nii_deferrable_h, 1)} h) plus standard 4-year inspection cycle renewal."
            ),
        },
    ]

    # 3) EPM-aligned ValueClaim ledger (strictly separating benchmarks, synthetic LP economics, and Finance Controller review)
    auths = {a["role"]: a["display_name"] for a in people_doc.get("authorities", [])}
    finance_owner = auths.get("Finance Controller", "Finance Controller")
    lp_daily = float(sched_doc.get("economics", {}).get("lp_daily_outage_margin_usd", 1_979_059.40))

    value_claims = [
        {
            "claim_id": "VC-5A-BENCH-01",
            "claim_category": "published_industry_benchmark",
            "provenance": "PUBLISHED_REFERENCE",
            "title": "IPA / Solomon scope-freeze & RBWS industry benchmark range",
            "basis_description": (
                "Published refining turnaround benchmarks report 8% to 15% scope reduction from Risk-Based Work "
                "Selection (RBWS) and early freeze governance. Cited as external reference only; NOT claimed as realized Pearland savings."
            ),
            "estimated_value_usd": None,
            "finance_controller": finance_owner,
            "finance_controller_status": "reference_only_not_bookable",
        },
        {
            "claim_id": "VC-5A-LP-01",
            "claim_category": "synthetic_unit5a_lp_economics",
            "provenance": "SYNTHETIC",
            "title": "1-day Unit 5A critical-path protection via 4D SIMOPS & long-lead de-risking",
            "basis_description": (
                f"Grounded in PPC ADR-0079 Pyomo LP Unit 5A outage margin (${lp_daily:,.2f}/day) from ART-U5A-03-XLSX. "
                "Synthetic scenario valuation contingent on avoiding critical-path delay on R-5102 / E-5101B."
            ),
            "estimated_value_usd": round(lp_daily, 2),
            "finance_controller": finance_owner,
            "finance_controller_status": "pending_finance_review",
        },
        {
            "claim_id": "VC-5A-LP-02",
            "claim_category": "synthetic_unit5a_lp_economics",
            "provenance": "SYNTHETIC",
            "title": "HOIS-RP-103 NII substitution on clean vessels (D-5104, D-5105, D-5106)",
            "basis_description": (
                "Direct mechanical/scaffolding/confined-space entry cost avoidance calibrated from TAR-5A-2025 "
                "actuals on repeat no-defect vessels with zero API RP 584 IOW excursions."
            ),
            "estimated_value_usd": round(nii_deferrable_usd * 0.65, 2),
            "finance_controller": finance_owner,
            "finance_controller_status": "pending_finance_review",
        },
        {
            "claim_id": "VC-5A-FIN-01",
            "claim_category": "finance_reviewed_claim",
            "provenance": "SYNTHETIC",
            "title": "Shared scaffold, blind, and crane bundle cost avoidance (Area 510-B/C)",
            "basis_description": (
                "EPM-aligned direct contractor cost avoidance from confirmed DEXPI envelope & scaffold bundling, "
                "tracked separately from LP opportunity margin for Finance Controller sign-off."
            ),
            "estimated_value_usd": 142500.0,
            "finance_controller": finance_owner,
            "finance_controller_status": "pending_finance_review",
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
        "value_claims": value_claims,
        "epm_governance_note": (
            "Value claims strictly separate published industry benchmarks, synthetic PPC LP opportunity economics, "
            "and direct finance-reviewed claims. No value claim is booked without Finance Controller approval."
        ),
    }
