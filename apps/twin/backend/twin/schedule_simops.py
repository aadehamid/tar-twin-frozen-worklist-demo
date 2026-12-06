"""Slice C1: Primavera P6 schedule client, 4D shift-level SIMOPS clash detector, craft loading, and LPO cut-line optimizer."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field

from twin.contracts import ConnectorEnvelope, DataMode, UpstreamV2BundleLoader
from twin.telemetry_iow import VALID_MONTH_LABELS, _parse_aware_utc

SIMOPS_ADVISORY_LABEL = "potential SIMOPS conflict"


class CutLineOptimizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_direct_budget_usd: float = Field(ge=100_000.0, le=50_000_000.0)
    max_duration_days: int = Field(default=28, ge=14, le=45)
    as_of_month: str = Field(default="T-0", max_length=8)


class P6ScheduleClient:
    """Dual-mode P6 schedule reader supporting authenticated PPC observable `evidence/schedule` or verified `unit5a-v2/schedule/`."""

    def __init__(
        self,
        *,
        data_dir: Path,
        live_ppc_url: str | None = None,
        ppc_session_token: str | None = None,
        ppc_role: str = "Planner",
        observable_reader: Any | None = None,
        http_timeout: float = 2.0,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.live_ppc_url = live_ppc_url.rstrip("/") if live_ppc_url else None
        self.ppc_session_token = (ppc_session_token or "").strip() or None
        self.ppc_role = (ppc_role or "Planner").strip()
        self._observable_reader = observable_reader
        self._http_timeout = http_timeout
        self._v2_loader = UpstreamV2BundleLoader(self.data_dir / "upstream" / "unit5a-v2")

    def _try_fetch_live_schedule(self, cutoff_ts: str) -> tuple[list[dict[str, Any]] | None, str | None, str | None]:
        if self._observable_reader is not None:
            if not self.ppc_session_token:
                return None, None, "Missing PPC_SESSION_TOKEN for schedule observable reader; using unit5a-v2."
            try:
                raw = self._observable_reader.query(
                    session_token=self.ppc_session_token,
                    requested_role=self.ppc_role,
                    schema="evidence",
                    unit_id="5A",
                    dataset="schedule",
                    as_of_utc=cutoff_ts,
                )
                if not isinstance(raw, list) or not all(isinstance(r, dict) and "_section" in r for r in raw):
                    return None, None, "Schedule observable reader returned malformed records."
                return raw, "ppc_p6_observable_reader", None
            except Exception as exc:
                return None, None, f"Schedule observable reader rejected/failed ({type(exc).__name__}); using unit5a-v2."

        if not self.live_ppc_url or not self.ppc_session_token:
            return None, None, None
        try:
            resp = httpx.get(
                f"{self.live_ppc_url}/api/v1/observable/query",
                headers={"Authorization": f"Bearer {self.ppc_session_token}"},
                params={
                    "schema": "evidence",
                    "unit_id": "5A",
                    "dataset": "schedule",
                    "requested_role": self.ppc_role,
                    "as_of_utc": cutoff_ts,
                },
                timeout=self._http_timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            records = data if isinstance(data, list) else (data.get("records") if isinstance(data, dict) else None)
            if not isinstance(records, list) or not all(isinstance(r, dict) and "_section" in r for r in records):
                return None, None, "Live PPC schedule endpoint returned malformed records."
            return records, "ppc_p6_live", None
        except Exception as exc:
            return None, None, f"Live PPC schedule endpoint unavailable ({type(exc).__name__}); using unit5a-v2."

    def get_schedule_and_simops(self, *, as_of_month: str = "T-0") -> dict[str, Any]:
        """Return cutoff-accurate P6 baseline vs current activities, 56-shift craft loading, and 4D SIMOPS clashes."""
        if as_of_month not in VALID_MONTH_LABELS:
            raise ValueError(f"Invalid as_of_month {as_of_month!r}")

        timeline = self._v2_loader.ot["timeline_months"]
        cutoff_ts = timeline[VALID_MONTH_LABELS.index(as_of_month)]["timestamp_utc"]
        cutoff_dt = _parse_aware_utc(cutoff_ts)
        if cutoff_dt is None:
            raise ValueError(f"Corrupt cutoff timestamp {cutoff_ts!r}")

        sched_doc = self._v2_loader.schedule
        people_doc = self._v2_loader.people
        craft_caps: dict[str, int] = {k: int(v) for k, v in people_doc.get("craft_daily_caps", {}).items()}

        live_configured = bool(self.live_ppc_url or self._observable_reader is not None)
        live_records, live_source, live_err = self._try_fetch_live_schedule(cutoff_ts)
        if live_records is not None:
            raw_activities = [r for r in live_records if r.get("_section") == "activities"]
            raw_logistics = [r for r in live_records if r.get("_section") == "logistics_objects"]
            raw_permits = [r for r in live_records if r.get("_section") == "permits"]
            econ_rows = [r for r in live_records if r.get("_section") == "economics"]
            raw_econ = econ_rows[0] if econ_rows else sched_doc.get("economics", {})
            actual_mode: DataMode = "ppc_live"
            source_system = live_source or "ppc_p6_live"
            live_status = "connected"
        else:
            raw_activities = sched_doc.get("activities", [])
            raw_logistics = sched_doc.get("logistics_objects", [])
            raw_permits = sched_doc.get("permits", [])
            raw_econ = sched_doc.get("economics", {})
            actual_mode = "ppc_projection_v2"
            source_system = "ppc_unit5a_v2_p6_projection"
            live_status = "fallback_to_projection" if live_configured else "projection_configured"

        def _visible(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
            out = []
            for row in rows:
                pub_dt = _parse_aware_utc(row.get("published_at_utc"))
                if pub_dt is not None and pub_dt <= cutoff_dt:
                    cleaned = copy.deepcopy(row)
                    cleaned.pop("_section", None)
                    out.append(cleaned)
            return out

        activities = _visible(raw_activities)
        for act in activities:
            act["slip_shifts"] = int(act["current_finish_shift"]) - int(act["baseline_finish_shift"])
            act["duration_shifts"] = int(act["current_finish_shift"]) - int(act["current_start_shift"]) + 1
            act["estimated_manhours"] = act["duration_shifts"] * int(act["headcount_per_shift"]) * 12

        logistics = _visible(raw_logistics)
        permits = _visible(raw_permits)
        econ_pub = _parse_aware_utc(raw_econ.get("published_at_utc"))
        economics = copy.deepcopy(raw_econ) if (econ_pub is not None and econ_pub <= cutoff_dt) else {}
        economics.pop("_section", None)

        # 56-shift craft loading vs per-shift cap (daily cap covers 2x12h shifts -> daily combined <= craft_daily_caps)
        total_shifts = int(sched_doc.get("total_shifts", 56))
        shift_loading: list[dict[str, Any]] = []
        cap_exceedances: list[dict[str, Any]] = []
        for shift in range(1, total_shifts + 1):
            by_craft: dict[str, int] = {}
            for act in activities:
                if int(act["current_start_shift"]) <= shift <= int(act["current_finish_shift"]):
                    craft = str(act["primary_craft"])
                    by_craft[craft] = by_craft.get(craft, 0) + int(act["headcount_per_shift"])
            total_hc = sum(by_craft.values())
            shift_loading.append({"shift": shift, "total_headcount": total_hc, "by_craft": by_craft})

        # Daily 2-shift combined craft headcount vs EPG craft_daily_caps
        for day in range(1, (total_shifts // 2) + 1):
            s1 = shift_loading[(day - 1) * 2]["by_craft"]
            s2 = shift_loading[(day - 1) * 2 + 1]["by_craft"]
            for craft, cap in craft_caps.items():
                daily_total = s1.get(craft, 0) + s2.get(craft, 0)
                if daily_total > cap:
                    cap_exceedances.append(
                        {
                            "day": day,
                            "shifts": [(day - 1) * 2 + 1, day * 2],
                            "craft": craft,
                            "scheduled_headcount": daily_total,
                            "epg_daily_cap": cap,
                            "excess_headcount": daily_total - cap,
                        }
                    )

        simops_clashes = detect_simops_clashes(permits=permits, activities=activities, logistics=logistics)

        envelope: ConnectorEnvelope = self._v2_loader.make_envelope(
            source_system=source_system,
            source_record_id=f"unit5a-p6-schedule:{as_of_month}",
            source_updated_at=cutoff_ts,
            data_mode=actual_mode,
        )

        return {
            "unit_id": "5A",
            "site_code": "SITE-REF-A",
            "as_of_month": as_of_month,
            "as_of_timestamp_utc": cutoff_ts,
            "baseline_id": sched_doc.get("baseline_id", "BL-TAR-5A-2028-REV1"),
            "data_date_utc": sched_doc.get("data_date_utc", "2028-03-15T00:00:00Z"),
            "window_start_utc": sched_doc.get("window_start_utc"),
            "window_end_utc": sched_doc.get("window_end_utc"),
            "total_shifts": total_shifts,
            "shift_hours": int(sched_doc.get("shift_hours", 12)),
            "live_source_status": live_status,
            "live_source_error": live_err,
            "envelope": envelope.model_dump(),
            "economics": economics,
            "craft_daily_caps": craft_caps,
            "summary": {
                "activity_count": len(activities),
                "critical_activity_count": sum(1 for a in activities if a.get("is_critical")),
                "slipped_activity_count": sum(1 for a in activities if a.get("slip_shifts", 0) > 0),
                "permit_count": len(permits),
                "simops_clash_count": len(simops_clashes),
                "craft_cap_exceedance_days": len(cap_exceedances),
                "peak_shift_headcount": max((s["total_headcount"] for s in shift_loading), default=0),
            },
            "activities": activities,
            "logistics_objects": logistics,
            "permits": permits,
            "shift_loading": shift_loading,
            "craft_cap_exceedances": cap_exceedances,
            "simops_clashes": simops_clashes,
        }


def detect_simops_clashes(
    *,
    permits: list[dict[str, Any]],
    activities: list[dict[str, Any]],
    logistics: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Detect 4D shift-level SIMOPS & radiography exclusion clashes across permits, activities, and logistics zones."""
    clashes: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, int, int]] = set()

    # 1) Permit-to-permit clashes in the same area with overlapping shift windows
    for i in range(len(permits)):
        p1 = permits[i]
        for j in range(i + 1, len(permits)):
            p2 = permits[j]
            if p1["area"] != p2["area"]:
                continue
            ov_start = max(int(p1["start_shift"]), int(p2["start_shift"]))
            ov_end = min(int(p1["end_shift"]), int(p2["end_shift"]))
            if ov_start > ov_end:
                continue

            types = {str(p1["permit_type"]), str(p2["permit_type"])}
            elev_diff = abs(float(p1.get("elevation_m", 0.0)) - float(p2.get("elevation_m", 0.0)))
            reason: str | None = None
            severity = "medium"
            if "radiography" in types:
                reason = (
                    f"Radiography exclusion permit overlaps active {sorted(types - {'radiography'})[0] if len(types) > 1 else 'work'} "
                    f"in area {p1['area']} during shifts {ov_start}..{ov_end}."
                )
                severity = "critical"
            elif "heavy_lift" in types and ("hot_work" in types or "confined_space" in types):
                reason = (
                    f"Heavy-lift overhead trajectory (elev delta {elev_diff:.1f}m) overlaps "
                    f"active permit work in area {p1['area']} during shifts {ov_start}..{ov_end}."
                )
                severity = "high"

            if reason is not None:
                ids = tuple(sorted([str(p1["permit_id"]), str(p2["permit_id"])]))
                dedup = (ids[0], ids[1], ov_start, ov_end)
                if dedup in seen_keys:
                    continue
                seen_keys.add(dedup)
                clashes.append(
                    {
                        "clash_id": f"SIMOPS-{len(clashes) + 1:03d}",
                        "severity": severity,
                        "area": p1["area"],
                        "overlap_start_shift": ov_start,
                        "overlap_end_shift": ov_end,
                        "involved_ids": list(ids),
                        "involved_types": sorted(types),
                        "advisory_label": f"{SIMOPS_ADVISORY_LABEL}; requires named site authority deconfliction",
                        "required_authority_roles": ["Area Operations Authority", "Process Safety Lead"],
                        "reason": reason,
                    }
                )

    # 2) Radiography logistics zone (RT-ZONE-*) overlapping non-radiography activities in same area
    for lo in logistics:
        if lo.get("hazard_type") != "radiography":
            continue
        for act in activities:
            if act["area"] != lo["area"]:
                continue
            if "radiography" in act.get("hazard_flags", []):
                continue
            ov_start = max(int(lo["active_start_shift"]), int(act["current_start_shift"]))
            ov_end = min(int(lo["active_end_shift"]), int(act["current_finish_shift"]))
            if ov_start > ov_end:
                continue
            ids = tuple(sorted([str(lo["object_id"]), str(act["activity_id"])]))
            dedup = (ids[0], ids[1], ov_start, ov_end)
            if dedup in seen_keys:
                continue
            seen_keys.add(dedup)
            clashes.append(
                {
                    "clash_id": f"SIMOPS-{len(clashes) + 1:03d}",
                    "severity": "critical",
                    "area": lo["area"],
                    "overlap_start_shift": ov_start,
                    "overlap_end_shift": ov_end,
                    "involved_ids": list(ids),
                    "involved_types": ["radiography_exclusion", str(act["primary_craft"])],
                    "advisory_label": f"{SIMOPS_ADVISORY_LABEL}; requires night-window radiography clearance",
                    "required_authority_roles": ["Area Operations Authority", "Process Safety Lead"],
                    "reason": (
                        f"Gamma radiography zone {lo['object_id']} ({lo['radius_m']}m radius) overlaps "
                        f"activity {act['activity_id']} ({act['name']}) in {lo['area']} shifts {ov_start}..{ov_end}."
                    ),
                }
            )

    clashes.sort(key=lambda c: (0 if c["severity"] == "critical" else (1 if c["severity"] == "high" else 2), c["overlap_start_shift"], c["clash_id"]))
    return clashes


def optimize_schedule_cutline(
    *,
    schedule_client: P6ScheduleClient,
    max_direct_budget_usd: float,
    max_duration_days: int = 28,
    as_of_month: str = "T-0",
) -> dict[str, Any]:
    """Deterministic schedule/craft/LPO cut-line optimizer coupled to PPC $1,979,059.40/day LP outage margin."""
    sched = schedule_client.get_schedule_and_simops(as_of_month=as_of_month)
    activities = sched["activities"]
    econ = sched["economics"]
    lp_daily = float(econ.get("lp_daily_outage_margin_usd", 1_979_059.40))
    craft_caps = sched["craft_daily_caps"]

    # Deterministic per-activity direct cost ($145/manhour) & risk-avoided value score
    scored_acts: list[dict[str, Any]] = []
    for act in activities:
        mh = float(act["estimated_manhours"])
        direct_cost = round(mh * 145.0, 2)
        is_crit = bool(act.get("is_critical"))
        float_h = float(act.get("total_float_hours", 0))
        # Priority score: critical path + zero-float work protected first, then higher risk-reduction per dollar
        priority = (10_000.0 if is_crit else 0.0) + max(0.0, 48.0 - float_h) * 20.0 + (mh / max(direct_cost, 1.0)) * 1000.0
        scored_acts.append(
            {
                "activity_id": act["activity_id"],
                "name": act["name"],
                "area": act["area"],
                "primary_craft": act["primary_craft"],
                "is_critical": is_crit,
                "total_float_hours": float_h,
                "current_start_shift": int(act["current_start_shift"]),
                "current_finish_shift": int(act["current_finish_shift"]),
                "headcount_per_shift": int(act["headcount_per_shift"]),
                "direct_cost_usd": direct_cost,
                "priority_score": round(priority, 3),
            }
        )

    # Always protect critical-path activities first, then pack highest-priority non-critical activities within budget & craft cap
    scored_acts.sort(key=lambda a: (not a["is_critical"], -a["priority_score"], a["activity_id"]))
    selected: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    spent = 0.0
    max_shifts = max_duration_days * 2

    # Track daily craft usage across 28 days to enforce EPG craft_daily_caps
    daily_craft: dict[tuple[int, str], int] = {}

    for act in scored_acts:
        if act["is_critical"]:
            selected.append(act)
            spent += act["direct_cost_usd"]
            for sh in range(act["current_start_shift"], min(act["current_finish_shift"], max_shifts) + 1):
                day = (sh - 1) // 2 + 1
                k = (day, act["primary_craft"])
                daily_craft[k] = daily_craft.get(k, 0) + act["headcount_per_shift"]
            continue

        if spent + act["direct_cost_usd"] > max_direct_budget_usd:
            deferred.append({**act, "defer_reason": "exceeds_direct_budget_cutline"})
            continue

        cap = craft_caps.get(act["primary_craft"], 999)
        craft_ok = True
        for sh in range(act["current_start_shift"], min(act["current_finish_shift"], max_shifts) + 1):
            day = (sh - 1) // 2 + 1
            if daily_craft.get((day, act["primary_craft"]), 0) + act["headcount_per_shift"] > cap:
                craft_ok = False
                break

        if not craft_ok:
            deferred.append({**act, "defer_reason": "exceeds_epg_craft_daily_cap"})
            continue

        selected.append(act)
        spent += act["direct_cost_usd"]
        for sh in range(act["current_start_shift"], min(act["current_finish_shift"], max_shifts) + 1):
            day = (sh - 1) // 2 + 1
            k = (day, act["primary_craft"])
            daily_craft[k] = daily_craft.get(k, 0) + act["headcount_per_shift"]

    projected_finish_shift = max((a["current_finish_shift"] for a in selected), default=0)
    projected_days = round(projected_finish_shift / 2.0, 1)
    planned_days = int(econ.get("planned_duration_days", 28))
    lpo_total_usd = round(projected_days * lp_daily, 2)
    lpo_delta_usd = round((projected_days - planned_days) * lp_daily, 2)

    # Composite efficiency score (0..1): coverage of activities weighted by budget & craft feasibility
    total_acts = max(len(scored_acts), 1)
    coverage_ratio = len(selected) / total_acts
    budget_utilization = min(1.0, spent / max(max_direct_budget_usd, 1.0))
    critical_protected = all(a["is_critical"] for a in selected if a["is_critical"]) and all(
        not a["is_critical"] for a in deferred
    )
    objective_score = round(
        (0.65 * coverage_ratio) + (0.20 * (1.0 if critical_protected else 0.0)) + (0.15 * budget_utilization),
        6,
    )

    budget_feasible = spent <= max_direct_budget_usd
    budget_shortfall = round(max(0.0, spent - max_direct_budget_usd), 2)

    return {
        "unit_id": "5A",
        "as_of_month": as_of_month,
        "max_direct_budget_usd": max_direct_budget_usd,
        "max_duration_days": max_duration_days,
        "budget_feasible": budget_feasible,
        "budget_shortfall_usd": budget_shortfall,
        "lp_daily_outage_margin_usd": lp_daily,
        "projected_duration_days": projected_days,
        "projected_lpo_usd": lpo_total_usd,
        "lpo_delta_vs_baseline_usd": lpo_delta_usd,
        "selected_total_direct_cost_usd": round(spent, 2),
        "critical_path_protected": critical_protected,
        "objective_score": objective_score,
        "selected_count": len(selected),
        "deferred_count": len(deferred),
        "selected_activities": selected,
        "deferred_activities": deferred,
    }
