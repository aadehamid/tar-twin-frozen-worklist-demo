"""Validation-first tests for slide alignment: planner bundle validation + Pilot Measures, P6/EPCC history, and read-only default."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "apps" / "impactweb" / "backend"))
sys.path.insert(0, str(REPO_ROOT / "apps" / "twin" / "backend"))

from impactweb.app import create_app as create_impactweb_app  # noqa: E402
from twin.app import create_app as create_twin_app  # noqa: E402
from twin.clients import CmmsClient, ImpactWebClient  # noqa: E402


def _make_stack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str = "pr_e.db") -> tuple[TestClient, TestClient]:
    monkeypatch.setenv("AUTH_MODE", "local")
    monkeypatch.setenv("JWT_SECRET", "jwt-pr-e-test")
    monkeypatch.setenv("EDGE_AUTH_SECRET", "edge-pr-e-test")
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "false")
    monkeypatch.setenv("FACILITATOR_EMAILS", "facilitator@demo.local")
    db_path = tmp_path / name
    iw_app = create_impactweb_app(
        database_url=f"sqlite:///{db_path}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        twin_sync_token="sync-pr-e",
        twin_raise_token="raise-pr-e",
        auth_mode="local",
        jwt_secret="jwt-pr-e-test",
        edge_auth_secret="edge-pr-e-test",
    )
    iw = TestClient(iw_app)
    iw_cli = ImpactWebClient(
        base_url="http://testserver",
        sync_token="sync-pr-e",
        raise_token="raise-pr-e",
        http_client=iw,
    )
    cmms_cli = CmmsClient(base_url="http://testserver", sync_token="sync-pr-e", http_client=iw)
    twin_app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        impactweb_client=iw_cli,
        cmms_client=cmms_cli,
        twin_sync_token="sync-pr-e",
        auth_mode="local",
        jwt_secret="jwt-pr-e-test",
        edge_auth_secret="edge-pr-e-test",
    )
    twin = TestClient(twin_app)
    return iw, twin


def _login(iw: TestClient, email: str) -> dict[str, str]:
    r = iw.post("/api/v1/auth/login", json={"email": email, "password": "demo-pass-2028"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_planner_bundle_validation_enforces_roles_and_feeds_pilot_measures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Planners can confirm/reject candidate shared-setup bundles; viewers are refused (403); confirmed savings feed KPIs."""
    iw, twin = _make_stack(tmp_path, monkeypatch, name="bundles.db")
    planner_hdr = _login(iw, "j.planner@demo.local")
    viewer_hdr = _login(iw, "viewer@demo.local")

    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO").status_code == 200
    cl_before = twin.get("/api/v1/clusters?exercise_id=EX-DEMO").json()
    all_clusters = cl_before["isolation_clusters"] + cl_before["scaffold_clusters"] + cl_before["access_clusters"]
    assert len(all_clusters) >= 2
    first = all_clusters[0]
    second = all_clusters[1]
    assert first["validation_status"] == "pending"
    assert cl_before["confirmed_shared_hours_saved"] == 0
    assert cl_before["confirmed_bundle_count"] == 0

    # Viewer cannot confirm or reject candidate bundles
    r_unauth = twin.post(
        f"/api/v1/clusters/{first['id']}/validate?exercise_id=EX-DEMO",
        json={"decision": "confirm", "note": "Should be blocked"},
        headers=viewer_hdr,
    )
    assert r_unauth.status_code == 403

    # Unknown cluster id fails with 404
    assert (
        twin.post(
            "/api/v1/clusters/CL-DOES-NOT-EXIST/validate?exercise_id=EX-DEMO",
            json={"decision": "confirm"},
            headers=planner_hdr,
        ).status_code
        == 404
    )

    # Planner confirms first bundle and rejects second bundle
    r_conf = twin.post(
        f"/api/v1/clusters/{first['id']}/validate?exercise_id=EX-DEMO",
        json={"decision": "confirm", "note": "Verified shared scaffold bay and access window"},
        headers=planner_hdr,
    )
    assert r_conf.status_code == 200, r_conf.text
    assert r_conf.json()["validation_status"] == "confirmed"
    assert r_conf.json()["validated_by"] == "J. Planner"

    r_rej = twin.post(
        f"/api/v1/clusters/{second['id']}/validate?exercise_id=EX-DEMO",
        json={"decision": "reject", "note": "Separate craft windows required"},
        headers=planner_hdr,
    )
    assert r_rej.status_code == 200, r_rej.text
    assert r_rej.json()["validation_status"] == "rejected"

    # Clusters summary and KPIs report the planner-confirmed reduction and all three Pilot Measures
    cl_after = twin.get("/api/v1/clusters?exercise_id=EX-DEMO").json()
    assert cl_after["confirmed_bundle_count"] == 1
    assert cl_after["rejected_bundle_count"] == 1
    assert cl_after["confirmed_shared_hours_saved"] == int(first["shared_hours"])
    assert cl_after["confirmed_shared_cost_saved_usd"] == int(first["shared_cost_usd"])

    kpis = twin.get("/api/v1/kpis?exercise_id=EX-DEMO").json()
    assert kpis["confirmed_shared_hours_saved"] == int(first["shared_hours"])
    assert kpis["confirmed_shared_cost_saved_usd"] == int(first["shared_cost_usd"])
    assert kpis["confirmed_bundle_count"] == 1
    assert kpis["total_bundle_count"] == len(all_clusters)
    assert "confirmed_match_count" in kpis and "unresolved_match_count" in kpis

    # Resetting a bundle decision returns it to pending and zeros confirmed hours
    r_reset = twin.post(
        f"/api/v1/clusters/{first['id']}/validate?exercise_id=EX-DEMO",
        json={"decision": "reset"},
        headers=planner_hdr,
    )
    assert r_reset.status_code == 200
    assert twin.get("/api/v1/kpis?exercise_id=EX-DEMO").json()["confirmed_shared_hours_saved"] == 0


def test_asset_context_includes_synthetic_p6_schedule_and_epcc_cost_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Asset context card includes synthetic prior-TAR P6 schedule history and EPCC cost history."""
    _, twin = _make_stack(tmp_path, monkeypatch, name="p6_epcc.db")
    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO").status_code == 200

    r_ctx = twin.get("/api/v1/plant/equipment/E-201B/context?exercise_id=EX-DEMO")
    assert r_ctx.status_code == 200, r_ctx.text
    ctx = r_ctx.json()

    p6 = ctx["p6_schedule_history"]
    assert p6["provenance"] == "SYNTHETIC"
    assert p6["prior_tar"] == "TAR-200-2024"
    assert p6["activity_id"].startswith("P6-200-")
    assert p6["planned_duration_days"] > 0
    assert p6["actual_duration_days"] > 0

    epcc = ctx["epcc_cost_history"]
    assert epcc["provenance"] == "SYNTHETIC"
    assert epcc["prior_tar"] == "TAR-200-2024"
    assert epcc["estimated_cost_usd"] > 0
    assert epcc["actual_cost_usd"] > 0
    assert epcc["actual_hours"] > 0
    assert isinstance(epcc["variance_pct"], float)


def test_twin_write_through_defaults_to_false_for_release_one_read_only_alignment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Both EX-DEMO and newly created exercises default twin_write_through to False (read-only) until switched on."""
    iw, twin = _make_stack(tmp_path, monkeypatch, name="readonly_default.db")
    fac_hdr = _login(iw, "facilitator@demo.local")

    ex_demo = iw.get("/api/v1/exercises/EX-DEMO", headers=fac_hdr).json()
    assert ex_demo["twin_write_through"] is False

    r_new = iw.post(
        "/api/v1/exercises",
        json={"id": "EX-RO-NEW", "name": "Read-Only Default Test", "mode": "planning"},
        headers=fac_hdr,
    )
    assert r_new.status_code == 201, r_new.text
    assert r_new.json()["twin_write_through"] is False

    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO").status_code == 200
    assert twin.get("/api/v1/kpis?exercise_id=EX-DEMO").json()["twin_write_through"] is False
    assert twin.get("/api/v1/change-requests/prefill?tag=C-201&exercise_id=EX-DEMO").json()["twin_write_through"] is False
