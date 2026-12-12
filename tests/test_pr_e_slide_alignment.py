"""Validation-first tests for slide alignment: planner bundle validation + Pilot Measures, effort and cost history, and read-only default."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "apps" / "impactweb" / "backend"))
sys.path.insert(0, str(REPO_ROOT / "apps" / "twin" / "backend"))

from scripts.windows_native_smoke import check_exchanger_history  # noqa: E402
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


def test_asset_context_reports_only_issued_2025_cost_and_effort(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """PPC issued historical effort and cost. A prior P6 duration cannot be inferred from hours."""
    _, twin = _make_stack(tmp_path, monkeypatch, name="p6_epcc.db")
    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO").status_code == 200

    r_ctx = twin.get("/api/v1/plant/equipment/E-5101B/context?exercise_id=EX-DEMO")
    assert r_ctx.status_code == 200, r_ctx.text
    ctx = r_ctx.json()

    check_exchanger_history(ctx)
    with pytest.raises(AssertionError):
        check_exchanger_history({**ctx, "p6_schedule_history": {"provenance": "SYNTHETIC"}})
    with pytest.raises(AssertionError):
        check_exchanger_history({**ctx, "epcc_cost_history": {**ctx["epcc_cost_history"], "actual_hours": 0}})
    assert ctx["p6_schedule_history"] is None
    assert ctx["prior_tar_history"][0]["actual_id"] == "ACT-2025-04"
    assert ctx["prior_tar_history"][0]["estimated_hours"] == 320

    epcc = ctx["epcc_cost_history"]
    assert epcc["provenance"] == "SYNTHETIC"
    assert epcc["prior_tar"] == "TAR-5A-2025"
    assert epcc["estimated_cost_usd"] == 88000
    assert epcc["actual_cost_usd"] == 196000
    assert epcc["actual_hours"] == 590
    assert isinstance(epcc["variance_pct"], float)


def test_twin_write_through_defaults_to_true_with_read_only_toggle_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Both EX-DEMO and newly created exercises default twin_write_through to True and can be toggled False for read-only mode."""
    iw, twin = _make_stack(tmp_path, monkeypatch, name="writethrough_default.db")
    fac_hdr = _login(iw, "facilitator@demo.local")

    ex_demo = iw.get("/api/v1/exercises/EX-DEMO", headers=fac_hdr).json()
    assert ex_demo["twin_write_through"] is True

    r_new = iw.post(
        "/api/v1/exercises",
        json={"id": "EX-WT-NEW", "name": "Write-Through Default Test", "mode": "planning"},
        headers=fac_hdr,
    )
    assert r_new.status_code == 201, r_new.text
    assert r_new.json()["twin_write_through"] is True

    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO").status_code == 200
    assert twin.get("/api/v1/kpis?exercise_id=EX-DEMO").json()["twin_write_through"] is True
    assert twin.get("/api/v1/change-requests/prefill?tag=C-5101&exercise_id=EX-DEMO").json()["twin_write_through"] is True

    # Switching OFF updates KPIs and prefill immediately to demonstrate read-only fallback
    r_off = iw.patch(
        "/api/v1/exercises/EX-DEMO/write-through",
        json={"twin_write_through": False},
        headers=fac_hdr,
    )
    assert r_off.status_code == 200 and r_off.json()["twin_write_through"] is False
    assert twin.get("/api/v1/kpis?exercise_id=EX-DEMO").json()["twin_write_through"] is False
    assert twin.get("/api/v1/change-requests/prefill?tag=C-5101&exercise_id=EX-DEMO").json()["twin_write_through"] is False


def test_bundle_validation_rejects_missing_stale_epoch_and_unresynced_reset_in_planning_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Planning-mode bundle validation enforces X-Exercise-Epoch inside the exercise lock and refuses stale post-reset Twin state."""
    iw, twin = _make_stack(tmp_path, monkeypatch, name="bundle_epoch.db")
    fac_hdr = _login(iw, "facilitator@demo.local")
    planner_hdr = _login(iw, "j.planner@demo.local")

    assert (
        iw.post(
            "/api/v1/exercises",
            json={"id": "EX-PLAN-BUNDLE", "name": "Bundle Epoch Guard", "mode": "planning"},
            headers=fac_hdr,
        ).status_code
        == 201
    )
    assert (
        iw.post(
            "/api/v1/exercises/EX-PLAN-BUNDLE/memberships",
            json={"email": "j.planner@demo.local", "role": "planner"},
            headers=fac_hdr,
        ).status_code
        in {200, 201}
    )
    assert twin.post("/api/v1/sync?exercise_id=EX-PLAN-BUNDLE", headers=planner_hdr).status_code == 200
    cl = twin.get("/api/v1/clusters?exercise_id=EX-PLAN-BUNDLE").json()
    cid = (cl["isolation_clusters"] + cl["scaffold_clusters"] + cl["access_clusters"])[0]["id"]

    # Missing X-Exercise-Epoch in planning mode -> 409
    assert (
        twin.post(
            f"/api/v1/clusters/{cid}/validate?exercise_id=EX-PLAN-BUNDLE",
            json={"decision": "confirm"},
            headers=planner_hdr,
        ).status_code
        == 409
    )
    # Wrong epoch -> 409
    assert (
        twin.post(
            f"/api/v1/clusters/{cid}/validate?exercise_id=EX-PLAN-BUNDLE",
            json={"decision": "confirm"},
            headers={**planner_hdr, "X-Exercise-Epoch": "99"},
        ).status_code
        == 409
    )
    # Current epoch 1 -> 200
    assert (
        twin.post(
            f"/api/v1/clusters/{cid}/validate?exercise_id=EX-PLAN-BUNDLE",
            json={"decision": "confirm", "note": "Epoch 1 confirmed"},
            headers={**planner_hdr, "X-Exercise-Epoch": "1"},
        ).status_code
        == 200
    )

    # Reset exercise in IMPACT Web (bumps epoch to 2) WITHOUT syncing Twin
    r_reset = iw.post(
        "/api/v1/exercises/EX-PLAN-BUNDLE/reset",
        headers={**fac_hdr, "X-Exercise-Epoch": "1"},
    )
    assert r_reset.status_code == 200, r_reset.text
    assert r_reset.json()["epoch"] == 2

    # Simulate a graph-store persistence failure during mismatch cleanup (preserving the old epoch-1 snapshot),
    # then clear in-memory state to force re-hydration: must still return 409 and hide stale confirmations on reads!
    plant_store = twin.app.state.sync_engine.plant_store
    orig_set_scope = getattr(plant_store, "set_scope_graph", None)
    if orig_set_scope is not None:
        def _failing_set_scope(*_args, **_kwargs):
            raise OSError("Simulated Neo4j transient write failure during cleanup")

        monkeypatch.setattr(plant_store, "set_scope_graph", _failing_set_scope)

    # Both stale epoch 1 AND new epoch 2 are rejected (409) until Twin syncs epoch 2,
    # and stale confirmations stay hidden even if cleanup persistence failed and Twin restarts/re-hydrates.
    assert (
        twin.post(
            f"/api/v1/clusters/{cid}/validate?exercise_id=EX-PLAN-BUNDLE",
            json={"decision": "confirm"},
            headers={**planner_hdr, "X-Exercise-Epoch": "1"},
        ).status_code
        == 409
    )
    if orig_set_scope is not None:
        monkeypatch.setattr(plant_store, "set_scope_graph", orig_set_scope)
    # Simulate Twin restart by clearing in-memory state cache so _get_state re-hydrates from persisted snapshot
    twin.app.state.sync_engine._states.pop("EX-PLAN-BUNDLE", None)
    cl_rehydrated = twin.get("/api/v1/clusters?exercise_id=EX-PLAN-BUNDLE").json()
    assert cl_rehydrated["confirmed_shared_hours_saved"] == 0
    rehydrated_target = next(
        c for c in (cl_rehydrated["isolation_clusters"] + cl_rehydrated["scaffold_clusters"] + cl_rehydrated["access_clusters"])
        if c["id"] == cid
    )
    assert rehydrated_target["validation_status"] == "pending"
    assert twin.get("/api/v1/kpis?exercise_id=EX-PLAN-BUNDLE").json()["confirmed_shared_hours_saved"] == 0
    assert (
        twin.post(
            f"/api/v1/clusters/{cid}/validate?exercise_id=EX-PLAN-BUNDLE",
            json={"decision": "confirm"},
            headers={**planner_hdr, "X-Exercise-Epoch": "2"},
        ).status_code
        == 409
    )

    # After syncing Twin to epoch 2, old epoch 1 validation is cleared and epoch 2 validation succeeds
    assert twin.post("/api/v1/sync?exercise_id=EX-PLAN-BUNDLE", headers=planner_hdr).status_code == 200
    assert twin.get("/api/v1/kpis?exercise_id=EX-PLAN-BUNDLE").json()["confirmed_shared_hours_saved"] == 0
    assert (
        twin.post(
            f"/api/v1/clusters/{cid}/validate?exercise_id=EX-PLAN-BUNDLE",
            json={"decision": "confirm", "note": "Epoch 2 confirmed"},
            headers={**planner_hdr, "X-Exercise-Epoch": "2"},
        ).status_code
        == 200
    )

    # Simulate a concurrent reset occurring between pre-check and post-write re-verification:
    # must roll back the validation and return 409 with zero stale validation left behind.
    orig_get_ex = twin.app.state.sync_engine.impactweb_client.get_exercise
    calls = {"n": 0}

    def _racy_get_ex(ex_id: str) -> dict:
        calls["n"] += 1
        meta = dict(orig_get_ex(ex_id))
        if calls["n"] >= 2:
            meta["epoch"] = int(meta.get("epoch", 2)) + 1
        return meta

    monkeypatch.setattr(twin.app.state.sync_engine.impactweb_client, "get_exercise", _racy_get_ex)
    r_race = twin.post(
        f"/api/v1/clusters/{cid}/validate?exercise_id=EX-PLAN-BUNDLE",
        json={"decision": "reject", "note": "Racy concurrent reset"},
        headers={**planner_hdr, "X-Exercise-Epoch": "2"},
    )
    assert r_race.status_code == 409
    # Verify reset-era validations are invalidated immediately so neither clusters nor KPIs expose stale confirmations before sync
    monkeypatch.setattr(twin.app.state.sync_engine.impactweb_client, "get_exercise", orig_get_ex)
    cl_after_race = twin.get("/api/v1/clusters?exercise_id=EX-PLAN-BUNDLE").json()
    target_after_race = next(
        c for c in (cl_after_race["isolation_clusters"] + cl_after_race["scaffold_clusters"] + cl_after_race["access_clusters"])
        if c["id"] == cid
    )
    assert target_after_race["validation_status"] == "pending"
    assert cl_after_race["confirmed_shared_hours_saved"] == 0
    assert twin.get("/api/v1/kpis?exercise_id=EX-PLAN-BUNDLE").json()["confirmed_shared_hours_saved"] == 0

    # With persisted validations and no IMPACT Web client, reads MUST fail closed (0 confirmed bundles/hours)
    st_unverified = twin.app.state.sync_engine._get_state("EX-PLAN-BUNDLE")
    st_unverified.cluster_validations[cid] = {
        "status": "confirmed",
        "epoch": st_unverified.epoch,
        "validated_by": "J. Planner",
        "validated_at": "2026-11-28T00:00:00+00:00",
        "note": "Persisted snapshot",
    }
    monkeypatch.setattr(twin.app.state.sync_engine, "impactweb_client", None)
    cl_no_iw = twin.get("/api/v1/clusters?exercise_id=EX-PLAN-BUNDLE").json()
    assert cl_no_iw["confirmed_bundle_count"] == 0
    assert cl_no_iw["confirmed_shared_hours_saved"] == 0
    kpi_no_iw = twin.get("/api/v1/kpis?exercise_id=EX-PLAN-BUNDLE").json()
    assert kpi_no_iw["confirmed_bundle_count"] == 0
    assert kpi_no_iw["confirmed_shared_hours_saved"] == 0


def test_existing_database_with_write_through_false_migrates_once_to_true_and_preserves_later_toggle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Upgrading a pre-existing DB migrates EX-DEMO once to True, preserves custom exercises explicitly set OFF, and preserves later toggles."""
    import sqlite3

    monkeypatch.setenv("AUTH_MODE", "local")
    monkeypatch.setenv("JWT_SECRET", "jwt-pr-e-mig")
    monkeypatch.setenv("EDGE_AUTH_SECRET", "edge-pr-e-mig")
    monkeypatch.setenv("FACILITATOR_EMAILS", "facilitator@demo.local")
    db_path = tmp_path / "upgrade_wt.db"

    # Initial boot creates schema and seeds EX-DEMO; facilitator creates a custom exercise explicitly set OFF
    app_v1 = create_impactweb_app(
        database_url=f"sqlite:///{db_path}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="local",
        jwt_secret="jwt-pr-e-mig",
        edge_auth_secret="edge-pr-e-mig",
    )
    iw1 = TestClient(app_v1)
    fac_hdr = _login(iw1, "facilitator@demo.local")
    r_cust = iw1.post(
        "/api/v1/exercises",
        json={"id": "EX-CUSTOM-OFF", "name": "Deliberately Read-Only", "mode": "planning", "twin_write_through": False},
        headers=fac_hdr,
    )
    assert r_cust.status_code == 201 and r_cust.json()["twin_write_through"] is False

    # Simulate a pre-upgrade DB where EX-DEMO had twin_write_through=0 and the new migration has not yet run
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE exercise SET twin_write_through = 0 WHERE id = 'EX-DEMO'")
    conn.execute("DELETE FROM schema_migration WHERE id = '2026-12-03-default-ex-demo-twin-write-through-true'")
    conn.commit()
    conn.close()

    # First startup after upgrade migrates EX-DEMO to True while preserving EX-CUSTOM-OFF as False
    app_v2 = create_impactweb_app(
        database_url=f"sqlite:///{db_path}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="local",
        jwt_secret="jwt-pr-e-mig",
        edge_auth_secret="edge-pr-e-mig",
    )
    iw2 = TestClient(app_v2)
    assert iw2.get("/api/v1/exercises/EX-DEMO", headers=fac_hdr).json()["twin_write_through"] is True
    assert iw2.get("/api/v1/exercises/EX-CUSTOM-OFF", headers=fac_hdr).json()["twin_write_through"] is False

    # Facilitator explicitly disables write-through on EX-DEMO; subsequent restart MUST preserve False
    assert (
        iw2.patch(
            "/api/v1/exercises/EX-DEMO/write-through",
            json={"twin_write_through": False},
            headers=fac_hdr,
        ).status_code
        == 200
    )
    app_v3 = create_impactweb_app(
        database_url=f"sqlite:///{db_path}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="local",
        jwt_secret="jwt-pr-e-mig",
        edge_auth_secret="edge-pr-e-mig",
    )
    iw3 = TestClient(app_v3)
    assert iw3.get("/api/v1/exercises/EX-DEMO", headers=fac_hdr).json()["twin_write_through"] is False
    assert iw3.get("/api/v1/exercises/EX-CUSTOM-OFF", headers=fac_hdr).json()["twin_write_through"] is False
