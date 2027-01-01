"""One question reads one exercise, one dated PPC projection per domain and the existing plant graph."""
from __future__ import annotations

import re
from functools import cached_property

from twin.analyst_query import Dataset, InvalidRead
from twin.asset_context import list_temporary_repairs
from twin.clusters import compute_clusters_and_duplicates, in_scope
from twin.observable import EvidenceUnavailable
from twin.planning_evidence import PlanningQuestion
from twin.scope_comparison import compare_scope
from twin.unit5a_cpm import rotation

SCHEDULE_NOTE = "Plan only. Check Operations reviews and permits before work."
INTAKE_NOTE = "Direct estimates exclude shared setups. Only confirmed equipment links count toward a tag."
SCOPE_NOTE = "Estimates only. No verified savings or change in outage length."
REVIEW_NOTE = "An engineering review is required. No work release or field clearance."
HISTORY_NOTE = ("The 2025 records give labor hours and cost for one turnaround. "
                "They cannot establish elapsed duration or a trend across three cycles.")

# The model receives only these field names. Each row is independently projected below.
FIELDS = {
    "work": "id request tag area kind driver group match proposed risk mandatory downtime critical status score hours cost has_repair open_repair closed_repair",
    "labor": "id request tag area trade hours mandatory",
    "equipment": "id tag area kind sheet envelope description design_barg operating_barg temperature_c",
    "connections": "id origin tag direction line sheet",
    "relief": "id tag",
    "setups": "id kind area tag request hours cost",
    "repairs": "id request tag condition closed",
    "orders": "id tag item status kitting long_lead weeks slack_days late promise feasibility",
    "history": "id tag kind bucket cause failure planned_hours actual_hours variance_hours balance_hours planned_cost actual_cost variance_cost balance_cost",
    "signals": "id tag instrument metric units value status excursion_hours tier limits",
    "risk": "id tag kind failure status excursion_hours probability",
    "activities": "id activity tag area name trade critical hours people shift rotation start finish slip float_hours",
    "permits": "id activity tag area kind status issuer shift start finish",
    "logistics": "id area kind name hazard shift start finish",
    "conflicts": "id area severity involves owner start finish shift",
    "reviews": "id activity permit resource status reviewers start finish shift",
    "loading": "id shift people",
    "coverage": "id crew activity tag area shift day rotation trade people hours critical",
    "overload": "id day trade people capacity excess shift",
    "handback": "id tag revision status mechanical punchlist blinds moc",
    "trades": "id trade hours capacity gap headroom",
}


def _rows(title, source, rows, display, note, numeric="", multiple=""):
    return Dataset(title, source, rows, tuple(display.split()), note, tuple(numeric.split()), tuple(multiple.split()))


def _signal_limits(stream):
    """Use the inherited thresholds with the instrument's own unit."""
    limits = stream.get("limits") or {}
    keys = ("informational", "standard", "critical")
    if any(limits.get(key) is None for key in keys):
        return None
    return ", ".join(f"{key} {limits[key]:g}" for key in keys).capitalize()


def _window(row, start, end):
    a, b = row[start], row[end]
    return {"start": a, "finish": b, "shift": list(range(a, b + 1))}


def _schedule(source, schedule):
    if not schedule["schedule_available"]:
        raise EvidenceUnavailable("No issued schedule for this date and access.")
    ref = schedule["baseline_id"]
    if source == "coverage":
        net = schedule.get("network")
        if not net or not schedule.get("shift_hours"):
            raise EvidenceUnavailable("No matching PPC crew assignments and shift length for this date and role.")
        tasks = {a["activity_id"]: a for a in schedule["activities"]}
        rows = [dict(id=f"{team['crew_id']} @ {s}", crew=team["crew_id"], activity=a["activity_id"],
                     tag=a["equipment_tags"], area=a["area"], shift=s, day=(s + 1) // 2, rotation=rotation(s),
                     trade=team["trade"], people=team["people"], hours=team["people"] * schedule["shift_hours"],
                     critical=a["is_critical"])
                for task in net["tasks"] for a in [tasks[task["activity_id"]]]
                for s in a["scheduled_shifts"] for team in task["assignments"] if team["rotation"] == rotation(s)]
        return _rows("Crew shifts", f"{net['id']} · {ref}", rows, "crew shift trade hours",
                     f"Each assigned person contributes {schedule['shift_hours']:g} planned hours per shift. "
                     "Confirm actual crew coverage before work.",
                     "shift day people hours", "tag")
    if source == "activities":
        rows = [dict(id=a["activity_id"], activity=a["activity_id"], tag=a["equipment_tags"], area=a["area"],
                     trade=a["primary_craft"], name=a["name"], critical=a["is_critical"],
                     hours=a["estimated_manhours"], people=a["headcount_per_shift"], shift=a["scheduled_shifts"],
                     rotation=sorted({rotation(s) for s in a["scheduled_shifts"]}),
                     start=a["current_start_shift"], finish=a["current_finish_shift"], slip=a["slip_shifts"],
                     float_hours=a["total_float_hours"]) for a in schedule["activities"]]
        return _rows("Scheduled activities", ref, rows, "id name area tag trade hours start finish float_hours critical", SCHEDULE_NOTE,
                     "hours people start finish slip float_hours", "tag shift rotation")
    if source == "permits":
        network = schedule.get("network")
        links = network["permit_checks"] if network else {}
        note = "Draft windows can include gaps between working shifts. Operations must verify actual permit status."
        if network:
            ref += " · " + network["id"]
            note += (" The links cover the published checks. A missing link does not waive a permit. "
                     "Area and tag describe the originating permit.")
        else:
            note += " Only originating activities are available. Additional permit dependencies are unknown."
        rows = [dict(id=p["permit_id"], activity=links.get(p["permit_id"], [p["activity_id"]]),
                     tag=p["equipment_tag"], area=p["area"], kind=p["permit_type"],
                     status=p["status"], issuer=p["issuer_role"], **_window(p, "start_shift", "end_shift"))
                for p in schedule["permits"]]
        return _rows("Permits", ref, rows, "id kind status activity", note, "start finish", "shift activity")
    if source == "reviews":
        rows = [dict(id=r["record_id"], activity=r["activity_id"], permit=r["permit_id"],
                     resource=r["resource_id"], status=r["status"], reviewers=r["reviewers"],
                     **_window(r, "start_shift", "end_shift")) for r in schedule["shift_reviews"]]
        return _rows("Issued shift reviews", ref, rows, "id activity permit resource status reviewers start finish shift",
                     "The review window includes gaps between working shifts. It grants no clearance.",
                     "start finish", "reviewers shift")
    if source == "conflicts":
        rows = [dict(id=c["clash_id"], area=c["area"], severity=c["severity"], involves=c["involved_ids"],
                     owner=c["required_authority_roles"], **_window(c, "overlap_start_shift", "overlap_end_shift"))
                for c in schedule["simops_clashes"]]
        return _rows("Potential conflicts", ref, rows, "id severity involves owner", SCHEDULE_NOTE,
                     "start finish", "involves owner shift")
    if source == "logistics":
        rows = [dict(id=r["object_id"], area=r.get("affected_areas") or [r["area"]], kind=r["type"],
                     name=r["name"], hazard=r["hazard_type"], **_window(r, "active_start_shift", "active_end_shift"))
                for r in schedule["logistics_objects"]]
        return _rows("Logistics windows", ref, rows, "id kind name area hazard start finish", SCHEDULE_NOTE, "start finish", "area shift")
    if source == "loading":
        rows = [dict(id=str(r["shift"]), shift=r["shift"], people=r["total_headcount"])
                for r in schedule["shift_loading"]]
        return _rows("Shift loads", ref, rows, "shift people", "Headcounts per shift, not distinct people.", "shift people")
    if source == "overload":
        rows = [dict(id=f"Day {r['day']} · {r['craft']}", day=r["day"], trade=r["craft"], shift=r["shifts"],
                     people=r["scheduled_headcount"], capacity=r["epg_daily_cap"], excess=r["excess_headcount"])
                for r in schedule["craft_cap_exceedances"]]
        return _rows("Daily trade overruns", ref, rows, "id people capacity excess",
                     "Each day counts both shifts. A day can have several trade overruns.", "people day capacity excess", "shift")
    raise InvalidRead


class Evidence:
    def __init__(self, app_state, q: PlanningQuestion, equipment, adjacency):
        self.state = app_state
        self.q = q
        self.month = q.as_of_month
        self.equipment = equipment
        self.adjacency = adjacency

    @cached_property
    def snapshot(self):
        return self.state.sync_engine.planning_snapshot(self.q)

    @cached_property
    def erp(self):
        return self.state.erp_client.sections("erp", self.month)

    @cached_property
    def schedule(self):
        return self.state.schedule_client.get_schedule_and_simops(as_of_month=self.month)

    @cached_property
    def ot(self):
        return self.state.ot_client.get_iow_drift(as_of_month=self.month)

    @cached_property
    def risk(self):
        if not self.erp["historical_actuals_2025"] or not self.ot["streams"]:
            raise EvidenceUnavailable("Discovery requires both issued history and operating evidence.")
        risk = self.state.discovery_engine.get_discovery_risk(
            exercise_id=self.q.exercise_id, exercise_epoch=self.snapshot["epoch"], as_of_month=self.month,
            erp_doc=self.erp, iow_report=self.ot,
        )
        if risk["monte_carlo"] is None:
            raise EvidenceUnavailable("Discovery risk is not established for this observation.")
        return risk

    @cached_property
    def comparison(self):
        return compare_scope(self.q, scenario_dir=self.state.scenario_dir, records=self.erp["review_records"],
                             budget_usd=self.q.budget_usd, **self.snapshot)

    @cached_property
    def active(self):
        if self.month != "T-0" or not self.snapshot["items"]:
            raise EvidenceUnavailable("The synchronized work list is available only at T-0 after sync.")
        return [i for i in self.snapshot["items"] if in_scope(i)]

    @cached_property
    def groups(self):
        return compute_clusters_and_duplicates(scope_items=self.active, scenario_dir=self.state.scenario_dir)

    def has_scope(self):
        if not self.comparison["cases"]:
            raise EvidenceUnavailable("Check the issued estimate, board decision and active scope before comparing options.")

    def record(self, kind):
        rows = [r for r in self.erp["review_records"] if r["kind"] == kind]
        if len(rows) != 1:
            raise EvidenceUnavailable(f"No unique {kind.replace('_', ' ')} record at this cutoff.")
        return rows[0]

    def package(self, tag):
        return self.state.job_pack_registry.preview_package(
            tag, exercise_id=self.q.exercise_id, epoch=self.snapshot["epoch"], as_of_month=self.month,
            scope_items=self.snapshot["items"], erp_rows=self.erp,
        )

    def dataset(self, source):
        if source in {"activities", "permits", "reviews", "conflicts", "loading", "logistics", "overload", "coverage"}:
            return _schedule(source, self.schedule)
        if source in {"equipment", "connections", "relief", "handback"}:
            return self._plant(source)
        if source in {"work", "labor", "trades", "setups"}:
            return self._intake(source)
        return self._records(source)

    @cached_property
    def handback(self):
        """Pin the ledger or its unavailability for this question, including graph construction."""
        if self.month != "T-0":
            return None
        try:
            return self.state.cow_client.preview_handback(self.q.exercise_id, self.snapshot["epoch"])
        except EvidenceUnavailable:
            return None

    def _plant(self, source):
        graph = "Unit 5A · DEXPI plant graph"
        if source == "equipment":
            rows = [dict(id=r["tag"], tag=r["tag"], area=r["area"], kind=r["equipment_class"], sheet=r["sheet"],
                         envelope=r["envelopes"], description=r["description"], design_barg=r["design_pressure_barg"],
                         operating_barg=r["operating_pressure_barg"], temperature_c=r["operating_temp_c"])
                    for r in self.equipment]
            return _rows("Equipment tags", graph, rows, "tag kind area sheet", "Plant design reference, not live measurements.",
                         "design_barg operating_barg temperature_c", "envelope")
        if source == "connections":
            rows = [dict(id=f"{origin} · {way} · {r['tag']}", origin=origin, tag=r["tag"], direction=way,
                         sheet=r["sheet"], line=r["line_number"])
                    for origin, ends in self.adjacency.items() for way, neighbours in ends.items() for r in neighbours]
            return _rows("Process neighbours", graph, rows, "origin direction tag line sheet",
                         "Schematic connectivity does not establish isolation.")
        if source == "relief":
            result = self.state.store.list_relief_protections()
            if not result.get("queried"):
                raise EvidenceUnavailable("Relief links unavailable.")
            return _rows("Relief links", graph, [dict(id=r["psv_tag"], tag=r["protects_tag"]) for r in result["links"]],
                         "id tag", REVIEW_NOTE)
        if self.month != "T-0":
            raise EvidenceUnavailable("No historical handback ledger is available.")
        if self.handback is None:
            raise EvidenceUnavailable("Handback evidence is unavailable for this question.")
        rows = [dict(id=r["envelope_id"], tag=r["equipment_tags"], revision=r["revision"], status=r["pssr_status"],
                     mechanical=r["mechanical_completion_verified"], punchlist=r["punchlist_category_a_closed"],
                     blinds=r["blinds_removed_verified"], moc=r["moc_closures_verified"])
                for r in self.handback]
        return _rows("Handback envelopes", f"Operations · {self.q.exercise_id} · epoch {self.snapshot['epoch']}",
                     rows, "id tag revision status mechanical punchlist blinds moc",
                     "An unstarted review shows incomplete evidence. Only Operations can accept.",
                     "revision", "tag")

    def _intake(self, source):
        key = f"IMPACT Web · {self.q.exercise_id} · epoch {self.snapshot['epoch']}"
        if source == "trades":
            self.has_scope()
            selected = self.comparison["cases"][self.q.scenario]["crafts"]
            rows = [dict(id=k, trade=k, hours=v["hours"], capacity=v["capacity"], gap=v["excess_hours"],
                         headroom=max(0, v["capacity"] - v["hours"]))
                    for k, v in selected.items()]
            return _rows("Trade hours", f"{self.comparison['basis']['record_id']} · {self.q.scenario}",
                         rows, "trade hours capacity gap",
                         "Event limits apply to trade hours. They cannot identify an overloaded crew. Shared setup counts once.",
                         "hours capacity gap headroom")
        if source == "setups":
            rows = [dict(id=g["id"], kind=g["type"], area=g["area"], tag=g["equipment_tags"], request=g["request_ids"],
                         hours=g["shared_hours"], cost=g["shared_cost_usd"])
                    for category in ("scaffold_clusters", "isolation_clusters", "access_clusters") for g in self.groups[category]]
            return _rows("Shared setups", key, rows, "id kind area tag hours cost request",
                         "One charge for each setup in the active intake. No saving until the last user leaves.",
                         "hours cost", "tag request")
        if source == "labor":
            rows = [dict(id=f"{i['request_id']} · {k}", request=i["request_id"], trade=k, area=i["area"],
                         tag=i["resolved_tag"], hours=h, mandatory=i["mandatory"])
                    for i in self.active for k, h in i["estimate_hours_by_craft"].items() if h]
            return _rows("Job and trade lines", key, rows, "id hours tag", INTAKE_NOTE, "hours")
        rows = [dict(id=i["request_id"], request=i["request_id"], tag=i["resolved_tag"], area=i["area"],
                     kind=i["work_type_label"], driver=i["driver"], group=i["source_group"], match=i["match_status"],
                     proposed=i["match_status"] == "needs_review" and i.get("proposal") is not None,
                     risk=i["rbi_tier"], mandatory=i["mandatory"], downtime=i["requires_downtime"],
                     critical=i["critical_path"], status=i["status"], score=i["ript_score"], hours=i["estimate_hours"],
                     cost=i["estimate_cost_usd"], has_repair=None, open_repair=None, closed_repair=None) for i in self.active]
        return _rows("Active requests", key, rows, "id hours area tag", INTAKE_NOTE, "hours cost score")

    def attach_repairs(self, data):
        # The register needs its own dated grant. Absence of the register
        # cannot establish that a request has no open repairs.
        register = self.dataset("repairs")
        opened = {r["request"] for r in register.rows if r["closed"] is False}
        closed = {r["request"] for r in register.rows if r["closed"] is True}
        for item in data.rows:
            item["open_repair"] = item["request"] in opened
            item["closed_repair"] = item["request"] in closed
            item["has_repair"] = item["open_repair"] or item["closed_repair"]
        data.source += " · " + register.source

    def _records(self, source):
        if source == "repairs":
            register = self.record("repairs")
            rows = [dict(id=r["repair_id"], request=r["request_id"], tag=r["parent_equipment"],
                         condition=r["condition"], closed=r["closed"])
                    for r in list_temporary_repairs(None, records=[register])]
            return _rows("Temporary repairs", register["record_id"], rows, "id request tag closed",
                         "A linked request cannot by itself close a repair.")
        if source == "orders":
            orders = self.state.erp_client.materials_from(self.erp, self.month)["purchase_orders"]
            rows = [dict(id=r["po_number"], tag=r["equipment_tag"], item=r["item_name"], kitting=r["kitting_status"],
                         status=r["status"], weeks=r["lead_time_weeks"], long_lead=r["is_long_lead"],
                         promise=r["promised_eta_utc"][:10], late=r["slips_past_tar_start"],
                         slack_days=r["days_slack_to_tar_start"], feasibility=r["feasibility_status"]) for r in orders]
            return _rows("Purchase orders", "PPC · ERPNext purchase events", rows, "id status kitting promise",
                         "Slack uses the outage start. Verify the step need date and physical staging.", "weeks slack_days")
        if source == "history":
            rows = [dict(id=r["actual_id"], tag=r["equipment_tag"], kind=r["equipment_class"], bucket=r["scope_bucket"],
                         cause=r["variance_cause"], failure=r["iso14224_failure_mode"], planned_hours=r["planned_hours"],
                         actual_hours=r["actual_hours"], variance_hours=r["actual_hours"] - r["planned_hours"],
                         planned_cost=r["planned_cost_usd"], actual_cost=r["actual_cost_usd"],
                         variance_cost=r["actual_cost_usd"] - r["planned_cost_usd"],
                         balance_cost=r["planned_cost_usd"] - r["actual_cost_usd"],
                         balance_hours=r["planned_hours"] - r["actual_hours"])
                    for r in self.erp["historical_actuals_2025"]]
            return _rows("Prior work", "PPC · TAR-5A-2025 actuals", rows, "id tag variance_hours cause", HISTORY_NOTE,
                         "planned_hours actual_hours variance_hours balance_hours planned_cost actual_cost variance_cost balance_cost")
        if source == "signals":
            if not self.ot["streams"] or self.ot["status"] != "established":
                raise EvidenceUnavailable("Operating evidence is not established for this observation.")
            rows = [dict(id=r["stream_id"], tag=r["equipment_tag"], instrument=r["instrument_tag"], metric=r["metric_name"],
                         units=r["unit"], value=r["latest_value_as_of"], status=r["latest_iow_status_as_of"],
                         excursion_hours=r["cumulative_excursion_hours_as_of"], tier=r["iow_tier"],
                         limits=_signal_limits(r)) for r in self.ot["streams"]]
            display = "instrument tag value units status tier"
            if re.search(r"\b(?:operating|iow) (?:limits?|windows?)\b", self.q.question, re.I):
                display = "instrument tag limits units"
                if re.search(r"\b(?:readings?|values?|conditions?|status)\b", self.q.question, re.I):
                    display += " value status"
            inherited = [s["equipment_tag"] for s in self.ot["streams"] if s["value_basis"] == "INHERITED_ASSUMPTION"]
            basis = "PPC World Model v2 · IOW · Operating limits are inherited assumptions."
            if inherited:
                basis += " · Inherited assumptions for " + ", ".join(sorted(inherited))
            return _rows("Operating signals", basis, rows, display, REVIEW_NOTE, "excursion_hours")
        if source == "risk":
            rows = [dict(id=r["equipment_tag"], tag=r["equipment_tag"], kind=r["equipment_class"],
                         failure=r["iso14224_failure_mode"], status=r["iow_status_as_of"],
                         excursion_hours=r["cumulative_iow_hours_as_of"],
                         probability=round(r["trigger_probability"] * 100, 2)) for r in self.risk["asset_risk_drivers"]]
            return _rows("Discovery risk", "PPC · 2025 actuals and IOW · discovery model · " + self.risk["operating_basis"], rows,
                         "id probability status failure", "Probabilities are model percentages, not observations.",
                         "excursion_hours probability")
        raise InvalidRead
