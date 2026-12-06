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
from twin.app import create_app as create_twin_app  # noqa: E402
from twin.graph_store import ALLOWED_NODE_LABELS, ALLOWED_REL_TYPES  # noqa: E402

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
    app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        wave_b_db_path=db_path,
        auth_mode="local",
        jwt_secret=TEST_JWT_SECRET,
    )
    return TestClient(app)


def test_slice_c1_graph_schema_4_2_slots_activated():
    for lbl in ("Activity", "LogisticsObject", "Permit", "HandbackRecord", "ValueClaim"):
        assert lbl in ALLOWED_NODE_LABELS, f"Missing 4.2 node label: {lbl}"
    for rtype in ("SCHEDULED_FOR", "OCCUPIES_ZONE", "PERMITTED_FOR", "HANDS_BACK", "CLAIMS_VALUE_FOR"):
        assert rtype in ALLOWED_REL_TYPES, f"Missing 4.2 relationship type: {rtype}"


def test_slice_c1_p6_schedule_simops_clashes_lpo_cutline_and_eval_experiment(tmp_path):
    client = _make_twin_client()
    hdrs = _auth_headers()

    # 1) T-0 schedule: locked baseline vs current shifts, data_date_utc, craft loading, and 4D SIMOPS clashes
    r_t0 = client.get("/api/v1/schedule/simops", params={"as_of_month": "T-0"}, headers=hdrs)
    assert r_t0.status_code == 200
    body = r_t0.json()
    assert body["baseline_id"] == "BL-TAR-5A-2028-REV1"
    assert body["data_date_utc"] == "2028-03-15T00:00:00Z"
    assert len(body["activities"]) == 26
    assert body["economics"]["lp_daily_outage_margin_usd"] == 1979059.4

    # 4D SIMOPS clash must detect PTW-5A-002 (radiography, 510-C, shifts 24..28) vs PTW-5A-001 (hot_work, 510-C, shifts 20..32)
    clashes = body["simops_clashes"]
    assert len(clashes) >= 1
    rt_clash = next(
        (c for c in clashes if {"PTW-5A-001", "PTW-5A-002"}.issubset(set(c["involved_ids"]))),
        None,
    )
    assert rt_clash is not None
    assert rt_clash["area"] == "510-C"
    assert rt_clash["overlap_start_shift"] == 24
    assert rt_clash["overlap_end_shift"] == 28
    assert "potential SIMOPS conflict" in rt_clash["advisory_label"]
    assert "Area Operations Authority" in rt_clash["required_authority_roles"]
    assert "Process Safety Lead" in rt_clash["required_authority_roles"]
    serialized = str(body).lower()
    assert "safe to open" not in serialized
    assert "safe to start" not in serialized
    assert "verified safe" not in serialized

    # Strict INFO-001 cutoff: at T-12 (April 2027), March 2028 P6 schedule activities/permits are not yet published
    r_t12 = client.get("/api/v1/schedule/simops", params={"as_of_month": "T-12"}, headers=hdrs)
    assert r_t12.status_code == 200
    assert r_t12.json()["activities"] == []
    assert r_t12.json()["simops_clashes"] == []

    # 2) Schedule/craft/LPO cut-line optimizer coupled to PPC $1,979,059.40/day LP margin
    r_opt = client.post(
        "/api/v1/schedule/cutline-optimize",
        headers=hdrs,
        json={"max_direct_budget_usd": 3500000.0, "max_duration_days": 28, "as_of_month": "T-0"},
    )
    assert r_opt.status_code == 200
    opt = r_opt.json()
    assert opt["lp_daily_outage_margin_usd"] == 1979059.4
    assert opt["budget_feasible"] is True
    assert opt["budget_shortfall_usd"] == 0.0
    assert opt["selected_total_direct_cost_usd"] <= 3500000.0
    assert opt["critical_path_protected"] is True
    assert len(opt["selected_activities"]) >= 1

    # Sub-critical-path budget flags budget_feasible=False while still protecting critical path
    r_tight = client.post(
        "/api/v1/schedule/cutline-optimize",
        headers=hdrs,
        json={"max_direct_budget_usd": 1400000.0, "max_duration_days": 28, "as_of_month": "T-0"},
    )
    assert r_tight.status_code == 200
    assert r_tight.json()["budget_feasible"] is False
    assert r_tight.json()["budget_shortfall_usd"] > 0.0

    # 3) pi-autoresearch eval_experiment.py supports --target cutline deterministically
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
    assert stdout_rec["target"] == "cutline"


def test_slice_c2_impactweb_audited_writeback_concurrency_and_raw_text_preservation(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'impactweb_c2.db'}"
    iw_app = create_iw_app(
        database_url=db_url,
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="local",
        jwt_secret=TEST_JWT_SECRET,
        twin_raise_token="test-raise-tok-c2",
    )
    iw_client = TestClient(iw_app)

    # Use a signed demo planner login token for standard IMPACT Web endpoints
    r_login = iw_client.post(
        "/api/v1/auth/login",
        json={"email": "j.planner@demo.local", "password": "demo-pass-2028"},
    )
    assert r_login.status_code == 200
    tok = r_login.json()["access_token"]
    hdrs = {"Authorization": f"Bearer {tok}"}

    wrs_resp = iw_client.get("/api/v1/work-requests", params={"exercise_id": "EX-DEMO"}, headers=hdrs)
    assert wrs_resp.status_code == 200
    wrs = wrs_resp.json()
    target = wrs[0]
    req_id = target["id"]
    raw_text_before = target["equipment_text"]
    orig_version = int(target["version"])

    # 1) Audited write-back succeeds and preserves raw equipment_text verbatim
    r_wb = iw_client.post(
        "/api/v1/twin/writeback",
        headers={"Authorization": "Bearer test-raise-tok-c2"},
        json={
            "exercise_id": "EX-DEMO",
            "request_id": req_id,
            "expected_version": orig_version,
            "expected_epoch": 1,
            "verified_tag": "R-5102",
            "bundle_id": "ISO-ENV-510-02",
            "disposition": "include_frozen",
            "work_package_id": "WP-5A-R5102",
            "schedule_activity_id": "ACT-5A-100",
            "written_by": "J. Planner",
            "rationale": "Twin verified DEXPI tag and isolation bundle match",
        },
    )
    assert r_wb.status_code == 200
    wb = r_wb.json()
    assert wb["verified_tag"] == "R-5102"
    assert wb["raw_equipment_text_snapshot"] == raw_text_before
    assert wb["new_request_version"] == orig_version + 1

    # Confirm WorkRequest.equipment_text was NOT overwritten
    wrs_after = iw_client.get("/api/v1/work-requests", params={"exercise_id": "EX-DEMO"}, headers=hdrs).json()
    updated_wr = next(w for w in wrs_after if w["id"] == req_id)
    assert updated_wr["equipment_text"] == raw_text_before
    assert updated_wr["work_package_id"] == "WP-5A-R5102"
    assert updated_wr["schedule_activity_id"] == "ACT-5A-100"

    # 2) Optimistic concurrency check: stale expected_version rejected (409 Conflict)
    r_stale = iw_client.post(
        "/api/v1/twin/writeback",
        headers={"Authorization": "Bearer test-raise-tok-c2"},
        json={
            "exercise_id": "EX-DEMO",
            "request_id": req_id,
            "expected_version": orig_version,
            "expected_epoch": 1,
            "verified_tag": "R-5101",
            "bundle_id": "ISO-ENV-510-02",
            "disposition": "include_frozen",
            "written_by": "J. Planner",
            "rationale": "Concurrent stale update",
        },
    )
    assert r_stale.status_code == 409

    # 3) Unauthorized caller rejected (401)
    assert (
        iw_client.post(
            "/api/v1/twin/writeback",
            json={
                "exercise_id": "EX-DEMO",
                "request_id": req_id,
                "expected_version": orig_version + 1,
                "expected_epoch": 1,
                "verified_tag": "R-5102",
                "disposition": "include_frozen",
                "written_by": "Anon",
                "rationale": "No token",
            },
        ).status_code
        == 401
    )

    # 4) Audit trail & reconciliation endpoint prove zero drift against untouched raw intake
    r_hist = iw_client.get(f"/api/v1/twin/writeback/{req_id}", params={"exercise_id": "EX-DEMO"}, headers=hdrs)
    assert r_hist.status_code == 200
    assert len(r_hist.json()["records"]) == 1

    r_rec = iw_client.get("/api/v1/twin/writeback-reconcile", params={"exercise_id": "EX-DEMO"}, headers=hdrs)
    assert r_rec.status_code == 200
    assert r_rec.json()["reconciled"] is True
    assert r_rec.json()["raw_text_mismatches"] == 0


def test_slice_c2_shadow_scope_detector_and_pssr_handback_durability(tmp_path):
    db_file = tmp_path / "wave_c_handback.db"
    client = _make_twin_client(db_path=db_file)
    hdrs = _auth_headers()

    # 1) Shadow-scope detector surfaces all 4 ERPNext shadow work orders at T-0, and hides them at T-12
    r_sh = client.get("/api/v1/execution/shadow-scope", params={"as_of_month": "T-0"}, headers=hdrs)
    assert r_sh.status_code == 200
    sh = r_sh.json()
    wo_ids = {w["erp_wo_id"] for w in sh["shadow_work_orders"]}
    assert {"MFG-WO-2028-5101", "MFG-WO-2028-5104", "MFG-WO-2028-5109", "MFG-WO-2028-5112"} == wo_ids
    assert sh["summary"]["total_shadow_hours"] > 0

    r_sh_t12 = client.get("/api/v1/execution/shadow-scope", params={"as_of_month": "T-12"}, headers=hdrs)
    assert r_sh_t12.status_code == 200
    assert r_sh_t12.json()["shadow_work_orders"] == []

    # 2) ControlOfWorkClient + HandbackRecord PSSR workflow (advisory wording, named Area Operations Authority sign-off, SQLite durability)
    r_hb = client.get("/api/v1/execution/handback", headers=hdrs)
    assert r_hb.status_code == 200
    recs = r_hb.json()["records"]
    assert len(recs) == 6
    env02 = next(r for r in recs if r["envelope_id"] == "ENV-510-02")
    assert env02["pssr_status"] == "evidence_incomplete"
    assert env02["operations_acceptance_signed_by"] is None

    # Attempting Operations acceptance BEFORE all 4 evidence checks are complete rejected (409)
    assert (
        client.post(
            "/api/v1/execution/handback/ENV-510-02",
            headers=hdrs,
            json={
                "mechanical_completion_verified": True,
                "punchlist_category_a_closed": False,
                "blinds_removed_verified": True,
                "moc_closures_verified": True,
                "sign_operations_acceptance": True,
                "operations_authority_name": "Marcus Cole (Synthetic)",
            },
        ).status_code
        == 409
    )

    # Complete all 4 evidence checks -> "PSSR evidence assembled" (awaiting named Ops acceptance)
    r_asm = client.post(
        "/api/v1/execution/handback/ENV-510-02",
        headers=hdrs,
        json={
            "mechanical_completion_verified": True,
            "punchlist_category_a_closed": True,
            "blinds_removed_verified": True,
            "moc_closures_verified": True,
            "sign_operations_acceptance": False,
        },
    )
    assert r_asm.status_code == 200
    asm = r_asm.json()
    assert asm["pssr_status"] == "pssr_evidence_assembled"
    assert "PSSR evidence assembled" in asm["pssr_label"]
    assert "safe to start" not in str(asm).lower()

    # Record named Area Operations Authority acceptance (persists across restart)
    r_sign = client.post(
        "/api/v1/execution/handback/ENV-510-02",
        headers=hdrs,
        json={
            "mechanical_completion_verified": True,
            "punchlist_category_a_closed": True,
            "blinds_removed_verified": True,
            "moc_closures_verified": True,
            "sign_operations_acceptance": True,
            "operations_authority_name": "Marcus Cole (Synthetic)",
        },
    )
    assert r_sign.status_code == 200
    assert r_sign.json()["pssr_status"] == "operations_handback_accepted"
    assert r_sign.json()["operations_acceptance_signed_by"] == "Marcus Cole (Synthetic)"

    client_restarted = _make_twin_client(db_path=db_file)
    rec_after = next(
        r
        for r in client_restarted.get("/api/v1/execution/handback", headers=hdrs).json()["records"]
        if r["envelope_id"] == "ENV-510-02"
    )
    assert rec_after["pssr_status"] == "operations_handback_accepted"

    # Viewer role gets 403 on write, standalone EX-ALT gets 403
    viewer_hdrs = _auth_headers(sub="usr-viewer", email="viewer@demo.local")
    assert (
        client.post(
            "/api/v1/execution/handback/ENV-510-02",
            headers=viewer_hdrs,
            json={
                "mechanical_completion_verified": True,
                "punchlist_category_a_closed": True,
                "blinds_removed_verified": True,
                "moc_closures_verified": True,
                "sign_operations_acceptance": False,
            },
        ).status_code
        == 403
    )
    assert client.get("/api/v1/execution/handback", params={"exercise_id": "EX-ALT"}, headers=hdrs).status_code == 403


def test_slice_c3_multicycle_bow_wave_iso14224_rbws_and_epm_value_claim_ledger():
    client = _make_twin_client()
    hdrs = _auth_headers()

    r = client.get("/api/v1/ledgers/lifecycle", params={"as_of_month": "T-0"}, headers=hdrs)
    assert r.status_code == 200
    body = r.json()

    # 1) Multi-cycle bow-wave ledger covers TAR-5A-2025, TAR-5A-2028, and TAR-5A-2032
    cycles = [c["cycle_id"] for c in body["bow_wave_cycles"]]
    assert cycles == ["TAR-5A-2025", "TAR-5A-2028", "TAR-5A-2032"]

    # 2) ISO 14224 + 31-n6 Base/Emergent/Discovery calibration & repeat no-defect RBWS candidates
    cal = body["iso14224_calibration"]
    assert set(cal["by_scope_bucket"].keys()) == {"Base", "Emergent", "Discovery"}
    rbws_tags = {item["equipment_tag"] for item in body["rbws_repeat_no_defect_candidates"]}
    assert {"D-5104", "D-5105", "D-5106", "E-5104"}.issubset(rbws_tags)

    # 3) EPM-aligned ValueClaim ledger separates industry benchmarks, synthetic Unit 5A LP economics, and finance review status
    claims = body["value_claims"]
    categories = {c["claim_category"] for c in claims}
    assert {"published_industry_benchmark", "synthetic_unit5a_lp_economics", "finance_reviewed_claim"}.issubset(categories)
    lp_claims = [c for c in claims if c["claim_category"] == "synthetic_unit5a_lp_economics"]
    assert all(c["provenance"] == "SYNTHETIC" for c in lp_claims)
    assert any(c["finance_controller_status"] == "pending_finance_review" for c in claims)
