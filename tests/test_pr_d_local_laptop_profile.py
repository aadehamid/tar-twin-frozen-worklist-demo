"""Validation-first tests for PR D: Local laptop hosting profile, DEMO_OPEN_ACCESS, hardened per-person auth, and warmup."""

from __future__ import annotations

import sqlite3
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


def _make_local_stack(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    auth_mode: str = "local",
    demo_open_access: bool = False,
    disable_demo_logins: bool = False,
    name: str = "pr_d.db",
) -> tuple[TestClient, TestClient]:
    monkeypatch.setenv("AUTH_MODE", auth_mode)
    monkeypatch.setenv("JWT_SECRET", "jwt-pr-d-test")
    monkeypatch.setenv("EDGE_AUTH_SECRET", "edge-pr-d-test")
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true" if demo_open_access else "false")
    monkeypatch.setenv("DISABLE_DEMO_LOGINS", "true" if disable_demo_logins else "false")
    monkeypatch.setenv("FACILITATOR_EMAILS", "tar.lead@demo.local,facilitator@demo.local")
    db_path = tmp_path / name
    iw_app = create_impactweb_app(
        database_url=f"sqlite:///{db_path}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        twin_sync_token="sync-pr-d",
        twin_raise_token="raise-pr-d",
        auth_mode=auth_mode,
        jwt_secret="jwt-pr-d-test",
        edge_auth_secret="edge-pr-d-test",
    )
    iw = TestClient(iw_app)
    iw_cli = ImpactWebClient(
        base_url="http://testserver",
        sync_token="sync-pr-d",
        raise_token="raise-pr-d",
        http_client=iw,
    )
    cmms_cli = CmmsClient(base_url="http://testserver", sync_token="sync-pr-d", http_client=iw)
    twin_app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        impactweb_client=iw_cli,
        cmms_client=cmms_cli,
        twin_sync_token="sync-pr-d",
        auth_mode=auth_mode,
        jwt_secret="jwt-pr-d-test",
        edge_auth_secret="edge-pr-d-test",
    )
    twin = TestClient(twin_app)
    return iw, twin


def test_demo_open_access_enables_frictionless_local_exploration_but_protects_tar_controls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """In AUTH_MODE=local + DEMO_OPEN_ACCESS=true, visitors explore without sign-in while TAR Controls stay admin-only."""
    iw, twin = _make_local_stack(tmp_path, monkeypatch, auth_mode="local", demo_open_access=True, name="open.db")

    mode_iw = iw.get("/api/v1/auth/mode").json()
    assert mode_iw["auth_mode"] == "local"
    assert mode_iw["demo_open_access"] is True

    mode_tw = twin.get("/api/v1/auth/mode").json()
    assert mode_tw["demo_open_access"] is True

    # Unauthenticated visitor automatically resolves to interactive planner guest (NOT admin!)
    me_iw = iw.get("/api/v1/auth/me")
    assert me_iw.status_code == 200, me_iw.text
    assert me_iw.json()["is_admin"] is False
    assert me_iw.json()["email"] == "j.planner@demo.local"

    # Visitor can read work requests and sync/explore Twin without logging in
    assert iw.get("/api/v1/work-requests?exercise_id=EX-DEMO").status_code == 200
    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=true").status_code == 200
    me_tw = twin.get("/api/v1/auth/me?exercise_id=EX-DEMO")
    assert me_tw.status_code == 200, me_tw.text
    assert me_tw.json()["effective_role"] == "planner"
    assert me_tw.json()["is_admin"] is False

    # TAR Controls MUST remain admin-protected (403 for open-access guest!)
    assert iw.post("/api/v1/exercises/EX-DEMO/reset").status_code == 403
    assert iw.patch("/api/v1/exercises/EX-DEMO/settings", json={"allow_external_ai": False}).status_code == 403
    assert iw.get("/api/v1/admin/activity").status_code == 403
    assert (
        iw.post(
            "/api/v1/admin/local-users",
            json={"email": "guest.one@example.test", "full_name": "Guest One", "role": "planner"},
        ).status_code
        == 403
    )

    # Signed-in admin CAN access TAR Controls
    fac_tok = iw.post("/api/v1/auth/login", json={"email": "facilitator@demo.local", "password": "demo-pass-2028"}).json()["access_token"]
    assert iw.get("/api/v1/admin/activity", headers={"Authorization": f"Bearer {fac_tok}"}).status_code == 200


def test_demo_open_access_is_strictly_ignored_in_exe_auth_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """AUTH_MODE=exe MUST unconditionally ignore DEMO_OPEN_ACCESS=true and refuse anonymous callers."""
    iw, twin = _make_local_stack(tmp_path, monkeypatch, auth_mode="exe", demo_open_access=True, name="exe_ignore.db")

    assert iw.get("/api/v1/auth/mode").json()["demo_open_access"] is False
    assert twin.get("/api/v1/auth/mode").json()["demo_open_access"] is False
    assert iw.get("/api/v1/auth/me").status_code == 401
    assert iw.get("/api/v1/work-requests?exercise_id=EX-DEMO").status_code == 401
    assert twin.get("/api/v1/auth/me?exercise_id=EX-DEMO").status_code == 401


def test_hardened_local_auth_disables_demo_logins_and_enforces_expiry_revoke_lockout_and_activity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """When DEMO_OPEN_ACCESS=false + DISABLE_DEMO_LOGINS=true, seeded demo logins fail and per-person accounts enforce expiry, revoke, and lockout."""
    iw, _ = _make_local_stack(
        tmp_path,
        monkeypatch,
        auth_mode="local",
        demo_open_access=False,
        disable_demo_logins=True,
        name="hardened.db",
    )

    # Non-superuser seeded demo login refused when DISABLE_DEMO_LOGINS=true
    r_demo = iw.post("/api/v1/auth/login", json={"email": "j.planner@demo.local", "password": "demo-pass-2028"})
    assert r_demo.status_code == 403

    # Admin (facilitator) can sign in to issue per-person accounts
    fac_tok = iw.post("/api/v1/auth/login", json={"email": "facilitator@demo.local", "password": "demo-pass-2028"}).json()["access_token"]
    fac_hdr = {"Authorization": f"Bearer {fac_tok}"}

    # Issue a per-person local user with random password + expiry
    r_user = iw.post(
        "/api/v1/admin/local-users",
        json={
            "email": "colleague.one@example.test",
            "full_name": "Colleague One",
            "role": "planner",
            "exercise_id": "EX-DEMO",
            "expires_in_hours": 24,
        },
        headers=fac_hdr,
    )
    assert r_user.status_code == 201, r_user.text
    created = r_user.json()
    uid = created["user_id"]
    gen_pw = created["generated_password"]
    assert len(gen_pw) >= 12 and gen_pw != "demo-pass-2028"

    # Per-person user logs in cleanly
    r_login = iw.post("/api/v1/auth/login", json={"email": "colleague.one@example.test", "password": gen_pw})
    assert r_login.status_code == 200, r_login.text
    user_tok = r_login.json()["access_token"]
    user_hdr = {"Authorization": f"Bearer {user_tok}"}
    assert iw.get("/api/v1/auth/me", headers=user_hdr).status_code == 200

    # Re-provisioning an active ordinary account MUST fail with 409 without changing password, expiry, or membership
    r_dup_active = iw.post(
        "/api/v1/admin/local-users",
        json={
            "email": "colleague.one@example.test",
            "full_name": "Overwrite Active",
            "role": "viewer",
            "exercise_id": "EX-DEMO",
            "expires_in_hours": 1,
        },
        headers=fac_hdr,
    )
    assert r_dup_active.status_code == 409
    assert iw.post("/api/v1/auth/login", json={"email": "colleague.one@example.test", "password": gen_pw}).status_code == 200
    mems = iw.get("/api/v1/exercises/EX-DEMO/memberships", headers=fac_hdr).json()
    colleague_mem = [m for m in mems if m["email"] == "colleague.one@example.test"]
    assert len(colleague_mem) == 1 and colleague_mem[0]["role"] == "planner"

    # Revoking the user immediately invalidates BOTH future logins AND the existing JWT!
    r_rev = iw.post(f"/api/v1/admin/local-users/{uid}/revoke", headers=fac_hdr)
    assert r_rev.status_code == 200
    assert iw.get("/api/v1/auth/me", headers=user_hdr).status_code == 401
    assert iw.post("/api/v1/auth/login", json={"email": "colleague.one@example.test", "password": gen_pw}).status_code == 403

    # Re-provisioning an existing ordinary account (even revoked) MUST fail with 409 without resetting credentials or revocation
    r_dup_ord = iw.post(
        "/api/v1/admin/local-users",
        json={
            "email": "colleague.one@example.test",
            "full_name": "Takeover Attempt",
            "role": "facilitator",
            "exercise_id": "EX-DEMO",
            "expires_in_hours": 48,
        },
        headers=fac_hdr,
    )
    assert r_dup_ord.status_code == 409
    assert iw.post("/api/v1/auth/login", json={"email": "colleague.one@example.test", "password": gen_pw}).status_code == 403

    # Provisioning a global facilitator email MUST fail with 409 without resetting its password or role
    r_dup_fac = iw.post(
        "/api/v1/admin/local-users",
        json={
            "email": "facilitator@demo.local",
            "full_name": "Facilitator Takeover",
            "role": "viewer",
            "exercise_id": "EX-DEMO",
            "expires_in_hours": 24,
        },
        headers=fac_hdr,
    )
    assert r_dup_fac.status_code == 409
    # Original global facilitator credentials and admin access remain intact
    r_fac_relogin = iw.post("/api/v1/auth/login", json={"email": "facilitator@demo.local", "password": "demo-pass-2028"})
    assert r_fac_relogin.status_code == 200
    assert iw.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {r_fac_relogin.json()['access_token']}"}).json()["is_admin"] is True

    # Expired user is refused immediately
    r_exp_u = iw.post(
        "/api/v1/admin/local-users",
        json={
            "email": "expired.guest@example.test",
            "full_name": "Expired Guest",
            "role": "viewer",
            "exercise_id": "EX-DEMO",
            "expires_in_hours": 0,
        },
        headers=fac_hdr,
    )
    assert r_exp_u.status_code == 201
    exp_pw = r_exp_u.json()["generated_password"]
    assert iw.post("/api/v1/auth/login", json={"email": "expired.guest@example.test", "password": exp_pw}).status_code == 403

    # 5 consecutive failed logins trigger temporary lockout (429)
    r_lock_u = iw.post(
        "/api/v1/admin/local-users",
        json={
            "email": "lockout.guest@example.test",
            "full_name": "Lockout Guest",
            "role": "viewer",
            "exercise_id": "EX-DEMO",
            "expires_in_hours": 12,
        },
        headers=fac_hdr,
    )
    assert r_lock_u.status_code == 201
    lock_uid = r_lock_u.json()["user_id"]
    lock_pw = r_lock_u.json()["generated_password"]
    # Rotating ANY X-Forwarded-For slot (leading, client slot, or CF-Connecting-IP) CANNOT evade the 15-minute throttle
    for idx in range(5):
        r_bad = iw.post(
            "/api/v1/auth/login",
            json={"email": "lockout.guest@example.test", "password": "wrong-password"},
            headers={
                "X-Forwarded-For": f"198.51.100.{idx + 1}, 203.0.113.{55 + idx}, 172.18.0.1",
                "CF-Connecting-IP": f"203.0.113.{55 + idx}",
            },
        )
        assert r_bad.status_code in {401, 429}
    # 6th attempt even with brand-new X-Forwarded-For client slot and the real password is throttled with 429
    r_locked = iw.post(
        "/api/v1/auth/login",
        json={"email": "lockout.guest@example.test", "password": lock_pw},
        headers={
            "X-Forwarded-For": "198.51.100.99, 203.0.113.200, 172.18.0.1",
            "CF-Connecting-IP": "203.0.113.200",
        },
    )
    assert r_locked.status_code == 429
    assert int(r_locked.headers.get("Retry-After", "0")) > 60

    # Global admin can explicitly unlock the throttled account immediately
    r_unlock = iw.post(f"/api/v1/admin/local-users/{lock_uid}/unlock", headers=fac_hdr)
    assert r_unlock.status_code == 200
    assert r_unlock.json()["cleared_clients"] >= 1
    assert iw.post("/api/v1/auth/login", json={"email": "lockout.guest@example.test", "password": lock_pw}).status_code == 200

    # Global facilitator accounts throttle failed attempts regardless of rotated headers using a short bounded
    # progressive cooldown (<= 30s Retry-After) instead of a 15-minute lockout, and unlock clears immediately.
    for idx in range(5):
        r_fac_bad = iw.post(
            "/api/v1/auth/login",
            json={"email": "facilitator@demo.local", "password": "bad-guess"},
            headers={"X-Forwarded-For": f"198.51.100.{idx + 1}, 203.0.113.{55 + idx}, 172.18.0.1"},
        )
        assert r_fac_bad.status_code in {401, 429}
    r_fac_throttled = iw.post(
        "/api/v1/auth/login",
        json={"email": "facilitator@demo.local", "password": "demo-pass-2028"},
        headers={"X-Forwarded-For": "198.51.100.9, 203.0.113.56, 172.18.0.1"},
    )
    assert r_fac_throttled.status_code == 429
    retry_after = int(r_fac_throttled.headers.get("Retry-After", "0"))
    assert 1 <= retry_after <= 30

    # Activity log records logins, creations, revocations, lockouts, and unlocks
    act = iw.get("/api/v1/admin/activity", headers=fac_hdr).json()
    actions = {entry["action"] for entry in act}
    assert {"user_created", "login_success", "user_revoked", "login_locked", "user_unlocked"} <= actions


def test_demo_open_access_enforces_impactweb_membership_and_revocation_in_twin_planning_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """In DEMO_OPEN_ACCESS=true, Twin verifies real IMPACT Web membership and revocation on planning exercises across sync, review, and cut-line."""
    iw, twin = _make_local_stack(
        tmp_path,
        monkeypatch,
        auth_mode="local",
        demo_open_access=True,
        disable_demo_logins=False,
        name="twin_planning_open.db",
    )
    fac_tok = iw.post("/api/v1/auth/login", json={"email": "facilitator@demo.local", "password": "demo-pass-2028"}).json()["access_token"]
    fac_hdr = {"Authorization": f"Bearer {fac_tok}"}

    # Create a planning-mode exercise where j.planner@demo.local is NOT yet a member
    r_ex = iw.post(
        "/api/v1/exercises",
        json={"id": "EX-PLAN-OPEN", "name": "Planning Isolation Test", "mode": "planning"},
        headers=fac_hdr,
    )
    assert r_ex.status_code == 201, r_ex.text

    # Anonymous DEMO_OPEN_ACCESS visitor MUST get 403 (not member) on auth/me, sync, matching review, and cut-line save!
    assert twin.get("/api/v1/auth/me?exercise_id=EX-PLAN-OPEN").status_code == 403
    assert twin.post("/api/v1/sync?exercise_id=EX-PLAN-OPEN").status_code == 403
    assert (
        twin.post(
            "/api/v1/matching/review/WR-001?exercise_id=EX-PLAN-OPEN",
            json={"action": "accept", "reason": "unauthorized"},
        ).status_code
        == 403
    )
    assert (
        twin.post(
            "/api/v1/cut-line/evaluate",
            json={"exercise_id": "EX-PLAN-OPEN", "budget_usd": 4500000, "save_name": "unauth-opt"},
        ).status_code
        == 403
    )

    # Now add j.planner@demo.local as a planner member to EX-PLAN-OPEN (starts in candidate_list)
    r_add = iw.post(
        "/api/v1/exercises/EX-PLAN-OPEN/memberships",
        json={"email": "j.planner@demo.local", "role": "planner"},
        headers=fac_hdr,
    )
    assert r_add.status_code in {200, 201}, r_add.text

    # Now anonymous DEMO_OPEN_ACCESS visitor IS verified as a real planner member on EX-PLAN-OPEN:
    # auth/me, sync, and cut-line save all succeed (never 401!)
    me = twin.get("/api/v1/auth/me?exercise_id=EX-PLAN-OPEN")
    assert me.status_code == 200, me.text
    assert me.json()["role"] == "planner"
    assert me.json()["is_admin"] is False
    r_sync = twin.post("/api/v1/sync?exercise_id=EX-PLAN-OPEN")
    assert r_sync.status_code == 200, r_sync.text
    r_cut = twin.post(
        "/api/v1/cut-line/evaluate",
        json={"exercise_id": "EX-PLAN-OPEN", "budget_usd": 4500000, "save_name": "open-planner-opt"},
    )
    assert r_cut.status_code == 200, r_cut.text

    # Revoking usr-planner immediately blocks anonymous DEMO_OPEN_ACCESS calls in Twin with 403!
    r_rev = iw.post("/api/v1/admin/local-users/usr-planner/revoke", headers=fac_hdr)
    assert r_rev.status_code == 200, r_rev.text
    assert twin.get("/api/v1/auth/me?exercise_id=EX-PLAN-OPEN").status_code == 403
    assert twin.post("/api/v1/sync?exercise_id=EX-PLAN-OPEN").status_code == 403
    assert (
        twin.post(
            "/api/v1/cut-line/evaluate",
            json={"exercise_id": "EX-PLAN-OPEN", "budget_usd": 4500000, "save_name": "revoked-opt"},
        ).status_code
        == 403
    )


def test_local_profile_files_and_additive_user_migration_exist_without_secrets(tmp_path: Path):
    """compose.local.yml, .env.local.example, and scripts/warmup_ai_cache.py exist, stay secret-free, and legacy user_account migrates cleanly."""
    compose_local = REPO_ROOT / "compose.local.yml"
    caddy_laptop = REPO_ROOT / "deploy" / "caddy" / "Caddyfile.laptop"
    env_example = REPO_ROOT / ".env.local.example"
    warmup_script = REPO_ROOT / "scripts" / "warmup_ai_cache.py"
    win_smoke = REPO_ROOT / "scripts" / "windows_native_smoke.py"
    gitattributes = REPO_ROOT / ".gitattributes"
    win_workflow = REPO_ROOT / ".github" / "workflows" / "laptop-windows-smoke.yml"
    hosting_doc = REPO_ROOT / "docs" / "hosting.md"

    assert compose_local.is_file(), "Missing compose.local.yml"
    assert caddy_laptop.is_file(), "Missing deploy/caddy/Caddyfile.laptop"
    assert env_example.is_file(), "Missing .env.local.example"
    assert warmup_script.is_file(), "Missing scripts/warmup_ai_cache.py"
    assert win_smoke.is_file(), "Missing scripts/windows_native_smoke.py"
    assert gitattributes.is_file(), "Missing .gitattributes for Windows LF safety"
    assert win_workflow.is_file(), "Missing .github/workflows/laptop-windows-smoke.yml"

    ga_txt = gitattributes.read_text(encoding="utf-8")
    assert "eol=lf" in ga_txt
    assert "Caddyfile*" in ga_txt and ".env*" in ga_txt

    wf_txt = win_workflow.read_text(encoding="utf-8")
    assert "windows-latest" in wf_txt
    assert "compose.local.yml" in wf_txt
    import re
    for test_rel in re.findall(r"tests/[A-Za-z0-9_./-]+\.py", wf_txt):
        assert (REPO_ROOT / test_rel).is_file(), f"Workflow references missing test file: {test_rel}"

    cl_txt = compose_local.read_text(encoding="utf-8")
    assert "DEMO_OPEN_ACCESS" in cl_txt
    assert "network_mode: !reset null" in cl_txt
    assert "Caddyfile.laptop" in cl_txt
    assert "127.0.0.1:8000" in cl_txt or "8000:8000" in cl_txt
    assert "127.0.0.1:7474:7474" in cl_txt
    assert "127.0.0.1:7687:7687" in cl_txt

    env_txt = env_example.read_text(encoding="utf-8")
    assert "DEMO_OPEN_ACCESS=true" in env_txt
    assert "sk-or-v1-" not in env_txt

    doc_txt = hosting_doc.read_text(encoding="utf-8")
    assert "compose.local.yml" in doc_txt
    assert "cloudflared" in doc_txt
    assert "devtunnel" in doc_txt
    assert "--read-only" in doc_txt

    # Legacy DB without new user_account columns migrates cleanly via _ensure_additive_columns
    legacy_db = tmp_path / "legacy_users.db"
    conn = sqlite3.connect(legacy_db)
    conn.execute(
        "CREATE TABLE user_account (id TEXT PRIMARY KEY, email TEXT UNIQUE, full_name TEXT, password_hash TEXT, is_superuser INT, is_service_account INT)"
    )
    conn.commit()
    conn.close()
    app = create_impactweb_app(
        database_url=f"sqlite:///{legacy_db}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="local",
        jwt_secret="jwt-legacy-users",
    )
    assert TestClient(app).get("/api/v1/utils/health-check/").status_code == 200
    conn2 = sqlite3.connect(legacy_db)
    cols = {row[1] for row in conn2.execute("PRAGMA table_info(user_account)").fetchall()}
    conn2.close()
    assert {"is_revoked", "expires_at", "failed_login_attempts", "locked_until", "last_login_at"} <= cols
