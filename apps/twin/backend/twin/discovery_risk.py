"""Slice B2: Seed-pinned Monte Carlo discovery risk (AACE RP 112R-20 / 41R-08), API 579 if-found kits, and shift DiscoveryCase workflow."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import random
import threading
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from twin.contracts import UpstreamV2BundleLoader
from twin.job_packs_erp import ErpClient
from twin.telemetry_iow import OtHistorianClient, VALID_MONTH_LABELS

MONTE_CARLO_SEED = 20280501
MONTE_CARLO_TRIALS = 2000


class DiscoveryCasePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    equipment_tag: str = Field(min_length=2, max_length=32)
    shift_number: int = Field(ge=1, le=56)
    finding_summary: str = Field(min_length=5, max_length=1000)
    api_579_part: str = Field(min_length=3, max_length=160)
    if_found_kit_code: str | None = Field(default=None, max_length=40)
    estimated_additional_hours: float = Field(ge=0.0, le=5000.0)
    estimated_additional_cost_usd: float = Field(ge=0.0, le=5_000_000.0)
    reported_by: str = Field(min_length=2, max_length=120)


_IF_FOUND_KIT_SPECS: list[dict[str, Any]] = [
    {
        "kit_id": "KIT-IF-01",
        "item_code": "REFA-U5A-MAT-012",
        "equipment_tags": ["E-5101B", "H-5101"],
        "kit_name": "If-Found Weld-Overlay & Alloy Patch Kit (H-5101/E-5101B)",
        "api_579_ffs_trigger": "API 579-1 Part 4/5 (General/Local Metal Loss >35% nominal wall) or Part 10 (Creep/Bulge)",
        "damage_mechanisms": ["API 571 Sulfidation / NH4HS Under-Deposit Corrosion", "API 571 Fuel-Gas Overfiring Creep"],
        "pre_staged_hours": 140.0,
        "pre_staged_cost_usd": 52000.0,
        "signoff_roles": ["Lead Inspection Engineer", "Process Safety Lead"],
    },
    {
        "kit_id": "KIT-IF-02",
        "item_code": "REFA-U5A-MAT-010",
        "equipment_tags": ["E-5103"],
        "kit_name": "E-5103 Overhead Condenser Titanium Tube Plug Kit",
        "api_579_ffs_trigger": "API 579-1 Part 6 (Pitting Corrosion >40% tube wall on IRIS scan)",
        "damage_mechanisms": ["API 571 HCl Overhead Dew-Point Pitting"],
        "pre_staged_hours": 64.0,
        "pre_staged_cost_usd": 18500.0,
        "signoff_roles": ["Lead Inspection Engineer", "TAR Manager"],
    },
    {
        "kit_id": "KIT-IF-03",
        "item_code": "REFA-U5A-MAT-007",
        "equipment_tags": ["R-5101", "R-5102"],
        "kit_name": "R-5101/R-5102 Reactor Quench Distributor Internals Kit",
        "api_579_ffs_trigger": "API 579-1 Part 8/9 (Weld Misalignment / HTHA Crack-Like Flaw Screening)",
        "damage_mechanisms": ["API 571 High-Temperature Hydrogen Attack (HTHA) / Catalyst Bed Maldistribution"],
        "pre_staged_hours": 180.0,
        "pre_staged_cost_usd": 164000.0,
        "signoff_roles": ["Lead Inspection Engineer", "Process Safety Lead"],
    },
    {
        "kit_id": "KIT-IF-04",
        "item_code": "REFA-U5A-MAT-006",
        "equipment_tags": ["C-5101"],
        "kit_name": "C-5101 Top 6 Trays Monel 400 Valve Deck Kit",
        "api_579_ffs_trigger": "API 579-1 Part 5 (Top-Tray Corrosion / Valve Cap Loss >20%)",
        "damage_mechanisms": ["API 571 Overhead Wet H2S / HCl Corrosion"],
        "pre_staged_hours": 120.0,
        "pre_staged_cost_usd": 112000.0,
        "signoff_roles": ["Lead Inspection Engineer", "Process Safety Lead"],
    },
]


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if pct <= 0:
        return sorted_vals[0]
    if pct >= 100:
        return sorted_vals[-1]
    idx = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    if lo == hi:
        return sorted_vals[lo]
    frac = idx - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


class DiscoveryRiskEngine:
    """Probabilistic discovery-growth engine, pre-engineered if-found kits, and shift DiscoveryCase ledger."""

    def __init__(
        self,
        *,
        data_dir: Path,
        plant_store: Any,
        ot_client: OtHistorianClient,
        erp_client: ErpClient,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.plant_store = plant_store
        self.ot_client = ot_client
        self.erp_client = erp_client
        self._v2_loader = UpstreamV2BundleLoader(self.data_dir / "upstream" / "unit5a-v2")
        self._lock = threading.Lock()
        self._cases_by_exercise: dict[str, list[dict[str, Any]]] = {}

    def _load_model_predictions(self, *, as_of_month: str) -> dict[str, Any]:
        pred_path = self.data_dir / "scenario" / "discovery-predictions.json"
        if pred_path.is_file():
            doc = json.loads(pred_path.read_text(encoding="utf-8"))
        else:
            doc = {
                "schema_version": "1.0.0",
                "provenance": "SYNTHETIC",
                "unit_id": "5A",
                "model_backend": "deterministic_local_fallback",
                "model_note": "Precomputed discovery-predictions.json not found; serving empty fallback.",
                "asset_predictions": [],
            }
        # Strict INFO-001 cutoff invariance: T-0 offline predictions must NOT leak into earlier T-12..T-1 replays
        if as_of_month != "T-0":
            return {
                **doc,
                "snapshot_as_of_month": "T-0",
                "cutoff_status": "withheld_before_t0_snapshot",
                "asset_predictions": [],
            }
        return {
            **doc,
            "snapshot_as_of_month": "T-0",
            "cutoff_status": "available_as_of_t0",
        }

    def get_discovery_risk(
        self,
        *,
        exercise_id: str = "EX-DEMO",
        as_of_month: str = "T-0",
        seed: int = MONTE_CARLO_SEED,
        trials: int = MONTE_CARLO_TRIALS,
    ) -> dict[str, Any]:
        """Run deterministic Monte Carlo discovery simulation (AACE RP 112R-20 / 41R-08) grounded in PPC actuals + IOW."""
        if as_of_month not in VALID_MONTH_LABELS:
            raise ValueError(f"Invalid as_of_month {as_of_month!r}; expected one of {VALID_MONTH_LABELS}")

        erp_doc = self._v2_loader.erp
        actuals = erp_doc.get("historical_actuals_2025", [])
        iow_report = self.ot_client.get_iow_drift(as_of_month=as_of_month)
        iow_by_eq = {s["equipment_tag"]: s for s in iow_report["streams"]}
        erp_snap = self.erp_client.get_materials_readiness(as_of_month=as_of_month)
        po_by_item = {p["item_code"]: p for p in erp_snap["purchase_orders"]}

        # Build asset-level risk parameters from TAR-5A-2025 (31-n6) actuals + cutoff-filtered IOW severity
        asset_params: list[dict[str, Any]] = []
        base_hours_total = 0.0
        base_cost_total = 0.0

        for act in actuals:
            tag = str(act["equipment_tag"])
            planned_h = float(act["planned_hours"])
            actual_h = float(act["actual_hours"])
            planned_usd = float(act["planned_cost_usd"])
            actual_usd = float(act["actual_cost_usd"])
            base_hours_total += planned_h
            base_cost_total += planned_usd

            hist_ratio = max(0.0, (actual_h - planned_h) / max(planned_h, 1.0))
            hist_cost_ratio = max(0.0, (actual_usd - planned_usd) / max(planned_usd, 1.0))
            no_defect = bool(act.get("no_defect_found", False))
            bucket = str(act.get("scope_bucket", "Base"))

            stream = iow_by_eq.get(tag)
            cum_iow = int(stream["cumulative_excursion_hours_as_of"]) if stream else 0
            iow_status = str(stream["latest_iow_status_as_of"]) if stream else "no_iow_stream"

            # Trigger probability calibrated from 2025 bucket + cutoff-filtered IOW exposure (never peeking past cutoff)
            base_p = 0.42 if bucket == "Discovery" else (0.28 if bucket == "Emergent" else (0.06 if no_defect else 0.14))
            iow_boost = (
                0.38
                if iow_status == "critical_exceedance"
                else (0.22 if iow_status == "standard_exceedance" else (0.08 if cum_iow > 0 else 0.0))
            )
            trigger_p = round(min(0.92, base_p + iow_boost), 3)

            # Triangular (min, mode, max) conditional growth fraction if discovery occurs
            mode_h = max(0.10, hist_ratio * 0.85 + (0.25 if iow_status == "critical_exceedance" else 0.05))
            min_h = max(0.04, mode_h * 0.45)
            max_h = min(1.35, mode_h * 1.65)
            cost_per_hour = actual_usd / max(actual_h, 1.0)

            asset_params.append(
                {
                    "equipment_tag": tag,
                    "equipment_class": act["equipment_class"],
                    "iso14224_failure_mode": act["iso14224_failure_mode"],
                    "planned_hours": planned_h,
                    "planned_cost_usd": planned_usd,
                    "hist_growth_ratio": round(hist_ratio, 3),
                    "hist_cost_growth_ratio": round(hist_cost_ratio, 3),
                    "iow_status_as_of": iow_status,
                    "cumulative_iow_hours_as_of": cum_iow,
                    "trigger_probability": trigger_p,
                    "min_growth": min_h,
                    "mode_growth": mode_h,
                    "max_growth": max_h,
                    "cost_per_hour": cost_per_hour,
                }
            )

        rng = random.Random(seed)
        trial_hours: list[float] = []
        trial_costs: list[float] = []
        for _ in range(trials):
            sim_h = 0.0
            sim_usd = 0.0
            for ap in asset_params:
                if rng.random() < ap["trigger_probability"]:
                    g = rng.triangular(ap["min_growth"], ap["max_growth"], ap["mode_growth"])
                    add_h = ap["planned_hours"] * g
                    sim_h += add_h
                    sim_usd += add_h * ap["cost_per_hour"]
            trial_hours.append(sim_h)
            trial_costs.append(sim_usd)

        trial_hours.sort()
        trial_costs.sort()

        s_curve = []
        for pct in range(0, 105, 5):
            s_curve.append(
                {
                    "percentile": pct,
                    "discovery_hours": round(_percentile(trial_hours, float(pct)), 1),
                    "discovery_cost_usd": round(_percentile(trial_costs, float(pct)), 2),
                }
            )

        kits_out = []
        for spec in _IF_FOUND_KIT_SPECS:
            po = po_by_item.get(spec["item_code"])
            kits_out.append(
                {
                    **spec,
                    "po_number": po["po_number"] if po else None,
                    "erp_status": po["status"] if po else "Catalog Standby",
                    "kitting_status": po["kitting_status"] if po else "Not Kitted",
                    "warehouse": po["warehouse"] if po else "Stores - REF-A",
                }
            )

        preds = self._load_model_predictions(as_of_month=as_of_month)
        with self._lock:
            cases_copy = copy.deepcopy(self._cases_by_exercise.get(exercise_id, []))

        return {
            "unit_id": "5A",
            "exercise_id": exercise_id,
            "as_of_month": as_of_month,
            "deterministic_base_scope": {
                "planned_hours": round(base_hours_total, 1),
                "planned_cost_usd": round(base_cost_total, 2),
                "basis": "Unit 5A TAR-5A-2025 31-n6 planned scope baseline (separated from discovery contingency).",
            },
            "monte_carlo": {
                "seed": seed,
                "trials": trials,
                "standards": ["AACE RP 112R-20", "AACE RP 41R-08", "API 571", "API 581"],
                "p10_hours": round(_percentile(trial_hours, 10.0), 1),
                "p50_hours": round(_percentile(trial_hours, 50.0), 1),
                "p80_hours": round(_percentile(trial_hours, 80.0), 1),
                "p90_hours": round(_percentile(trial_hours, 90.0), 1),
                "p10_cost_usd": round(_percentile(trial_costs, 10.0), 2),
                "p50_cost_usd": round(_percentile(trial_costs, 50.0), 2),
                "p80_cost_usd": round(_percentile(trial_costs, 80.0), 2),
                "p90_cost_usd": round(_percentile(trial_costs, 90.0), 2),
                "mean_hours": round(sum(trial_hours) / len(trial_hours), 1),
                "mean_cost_usd": round(sum(trial_costs) / len(trial_costs), 2),
                "s_curve_points": s_curve,
            },
            "asset_risk_drivers": sorted(asset_params, key=lambda r: (-r["trigger_probability"], r["equipment_tag"])),
            "if_found_kits": kits_out,
            "model_predictions": preds,
            "logged_discovery_cases": cases_copy,
        }

    def list_cases(self, *, exercise_id: str = "EX-DEMO") -> dict[str, Any]:
        with self._lock:
            return {"unit_id": "5A", "exercise_id": exercise_id, "cases": copy.deepcopy(self._cases_by_exercise.get(exercise_id, []))}

    def log_case(self, payload: DiscoveryCasePayload, *, exercise_id: str = "EX-DEMO") -> dict[str, Any]:
        eq = self.plant_store.get_equipment(payload.equipment_tag)
        if eq is None:
            raise KeyError(f"Unknown Unit 5A equipment tag: {payload.equipment_tag}")
        with self._lock:
            cases = self._cases_by_exercise.setdefault(exercise_id, [])
            case_id = f"DISC-5A-{len(cases) + 1:03d}"
            rec = {
                "case_id": case_id,
                "exercise_id": exercise_id,
                "equipment_tag": payload.equipment_tag,
                "area": eq.get("area", ""),
                "shift_number": payload.shift_number,
                "finding_summary": payload.finding_summary,
                "api_579_part": payload.api_579_part,
                "if_found_kit_code": payload.if_found_kit_code,
                "estimated_additional_hours": round(payload.estimated_additional_hours, 1),
                "estimated_additional_cost_usd": round(payload.estimated_additional_cost_usd, 2),
                "reported_by": payload.reported_by,
                "reported_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "status": "logged_pending_engineering_disposition",
                "required_signoff_roles": [
                    "Lead Inspection Engineer",
                    "Process Safety Lead",
                    "TAR Manager",
                ],
                "advisory_note": (
                    "Shift-level discovery case logged for engineering FFS disposition and DRB scope authorization; "
                    "does not auto-approve work execution."
                ),
            }
            cases.append(rec)
            return copy.deepcopy(rec)
