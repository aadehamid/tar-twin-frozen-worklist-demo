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
    trusted_proxy_hops: int = 0,
    trusted_proxy_cidrs: str = "",
    name: str = "pr_d.db",
) -> tuple[TestClient, TestClient]:
    monkeypatch.setenv("AUTH_MODE", auth_mode)
    monkeypatch.setenv("JWT_SECRET", "jwt-pr-d-test")
    monkeypatch.setenv("EDGE_AUTH_SECRET", "edge-pr-d-test")
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true" if demo_open_access else "false")
    monkeypatch.setenv("DISABLE_DEMO_LOGINS", "true" if disable_demo_logins else "false")
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", str(trusted_proxy_hops))
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", trusted_proxy_cidrs)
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
    # With default TRUSTED_PROXY_HOPS=0, rotating forged X-Forwarded-For headers CANNOT evade the 5-attempt throttle
    for idx in range(5):
        r_bad = iw.post(
            "/api/v1/auth/login",
            json={"email": "lockout.guest@example.test", "password": "wrong-password"},
            headers={"X-Forwarded-For": f"198.51.100.{idx + 1}, 172.18.0.1"},
        )
        assert r_bad.status_code in {401, 429}
    # 6th attempt even with a new forged X-Forwarded-For and the correct password is throttled with 429
    r_locked = iw.post(
        "/api/v1/auth/login",
        json={"email": "lockout.guest@example.test", "password": lock_pw},
        headers={"X-Forwarded-For": "198.51.100.99, 172.18.0.1"},
    )
    assert r_locked.status_code == 429

    # Global admin can explicitly unlock the throttled client immediately
    r_unlock = iw.post(f"/api/v1/admin/local-users/{lock_uid}/unlock", headers=fac_hdr)
    assert r_unlock.status_code == 200
    assert r_unlock.json()["cleared_clients"] >= 1
    assert iw.post("/api/v1/auth/login", json={"email": "lockout.guest@example.test", "password": lock_pw}).status_code == 200

    # Activity log records logins, creations, revocations, lockouts, and unlocks
    act = iw.get("/api/v1/admin/activity", headers=fac_hdr).json()
    actions = {entry["action"] for entry in act}
    assert {"user_created", "login_success", "user_revoked", "login_locked", "user_unlocked"} <= actions


def test_trusted_proxy_hops_blocks_forged_xff_and_isolates_remote_attackers_from_facilitator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Strict TRUSTED_PROXY_CIDRS + TRUSTED_PROXY_HOPS ignores untrusted peers and forged leading XFF hops while isolating remote attackers."""
    # Case 0: Untrusted peer (even with TRUSTED_PROXY_HOPS=2) when peer is NOT in TRUSTED_PROXY_CIDRS MUST ignore XFF completely
    iw0, _ = _make_local_stack(
        tmp_path,
        monkeypatch,
        auth_mode="local",
        demo_open_access=False,
        disable_demo_logins=False,
        trusted_proxy_hops=2,
        trusted_proxy_cidrs="172.18.0.1/32",  # does NOT allowlist TestClient peer ("testclient") or 192.168.1.50
        name="untrusted_peer.db",
    )
    for idx in range(5):
        r_bad = iw0.post(
            "/api/v1/auth/login",
            json={"email": "j.planner@demo.local", "password": "wrong-password"},
            headers={"X-Forwarded-For": f"203.0.113.{idx + 10}, 172.18.0.1"},
        )
        assert r_bad.status_code in {401, 429}
    assert (
        iw0.post(
            "/api/v1/auth/login",
            json={"email": "j.planner@demo.local", "password": "demo-pass-2028"},
            headers={"X-Forwarded-For": "203.0.113.99, 172.18.0.1"},
        ).status_code
        == 429
    )

    # Case 1: Explicitly allowlisted proxy with TRUSTED_PROXY_HOPS=1 MUST NOT fall back to forged leading public IPs
    iw1, _ = _make_local_stack(
        tmp_path,
        monkeypatch,
        auth_mode="local",
        demo_open_access=False,
        disable_demo_logins=False,
        trusted_proxy_hops=1,
        trusted_proxy_cidrs="testclient,172.18.0.1/32",
        name="hops1.db",
    )
    for idx in range(5):
        r_bad = iw1.post(
            "/api/v1/auth/login",
            json={"email": "j.planner@demo.local", "password": "wrong-password"},
            headers={"X-Forwarded-For": f"198.51.100.{idx + 10}, 172.18.0.1"},
        )
        assert r_bad.status_code in {401, 429}
    assert (
        iw1.post(
            "/api/v1/auth/login",
            json={"email": "j.planner@demo.local", "password": "demo-pass-2028"},
            headers={"X-Forwarded-For": "198.51.100.77, 172.18.0.1"},
        ).status_code
        == 429
    )

    # Case 2: Explicitly allowlisted 2-hop proxy chain (Tunnel appending client IP -> local Caddy appending 172.18.0.1)
    iw2, _ = _make_local_stack(
        tmp_path,
        monkeypatch,
        auth_mode="local",
        demo_open_access=False,
        disable_demo_logins=True,
        trusted_proxy_hops=2,
        trusted_proxy_cidrs="testclient,172.18.0.1/32",
        name="hops2.db",
    )
    for idx in range(5):
        r_att = iw2.post(
            "/api/v1/auth/login",
            json={"email": "facilitator@demo.local", "password": "bad-guess"},
            headers={"X-Forwarded-For": f"198.51.100.{idx + 1}, 203.0.113.55, 172.18.0.1"},
        )
        assert r_att.status_code in {401, 429}
    # Even with a brand-new forged leading IP, 203.0.113.55 remains throttled (429)
    assert (
        iw2.post(
            "/api/v1/auth/login",
            json={"email": "facilitator@demo.local", "password": "demo-pass-2028"},
            headers={"X-Forwarded-For": "198.51.100.250, 203.0.113.55, 172.18.0.1"},
        ).status_code
        == 429
    )
    # Local laptop presenter (direct or via local Caddy only) is unaffected and signs in cleanly (200)
    assert (
        iw2.post(
            "/api/v1/auth/login",
            json={"email": "facilitator@demo.local", "password": "demo-pass-2028"},
            headers={"X-Forwarded-For": "172.18.0.1"},
        ).status_code
        == 200
    )
    assert iw2.post("/api/v1/auth/login", json={"email": "facilitator@demo.local", "password": "demo-pass-2028"}).status_code == 200

    # Underspecified chain (<2 hops) or untrusted trailing hop under TRUSTED_PROXY_HOPS=2 MUST fall back to direct peer
    # so rotating forged XFF values cannot evade throttling.
    iw2_short, _ = _make_local_stack(
        tmp_path,
        monkeypatch,
        auth_mode="local",
        demo_open_access=False,
        disable_demo_logins=False,
        trusted_proxy_hops=2,
        trusted_proxy_cidrs="testclient,172.18.0.1/32",
        name="hops2_short.db",
    )
    for idx in range(5):
        hdr = (
            {"X-Forwarded-For": f"203.0.113.{idx + 1}"}
            if idx < 3
            else {"X-Forwarded-For": f"198.51.100.{idx + 1}, 203.0.113.{idx + 20}"}
        )
        r_bad = iw2_short.post(
            "/api/v1/auth/login",
            json={"email": "j.planner@demo.local", "password": "wrong-password"},
            headers=hdr,
        )
        assert r_bad.status_code in {401, 429}
    assert (
        iw2_short.post(
            "/api/v1/auth/login",
            json={"email": "j.planner@demo.local", "password": "demo-pass-2028"},
            headers={"X-Forwarded-For": "203.0.113.222"},
        ).status_code
        == 429
    )


def test_local_profile_files_and_additive_user_migration_exist_without_secrets(tmp_path: Path):
    """compose.local.yml, .env.local.example, and scripts/warmup_ai_cache.py exist, stay secret-free, and legacy user_account migrates cleanly."""
    compose_local = REPO_ROOT / "compose.local.yml"
    caddy_laptop = REPO_ROOT / "deploy" / "caddy" / "Caddyfile.laptop"
    env_example = REPO_ROOT / ".env.local.example"
    warmup_script = REPO_ROOT / "scripts" / "warmup_ai_cache.py"
    hosting_doc = REPO_ROOT / "docs" / "hosting.md"

    assert compose_local.is_file(), "Missing compose.local.yml"
    assert caddy_laptop.is_file(), "Missing deploy/caddy/Caddyfile.laptop"
    assert env_example.is_file(), "Missing .env.local.example"
    assert warmup_script.is_file(), "Missing scripts/warmup_ai_cache.py"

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
