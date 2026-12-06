"""Slice B2: Seed-pinned Monte Carlo discovery risk (AACE RP 112R-20 / 41R-08), API 579 if-found kits, and shift DiscoveryCase workflow."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import random
import sqlite3
import threading
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from twin.contracts import UpstreamV2BundleLoader
from twin.job_packs_erp import ErpClient, RevisionConflictError, TAR_START_DT
from twin.telemetry_iow import OtHistorianClient, VALID_MONTH_LABELS, _parse_aware_utc

MONTE_CARLO_SEED = 20280501
MONTE_CARLO_TRIALS = 2000

Api579PartKey = Literal[
    "API 579-1 Part 4 (General Metal Loss)",
    "API 579-1 Part 5 (Local Metal Loss)",
    "API 579-1 Part 6 (Pitting Corrosion)",
    "API 579-1 Part 8 (Weld Misalignment / Shell Distortion)",
    "API 579-1 Part 9 (Crack-Like Flaws / HTHA Screening)",
    "API 579-1 Part 10 (Creep / Bulging)",
]

VALID_API_579_PARTS: tuple[str, ...] = (
    "API 579-1 Part 4 (General Metal Loss)",
    "API 579-1 Part 5 (Local Metal Loss)",
    "API 579-1 Part 6 (Pitting Corrosion)",
    "API 579-1 Part 8 (Weld Misalignment / Shell Distortion)",
    "API 579-1 Part 9 (Crack-Like Flaws / HTHA Screening)",
    "API 579-1 Part 10 (Creep / Bulging)",
)


class DiscoveryCasePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    equipment_tag: str = Field(min_length=2, max_length=32)
    shift_number: int = Field(ge=1, le=56)
    finding_summary: str = Field(min_length=5, max_length=1000)
    api_579_part: Api579PartKey
    if_found_kit_code: str | None = Field(default=None, max_length=40)
    estimated_additional_hours: float = Field(ge=0.0, le=5000.0)
    estimated_additional_cost_usd: float = Field(ge=0.0, le=5_000_000.0)
    expected_epoch: int | None = Field(default=None, ge=1)


_IF_FOUND_KIT_SPECS: list[dict[str, Any]] = [
    {
        "kit_id": "KIT-IF-01",
        "item_code": "REFA-U5A-MAT-012",
        "equipment_tags": ["E-5101B", "H-5101"],
        "kit_name": "If-Found Weld-Overlay & Alloy Patch Kit (H-5101/E-5101B)",
        "supported_api_579_parts": [
            "API 579-1 Part 4 (General Metal Loss)",
            "API 579-1 Part 5 (Local Metal Loss)",
            "API 579-1 Part 10 (Creep / Bulging)",
        ],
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
        "supported_api_579_parts": [
            "API 579-1 Part 5 (Local Metal Loss)",
            "API 579-1 Part 6 (Pitting Corrosion)",
        ],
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
        "supported_api_579_parts": [
            "API 579-1 Part 8 (Weld Misalignment / Shell Distortion)",
            "API 579-1 Part 9 (Crack-Like Flaws / HTHA Screening)",
        ],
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
        "supported_api_579_parts": [
            "API 579-1 Part 4 (General Metal Loss)",
            "API 579-1 Part 5 (Local Metal Loss)",
        ],
        "api_579_ffs_trigger": "API 579-1 Part 5 (Top-Tray Corrosion / Valve Cap Loss >20%)",
        "damage_mechanisms": ["API 571 Overhead Wet H2S / HCl Corrosion"],
        "pre_staged_hours": 120.0,
        "pre_staged_cost_usd": 112000.0,
        "signoff_roles": ["Lead Inspection Engineer", "Process Safety Lead"],
    },
]

_KIT_BY_CODE: dict[str, dict[str, Any]] = {spec["item_code"]: spec for spec in _IF_FOUND_KIT_SPECS}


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
    """Probabilistic discovery-growth engine, validated API 579 if-found kits, and durable shift DiscoveryCase ledger."""

    def __init__(
        self,
        *,
        data_dir: Path,
        plant_store: Any,
        ot_client: OtHistorianClient,
        erp_client: ErpClient,
        state_db_path: Path | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.plant_store = plant_store
        self.ot_client = ot_client
        self.erp_client = erp_client
        self._state_db_path = Path(state_db_path) if state_db_path else None
        self._v2_loader = UpstreamV2BundleLoader(self.data_dir / "upstream" / "unit5a-v2")
        self._lock = threading.Lock()
        self._cases_by_key: dict[tuple[str, int], list[dict[str, Any]]] = {}
        if self._state_db_path is not None:
            self._init_db()

    def _init_db(self) -> None:
        assert self._state_db_path is not None
        self._state_db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self._state_db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS wave_b_discovery_cases (
                    exercise_id TEXT NOT NULL,
                    exercise_epoch INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY (exercise_id, exercise_epoch)
                )
                """
            )
            conn.commit()

    def _load_cases(self, exercise_id: str, exercise_epoch: int) -> list[dict[str, Any]]:
        key = (exercise_id, exercise_epoch)
        if key in self._cases_by_key:
            return self._cases_by_key[key]
        if self._state_db_path is not None:
            with sqlite3.connect(self._state_db_path) as conn:
                row = conn.execute(
                    "SELECT payload_json FROM wave_b_discovery_cases WHERE exercise_id = ? AND exercise_epoch = ?",
                    (exercise_id, exercise_epoch),
                ).fetchone()
            if row is not None:
                loaded = json.loads(row[0])
                self._cases_by_key[key] = loaded
                return loaded
        self._cases_by_key[key] = []
        return self._cases_by_key[key]

    def _save_cases(self, exercise_id: str, exercise_epoch: int, cases: list[dict[str, Any]]) -> None:
        if self._state_db_path is None:
            return
        blob = json.dumps(cases, sort_keys=True)
        with sqlite3.connect(self._state_db_path) as conn:
            conn.execute(
                """
                INSERT INTO wave_b_discovery_cases (exercise_id, exercise_epoch, payload_json)
                VALUES (?, ?, ?)
                ON CONFLICT(exercise_id, exercise_epoch) DO UPDATE SET payload_json = excluded.payload_json
                """,
                (exercise_id, exercise_epoch, blob),
            )
            conn.commit()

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
        exercise_epoch: int = 1,
        as_of_month: str = "T-0",
        seed: int = MONTE_CARLO_SEED,
        trials: int = MONTE_CARLO_TRIALS,
    ) -> dict[str, Any]:
        """Run deterministic Monte Carlo discovery simulation (AACE RP 112R-20 / 41R-08) with uncontaminated Base vs Growth."""
        if as_of_month not in VALID_MONTH_LABELS:
            raise ValueError(f"Invalid as_of_month {as_of_month!r}; expected one of {VALID_MONTH_LABELS}")

        timeline = self._v2_loader.ot["timeline_months"]
        cutoff_ts = timeline[VALID_MONTH_LABELS.index(as_of_month)]["timestamp_utc"]
        cutoff_dt = _parse_aware_utc(cutoff_ts)
        if cutoff_dt is None:
            raise ValueError(f"Invalid timeline cutoff timestamp {cutoff_ts!r}")

        erp_doc = self._v2_loader.erp
        actuals = erp_doc.get("historical_actuals_2025", [])
        iow_report = self.ot_client.get_iow_drift(as_of_month=as_of_month)
        iow_by_eq = {s["equipment_tag"]: s for s in iow_report["streams"]}
        erp_snap = self.erp_client.get_materials_readiness(as_of_month=as_of_month)
        po_by_item = {p["item_code"]: p for p in erp_snap["purchase_orders"]}

        # Separate Base scope strictly from Emergent and Discovery historical buckets
        bucket_totals: dict[str, dict[str, float]] = {
            "Base": {"planned_hours": 0.0, "actual_hours": 0.0, "planned_cost_usd": 0.0, "actual_cost_usd": 0.0, "count": 0},
            "Emergent": {"planned_hours": 0.0, "actual_hours": 0.0, "planned_cost_usd": 0.0, "actual_cost_usd": 0.0, "count": 0},
            "Discovery": {"planned_hours": 0.0, "actual_hours": 0.0, "planned_cost_usd": 0.0, "actual_cost_usd": 0.0, "count": 0},
        }
        asset_params: list[dict[str, Any]] = []

        for act in actuals:
            tag = str(act["equipment_tag"])
            planned_h = float(act["planned_hours"])
            actual_h = float(act["actual_hours"])
            planned_usd = float(act["planned_cost_usd"])
            actual_usd = float(act["actual_cost_usd"])
            bucket = str(act.get("scope_bucket", "Base"))
            if bucket in bucket_totals:
                bucket_totals[bucket]["planned_hours"] += planned_h
                bucket_totals[bucket]["actual_hours"] += actual_h
                bucket_totals[bucket]["planned_cost_usd"] += planned_usd
                bucket_totals[bucket]["actual_cost_usd"] += actual_usd
                bucket_totals[bucket]["count"] += 1

            hist_ratio = max(0.0, (actual_h - planned_h) / max(planned_h, 1.0))
            hist_cost_ratio = max(0.0, (actual_usd - planned_usd) / max(planned_usd, 1.0))
            no_defect = bool(act.get("no_defect_found", False))

            stream = iow_by_eq.get(tag)
            cum_iow = int(stream["cumulative_excursion_hours_as_of"]) if stream else 0
            iow_status = str(stream["latest_iow_status_as_of"]) if stream else "no_iow_stream"

            base_p = 0.42 if bucket == "Discovery" else (0.28 if bucket == "Emergent" else (0.06 if no_defect else 0.14))
            iow_boost = (
                0.38
                if iow_status == "critical_exceedance"
                else (0.22 if iow_status == "standard_exceedance" else (0.08 if cum_iow > 0 else 0.0))
            )
            trigger_p = round(min(0.92, base_p + iow_boost), 3)

            mode_h = max(0.10, hist_ratio * 0.85 + (0.25 if iow_status == "critical_exceedance" else 0.05))
            min_h = max(0.04, mode_h * 0.45)
            max_h = min(1.35, mode_h * 1.65)
            cost_per_hour = actual_usd / max(actual_h, 1.0)

            asset_params.append(
                {
                    "equipment_tag": tag,
                    "equipment_class": act["equipment_class"],
                    "scope_bucket_2025": bucket,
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
        # Filter execution-shift discovery cases strictly by published_at_utc <= cutoff_dt (INFO-001)
        with self._lock:
            all_cases = copy.deepcopy(self._load_cases(exercise_id, exercise_epoch))
        visible_cases = [
            c
            for c in all_cases
            if (_parse_aware_utc(c.get("published_at_utc")) or datetime.max.replace(tzinfo=timezone.utc)) <= cutoff_dt
        ]

        base_only = bucket_totals["Base"]
        return {
            "unit_id": "5A",
            "exercise_id": exercise_id,
            "exercise_epoch": exercise_epoch,
            "as_of_month": as_of_month,
            "as_of_timestamp_utc": cutoff_ts,
            "valid_api_579_parts": list(VALID_API_579_PARTS),
            "deterministic_base_scope": {
                "scope_bucket": "Base",
                "record_count": int(base_only["count"]),
                "planned_hours": round(base_only["planned_hours"], 1),
                "planned_cost_usd": round(base_only["planned_cost_usd"], 2),
                "basis": "Unit 5A TAR-5A-2025 31-n6 Base-bucket planned scope ONLY (excludes Emergent and Discovery rows).",
            },
            "historical_growth_buckets_2025": {
                "Emergent": {
                    "record_count": int(bucket_totals["Emergent"]["count"]),
                    "planned_hours": round(bucket_totals["Emergent"]["planned_hours"], 1),
                    "actual_hours": round(bucket_totals["Emergent"]["actual_hours"], 1),
                    "planned_cost_usd": round(bucket_totals["Emergent"]["planned_cost_usd"], 2),
                    "actual_cost_usd": round(bucket_totals["Emergent"]["actual_cost_usd"], 2),
                },
                "Discovery": {
                    "record_count": int(bucket_totals["Discovery"]["count"]),
                    "planned_hours": round(bucket_totals["Discovery"]["planned_hours"], 1),
                    "actual_hours": round(bucket_totals["Discovery"]["actual_hours"], 1),
                    "planned_cost_usd": round(bucket_totals["Discovery"]["planned_cost_usd"], 2),
                    "actual_cost_usd": round(bucket_totals["Discovery"]["actual_cost_usd"], 2),
                },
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
            "logged_discovery_cases": visible_cases,
            "visible_discovery_case_count": len(visible_cases),
        }

    def list_cases(self, *, exercise_id: str = "EX-DEMO", exercise_epoch: int = 1) -> dict[str, Any]:
        with self._lock:
            cases = copy.deepcopy(self._load_cases(exercise_id, exercise_epoch))
        return {"unit_id": "5A", "exercise_id": exercise_id, "exercise_epoch": exercise_epoch, "cases": cases}

    def log_case(
        self,
        payload: DiscoveryCasePayload,
        *,
        actor_name: str,
        actor_user_id: str,
        actor_role: str,
        exercise_id: str = "EX-DEMO",
        exercise_epoch: int = 1,
    ) -> dict[str, Any]:
        if payload.expected_epoch is not None and payload.expected_epoch != exercise_epoch:
            raise RevisionConflictError(
                f"Stale exercise epoch {payload.expected_epoch}; active epoch is {exercise_epoch}"
            )
        eq = self.plant_store.get_equipment(payload.equipment_tag)
        if eq is None:
            raise KeyError(f"Unknown Unit 5A equipment tag: {payload.equipment_tag}")

        if payload.if_found_kit_code:
            kit = _KIT_BY_CODE.get(payload.if_found_kit_code)
            if kit is None:
                raise ValueError(
                    f"Unknown if_found_kit_code {payload.if_found_kit_code!r}; expected one of {sorted(_KIT_BY_CODE)}"
                )
            if payload.equipment_tag not in kit["equipment_tags"]:
                raise ValueError(
                    f"If-found kit {payload.if_found_kit_code} is staged for {kit['equipment_tags']}, "
                    f"not {payload.equipment_tag}"
                )
            if payload.api_579_part not in kit["supported_api_579_parts"]:
                raise ValueError(
                    f"If-found kit {payload.if_found_kit_code} does not support {payload.api_579_part!r}; "
                    f"supported parts: {kit['supported_api_579_parts']}"
                )

        # Logical execution publication timestamp derived from turnaround shift (1..56, 12h each starting May 1, 2028)
        shift_pub_dt = TAR_START_DT + timedelta(hours=(payload.shift_number - 1) * 12)
        shift_pub_ts = shift_pub_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

        with self._lock:
            cases = self._load_cases(exercise_id, exercise_epoch)
            case_id = f"DISC-5A-{len(cases) + 1:03d}"
            rec = {
                "case_id": case_id,
                "exercise_id": exercise_id,
                "exercise_epoch": exercise_epoch,
                "equipment_tag": payload.equipment_tag,
                "area": eq.get("area", ""),
                "shift_number": payload.shift_number,
                "finding_summary": payload.finding_summary,
                "api_579_part": payload.api_579_part,
                "if_found_kit_code": payload.if_found_kit_code,
                "estimated_additional_hours": round(payload.estimated_additional_hours, 1),
                "estimated_additional_cost_usd": round(payload.estimated_additional_cost_usd, 2),
                "reported_by": actor_name,
                "actor_user_id": actor_user_id,
                "actor_role": actor_role,
                "published_at_utc": shift_pub_ts,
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
            self._save_cases(exercise_id, exercise_epoch, cases)
            return copy.deepcopy(rec)
