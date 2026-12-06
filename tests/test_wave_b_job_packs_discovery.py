"""Acceptance and regression tests for Wave B: Slice B1 (job packs, ERP, Cold Eyes, contractor lane) and Slice B2 (Monte Carlo discovery, if-found kits, offline TabPFN/local fallback)."""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
TWIN_BACKEND = REPO_ROOT / "apps" / "twin" / "backend"
if str(TWIN_BACKEND) not in sys.path:
    sys.path.insert(0, str(TWIN_BACKEND))

from twin.app import create_app as create_twin_app  # noqa: E402
from twin.graph_store import ALLOWED_NODE_LABELS, ALLOWED_REL_TYPES  # noqa: E402
from twin.job_packs_erp import ErpClient  # noqa: E402


def _make_client() -> TestClient:
    app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
    )
    return TestClient(app)


def test_slice_b1_graph_schema_4_1_slots_activated():
    for lbl in ("WorkPackage", "WorkPackageRevision", "Standard", "Material", "Redline"):
        assert lbl in ALLOWED_NODE_LABELS, f"Missing 4.1 node label: {lbl}"
    for rtype in ("REQUIRES_MATERIAL", "GOVERNED_BY_STANDARD", "HAS_REVISION", "HAS_REDLINE", "PACKAGED_FOR"):
        assert rtype in ALLOWED_REL_TYPES, f"Missing 4.1 relationship type: {rtype}"


def test_slice_b1_erp_client_cutoff_invariance_long_lead_and_authenticated_ppc_contract():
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
    assert po_by_num["PO-REF-A-2027-0104"]["days_slack_to_tar_start"] < 0

    assert po_by_num["PO-REF-A-2027-0115"]["equipment_tag"] == "H-5101"
    assert po_by_num["PO-REF-A-2027-0115"]["feasibility_status"] == "critical_slip_past_tar_start"
    assert po_by_num["PO-REF-A-2027-0115"]["days_slack_to_tar_start"] < 0

    assert po_by_num["PO-REF-A-2027-0129"]["feasibility_status"] == "pending_technical_substitution"

    subs_by_id = {s["substitution_id"]: s for s in snap_t0["substitutions"]}
    assert subs_by_id["SUB-5A-001"]["kind"] == "technical"
    assert subs_by_id["SUB-5A-001"]["engineering_review_required"] is True
    assert "Lead Inspection Engineer" in subs_by_id["SUB-5A-001"]["routing_roles"]
    assert "Process Safety Lead" in subs_by_id["SUB-5A-001"]["routing_roles"]
    assert subs_by_id["SUB-5A-002"]["kind"] == "commercial_like_for_like"
    assert subs_by_id["SUB-5A-002"]["engineering_review_required"] is False

    # 2) T-9 cutoff (2027-07-01T00:00:00Z): only early POs issued by July 1 appear, and ONLY at their Ordered state
    snap_t9 = cli.get_materials_readiness(as_of_month="T-9")
    po_nums_t9 = {p["po_number"] for p in snap_t9["purchase_orders"]}
    assert {"PO-REF-A-2027-0101", "PO-REF-A-2027-0104", "PO-REF-A-2027-0108", "PO-REF-A-2027-0133"} == po_nums_t9
    for po in snap_t9["purchase_orders"]:
        assert po["status"] == "Ordered"
        assert po["kitting_status"] == "Not Kitted"
    # Substitutions published in Feb 2028 must NOT leak into T-9
    assert snap_t9["substitutions"] == []

    # 3) Authenticated PPC observable_reader contract (schema=evidence, unit_id=5A, dataset=erp)
    sample_erp = copy.deepcopy(cli._v2_loader.erp)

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
    denied_snap = denied_cli.get_materials_readiness(as_of_month="T-0")
    assert denied_snap["envelope"]["data_mode"] == "ppc_projection_v2"
    assert denied_snap["live_source_status"] == "fallback_to_projection"


def test_slice_b1_job_packs_immutable_revisions_cold_eyes_gates_and_contractor_lane():
    client = _make_client()

    r = client.get("/api/v1/job-packs", params={"as_of_month": "T-0"})
    assert r.status_code == 200
    body = r.json()
    assert len(body["packages"]) >= 6
    assert "overall_readiness_score" not in body
    assert "single_green_status" not in body

    # Verify four independent role-owned Cold Eyes gates with named synthetic authorities
    by_tag = {p["equipment_tag"]: p for p in body["packages"]}
    e5101b = by_tag["E-5101B"]
    gates = {g["gate_id"]: g for g in e5101b["cold_eyes_gates"]}
    assert set(gates.keys()) == {
        "engineering_basis",
        "materials_kitting",
        "operations_isolation",
        "safety_moc",
    }
    assert gates["materials_kitting"]["owner_role"] == "Materials & Logistics Lead"
    assert gates["materials_kitting"]["status"] == "blocked"
    assert gates["operations_isolation"]["owner_role"] == "Area Operations Authority"
    # C-5101 technical substitution SUB-5A-001 blocks engineering and materials gates
    c5101_gates = {g["gate_id"]: g for g in by_tag["C-5101"]["cold_eyes_gates"]}
    assert c5101_gates["engineering_basis"]["status"] == "blocked"
    assert c5101_gates["safety_moc"]["status"] == "blocked"

    # Immutable WorkPackageRevision staling on scope edit, then clean v2 issuance
    pkg_id = e5101b["package_id"]
    assert e5101b["current_revision"]["revision_number"] == 1
    assert e5101b["current_revision"]["stale"] is False

    r_edit = client.post(
        f"/api/v1/job-packs/{pkg_id}/scope-edit",
        json={"edited_by": "TAR Manager", "change_summary": "Added nozzle N4 UT weld inspection to E-5101B"},
    )
    assert r_edit.status_code == 200
    edited = r_edit.json()
    assert edited["current_revision"]["revision_number"] == 1
    assert edited["current_revision"]["stale"] is True
    assert edited["current_revision"]["status"] == "stale_scope_changed"

    # Issue immutable v2 revision -> v1 remains immutable in history as superseded, v2 is current and fresh
    r_rev = client.post(
        f"/api/v1/job-packs/{pkg_id}/revisions",
        json={"issued_by": "Lead Inspection Engineer", "revision_note": "Incorporated N4 UT inspection & updated redlines"},
    )
    assert r_rev.status_code == 200
    revised = r_rev.json()
    assert revised["current_revision"]["revision_number"] == 2
    assert revised["current_revision"]["stale"] is False
    assert len(revised["revision_history"]) == 2
    assert revised["revision_history"][0]["revision_number"] == 1
    assert revised["revision_history"][0]["status"] == "superseded"

    # EPG Contractor review lane: allowed action within assigned area succeeds
    r_c_ok = client.post(
        f"/api/v1/job-packs/{pkg_id}/contractor-review",
        json={
            "contractor_id": "CONT-5A-MECH",
            "action": "flag_field_constraint",
            "note": "300T crane outrigger mat check needed adjacent to E-5101B channel head",
        },
    )
    assert r_c_ok.status_code == 200
    assert len(r_c_ok.json()["contractor_reviews"]) == 1

    # Out-of-area contractor (CONT-5A-CAT is assigned only to 510-B, whereas E-5101B is 510-C) rejected (403)
    r_c_area = client.post(
        f"/api/v1/job-packs/{pkg_id}/contractor-review",
        json={
            "contractor_id": "CONT-5A-CAT",
            "action": "comment",
            "note": "Should be rejected outside assigned area",
        },
    )
    assert r_c_area.status_code == 403

    # Unauthorized action (contractor trying to approve scope or safety gate) rejected (422)
    r_c_bad = client.post(
        f"/api/v1/job-packs/{pkg_id}/contractor-review",
        json={
            "contractor_id": "CONT-5A-MECH",
            "action": "approve_safety_gate",
            "note": "Unauthorized approval attempt",
        },
    )
    assert r_c_bad.status_code == 422


def test_slice_b2_monte_carlo_discovery_if_found_kits_cases_and_offline_tabpfn_script(tmp_path):
    # 1) Offline modeling script runs with zero API keys and writes valid deterministic synthetic predictions
    out_file = tmp_path / "discovery-predictions.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "jobs" / "train_discovery_tabpfn.py"),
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
    assert out_file.is_file(), proc.stderr
    preds = json.loads(out_file.read_text(encoding="utf-8"))
    assert preds["provenance"] == "SYNTHETIC"
    assert preds["model_backend"] in {"deterministic_local_fallback", "tabpfn_autofit_offline"}
    assert len(preds["asset_predictions"]) >= 10
    by_eq_pred = {r["equipment_tag"]: r for r in preds["asset_predictions"]}
    # High-excursion assets must rank above clean NII vessels
    assert by_eq_pred["H-5101"]["discovery_probability"] > by_eq_pred["D-5104"]["discovery_probability"]
    assert by_eq_pred["E-5101B"]["discovery_probability"] > by_eq_pred["D-5105"]["discovery_probability"]

    # 2) Twin API Monte Carlo P50/P80/P90, S-curve, if-found kits, and shift-level DiscoveryCase workflow
    client = _make_client()
    r_t0 = client.get("/api/v1/discovery/risk", params={"as_of_month": "T-0"})
    assert r_t0.status_code == 200
    risk_t0 = r_t0.json()
    mc = risk_t0["monte_carlo"]
    assert mc["seed"] == 20280501
    assert mc["trials"] >= 1000
    assert mc["standards"] == ["AACE RP 112R-20", "AACE RP 41R-08", "API 571", "API 581"]
    assert mc["p10_cost_usd"] <= mc["p50_cost_usd"] <= mc["p80_cost_usd"] <= mc["p90_cost_usd"]
    assert mc["p10_hours"] <= mc["p50_hours"] <= mc["p80_hours"] <= mc["p90_hours"]
    assert len(mc["s_curve_points"]) >= 15

    # Reproducibility check
    r_t0_again = client.get("/api/v1/discovery/risk", params={"as_of_month": "T-0"})
    assert r_t0_again.json()["monte_carlo"] == mc

    # T-12 cutoff has strictly lower expected discovery exposure than T-0 (IOW excursions haven't accumulated yet)
    # and withholds T-0 offline TabPFN/fallback predictions (INFO-001)
    r_t12 = client.get("/api/v1/discovery/risk", params={"as_of_month": "T-12"})
    assert r_t12.status_code == 200
    risk_t12 = r_t12.json()
    assert risk_t12["monte_carlo"]["p80_cost_usd"] < mc["p80_cost_usd"]
    assert risk_t12["model_predictions"]["cutoff_status"] == "withheld_before_t0_snapshot"
    assert risk_t12["model_predictions"]["asset_predictions"] == []

    # Pre-engineered if-found kits with API 579 FFS triggers
    kits = risk_t0["if_found_kits"]
    assert len(kits) >= 3
    assert any(k["item_code"] == "REFA-U5A-MAT-012" and "API 579" in k["api_579_ffs_trigger"] for k in kits)
    assert risk_t0["model_predictions"]["provenance"] == "SYNTHETIC"

    # Shift-level DiscoveryCase logging workflow
    r_case = client.post(
        "/api/v1/discovery/cases",
        json={
            "equipment_tag": "E-5101B",
            "shift_number": 21,
            "finding_summary": "IRIS tube inspection found localized baffle-cut wall loss >40% on rows 3-5",
            "api_579_part": "API 579-1 Part 5 (Local Metal Loss)",
            "if_found_kit_code": "REFA-U5A-MAT-012",
            "estimated_additional_hours": 140.0,
            "estimated_additional_cost_usd": 68000.0,
            "reported_by": "David Okafor (Synthetic)",
        },
    )
    assert r_case.status_code == 200
    case_body = r_case.json()
    assert case_body["status"] == "logged_pending_engineering_disposition"
    assert "Lead Inspection Engineer" in case_body["required_signoff_roles"]

    r_list = client.get("/api/v1/discovery/cases")
    assert r_list.status_code == 200
    assert len(r_list.json()["cases"]) == 1

    # Per-exercise isolation: EX-ALT has 0 logged discovery cases
    r_alt = client.get("/api/v1/discovery/cases", params={"exercise_id": "EX-ALT"})
    assert r_alt.status_code == 200
    assert r_alt.json()["cases"] == []

    # Invalid shift or unknown equipment tag rejected
    assert (
        client.post(
            "/api/v1/discovery/cases",
            json={
                "equipment_tag": "Z-9999",
                "shift_number": 21,
                "finding_summary": "Bad tag",
                "api_579_part": "API 579-1 Part 4",
                "estimated_additional_hours": 10.0,
                "estimated_additional_cost_usd": 5000.0,
                "reported_by": "Inspector",
            },
        ).status_code
        == 404
    )
