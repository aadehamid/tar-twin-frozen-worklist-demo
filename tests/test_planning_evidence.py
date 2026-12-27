"""Unit 5A reader and offline planning views share publication and permission boundaries."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "apps/twin/backend"))

from world_bundle_example import OT, example_world, planning_app, planning_files
from twin.job_packs_erp import ErpClient
from twin.schedule_simops import P6ScheduleClient, optimize_schedule_cutline
from twin.telemetry_iow import OtHistorianClient, VALID_MONTH_LABELS


class Published:
    def __init__(self, rows):
        self.rows = rows

    def query(self, **kwargs):
        assert kwargs["unit_id"] == "5A" and kwargs["session_token"] == "session"
        return copy.deepcopy(self.rows[kwargs["dataset"]])


def test_complete_and_denied_projections():
    erp = ErpClient(data_dir=DATA)
    schedule = P6ScheduleClient(data_dir=DATA)
    for i, month in enumerate(VALID_MONTH_LABELS):
        materials = erp.get_materials_readiness(as_of_month=month)
        records = {r["kind"]: r for r in materials["review_records"]}
        assert len(records["repairs"]["entries"]) == 8
        assert ("board" in records) == (i >= 8)
        assert ("work_order" in records) == (i >= 10)
        assert ("assignments" in records) == (i == 12)
        assert {it["item_code"] for it in materials["items"]} == {p["item_code"] for p in materials["purchase_orders"]}
        plan = schedule.get_schedule_and_simops(as_of_month=month)
        assert plan["schedule_available"] == (i == 12)
        assert bool(plan["craft_daily_caps"]) == (i >= 10)
        if i < 12:
            assert plan["calendars"] == plan["shift_reviews"] == plan["activities"] == []
            assert plan["shift_hours"] is plan["total_shifts"] is plan["window_start_utc"] is None
            continue
        assert plan["data_date_utc"] == "2028-03-15T00:00:00Z"
        assert plan["baseline_id"] == "BL-TAR-5A-2028-REV1"
        assert len(plan["activities"]) == 26 and len(plan["shift_loading"]) == 56
        review, = plan["shift_reviews"]
        assert review["active_shifts"] == [24, 26, 28] and review["clearance"] is None
        assert review["route"]["overlapping_activity_ids"] == []
        assert set(review["affected_areas"]) == {"510-C", "510-D"}
        assert materials["envelope"]["source_revision"].startswith("unit5a-v2:d70af85c")


def test_contractor_views_respect_ppc_grants_in_all_months():
    opts = {"data_dir": DATA, "ppc_role": "Contractor Reviewer"}
    erp, schedule, ot = ErpClient(**opts), P6ScheduleClient(**opts), OtHistorianClient(**opts)
    for month in VALID_MONTH_LABELS:
        m = erp.get_materials_readiness(as_of_month=month)
        assert m["purchase_orders"] == m["substitutions"] == m["items"] == m["review_records"] == []
        assert ot.get_iow_drift(as_of_month=month)["streams"] == []
        plan = schedule.get_schedule_and_simops(as_of_month=month)
        assert plan["economics"] == {}
        assert bool(plan["shift_reviews"]) == (month == "T-0")
    result = optimize_schedule_cutline(schedule_client=schedule, max_direct_budget_usd=4_000_000)
    assert result["lp_daily_outage_margin_usd"] is None
    assert result["projected_lpo_usd"] is None and not result["all_constraints_feasible"]


def test_authenticated_live_header_and_role_are_not_backfilled_from_local_files():
    schedule = json.loads((DATA / "upstream/unit5a-v2/schedule/unit5a-p6-baseline.json").read_bytes())
    header = {k: v for k, v in schedule.items()
              if k not in ("activities", "permits", "logistics_objects", "economics", "shift_reviews")}
    header.update(_section="header", baseline_id="OTHER", total_shifts=60, shift_hours=10)
    activity = {**schedule["activities"][0], "_section": "activities"}
    live = Published({"schedule": [header, activity], "people": [], "erp": []})
    opts = {"data_dir": DATA, "ppc_session_token": "session", "observable_reader": live}
    result = P6ScheduleClient(**opts).get_schedule_and_simops()
    assert result["baseline_id"] == "OTHER" and result["total_shifts"] == 60
    assert result["shift_hours"] == 10 and result["economics"] == {}
    assert result["craft_daily_caps"] == {} and result["shift_reviews"] == []
    assert result["activities"][0]["estimated_manhours"] == (
        result["activities"][0]["duration_shifts"] * activity["headcount_per_shift"] * 10)
    assert result["envelope"]["data_mode"] == "ppc_live"
    assert "unit5a-v2:" not in result["envelope"]["source_revision"]
    m = ErpClient(**opts).get_materials_readiness()
    assert m["purchase_orders"] == m["items"] == m["review_records"] == []
    header["published_at_utc"] = "2028-04-01T00:00:01Z"
    future = P6ScheduleClient(**opts).get_schedule_and_simops()
    assert not future["schedule_available"] and future["activities"] == []
    assert future["baseline_id"] is None and future["total_shifts"] is None


@pytest.mark.parametrize("kind", ["denied", "malformed", "missing"])
def test_reader_errors_never_reveal_the_projection(kind):
    from twin.observable import EvidenceUnavailable
    class Broken:
        def query(self, **kwargs):
            if kind == "denied":
                raise PermissionError("private details")
            return [{}]
    opts = dict(data_dir=DATA, observable_reader=Broken(), ppc_session_token=None if kind == "missing" else "session")
    for read in (P6ScheduleClient(**opts).get_schedule_and_simops, ErpClient(**opts).get_materials_readiness):
        with pytest.raises(EvidenceUnavailable) as err:
            read()
        assert "private details" not in str(err.value)


def test_foreign_scope_and_roles_are_never_treated_as_internal():
    from twin.observable import EvidenceUnavailable
    with pytest.raises(EvidenceUnavailable):
        ErpClient(data_dir=DATA, ppc_role="").get_materials_readiness()
    with pytest.raises(EvidenceUnavailable):
        ErpClient(data_dir=DATA, ppc_role="admin").get_materials_readiness()
    rec = ErpClient(data_dir=DATA).get_materials_readiness()["review_records"][0]
    fake = Published({"erp": [{**rec, "_section": "review_records"}]})
    snap = ErpClient(data_dir=DATA, ppc_role="Contractor Reviewer", ppc_session_token="session",
                     observable_reader=fake).get_materials_readiness()
    assert snap["review_records"] == []


def test_one_issued_calendar_and_lookback():
    sys.path.insert(0, str(ROOT / "apps/impactweb/backend"))
    from impactweb.planning import issued_calendar
    from twin.asset_context import list_temporary_repairs
    assert issued_calendar(DATA / "scenario") == {"planned_start": "2028-05-01", "freeze_date": "2028-03-15",
                                                   "duration_days": 28}
    docs = ErpClient(data_dir=DATA).sections("erp", "T-3")
    repairs = list_temporary_repairs([{"request_id": "WR-5A-0020", "resolved_tag": "E-5104"}],
                                     records=docs["review_records"])
    assert len(repairs) == 8
    assert all(r["installed_date"] is None and not r["closed"] for r in repairs)
    tr = next(r for r in repairs if r["repair_id"] == "TR-510-03")
    assert tr["request_id"] == "WR-5A-0016" and not tr["covered"]
    assert tr["source_document"] == "DOC-PDF-04" and tr["page"] == 1


def test_work_pack_depends_on_scope_and_on_the_issued_drawing(monkeypatch):
    from twin.app import create_app
    state = create_app(scenario_dir=DATA / "scenario", shapes_path=ROOT / "specs/shapes.ttl", auth_mode="local").state
    engine = state.sync_engine
    engine.sync_exercise("EX-DEMO")
    registry = state.job_pack_registry

    def packages(month="T-0"):
        snap = registry.list_packages(scope_items=engine.list_scope_items("EX-DEMO"), as_of_month=month)
        if month == "T-3":
            assert not snap["authorities"] and not snap["contractors"]
        return {row["equipment_tag"]: row for row in snap["packages"]}

    assert packages("T-3")["E-5101B"]["planning_basis"] is None
    before = packages()
    assert not any(p["current_revision"]["stale"] for p in before.values())
    basis = before["E-5101B"]["planning_basis"]
    assert basis["order"]["release_authority"] is None and basis["order"]["drawing"]["revision"] == "1"
    assert basis["request_status"] == "confirmation_required"
    assert basis["order"]["finding"]["step_id"] == "S20"
    assert basis["assignments"]["links"][1]["method_review"]["status"] == "unresolved"
    spare, kit = basis["materials"]["lines"]
    assert spare["required"] and not spare["staged_qty"] and spare["promise_at_utc"] < spare["need_at_utc"]
    assert not kit["required"] and kit["staged_qty"] == 1
    assert basis["unmet_quantity"] == 1 and basis["approval_applies_to_current_revision"]
    assert packages("T-2")["E-5101B"]["planning_basis"]["materials"] is None
    original = registry.erp_client.sections

    def revise(dataset, month):
        rows = original(dataset, month)
        if dataset == "erp":
            order = next(r for r in rows["review_records"] if r["kind"] == "work_order")
            order["drawing"]["revision"] = "2"
        return rows

    monkeypatch.setattr(registry.erp_client, "sections", revise)
    after = packages()
    assert [k for k, v in after.items() if v["current_revision"]["stale"]] == ["E-5101B"]
    assert not after["E-5101B"]["planning_basis"]["approval_applies_to_current_revision"]
    monkeypatch.setattr(registry.erp_client, "sections", original)
    engine.decide_review(exercise_id="EX-DEMO", request_id="WR-5A-0147", reviewer="Planner",
                         reason="Reviewed the exchanger report", action="accept", tag="E-5101B")
    after = packages()
    assert [k for k, v in after.items() if v["current_revision"]["stale"]] == ["E-5101B"]
    assert after["E-5101B"]["planning_basis"]["request_status"] == "confirmed"
    assert not after["E-5101B"]["planning_basis"]["approval_applies_to_current_revision"]
    assert packages("T-2")["E-5101B"]["planning_basis"]["request_status"] == "confirmation_required"
    item = engine._get_state("EX-DEMO").scope_items["WR-5A-0147"]
    for status in ("deferred", "screened_out", "rejected", "deleted"):
        monkeypatch.setitem(item, "status", status)
        pack = packages()["E-5101B"]
        gate = next(g for g in pack["cold_eyes_gates"] if g["gate_id"] == "engineering_basis")
        assert gate["status"] == "outside_active_scope" and "IMPACT Web" in gate["reason"]
        retired = pack["planning_basis"]
        assert retired["request_status"] == "outside_active_scope"
        assert not retired["approval_applies_to_current_revision"]


def test_contractor_does_not_get_internal_work_packages(monkeypatch):
    from twin.app import create_app
    monkeypatch.setenv("PPC_ROLE", "Contractor Reviewer")
    state = create_app(scenario_dir=DATA / "scenario", shapes_path=ROOT / "specs/shapes.ttl", auth_mode="local").state
    snap = state.job_pack_registry.list_packages()
    assert snap["packages"] == []
    assert snap["erp_readiness"]["items"] == []
    assert state.schedule_client.get_schedule_and_simops()["shift_reviews"]


def test_graph_respects_the_issue_and_earlier_work_packs_hide_future_part_numbers(monkeypatch):
    from twin.app import create_app
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    with TestClient(create_app(scenario_dir=DATA / "scenario", auth_mode="local")) as client:
        path = "/api/v1/graph/equipment/E-5101B/schedule-links"
        assert client.get(path).json()["activities"]
        early = client.get(path, params={"as_of_month": "T-3"})
        assert early.status_code == 200 and early.json()["activities"] == []
        assert not early.json()["schedule_available"]
        p = client.get("/api/v1/job-packs", params={"as_of_month": "T-12"}).json()
        for pkg in p["packages"]:
            assert not pkg["missing_bom_item_codes"]
            assert set(pkg["required_item_codes"]) <= {m["item_code"] for m in pkg["materials"]}


def test_a_live_server_session_is_not_a_guest_credential(monkeypatch):
    from twin.app import create_app
    monkeypatch.setenv("PPC_OBSERVABLE_API_URL", "https://ppc.invalid")
    monkeypatch.delenv("PPC_SESSION_TOKEN", raising=False)
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    with TestClient(create_app(scenario_dir=DATA / "scenario", auth_mode="local")) as client:
        assert client.get("/api/v1/auth/mode").json()["demo_open_access"] is False
        for route in ("graph/equipment/E-5101B/schedule-links", "plant/equipment/E-5101B/context",
                      "plant/temporary-repairs", "kpis", "telemetry/iow", "job-packs", "value"):
            assert client.get(f"/api/v1/{route}").status_code == 401, route


def test_projection_predictions_and_purchase_details_never_fill_restricted_rows(monkeypatch):
    from twin.app import create_app
    monkeypatch.setenv("PPC_ROLE", "Contractor Reviewer")
    state = create_app(scenario_dir=DATA / "scenario", auth_mode="local").state
    report = state.discovery_engine.get_discovery_risk()
    assert not report["model_predictions"]["asset_predictions"]
    assert report["if_found_kits"] == []
    assert not report["deterministic_base_scope"]["record_count"]


def test_ledger_reads_each_dataset_once_from_the_same_reader(monkeypatch):
    from twin.app import create_app
    from twin.lifecycle_ledgers import build_lifecycle_ledgers
    from twin.observable import ObservableClient
    calls = []
    original = ObservableClient._project

    def count(self, dataset):
        calls.append(dataset)
        return original(self, dataset)

    state = planning_app(scenario_dir=DATA / "scenario", auth_mode="local").state
    monkeypatch.setattr(ObservableClient, "_project", count)
    build_lifecycle_ledgers(data_dir=DATA, ot_client=state.ot_client, discovery_engine=state.discovery_engine)
    assert sorted(calls) == ["erp", "ot", "people", "schedule"]


@pytest.mark.parametrize("role", ["TAR Manager", "Contractor Reviewer"])
def test_an_unavailable_register_never_satisfies_a_gate(role, monkeypatch):
    from twin.app import create_app
    monkeypatch.setenv("PPC_ROLE", role)
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    with TestClient(create_app(scenario_dir=DATA / "scenario", auth_mode="local")) as http:
        http.app.state.sync_engine.sync_exercise()
        checklist = http.get("/api/v1/kpis").json()["cold_eyes_checklist"]
        gate, = (g for g in checklist["gates"] if g["id"] == "lookback_repairs_locked")
        assert not gate["passed"] and "unavailable" in gate["actual"].lower()
        assert not checklist["ready_for_cold_eyes"]
        for path, payload in [("cut-line/evaluate", {"budget_usd": 22000000}),
                              ("engineering/assess", {"equipment_tag": "E-5101B"})]:
            assert http.post(f"/api/v1/{path}", json=payload).status_code == 503
        assert http.get("/api/v1/plant/temporary-repairs").status_code == 503
        ctx = http.get("/api/v1/plant/equipment/E-5101B/context").json()
        assert not ctx["repair_register_available"]
        assert bool(ctx["prior_tar_history"]) == (role == "TAR Manager")


def test_unreleased_calendar_cannot_show_a_green_order():
    result = ErpClient(data_dir=DATA, ppc_role="TAR Manager").get_materials_readiness()
    assert result["tar_start_utc"] is None
    assert result["purchase_orders"]
    assert result["summary"]["at_risk_slip_count"] is None
    assert all(p["slips_past_tar_start"] is None for p in result["purchase_orders"])
    orders = {p["po_number"][-4:]: p["feasibility_status"] for p in result["purchase_orders"]}
    assert orders["0104"] == orders["0115"] == "at_risk"
    assert orders["0129"] == "pending_technical_substitution"
    assert orders["0101"] == "timing_unverified"


def test_cost_history_retains_the_variance_label():
    from twin.app import create_app
    with TestClient(create_app(scenario_dir=DATA / "scenario", auth_mode="local")) as http:
        history = http.get("/api/v1/plant/equipment/E-5101B/context").json()["epcc_cost_history"]
        assert history["variance_driver"] and history["estimated_cost_usd"] == 88000


def test_pinned_authority_and_role_receipt_are_required_independently():
    from twin.observable import EvidenceUnavailable

    schedule = P6ScheduleClient(data_dir=DATA, world=example_world(planning_files()), world_mode="pinned")
    access = schedule._v2_loader.manifest["access_history"]
    receipt = access["deliveries"]["schedule"]["2028-03-15T00:00:00Z"]["receipts"].pop("Planner")
    hidden = schedule.get_schedule_and_simops(as_of_month="T-0")
    assert not hidden["schedule_available"] and not hidden["shift_reviews"]
    assert hidden["economics"]
    assert receipt["receipt_id"] and "Planner" in access["offline_principals"]
    grant, = access["grants"][access["offline_principals"]["Planner"]]
    grant["start_utc"] = "2028-04-01T00:00:01Z"
    with pytest.raises(EvidenceUnavailable):
        schedule.get_schedule_and_simops(as_of_month="T-0")


def test_receipts_cover_individual_events_and_stream_assessments():
    ot = OtHistorianClient(data_dir=DATA, world=example_world(planning_files()), world_mode="pinned")
    history = ot._v2_loader.manifest["access_history"]
    final = "2028-04-01T00:00:00Z"
    history["deliveries"]["ot"][final]["receipts"]["Planner"]["available_at_utc"] = "2028-04-01T00:00:01Z"
    rows = ot.get_iow_drift()["streams"]
    assert rows and all(len(row["points"]) == 12 and "nii_rationale" not in row for row in rows)
    erp = ErpClient(data_dir=DATA)
    history = erp._v2_loader.manifest["access_history"]
    for batch in history["deliveries"]["erp"].values():
        batch["receipts"].pop("Planner", None)
    material = erp.get_materials_readiness()
    assert not material["review_records"] and not material["purchase_orders"] and not material["items"]


@pytest.mark.parametrize("case", [
    "other_role", "other_principal", "denial", "expired", "recorded_late", "unknown_key", "wrong_branch", "no_principal",
    "missing_dataset", "bad_deliveries", "missing_receipt", "mismatched_receipt", "early_receipt",
])
def test_replay_cannot_use_another_principal_or_its_later_authority(case):
    from twin.observable import EvidenceUnavailable

    client = P6ScheduleClient(data_dir=DATA, world=example_world(planning_files()), world_mode="pinned")
    history = client._v2_loader.manifest["access_history"]
    grants = history["grants"][history["offline_principals"]["Planner"]]
    receipt = history["deliveries"]["schedule"]["2028-03-15T00:00:00Z"]["receipts"]["Planner"]
    if case == "other_role":
        grants[0]["role"] = "Contractor Reviewer"
    elif case == "other_principal":
        history["offline_principals"]["Planner"] = history["offline_principals"]["Contractor Reviewer"]
    elif case == "denial":
        grants.append({**grants[0], "effect": "deny", "recorded_at_utc": "2028-03-31T00:00:00Z"})
    elif case == "expired":
        grants[0]["end_utc"] = "2028-04-01T00:00:00Z"
    elif case == "recorded_late":
        grants[0]["recorded_at_utc"] = "2028-04-01T00:00:01Z"
    elif case == "unknown_key":
        grants[0]["assume"] = True
    elif case == "wrong_branch":
        history["context"]["branch"] = "other"
    elif case == "no_principal":
        del history["offline_principals"]["Planner"]
    elif case == "missing_dataset":
        del history["deliveries"]["schedule"]
    elif case == "bad_deliveries":
        history["deliveries"] = []
    else:
        if case == "mismatched_receipt":
            receipt["receipt_id"] = "other"
        elif case == "missing_receipt":
            del receipt["receipt_id"]
        else:
            receipt["available_at_utc"] = "2028-03-14T23:59:59Z"
        result = client.get_schedule_and_simops()
        assert result["economics"] and not result["activities"] and not result["schedule_available"]
        return
    with pytest.raises(EvidenceUnavailable):
        client.get_schedule_and_simops()


def test_access_is_checked_at_cutoff_after_the_role_received_the_schedule():
    client = P6ScheduleClient(data_dir=DATA, world=example_world(planning_files()), world_mode="pinned")
    history = client._v2_loader.manifest["access_history"]
    grant, = history["grants"][history["offline_principals"]["Planner"]]
    grant["recorded_at_utc"] = grant["start_utc"] = "2028-03-20T00:00:00Z"
    snapshot = client.get_schedule_and_simops()
    assert snapshot["schedule_available"] and snapshot["data_date_utc"] == "2028-03-15T00:00:00Z"


def test_no_invalid_telemetry_is_a_receipt():
    client = OtHistorianClient(data_dir=DATA, world=example_world(planning_files()), world_mode="pinned")
    client._v2_loader.manifest["access_history"]["deliveries"]["ot"] = {}
    for stream in client.world.slices[OT]["asset_streams"]:
        stream["points"] = [{"published_at_utc": "bad date"}]
    assert client.get_iow_drift()["streams"] == []


def test_public_observation_clock_matches_ppc_and_rejects_unknown_dates(monkeypatch):
    from twin.app import create_app

    endpoint = "/api/v1/plant/observations"
    source = DATA / "upstream/unit5a-v2/ot/unit5a-iow-telemetry-t12-t0.json"
    months = json.loads(source.read_bytes())["timeline_months"]
    assert [row["label"] for row in months] == [f"T-{i}" for i in range(12, -1, -1)]
    expected = [{"label": row["label"], "at": row["timestamp_utc"]} for row in months]
    monkeypatch.setenv("PPC_OBSERVABLE_API_URL", "https://ppc.invalid")
    monkeypatch.delenv("PPC_SESSION_TOKEN", raising=False)
    with TestClient(create_app(scenario_dir=DATA / "scenario", auth_mode="local"),
                    raise_server_exceptions=False) as client:
        # Public clock on a closed server, with no credentials, role or activity details.
        assert client.get("/api/v1/plant/temporary-repairs").status_code == 401
        assert client.get(endpoint).json() == expected
        timeline = client.app.state.ot_client._v2_loader.ot["timeline_months"]
        for change in ({"label": "T-0"}, {"timestamp_utc": "unknown"}, {"timestamp_utc": None}, {}):
            timeline[3] = {**months[3], **change} if change else {}
            result = client.get(endpoint)
            assert result.status_code == 503 and result.headers["cache-control"] == "no-store"
            assert "2028" not in result.text
        timeline[3] = months[3]
        timeline.pop()
        assert client.get(endpoint).status_code == 503
