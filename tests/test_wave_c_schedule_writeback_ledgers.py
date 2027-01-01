"""Acceptance and regression tests for Wave C: Slice C1 (P6 schedule, 4D SIMOPS, LPO cut-line & eval_experiment), Slice C2 (IMPACT Web audited write-back, shadow scope, PSSR handback), and Slice C3 (multi-cycle bow-wave, ISO 14224/RBWS calibration, EPM ValueClaim ledger)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import subprocess
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
TWIN_BACKEND = REPO_ROOT / "apps" / "twin" / "backend"
IW_BACKEND = REPO_ROOT / "apps" / "impactweb" / "backend"
for p in (TWIN_BACKEND, IW_BACKEND):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from impactweb.app import create_app as create_iw_app  # noqa: E402
from world_bundle_example import planning_app  # noqa: E402
from twin.execution_handback import detect_shadow_scope  # noqa: E402
from twin.graph_store import ALLOWED_NODE_LABELS, ALLOWED_REL_TYPES  # noqa: E402
from twin.lifecycle_ledgers import build_lifecycle_ledgers  # noqa: E402

TEST_JWT_SECRET = "test-wave-c-jwt-secret-32-bytes-minimum"


def _mint_jwt(sub: str, email: str, secret: str = TEST_JWT_SECRET) -> str:
    hdr = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).decode().rstrip("=")
    body = base64.urlsafe_b64encode(
        json.dumps({"sub": sub, "email": email, "exp": int(time.time()) + 3600}).encode()
    ).decode().rstrip("=")
    sig = base64.urlsafe_b64encode(
        hmac.new(secret.encode("utf-8"), f"{hdr}.{body}".encode("ascii"), hashlib.sha256).digest()
    ).decode().rstrip("=")
    return f"{hdr}.{body}.{sig}"


def _auth_headers(sub: str = "usr-planner", email: str = "j.planner@demo.local") -> dict[str, str]:
    return {"Authorization": f"Bearer {_mint_jwt(sub, email)}"}


def _make_twin_client(*, db_path: Path | None = None) -> TestClient:
    app = planning_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        wave_b_db_path=db_path,
        auth_mode="local",
        jwt_secret=TEST_JWT_SECRET,
    )
    return TestClient(app)


def test_slice_c1_graph_schema_4_2_slots_and_equipment_traversal():
    for lbl in ("Activity", "LogisticsObject", "Permit", "HandbackRecord", "ValueClaim"):
        assert lbl in ALLOWED_NODE_LABELS, f"Missing 4.2 node label: {lbl}"
    for rtype in ("SCHEDULED_FOR", "OCCUPIES_ZONE", "PERMITTED_FOR", "HANDS_BACK", "CLAIMS_VALUE_FOR"):
        assert rtype in ALLOWED_REL_TYPES, f"Missing 4.2 relationship type: {rtype}"

    # Verify 4.2 Activity, LogisticsObject, and Permit nodes are projected and traversable from equipment tags
    client = _make_twin_client()
    hdrs = _auth_headers()
    r = client.get("/api/v1/graph/equipment/E-5101B/schedule-links", headers=hdrs)
    assert r.status_code == 200
    links = r.json()
    assert links["equipment_tag"] == "E-5101B"
    assert len(links["activities"]) >= 1
    assert any(a["activity_id"] == "ACT-5A-030" for a in links["activities"])
    assert len(links["permits"]) >= 1
    assert len(links["logistics_objects"]) >= 1

    # Verify cross-area logistics zone (RT-ZONE-5A-01 "510-C/D") is linked to equipment in 510-D (H-5101)
    r_h5101 = client.get("/api/v1/graph/equipment/H-5101/schedule-links", headers=hdrs)
    assert r_h5101.status_code == 200
    h5101_links = r_h5101.json()
    assert any(lo["object_id"] == "RT-ZONE-5A-01" for lo in h5101_links["logistics_objects"])

    # Verify Neo4jPlantStore implements the same 4.2 schedule projection and traversal contract with Neo4j 5-valid Cypher
    from twin.neo4j_store import Neo4jPlantStore

    assert callable(getattr(Neo4jPlantStore, "project_schedule_4_2", None))
    assert callable(getattr(Neo4jPlantStore, "get_equipment_schedule_links", None))

    captured_queries: list[str] = []

    class _StubSession:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def run(self, query: str, **_params):
            captured_queries.append(query)
            return [{"id": "RT-ZONE-5A-01", "props": {"object_id": "RT-ZONE-5A-01"}}]

    class _StubDriver:
        def session(self, **_kwargs):
            return _StubSession()

    stub_store = Neo4jPlantStore.__new__(Neo4jPlantStore)
    stub_store._driver = _StubDriver()
    stub_store.database = "neo4j"
    neo_res = stub_store.get_equipment_schedule_links("H-5101")
    assert neo_res["graph_available"] is True
    assert len(captured_queries) == 3
    lo_query = captured_queries[2]
    assert "RETURN DISTINCT lo.id AS id, properties(lo) AS props ORDER BY id" in lo_query
    assert "WHERE ar.code = eq.area" in lo_query


def test_schedule_links_reports_graph_available_parity_with_neo4j_store():
    """MemoryPlantStore and /api/v1/graph/equipment/{tag}/schedule-links match Neo4jPlantStore graph_available parity."""
    client = _make_twin_client()
    hdrs = _auth_headers()

    r_h5101 = client.get("/api/v1/graph/equipment/H-5101/schedule-links", headers=hdrs)
    assert r_h5101.status_code == 200
    h5101_links = r_h5101.json()
    assert h5101_links.get("graph_available") is True
    assert h5101_links["equipment_tag"] == "H-5101"
    assert h5101_links["area"] == "510-D"
    assert len(h5101_links["activities"]) >= 1
    assert isinstance(h5101_links["permits"], list)
    assert any(lo.get("object_id") == "RT-ZONE-5A-01" for lo in h5101_links["logistics_objects"])

    # Direct MemoryPlantStore checks for known and unknown equipment tags
    schedule_store = client.app.state.store
    direct_known = schedule_store.get_equipment_schedule_links("H-5101")
    assert direct_known.get("graph_available") is True
    assert direct_known["area"] == "510-D"
    assert len(direct_known["activities"]) >= 1

    direct_unknown = schedule_store.get_equipment_schedule_links("NO-SUCH-EQUIP")
    assert direct_unknown == {
        "equipment_tag": "NO-SUCH-EQUIP",
        "graph_available": True,
        "activities": [],
        "permits": [],
        "logistics_objects": [],
    }

    # Non-T-0 request keeps schedule_available=False and empty links without falsely reporting graph_available=True
    r_early = client.get(
        "/api/v1/graph/equipment/H-5101/schedule-links",
        params={"as_of_month": "T-3"},
        headers=hdrs,
    )
    assert r_early.status_code == 200
    early_links = r_early.json()
    assert early_links["schedule_available"] is False
    assert early_links.get("graph_available") is not True
    assert early_links["activities"] == []
    assert early_links["permits"] == []
    assert early_links["logistics_objects"] == []


def test_slice_c1_p6_schedule_simops_clashes_lpo_cutline_and_eval_experiment(tmp_path):
    client = _make_twin_client()
    hdrs = _auth_headers()

    # 1) T-0 schedule: locked baseline vs current shifts, data_date_utc, craft loading, and 4D SIMOPS clashes
    r_t0 = client.get("/api/v1/schedule/simops", params={"as_of_month": "T-0"}, headers=hdrs)
    assert r_t0.status_code == 200
    body = r_t0.json()
    assert body["schedule_available"] is True
    assert body["baseline_id"] == "BL-TAR-5A-2028-REV1"
    assert body["data_date_utc"] == "2028-03-15T00:00:00Z"
    assert len(body["activities"]) == 26
    assert body["economics"]["lp_daily_outage_margin_usd"] == 1979059.4

    # 4D SIMOPS clash detection: radiography vs hot_work, crane heavy-lift vs permit, and cross-area 510-C/D radiography
    clashes = body["simops_clashes"]
    assert len(clashes) >= 3
    rt_clash = next(
        (c for c in clashes if {"PTW-5A-001", "PTW-5A-002"}.issubset(set(c["involved_ids"]))),
        None,
    )
    assert rt_clash is not None
    assert rt_clash["area"] == "510-C"
    assert rt_clash["overlap_start_shift"] == 24
    assert rt_clash["overlap_end_shift"] == 28
    assert "potential SIMOPS conflict" in rt_clash["advisory_label"]
    assert "planned draft permits" in rt_clash["reason"].lower()
    assert "Area Operations Authority" in rt_clash["required_authority_roles"]
    assert "Process Safety Lead" in rt_clash["required_authority_roles"]

    # Crane heavy-lift conflict (CR-5A-02 in 510-G vs PTW-5A-006 AND CR-5A-01 in 510-B vs ACT-5A-110 shifts 23..31)
    crane_clash = next(
        (c for c in clashes if {"CR-5A-02", "PTW-5A-006"}.issubset(set(c["involved_ids"]))),
        None,
    )
    assert crane_clash is not None
    assert crane_clash["area"] == "510-G"

    crane_act_clash = next(
        (c for c in clashes if {"CR-5A-01", "ACT-5A-110"}.issubset(set(c["involved_ids"]))),
        None,
    )
    assert crane_act_clash is not None
    assert crane_act_clash["area"] == "510-B"
    assert crane_act_clash["overlap_start_shift"] == 23
    assert crane_act_clash["overlap_end_shift"] == 31

    # Live schedule reader returning published activity at T-1 must mark schedule_available=True (not gated on offline March 15 date)
    from twin.schedule_simops import P6ScheduleClient

    class _StubLiveScheduleReader:
        def query(self, **_kwargs):
            return [
                {
                    "_section": "metadata",
                    "baseline_id": "BL-LIVE-T1",
                    "data_date_utc": "2028-02-01T00:00:00Z",
                    "total_shifts": 56,
                },
                {
                    "_section": "activities",
                    "activity_id": "ACT-LIVE-1",
                    "name": "Early Catalyst Mobilization",
                    "area": "510-B",
                    "primary_craft": "boilermaker",
                    "baseline_start_shift": 1,
                    "baseline_finish_shift": 4,
                    "current_start_shift": 1,
                    "current_finish_shift": 4,
                    "headcount_per_shift": 6,
                    "is_critical": True,
                    "total_float_hours": 0,
                    "published_at_utc": "2028-02-01T00:00:00Z",
                },
            ]

    live_cli = P6ScheduleClient(
        data_dir=REPO_ROOT / "data",
        ppc_session_token="stub-tok",
        observable_reader=_StubLiveScheduleReader(),
    )
    live_t1 = live_cli.get_schedule_and_simops(as_of_month="T-1")
    assert live_t1["live_source_status"] == "connected"
    assert live_t1["schedule_available"] is True
    assert live_t1["baseline_id"] == "BL-LIVE-T1"
    assert len(live_t1["shift_loading"]) == 56

    # Cross-area radiography perimeter conflict (RT-ZONE-5A-01 "510-C/D" vs 510-D permit)
    cross_area_rt = next(
        (c for c in clashes if "RT-ZONE-5A-01" in c["involved_ids"] and c["area"] == "510-D"),
        None,
    )
    assert cross_area_rt is not None

    serialized = str(body).lower()
    assert "safe to open" not in serialized
    assert "safe to start" not in serialized
    assert "verified safe" not in serialized

    # Strict INFO-001 cutoff: at T-1 (Feb 2028) and T-12 (Apr 2027), March 15 2028 P6 snapshot is NOT yet published
    for pre_month in ("T-12", "T-1"):
        r_pre = client.get("/api/v1/schedule/simops", params={"as_of_month": pre_month}, headers=hdrs)
        assert r_pre.status_code == 200
        pre = r_pre.json()
        assert pre["schedule_available"] is False
        assert pre["data_date_utc"] is None
        assert pre["activities"] == []
        assert pre["simops_clashes"] == []

        r_opt_pre = client.post(
            "/api/v1/schedule/cutline-optimize",
            headers=hdrs,
            json={"max_direct_budget_usd": 3500000.0, "max_duration_days": 28, "as_of_month": pre_month},
        )
        assert r_opt_pre.status_code == 200
        opt_pre = r_opt_pre.json()
        assert opt_pre["schedule_available"] is False
        assert opt_pre["projected_duration_days"] is None
        assert opt_pre["projected_lpo_usd"] is None
        assert opt_pre["objective_score"] == 0.0

    # 2) Schedule/craft/LPO cut-line optimizer coupled to PPC $1,979,059.40/day LP margin
    r_opt = client.post(
        "/api/v1/schedule/cutline-optimize",
        headers=hdrs,
        json={"max_direct_budget_usd": 3500000.0, "max_duration_days": 28, "as_of_month": "T-0"},
    )
    assert r_opt.status_code == 200
    opt = r_opt.json()
    assert opt["schedule_available"] is True
    assert opt["lp_daily_outage_margin_usd"] == 1979059.4
    assert opt["budget_feasible"] is True
    assert opt["duration_feasible"] is True
    assert opt["budget_shortfall_usd"] == 0.0
    assert opt["selected_total_direct_cost_usd"] <= 3500000.0
    assert opt["critical_path_protected"] is True
    assert len(opt["selected_activities"]) >= 1

    # Infeasible duration cap (14 days < 28-day mandatory critical path) must report duration_feasible=False and score 0.0
    r_dur = client.post(
        "/api/v1/schedule/cutline-optimize",
        headers=hdrs,
        json={"max_direct_budget_usd": 5000000.0, "max_duration_days": 14, "as_of_month": "T-0"},
    )
    assert r_dur.status_code == 200
    dur = r_dur.json()
    assert dur["duration_feasible"] is False
    assert dur["all_constraints_feasible"] is False
    assert dur["objective_score"] == 0.0
    assert any("max_duration_days" in v for v in dur["constraint_violations"])

    # Sub-critical-path budget flags budget_feasible=False and scores 0.0 while still protecting critical path
    r_tight = client.post(
        "/api/v1/schedule/cutline-optimize",
        headers=hdrs,
        json={"max_direct_budget_usd": 1400000.0, "max_duration_days": 28, "as_of_month": "T-0"},
    )
    assert r_tight.status_code == 200
    assert r_tight.json()["budget_feasible"] is False
    assert r_tight.json()["budget_shortfall_usd"] > 0.0
    assert r_tight.json()["objective_score"] == 0.0

    # 3) pi-autoresearch eval_experiment.py supports --target cutline with independent constraint verification
    log_file = tmp_path / "exp_cutline.jsonl"
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "eval_experiment.py"),
            "--repo",
            str(REPO_ROOT),
            "--target",
            "cutline",
            "--skip-checks",
            "--log",
            str(log_file),
            "--note",
            "Wave C cut-line smoke",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    rec = json.loads(log_file.read_text(encoding="utf-8").strip().splitlines()[-1])
    stdout_rec = json.loads(proc.stdout)
    assert rec["target"] == "cutline"
    assert rec["status"] == "unevaluated"
    assert rec["metric_value"] >= rec["baseline_score"]
    assert rec["secondary_metrics"]["invariants_ok"] is True
    assert rec["secondary_metrics"]["optional_craft_breaches"] == 0
    assert rec["secondary_metrics"]["infeasible_probe_ok"] is True
    assert rec["secondary_metrics"]["unpublished_probe_ok"] is True
    assert stdout_rec["target"] == "cutline"


def test_slice_c2_impactweb_audited_writeback_delegation_archive_and_cleanup(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'impactweb_c2.db'}"
    iw_app = create_iw_app(
        database_url=db_url,
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="local",
        jwt_secret=TEST_JWT_SECRET,
        twin_raise_token="test-raise-tok-c2",
    )
    iw_client = TestClient(iw_app)

    # Log in as demo planner and facilitator
    r_login = iw_client.post(
        "/api/v1/auth/login",
        json={"email": "j.planner@demo.local", "password": "demo-pass-2028"},
    )
    assert r_login.status_code == 200
    planner_tok = r_login.json()["access_token"]
    planner_id = r_login.json()["user"]["id"]
    planner_hdrs = {"Authorization": f"Bearer {planner_tok}"}

    r_fac = iw_client.post(
        "/api/v1/auth/login",
        json={"email": "facilitator@demo.local", "password": "demo-pass-2028"},
    )
    assert r_fac.status_code == 200
    fac_hdrs = {"Authorization": f"Bearer {r_fac.json()['access_token']}"}

    wrs_resp = iw_client.get("/api/v1/work-requests", params={"exercise_id": "EX-DEMO"}, headers=planner_hdrs)
    assert wrs_resp.status_code == 200
    target = wrs_resp.json()[0]
    req_id = target["id"]
    raw_text_before = target["equipment_text"]
    orig_version = int(target["version"])

    # 0) Delegated write-back WITHOUT on_behalf_of or expected_metadata_version rejected (422); unknown on_behalf_of rejected (403)
    r_missing_obo = iw_client.post(
        "/api/v1/twin/writeback",
        headers={"Authorization": "Bearer test-raise-tok-c2"},
        json={
            "exercise_id": "EX-DEMO",
            "request_id": req_id,
            "expected_version": orig_version,
            "expected_metadata_version": 0,
            "expected_epoch": 1,
            "verified_tag": "R-5102",
            "disposition": "include_frozen",
            "rationale": "Missing on_behalf_of",
        },
    )
    assert r_missing_obo.status_code == 422

    r_missing_meta_ver = iw_client.post(
        "/api/v1/twin/writeback",
        headers={"Authorization": "Bearer test-raise-tok-c2"},
        json={
            "exercise_id": "EX-DEMO",
            "request_id": req_id,
            "expected_version": orig_version,
            "expected_epoch": 1,
            "verified_tag": "R-5102",
            "disposition": "include_frozen",
            "on_behalf_of": planner_id,
            "rationale": "Missing expected_metadata_version",
        },
    )
    assert r_missing_meta_ver.status_code == 422

    r_bad_obo = iw_client.post(
        "/api/v1/twin/writeback",
        headers={"Authorization": "Bearer test-raise-tok-c2"},
        json={
            "exercise_id": "EX-DEMO",
            "request_id": req_id,
            "expected_version": orig_version,
            "expected_metadata_version": 0,
            "expected_epoch": 1,
            "verified_tag": "R-5102",
            "disposition": "include_frozen",
            "on_behalf_of": "usr-nonexistent",
            "rationale": "Bogus user",
        },
    )
    assert r_bad_obo.status_code == 403

    # 1) When twin_write_through is toggled OFF, write-back is blocked (403)
    assert (
        iw_client.patch(
            "/api/v1/exercises/EX-DEMO/write-through",
            headers=fac_hdrs,
            json={"twin_write_through": False},
        ).status_code
        == 200
    )
    assert (
        iw_client.post(
            "/api/v1/twin/writeback",
            headers={"Authorization": "Bearer test-raise-tok-c2"},
            json={
                "exercise_id": "EX-DEMO",
                "request_id": req_id,
                "expected_version": orig_version,
                "expected_metadata_version": 0,
                "expected_epoch": 1,
                "verified_tag": "R-5102",
                "disposition": "include_frozen",
                "on_behalf_of": planner_id,
                "rationale": "Blocked when switch is off",
            },
        ).status_code
        == 403
    )
    # Turn twin_write_through back ON
    assert (
        iw_client.patch(
            "/api/v1/exercises/EX-DEMO/write-through",
            headers=fac_hdrs,
            json={"twin_write_through": True},
        ).status_code
        == 200
    )

    # 2) Valid delegated write-back succeeds, increments twin_metadata_version WITHOUT changing wr.version (preserving DRB freeze eligibility), and preserves raw equipment_text verbatim
    r_wb = iw_client.post(
        "/api/v1/twin/writeback",
        headers={"Authorization": "Bearer test-raise-tok-c2"},
        json={
            "exercise_id": "EX-DEMO",
            "request_id": req_id,
            "expected_version": orig_version,
            "expected_metadata_version": 0,
            "expected_epoch": 1,
            "verified_tag": "R-5102",
            "bundle_id": "ISO-ENV-510-02",
            "disposition": "include_frozen",
            "work_package_id": "WP-5A-R5102",
            "schedule_activity_id": "ACT-5A-100",
            "on_behalf_of": planner_id,
            "rationale": "Twin verified DEXPI tag and isolation bundle match",
        },
    )
    assert r_wb.status_code == 200
    wb = r_wb.json()
    assert wb["verified_tag"] == "R-5102"
    assert wb["raw_equipment_text_snapshot"] == raw_text_before
    assert wb["request_version"] == orig_version
    assert wb["new_metadata_version"] == 1
    assert planner_id in wb["written_by"]

    # Confirm WorkRequest.equipment_text and wr.version were NOT overwritten
    wrs_after = iw_client.get("/api/v1/work-requests", params={"exercise_id": "EX-DEMO"}, headers=planner_hdrs).json()
    updated_wr = next(w for w in wrs_after if w["id"] == req_id)
    assert updated_wr["equipment_text"] == raw_text_before
    assert updated_wr["version"] == orig_version
    assert updated_wr["twin_metadata_version"] == 1
    assert updated_wr["work_package_id"] == "WP-5A-R5102"
    assert updated_wr["schedule_activity_id"] == "ACT-5A-100"

    # 3) Optimistic concurrency check: stale expected_metadata_version rejected (409 Conflict)
    r_stale = iw_client.post(
        "/api/v1/twin/writeback",
        headers={"Authorization": "Bearer test-raise-tok-c2"},
        json={
            "exercise_id": "EX-DEMO",
            "request_id": req_id,
            "expected_version": orig_version,
            "expected_metadata_version": 0,
            "expected_epoch": 1,
            "verified_tag": "R-5101",
            "bundle_id": "ISO-ENV-510-02",
            "disposition": "include_frozen",
            "on_behalf_of": planner_id,
            "rationale": "Concurrent stale update",
        },
    )
    assert r_stale.status_code == 409

    # 4) Unauthorized caller rejected (401)
    assert (
        iw_client.post(
            "/api/v1/twin/writeback",
            json={
                "exercise_id": "EX-DEMO",
                "request_id": req_id,
                "expected_version": orig_version,
                "expected_metadata_version": 1,
                "expected_epoch": 1,
                "verified_tag": "R-5102",
                "disposition": "include_frozen",
                "rationale": "No token",
            },
        ).status_code
        == 401
    )

    # 5) Audit trail & reconciliation prove zero drift against untouched raw intake
    r_hist = iw_client.get(f"/api/v1/twin/writeback/{req_id}", params={"exercise_id": "EX-DEMO"}, headers=planner_hdrs)
    assert r_hist.status_code == 200
    assert len(r_hist.json()["records"]) == 1

    r_rec = iw_client.get("/api/v1/twin/writeback-reconcile", params={"exercise_id": "EX-DEMO"}, headers=planner_hdrs)
    assert r_rec.status_code == 200
    assert r_rec.json()["reconciled"] is True
    assert r_rec.json()["raw_text_mismatches"] == 0

    # 5b) DRB-accepted WorkRequest MUST remain eligible for freeze after Twin metadata write-back
    r_ta = iw_client.post(
        "/api/v1/auth/login",
        json={"email": "ta.manager@demo.local", "password": "demo-pass-2028"},
    )
    assert r_ta.status_code == 200
    ta_hdrs = {"Authorization": f"Bearer {r_ta.json()['access_token']}"}
    assert (
        iw_client.post(
            "/api/v1/exercises/EX-DEMO/clock",
            headers=fac_hdrs,
            json={"target_step": "drb"},
        ).status_code
        == 200
    )
    assert (
        iw_client.post(
            f"/api/v1/work-requests/{req_id}/decisions",
            params={"exercise_id": "EX-DEMO"},
            headers=ta_hdrs,
            json={"stage": "drb", "kind": "final", "decision": "accept", "reason": "Approved for TAR-5A-2028"},
        ).status_code
        == 201
    )
    # Apply a second Twin write-back AFTER DRB approval, then freeze -> req_id MUST be frozen!
    r_wb2 = iw_client.post(
        "/api/v1/twin/writeback",
        headers={"Authorization": "Bearer test-raise-tok-c2"},
        json={
            "exercise_id": "EX-DEMO",
            "request_id": req_id,
            "expected_version": orig_version,
            "expected_metadata_version": 1,
            "expected_epoch": 1,
            "verified_tag": "R-5102",
            "bundle_id": "ISO-ENV-510-02",
            "disposition": "include_frozen",
            "work_package_id": "WP-5A-R5102-REV2",
            "on_behalf_of": planner_id,
            "rationale": "Post-DRB work package link update",
        },
    )
    assert r_wb2.status_code == 200
    assert r_wb2.json()["request_version"] == orig_version
    assert r_wb2.json()["new_metadata_version"] == 2

    assert (
        iw_client.post(
            "/api/v1/exercises/EX-DEMO/clock",
            headers=fac_hdrs,
            json={"target_step": "freeze"},
        ).status_code
        == 200
    )
    r_frz = iw_client.post(
        "/api/v1/freezes",
        headers=ta_hdrs,
        json={"exercise_id": "EX-DEMO", "event_id": "TAR-5A-2028"},
    )
    assert r_frz.status_code == 201
    frz_items = iw_client.get(f"/api/v1/freezes/{r_frz.json()['id']}/items", headers=ta_hdrs).json()
    assert any(it["request_id"] == req_id for it in frz_items)

    # 6) Exercise reset archives full TwinWritebackAudit rows inside ArchivedEventLog before clearing active rows
    r_reset = iw_client.post("/api/v1/exercises/EX-DEMO/reset", headers=fac_hdrs)
    assert r_reset.status_code == 200
    archives = iw_client.get("/api/v1/exercises/EX-DEMO/archives", headers=fac_hdrs).json()
    assert len(archives) >= 1
    archived_summary = archives[0]["summary"]
    assert archived_summary["twin_writeback_audit_count"] == 2
    assert archived_summary["twin_writeback_audits"][0]["verified_tag"] == "R-5102"
    assert archived_summary["twin_writeback_audits"][0]["raw_equipment_text_snapshot"] == raw_text_before


def test_slice_c2_shadow_scope_and_split_authority_pssr_handback(tmp_path):
    db_file = tmp_path / "wave_c_handback.db"
    client = _make_twin_client(db_path=db_file)
    planner_hdrs = _auth_headers(sub="usr-planner", email="j.planner@demo.local")
    ta_mgr_hdrs = _auth_headers(sub="usr-ta-manager", email="ta.manager@demo.local")
    viewer_hdrs = _auth_headers(sub="usr-viewer", email="viewer@demo.local")

    # 1) Shadow-scope detector surfaces all 4 ERPNext shadow work orders at T-0, hides them at T-12
    r_sh = client.get("/api/v1/execution/shadow-scope", params={"as_of_month": "T-0"}, headers=planner_hdrs)
    assert r_sh.status_code == 200
    sh = r_sh.json()
    wo_ids = {w["erp_wo_id"] for w in sh["shadow_work_orders"]}
    assert {"MFG-WO-2028-5101", "MFG-WO-2028-5104", "MFG-WO-2028-5109", "MFG-WO-2028-5112"} == wo_ids
    assert sh["summary"]["total_shadow_hours"] > 0

    r_sh_t12 = client.get("/api/v1/execution/shadow-scope", params={"as_of_month": "T-12"}, headers=planner_hdrs)
    assert r_sh_t12.status_code == 200
    assert r_sh_t12.json()["shadow_work_orders"] == []

    # Candidate / deferred scope items must NOT suppress a shadow WO alert; only approved/frozen/included items do
    sh_with_candidate = detect_shadow_scope(
        data_dir=REPO_ROOT / "data",
        as_of_month="T-0",
        frozen_scope_items=[
            {"request_id": "WR-SHADOW-CAND", "status": "candidate", "erp_wo_id": "MFG-WO-2028-5101"},
            {"request_id": "WR-SHADOW-DEF", "status": "deferred", "erp_wo_id": "MFG-WO-2028-5104"},
        ],
    )
    assert {"MFG-WO-2028-5101", "MFG-WO-2028-5104"}.issubset(
        {w["erp_wo_id"] for w in sh_with_candidate["shadow_work_orders"]}
    )
    sh_with_frozen = detect_shadow_scope(
        data_dir=REPO_ROOT / "data",
        as_of_month="T-0",
        frozen_scope_items=[
            {"request_id": "WR-SHADOW-FRZ", "status": "frozen", "erp_wo_id": "MFG-WO-2028-5101"},
        ],
    )
    assert "MFG-WO-2028-5101" not in {w["erp_wo_id"] for w in sh_with_frozen["shadow_work_orders"]}

    # 2) Split ControlOfWorkClient + HandbackRecord PSSR workflow (evidence vs authority accept vs revoke)
    r_hb = client.get("/api/v1/execution/handback", headers=planner_hdrs)
    assert r_hb.status_code == 200
    recs = r_hb.json()["records"]
    assert len(recs) == 6
    env02 = next(r for r in recs if r["envelope_id"] == "ENV-510-02")
    assert env02["revision"] == 1
    assert env02["pssr_status"] == "evidence_incomplete"
    assert env02["operations_acceptance_signed_by"] is None

    # Authority attempting accept BEFORE evidence is assembled rejected (409)
    assert (
        client.post(
            "/api/v1/execution/handback/ENV-510-02/accept",
            headers=ta_mgr_hdrs,
            json={"expected_revision": 1, "expected_epoch": 1},
        ).status_code
        == 409
    )

    # Planner submitting verified booleans WITHOUT evidence references is rejected (422)
    assert (
        client.post(
            "/api/v1/execution/handback/ENV-510-02/evidence",
            headers=planner_hdrs,
            json={
                "expected_revision": 1,
                "expected_epoch": 1,
                "mechanical_completion_verified": True,
                "punchlist_category_a_closed": True,
                "blinds_removed_verified": True,
                "moc_closures_verified": True,
            },
        ).status_code
        == 422
    )

    # Planner submits all 4 PSSR evidence items WITH references -> "pssr_evidence_assembled" (revision 2)
    r_asm = client.post(
        "/api/v1/execution/handback/ENV-510-02/evidence",
        headers=planner_hdrs,
        json={
            "expected_revision": 1,
            "expected_epoch": 1,
            "mechanical_completion_verified": True,
            "mechanical_completion_ref": "MC-510-02-01",
            "punchlist_category_a_closed": True,
            "punchlist_ref": "PL-A-510-02-ZERO",
            "blinds_removed_verified": True,
            "blind_log_ref": "BL-510-02-CLEAR",
            "moc_closures_verified": True,
            "moc_closure_ref": "MOC-510-02-CLOSED",
        },
    )
    assert r_asm.status_code == 200
    asm = r_asm.json()
    assert asm["revision"] == 2
    assert asm["pssr_status"] == "pssr_evidence_assembled"
    assert "PSSR evidence assembled" in asm["pssr_label"]
    assert "safe to start" not in str(asm).lower()

    # Plain planner CANNOT sign Operations Authority acceptance (403)
    assert (
        client.post(
            "/api/v1/execution/handback/ENV-510-02/accept",
            headers=planner_hdrs,
            json={"expected_revision": 2, "expected_epoch": 1},
        ).status_code
        == 403
    )

    # Stale expected_revision rejected (409)
    assert (
        client.post(
            "/api/v1/execution/handback/ENV-510-02/accept",
            headers=ta_mgr_hdrs,
            json={"expected_revision": 1, "expected_epoch": 1},
        ).status_code
        == 409
    )

    # Authority role (ta_manager) records acceptance -> server-derived signer identity, revision 3, SQLite durable
    r_sign = client.post(
        "/api/v1/execution/handback/ENV-510-02/accept",
        headers=ta_mgr_hdrs,
        json={"expected_revision": 2, "expected_epoch": 1, "acceptance_note": "Walkdown verified."},
    )
    assert r_sign.status_code == 200
    signed = r_sign.json()
    assert signed["revision"] == 3
    assert signed["pssr_status"] == "operations_handback_accepted"
    assert signed["operations_acceptance_signer_user_id"] == "usr-ta-manager"
    assert signed["operations_acceptance_signer_role"] == "ta_manager"

    # Once accepted, /evidence cannot silently overwrite without explicit revocation (409)
    assert (
        client.post(
            "/api/v1/execution/handback/ENV-510-02/evidence",
            headers=planner_hdrs,
            json={
                "expected_revision": 3,
                "expected_epoch": 1,
                "mechanical_completion_verified": False,
                "punchlist_category_a_closed": True,
                "punchlist_ref": "PL-A-510-02-ZERO",
                "blinds_removed_verified": True,
                "blind_log_ref": "BL-510-02-CLEAR",
                "moc_closures_verified": True,
                "moc_closure_ref": "MOC-510-02-CLOSED",
            },
        ).status_code
        == 409
    )

    # Durable across restart AND paired backup / in-place rollback
    backup_bundle = client.app.state.sync_engine.export_twin_only_backup()
    assert "wave_c_handback" in backup_bundle["exercises"]["EX-DEMO"]

    client_restarted = _make_twin_client(db_path=db_file)
    rec_after = next(
        r
        for r in client_restarted.get("/api/v1/execution/handback", headers=planner_hdrs).json()["records"]
        if r["envelope_id"] == "ENV-510-02"
    )
    assert rec_after["pssr_status"] == "operations_handback_accepted"
    assert rec_after["operations_acceptance_evidence_revision"] == 2
    assert rec_after["revision"] == 3

    # Plain planner cannot revoke (403); authority role can revoke cleanly back to pssr_evidence_assembled (rev 4)
    assert (
        client_restarted.post(
            "/api/v1/execution/handback/ENV-510-02/revoke",
            headers=planner_hdrs,
            json={"expected_revision": 3, "expected_epoch": 1, "revocation_reason": "Planner attempt"},
        ).status_code
        == 403
    )
    r_rev = client_restarted.post(
        "/api/v1/execution/handback/ENV-510-02/revoke",
        headers=ta_mgr_hdrs,
        json={"expected_revision": 3, "expected_epoch": 1, "revocation_reason": "Found late blind-list punch item"},
    )
    assert r_rev.status_code == 200
    rev = r_rev.json()
    assert rev["revision"] == 4
    assert rev["pssr_status"] == "pssr_evidence_assembled"
    assert rev["operations_acceptance_signed_by"] is None

    # In-place paired restore rolls back the post-backup revocation to revision 3 accepted state
    client_restarted.app.state.sync_engine.import_twin_only_backup(backup_bundle)
    rec_rolled_back = next(
        r
        for r in client_restarted.get("/api/v1/execution/handback", headers=planner_hdrs).json()["records"]
        if r["envelope_id"] == "ENV-510-02"
    )
    assert rec_rolled_back["pssr_status"] == "operations_handback_accepted"
    assert rec_rolled_back["revision"] == 3

    # Viewer gets 403 on write, standalone EX-ALT gets 403
    assert (
        client_restarted.post(
            "/api/v1/execution/handback/ENV-510-02/evidence",
            headers=viewer_hdrs,
            json={
                "expected_revision": 4,
                "expected_epoch": 1,
                "mechanical_completion_verified": True,
                "punchlist_category_a_closed": True,
                "blinds_removed_verified": True,
                "moc_closures_verified": True,
            },
        ).status_code
        == 403
    )
    assert (
        client_restarted.get("/api/v1/execution/handback", params={"exercise_id": "EX-ALT"}, headers=planner_hdrs).status_code
        == 403
    )


def test_slice_c3_multicycle_bow_wave_honest_rbws_and_separated_epm_value_claims():
    client = _make_twin_client()
    hdrs = _auth_headers()

    r = client.get("/api/v1/ledgers/lifecycle", params={"as_of_month": "T-0"}, headers=hdrs)
    assert r.status_code == 200
    body = r.json()

    # 1) Multi-cycle bow-wave ledger covers TAR-5A-2025, TAR-5A-2028, and TAR-5A-2032
    cycles = [c["cycle_id"] for c in body["bow_wave_cycles"]]
    assert cycles == ["TAR-5A-2025", "TAR-5A-2028", "TAR-5A-2032"]

    # 2) ISO 14224 + 31-n6 Base/Emergent/Discovery calibration & honest RBWS evaluation
    cal = body["iso14224_calibration"]
    assert set(cal["by_scope_bucket"].keys()) == {"Base", "Emergent", "Discovery"}
    rbws_by_tag = {item["equipment_tag"]: item for item in body["rbws_repeat_no_defect_candidates"]}
    assert {"D-5104", "D-5105", "D-5106", "E-5104"}.issubset(rbws_by_tag.keys())

    # E-5104 has 212 h cumulative IOW excursions at T-0 -> MUST NOT be marked NII-eligible
    e5104 = rbws_by_tag["E-5104"]
    assert e5104["telemetry_evidence_status"] == "adverse_iow_excursions_recorded"
    assert e5104["iow_excursion_hours_as_of"] == 212
    assert e5104["nii_eligible_as_of"] is False
    assert "retain intrusive" in e5104["rbws_recommendation"].lower()

    # Missing OT stream fails closed (nii_eligible_as_of=False, missing_insufficient_evidence)
    class _EmptyOtClient:
        def get_iow_drift(self, *, as_of_month: str = "T-0"):
            return {"streams": []}

    fail_closed_ledger = build_lifecycle_ledgers(
        data_dir=REPO_ROOT / "data",
        ot_client=_EmptyOtClient(),  # type: ignore[arg-type]
        discovery_engine=client.app.state.discovery_engine,
        as_of_month="T-0",
    )
    for item in fail_closed_ledger["rbws_repeat_no_defect_candidates"]:
        assert item["telemetry_evidence_status"] == "missing_insufficient_evidence"
        assert item["iow_excursion_hours_as_of"] is None
        assert item["nii_eligible_as_of"] is False

    # 3) EPM-aligned ValueClaim ledger stores independent valuation_basis and review_status
    claims = body["value_claims"]
    bases = {c["valuation_basis"] for c in claims}
    assert {
        "published_industry_benchmark",
        "synthetic_lp_outage_margin",
        "modeled_direct_cost_avoidance",
    } == bases
    statuses = {c["review_status"] for c in claims}
    assert {"reference_only_not_bookable", "pending_finance_controller_review"} == statuses

    # NII claim must be modeled_direct_cost_avoidance (not conflated with LP margin)
    nii_claim = next(c for c in claims if c["claim_id"] == "VC-5A-DIRECT-01")
    assert nii_claim["valuation_basis"] == "modeled_direct_cost_avoidance"
    assert nii_claim["review_status"] == "pending_finance_controller_review"

    # Historical T-12 lifecycle ledger must NOT change when today's live worklist changes
    r_t12_before = client.get("/api/v1/ledgers/lifecycle", params={"as_of_month": "T-12"}, headers=hdrs).json()
    t12_2028_before = next(c for c in r_t12_before["bow_wave_cycles"] if c["cycle_id"] == "TAR-5A-2028")
    st = client.app.state.sync_engine._get_state("EX-DEMO")
    st.scope_items["WR-SYN-9999"] = {
        "request_id": "WR-SYN-9999",
        "status": "approved",
        "estimate_hours": 95000,
        "estimate_cost_usd": 12000000,
    }
    r_t12_after = client.get("/api/v1/ledgers/lifecycle", params={"as_of_month": "T-12"}, headers=hdrs).json()
    t12_2028_after = next(c for c in r_t12_after["bow_wave_cycles"] if c["cycle_id"] == "TAR-5A-2028")
    assert t12_2028_after["planned_hours"] == t12_2028_before["planned_hours"]
