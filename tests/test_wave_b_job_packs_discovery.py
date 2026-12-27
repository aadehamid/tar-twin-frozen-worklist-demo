"""Acceptance and regression tests for Wave B: Slice B1 (job packs, ERP, Cold Eyes, contractor lane) and Slice B2 (Monte Carlo discovery, if-found kits, offline TabPFN/local fallback)."""
from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
import subprocess
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
TWIN_BACKEND = REPO_ROOT / "apps" / "twin" / "backend"
if str(TWIN_BACKEND) not in sys.path:
    sys.path.insert(0, str(TWIN_BACKEND))

from twin.observable import EvidenceUnavailable
from world_bundle_example import planning_app  # noqa: E402
from twin.graph_store import ALLOWED_NODE_LABELS, ALLOWED_REL_TYPES  # noqa: E402
from twin.job_packs_erp import ErpClient  # noqa: E402

TEST_JWT_SECRET = "test-wave-b-jwt-secret-32-bytes-minimum"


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


def _make_client(*, db_path: Path | None = None, auth_mode: str = "local", jwt_secret: str = TEST_JWT_SECRET) -> TestClient:
    app = planning_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        wave_b_db_path=db_path,
        auth_mode=auth_mode,
        jwt_secret=jwt_secret,
    )
    return TestClient(app)


def test_slice_b1_graph_schema_4_1_slots_activated():
    for lbl in ("WorkPackage", "WorkPackageRevision", "Standard", "Material", "Redline"):
        assert lbl in ALLOWED_NODE_LABELS, f"Missing 4.1 node label: {lbl}"
    for rtype in ("REQUIRES_MATERIAL", "GOVERNED_BY_STANDARD", "HAS_REVISION", "HAS_REDLINE", "PACKAGED_FOR"):
        assert rtype in ALLOWED_REL_TYPES, f"Missing 4.1 relationship type: {rtype}"


def test_slice_b1_erp_client_cutoff_invariance_unrounded_slip_and_authenticated_ppc_contract():
    cli = ErpClient(data_dir=REPO_ROOT / "data")

    # 1) T-0 full visibility: 10 POs, long-lead slips flagged on E-5101B and H-5101, SUB-5A-001 technical routing
    snap_t0 = cli.get_materials_readiness(as_of_month="T-0")
    assert snap_t0["unit_id"] == "5A"
    assert snap_t0["envelope"]["data_mode"] == "ppc_projection_v2"
    assert snap_t0["envelope"]["provenance"] == "SYNTHETIC"
    assert len(snap_t0["purchase_orders"]) == 10

    po_by_num = {p["po_number"]: p for p in snap_t0["purchase_orders"]}
    assert po_by_num["PO-REF-A-2027-0104"]["equipment_tag"] == "E-5101B"
    assert po_by_num["PO-REF-A-2027-0104"]["feasibility_status"] == "critical_slip_past_tar_start"
    assert po_by_num["PO-REF-A-2027-0104"]["slips_past_tar_start"] is True
    assert po_by_num["PO-REF-A-2027-0104"]["days_slack_to_tar_start"] < 0

    assert po_by_num["PO-REF-A-2027-0115"]["equipment_tag"] == "H-5101"
    assert po_by_num["PO-REF-A-2027-0115"]["feasibility_status"] == "critical_slip_past_tar_start"
    assert po_by_num["PO-REF-A-2027-0129"]["feasibility_status"] == "pending_technical_substitution"

    subs_by_id = {s["substitution_id"]: s for s in snap_t0["substitutions"]}
    assert subs_by_id["SUB-5A-001"]["kind"] == "technical"
    assert subs_by_id["SUB-5A-001"]["engineering_review_required"] is True
    assert "Lead Inspection Engineer" in subs_by_id["SUB-5A-001"]["routing_roles"]
    assert "Process Safety Lead" in subs_by_id["SUB-5A-001"]["routing_roles"]
    assert subs_by_id["SUB-5A-002"]["kind"] == "commercial_like_for_like"
    assert subs_by_id["SUB-5A-002"]["engineering_review_required"] is False

    # 2) T-9 cutoff (2027-07-01T00:00:00Z): only early POs issued by July 1 appear, and ONLY at Ordered state
    snap_t9 = cli.get_materials_readiness(as_of_month="T-9")
    po_nums_t9 = {p["po_number"] for p in snap_t9["purchase_orders"]}
    assert {"PO-REF-A-2027-0101", "PO-REF-A-2027-0104", "PO-REF-A-2027-0108", "PO-REF-A-2027-0133"} == po_nums_t9
    for po in snap_t9["purchase_orders"]:
        assert po["status"] == "Ordered"
        assert po["kitting_status"] == "Not Kitted"
    assert snap_t9["substitutions"] == []

    # 3) Unrounded timestamp slip + carry-forward across subsequent status-only event:
    #    ETA slips 4 hours after TAR start on event 1; event 2 updates status only -> slip MUST remain!
    mutated = copy.deepcopy(cli._v2_loader.erp)
    for po in mutated["purchase_orders"]:
        if po["po_number"] == "PO-REF-A-2027-0101":
            po["lifecycle_events"].append(
                {
                    "event_type": "eta_revision",
                    "published_at_utc": "2028-02-20T00:00:00Z",
                    "status": "In Transit",
                    "kitting_status": "Partial",
                    "promised_eta_utc": "2028-05-01T10:00:00Z",
                }
            )
            po["lifecycle_events"].append(
                {
                    "event_type": "status_only_update",
                    "published_at_utc": "2028-03-01T00:00:00Z",
                    "status": "In Transit",
                    "kitting_status": "Partial",
                }
            )
    cli._v2_loader.erp = mutated
    snap_unrounded = cli.get_materials_readiness(as_of_month="T-0")
    po101 = next(p for p in snap_unrounded["purchase_orders"] if p["po_number"] == "PO-REF-A-2027-0101")
    assert po101["promised_eta_utc"] == "2028-05-01T10:00:00Z"
    assert po101["slips_past_tar_start"] is True
    assert po101["feasibility_status"] == "critical_slip_past_tar_start"

    # 4) Authenticated PPC observable_reader contract (schema=evidence, unit_id=5A, dataset=erp)
    sample_erp = copy.deepcopy(ErpClient(data_dir=REPO_ROOT / "data")._v2_loader.erp)

    class _FakeErpReader:
        def __init__(self, allow: bool):
            self.allow = allow

        def query(self, **kwargs):
            if not self.allow or kwargs.get("session_token") != "principal-tar-planner:valid":
                raise PermissionError("Unauthorized ERP session")
            assert kwargs["schema"] == "evidence"
            assert kwargs["unit_id"] == "5A"
            assert kwargs["dataset"] == "erp"
            records = []
            for po in sample_erp["purchase_orders"]:
                rec = copy.deepcopy(po)
                rec["_section"] = "purchase_orders"
                records.append(rec)
            for sub in sample_erp["substitutions"]:
                rec = copy.deepcopy(sub)
                rec["_section"] = "substitutions"
                records.append(rec)
            return records

    live_cli = ErpClient(
        data_dir=REPO_ROOT / "data",
        ppc_session_token="principal-tar-planner:valid",
        ppc_role="Planner",
        observable_reader=_FakeErpReader(allow=True),
    )
    live_snap = live_cli.get_materials_readiness(as_of_month="T-0")
    assert live_snap["envelope"]["data_mode"] == "ppc_live"
    assert live_snap["live_source_status"] == "connected"

    denied_cli = ErpClient(
        data_dir=REPO_ROOT / "data",
        ppc_session_token="principal-tar-planner:forged",
        ppc_role="Planner",
        observable_reader=_FakeErpReader(allow=False),
    )
    with pytest.raises(EvidenceUnavailable):
        denied_cli.get_materials_readiness(as_of_month="T-0")


def test_slice_b1_job_packs_real_sync_staling_bom_gates_durability_epoch_and_contractor_conflicts(tmp_path):
    db_file = tmp_path / "wave_b.db"
    client = _make_client(db_path=db_file)
    hdrs = _auth_headers()

    # 1) Historical T-12 replay: REV1 (Feb 2028) is not yet issued AND missing BOM POs mark materials unverified
    r_t12 = client.get("/api/v1/job-packs", params={"as_of_month": "T-12"}, headers=hdrs)
    assert r_t12.status_code == 200
    t12 = r_t12.json()
    assert t12["read_only_historical_replay"] is True
    by_tag_t12 = {p["equipment_tag"]: p for p in t12["packages"]}
    assert by_tag_t12["E-5101B"]["current_revision"] is None
    e5101b_t12_gates = {g["gate_id"]: g for g in by_tag_t12["E-5101B"]["cold_eyes_gates"]}
    assert e5101b_t12_gates["engineering_basis"]["status"] == "pending_package_issue"
    assert e5101b_t12_gates["materials_kitting"]["status"] == "unverified_missing_po"

    # Historical replay mutations rejected (409)
    assert (
        client.post(
            "/api/v1/job-packs/WP-5A-E5101B/scope-edit",
            params={"as_of_month": "T-12"},
            headers=hdrs,
            json={"change_summary": "Should be rejected during historical replay"},
        ).status_code
        == 409
    )

    # 2) T-0 active state & four independent role-owned Cold Eyes gates
    r = client.get("/api/v1/job-packs", params={"as_of_month": "T-0"}, headers=hdrs)
    assert r.status_code == 200
    body = r.json()
    assert "overall_readiness_score" not in body
    by_tag = {p["equipment_tag"]: p for p in body["packages"]}
    e5101b = by_tag["E-5101B"]
    gates = {g["gate_id"]: g for g in e5101b["cold_eyes_gates"]}
    assert set(gates.keys()) == {"engineering_basis", "materials_kitting", "operations_isolation", "safety_moc"}
    assert gates["materials_kitting"]["status"] == "blocked"
    c5101_gates = {g["gate_id"]: g for g in by_tag["C-5101"]["cold_eyes_gates"]}
    assert c5101_gates["engineering_basis"]["status"] == "blocked"
    assert c5101_gates["safety_moc"]["status"] == "blocked"

    # 3) Real synchronized scope mutation (estimate_hours / description / version) stales REV1 automatically
    client.app.state.sync_engine.sync_exercise("EX-DEMO")
    # Issue baseline REV1 for H-5101 (or fresh exercise) after sync, then mutate H-5101 work request
    r_h_init = client.post(
        "/api/v1/job-packs/WP-5A-H5101/revisions",
        headers=hdrs,
        json={"revision_note": "Baseline synchronized H-5101 revision"},
    )
    assert r_h_init.status_code == 200
    assert r_h_init.json()["current_revision"]["stale"] is False
    h_rev_id = r_h_init.json()["current_revision"]["revision_id"]

    sync_state = client.app.state.sync_engine._get_state("EX-DEMO")
    h_item = next(
        it for it in sync_state.scope_items.values() if it.get("resolved_tag") == "H-5101"
    )
    h_item["estimate_hours"] = float(h_item.get("estimate_hours", 100.0)) + 45.0
    h_item["version"] = int(h_item.get("version", 1)) + 1
    h_item["description"] = str(h_item.get("description", "")) + " + updated P91 radiant weld UT"

    r_after_sync = client.get("/api/v1/job-packs", params={"as_of_month": "T-0"}, headers=hdrs)
    h5101_stale = next(p for p in r_after_sync.json()["packages"] if p["equipment_tag"] == "H-5101")
    assert h5101_stale["current_revision"]["stale"] is True
    assert h5101_stale["current_revision"]["status"] == "stale_scope_changed"
    assert next(g for g in h5101_stale["cold_eyes_gates"] if g["gate_id"] == "engineering_basis")["status"] == "blocked"

    # Contractor trying to acknowledge a STALE revision gets 409 Conflict
    pkg_id = h5101_stale["package_id"]
    assert (
        client.post(
            f"/api/v1/job-packs/{pkg_id}/contractor-review",
            headers=hdrs,
            json={
                "contractor_id": "CONT-5A-MECH",
                "action": "acknowledge_revision",
                "note": "Attempting to acknowledge stale revision",
                "expected_revision_id": h_rev_id,
            },
        ).status_code
        == 409
    )

    # 4) Issue immutable next revision -> fresh, prior archived as superseded
    r_rev = client.post(
        f"/api/v1/job-packs/{pkg_id}/revisions",
        headers=hdrs,
        json={"revision_note": "Incorporated updated P91 radiant weld UT & redlines"},
    )
    assert r_rev.status_code == 200
    revised = r_rev.json()
    next_rev_id = revised["current_revision"]["revision_id"]
    assert revised["current_revision"]["revision_number"] == 3
    assert revised["current_revision"]["stale"] is False
    assert revised["revision_history"][0]["status"] == "superseded"

    # Contractor submitting against outdated revision after new revision was issued gets 409 Conflict
    assert (
        client.post(
            f"/api/v1/job-packs/{pkg_id}/contractor-review",
            headers=hdrs,
            json={
                "contractor_id": "CONT-5A-MECH",
                "action": "acknowledge_revision",
                "note": "Stale revision acknowledgement",
                "expected_revision_id": h_rev_id,
            },
        ).status_code
        == 409
    )

    # Contractor acknowledging active revision in assigned area succeeds (H-5101 is area 510-D -> CONT-5A-MECH allowed)
    r_c_ok = client.post(
        f"/api/v1/job-packs/{pkg_id}/contractor-review",
        headers=hdrs,
        json={
            "contractor_id": "CONT-5A-MECH",
            "action": "flag_field_constraint",
            "note": "Firebox interior scaffold staging clearance check on H-5101",
            "expected_revision_id": next_rev_id,
        },
    )
    assert r_c_ok.status_code == 200
    assert len(r_c_ok.json()["contractor_reviews"]) == 1

    # Out-of-area contractor (CONT-5A-CAT) rejected (403) & unauthorized action rejected (422)
    assert (
        client.post(
            f"/api/v1/job-packs/{pkg_id}/contractor-review",
            headers=hdrs,
            json={
                "contractor_id": "CONT-5A-CAT",
                "action": "comment",
                "note": "Outside assigned area",
                "expected_revision_id": next_rev_id,
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/job-packs/{pkg_id}/contractor-review",
            headers=hdrs,
            json={
                "contractor_id": "CONT-5A-MECH",
                "action": "approve_safety_gate",
                "note": "Unauthorized approval attempt",
                "expected_revision_id": next_rev_id,
            },
        ).status_code
        == 422
    )

    # 5) Durable restart recovery: fresh app pointed at same SQLite db recovers revision 3 and contractor review
    client_restarted = _make_client(db_path=db_file)
    r_rec = client_restarted.get("/api/v1/job-packs", params={"as_of_month": "T-0"}, headers=hdrs)
    h5101_rec = next(p for p in r_rec.json()["packages"] if p["equipment_tag"] == "H-5101")
    assert h5101_rec["current_revision"]["revision_number"] == 3
    assert len(h5101_rec["contractor_reviews"]) == 1

    # 6) Exercise reset (epoch advance to 2) isolates cleanly to fresh REV1 with 0 contractor reviews
    client_restarted.app.state.sync_engine._get_state("EX-DEMO").epoch = 2
    r_reset = client_restarted.get("/api/v1/job-packs", params={"as_of_month": "T-0"}, headers=hdrs)
    h5101_reset = next(p for p in r_reset.json()["packages"] if p["equipment_tag"] == "H-5101")
    assert h5101_reset["current_revision"]["revision_number"] == 1
    assert h5101_reset["contractor_reviews"] == []


def test_slice_b1_b2_auth_membership_enforced_when_open_access_disabled(monkeypatch):
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "false")
    client = _make_client(auth_mode="local", jwt_secret=TEST_JWT_SECRET)

    # Unauthenticated request rejected (401)
    assert client.get("/api/v1/job-packs").status_code == 401

    # Viewer token can read, but write mutations rejected (403)
    viewer_hdrs = _auth_headers(sub="usr-viewer", email="viewer@demo.local")
    assert client.get("/api/v1/job-packs", headers=viewer_hdrs).status_code == 200
    assert (
        client.post(
            "/api/v1/job-packs/WP-5A-E5101B/scope-edit",
            headers=viewer_hdrs,
            json={"change_summary": "Viewer attempting mutation"},
        ).status_code
        == 403
    )

    # Planner token succeeds and actor identity comes strictly from verified JWT
    planner_hdrs = _auth_headers(sub="usr-planner", email="j.planner@demo.local")
    r_ok = client.post(
        "/api/v1/job-packs/WP-5A-E5101B/scope-edit",
        headers=planner_hdrs,
        json={"change_summary": "Planner verified scope edit"},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["scope_edits"][-1]["actor_user_id"] == "usr-planner"
    assert r_ok.json()["scope_edits"][-1]["edited_by"] == "J. Planner"

    # Signed planner JWT in standalone mode is ALSO restricted strictly to EX-DEMO (EX-ALT rejected 403)
    assert client.get("/api/v1/job-packs", params={"exercise_id": "EX-ALT"}, headers=planner_hdrs).status_code == 403

    # Demo open-access guest is restricted strictly to EX-DEMO (cross-exercise EX-ALT rejected 403)
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    guest_client = _make_client(auth_mode="local", jwt_secret=TEST_JWT_SECRET)
    assert guest_client.get("/api/v1/job-packs", params={"exercise_id": "EX-DEMO"}).status_code == 200
    assert guest_client.get("/api/v1/job-packs", params={"exercise_id": "EX-ALT"}).status_code == 403


def test_slice_b2_monte_carlo_clean_base_api579_kit_validation_cutoff_and_offline_script(tmp_path):
    # 1) The old predictions can only be regenerated as an explicit archival replay.
    out_file = tmp_path / "discovery-predictions.json"
    refused = subprocess.run([sys.executable, str(REPO_ROOT / "jobs" / "train_discovery_tabpfn.py"),
                              "--output", str(out_file)], capture_output=True, text=True)
    assert refused.returncode and "--archive" in refused.stderr and not out_file.exists()
    subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "jobs" / "train_discovery_tabpfn.py"),
            "--archive",
            "--data-dir",
            str(REPO_ROOT / "data"),
            "--output",
            str(out_file),
            "--backend",
            "auto",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    preds = json.loads(out_file.read_text(encoding="utf-8"))
    assert preds["provenance"] == "SYNTHETIC"
    assert preds["archive_only"] is True
    assert preds == json.loads((REPO_ROOT / "data/scenario/discovery-predictions.json").read_bytes())
    assert preds["model_backend"] == "deterministic_local_fallback"
    by_eq_pred = {r["equipment_tag"]: r for r in preds["asset_predictions"]}
    assert by_eq_pred["H-5101"]["discovery_probability"] > by_eq_pred["D-5104"]["discovery_probability"]
    assert by_eq_pred["E-5101B"]["discovery_probability"] > by_eq_pred["D-5105"]["discovery_probability"]

    # 2) Twin API Monte Carlo P50/P80/P90 with UNCONTAMINATED Base-bucket deterministic baseline
    db_file = tmp_path / "wave_b_cases.db"
    client = _make_client(db_path=db_file)
    hdrs = _auth_headers()
    r_t0 = client.get("/api/v1/discovery/risk", params={"as_of_month": "T-0"}, headers=hdrs)
    assert r_t0.status_code == 200
    risk_t0 = r_t0.json()

    erp_doc = json.loads(
        (REPO_ROOT / "data" / "upstream" / "unit5a-v2" / "erp" / "unit5a-erpnext-projection.json").read_text(encoding="utf-8")
    )
    expected_base_hours = sum(float(a["planned_hours"]) for a in erp_doc["historical_actuals_2025"] if a["scope_bucket"] == "Base")
    expected_base_cost = sum(float(a["planned_cost_usd"]) for a in erp_doc["historical_actuals_2025"] if a["scope_bucket"] == "Base")
    assert risk_t0["deterministic_base_scope"]["scope_bucket"] == "Base"
    assert risk_t0["deterministic_base_scope"]["planned_hours"] == expected_base_hours
    assert risk_t0["deterministic_base_scope"]["planned_cost_usd"] == expected_base_cost
    assert risk_t0["historical_growth_buckets_2025"]["Discovery"]["record_count"] == 3
    assert risk_t0["historical_growth_buckets_2025"]["Emergent"]["record_count"] == 2

    mc = risk_t0["monte_carlo"]
    assert mc["seed"] == 20280501
    assert mc["trials"] >= 1000
    assert mc["p10_cost_usd"] <= mc["p50_cost_usd"] <= mc["p80_cost_usd"] <= mc["p90_cost_usd"]

    # Capture full T-12 payload BEFORE logging a May 2028 execution discovery case
    risk_t12_before = client.get("/api/v1/discovery/risk", params={"as_of_month": "T-12"}, headers=hdrs).json()

    # 3) Valid shift-level DiscoveryCase succeeds, persists across restart, and leaves T-12 replay 100% invariant
    r_case = client.post(
        "/api/v1/discovery/cases",
        headers=hdrs,
        json={
            "equipment_tag": "E-5101B",
            "shift_number": 21,
            "finding_summary": "IRIS tube inspection found localized baffle-cut wall loss >40% on rows 3-5",
            "api_579_part": "API 579-1 Part 5 (Local Metal Loss)",
            "if_found_kit_code": "REFA-U5A-MAT-012",
            "estimated_additional_hours": 140.0,
            "estimated_additional_cost_usd": 68000.0,
        },
    )
    assert r_case.status_code == 200
    assert r_case.json()["status"] == "logged_pending_engineering_disposition"

    # Entire T-12 replay payload must remain byte-identical after logging a future May 2028 case (INFO-001)
    r_t12 = client.get("/api/v1/discovery/risk", params={"as_of_month": "T-12"}, headers=hdrs)
    risk_t12 = r_t12.json()
    assert risk_t12 == risk_t12_before
    assert risk_t12["monte_carlo"]["p80_cost_usd"] < mc["p80_cost_usd"]
    assert risk_t12["model_predictions"]["cutoff_status"] == "not_established"
    assert risk_t12["model_predictions"]["asset_predictions"] == []
    assert risk_t12["logged_discovery_cases"] == []
    assert risk_t12["visible_discovery_case_count"] == 0

    # Execution cases endpoint returns the persisted case (and survives restart)
    client_restarted = _make_client(db_path=db_file)
    assert len(client_restarted.get("/api/v1/discovery/cases", headers=hdrs).json()["cases"]) == 1

    # 4) Invalid API 579 part or mismatched if-found kit rejected (422)
    assert (
        client.post(
            "/api/v1/discovery/cases",
            headers=hdrs,
            json={
                "equipment_tag": "E-5101B",
                "shift_number": 21,
                "finding_summary": "Invalid API 579 part string",
                "api_579_part": "API 579-1 Part 999 (Fake)",
                "estimated_additional_hours": 10.0,
                "estimated_additional_cost_usd": 5000.0,
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/discovery/cases",
            headers=hdrs,
            json={
                "equipment_tag": "E-5101B",
                "shift_number": 21,
                "finding_summary": "Wrong kit staged for E-5103 assigned to E-5101B",
                "api_579_part": "API 579-1 Part 5 (Local Metal Loss)",
                "if_found_kit_code": "REFA-U5A-MAT-010",
                "estimated_additional_hours": 10.0,
                "estimated_additional_cost_usd": 5000.0,
            },
        ).status_code
        == 422
    )
