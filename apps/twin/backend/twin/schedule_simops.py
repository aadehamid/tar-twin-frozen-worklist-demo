"""Slice C1: Primavera P6 schedule client, 4D shift-level SIMOPS clash detector, craft loading, and LPO cut-line optimizer."""
from __future__ import annotations

from collections import Counter
import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from twin.planning_network import matches_issue, project_network
from twin.world_bundle import EQUIPMENT
from twin.unit5a_bay_access import read_bay
from twin.observable import EvidenceUnavailable, ObservableClient, _parse_aware_utc

BAY_MANIFEST = "8a070c69ea220936a63f35cbae2caf218bc0a19e4062bd6b9667ee2186e1e3e6"
SIMOPS_ADVISORY_LABEL = "potential SIMOPS conflict"

# Unit 5A issue contract. The equality test checks the keys against both PPC
# issues. These IDs can only withhold an answer, never supply calendar values.
REQUIRES_SHIFT_REVIEW = frozenset({"ACT-5A-210"})
# Existing schedule sensitivity only. The scope estimate has its own issued craft rates.
SCHEDULE_RATE_USD_PER_HOUR = 145.0


class CutLineOptimizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_direct_budget_usd: float = Field(ge=100_000.0, le=50_000_000.0)
    max_duration_days: int = Field(default=28, ge=14, le=45)
    as_of_month: str = Field(default="T-0", max_length=8)


def _affected_areas_for_logistics(lo: dict[str, Any]) -> set[str]:
    return set(lo.get("affected_areas") or [lo["area"]])


def _work_calendars(header: dict, rows: dict, reviews: list[dict]) -> dict[str, list[int]]:
    """Bind each non-continuous activity to its issued shifts, never to a hazard label."""
    calendars = {c["calendar_id"]: c["shifts_per_day"] for c in header.get("calendars", [])}
    if len(calendars) != len(header.get("calendars", [])) or calendars.get(header.get("calendar_id")) != 2:
        raise EvidenceUnavailable("Expected the issued two-shift planning calendar")
    activities = {a["activity_id"]: a for a in rows["activities"]}
    resources = {z["object_id"]: z for z in rows["logistics_objects"]}
    permits = {p["permit_id"]: p for p in rows["permits"]}
    by_activity: dict[str, list[int]] = {}
    for review in reviews:
        aid = review.get("activity_id")
        activity = activities.get(aid)
        zone = resources.get(review.get("resource_id"))
        permit = permits.get(review.get("permit_id"))
        shifts = review.get("active_shifts")
        if (not zone or not permit or not activity or aid in by_activity
                or review.get("event_id") != header.get("event_id")
                or review.get("calendar_id") != header.get("calendar_id")
                or review.get("activity_calendar_id") not in calendars
                or permit["activity_id"] != aid or permit["permit_type"] != zone["hazard_type"]
                or (review["start_shift"], review["end_shift"]) != (zone["active_start_shift"], zone["active_end_shift"])
                or not isinstance(shifts, list) or not shifts
                or any(type(s) is not int for s in shifts) or sorted(set(shifts)) != shifts
                or shifts[0] < max(review["start_shift"], permit["start_shift"], activity["current_start_shift"])
                or shifts[-1] > min(review["end_shift"], permit["end_shift"], activity["current_finish_shift"])):
            raise EvidenceUnavailable("Inconsistent PPC shift calendar or review")
        limit = calendars[review["activity_calendar_id"]]
        daily_load = Counter((s - 1) // 2 for s in shifts)
        if type(limit) is not int or not 1 <= limit <= 2 or max(daily_load.values()) > limit:
            raise EvidenceUnavailable("Inconsistent daily shifts on the activity calendar")
        by_activity[aid] = shifts
    return by_activity


class P6ScheduleClient(ObservableClient):
    def bay_asset(self, asset: str, month: str) -> tuple[dict, bytes] | None:
        """The optional illustration has separate receipts for the matching issued plan."""
        if self.live:
            raise EvidenceUnavailable("No bay illustration is pinned to the live row service")
        header, rows, _ = self._issued_schedule(month)
        if not header or not rows["shift_reviews"]:
            return None
        base = self.data_dir / "upstream"
        try:
            master = base / "unit5a-v1/plant/equipment-master.json"
            if not matches_issue(self._v2_loader.schedule, header, rows):
                return None
            if self.world and self.world.slices[EQUIPMENT] != json.loads(master.read_bytes()):
                return None
            principal = self._v2_loader.manifest["access_history"]["offline_principals"][self.ppc_role]
            study, raw = read_bay(
                base / "unit5a-bay", asset, expected_sha256=BAY_MANIFEST, source=base / "unit5a-v2",
                master=master, principal=principal,
                role=self.ppc_role, cutoff=self.cutoff(month)[1],
            )
        except PermissionError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise EvidenceUnavailable("Unable to verify the PPC bay issue") from exc
        if (header["baseline_id"] != study["baseline_id"]
                or not any(row["record_id"] == study["shift_review_id"]
                           and row["event_id"] == study["event_id"]
                           and row["published_at_utc"] == study["published_at_utc"]
                           for row in rows["shift_reviews"])):
            return None
        return study, raw

    def graph_schedule(self) -> dict | None:
        """The graph is a T-0 view of the same validated plan as the schedule screen."""
        header, rows, _ = self._issued_schedule("T-0")
        if not header:
            return None
        return {**header, **{key: rows[key] for key in ("activities", "logistics_objects", "permits")}}

    def _issued_schedule(self, month: str) -> tuple[dict, dict[str, list[dict]], str | None]:
        """Verify a dated schedule before using its rows for a drawing or a forecast."""
        rows = self.sections("schedule", month)
        try:
            return self._check_calendar(rows, month)
        except (TypeError, ValueError, KeyError) as exc:
            raise EvidenceUnavailable("Invalid PPC activity or review data") from exc

    def _check_calendar(self, rows: dict[str, list[dict]], month: str) -> tuple[dict, dict[str, list[dict]], str | None]:
        _, cutoff_dt = self.cutoff(month)
        headers = rows["header"] + rows["metadata"]
        if len(headers) > 1 or len(rows["economics"]) > 1:
            raise EvidenceUnavailable("Ambiguous PPC schedule issue")
        header = headers[0] if headers else {}
        data_date = _parse_aware_utc(header.get("data_date_utc"))
        schedule_available = bool(data_date and data_date <= cutoff_dt and rows["activities"])
        reviews = [r for r in rows["shift_reviews"]
                   if schedule_available and r.get("baseline_id") == header.get("baseline_id")]
        shifts_by_activity = _work_calendars(header, rows, reviews) if reviews else {}
        # The same evidence is required even if a compact header has no
        # baseline ID, or if both the review and its permit were withheld.
        active = {a["activity_id"] for a in rows["activities"]}
        required = REQUIRES_SHIFT_REVIEW & active
        required |= {p["activity_id"] for p in rows["permits"] if p["permit_type"] == "radiography"}
        missing_calendar = schedule_available and not required.issubset(shifts_by_activity)
        if not schedule_available or missing_calendar:
            for section in ("activities", "permits", "logistics_objects", "shift_reviews"):
                rows[section] = []
            note = "An activity calendar is missing. Check the issued schedule." if missing_calendar else None
            return {}, rows, note
        rows["shift_reviews"] = reviews
        total_shifts = header.get("total_shifts")
        shift_hours = header.get("shift_hours")
        if type(total_shifts) is not int or not 1 <= total_shifts <= 366:
            raise EvidenceUnavailable("Invalid PPC schedule horizon")
        if shift_hours is not None and (type(shift_hours) is not int or not 0 < shift_hours <= 24):
            raise EvidenceUnavailable("Invalid PPC shift length")
        for act in rows["activities"]:
            act["slip_shifts"] = int(act["current_finish_shift"]) - int(act["baseline_finish_shift"])
            start, finish = act["current_start_shift"], act["current_finish_shift"]
            if type(start) is not int or type(finish) is not int or not 1 <= start <= finish <= total_shifts:
                raise EvidenceUnavailable("Activity falls outside the PPC schedule")
            act["scheduled_shifts"] = shifts_by_activity.get(act["activity_id"]) or list(range(start, finish + 1))
            act["duration_shifts"] = len(act["scheduled_shifts"])
            act["estimated_manhours"] = (
                act["duration_shifts"] * int(act["headcount_per_shift"]) * shift_hours if shift_hours else None
            )

        return header, rows, None

    def get_schedule_and_simops(self, *, as_of_month: str = "T-0") -> dict[str, Any]:
        header, rows, note = self._issued_schedule(as_of_month)
        schedule_available = bool(header)
        # Older live readers returned a compact metadata row without a roster.
        people = self.people(as_of_month) if not rows["metadata"] else {}
        craft_caps = {k: int(v) for k, v in people.get("craft_daily_caps", {}).items()}
        activities = rows["activities"]
        logistics = rows["logistics_objects"]
        permits = rows["permits"]
        reviews = rows["shift_reviews"]
        economics = next(iter(rows["economics"]), {})
        total_shifts = header.get("total_shifts")

        shift_loading: list[dict[str, Any]] = []
        cap_exceedances: list[dict[str, Any]] = []
        if schedule_available:
            crews: list[dict[str, int]] = [{} for _ in range(total_shifts)]
            for act in activities:
                craft = act["primary_craft"]
                for shift in act["scheduled_shifts"]:
                    crew = crews[shift - 1]
                    crew[craft] = crew.get(craft, 0) + int(act["headcount_per_shift"])
            shift_loading = [{"shift": i, "total_headcount": sum(crew.values()), "by_craft": crew}
                             for i, crew in enumerate(crews, start=1)]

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

        simops_clashes = (
            detect_simops_clashes(permits=permits, activities=activities, logistics=logistics, reviews=reviews)
            if schedule_available
            else []
        )

        return {
            "unit_id": "5A",
            "site_code": "SITE-REF-A",
            "as_of_month": as_of_month,
            "as_of_timestamp_utc": self.cutoff(as_of_month)[0],
            "schedule_available": schedule_available,
            "network": project_network(self, as_of_month, header, rows, people),
            "baseline_id": header.get("baseline_id"),
            "data_date_utc": header.get("data_date_utc"),
            "window_start_utc": header.get("window_start_utc"),
            "window_end_utc": header.get("window_end_utc"),
            "total_shifts": total_shifts,
            "shift_hours": header.get("shift_hours"),
            "calendars": header.get("calendars", []),
            "shift_reviews": reviews,
            "availability_note": note,
            **self.provenance("schedule", as_of_month),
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
    reviews: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Detect 4D shift-level SIMOPS, crane heavy-lift, and cross-area radiography clashes across planned permits & activities."""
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
            draft_note = "planned draft permits" if (p1.get("status") == "draft_planned" or p2.get("status") == "draft_planned") else "permits"
            reason: str | None = None
            severity = "medium"
            if "radiography" in types:
                other = sorted(types - {"radiography"})[0] if len(types) > 1 else "work"
                reason = (
                    f"Radiography exclusion overlaps {other} across {draft_note} "
                    f"in area {p1['area']} during shifts {ov_start}..{ov_end}."
                )
                severity = "critical"
            elif "heavy_lift" in types and ("hot_work" in types or "confined_space" in types):
                reason = (
                    f"Heavy-lift overhead trajectory (elev delta {elev_diff:.1f}m) overlaps "
                    f"active work across {draft_note} in area {p1['area']} during shifts {ov_start}..{ov_end}."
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
                        "geometry_basis": "area_and_elevation_band",
                        "advisory_label": f"{SIMOPS_ADVISORY_LABEL} (planned work); requires named site authority deconfliction",
                        "required_authority_roles": ["Area Operations Authority", "Process Safety Lead"],
                        "reason": reason,
                    }
                )

    # 2) Logistics zones (radiography AND heavy_lift crane swing radii) vs overlapping permits & activities across affected areas
    sources = {review["resource_id"]: review for review in reviews}
    for lo in logistics:
        source = sources.get(lo["object_id"], {})
        hazard = str(lo.get("hazard_type", ""))
        if hazard not in {"radiography", "heavy_lift"}:
            continue
        affected_areas = _affected_areas_for_logistics(lo)
        lo_start = int(lo["active_start_shift"])
        lo_end = int(lo["active_end_shift"])
        radius_m = float(lo.get("radius_m", 0.0))

        # Check logistics zone against planned permits
        for ptw in permits:
            if ptw["area"] not in affected_areas:
                continue
            ptype = str(ptw["permit_type"])
            if ptw["permit_id"] == source.get("permit_id"):
                continue
            if hazard == "heavy_lift" and ptype not in {"confined_space", "hot_work"}:
                continue
            ov_start = max(lo_start, int(ptw["start_shift"]))
            ov_end = min(lo_end, int(ptw["end_shift"]))
            if ov_start > ov_end:
                continue
            ids = tuple(sorted([str(lo["object_id"]), str(ptw["permit_id"])]))
            dedup = (ids[0], ids[1], ov_start, ov_end)
            if dedup in seen_keys:
                continue
            seen_keys.add(dedup)
            clashes.append(
                {
                    "clash_id": f"SIMOPS-{len(clashes) + 1:03d}",
                    "severity": "critical" if hazard == "radiography" else "high",
                    "area": ptw["area"],
                    "overlap_start_shift": ov_start,
                    "overlap_end_shift": ov_end,
                    "involved_ids": list(ids),
                    "involved_types": sorted({hazard, ptype}),
                    "geometry_basis": f"zone_footprint_radius_{radius_m:.0f}m_multi_area",
                    "advisory_label": f"{SIMOPS_ADVISORY_LABEL} (planned work); requires named site authority deconfliction",
                    "required_authority_roles": ["Area Operations Authority", "Process Safety Lead"],
                    "reason": (
                        f"Logistics zone {lo['object_id']} ({lo['name']}, {radius_m:.0f}m radius covering "
                        f"{'/'.join(sorted(affected_areas))}) overlaps planned {ptype} permit {ptw['permit_id']} "
                        f"in {ptw['area']} during shifts {ov_start}..{ov_end}."
                    ),
                }
            )

        # Check radiography AND crane heavy_lift zones against overlapping scheduled activities across all affected areas
        for act in activities:
            if act["area"] not in affected_areas:
                continue
            act_hazards = set(act.get("hazard_flags", []))
            if act["activity_id"] == source.get("activity_id"):
                continue
            if hazard == "heavy_lift":
                # Skip the crane's own heavy-lift activity; flag exposed work (confined space, hot work, work at height, loto)
                if "heavy_lift" in act_hazards:
                    continue
                if not (act_hazards & {"confined_space", "hot_work", "work_at_height", "loto"}):
                    continue
            ov_start = max(lo_start, int(act["current_start_shift"]))
            ov_end = min(lo_end, int(act["current_finish_shift"]))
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
                    "severity": "critical" if hazard == "radiography" else "high",
                    "area": act["area"],
                    "overlap_start_shift": ov_start,
                    "overlap_end_shift": ov_end,
                    "involved_ids": list(ids),
                    "involved_types": [
                        "radiography_exclusion" if hazard == "radiography" else "heavy_lift_zone",
                        str(act["primary_craft"]),
                    ],
                    "geometry_basis": f"zone_footprint_radius_{radius_m:.0f}m_multi_area",
                    "advisory_label": (
                        f"{SIMOPS_ADVISORY_LABEL} (planned work); requires night-window radiography clearance"
                        if hazard == "radiography"
                        else f"{SIMOPS_ADVISORY_LABEL} (planned work); requires lift-plan and area authority deconfliction"
                    ),
                    "required_authority_roles": ["Area Operations Authority", "Process Safety Lead"],
                    "reason": (
                        f"Logistics zone {lo['object_id']} ({lo['name']}, {radius_m:.0f}m radius covering "
                        f"{'/'.join(sorted(affected_areas))}) overlaps planned activity {act['activity_id']} "
                        f"({act['name']}) in {act['area']} shifts {ov_start}..{ov_end}."
                    ),
                }
            )

    clashes.sort(
        key=lambda c: (
            0 if c["severity"] == "critical" else (1 if c["severity"] == "high" else 2),
            c["overlap_start_shift"],
            c["clash_id"],
        )
    )
    return clashes


def optimize_schedule_cutline(
    *,
    schedule_client: P6ScheduleClient,
    max_direct_budget_usd: float,
    max_duration_days: int = 28,
    as_of_month: str = "T-0",
) -> dict[str, Any]:
    """Deterministic schedule/craft/LPO cut-line optimizer with full daily craft-cap, duration, and budget verification."""
    sched = schedule_client.get_schedule_and_simops(as_of_month=as_of_month)
    activities = sched["activities"]
    econ = sched["economics"]
    lp_daily = econ.get("lp_daily_outage_margin_usd")
    craft_caps = sched["craft_daily_caps"]

    if (not sched["schedule_available"] or not sched["shift_hours"] or lp_daily is None
            or not econ.get("planned_duration_days")
            or any(act["primary_craft"] not in craft_caps for act in activities)):
        reason = sched.get("availability_note") or (
            "Missing authorized economics, calendar or craft limits." if activities else
            f"P6 schedule snapshot is not yet published as of {as_of_month}."
        )
        return {
            "unit_id": "5A",
            "as_of_month": as_of_month,
            "schedule_available": False,
            "max_direct_budget_usd": max_direct_budget_usd,
            "max_duration_days": max_duration_days,
            "budget_feasible": False,
            "duration_feasible": False,
            "craft_feasible": False,
            "all_constraints_feasible": False,
            "budget_shortfall_usd": 0.0,
            "lp_daily_outage_margin_usd": lp_daily,
            "projected_duration_days": None,
            "projected_lpo_usd": None,
            "lpo_delta_vs_baseline_usd": None,
            "selected_total_direct_cost_usd": 0.0,
            "critical_path_protected": False,
            "constraint_violations": [reason],
            "objective_score": 0.0,
            "selected_count": 0,
            "deferred_count": 0,
            "selected_activities": [],
            "deferred_activities": [],
        }

    scored_acts: list[dict[str, Any]] = []
    for act in activities:
        mh = float(act["estimated_manhours"])
        direct_cost = round(mh * SCHEDULE_RATE_USD_PER_HOUR, 2)
        is_crit = bool(act.get("is_critical"))
        float_h = float(act.get("total_float_hours", 0))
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
                "scheduled_shifts": act["scheduled_shifts"],
                "direct_cost_usd": direct_cost,
                "priority_score": round(priority, 3),
            }
        )

    def _activity_daily_demand(act: dict[str, Any]) -> dict[tuple[int, str], int]:
        """Aggregate assigned shifts on each day before checking the daily cap."""
        dem: dict[tuple[int, str], int] = {}
        craft = str(act["primary_craft"])
        hc = int(act["headcount_per_shift"])
        for sh in act["scheduled_shifts"]:
            day = (sh - 1) // 2 + 1
            dem[(day, craft)] = dem.get((day, craft), 0) + hc
        return dem

    scored_acts.sort(key=lambda a: (not a["is_critical"], -a["priority_score"], a["activity_id"]))
    selected: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    spent = 0.0
    max_shifts = max_duration_days * 2
    daily_craft: dict[tuple[int, str], int] = {}

    for act in scored_acts:
        act_dem = _activity_daily_demand(act)
        if act["is_critical"]:
            selected.append(act)
            spent += act["direct_cost_usd"]
            for k, add_hc in act_dem.items():
                daily_craft[k] = daily_craft.get(k, 0) + add_hc
            continue

        if int(act["current_finish_shift"]) > max_shifts:
            deferred.append({**act, "defer_reason": "exceeds_max_duration_window"})
            continue

        if spent + act["direct_cost_usd"] > max_direct_budget_usd:
            deferred.append({**act, "defer_reason": "exceeds_direct_budget_cutline"})
            continue

        craft_ok = True
        for (day, craft), add_hc in act_dem.items():
            cap = craft_caps[craft]
            if daily_craft.get((day, craft), 0) + add_hc > cap:
                craft_ok = False
                break

        if not craft_ok:
            deferred.append({**act, "defer_reason": "exceeds_epg_craft_daily_cap"})
            continue

        selected.append(act)
        spent += act["direct_cost_usd"]
        for k, add_hc in act_dem.items():
            daily_craft[k] = daily_craft.get(k, 0) + add_hc

    # Independently audit ALL constraints (budget, duration, and every day/craft cap including mandatory critical path!)
    projected_finish_shift = max((a["current_finish_shift"] for a in selected), default=0)
    projected_days = round(projected_finish_shift / 2.0, 1)
    planned_days = int(econ["planned_duration_days"])
    lpo_total_usd = round(projected_days * lp_daily, 2)
    lpo_delta_usd = round((projected_days - planned_days) * lp_daily, 2)

    constraint_violations: list[str] = []
    budget_feasible = spent <= max_direct_budget_usd
    budget_shortfall = round(max(0.0, spent - max_direct_budget_usd), 2)
    if not budget_feasible:
        constraint_violations.append(
            f"Mandatory critical-path direct cost (${spent:,.2f}) exceeds budget cap (${max_direct_budget_usd:,.2f})."
        )

    duration_feasible = projected_days <= float(max_duration_days)
    if not duration_feasible:
        constraint_violations.append(
            f"Mandatory critical-path duration ({projected_days} days) exceeds max_duration_days ({max_duration_days} days)."
        )

    craft_violation_days: list[dict[str, Any]] = []
    for (day, craft), total_hc in sorted(daily_craft.items()):
        cap = craft_caps[craft]
        if total_hc > cap:
            craft_violation_days.append(
                {"day": day, "craft": craft, "scheduled_headcount": total_hc, "epg_daily_cap": cap}
            )
            constraint_violations.append(
                f"Mandatory critical-path {craft} demand ({total_hc}) exceeds EPG daily cap ({cap}) on day {day}."
            )
    craft_feasible = len(craft_violation_days) == 0

    critical_protected = all(not a["is_critical"] for a in deferred)
    all_constraints_feasible = budget_feasible and duration_feasible and craft_feasible and critical_protected

    # Objective penalizes any budget/duration/craft infeasibility and LPO overrun directly
    total_acts = max(len(scored_acts), 1)
    coverage_ratio = len(selected) / total_acts
    lpo_penalty = max(0.0, (projected_days - planned_days) * 0.15)
    craft_penalty = min(0.30, len(craft_violation_days) * 0.05)
    if not budget_feasible or not duration_feasible:
        objective_score = 0.0
    else:
        objective_score = round(
            max(0.0, (0.65 * coverage_ratio) + (0.20 if critical_protected else 0.0) + (0.15 if craft_feasible else 0.0) - lpo_penalty - craft_penalty),
            6,
        )

    return {
        "unit_id": "5A",
        "as_of_month": as_of_month,
        "schedule_available": True,
        "max_direct_budget_usd": max_direct_budget_usd,
        "max_duration_days": max_duration_days,
        "budget_feasible": budget_feasible,
        "duration_feasible": duration_feasible,
        "craft_feasible": craft_feasible,
        "all_constraints_feasible": all_constraints_feasible,
        "budget_shortfall_usd": budget_shortfall,
        "craft_violation_days": craft_violation_days,
        "constraint_violations": constraint_violations,
        "lp_daily_outage_margin_usd": lp_daily,
        "projected_duration_days": projected_days,
        "projected_lpo_usd": lpo_total_usd,
        "lpo_delta_vs_baseline_usd": lpo_delta_usd,
        "labor_rate_usd_per_hour": SCHEDULE_RATE_USD_PER_HOUR,
        "selected_total_direct_cost_usd": round(spent, 2),
        "critical_path_protected": critical_protected,
        "objective_score": objective_score,
        "selected_count": len(selected),
        "deferred_count": len(deferred),
        "selected_activities": selected,
        "deferred_activities": deferred,
    }
