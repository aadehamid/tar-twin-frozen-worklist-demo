"""Access to public guides and the private operator page are independent."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from secrets import token_urlsafe

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "impactweb" / "backend"))

from impactweb.app import create_app
from impactweb.models import UserAccount, UserActivityLog

OWNER = "facilitator@demo.local"
READER = "visitor@example.test"
API = "/api/v1/operator"
BOOK = "/runbook.html"
PRIVATE_MARKER = "<title>Operator runbook"


@pytest.fixture
def stack(tmp_path, monkeypatch):
    private = token_urlsafe(24)
    signing = token_urlsafe(48)
    edge = token_urlsafe(32)
    monkeypatch.setenv("FACILITATOR_PASSWORD", private)
    monkeypatch.setenv("FACILITATOR_EMAILS", OWNER)
    monkeypatch.setenv("RUNBOOK_OWNER_EMAIL", OWNER)
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    monkeypatch.delenv("DISABLE_DEMO_LOGINS", raising=False)

    def build(mode="local", jwt=signing, edge_key=edge):
        return TestClient(create_app(
            database_url=f"sqlite:///{tmp_path / 'access.db'}", scenario_dir=ROOT / "data" / "scenario",
            auth_mode=mode, jwt_secret=jwt, edge_auth_secret=edge_key,
            twin_sync_token="test-sync", twin_raise_token="test-raise",
        ))
    return build, private, edge


def login(client, email, password):
    response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200
    return {"Authorization": "Bearer " + response.json()["access_token"]}


def issue(client, headers, email=READER):
    response = client.post("/api/v1/admin/local-users", headers=headers, json={
        "email": email, "full_name": "Visitor", "role": "planner", "exercise_id": "EX-DEMO",
        "expires_in_hours": 12,
    })
    assert response.status_code == 201
    return response.json()


def assert_private(response, allowed=False):
    assert response.status_code in ((200,) if allowed else (401, 403, 404))
    assert (PRIVATE_MARKER in response.text) is allowed
    assert "no-store" in response.headers.get("Cache-Control", "")
    assert "private" in response.headers["Cache-Control"]


def test_only_the_private_owner_can_read_by_default(stack):
    build, private, edge = stack
    with build() as client:
        assert client.get("/walkthrough.html").status_code == client.get("/workbook.html").status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 200  # demo still open
        guest = login(client, "j.planner@demo.local", "demo-pass-2028")
        for headers in ({}, guest, {"X-ExeDev-Email": OWNER, "X-Edge-Auth": edge},
                        {"Authorization": "Bearer test-sync"}, {"Authorization": "Bearer test-raise"},
                        {"X-Act-As": "admin_all", "X-Runbook-Access": "true"}):
            assert_private(client.get(BOOK, headers=headers))
            assert client.get(API, headers=headers).status_code in (401, 403)
        owner = login(client, OWNER, private)
        assert_private(client.get(BOOK, headers=owner), True)
        status = client.get("/impactweb" + API, headers=owner)
        assert status.json()["owner"] is True and "no-store" in status.headers["Cache-Control"]
        entry = client.get("/operator")
        assert entry.status_code == 200 and PRIVATE_MARKER not in entry.text
        assert client.post("/api/v1/auth/login", json={"email": OWNER, "password": "demo-pass-2028"}).status_code != 200
        for path in ("/runbook.md", "/docs/runbook.html", "/impactweb/runbook.html", "/twin/runbook.html",
                     "/runbook.html?role=facilitator", "/runbook%2ehtml"):
            assert PRIVATE_MARKER not in client.get(path).text


def test_grants_are_individual_persistent_and_revocable(stack):
    build, private, _ = stack
    with build() as client:
        owner = login(client, OWNER, private)
        account = issue(client, owner)
        reader = login(client, READER, account["generated_password"])
        assert_private(client.get(BOOK, headers=reader))
        target = {"email": READER.upper()}
        grants = API + "/grants"
        for email in ("j.planner@demo.local", OWNER, "missing@example.test"):
            assert client.post(grants, headers=owner, json={"email": email}).status_code in (400, 403, 404, 422)
        assert client.post(grants, headers=reader, json=target).status_code == 403
        assert client.post(grants, headers=owner, json=target).status_code == 200
        assert client.post(grants, headers=owner, json=target).status_code == 200
        assert_private(client.get(BOOK, headers=reader), True)
        assert "readers" not in client.get(API, headers=owner).json()
        listing = client.get(API + "?readers=1", headers=owner).json()
        assert listing["readers"] == [{"id": account["user_id"], "email": READER}]
        info = client.get(API + "?readers=1", headers=reader).json()
        assert info["owner"] is False and "readers" not in info
        assert client.post(grants, headers=reader, json=target).status_code == 403
        delete = f'{grants}/{account["user_id"]}'
        assert client.delete(delete, headers=reader).status_code == 403
    with build() as reopened:
        assert_private(reopened.get(BOOK, headers=reader), True)
        assert reopened.delete(delete, headers=owner).status_code == 200
        assert_private(reopened.get(BOOK, headers=reader))
        assert reopened.get("/api/v1/auth/me", headers=reader).status_code == 200
        with Session(reopened.app.state.engine) as session:
            changes = session.exec(select(UserActivityLog).where(UserActivityLog.action.in_(
                ("runbook_granted", "runbook_revoked")))).all()
            assert len(changes) == 2 and all(entry.email == OWNER and READER in entry.detail for entry in changes)


@pytest.mark.parametrize("state", ["is_revoked", "expires_at", "is_service_account", "locked_until"])
def test_inactive_account_never_keeps_access(stack, state):
    build, private, _ = stack
    with build() as client:
        owner = login(client, OWNER, private)
        account = issue(client, owner)
        reader = login(client, READER, account["generated_password"])
        assert client.post(API + "/grants", headers=owner, json={"email": READER}).status_code == 200
        with Session(client.app.state.engine) as session:
            user = session.get(UserAccount, account["user_id"])
            when = datetime.now(timezone.utc) + timedelta(hours=1 if state == "locked_until" else -1)
            setattr(user, state, True if state.startswith("is_") else when)
            session.add(user)
            session.commit()
        assert_private(client.get(BOOK, headers=reader))


def test_no_implicit_owner_from_admin_or_template_credentials(stack, monkeypatch):
    build, private, _ = stack
    with build(jwt="local-dev-jwt-secret-change-me") as client:
        assert_private(client.get(BOOK, headers=login(client, OWNER, private)))
    monkeypatch.delenv("RUNBOOK_OWNER_EMAIL")
    with build() as client:
        assert_private(client.get(BOOK, headers=login(client, OWNER, private)))
    monkeypatch.setenv("RUNBOOK_OWNER_EMAIL", "j.planner@demo.local")
    with build() as client:
        assert_private(client.get(BOOK, headers=login(client, "j.planner@demo.local", "demo-pass-2028")))
    monkeypatch.setenv("RUNBOOK_OWNER_EMAIL", OWNER)
    monkeypatch.setenv("FACILITATOR_PASSWORD", "change-me-local-admin-password")
    with build() as client:
        assert_private(client.get(BOOK, headers=login(client, OWNER, "change-me-local-admin-password")))


def test_hosted_sign_in_and_cross_origin_requests(stack, monkeypatch):
    build, _, edge = stack
    owner = "operator@example.test"
    monkeypatch.setenv("RUNBOOK_OWNER_EMAIL", owner.upper())
    monkeypatch.setenv("FACILITATOR_EMAILS", f"{owner},{READER}")
    with build("exe") as client:
        headers = {"X-ExeDev-Email": owner, "X-Edge-Auth": edge}
        other = dict(headers, **{"X-ExeDev-Email": READER})
        assert_private(client.get(BOOK, headers=headers), True)
        assert_private(client.get(BOOK, headers=other))
        assert_private(client.get(BOOK, headers={"X-ExeDev-Email": owner}))
        assert_private(client.get(BOOK, headers={**headers, "Origin": "https://another.example.test"}))
        assert_private(client.get(BOOK, headers={**headers, "Sec-Fetch-Site": "cross-site"}))
        path = API + "/grants"
        assert client.post(path, json={"email": READER}, headers={
            **headers, "Origin": "https://another.example.test"
        }).status_code == 403
        assert client.post(path, json={"email": READER}, headers=headers).status_code == 200
        assert_private(client.get(BOOK, headers=other), True)
        assert client.get(API, headers=other).json()["owner"] is False
        assert_private(client.get(BOOK, headers={**headers, "X-Edge-Auth": "unknown"}))
    monkeypatch.setenv("RUNBOOK_OWNER_EMAIL", READER)
    with build("exe") as changed:
        assert_private(changed.get(BOOK, headers=headers))
        assert_private(changed.get(BOOK, headers=other), True)


def test_issued_accounts_cannot_claim_the_private_owner_identity(stack, monkeypatch):
    build, private, _ = stack
    with build() as original:
        admin = login(original, OWNER, private)
        issued = issue(original, admin)
        reader = login(original, READER, issued["generated_password"])
    monkeypatch.setenv("RUNBOOK_OWNER_EMAIL", READER)
    with build() as misconfigured:
        assert_private(misconfigured.get(BOOK, headers=reader))
        assert misconfigured.get(API, headers=reader).status_code == 403
    monkeypatch.setenv("RUNBOOK_OWNER_EMAIL", "pending@example.test")
    with build() as waiting:
        response = waiting.post("/api/v1/admin/local-users", headers=admin, json={
            "email": "Pending@example.test", "full_name": "Test Account", "role": "planner",
            "exercise_id": "EX-DEMO", "expires_in_hours": 24,
        })
        assert response.status_code == 409 and "generated_password" not in response.json()


def test_smoke_guide_contract_includes_public_laptop_and_tunnel():
    workflow = (ROOT / ".github/workflows/laptop-windows-smoke.yml").read_text()
    native = (ROOT / "scripts/windows_native_smoke.py").read_text()
    assert 'runbook.html")[0] == 200' not in workflow
    assert 'check_guest_access("http://127.0.0.1:8000", edge=True' in workflow
    assert "check_guest_access(tunnel_url, edge=True)" in workflow
    assert "check_guest_access(iw_base)" in native
    assert "check_guest_access(tunnel_url)" in native


@pytest.mark.parametrize("edge", [False, True])
def test_sharing_checks_reject_an_exposed_guide_and_missing_login(stack, monkeypatch, edge):
    from scripts import windows_native_smoke as smoke

    with stack[0]() as client:
        responses = {}
        headers = {"X-ExeDev-Email": OWNER, "X-Edge-Auth": "untrusted"} if edge else None

        def record(url, **kwargs):
            if url.endswith("/auth/me"):
                assert kwargs.get("headers") == headers
            response = client.get(url, **kwargs)
            responses[url] = response.status_code, response.text
            return responses[url]

        monkeypatch.setattr(smoke, "request", record)
        origin = "http://testserver"
        smoke.check_guest_access(origin, edge=edge, headers=headers)
        for route, code, body in [
            (BOOK, 200, "welcome"), (BOOK, 401, PRIVATE_MARKER), (BOOK, 404, ""),
            ("/operator", 200, "<title>Operator access</title>" + PRIVATE_MARKER),
            ("/operator", 200, "home"), ("/operator", 404, ""),
            ("/api/v1/auth/mode", 200, '{"auth_mode":"local","demo_open_access":false}'),
            ("/api/v1/auth/mode", 200, '{"auth_mode":"sso","demo_open_access":true}'),
            ("/api/v1/auth/me", 200, '{"email":"j.planner@demo.local","is_admin":true}'),
            ("/api/v1/auth/me", 200, '{"email":"viewer@example.test","is_admin":false}'),
            ("/api/v1/admin/activity", 200, "{}"),
        ]:
            def changed(url, **kwargs):
                return (code, body) if url.endswith(route) else responses[url]

            monkeypatch.setattr(smoke, "request", changed)
            with pytest.raises(AssertionError):
                smoke.check_guest_access(origin, edge=edge)
