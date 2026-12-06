"""Acceptance and regression tests for Wave A: Slice A1 (OT/IOW drift & NII) and Slice A2 (isolation, cascades, MOC/deferral)."""
from __future__ import annotations

import copy
import sys
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
TWIN_BACKEND = REPO_ROOT / "apps" / "twin" / "backend"
if str(TWIN_BACKEND) not in sys.path:
    sys.path.insert(0, str(TWIN_BACKEND))

from twin.app import create_app as create_twin_app  # noqa: E402
from twin.isolation_engineering import verify_positive_isolation  # noqa: E402
from twin.telemetry_iow import OtHistorianClient  # noqa: E402


def _make_client() -> TestClient:
    app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
    )
    return TestClient(app)


def test_slice_a1_telemetry_iow_t0_and_strict_cutoff_invariance():
    client = _make_client()

    r_t0 = client.get("/api/v1/telemetry/iow", params={"as_of_month": "T-0"})
    assert r_t0.status_code == 200
    body = r_t0.json()
    assert body["unit_id"] == "5A"
    assert body["advisory_role"] == "operating_context_only"
    assert body["envelope"]["data_mode"] == "ppc_projection_v2"
    assert body["envelope"]["provenance"] == "SYNTHETIC"
    assert len(body["streams"]) == 11

    by_eq = {s["equipment_tag"]: s for s in body["streams"]}
    assert by_eq["R-5102"]["cumulative_excursion_hours_as_of"] > 400
    assert by_eq["R-5102"]["latest_iow_status_as_of"] == "standard_exceedance"
    assert by_eq["H-5101"]["latest_iow_status_as_of"] == "critical_exceedance"
    assert by_eq["E-5101B"]["latest_iow_status_as_of"] == "critical_exceedance"
    assert by_eq["D-5104"]["nii_eligible_as_of"] is True
    assert by_eq["D-5105"]["nii_eligible_as_of"] is True
    assert by_eq["D-5106"]["nii_eligible_as_of"] is True
    assert len(body["nii_candidates"]) == 3

    # Strict T-12 cutoff invariance
    r_t12 = client.get("/api/v1/telemetry/iow", params={"as_of_month": "T-12"})
    assert r_t12.status_code == 200
    early = r_t12.json()
    for stream in early["streams"]:
        assert len(stream["points"]) == 1
        assert stream["points"][0]["month_label"] == "T-12"
        assert stream["cumulative_excursion_hours_as_of"] == 0
        assert "recommended_scope_action" not in stream

    assert client.get("/api/v1/telemetry/iow", params={"as_of_month": "T-99"}).status_code == 422


def test_slice_a1_unreachable_live_url_never_labels_snapshot_as_live_and_delayed_publication_filtered():
    # 1) Unreachable live URL must fall back to ppc_projection_v2 with explicit fallback status
    cli = OtHistorianClient(
        data_dir=REPO_ROOT / "data",
        live_ppc_url="http://127.0.0.1:1",
        http_timeout=0.2,
    )
    res = cli.get_iow_drift(as_of_month="T-0", equipment_tag="R-5102")
    assert res["envelope"]["data_mode"] == "ppc_projection_v2"
    assert res["live_source_status"] == "fallback_to_projection"
    assert res["live_source_error"] is not None

    # 2) Delayed publication: a T-12 point published at T-0 must NOT appear in a T-12 replay
    mutated_ot = copy.deepcopy(cli._v2_loader.ot)
    for s in mutated_ot["asset_streams"]:
        if s["equipment_tag"] == "D-5104":
            s["points"][0]["published_at_utc"] = "2028-04-01T00:00:00Z"
    cli._v2_loader.ot = mutated_ot
    delayed = cli.get_iow_drift(as_of_month="T-12", equipment_tag="D-5104")
    d5104 = delayed["streams"][0]
    assert d5104["points"] == []
    assert d5104["latest_iow_status_as_of"] == "no_data_as_of_cutoff"
    assert d5104["latest_value_as_of"] is None
    assert d5104["nii_eligible_as_of"] is False


def test_slice_a2_positive_isolation_graph_verification_closure_failure_and_psv_ordering():
    client = _make_client()

    r = client.get("/api/v1/isolation/verify/R-5102", params={"work_type": "catalyst_reload"})
    assert r.status_code == 200
    data = r.json()
    assert data["equipment_tag"] == "R-5102"
    assert data["closure_status"] == "graph_closed"
    assert "ENV-510-02" in data["candidate_envelopes"]
    assert data["boundary_valve_count"] > 0
    assert len(data["protected_relief_valves"]) >= 1
    # PSVs protecting R-5102 directly (including PSV-5129) must appear first with graph PROTECTS evidence
    assert data["protected_relief_valves"][0]["protects_selected_equipment"] is True
    assert data["protected_relief_valves"][0]["relief_path_evidence"] == "graph_protects_link"
    r5102_psvs = {p["psv_tag"] for p in data["protected_relief_valves"] if p["protects_selected_equipment"]}
    assert "PSV-5129" in r5102_psvs
    assert data["safety_advisory_label"] == "graph-derived candidate isolation envelope"
    serialized = str(data).lower()
    assert "safe to open" not in serialized
    assert "verified safe" not in serialized

    assert data["child_scope_cascade"]["withheld"] is False
    kinds = {t["category"] for t in data["child_scope_cascade"]["tasks"]}
    assert {"scaffold", "insulation", "blinding", "nde", "asme_pcc1_bolting"}.issubset(kinds)
    assert data["child_scope_cascade"]["total_cascade_hours"] > 0

    # Failed envelope closure (open envelope with leaked targets) must withhold child-scope cascade
    from twin.graph_store import MemoryPlantStore

    app = client.app
    store_copy = MemoryPlantStore(shapes_path=REPO_ROOT / "specs" / "shapes.ttl")
    store_copy._plant = copy.deepcopy(app.state.store._plant)
    for env in store_copy._plant["computed_envelopes"]:
        if env["id"] == "ENV-510-02":
            env["closed"] = False
            env["leaked_targets"] = ["E-5102"]
    failed_iso = verify_positive_isolation(
        equipment_tag="R-5102",
        plant_store=store_copy,
        data_dir=REPO_ROOT / "data",
        work_type="catalyst_reload",
    )
    assert failed_iso["closure_status"] == "closure_failed"
    assert failed_iso["child_scope_cascade"]["withheld"] is True
    assert failed_iso["child_scope_cascade"]["tasks"] == []

    # Non-envelope utility driver KT-5101 must withhold envelope-dependent process blinding/cascade tasks
    r_kt = client.get("/api/v1/isolation/verify/KT-5101")
    assert r_kt.status_code == 200
    kt_data = r_kt.json()
    assert kt_data["candidate_envelopes"] == []
    assert kt_data["boundary_valve_count"] == 0
    assert kt_data["closure_status"] == "no_hydrocarbon_envelope"
    assert kt_data["child_scope_cascade"]["withheld"] is True
    assert kt_data["child_scope_cascade"]["tasks"] == []
    assert kt_data["child_scope_cascade"]["total_cascade_hours"] == 0.0

    assert client.get("/api/v1/isolation/verify/Z-9999").status_code == 404


def test_slice_a2_engineering_basis_omitted_inputs_temp_repair_and_osha_moc_screening():
    client = _make_client()

    # 1) Omitted MOC inputs on clean vessel D-5104 must NOT produce a passed Replacement-in-Kind screen
    r_omit = client.post("/api/v1/engineering/assess", json={"equipment_tag": "D-5104"})
    assert r_omit.status_code == 200
    omit = r_omit.json()
    assert omit["moc_screening"]["status"] == "incomplete_inputs_pending_review"
    assert omit["moc_screening"]["moc_required"] is None
    assert len(omit["moc_screening"]["missing_inputs"]) == 5
    assert omit["deferral_assessment"]["disposition"] == "incomplete_inputs_review_required"

    # 2) D-5102 has an active 2028 temporary repair on the register -> blocks routine deferral and flags MOC even if omitted
    r_d5102 = client.post("/api/v1/engineering/assess", json={"equipment_tag": "D-5102"})
    assert r_d5102.status_code == 200
    d5102 = r_d5102.json()
    assert len(d5102["engineering_basis"]["active_temporary_repairs"]) >= 1
    assert d5102["deferral_assessment"]["disposition"] == "not_deferrable_without_rbi_exception"
    assert d5102["moc_screening"]["moc_required"] is True

    # 3) Critical-IOW asset (R-5102) with explicit metallurgy change triggers MOC and blocks routine deferral
    r_crit = client.post(
        "/api/v1/engineering/assess",
        json={
            "equipment_tag": "R-5102",
            "request_id": "WR-5A-0002",
            "proposed_deferral_cycle": "TAR-5A-2032",
            "replacement_in_kind": False,
            "changes_metallurgy": True,
            "modifies_psv_or_safety_device": False,
            "changes_operating_envelope": False,
            "temporary_repair_extension": False,
            "as_of_month": "T-0",
        },
    )
    assert r_crit.status_code == 200
    crit = r_crit.json()
    assert crit["deferral_assessment"]["disposition"] == "not_deferrable_without_rbi_exception"
    assert crit["moc_screening"]["moc_required"] is True
    assert crit["moc_screening"]["regulation_ref"] == "OSHA 29 CFR 1910.119(l)"
    assert crit["moc_screening"]["routing_role"] == "Process Safety Lead"

    # 4) Clean NII vessel (D-5104) with explicit RIK=True and all change flags=False passes RIK screening
    r_clean = client.post(
        "/api/v1/engineering/assess",
        json={
            "equipment_tag": "D-5104",
            "proposed_deferral_cycle": "TAR-5A-2032",
            "replacement_in_kind": True,
            "changes_metallurgy": False,
            "modifies_psv_or_safety_device": False,
            "changes_operating_envelope": False,
            "temporary_repair_extension": False,
            "as_of_month": "T-0",
        },
    )
    assert r_clean.status_code == 200
    clean = r_clean.json()
    assert clean["deferral_assessment"]["disposition"] == "candidate_for_nii_or_deferral_review"
    assert clean["moc_screening"]["moc_required"] is False
    assert clean["moc_screening"]["status"] == "rik_screened"

    # 5) Extra forbidden fields rejected (422)
    assert (
        client.post(
            "/api/v1/engineering/assess",
            json={"equipment_tag": "R-5102", "auto_approve_safety": True},
        ).status_code
        == 422
    )


def test_slice_a1_authenticated_ppc_contract_and_strict_utc_timestamp_filtering(monkeypatch):
    """Verify authenticated PPC observable contract, auth-failure fallback, and UTC offset/missing-ts rejection."""
    import httpx

    cli = OtHistorianClient(data_dir=REPO_ROOT / "data")
    sample_records = copy.deepcopy(cli._v2_loader.ot["asset_streams"])

    # 1) Direct authenticated observable_reader adapter matching PPC Unit5AObservableReader.query(...)
    class _FakeObservableReader:
        def __init__(self, *, allow: bool):
            self.allow = allow
            self.calls: list[dict] = []

        def query(self, **kwargs):
            self.calls.append(kwargs)
            if not self.allow or kwargs.get("session_token") != "principal-tar-planner:valid-sig":
                raise PermissionError("Invalid PPC principal session token")
            assert kwargs["schema"] == "historian"
            assert kwargs["unit_id"] == "5A"
            assert kwargs["dataset"] == "ot"
            assert kwargs["requested_role"] == "Planner"
            return copy.deepcopy(sample_records)

    reader_ok = _FakeObservableReader(allow=True)
    live_cli = OtHistorianClient(
        data_dir=REPO_ROOT / "data",
        ppc_session_token="principal-tar-planner:valid-sig",
        ppc_role="Planner",
        observable_reader=reader_ok,
    )
    ok_res = live_cli.get_iow_drift(as_of_month="T-0", equipment_tag="R-5102")
    assert ok_res["envelope"]["data_mode"] == "ppc_live"
    assert ok_res["live_source_status"] == "connected"
    assert ok_res["live_source_error"] is None
    assert len(reader_ok.calls) == 1

    # Unauthorized session token falls back cleanly
    reader_denied = _FakeObservableReader(allow=False)
    denied_cli = OtHistorianClient(
        data_dir=REPO_ROOT / "data",
        ppc_session_token="principal-tar-planner:forged",
        ppc_role="Planner",
        observable_reader=reader_denied,
    )
    denied_res = denied_cli.get_iow_drift(as_of_month="T-0", equipment_tag="R-5102")
    assert denied_res["envelope"]["data_mode"] == "ppc_projection_v2"
    assert denied_res["live_source_status"] == "fallback_to_projection"
    assert denied_res["live_source_error"] is not None

    # 2) HTTP scoped observable endpoint with Bearer token + schema/unit/dataset validation
    captured_req: dict = {}

    class _MockResp:
        def __init__(self, status_code: int, payload):
            self.status_code = status_code
            self._payload = payload

        def raise_for_status(self):
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=None, response=None)  # type: ignore[arg-type]

        def json(self):
            return self._payload

    def _fake_get(url, *, headers=None, params=None, timeout=None):
        captured_req["url"] = url
        captured_req["headers"] = headers
        captured_req["params"] = params
        if headers.get("Authorization") != "Bearer principal-tar-planner:valid-sig":
            return _MockResp(403, {"detail": "unauthorized"})
        return _MockResp(
            200,
            {
                "schema": "historian",
                "unit_id": "5A",
                "dataset": "ot",
                "records": copy.deepcopy(sample_records),
            },
        )

    monkeypatch.setattr(httpx, "get", _fake_get)
    http_cli = OtHistorianClient(
        data_dir=REPO_ROOT / "data",
        live_ppc_url="http://ppc.local:8090",
        ppc_session_token="principal-tar-planner:valid-sig",
        ppc_role="Planner",
    )
    http_res = http_cli.get_iow_drift(as_of_month="T-0", equipment_tag="D-5104")
    assert http_res["envelope"]["data_mode"] == "ppc_live"
    assert http_res["live_source_status"] == "connected"
    assert captured_req["headers"]["Authorization"] == "Bearer principal-tar-planner:valid-sig"
    assert captured_req["params"]["schema"] == "historian"
    assert captured_req["params"]["unit_id"] == "5A"
    assert captured_req["params"]["dataset"] == "ot"

    # Missing token must fail closed to projection without hitting HTTP
    no_tok_cli = OtHistorianClient(data_dir=REPO_ROOT / "data", live_ppc_url="http://ppc.local:8090")
    no_tok_res = no_tok_cli.get_iow_drift(as_of_month="T-0", equipment_tag="D-5104")
    assert no_tok_res["envelope"]["data_mode"] == "ppc_projection_v2"
    assert no_tok_res["live_source_status"] == "fallback_to_projection"

    # 3) Missing published_at_utc AND non-UTC offset after cutoff (2027-04-01T00:00:00-01:00 = 01:00Z > 00:00Z)
    #    must both be rejected at T-12, and missing publication evidence must suppress NII screening.
    bad_records = copy.deepcopy(sample_records)
    for s in bad_records:
        if s["equipment_tag"] == "D-5104":
            # Point 0 has NO published_at_utc; Point 1 has -01:00 offset (1h AFTER T-12 00:00Z)
            s["points"] = [
                {
                    "month_label": "T-12",
                    "timestamp_utc": "2027-04-01T00:00:00Z",
                    "value": 120.0,
                    "iow_status": "normal",
                    "monthly_excursion_hours": 0,
                    "cumulative_excursion_hours": 0,
                },
                {
                    "month_label": "T-12",
                    "timestamp_utc": "2027-04-01T00:00:00Z",
                    "published_at_utc": "2027-04-01T00:00:00-01:00",
                    "value": 120.0,
                    "iow_status": "normal",
                    "monthly_excursion_hours": 0,
                    "cumulative_excursion_hours": 0,
                },
            ]
        elif s["equipment_tag"] == "D-5105":
            # Only a -01:00 offset published_at_utc (1h after T-12 cutoff)
            s["points"] = [
                {
                    "month_label": "T-12",
                    "timestamp_utc": "2027-04-01T00:00:00Z",
                    "published_at_utc": "2027-04-01T00:00:00-01:00",
                    "value": 100.0,
                    "iow_status": "normal",
                    "monthly_excursion_hours": 0,
                    "cumulative_excursion_hours": 0,
                }
            ]

    class _BadTsReader:
        def query(self, **kwargs):
            return copy.deepcopy(bad_records)

    ts_cli = OtHistorianClient(
        data_dir=REPO_ROOT / "data",
        ppc_session_token="principal-tar-planner:valid-sig",
        observable_reader=_BadTsReader(),
    )
    ts_res = ts_cli.get_iow_drift(as_of_month="T-12")
    by_eq = {s["equipment_tag"]: s for s in ts_res["streams"]}
    assert by_eq["D-5104"]["points"] == []
    assert by_eq["D-5104"]["publication_evidence_complete"] is False
    assert by_eq["D-5104"]["rejected_invalid_timestamp_points"] == 1
    assert by_eq["D-5104"]["latest_iow_status_as_of"] == "incomplete_publication_evidence"
    assert by_eq["D-5104"]["nii_eligible_as_of"] is False
    assert by_eq["D-5105"]["points"] == []
    assert by_eq["D-5105"]["nii_eligible_as_of"] is False


def test_slice_a2_neo4j_plant_store_relief_protections_and_unavailable_vs_zero_match():
    """Verify Neo4jPlantStore routes :ReliefValve -[:PROTECTS]-> :Equipment via Cypher and distinguishes unavailable vs zero edges."""
    from twin.neo4j_store import Neo4jPlantStore

    class _FakeSession:
        def __init__(self, rows, *, fail: bool = False):
            self._rows = rows
            self._fail = fail
            self.queries: list[tuple[str, dict]] = []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def run(self, cypher, **params):
            self.queries.append((cypher, params))
            if self._fail:
                raise RuntimeError("Neo4j bolt connection lost")
            return list(self._rows)

    class _FakeDriver:
        def __init__(self, session):
            self._session = session

        def session(self, database=None):
            return self._session

    # Build a Neo4jPlantStore instance without connecting to a live bolt server
    neo_store = Neo4jPlantStore.__new__(Neo4jPlantStore)
    neo_store.database = "neo4j"
    neo_store.get_equipment = lambda tag: {
        "tag": tag,
        "description": "Hydrotreater Reactor 2",
        "equipment_class": "reactor",
        "area": "510-R",
        "sheet": "U5A-PID-002",
    }
    neo_store.list_envelopes = lambda: [
        {
            "id": "ENV-510-02",
            "equipment_tags": ["R-5102"],
            "boundary_valves": ["XV-5104", "XV-5105"],
            "closed": True,
            "leaked_targets": [],
        }
    ]

    # Case 1: Neo4j returns matching :ReliefValve -[:PROTECTS]-> :Equipment edge
    sess_ok = _FakeSession([{"psv_tag": "PSV-5129", "protects_tag": "R-5102"}])
    neo_store._driver = _FakeDriver(sess_ok)
    res_ok = verify_positive_isolation(
        equipment_tag="R-5102",
        plant_store=neo_store,
        data_dir=REPO_ROOT / "data",
    )
    assert res_ok["psv_graph_query_status"] == "graph_protects_link"
    assert res_ok["protected_relief_valves"][0]["psv_tag"] == "PSV-5129"
    assert res_ok["protected_relief_valves"][0]["relief_path_evidence"] == "graph_protects_link"
    assert any("PROTECTS" in q for q, _ in sess_ok.queries)

    # Case 2: Neo4j queried cleanly with 0 matching edges
    sess_empty = _FakeSession([])
    neo_store._driver = _FakeDriver(sess_empty)
    res_empty = verify_positive_isolation(
        equipment_tag="R-5102",
        plant_store=neo_store,
        data_dir=REPO_ROOT / "data",
    )
    assert res_empty["psv_graph_query_status"] == "graph_queried_no_matches"
    assert all(p["relief_path_evidence"] == "master_registry_only_no_graph_edge" for p in res_empty["protected_relief_valves"])

    # Case 3: Neo4j graph unavailable (bolt error)
    sess_fail = _FakeSession([], fail=True)
    neo_store._driver = _FakeDriver(sess_fail)
    res_fail = verify_positive_isolation(
        equipment_tag="R-5102",
        plant_store=neo_store,
        data_dir=REPO_ROOT / "data",
    )
    assert res_fail["psv_graph_query_status"] == "graph_unavailable"
    assert all(p["relief_path_evidence"] == "unknown_graph_connectivity_master_only" for p in res_fail["protected_relief_valves"])
