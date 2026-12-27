"""One dated and authorized source for process state, telemetry and value."""

import os
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from world_bundle_example import DATES, OT, SCHEDULE, example_app, unit5a
from twin.app import create_app


def read(app, route, month="T-0"):
    result = TestClient(app).get(f"/api/v1/{route}", params={"as_of_month": month})
    assert result.status_code == 200, result.text
    return result.json()


def test_process_value_and_telemetry_follow_the_same_month():
    app = example_app()
    for i in (0, 5, 12):
        month = f"T-{12-i}"
        basis = read(app, "process-basis", month)
        value = read(app, "value", month)
        report = read(app, "telemetry/iow", month)
        for view in (basis, value, report):
            assert view["as_of_month"] == month
            assert view["as_of_timestamp_utc"] == DATES[i]
            assert view["bundle_version"] == "example"
        streams = {row["equipment_tag"]: row for row in report["streams"]}
        age = basis["catalyst_aging"]
        assert value["catalyst_aging"] == age
        assert value["products"] == basis["products"]
        assert age["current_wabt_c"] == streams["R-5102"]["latest_value_as_of"] == 301.25 + i
        assert age["guard_wabt_c"] == streams["R-5101"]["latest_value_as_of"] == 294.25 + i
        assert age["remaining_run_hours"] == 900 - i * 60
        assert age["eor_wabt_c"] == 347.5
        assert age["provenance_class"] == "ESTIMATED"
        assert age["model"] == "Example run"
        assert age["elapsed_run_hours"] == 1000 + i * 600
        assert age["aging_rate_degc_per_1000h"] == 1.1
        assert basis["products"]["ulsd"]["sulfur_ppmw"] == streams["E-5104"]["latest_value_as_of"] == 1.25 + i
        assert age["value_basis"] == "WORLD_MODEL"
        assert age["guard_value_basis"] == "DERIVED_FROM_WORLD_MODEL"
        assert len(streams["R-5102"]["points"]) == i + 1
    assert TestClient(app).get("/api/v1/value?as_of_month=T-13").status_code == 422


def test_no_history_never_substitutes_an_archived_value():
    with patch.dict(os.environ, WORLD_BUNDLE_DIR="", WORLD_BUNDLE_URL="", PPC_OBSERVABLE_API_URL=""):
        app = create_app()
    for route in ("value", "process-basis"):
        view = read(app, route)
        assert view["status"] == "not_established"
        assert view["catalyst_aging"]["current_wabt_c"] is None
        assert view["catalyst_aging"]["remaining_run_hours"] is None
        assert view["products"]["ulsd"]["sulfur_ppmw"] is None
    report = read(app, "telemetry/iow")
    assert report["status"] == "not_established"
    assert report["streams"] == report["nii_candidates"] == []
    assert report["summary"]["total_excursion_hours_as_of"] is None
    assert read(app, "value")["ppc_lp_economics"]["ppc_lp_lpo_usd_per_day"] is None


@pytest.mark.parametrize("gap", ["no_model", "no_estimate", "unissued_header", "unissued_point", "role", "null"])
def test_do_not_infer_life_from_the_temperature(gap):
    files = unit5a()
    model = files[OT]["catalyst"]
    if gap == "no_model":
        del files[OT]["catalyst"]
    elif gap == "no_estimate":
        model["points"].pop()
    elif gap == "role":
        model["allowed_roles"] = ["Operator"]
    elif gap == "null":
        model["points"][-1].update(remaining_run_hours=None, not_established_reason="Insufficient history")
    else:
        row = model if gap == "unissued_header" else model["points"][-1]
        row["published_at_utc"] = "2028-04-01T00:00:01Z"
    age = read(example_app(files=files), "value")["catalyst_aging"]
    assert age["remaining_run_hours"] is None
    assert age["current_wabt_c"] == 313.25
    if gap == "null":
        assert age["not_established_reason"] == "Insufficient history"


@pytest.mark.parametrize("gap", ["header", "point", "receipt", "scope", "role", "cutoff", "missing", "observation"])
def test_life_requires_an_authorized_matching_main_point(gap):
    files = unit5a()
    main = files[OT]["asset_streams"][0]
    header = {}
    if gap == "scope":
        header["principal_scope"] = {"tar_p6": ["Someone else"]}
    elif gap == "cutoff":
        header["observable_cutoff"] = "2028-03-31T23:59:59.999999Z"
    elif gap == "role":
        main["allowed_roles"] = ["Auditor"]
    elif gap == "missing":
        main["points"].pop()
    elif gap == "observation":
        main["points"][-1]["value"] = None
    elif gap in ("header", "point"):
        (main if gap == "header" else main["points"][-1])["published_at_utc"] = "2028-04-01T00:00:01Z"
    app = example_app(files=files, header=header)
    if gap == "receipt":
        deliveries = app.state.ot_client._v2_loader.manifest["access_history"]["deliveries"]
        del deliveries["ot"][DATES[-1]]["receipts"]["Planner"]
    age = read(app, "process-basis")["catalyst_aging"]
    assert age["current_wabt_c"] is age["remaining_run_hours"] is None
    if gap == "scope":
        assert age["guard_wabt_c"] is None
    report = read(app, "telemetry/iow")
    for stream in report["streams"]:
        if stream["equipment_tag"] == "R-5102":
            assert stream["latest_value_as_of"] is None
            assert stream["nii_eligible_as_of"] is False


def test_missing_sulfur_and_missing_basis_are_explicit():
    files = unit5a()
    files[OT]["asset_streams"].pop()
    del files[OT]["asset_streams"][0]["value_basis"]
    app = example_app(files=files)
    value = read(app, "value")
    assert value["products"]["ulsd"]["sulfur_ppmw"] is None
    assert value["catalyst_aging"]["value_basis"] == "INHERITED_ASSUMPTION"
    assert read(app, "telemetry/iow")["streams"][0]["value_basis"] == "INHERITED_ASSUMPTION"


def test_cumulative_hours_do_not_leak_an_undelivered_point():
    files = unit5a()
    main = files[OT]["asset_streams"][0]
    main["intrusive_required_regardless_of_iow"] = False
    main["points"][5]["monthly_excursion_hours"] = 74
    for point in main["points"][5:]:
        point["cumulative_excursion_hours"] = 74
    app = example_app(files=files)
    deliveries = app.state.ot_client._v2_loader.manifest["access_history"]["deliveries"]
    del deliveries["ot"][DATES[5]]["receipts"]["Planner"]
    row = read(app, "telemetry/iow")["streams"][0]
    assert row["cumulative_excursion_hours_as_of"] is None
    assert row["points"][-1]["cumulative_excursion_hours"] is None
    assert row["publication_evidence_complete"] is False
    assert row["nii_eligible_as_of"] is False


def test_lp_value_uses_only_issued_schedule_economics_and_keeps_cents():
    files = unit5a()
    files[SCHEDULE]["economics"]["published_at_utc"] = "2028-03-15T00:00:00Z"
    app = example_app(files=files)
    current = read(app, "value")["ppc_lp_economics"]
    assert current["ppc_lp_lpo_usd_per_day"] == 1234.56
    assert current["ppc_lp_lpo_provenance"] == "DERIVED"
    assert current["planned_outage_lpo_usd"] == 12345.60
    assert current["workshop_default_lpo_provenance"] == "SCENARIO_ASSUMPTION"
    assert current["workshop_default_lpo_usd_per_day"] == 2_000_000
    assert read(app, "value", "T-1")["ppc_lp_economics"]["ppc_lp_lpo_usd_per_day"] is None
    assert read(example_app(role="Contractor Reviewer"), "value")["ppc_lp_economics"]["ppc_lp_lpo_usd_per_day"] is None


def test_discovery_cannot_use_the_archived_snapshot_or_invent_clean_hours():
    from world_bundle_example import planning_files

    app = example_app(files=planning_files())
    result = app.state.discovery_engine.get_discovery_risk()
    assert result["model_predictions"]["asset_predictions"] == []
    assert result["monte_carlo"]["p80_cost_usd"] > 0
    rows = {row["equipment_tag"]: row for row in result["asset_risk_drivers"]}
    assert rows["E-5104"]["cumulative_iow_hours_as_of"] == 212
    assert rows["E-5101B"]["value_basis"] == "INHERITED_ASSUMPTION"
    assert all(row["cumulative_iow_hours_as_of"] is None for row in rows.values()
               if row["iow_status_as_of"] == "no_iow_stream")
    with patch.dict(os.environ, WORLD_BUNDLE_DIR="", WORLD_BUNDLE_URL="", PPC_OBSERVABLE_API_URL=""):
        unavailable = create_app().state.discovery_engine.get_discovery_risk()
    assert unavailable["monte_carlo"] is None
    assert unavailable["asset_risk_drivers"] == []


def test_incomplete_history_cannot_justify_an_inspection_alternative_or_contingency():
    from world_bundle_example import planning_files
    from twin.lifecycle_ledgers import build_lifecycle_ledgers

    files = planning_files()
    drum = next(s for s in files[OT]["asset_streams"] if s["equipment_tag"] == "D-5104")
    drum["points"].pop(3)
    state = example_app(files=files).state
    ledger = build_lifecycle_ledgers(data_dir=state.ot_client.data_dir, ot_client=state.ot_client,
                                     discovery_engine=state.discovery_engine)
    item = next(r for r in ledger["rbws_repeat_no_defect_candidates"] if r["equipment_tag"] == "D-5104")
    assert item["iow_excursion_hours_as_of"] is None
    assert item["telemetry_evidence_status"] == "missing_insufficient_evidence"
    assert not item["nii_eligible_as_of"]
    assert state.discovery_engine.get_discovery_risk()["monte_carlo"] is None


def test_process_unknown_to_the_engineer_is_not_zero_hours():
    with patch.dict(os.environ, WORLD_BUNDLE_DIR="", WORLD_BUNDLE_URL="", PPC_OBSERVABLE_API_URL=""):
        client = TestClient(create_app())
    result = client.post("/api/v1/engineering/assess", json=dict(
        equipment_tag="R-5102", replacement_in_kind=True, changes_metallurgy=False,
        modifies_psv_or_safety_device=False, changes_operating_envelope=False, temporary_repair_extension=False,
    )).json()
    assert result["engineering_basis"]["cumulative_iow_excursion_hours"] is None
    assert result["deferral_assessment"]["disposition"] == "incomplete_inputs_review_required"


def test_early_export_does_not_rewrite_observation_calendar():
    bound = DATES[5].replace("Z", ".000000Z")
    app = example_app(header={"observable_cutoff": bound})
    assert read(app, "plant/observations") == [
        {"label": f"T-{12-i}", "at": stamp} for i, stamp in enumerate(DATES)
    ]
    later = read(app, "value", "T-4")
    assert later["as_of_timestamp_utc"] == bound
    assert later["catalyst_aging"]["current_wabt_c"] is None
    assert later["catalyst_aging"]["remaining_run_hours"] is None


def test_configured_history_keeps_planning_and_exploration_local(monkeypatch):
    from twin import planning_answers
    from twin.matcher import AiClientConfig

    class Reader:
        def list_memberships(self, key):
            return [{"user_id": "usr-planner", "email": "j.planner@demo.local", "role": "planner"}]

        def list_exercises(self):
            return [self.get_exercise("EX-DEMO")]

        def get_exercise(self, key):
            return {"id": key, "allow_external_ai": True}

    def no_model(*args, **kwargs):
        pytest.fail("External model must never receive history or the user's question")

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    monkeypatch.setattr(AiClientConfig, "from_env", staticmethod(no_model))
    monkeypatch.setattr(planning_answers, "call_live_ai_chat", no_model)
    monkeypatch.setattr(planning_answers, "call_live_decider", no_model)
    app = example_app(impactweb_client=Reader(), auth_mode="local")
    assert read(app, "auth/mode")["ai_configured"] is False
    assert read(app, "exercises")[0]["allow_external_ai"] is False
    summary = read(app, "matching/side-questions")
    assert summary["live_ai_configured"] is False
    assert summary["exercise_allow_external_ai"] is False
    answer = TestClient(app).post("/api/v1/planning/answer", json={
        "panel": "scope", "question": "How many critical IOW readings?", "turn": "", "use_live_ai": True,
    })
    assert answer.status_code == 200, answer.text
    assert answer.json()["live_access"] == "off"


def test_missing_stream_point_explains_the_gap_and_cannot_clear_a_limit():
    files = unit5a()
    stream = files[OT]["asset_streams"][0]
    stream["points"][-1].update(value=None, iow_status=None, not_established_reason="Sample not available")
    result = read(example_app(files=files), "telemetry/iow")
    assert result["summary"]["critical_exceedance_count"] is None
    assert result["summary"]["standard_exceedance_count"] is None
    assert result["summary"]["total_excursion_hours_as_of"] is None
    row = result["streams"][0]
    assert row["points"][-1]["not_established_reason"] == "Sample not available"
    assert row["limits_basis"] == "INHERITED_ASSUMPTION"


def test_zero_hours_cannot_override_a_critical_reading():
    files = unit5a()
    stream = files[OT]["asset_streams"][0]
    stream["intrusive_required_regardless_of_iow"] = False
    stream["points"][-1].update(value=449.5, iow_status="critical_exceedance")
    result = read(example_app(files=files), "telemetry/iow")
    assert not result["streams"][0]["nii_eligible_as_of"]
    assert not result["nii_candidates"]


def test_an_unconfigured_schedule_and_ledger_cannot_replace_a_missing_lp_estimate(monkeypatch):
    for key in ("WORLD_BUNDLE_DIR", "WORLD_BUNDLE_URL", "PPC_OBSERVABLE_API_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    app = create_app(auth_mode="local")
    plan = app.state.schedule_client.get_schedule_and_simops()
    assert plan["activities"] and plan["schedule_available"]
    assert plan["economics"] == {}
    ledger = read(app, "ledgers/lifecycle")
    assert ledger["margin_usd_per_day"] is None
    assert read(app, "value")["ppc_lp_economics"]["duration_0_3_day_ppc_usd"] is None


def test_engineering_distinguishes_time_above_standard_from_a_critical_reading():
    from world_bundle_example import planning_app

    response = TestClient(planning_app()).post("/api/v1/engineering/assess", json=dict(
        equipment_tag="R-5102", replacement_in_kind=True, changes_metallurgy=False,
        modifies_psv_or_safety_device=False, changes_operating_envelope=False, temporary_repair_extension=False,
    ))
    assert response.status_code == 200
    assessment = response.json()
    assert assessment["engineering_basis"]["limits_basis"] == "INHERITED_ASSUMPTION"
    rationale = assessment["deferral_assessment"]["rationale"]
    assert "standard limit" in rationale and "Critical API" not in rationale


def test_a_reported_gap_survives_the_kpi_read():
    files = unit5a()
    for row in files[OT]["asset_streams"]:
        row["points"][-1].update(value=None, iow_status=None, not_established_reason="Missing sample")
    panel = read(example_app(files=files), "value")
    assert panel["catalyst_aging"]["main_gap_reason"] == "Missing sample"
    assert panel["catalyst_aging"]["guard_gap_reason"] == "Missing sample"
    assert panel["products"]["ulsd"]["not_established_reason"] == "Missing sample"


def test_prefill_and_cut_line_share_the_observation_cutoff():
    from world_bundle_example import planning_files

    files = planning_files()
    files[SCHEDULE]["economics"]["published_at_utc"] = "2028-03-15T00:00:00Z"
    app = example_app(files=files)
    app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
    client = TestClient(app)
    critical = [r["request_id"] for r in app.state.sync_engine.list_scope_items("EX-DEMO") if r["critical_path"]]
    assert critical
    for month in ("T-1", "T-0"):
        margin = read(app, "value", month)["ppc_lp_economics"]["ppc_lp_lpo_usd_per_day"]
        prefill = client.get("/api/v1/change-requests/prefill", params=dict(tag="R-5102", as_of_month=month))
        assert prefill.status_code == 200
        assert prefill.json()["ppc_lp_lpo_usd_per_day"] == margin
        response = client.post("/api/v1/cut-line/evaluate", json=dict(budget_usd=0, as_of_month=month, force_exclude_ids=critical))
        assert response.status_code == 200, response.text[:180]
        result = response.json()
        assert result["as_of_month"] == month
        assert {w["request_id"] for w in result["critical_path_warnings"]} == set(critical)
        assert all(w["lpo_usd_per_day"] == margin for w in result["critical_path_warnings"])


def test_illustrative_duration_is_rounded_once_to_the_nearest_cent():
    from world_bundle_example import ECONOMICS
    files = unit5a()
    files[ECONOMICS].update(lost_margin_cents_per_day=5, planned_lost_margin_cents=50)
    files[SCHEDULE]["economics"].update(lp_daily_outage_margin_usd=0.05, planned_total_lpo_usd=0.50)
    economics = read(example_app(files=files), "value")["ppc_lp_economics"]
    assert economics["duration_0_3_day_ppc_usd"] == 0.02
    assert economics["duration_0_3_day_workshop_usd"] == 600_000


def test_inherited_hours_never_turn_into_verified_exposure_or_invented_excursions():
    from world_bundle_example import planning_files
    from twin.lifecycle_ledgers import build_lifecycle_ledgers

    files = planning_files()
    drum = next(s for s in files[OT]["asset_streams"] if s["equipment_tag"] == "D-5105")
    drum["intrusive_required_regardless_of_iow"] = True
    state = example_app(files=files).state
    report = build_lifecycle_ledgers(data_dir=state.ot_client.data_dir, ot_client=state.ot_client,
                                     discovery_engine=state.discovery_engine)
    rows = {r["equipment_tag"]: r for r in report["rbws_repeat_no_defect_candidates"]}
    for tag in ("D-5104", "D-5105"):
        row = rows[tag]
        assert row["value_basis"] == "INHERITED_ASSUMPTION"
        assert row["iow_excursion_hours_as_of"] == 0
        assert "inherited assumption" in row["rbws_recommendation"].lower()
        assert "verified" not in row["rbws_recommendation"].lower()
        assert "verified" not in row["telemetry_evidence_status"]
    assert rows["D-5104"]["nii_eligible_as_of"] is True
    assert rows["D-5105"]["nii_eligible_as_of"] is False
    assert rows["D-5105"]["telemetry_evidence_status"] != "adverse_iow_excursions_recorded"
    assert "retain intrusive" in rows["D-5105"]["rbws_recommendation"].lower()


def test_static_design_conditions_are_not_operating_readings():
    from twin.matcher import build_topology_facts

    app = example_app()
    for route in ("plant/equipment/R-5102", "plant/equipment/R-5102/context"):
        assert read(app, route)["condition_basis"] == "DESIGN_REFERENCE"
    facts = build_topology_facts({"X": dict(status="active")}, [
        dict(tag="X", operating_temp_c=111, operating_pressure_barg=22),
    ], [])
    fact = dict(facts["X"])["F-X-3"]
    assert "design reference" in fact.lower() and "operates at" not in fact


def test_external_graph_store_never_receives_the_local_bundle_or_supplies_a_stale_schedule(monkeypatch):
    from world_bundle_example import planning_files
    from twin.graph_store import MemoryPlantStore
    from twin import neo4j_store

    class SeparateStore(MemoryPlantStore):
        def __init__(self, shapes_path, **kwargs):
            super().__init__(shapes_path=shapes_path)
            self.projections = []

        def ensure_constraints(self):
            pass

        def needs_plant_reload(self, graph):
            return True

        def project_schedule_4_2(self, schedule_doc):
            self.projections.append(schedule_doc)

        def get_equipment_schedule_links(self, equipment_tag):
            raise AssertionError("Read of a stale schedule")

        def export_cypher(self, *args, **kwargs):
            raise AssertionError("Export of a stale schedule")

    monkeypatch.setattr(neo4j_store, "Neo4jPlantStore", SeparateStore)
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    files = planning_files()
    app = example_app(files=files, neo4j_uri="bolt://unused.invalid")
    app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
    assert isinstance(app.state.store, SeparateStore)
    assert app.state.store.projections == []
    links = read(app, "graph/equipment/E-5101B/schedule-links")
    assert any(r["activity_id"] == "ACT-5A-030" for r in links["activities"])
    graph = TestClient(app).get("/api/v1/graph/export.cypher")
    assert graph.status_code == 200
    assert "no-store" in graph.headers.get("Cache-Control", "")
    assert "ACT-5A-030" in graph.text and "ScopeItem" in graph.text
    assert app.state.store.projections == []

    # Rehydrate persisted scope with no in-memory matching pipeline, as on restart.
    engine = app.state.sync_engine
    links = [line for line in graph.text.splitlines() if "RESOLVES_TO" in line]
    for prefix in ("psv:", "valve:", "inst:", "pipe:"):
        assert any(prefix in line for line in links)
    engine._states.clear()
    engine._pipeline = None
    after = TestClient(app).get("/api/v1/graph/export.cypher")
    assert after.status_code == 200
    assert [line for line in after.text.splitlines() if "RESOLVES_TO" in line] == links
    assert engine._pipeline is None
    assert not app.state.store.projections

    # A saved option writes the scope back before any new matching run.
    persisted = app.state.store._scope_by_exercise
    previous_edges = persisted["EX-DEMO"][1]
    engine.evaluate_cut_line("EX-DEMO", 22_000_000, save_name="Restart check")
    assert engine._pipeline is None
    assert previous_edges and persisted["EX-DEMO"][1] == previous_edges, "restart dropped resolved assets"


def test_a_missing_stream_withholds_unit_totals_but_not_a_known_reading():
    from world_bundle_example import planning_files

    files = planning_files()
    files[OT]["asset_streams"].pop()
    app = example_app(files=files)
    report = read(app, "telemetry/iow")
    assert report["status"] == "partial"
    assert report["summary"]["critical_exceedance_count"] is None
    assert report["summary"]["nii_candidate_count"] is None
    assert report["summary"]["total_excursion_hours_as_of"] is None
    selected = app.state.ot_client.get_iow_drift(equipment_tag="R-5102")
    assert selected["status"] == "established"
    assert selected["summary"]["total_excursion_hours_as_of"] == 492


@pytest.mark.parametrize("last_hours,expected", [(None, None), (4, 0)])
def test_a_work_list_flag_alone_never_supports_an_inspection_offset(last_hours, expected):
    from world_bundle_example import planning_files

    files = planning_files()
    drum = next(s for s in files[OT]["asset_streams"] if s["equipment_tag"] == "D-5105")
    drum["points"][-1]["monthly_excursion_hours"] = last_hours
    app = example_app(files=files)
    engine = app.state.sync_engine
    engine.sync_exercise(use_ai=True, live_ai=False)
    item, = (r for r in engine.list_scope_items("EX-DEMO") if r["nii_candidate"])
    assert item["resolved_tag"] == "D-5105"
    assert "eligible" not in item["damage_mechanism"].lower()
    for month in ("T-1", "T-0"):
        kpis = read(app, "kpis", month)
        summary = kpis["rbi_and_nii_summary"]
        assert summary["nii_candidate_count"] == (1 if month == "T-1" else expected)
        if month == "T-1":
            assert summary["nii_candidates"][0]["value_basis"] == "INHERITED_ASSUMPTION"
        else:
            assert not summary["nii_candidates"]
        context = read(app, "plant/equipment/D-5105/context", month)["inspection_summary"]
        assert "eligible" not in context["corrosion_mechanism"].lower()
        assert context["nii_candidate"] == (month == "T-1")
        draft = engine.change_request_prefill("EX-DEMO", "R-5102", month)
        for response in (kpis, draft):
            offsets = {r["request_id"]: r for r in response["one_in_one_out_offsets"]}
            assert (item["request_id"] in offsets) == (month == "T-1")
            if month == "T-1":
                assert "inherited assumption" in offsets[item["request_id"]]["rationale"].lower()


def test_engineering_never_assigns_inherited_hours_a_modeled_threshold():
    from world_bundle_example import planning_app

    client = TestClient(planning_app())
    for tag in ("E-5101B", "D-5105"):
        response = client.post("/api/v1/engineering/assess", json=dict(
            equipment_tag=tag, replacement_in_kind=True, changes_metallurgy=False,
            modifies_psv_or_safety_device=False, changes_operating_envelope=False, temporary_repair_extension=False,
        ))
        assert response.status_code == 200
        text = response.json()["deferral_assessment"]["rationale"].lower()
        assert "inherited assumption" in text
        assert "above the standard limit" not in text and "zero iow excursions" not in text


@pytest.mark.parametrize("gap", ["review", "later_data_date"])
def test_graph_and_links_cannot_show_a_withheld_plan(monkeypatch, gap):
    from world_bundle_example import planning_files

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    files = planning_files()
    if gap == "review":
        files[SCHEDULE]["shift_reviews"] = []
    else:
        files[SCHEDULE]["data_date_utc"] = "2028-04-02T00:00:00Z"
    app = example_app(files=files)
    assert not app.state.schedule_client.get_schedule_and_simops()["schedule_available"]
    graph = TestClient(app).get("/api/v1/graph/export.cypher")
    assert graph.status_code == 200
    assert "ACT-5A-030" not in graph.text, "graph includes a withheld schedule"
    links = read(app, "graph/equipment/E-5101B/schedule-links")
    assert not links["schedule_available"] and not links["activities"]


@pytest.mark.parametrize("section", ["activities", "logistics_objects", "permits", "equipment", "restricted"])
def test_bay_requires_the_issued_drawing_inputs(monkeypatch, section):
    from world_bundle_example import EQUIPMENT, planning_files

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    files = planning_files()
    if section == "equipment":
        files[EQUIPMENT]["major_equipment"][0]["functional_location"] = "EXAMPLE-MOVED"
    elif section == "restricted":
        files[SCHEDULE]["activities"][0]["allowed_roles"] = ["Unassigned"]
    else:
        field = {"activities": "name", "permits": "issuer_role", "logistics_objects": "name"}[section]
        files[SCHEDULE][section][0][field] = "Example revision"
    client = TestClient(example_app(files=files))
    for asset in ("study", "model"):
        assert client.get(f"/api/v1/schedule/bay/{asset}").status_code == 404


@pytest.mark.parametrize("live", [False, True])
def test_complete_issue_keeps_the_network_and_bay_in_both_bundle_modes(live):
    from world_bundle_example import planning_files

    schedule = example_app(files=planning_files(), live=live).state.schedule_client
    assert schedule.get_schedule_and_simops()["network"]["id"] == "U5A-NET-01"
    for asset in ("bay.svg", "bay.glb"):
        study, raw = schedule.bay_asset(asset, "T-0")
        assert raw and study["baseline_id"] == schedule.projection("schedule")["baseline_id"]


def test_missing_issue_revision_withholds_both_supplements():
    from world_bundle_example import planning_files

    files = planning_files()
    del files[SCHEDULE]["evidence_revision"]
    schedule = example_app(files=files).state.schedule_client
    plan = schedule.get_schedule_and_simops()
    assert plan["schedule_available"]
    assert plan["network"] is None
    assert schedule.bay_asset("bay.svg", "T-0") is None


def test_unconfigured_restart_never_exports_a_previous_schedule(monkeypatch):
    from twin import neo4j_store
    from twin.graph_store import MemoryPlantStore

    class PersistentStore(MemoryPlantStore):
        def ensure_constraints(self):
            pass

    db = None

    def connect(shapes_path, **kwargs):
        nonlocal db
        if db is None:
            db = PersistentStore(shapes_path=shapes_path)
        return db

    monkeypatch.setattr(neo4j_store, "Neo4jPlantStore", connect)
    for setting in ("WORLD_BUNDLE_DIR", "WORLD_BUNDLE_URL", "PPC_OBSERVABLE_API_URL"):
        monkeypatch.delenv(setting, raising=False)
    monkeypatch.setenv("PPC_ROLE", "Planner")
    app = create_app(neo4j_uri="bolt://unused.invalid")
    route = "/api/v1/graph/export.cypher"
    assert "ACT-5A-030" in TestClient(app).get(route).text
    # This is what a previous installation could have left in its database.
    topology = db.summary()
    db.project_schedule_4_2(app.state.schedule_client.graph_schedule())
    assert "ACT-5A-030" in db.export_cypher()
    monkeypatch.setenv("PPC_ROLE", "Unassigned")
    restarted = create_app(neo4j_uri="bolt://unused.invalid")
    assert restarted.state.store is db
    assert TestClient(restarted).get("/api/v1/plant/summary").json() == topology
    assert restarted.state.schedule_4_2_error
    result = TestClient(restarted).get(route)
    assert result.status_code == 200 and "R-5102" in result.text
    assert "ACT-5A-030" not in result.text, "restart exported another role's schedule"
    assert "ACT-5A-030" in db.export_cypher(), "reading a different issue must leave the database alone"


@pytest.mark.parametrize("mode", ["local", "exe"])
def test_standalone_membership_only_belongs_to_the_demo_exercise(monkeypatch, mode):
    from twin import auth

    monkeypatch.delenv("IMPACTWEB_URL", raising=False)
    identity = next(iter(auth.STANDALONE_DEMO_USERS.values()))
    # Use the result of a successful local identity check to isolate exercise binding.
    with patch.object(auth, "decode_jwt", return_value={"sub": identity["id"]}):
        client = TestClient(create_app(auth_mode=mode, jwt_secret="fixture-only", edge_auth_secret="fixture-only"))
        if mode == "local":
            client.headers.update({"Authorization": "Bearer synthetic-user"})
        else:
            client.headers.update({"X-Edge-Auth": "fixture-only", "X-ExeDev-Email": identity["email"]})
        assert client.get("/api/v1/auth/me?exercise_id=EX-DEMO").status_code == 200
        assert client.get("/api/v1/auth/me?exercise_id=EX-OTHER").status_code == 403
