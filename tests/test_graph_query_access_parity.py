"""API tests for live AI access parity across Graph Query and related Twin routes (Issue #112)."""

from __future__ import annotations

import os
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
    for env_key in list(os.environ):
        if env_key.startswith("DECISION_") or env_key.startswith("DECIDER_"):
            monkeypatch.delenv(env_key, raising=False)
    for env_key in ("TWIN_PLANNING_AI_ONLY", "TWIN_WAVE_B_DB", "PPC_OBSERVABLE_API_URL", "REASON_MODEL", "REASON_EFFORT"):
        monkeypatch.delenv(env_key, raising=False)
    monkeypatch.setenv("AUTH_MODE", auth_mode)
    monkeypatch.setenv("FACILITATOR_EMAILS", "facilitator@demo.local")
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


def _login_demo_planner(iw: TestClient) -> dict[str, str]:
    r = iw.post("/api/v1/auth/login", json={"email": "j.planner@demo.local", "password": "demo-pass-2028"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _stub_lab_compare(monkeypatch: pytest.MonkeyPatch, twin: TestClient) -> list[bool]:
    seen: list[bool] = []
    engine = twin.app.state.sync_engine

    def fake_compare(exercise_id: str, *, live_ai: bool = False) -> dict:
        seen.append(live_ai)
        return {"exercise_id": exercise_id, "live_ai": live_ai, "modes": {}}

    monkeypatch.setattr(engine, "matching_lab_compare", fake_compare)
    return seen


def test_matching_lab_compare_live_ai_access_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Open-demo mode: guest and non-admin demo account blocked (403); admin allowed (200)
    iw_open, twin_open = _make_stack(
        tmp_path, monkeypatch, auth_mode="local", demo_open_access=True, name="lab_open.db"
    )
    seen_open = _stub_lab_compare(monkeypatch, twin_open)
    admin_hdr = _login_admin(iw_open)
    planner_hdr = _login_demo_planner(iw_open)

    r_guest = twin_open.get("/api/v1/matching/lab/compare?exercise_id=EX-DEMO&live_ai=true")
    assert r_guest.status_code == 403, r_guest.text
    assert "sign in" in r_guest.json()["detail"].lower()

    r_planner = twin_open.get(
        "/api/v1/matching/lab/compare?exercise_id=EX-DEMO&live_ai=true", headers=planner_hdr
    )
    assert r_planner.status_code == 403, r_planner.text
    assert "sign in" in r_planner.json()["detail"].lower()
    assert seen_open == []

    r_admin = twin_open.get(
        "/api/v1/matching/lab/compare?exercise_id=EX-DEMO&live_ai=true", headers=admin_hdr
    )
    assert r_admin.status_code == 200, r_admin.text
    assert seen_open == [True]

    # Exercise policy disabled returns 403 even for admin
    assert iw_open.patch(
        "/api/v1/exercises/EX-DEMO/settings",
        json={"allow_external_ai": False},
        headers=admin_hdr,
    ).status_code == 200
    r_off = twin_open.get(
        "/api/v1/matching/lab/compare?exercise_id=EX-DEMO&live_ai=true", headers=admin_hdr
    )
    assert r_off.status_code == 403, r_off.text

    # Re-enable exercise policy, then confirm authorized-but-unconfigured returns 503
    assert iw_open.patch(
        "/api/v1/exercises/EX-DEMO/settings",
        json={"allow_external_ai": True},
        headers=admin_hdr,
    ).status_code == 200
    seen_open.clear()
    ai_cfg = twin_open.app.state.sync_engine.ai_config
    saved_decider_url = ai_cfg.decider_url
    saved_decider_model = ai_cfg.decider_model
    saved_chat_url = ai_cfg.chat_url
    saved_reason_model = ai_cfg.reason_model
    saved_api_key = ai_cfg.api_key
    # Chat-only configuration (decision_ready=False, chat_ready=True) -> 503
    ai_cfg.decider_url = ""
    ai_cfg.decider_model = ""
    assert not ai_cfg.decision_ready and ai_cfg.chat_url and ai_cfg.reason_model
    r_chat_only = twin_open.get(
        "/api/v1/matching/lab/compare?exercise_id=EX-DEMO&live_ai=true", headers=admin_hdr
    )
    assert r_chat_only.status_code == 503, r_chat_only.text
    assert seen_open == []
    # Fully unconfigured -> 503
    ai_cfg.api_key = ""
    ai_cfg.chat_url = ""
    ai_cfg.reason_model = ""
    r_unconf = twin_open.get(
        "/api/v1/matching/lab/compare?exercise_id=EX-DEMO&live_ai=true", headers=admin_hdr
    )
    assert r_unconf.status_code == 503, r_unconf.text
    assert seen_open == []
    ai_cfg.decider_url = saved_decider_url
    ai_cfg.decider_model = saved_decider_model
    ai_cfg.chat_url = saved_chat_url
    ai_cfg.reason_model = saved_reason_model
    ai_cfg.api_key = saved_api_key

    # Private exercise: anon 401; non-admin Issued Account allowed (200)
    iw_priv, twin_priv = _make_stack(
        tmp_path,
        monkeypatch,
        auth_mode="local",
        demo_open_access=False,
        disable_demo_logins=True,
        name="lab_priv.db",
    )
    seen_priv = _stub_lab_compare(monkeypatch, twin_priv)
    priv_admin = _login_admin(iw_priv)
    priv_member = _issue_non_admin_member(iw_priv, priv_admin)

    assert twin_priv.get("/api/v1/matching/lab/compare?exercise_id=EX-DEMO&live_ai=true").status_code == 401
    r_priv_ok = twin_priv.get(
        "/api/v1/matching/lab/compare?exercise_id=EX-DEMO&live_ai=true", headers=priv_member
    )
    assert r_priv_ok.status_code == 200, r_priv_ok.text
    assert seen_priv == [True]

    # AUTH_MODE=exe: missing headers 401; valid edge header allowed (200)
    _iw_exe, twin_exe = _make_stack(
        tmp_path, monkeypatch, auth_mode="exe", demo_open_access=False, name="lab_exe.db"
    )
    seen_exe = _stub_lab_compare(monkeypatch, twin_exe)
    assert twin_exe.get("/api/v1/matching/lab/compare?exercise_id=EX-DEMO&live_ai=true").status_code == 401
    exe_hdr = {"X-Edge-Auth": "edge-access-parity-test", "X-ExeDev-Email": "j.planner@demo.local"}
    r_exe_ok = twin_exe.get(
        "/api/v1/matching/lab/compare?exercise_id=EX-DEMO&live_ai=true", headers=exe_hdr
    )
    assert r_exe_ok.status_code == 200, r_exe_ok.text
    assert seen_exe == [True]


def test_sync_chat_only_config_reports_off_and_preserves_recorded_proposals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    iw, twin = _make_stack(tmp_path, monkeypatch, auth_mode="local", demo_open_access=True, name="sync_chat_only.db")
    # Clear decision endpoint so only chat endpoint is configured (decision_ready=False, chat_ready=True).
    ai_cfg = twin.app.state.sync_engine.ai_config
    ai_cfg.decider_url = ""
    ai_cfg.decider_model = ""
    assert not ai_cfg.decision_ready
    admin_hdr = _login_admin(iw)

    for hdr in ({}, admin_hdr):
        r = twin.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=true&live_ai=true", headers=hdr)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["live_access"] == "off"
        assert "access_note" not in body
        assert body["live_decisions_ready"] is False
        queue = twin.get("/api/v1/matching/review-queue?exercise_id=EX-DEMO").json()
        assert queue
        assert any(item.get("proposal") for item in queue)
        assert all((item.get("mapping_trace") or {}).get("ai_error") is None for item in queue)


def test_explore_query_standalone_ppc_url_blocks_non_demo_exercise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for env_key in list(os.environ):
        if env_key.startswith("DECISION_") or env_key.startswith("DECIDER_"):
            monkeypatch.delenv(env_key, raising=False)
    for env_key in ("TWIN_PLANNING_AI_ONLY", "TWIN_WAVE_B_DB"):
        monkeypatch.delenv(env_key, raising=False)
    monkeypatch.setenv("FACILITATOR_EMAILS", "facilitator@demo.local")
    monkeypatch.setenv("PPC_OBSERVABLE_API_URL", "https://ppc.example.invalid")
    monkeypatch.setenv("JWT_SECRET", "jwt-wave-b-explore")
    monkeypatch.setenv("EDGE_AUTH_SECRET", "edge-wave-b-explore")
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    monkeypatch.setenv("DECIDER_API_KEY", "test-key-not-real")
    monkeypatch.setenv("DECIDER_URL", "https://ai.example.invalid/decisions")
    monkeypatch.setenv("DECIDER_MODEL", "decision-model")

    from impactweb.auth import issue_jwt

    for auth_mode in ("local", "exe"):
        monkeypatch.setenv("AUTH_MODE", auth_mode)
        twin = TestClient(
            create_twin_app(
                scenario_dir=REPO_ROOT / "data" / "scenario",
                shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
                auth_mode=auth_mode,
                jwt_secret="jwt-wave-b-explore",
                edge_auth_secret="edge-wave-b-explore",
            )
        )
        hdrs = (
            {"Authorization": f"Bearer {issue_jwt('usr-planner', 'j.planner@demo.local', 'jwt-wave-b-explore')}"}
            if auth_mode == "local"
            else {"X-Edge-Auth": "edge-wave-b-explore", "X-ExeDev-Email": "j.planner@demo.local"}
        )
        r = twin.post(
            "/api/v1/explore/query",
            json={"exercise_id": "EX-OTHER", "query": "Show all duplicates", "allow_external_ai": True},
            headers=hdrs,
        )
        assert r.status_code == 403, f"mode={auth_mode}: {r.status_code} {r.text}"


def test_adhoc_cypher_sign_in_preserves_safety_and_domain_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _iw, twin = _make_stack(tmp_path, monkeypatch, auth_mode="local", demo_open_access=True, name="safety_refusal.db")
    calls = _stub_external_models(monkeypatch)

    r_write = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={
            "exercise_id": "EX-DEMO",
            "question": "Delete all equipment nodes",
            "allow_external_ai": True,
            "allow_local_fallback": True,
        },
    )
    assert r_write.status_code == 200, r_write.text
    d_write = r_write.json()
    assert d_write["cypher"] is None
    assert d_write["live_access"] == "sign_in"
    assert d_write["ai_required"] is False
    assert "read-only" in (d_write["rejected_reason"] or "").lower()
    assert "sign in" not in (d_write["rejected_reason"] or "").lower()

    r_write_no_fb = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={
            "exercise_id": "EX-DEMO",
            "question": "Delete all equipment nodes",
            "allow_external_ai": True,
            "allow_local_fallback": False,
        },
    )
    assert r_write_no_fb.status_code == 200, r_write_no_fb.text
    d_write_no_fb = r_write_no_fb.json()
    assert d_write_no_fb["cypher"] is None
    assert d_write_no_fb["live_access"] == "sign_in"
    assert d_write_no_fb["ai_required"] is False
    assert "read-only" in (d_write_no_fb["rejected_reason"] or "").lower()
    assert "sign in" not in (d_write_no_fb["rejected_reason"] or "").lower()

    r_dual_mand = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={
            "exercise_id": "EX-DEMO",
            "question": "Show discretionary work requests without the mandatory flag in ENV-510-02",
            "allow_external_ai": True,
            "allow_local_fallback": True,
        },
    )
    assert r_dual_mand.status_code == 200, r_dual_mand.text
    d_dual_mand = r_dual_mand.json()
    assert d_dual_mand["cypher"] is None
    assert d_dual_mand["live_access"] == "sign_in"
    assert d_dual_mand["ai_required"] is True
    assert d_dual_mand["rejected_reason"] and "sign in" in d_dual_mand["rejected_reason"].lower()

    r_dom = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={
            "exercise_id": "EX-DEMO",
            "question": "Show control valves on ENV-510-02",
            "allow_external_ai": True,
            "allow_local_fallback": True,
        },
    )
    assert r_dom.status_code == 200, r_dom.text
    d_dom = r_dom.json()
    assert d_dom["cypher"] is None
    assert d_dom["live_access"] == "sign_in"
    assert d_dom["ai_required"] is False
    assert "block valves" in (d_dom["rejected_reason"] or "").lower()
    assert calls["chat"] == [] and calls["decider"] == []


def test_explore_query_access_note_only_when_routing_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _iw, twin = _make_stack(tmp_path, monkeypatch, auth_mode="local", demo_open_access=True, name="explore_note.db")
    calls = _stub_external_models(monkeypatch)

    r_det = twin.post(
        "/api/v1/explore/query",
        json={
            "exercise_id": "EX-DEMO",
            "query": "Show all duplicate work requests",
            "allow_external_ai": True,
        },
    )
    assert r_det.status_code == 200, r_det.text
    d_det = r_det.json()
    assert d_det["live_access"] == "sign_in"
    assert "access_note" not in d_det

    r_fb = twin.post(
        "/api/v1/explore/query",
        json={
            "exercise_id": "EX-DEMO",
            "query": "Tell me something unusual about Unit 5A",
            "allow_external_ai": True,
        },
    )
    assert r_fb.status_code == 200, r_fb.text
    d_fb = r_fb.json()
    assert d_fb["live_access"] == "sign_in"
    assert d_fb.get("access_note") and "sign in" in d_fb["access_note"].lower()
    assert calls["decider"] == []


def test_warmup_ai_cache_sign_in_exits_nonzero_and_off_exits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts import warmup_ai_cache as warmup

    def fake_sign_in(url, **kwargs):
        if "/graph/explain" in url:
            return 200, {"live_access": "sign_in"}
        return 200, {}

    monkeypatch.setattr(warmup, "_req", fake_sign_in)
    monkeypatch.setattr(sys, "argv", ["warmup_ai_cache.py"])
    assert warmup.main() == 1
    out_sign_in = capsys.readouterr().out
    assert "skipped" in out_sign_in.lower()
    assert "sign_in" in out_sign_in

    def fake_off(url, **kwargs):
        if "/graph/explain" in url:
            return 200, {"live_access": "off"}
        return 200, {}

    monkeypatch.setattr(warmup, "_req", fake_off)
    monkeypatch.setattr(sys, "argv", ["warmup_ai_cache.py"])
    assert warmup.main() == 0
    out_off = capsys.readouterr().out
    assert "live_access=off" in out_off
    assert "offline mode" in out_off.lower()
    assert "warning:" not in out_off.lower()
