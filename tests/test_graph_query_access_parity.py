"""API tests for live AI access parity across Graph Query and related Twin routes (Issue #112)."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
for backend in (REPO_ROOT / "apps" / "impactweb" / "backend", REPO_ROOT / "apps" / "twin" / "backend"):
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))

from impactweb.app import create_app as create_impactweb_app  # noqa: E402
from twin.app import create_app as create_twin_app  # noqa: E402
from twin.clients import CmmsClient, ImpactWebClient  # noqa: E402
import twin.explorer as explorer_mod  # noqa: E402
import twin.matcher as matcher_mod  # noqa: E402
import twin.side_questions as sq_mod  # noqa: E402


def _make_stack(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    auth_mode: str = "local",
    demo_open_access: bool = True,
    disable_demo_logins: bool = False,
    name: str = "access_parity.db",
) -> tuple[TestClient, TestClient]:
    monkeypatch.setenv("AUTH_MODE", auth_mode)
    monkeypatch.setenv("JWT_SECRET", "jwt-access-parity-test")
    monkeypatch.setenv("EDGE_AUTH_SECRET", "edge-access-parity-test")
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true" if demo_open_access else "false")
    monkeypatch.setenv("DISABLE_DEMO_LOGINS", "true" if disable_demo_logins else "false")
    monkeypatch.setenv("FACILITATOR_PASSWORD", "admin-pass-parity")
    monkeypatch.setenv("DECIDER_API_KEY", "test-key-not-real")
    monkeypatch.setenv("DECIDER_CHAT_URL", "https://ai.example.invalid/chat/completions")
    monkeypatch.setenv("REASON_MODEL", "explanation-model")
    monkeypatch.setenv("DECIDER_URL", "https://ai.example.invalid/decisions")
    monkeypatch.setenv("DECIDER_MODEL", "decision-model")
    matcher_mod.clear_ai_cache()

    db_path = tmp_path / name
    iw_app = create_impactweb_app(
        database_url=f"sqlite:///{db_path}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        twin_sync_token="sync-parity",
        twin_raise_token="raise-parity",
        auth_mode=auth_mode,
        jwt_secret="jwt-access-parity-test",
        edge_auth_secret="edge-access-parity-test",
    )
    iw = TestClient(iw_app)
    iw_cli = ImpactWebClient(
        base_url="http://testserver",
        sync_token="sync-parity",
        raise_token="raise-parity",
        http_client=iw,
    )
    cmms_cli = CmmsClient(base_url="http://testserver", sync_token="sync-parity", http_client=iw)
    twin_app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        impactweb_client=iw_cli,
        cmms_client=cmms_cli,
        twin_sync_token="sync-parity",
        auth_mode=auth_mode,
        jwt_secret="jwt-access-parity-test",
        edge_auth_secret="edge-access-parity-test",
    )
    twin = TestClient(twin_app)
    sync_hdr = {"Authorization": "Bearer sync-parity"}
    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=true", headers=sync_hdr).status_code == 200
    # Mark side-questions artifact compatible with stubbed decider response.
    twin_app.state.side_questions_engine._artifact["provenance"]["served_model_sha256"] = (
        twin_app.state.sync_engine.ai_config.model_fingerprint
    )
    return iw, twin


def _login_admin(iw: TestClient) -> dict[str, str]:
    r = iw.post("/api/v1/auth/login", json={"email": "facilitator@demo.local", "password": "admin-pass-parity"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _issue_non_admin_member(iw: TestClient, admin_hdr: dict[str, str], email: str = "issued.member@pearland.test") -> dict[str, str]:
    created = iw.post(
        "/api/v1/admin/local-users",
        json={
            "email": email,
            "full_name": "P. Issued",
            "role": "planner",
            "exercise_id": "EX-DEMO",
        },
        headers=admin_hdr,
    )
    assert created.status_code == 201, created.text
    pw = created.json()["generated_password"]
    login = iw.post("/api/v1/auth/login", json={"email": email, "password": pw})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _stub_external_models(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    calls: dict[str, list[str]] = {"chat": [], "decider": []}

    def fake_post(url, headers=None, json=None, timeout=None):
        calls["chat"].append(str(url))
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": "MATCH (e:Equipment) RETURN e.tag AS tag LIMIT 5",
                    }
                }
            ]
        }
        return resp

    def fake_decider(cfg, payload):
        calls["decider"].append(str(payload.get("model", "")))
        qids = list((payload.get("questions") or {}).keys())
        answers = {}
        for qid in qids:
            if qid == "intent":
                answers[qid] = {"type": "choice", "choice": "duplicates", "probabilities": {"duplicates": 0.9}}
            else:
                answers[qid] = {"type": "choice", "choice": "yes", "probabilities": {"yes": 0.9, "no": 0.1}}
        return {"answers": answers}, "mock-decider", 12.0

    monkeypatch.setattr(matcher_mod.httpx, "post", fake_post)
    monkeypatch.setattr(matcher_mod, "call_live_decider", fake_decider)
    monkeypatch.setattr(explorer_mod, "call_live_decider", fake_decider)
    monkeypatch.setattr(sq_mod, "call_live_decider", fake_decider)
    return calls


def test_open_demo_guest_blocked_from_live_ai_across_all_routes_and_gets_local_behavior(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    iw, twin = _make_stack(tmp_path, monkeypatch, auth_mode="local", demo_open_access=True, name="open_guest.db")
    calls = _stub_external_models(monkeypatch)
    admin_hdr = _login_admin(iw)

    # 1. Graph Query with local pattern succeeds locally with sign-in note and 0 model calls
    r_local = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={
            "exercise_id": "EX-DEMO",
            "question": "Show all boundary valves on ENV-510-02",
            "allow_external_ai": True,
            "allow_local_fallback": True,
        },
    )
    assert r_local.status_code == 200, r_local.text
    d_local = r_local.json()
    assert d_local["validated"] is True
    assert d_local["source"] == "local_deterministic"
    assert d_local["live_access"] == "sign_in"
    assert d_local["fallback_note"] and "sign in" in d_local["fallback_note"].lower()
    assert calls["chat"] == [] and calls["decider"] == []

    # 2. Graph Query without local fallback reports sign-in required and 0 model calls
    r_no_fb = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={
            "exercise_id": "EX-DEMO",
            "question": "Which equipment shares a crane lift and highest labor hours?",
            "allow_external_ai": True,
            "allow_local_fallback": False,
        },
    )
    assert r_no_fb.status_code == 200, r_no_fb.text
    d_no_fb = r_no_fb.json()
    assert d_no_fb["cypher"] is None
    assert d_no_fb["ai_required"] is True
    assert d_no_fb["live_access"] == "sign_in"
    assert d_no_fb["rejected_reason"] and "sign in" in d_no_fb["rejected_reason"].lower()
    assert calls["chat"] == [] and calls["decider"] == []

    # 3. explore/query stays available deterministically without calling decider
    r_exp = twin.post(
        "/api/v1/explore/query",
        json={
            "exercise_id": "EX-DEMO",
            "query": "Tell me something unusual about Unit 5A",
            "allow_external_ai": True,
        },
    )
    assert r_exp.status_code == 200, r_exp.text
    d_exp = r_exp.json()
    assert d_exp["routed_by"] == "code"
    assert d_exp["live_access"] == "sign_in"
    assert d_exp.get("access_note") and "sign in" in d_exp["access_note"].lower()
    assert calls["decider"] == []

    # 4. graph/explain returns deterministic summary without calling chat model
    r_gexp = twin.post(
        "/api/v1/graph/explain",
        json={
            "exercise_id": "EX-DEMO",
            "mode": "equipment_neighborhood",
            "target_id": "E-5101B",
            "origin_view": "plot",
            "node_count": 5,
            "edge_count": 6,
            "use_ai": True,
        },
    )
    assert r_gexp.status_code == 200, r_gexp.text
    d_gexp = r_gexp.json()
    assert d_gexp["deterministic_summary"]
    assert d_gexp["ai_narrative"] is None
    assert d_gexp["live_access"] == "sign_in"
    assert d_gexp.get("access_note") and "sign in" in d_gexp["access_note"].lower()
    assert calls["chat"] == []

    # 5. side-questions/evaluate returns offline preview without calling decider
    r_sq = twin.post(
        "/api/v1/matching/side-questions/evaluate",
        json={
            "exercise_id": "EX-DEMO",
            "task_id": "duplicate_pair",
            "state": "Request A (Fixed Equipment, E-5101B): Pull bundle.\nRequest B (Inspection, E-5101B): Clean tubes.",
            "use_live_ai": True,
        },
    )
    assert r_sq.status_code == 200, r_sq.text
    d_sq = r_sq.json()
    assert d_sq["source"] == "offline_heuristic_preview"
    assert d_sq["live_access"] == "sign_in"
    assert d_sq.get("access_note") and "sign in" in d_sq["access_note"].lower()
    assert calls["decider"] == []

    # 6. sync with live_ai=true runs deterministic sync for guest without calling decider
    r_sync = twin.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=true&live_ai=true")
    assert r_sync.status_code == 200, r_sync.text
    d_sync = r_sync.json()
    assert d_sync["live_access"] == "sign_in"
    assert d_sync.get("access_note") and "sign in" in d_sync["access_note"].lower()
    assert calls["decider"] == []

    # 7. Admin in open-demo mode CAN trigger live Graph Query
    r_admin = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={
            "exercise_id": "EX-DEMO",
            "question": "List equipment tags in Unit 5A",
            "allow_external_ai": True,
            "allow_local_fallback": True,
        },
        headers=admin_hdr,
    )
    assert r_admin.status_code == 200, r_admin.text
    d_admin = r_admin.json()
    assert d_admin["validated"] is True
    assert d_admin["source"] == "external_ai"
    assert d_admin["live_access"] == "available"
    assert len(calls["chat"]) == 1


def test_private_exercise_issued_account_uses_live_graph_query_without_admin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    iw, twin = _make_stack(
        tmp_path,
        monkeypatch,
        auth_mode="local",
        demo_open_access=False,
        disable_demo_logins=True,
        name="private_issued.db",
    )
    calls = _stub_external_models(monkeypatch)
    admin_hdr = _login_admin(iw)
    member_hdr = _issue_non_admin_member(iw, admin_hdr)

    # Unauthenticated caller in private mode gets 401 when asking for live AI
    r_anon = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={
            "exercise_id": "EX-DEMO",
            "question": "List equipment tags in Unit 5A",
            "allow_external_ai": True,
            "allow_local_fallback": True,
        },
    )
    assert r_anon.status_code == 401
    assert calls["chat"] == []

    # Signed-in non-admin Issued Account CAN run live Graph Query
    r_mem = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={
            "exercise_id": "EX-DEMO",
            "question": "List equipment tags in Unit 5A",
            "allow_external_ai": True,
            "allow_local_fallback": True,
        },
        headers=member_hdr,
    )
    assert r_mem.status_code == 200, r_mem.text
    d_mem = r_mem.json()
    assert d_mem["validated"] is True
    assert d_mem["source"] == "external_ai"
    assert d_mem["live_access"] == "available"
    assert len(calls["chat"]) == 1


def test_auth_mode_exe_enforces_edge_auth_and_allows_signed_in_member_live_ai(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    iw, twin = _make_stack(
        tmp_path,
        monkeypatch,
        auth_mode="exe",
        demo_open_access=False,
        name="exe_parity.db",
    )
    calls = _stub_external_models(monkeypatch)

    # Missing edge headers -> 401 on every endpoint (including sync with live_ai=true)
    assert twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={"exercise_id": "EX-DEMO", "question": "List equipment", "allow_external_ai": True},
    ).status_code == 401
    assert twin.post(
        "/api/v1/explore/query",
        json={"exercise_id": "EX-DEMO", "query": "Show duplicates", "allow_external_ai": True},
    ).status_code == 401
    assert twin.post(
        "/api/v1/graph/explain",
        json={"exercise_id": "EX-DEMO", "target_id": "E-5101B", "use_ai": True},
    ).status_code == 401
    assert twin.post(
        "/api/v1/matching/side-questions/evaluate",
        json={
            "exercise_id": "EX-DEMO",
            "task_id": "duplicate_pair",
            "state": "Request A (E-5101B): Pull bundle.",
            "use_live_ai": True,
        },
    ).status_code == 401
    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=true&live_ai=true").status_code == 401
    assert calls["chat"] == [] and calls["decider"] == []

    # Valid non-admin edge header allows live Graph Query in private exe mode
    exe_hdr = {
        "X-Edge-Auth": "edge-access-parity-test",
        "X-ExeDev-Email": "j.planner@demo.local",
    }
    r_exe = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={
            "exercise_id": "EX-DEMO",
            "question": "List equipment tags in Unit 5A",
            "allow_external_ai": True,
            "allow_local_fallback": True,
        },
        headers=exe_hdr,
    )
    assert r_exe.status_code == 200, r_exe.text
    d_exe = r_exe.json()
    assert d_exe["validated"] is True
    assert d_exe["source"] == "external_ai"
    assert d_exe["live_access"] == "available"
    assert len(calls["chat"]) == 1


def test_exercise_policy_off_reports_off_with_zero_model_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    iw, twin = _make_stack(tmp_path, monkeypatch, auth_mode="local", demo_open_access=True, name="policy_off.db")
    calls = _stub_external_models(monkeypatch)
    admin_hdr = _login_admin(iw)
    assert iw.patch(
        "/api/v1/exercises/EX-DEMO/settings",
        json={"allow_external_ai": False},
        headers=admin_hdr,
    ).status_code == 200

    r = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={
            "exercise_id": "EX-DEMO",
            "question": "List equipment tags in Unit 5A",
            "allow_external_ai": True,
            "allow_local_fallback": False,
        },
        headers=admin_hdr,
    )
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["cypher"] is None
    assert d["live_access"] == "off"
    assert calls["chat"] == [] and calls["decider"] == []
