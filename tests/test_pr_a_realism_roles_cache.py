"""Validation-first tests for PR A: Admin Acting-As roles, external AI cache, featured walkthrough, and actionable explorer."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
for p in (REPO_ROOT / "apps" / "impactweb" / "backend", REPO_ROOT / "apps" / "twin" / "backend"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def _make_exe_stack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from impactweb.app import create_app as create_iw_app
    from twin.app import create_app as create_twin_app
    from twin.clients import CmmsClient, ImpactWebClient

    monkeypatch.setenv("FACILITATOR_EMAILS", "tar.lead@demo.local")
    db_path = tmp_path / "pr-a.db"
    iw_app = create_iw_app(
        database_url=f"sqlite:///{db_path}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="exe",
        edge_auth_secret="edge-pr-a",
        twin_sync_token="sync-pr-a",
        twin_raise_token="raise-pr-a",
    )
    iw = TestClient(iw_app)
    iw_cli = ImpactWebClient(
        base_url="http://testserver",
        sync_token="sync-pr-a",
        raise_token="raise-pr-a",
        http_client=iw,
    )
    cmms_cli = CmmsClient(base_url="http://testserver", sync_token="sync-pr-a", http_client=iw)
    twin_app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        impactweb_client=iw_cli,
        cmms_client=cmms_cli,
        twin_sync_token="sync-pr-a",
        auth_mode="exe",
        edge_auth_secret="edge-pr-a",
    )
    twin = TestClient(twin_app)
    return iw, twin


def test_admin_act_as_role_end_to_end_and_non_admin_spoofing_blocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """TAR Lead (Admin) can demonstrate every workflow via X-Act-As-Role while non-admins cannot spoof it."""
    iw, twin = _make_exe_stack(tmp_path, monkeypatch)

    admin_base = {"X-Edge-Auth": "edge-pr-a", "X-ExeDev-Email": "tar.lead@demo.local"}
    admin_all = {**admin_base, "X-Act-As-Role": "admin_all"}
    admin_viewer = {**admin_base, "X-Act-As-Role": "viewer"}
    admin_fixed = {**admin_base, "X-Act-As-Role": "source_group", "X-Act-As-Source-Group": "fixed_equipment"}

    viewer_spoof = {
        "X-Edge-Auth": "edge-pr-a",
        "X-ExeDev-Email": "viewer@demo.local",
        "X-Act-As-Role": "admin_all",
    }
    planner_spoof = {
        "X-Edge-Auth": "edge-pr-a",
        "X-ExeDev-Email": "j.planner@demo.local",
        "X-Act-As-Role": "ta_manager",
    }

    # /auth/me reports is_admin=True and effective_role for admin, is_admin=False for non-admin
    r_me_admin = iw.get("/api/v1/auth/me", headers=admin_all)
    assert r_me_admin.status_code == 200
    assert r_me_admin.json()["is_admin"] is True
    assert r_me_admin.json()["act_as_role"] == "admin_all"

    r_me_viewer = iw.get("/api/v1/auth/me", headers=viewer_spoof)
    assert r_me_viewer.status_code == 200
    assert r_me_viewer.json()["is_admin"] is False
    assert r_me_viewer.json()["act_as_role"] is None

    wr_fixed = {
        "exercise_id": "EX-DEMO",
        "event_id": "TAR-5A-2028",
        "title": "Synthetic E-5101B channel gasket check",
        "description": "Synthetic demonstration work request",
        "equipment_text": "E-5101B channel head",
        "category": "Exchanger bundle work",
        "work_type_label": "BundlePull",
        "driver": "inspection",
        "source_group": "fixed_equipment",
        "area": "510-C",
        "ript_score": 18,
        "mandatory": True,
        "estimate_hours_by_craft": {"boilermaker": 40, "pipefitter": 20},
    }
    wr_rot = {**wr_fixed, "source_group": "rotating", "title": "Synthetic P-5101A seal check", "equipment_text": "P-5101A"}

    # Non-admin spoofing X-Act-As-Role is strictly ignored -> 403
    assert iw.post("/api/v1/work-requests", json=wr_fixed, headers=viewer_spoof).status_code == 403
    assert iw.post("/api/v1/freezes", json={"exercise_id": "EX-DEMO", "event_id": "TAR-5A-2028"}, headers=planner_spoof).status_code == 403

    # Admin acting as viewer sees real viewer refusal -> 403
    assert iw.post("/api/v1/work-requests", json=wr_fixed, headers=admin_viewer).status_code == 403

    # Admin acting as fixed_equipment source_group can raise fixed_equipment, refused on rotating
    assert iw.post("/api/v1/work-requests", json=wr_fixed, headers=admin_fixed).status_code == 201
    assert iw.post("/api/v1/work-requests", json=wr_rot, headers=admin_fixed).status_code == 403

    # Admin in admin_all mode can create, decide DRB, freeze, and approve post-freeze CR end-to-end
    r_created = iw.post("/api/v1/work-requests", json=wr_rot, headers=admin_all)
    assert r_created.status_code == 201
    new_id = r_created.json()["id"]

    r_dec = iw.post(
        f"/api/v1/work-requests/{new_id}/decisions?exercise_id=EX-DEMO",
        json={"stage": "drb", "kind": "final", "decision": "accept", "reason": "Admin walkthrough DRB accept"},
        headers=admin_all,
    )
    assert r_dec.status_code == 201

    r_frz = iw.post("/api/v1/freezes", json={"exercise_id": "EX-DEMO", "event_id": "TAR-5A-2028"}, headers=admin_all)
    assert r_frz.status_code == 201

    assert (
        iw.patch(
            "/api/v1/exercises/EX-DEMO/write-through",
            json={"twin_write_through": True},
            headers=admin_all,
        ).status_code
        == 200
    )

    # Sync Twin -> Admin in admin_all mode can review matches and raise delegated Twin change request
    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=true").status_code == 200
    queue = twin.get("/api/v1/matching/review-queue?exercise_id=EX-DEMO").json()
    target_req = next(q["request_id"] for q in queue if q.get("proposal") and q["proposal"].get("tag"))

    # Viewer spoofing admin_all cannot review matches in Twin -> 403
    assert (
        twin.post(
            f"/api/v1/matching/review/{target_req}?exercise_id=EX-DEMO",
            json={"action": "accept", "reason": "Spoof attempt"},
            headers=viewer_spoof,
        ).status_code
        == 403
    )

    # Admin in admin_all mode CAN review matches and raise delegated Twin change request
    assert (
        twin.post(
            f"/api/v1/matching/review/{target_req}?exercise_id=EX-DEMO",
            json={"action": "accept", "reason": "Verified during walkthrough"},
            headers=admin_all,
        ).status_code
        == 200
    )

    r_cr = twin.post(
        "/api/v1/change-requests/raise-from-twin",
        json={
            "exercise_id": "EX-DEMO",
            "change_type": "add",
            "schedule_impact_days": 0,
            "mandatory": True,
            "hours_delta": 80,
            "cost_delta_usd": 18800,
            "title": "Late UT thickness check on C-5101 nozzle N3",
            "equipment_text": "C-5101 nozzle N3",
            "area": "510-G",
            "reason": "Simulated post-freeze integrity finding",
        },
        headers=admin_all,
    )
    assert r_cr.status_code == 201, r_cr.text
    cr_id = r_cr.json()["id"]

    # Admin in admin_all mode can approve the raised change request in IMPACT Web
    r_app = iw.post(
        f"/api/v1/change-requests/{cr_id}/decide?exercise_id=EX-DEMO",
        json={"decision": "approved", "reason": "Approved in walkthrough"},
        headers=admin_all,
    )
    assert r_app.status_code == 200


def test_external_ai_response_cache_deduplicates_calls_and_skips_errors(monkeypatch: pytest.MonkeyPatch):
    """Decision and explanation model calls cache successful responses and never cache transient errors."""
    import twin.matcher as m

    m.clear_ai_cache()
    cfg = m.AiClientConfig(
        api_key="test-key-not-real",
        decider_url="https://ai.example.invalid/decisions",
        decider_model="decision-model",
        reason_model="explanation-model",
        chat_url="https://ai.example.invalid/chat/completions",
    )

    call_count = {"decider": 0, "reason": 0}

    def fake_post(url, headers=None, json=None, timeout=None):
        resp = MagicMock()
        if "decisions" in url:
            call_count["decider"] += 1
            if call_count["decider"] == 1:
                resp.status_code = 429
                return resp
            if call_count["decider"] == 2:
                # Malformed HTTP 200 (missing answers) must NOT poison the cache
                resp.status_code = 200
                resp.json.return_value = {"error": "transient upstream parse issue"}
                return resp
            resp.status_code = 200
            resp.json.return_value = {"model": "decision-model", "answers": {"tag": {"choice": "E-5101B"}}}
            return resp
        call_count["reason"] += 1
        resp.status_code = 200
        resp.json.return_value = {"choices": [{"message": {"content": "E-5101B matches the middle feed-effluent exchanger."}}]}
        return resp

    monkeypatch.setattr(m.httpx, "post", fake_post)

    payload = {"model": cfg.decider_model, "state": "middle feed-effluent exchanger", "questions": {"tag": {"type": "choice"}}}
    # First call hits 429 -> returns None and MUST NOT be cached
    r1, _, _ = m.call_live_decider(cfg, payload)
    assert r1 is None
    assert call_count["decider"] == 1

    # Second call returns malformed HTTP 200 -> returns None and MUST NOT be cached
    r_bad, _, _ = m.call_live_decider(cfg, payload)
    assert r_bad is None
    assert call_count["decider"] == 2

    # Third call succeeds -> cached
    r2, _, _ = m.call_live_decider(cfg, payload)
    assert r2 is not None and r2["answers"]["tag"]["choice"] == "E-5101B"
    assert call_count["decider"] == 3

    # Fourth identical call returns cached result with ZERO additional HTTP call
    r3, _, _ = m.call_live_decider(cfg, payload)
    assert r3 == r2
    assert call_count["decider"] == 3

    # Evicting a rejected verdict removes the cache entry
    m.evict_decider_cache(cfg, payload)
    r4, _, _ = m.call_live_decider(cfg, payload)
    assert r4 == r2
    assert call_count["decider"] == 4

    # Explanation reason caching
    s1 = m.call_live_ai_reason(cfg, request_text="middle exchanger", picked_tag="E-5101B", tag_facts=[("F1", "E-5101B is in 510-C")])
    s2 = m.call_live_ai_reason(cfg, request_text="middle exchanger", picked_tag="E-5101B", tag_facts=[("F1", "E-5101B is in 510-C")])
    assert s1 == s2 and s1 is not None
    assert call_count["reason"] == 1

    stats = m.ai_cache_stats()
    assert stats["entries"] == 2
    assert stats["hits"] >= 2

    # Bounded LRU eviction prevents unbounded memory growth
    monkeypatch.setattr(m, "AI_CACHE_MAX_ENTRIES", 3)
    m.clear_ai_cache()
    for i in range(5):
        m._ai_cache_set(f"k-{i}", {"idx": i}, ttl_seconds=60.0)
    bounded = m.ai_cache_stats()
    assert bounded["entries"] == 3
    assert bounded["evictions"] >= 2
    assert m._ai_cache_get("k-0")[0] is False
    assert m._ai_cache_get("k-4")[0] is True

    # TTL expiry evicts stale entries automatically
    m._ai_cache_set("k-expired", {"stale": True}, ttl_seconds=-1.0)
    assert m._ai_cache_get("k-expired")[0] is False


def test_featured_walkthrough_and_actionable_explorer_recommendations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Featured walkthrough enforces exe auth, does not mutate/sync on GET, and Explorer returns actionable guidance."""
    iw, twin = _make_exe_stack(tmp_path, monkeypatch)
    admin_all = {"X-Edge-Auth": "edge-pr-a", "X-ExeDev-Email": "tar.lead@demo.local", "X-Act-As-Role": "admin_all"}
    admin_viewer = {"X-Edge-Auth": "edge-pr-a", "X-ExeDev-Email": "tar.lead@demo.local", "X-Act-As-Role": "viewer"}

    # Unauthenticated GET to featured-walkthrough is refused in AUTH_MODE=exe
    assert twin.get("/api/v1/matching/featured-walkthrough?exercise_id=EX-DEMO").status_code == 401

    # Before sync, GET featured-walkthrough is strictly read-only and does NOT trigger a side-effect sync
    fw_empty = twin.get("/api/v1/matching/featured-walkthrough?exercise_id=EX-DEMO", headers=admin_all)
    assert fw_empty.status_code == 200
    assert twin.get("/api/v1/scope-items?exercise_id=EX-DEMO").json() == []

    # Planning-mode sync honors X-Act-As-Role: admin acting as viewer gets 403, admin_all & sync token succeed
    r_plan = iw.post(
        "/api/v1/exercises",
        json={"name": "Planning Sync Gate Test", "mode": "planning", "starting_fixture": "partial"},
        headers=admin_all,
    )
    assert r_plan.status_code == 201
    plan_id = r_plan.json()["id"]
    assert twin.post(f"/api/v1/sync?exercise_id={plan_id}", headers=admin_viewer).status_code == 403
    assert twin.post(f"/api/v1/sync?exercise_id={plan_id}", headers=admin_all).status_code == 200
    assert (
        twin.post(f"/api/v1/sync?exercise_id={plan_id}", headers={"Authorization": "Bearer sync-pr-a"}).status_code
        == 200
    )

    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=true").status_code == 200

    # Summary includes ai_cache stats
    summary = twin.get("/api/v1/matching/summary?exercise_id=EX-DEMO").json()
    assert "ai_cache" in summary

    # Featured walkthrough endpoint provides curated deterministic + AI decision model examples
    fw = twin.get("/api/v1/matching/featured-walkthrough?exercise_id=EX-DEMO", headers=admin_all)
    assert fw.status_code == 200, fw.text
    data = fw.json()
    assert data["deterministic"]["request_id"].startswith("WR-5A-")
    assert data["deterministic"]["resolved_tag"]
    assert data["deterministic"]["location"]["sheet"]
    assert data["ai_decider"]["request_id"].startswith("WR-5A-")
    assert data["ai_decider"]["ai_engine"] == "AI decision model"
    assert data["ai_decider"]["proposed_tag"]

    # Explorer duplicate query includes actionable recommendation copy
    exp = twin.post(
        "/api/v1/explore/query",
        json={"exercise_id": "EX-DEMO", "query": "Show all duplicate work requests and overlap hours"},
        headers=admin_all,
    )
    assert exp.status_code == 200
    exp_json = exp.json()
    assert exp_json.get("recommended_action")
    assert "merge" in exp_json["recommended_action"].lower() or "streamline" in exp_json["recommended_action"].lower()


def test_per_exercise_facilitator_cannot_claim_admin_act_as_in_twin(tmp_path: Path):
    """A non-global user with only a persisted exercise facilitator role cannot use X-Act-As-Role in Twin."""
    from impactweb.app import create_app as create_iw_app
    from twin.app import create_app as create_twin_app
    from twin.clients import CmmsClient, ImpactWebClient

    db_path = tmp_path / "pr-a-local.db"
    iw_app = create_iw_app(
        database_url=f"sqlite:///{db_path}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="local",
        jwt_secret="jwt-pr-a",
        twin_sync_token="sync-pr-a",
        twin_raise_token="raise-pr-a",
    )
    iw = TestClient(iw_app)
    iw_cli = ImpactWebClient(
        base_url="http://testserver",
        sync_token="sync-pr-a",
        raise_token="raise-pr-a",
        http_client=iw,
    )
    cmms_cli = CmmsClient(base_url="http://testserver", sync_token="sync-pr-a", http_client=iw)
    twin_app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        impactweb_client=iw_cli,
        cmms_client=cmms_cli,
        twin_sync_token="sync-pr-a",
        auth_mode="local",
        jwt_secret="jwt-pr-a",
    )
    twin = TestClient(twin_app)

    fac_tok = iw.post("/api/v1/auth/login", json={"email": "facilitator@demo.local", "password": "demo-pass-2028"}).json()["access_token"]
    fac_hdr = {"Authorization": f"Bearer {fac_tok}"}
    r_ex = iw.post(
        "/api/v1/exercises",
        json={"name": "Co-Fac Isolation", "mode": "demo", "starting_fixture": "partial"},
        headers=fac_hdr,
    )
    assert r_ex.status_code == 201
    ex_id = r_ex.json()["id"]

    # Grant viewer@demo.local a persisted per-exercise facilitator role (NOT a global admin)
    assert (
        iw.post(
            f"/api/v1/exercises/{ex_id}/memberships",
            json={"email": "viewer@demo.local", "role": "facilitator"},
            headers=fac_hdr,
        ).status_code
        == 201
    )
    cofac_tok = iw.post("/api/v1/auth/login", json={"email": "viewer@demo.local", "password": "demo-pass-2028"}).json()["access_token"]
    cofac_spoof = {"Authorization": f"Bearer {cofac_tok}", "X-Act-As-Role": "admin_all"}

    assert twin.post(f"/api/v1/sync?exercise_id={ex_id}&use_ai=true").status_code == 200
    me = twin.get(f"/api/v1/auth/me?exercise_id={ex_id}", headers=cofac_spoof).json()
    assert me["is_admin"] is False
    assert me["act_as_role"] is None

    queue = twin.get(f"/api/v1/matching/review-queue?exercise_id={ex_id}").json()
    target_req = next(q["request_id"] for q in queue if q.get("proposal") and q["proposal"].get("tag"))
    assert (
        twin.post(
            f"/api/v1/matching/review/{target_req}?exercise_id={ex_id}",
            json={"action": "accept", "reason": "Non-global co-fac spoof"},
            headers=cofac_spoof,
        ).status_code
        == 403
    )


def test_admin_acting_as_viewer_cannot_mutate_facilitator_controls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """When a global admin explicitly acts as viewer, write-through, settings, clock, injects, and memberships return 403."""
    iw, _ = _make_exe_stack(tmp_path, monkeypatch)
    admin_viewer = {"X-Edge-Auth": "edge-pr-a", "X-ExeDev-Email": "tar.lead@demo.local", "X-Act-As-Role": "viewer"}
    admin_all = {"X-Edge-Auth": "edge-pr-a", "X-ExeDev-Email": "tar.lead@demo.local", "X-Act-As-Role": "admin_all"}

    assert iw.patch("/api/v1/exercises/EX-DEMO/write-through", json={"twin_write_through": False}, headers=admin_viewer).status_code == 403
    assert iw.patch("/api/v1/exercises/EX-DEMO/settings", json={"allow_external_ai": False}, headers=admin_viewer).status_code == 403
    assert iw.post("/api/v1/exercises/EX-DEMO/clock", json={"target_step": "fit_to_frame", "reason": "Test"}, headers=admin_viewer).status_code == 403
    assert iw.post("/api/v1/exercises/EX-DEMO/injects", json={"inject_id": "INJ-01"}, headers=admin_viewer).status_code == 403
    assert (
        iw.post(
            "/api/v1/exercises/EX-DEMO/memberships",
            json={"email": "new.planner@demo.local", "role": "planner"},
            headers=admin_viewer,
        ).status_code
        == 403
    )

    # Admin in admin_all mode can still perform those controls cleanly
    assert iw.patch("/api/v1/exercises/EX-DEMO/write-through", json={"twin_write_through": False}, headers=admin_all).status_code == 200
    assert iw.patch("/api/v1/exercises/EX-DEMO/settings", json={"allow_external_ai": True}, headers=admin_all).status_code == 200
