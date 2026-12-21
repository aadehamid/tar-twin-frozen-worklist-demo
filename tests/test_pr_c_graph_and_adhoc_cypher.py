"""Validation-first tests for PR C: Neo4j NVL graph narrative, read-only Cypher validator, and ad-hoc Explorer."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "apps" / "impactweb" / "backend"))
sys.path.insert(0, str(REPO_ROOT / "apps" / "twin" / "backend"))

from impactweb.app import create_app as create_impactweb_app  # noqa: E402
from twin.app import create_app as create_twin_app  # noqa: E402
from twin.clients import CmmsClient, ImpactWebClient  # noqa: E402


def _make_stack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, dict[str, str]]:
    from impactweb.auth import issue_jwt

    monkeypatch.delenv("TWIN_PLANNING_AI_ONLY", raising=False)
    monkeypatch.setenv("AUTH_MODE", "local")
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "false")
    monkeypatch.setenv("JWT_SECRET", "jwt-pr-c-test")
    db_path = tmp_path / "impactweb_pr_c.db"
    iw_app = create_impactweb_app(
        database_url=f"sqlite:///{db_path}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        twin_sync_token="sync-pr-c",
        twin_raise_token="raise-pr-c",
        auth_mode="local",
        jwt_secret="jwt-pr-c-test",
    )
    iw = TestClient(iw_app)
    iw_cli = ImpactWebClient(
        base_url="http://testserver",
        sync_token="sync-pr-c",
        raise_token="raise-pr-c",
        http_client=iw,
    )
    cmms_cli = CmmsClient(base_url="http://testserver", sync_token="sync-pr-c", http_client=iw)
    twin_app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        impactweb_client=iw_cli,
        cmms_client=cmms_cli,
        twin_sync_token="sync-pr-c",
        auth_mode="local",
        jwt_secret="jwt-pr-c-test",
    )
    twin = TestClient(twin_app)
    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=true").status_code == 200
    auth_hdr = {"Authorization": f"Bearer {issue_jwt('usr-planner', 'j.planner@demo.local', 'jwt-pr-c-test')}"}
    return twin, auth_hdr


def test_validate_readonly_cypher_blocks_writes_and_normalizes_limits():
    """Read-only Cypher validator allows safe MATCH..RETURN, caps LIMIT, and refuses all write/admin/injection clauses."""
    from twin.explorer import validate_readonly_cypher

    # Safe query gets automatic LIMIT 50
    q1 = validate_readonly_cypher("MATCH (e:Equipment) WHERE e.area = '510-C' RETURN e.tag, e.description")
    assert "LIMIT 50" in q1
    assert q1.startswith("MATCH ")

    # Excessive LIMIT gets capped to 100 (both trailing and mid-query WITH ... LIMIT)
    q2 = validate_readonly_cypher("MATCH (s:ScopeItem)-[:RESOLVES_TO]->(e:Equipment) RETURN s.request_id, e.tag LIMIT 5000")
    assert "LIMIT 100" in q2 and "5000" not in q2

    q2_mid = validate_readonly_cypher("MATCH (n:Equipment) WITH n LIMIT 999999 RETURN n.tag")
    assert "999999" not in q2_mid and "WITH n LIMIT 100" in q2_mid and q2_mid.endswith("LIMIT 50")

    # String literal containing keyword-like word is allowed if statement is strictly read-only
    q3 = validate_readonly_cypher("MATCH (s:ScopeItem) WHERE s.title CONTAINS 'remove' RETURN s.request_id LIMIT 10")
    assert "LIMIT 10" in q3

    # Unsafe queries MUST raise ValueError
    unsafe = [
        "",
        "CREATE (n:Equipment {tag: 'FAKE'}) RETURN n",
        "MATCH (n) MERGE (m:Fake) RETURN n",
        "MATCH (n:Equipment) SET n.area = '999' RETURN n",
        "MATCH (n) DELETE n",
        "MATCH (n) DETACH DELETE n",
        "MATCH (n) REMOVE n.area RETURN n",
        "DROP INDEX foo",
        "CALL db.labels() YIELD label RETURN label",
        "LOAD CSV FROM 'http://evil' AS row RETURN row",
        "MATCH (n) FOREACH (x IN [1] | CREATE (:Bad)) RETURN n",
        "MATCH (n) UNWIND range(0, 100000000) AS i RETURN i",
        "MATCH (n) RETURN `range`(0, 100000000)",
        "MATCH (n:Equipment) RETURN n.tag UNION MATCH (m:Valve) RETURN m.tag",
        "MATCH (n:Equipment) RETURN n.tag LIMIT 10*1000",
        "MATCH (e:Equipment) RETURN e.tag; MATCH (n) DELETE n",
        "MATCH (e:Equipment) WHERE e.tag = 'E-5101B'",  # missing RETURN
    ]
    for bad in unsafe:
        with pytest.raises(ValueError):
            validate_readonly_cypher(bad)


def test_adhoc_english_to_cypher_uses_ai_cache_and_fails_closed_on_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Ad-hoc Cypher endpoint requires allow_external_ai, caches valid read-only Cypher, and rejects unsafe AI output."""
    import twin.matcher as m

    m.clear_ai_cache()
    monkeypatch.setenv("DECIDER_API_KEY", "test-key-not-real")
    monkeypatch.setenv("DECIDER_CHAT_URL", "https://ai.example.invalid/chat/completions")
    monkeypatch.setenv("REASON_MODEL", "explanation-model")
    twin, auth_hdr = _make_stack(tmp_path, monkeypatch)

    # 1. With allow_external_ai=False, returns ai_required=True and zero external calls
    call_count = {"n": 0}
    ai_reply = {"content": "```cypher\nMATCH (s:ScopeItem)-[:RESOLVES_TO]->(e:Equipment) WHERE s.ript >= 18 RETURN s.request_id AS request_id, e.tag AS tag, s.ript AS ript ORDER BY s.ript DESC LIMIT 15\n```"}

    def fake_post(url, headers=None, json=None, timeout=None):
        call_count["n"] += 1
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"choices": [{"message": {"content": ai_reply["content"]}}]}
        return resp

    monkeypatch.setattr(m.httpx, "post", fake_post)

    r_off = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={"exercise_id": "EX-DEMO", "question": "Which equipment has RIPT 18 or higher?", "allow_external_ai": False},
    )
    assert r_off.status_code == 200, r_off.text
    d_off = r_off.json()
    assert d_off["cypher"] is None
    assert d_off["ai_required"] is True
    assert call_count["n"] == 0

    # 2. With allow_external_ai=True, returns validated read-only Cypher targeting browser Relate WASM and caches it
    r_on = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={"exercise_id": "EX-DEMO", "question": "Which equipment has RIPT 18 or higher?", "allow_external_ai": True},
        headers=auth_hdr,
    )
    assert r_on.status_code == 200, r_on.text
    d_on = r_on.json()
    assert d_on["validated"] is True
    assert d_on["execution_target"] == "browser_relate_wasm"
    assert "MATCH (s:ScopeItem)" in d_on["cypher"]
    assert call_count["n"] == 1

    # Second identical question hits bounded cache -> still 1 HTTP call
    r_cached = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={"exercise_id": "EX-DEMO", "question": "Which equipment has RIPT 18 or higher?", "allow_external_ai": True},
        headers=auth_hdr,
    )
    assert r_cached.status_code == 200
    assert r_cached.json()["cypher"] == d_on["cypher"]
    assert call_count["n"] == 1

    # 3. If external AI returns a write query, endpoint fails closed (validated=False, cypher=None) and does NOT cache it
    ai_reply["content"] = "MATCH (n:Equipment) DETACH DELETE n RETURN count(n)"
    r_unsafe = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={"exercise_id": "EX-DEMO", "question": "Delete all equipment nodes", "allow_external_ai": True},
        headers=auth_hdr,
    )
    assert r_unsafe.status_code == 200
    d_unsafe = r_unsafe.json()
    assert d_unsafe["validated"] is False
    assert d_unsafe["cypher"] is None
    assert d_unsafe["rejected_reason"]


def test_graph_explain_returns_deterministic_context_and_cached_ai_narrative(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """POST /api/v1/graph/explain gives instant deterministic context tied to origin_view and optional cached AI narrative."""
    import twin.matcher as m

    m.clear_ai_cache()
    monkeypatch.setenv("DECIDER_API_KEY", "test-key-not-real")
    monkeypatch.setenv("DECIDER_CHAT_URL", "https://ai.example.invalid/chat/completions")
    monkeypatch.setenv("REASON_MODEL", "explanation-model")
    twin, auth_hdr = _make_stack(tmp_path, monkeypatch)

    calls = {"n": 0}

    def fake_post(url, headers=None, json=None, timeout=None):
        calls["n"] += 1
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            "choices": [{"message": {"content": "E-5101B sits inside ENV-510-02 and shares blinding boundaries with peer exchangers, so bundle work together before freeze."}}]
        }
        return resp

    monkeypatch.setattr(m.httpx, "post", fake_post)

    # Instant deterministic narrative (use_ai=False) makes zero HTTP calls
    r_det = twin.post(
        "/api/v1/graph/explain",
        json={
            "exercise_id": "EX-DEMO",
            "mode": "equipment_neighborhood",
            "target_id": "E-5101B",
            "origin_view": "plot",
            "node_count": 14,
            "edge_count": 18,
            "use_ai": False,
        },
    )
    assert r_det.status_code == 200, r_det.text
    det = r_det.json()
    assert "E-5101B" in det["deterministic_summary"]
    assert "Plot Plan" in det["origin_label"]
    assert det["ai_narrative"] is None
    assert calls["n"] == 0

    # On-demand AI narrative (use_ai=True) calls once and caches repeat calls
    r_ai1 = twin.post(
        "/api/v1/graph/explain",
        json={
            "exercise_id": "EX-DEMO",
            "mode": "equipment_neighborhood",
            "target_id": "E-5101B",
            "origin_view": "plot",
            "node_count": 14,
            "edge_count": 18,
            "use_ai": True,
        },
        headers=auth_hdr,
    )
    assert r_ai1.status_code == 200
    ai1 = r_ai1.json()
    assert ai1["ai_narrative"] and "ENV-510-02" in ai1["ai_narrative"]
    assert calls["n"] == 1

    r_ai2 = twin.post(
        "/api/v1/graph/explain",
        json={
            "exercise_id": "EX-DEMO",
            "mode": "equipment_neighborhood",
            "target_id": "E-5101B",
            "origin_view": "plot",
            "node_count": 14,
            "edge_count": 18,
            "use_ai": True,
        },
        headers=auth_hdr,
    )
    assert r_ai2.status_code == 200
    assert r_ai2.json()["ai_narrative"] == ai1["ai_narrative"]
    assert calls["n"] == 1


def test_ai_endpoints_fail_closed_when_exercise_policy_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """If exercise policy cannot be fetched or IMPACT Web is disconnected, external AI fails closed with zero HTTP calls."""
    import twin.matcher as m

    m.clear_ai_cache()
    monkeypatch.setenv("DECIDER_API_KEY", "test-key-not-real")
    monkeypatch.setenv("DECIDER_CHAT_URL", "https://ai.example.invalid/chat/completions")
    monkeypatch.setenv("REASON_MODEL", "explanation-model")

    # Standalone twin with no IMPACT Web client -> policy cannot be verified -> fail closed
    twin_app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        impactweb_client=None,
        cmms_client=None,
        auth_mode="local",
        jwt_secret="jwt-pr-c-closed",
    )
    twin = TestClient(twin_app)
    from impactweb.auth import issue_jwt

    admin_hdr = {
        "Authorization": f"Bearer {issue_jwt('usr-facilitator', 'facilitator@demo.local', 'jwt-pr-c-closed')}"
    }

    calls = {"n": 0}

    def boom_post(*args, **kwargs):
        calls["n"] += 1
        raise AssertionError("External AI must NOT be called when policy lookup is unavailable")

    monkeypatch.setattr(m.httpx, "post", boom_post)

    r_adhoc = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={"exercise_id": "EX-DEMO", "question": "List exchangers in 510-C", "allow_external_ai": True},
        headers=admin_hdr,
    )
    assert r_adhoc.status_code == 200
    assert r_adhoc.json()["cypher"] is None
    assert r_adhoc.json()["ai_required"] is True

    r_exp = twin.post(
        "/api/v1/graph/explain",
        json={
            "exercise_id": "EX-DEMO",
            "mode": "equipment_neighborhood",
            "target_id": "E-5101B",
            "origin_view": "plot",
            "node_count": 10,
            "edge_count": 12,
            "use_ai": True,
        },
        headers=admin_hdr,
    )
    assert r_exp.status_code == 200
    assert r_exp.json()["ai_narrative"] is None
    assert calls["n"] == 0
