"""Tests for zero-login Compose DEMO_OPEN_ACCESS passthrough and self-service personal sandboxes."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
for backend in (REPO_ROOT / "apps" / "impactweb" / "backend", REPO_ROOT / "apps" / "twin" / "backend"):
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))

from impactweb.app import create_app as create_impactweb_app  # noqa: E402
from twin.app import create_app as create_twin_app  # noqa: E402
from twin.clients import CmmsClient, ImpactWebClient  # noqa: E402


def _make_stack(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    auth_mode: str = "local",
    demo_open_access: bool = True,
    disable_demo_logins: bool = False,
    name: str = "sandbox.db",
) -> tuple[TestClient, TestClient]:
    monkeypatch.setenv("AUTH_MODE", auth_mode)
    monkeypatch.setenv("JWT_SECRET", "jwt-sandbox-test")
    monkeypatch.setenv("EDGE_AUTH_SECRET", "edge-sandbox-test")
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true" if demo_open_access else "false")
    monkeypatch.setenv("DISABLE_DEMO_LOGINS", "true" if disable_demo_logins else "false")
    monkeypatch.setenv("FACILITATOR_EMAILS", "tar.lead@demo.local,facilitator@demo.local")
    db_path = tmp_path / name
    iw_app = create_impactweb_app(
        database_url=f"sqlite:///{db_path}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        twin_sync_token="sync-sandbox",
        twin_raise_token="raise-sandbox",
        auth_mode=auth_mode,
        jwt_secret="jwt-sandbox-test",
        edge_auth_secret="edge-sandbox-test",
    )
    iw = TestClient(iw_app)
    iw_cli = ImpactWebClient(
        base_url="http://testserver",
        sync_token="sync-sandbox",
        raise_token="raise-sandbox",
        http_client=iw,
    )
    cmms_cli = CmmsClient(base_url="http://testserver", sync_token="sync-sandbox", http_client=iw)
    twin_app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        impactweb_client=iw_cli,
        cmms_client=cmms_cli,
        twin_sync_token="sync-sandbox",
        auth_mode=auth_mode,
        jwt_secret="jwt-sandbox-test",
        edge_auth_secret="edge-sandbox-test",
    )
    twin = TestClient(twin_app)
    return iw, twin


def test_compose_passes_demo_open_access_with_safe_false_default() -> None:
    compose = (REPO_ROOT / "compose.yml").read_text(encoding="utf-8")
    assert compose.count("DEMO_OPEN_ACCESS: ${DEMO_OPEN_ACCESS:-false}") == 2
    assert "DISABLE_DEMO_LOGINS: ${DISABLE_DEMO_LOGINS:-false}" in compose
    assert "MAX_SELF_SERVICE_SANDBOXES: ${MAX_SELF_SERVICE_SANDBOXES:-25}" in compose
    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "DEMO_OPEN_ACCESS=false" in env_example
    assert "MAX_SELF_SERVICE_SANDBOXES=25" in env_example


def test_open_access_colleague_can_clone_isolated_sandbox_without_affecting_ex_demo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    iw, twin = _make_stack(tmp_path, monkeypatch, auth_mode="local", demo_open_access=True, name="iso.db")

    # 1. Anonymous open-access colleague creates a personal sandbox
    res = iw.post("/api/v1/exercises/sandbox", json={"name": "Unit 5A Colleague Practice"})
    assert res.status_code == 201, res.text
    sb = res.json()
    sb_id = sb["id"]
    assert sb_id.startswith("EX-SANDBOX-")
    assert sb["seeded_count"] == 200
    assert sb["allow_external_ai"] is False
    assert sb["twin_write_through"] is False

    # 2. Colleague can mutate their sandbox without touching EX-DEMO
    create_wr = iw.post(
        "/api/v1/work-requests",
        json={
            "exercise_id": sb_id,
            "title": "Sandbox E-5101B gasket check",
            "equipment_text": "510-E-5101B",
            "description": "Isolated sandbox test request for Unit 5A.",
            "category": "Exchanger bundle work",
            "driver": "reliability",
            "source_group": "fixed_equipment",
            "area": "510-C",
            "ript_score": 16,
            "mandatory": False,
            "requires_downtime": True,
            "estimate_hours_by_craft": {"boilermaker": 40, "pipefitter": 20},
        },
    )
    assert create_wr.status_code == 201, create_wr.text

    sb_wrs = iw.get(f"/api/v1/work-requests?exercise_id={sb_id}").json()
    live_wrs = iw.get("/api/v1/work-requests?exercise_id=EX-DEMO").json()
    assert len(sb_wrs) == 201
    assert len(live_wrs) == 200

    # 3. Colleague can switch to TAR Manager inside their sandbox and freeze it without freezing EX-DEMO
    ta_tok = iw.post("/api/v1/auth/login", json={"email": "ta.manager@demo.local", "password": "demo-pass-2028"}).json()["access_token"]
    ta_hdr = {"Authorization": f"Bearer {ta_tok}"}
    frz = iw.post("/api/v1/freezes", json={"exercise_id": sb_id, "event_id": "TAR-5A-2028"}, headers=ta_hdr)
    assert frz.status_code == 201, frz.text
    assert iw.get(f"/api/v1/exercises/{sb_id}").json()["frozen"] is True
    assert iw.get("/api/v1/exercises/EX-DEMO").json()["frozen"] is False

    # 4. Non-admin colleague CANNOT reset EX-DEMO or any sandbox (nobody can wipe another user's work)
    assert iw.post("/api/v1/exercises/EX-DEMO/reset").status_code == 403
    assert iw.post(f"/api/v1/exercises/{sb_id}/reset").status_code == 403
    assert iw.post(f"/api/v1/exercises/{sb_id}/reset", headers=ta_hdr).status_code == 403

    # 5. Digital Twin syncs and isolates the personal sandbox cleanly without login
    tw_sync = twin.post(f"/api/v1/sync?exercise_id={sb_id}")
    assert tw_sync.status_code == 200, tw_sync.text
    tw_items = twin.get(f"/api/v1/scope-items?exercise_id={sb_id}").json()
    assert len(tw_items) == 201


def test_sandbox_synthetic_filter_cap_viewer_gate_delete_and_exe_mode_protection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    iw, _ = _make_stack(tmp_path, monkeypatch, auth_mode="local", demo_open_access=True, name="cap.db")

    # Authenticated read-only viewer token gets 403 even when DEMO_OPEN_ACCESS=true
    viewer_tok = iw.post(
        "/api/v1/auth/login", json={"email": "viewer@demo.local", "password": "demo-pass-2028"}
    ).json()["access_token"]
    viewer_hdr = {"Authorization": f"Bearer {viewer_tok}"}
    assert iw.post("/api/v1/exercises/sandbox", json={}, headers=viewer_hdr).status_code == 403

    # Cap boundary values: 0 disables self-service sandboxes and non-numeric fails closed
    monkeypatch.setenv("MAX_SELF_SERVICE_SANDBOXES", "0")
    assert iw.post("/api/v1/exercises/sandbox", json={"starting_fixture": "blank"}).status_code == 429
    monkeypatch.setenv("MAX_SELF_SERVICE_SANDBOXES", "not-a-number")
    assert iw.post("/api/v1/exercises/sandbox", json={"starting_fixture": "blank"}).status_code == 429
    monkeypatch.delenv("MAX_SELF_SERVICE_SANDBOXES", raising=False)

    # Synthetic filter blocks real company names in sandbox name
    bad = iw.post("/api/v1/exercises/sandbox", json={"name": "Chevron turnaround test"})
    assert bad.status_code == 422

    # Sandbox cap returns 429 cleanly
    monkeypatch.setenv("MAX_SELF_SERVICE_SANDBOXES", "2")
    sb1 = iw.post("/api/v1/exercises/sandbox", json={"starting_fixture": "blank"})
    assert sb1.status_code == 201
    sb1_id = sb1.json()["id"]
    assert iw.post("/api/v1/exercises/sandbox", json={"starting_fixture": "blank"}).status_code == 201
    over = iw.post("/api/v1/exercises/sandbox", json={"starting_fixture": "blank"})
    assert over.status_code == 429

    # Non-admin cannot delete sandboxes; facilitator can delete EX-SANDBOX-* to free cap slots (but not EX-DEMO)
    assert iw.delete(f"/api/v1/exercises/{sb1_id}").status_code == 403
    fac_tok = iw.post(
        "/api/v1/auth/login", json={"email": "facilitator@demo.local", "password": "demo-pass-2028"}
    ).json()["access_token"]
    fac_hdr = {"Authorization": f"Bearer {fac_tok}"}
    assert iw.delete("/api/v1/exercises/EX-DEMO", headers=fac_hdr).status_code == 400
    deleted = iw.delete(f"/api/v1/exercises/{sb1_id}", headers=fac_hdr)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] is True
    assert iw.post("/api/v1/exercises/sandbox", json={"starting_fixture": "blank"}).status_code == 201

    # AUTH_MODE=exe ignores DEMO_OPEN_ACCESS and refuses anonymous sandbox creation
    iw_exe, _ = _make_stack(tmp_path, monkeypatch, auth_mode="exe", demo_open_access=True, name="exe_sb.db")
    assert iw_exe.post("/api/v1/exercises/sandbox", json={}).status_code == 401


def test_deleted_synced_sandbox_keeps_paired_backup_and_restore_consistent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    iw, twin = _make_stack(tmp_path, monkeypatch, auth_mode="local", demo_open_access=True, name="backup_sb.db")
    sync_hdr = {"Authorization": "Bearer sync-sandbox"}

    # Sync EX-DEMO, create + sync a personal sandbox, then delete the sandbox as facilitator
    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO", headers=sync_hdr).status_code == 200
    sb = iw.post("/api/v1/exercises/sandbox", json={"starting_fixture": "blank"})
    assert sb.status_code == 201
    sb_id = sb.json()["id"]
    assert twin.post(f"/api/v1/sync?exercise_id={sb_id}", headers=sync_hdr).status_code == 200

    fac_tok = iw.post(
        "/api/v1/auth/login", json={"email": "facilitator@demo.local", "password": "demo-pass-2028"}
    ).json()["access_token"]
    fac_hdr = {"Authorization": f"Bearer {fac_tok}"}
    assert iw.delete(f"/api/v1/exercises/{sb_id}", headers=fac_hdr).status_code == 200

    # Paired backup cutoffs must be equal (deleted sandbox purged from Twin export) and restore must succeed
    iw_wm = iw.get("/api/v1/admin/watermarks", headers=sync_hdr).json()["cutoffs"]
    tw_export = twin.get("/api/v1/backup/export", headers=sync_hdr).json()
    assert sb_id not in iw_wm
    assert tw_export["cutoffs"] == iw_wm
    assert sb_id not in tw_export["exercises"]

    restore_resp = twin.post("/api/v1/backup/import", json=tw_export, headers=sync_hdr)
    assert restore_resp.status_code == 200, restore_resp.text


def test_mode_d_ignores_forged_exe_identity_headers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    iw, _ = _make_stack(tmp_path, monkeypatch, auth_mode="local", demo_open_access=True, name="forged_hdr.db")
    forged_headers = {
        "X-Edge-Auth": "edge-sandbox-test",
        "X-ExeDev-Email": "facilitator@demo.local",
        "X-ExeDev-UserID": "usr-facilitator",
    }
    me = iw.get("/api/v1/auth/me", headers=forged_headers)
    assert me.status_code == 200
    assert me.json()["email"] == "j.planner@demo.local"
    assert me.json()["is_admin"] is False
    assert iw.post("/api/v1/exercises/EX-DEMO/reset", headers=forged_headers).status_code == 403
