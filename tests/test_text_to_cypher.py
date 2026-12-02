"""Tests for live + offline Text-to-Cypher translation, safety guards, and real Relate execution."""

from __future__ import annotations

import json
import shutil
import subprocess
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
from twin.explorer import (  # noqa: E402
    UNIT5A_RELATE_SCHEMA,
    generate_adhoc_cypher,
    translate_text_to_cypher_local,
    validate_readonly_cypher,
)
from twin.matcher import AiClientConfig  # noqa: E402


def _make_stack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("AUTH_MODE", "local")
    monkeypatch.setenv("JWT_SECRET", "jwt-t2c-test")
    db_path = tmp_path / "impactweb_t2c.db"
    iw_app = create_impactweb_app(
        database_url=f"sqlite:///{db_path}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        twin_sync_token="sync-t2c",
        twin_raise_token="raise-t2c",
        auth_mode="local",
        jwt_secret="jwt-t2c-test",
    )
    iw = TestClient(iw_app)
    iw_cli = ImpactWebClient(
        base_url="http://testserver",
        sync_token="sync-t2c",
        raise_token="raise-t2c",
        http_client=iw,
    )
    cmms_cli = CmmsClient(base_url="http://testserver", sync_token="sync-t2c", http_client=iw)
    twin_app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        impactweb_client=iw_cli,
        cmms_client=cmms_cli,
        twin_sync_token="sync-t2c",
        auth_mode="local",
        jwt_secret="jwt-t2c-test",
    )
    twin = TestClient(twin_app)
    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=true").status_code == 200
    return twin


def test_schema_prompt_matches_relate_scope_properties() -> None:
    """UNIT5A_RELATE_SCHEMA must not advertise properties absent from ScopeItem in Relate WASM."""
    assert "mandatory (bool)" not in UNIT5A_RELATE_SCHEMA
    assert "CONNECTS_TO_SHEET" in UNIT5A_RELATE_SCHEMA
    assert "DOCUMENTS_SHEET" in UNIT5A_RELATE_SCHEMA
    assert "SPANS_SHEET" in UNIT5A_RELATE_SCHEMA


def test_local_text_to_cypher_covers_unit5a_intents_and_executes_in_relate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every showcase + Unit 5A local Text-to-Cypher intent produces valid read-only Cypher returning real rows."""
    twin = _make_stack(tmp_path, monkeypatch)
    cypher_resp = twin.get("/api/v1/graph/export.cypher?exercise_id=EX-DEMO")
    assert cypher_resp.status_code == 200
    export_script = cypher_resp.text

    prompts = [
        ("Show all boundary valves on ENV-510-02", "BOUNDED_BY"),
        ("Which P&ID sheets connect to 510-PID-002 via off-page connectors?", "CONNECTS_TO_SHEET"),
        ("List PSVs protecting equipment on 510-PID-002", "ReliefValve"),
        ("Which supporting documents reference 510-PID-002?", "DOCUMENTS_SHEET"),
        ("Show work requests with RIPT >= 20 inside ENV-510-02", "s.ript >= 20"),
        ("Which Unit 5A equipment tags in isolation envelope ENV-510-02 have mandatory work requests with RIPT score 20 or higher?", "s.ript >= 20"),
        ("Show work requests to remove blinds on ENV-510-02", "IsolationEnvelope"),
        ("List instruments measuring E-5101B", "MEASURES"),
        ("What equipment is in area 510-C?", "510-C"),
        ("Show all exchangers in Unit 5A", "Exchanger"),
        ("Which isolation envelopes span 510-PID-002?", "SPANS_SHEET"),
        ("Show equipment on 510-PID-002", "ON_SHEET"),
        ("What envelopes contain E-5101B?", "E-5101B"),
    ]

    translated: list[tuple[str, str]] = []
    for question, expected_token in prompts:
        cypher, err = translate_text_to_cypher_local(question)
        assert err is None, f"Unexpected local error for {question!r}: {err}"
        assert cypher is not None
        assert expected_token in cypher, f"Expected {expected_token!r} in {cypher!r}"
        # Re-validating must be idempotent and enforce LIMIT <= 100
        assert validate_readonly_cypher(cypher) == cypher
        assert "LIMIT 50" in cypher
        translated.append((question, cypher))

    relate_bin = shutil.which("relate")
    if relate_bin:
        db_file = tmp_path / "unit5a_t2c.relate"
        load_res = subprocess.run(
            [relate_bin, "query", "--database", str(db_file)],
            input=export_script,
            text=True,
            capture_output=True,
            check=False,
        )
        assert load_res.returncode == 0, f"relate load failed: {load_res.stderr}"

        for question, cypher in translated:
            q_res = subprocess.run(
                [relate_bin, "query", "--database", str(db_file), "--format", "json", cypher],
                text=True,
                capture_output=True,
                check=False,
            )
            assert q_res.returncode == 0, f"Relate failed for {question!r}:\n{cypher}\n{q_res.stderr}"
            payload = json.loads(q_res.stdout)
            rows = payload.get("data", payload.get("rows")) if isinstance(payload, dict) else payload
            assert isinstance(rows, list) and len(rows) > 0, (
                f"Expected >= 1 real Unit 5A row for {question!r}, got {payload!r}\nCypher: {cypher}"
            )


def test_local_text_to_cypher_blocks_mutation_prompts() -> None:
    """Mutation or DDL prompts fail closed with zero Cypher returned."""
    unsafe_prompts = [
        "Delete all equipment nodes",
        "Please delete all valves in Unit 5A",
        "DROP all valves",
        "CREATE a fake pump E-9999",
        "MERGE (n:Equipment {tag: 'X'})",
        "Can you detach delete every node?",
    ]
    for prompt in unsafe_prompts:
        cypher, err = translate_text_to_cypher_local(prompt)
        assert cypher is None, f"Unsafe prompt should have been blocked: {prompt!r} -> {cypher!r}"
        assert err and "read-only" in err.lower()


def test_adhoc_cypher_priority_external_ai_offline_fallback_and_no_model_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify live external AI priority, redacted model label, offline fallback, and fail-closed safety."""
    import twin.matcher as m

    m.clear_ai_cache()
    twin = _make_stack(tmp_path, monkeypatch)

    # 1. Offline (no API key) with allow_local_fallback=True runs local deterministic translator with 0 HTTP calls
    monkeypatch.delenv("DECIDER_API_KEY", raising=False)
    monkeypatch.delenv("DECIDER_CHAT_URL", raising=False)
    monkeypatch.delenv("REASON_MODEL", raising=False)

    http_calls = {"n": 0}

    def boom_post(*args, **kwargs):
        http_calls["n"] += 1
        raise AssertionError("No HTTP call should occur when offline")

    monkeypatch.setattr(m.httpx, "post", boom_post)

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
    assert d_local["model"] is None
    assert "BOUNDED_BY" in d_local["cypher"]
    assert http_calls["n"] == 0

    # 2. Live external AI configured -> prefers external AI, hides raw vendor/model string
    monkeypatch.setenv("DECIDER_API_KEY", "test-key-not-real")
    monkeypatch.setenv("DECIDER_CHAT_URL", "https://ai.example.invalid/chat/completions")
    monkeypatch.setenv("REASON_MODEL", "private-vendor/secret-chat-model-v9")

    ai_reply = {
        "status": 200,
        "content": "MATCH (env:IsolationEnvelope {id: 'ENV-510-02'})-[:BOUNDED_BY]->(v:Valve) RETURN v.tag AS tag, v.role AS role LIMIT 30",
    }

    def fake_post(url, headers=None, json=None, timeout=None):
        http_calls["n"] += 1
        resp = MagicMock()
        resp.status_code = ai_reply["status"]
        resp.json.return_value = {"choices": [{"message": {"content": ai_reply["content"]}}]}
        return resp

    monkeypatch.setattr(m.httpx, "post", fake_post)

    r_ext = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={
            "exercise_id": "EX-DEMO",
            "question": "List boundary valves for ENV-510-02",
            "allow_external_ai": True,
            "allow_local_fallback": True,
        },
    )
    assert r_ext.status_code == 200
    d_ext = r_ext.json()
    assert d_ext["validated"] is True
    assert d_ext["source"] == "external_ai"
    assert d_ext["model"] == "external-chat-model"
    assert "private-vendor" not in json.dumps(d_ext)
    assert "secret-chat-model" not in json.dumps(d_ext)
    assert http_calls["n"] == 1

    # 3. Transient external AI outage + allow_local_fallback=True -> falls back cleanly to local translator
    ai_reply["status"] = 503
    r_fb = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={
            "exercise_id": "EX-DEMO",
            "question": "List PSVs protecting equipment on 510-PID-002",
            "allow_external_ai": True,
            "allow_local_fallback": True,
        },
    )
    assert r_fb.status_code == 200
    d_fb = r_fb.json()
    assert d_fb["validated"] is True
    assert d_fb["source"] == "local_deterministic"
    assert "ReliefValve" in d_fb["cypher"]

    # 4. Unsafe write Cypher returned by external AI must STILL fail closed even with allow_local_fallback=True
    ai_reply["status"] = 200
    ai_reply["content"] = "MATCH (n:Equipment) DETACH DELETE n RETURN count(n)"
    res_unsafe = generate_adhoc_cypher(
        question="Show equipment on 510-PID-002",
        allow_external_ai=True,
        allow_local_fallback=True,
        ai_cfg=AiClientConfig(
            api_key="test-key-not-real",
            chat_url="https://ai.example.invalid/chat/completions",
            reason_model="private-vendor/secret-chat-model-v9",
        ),
    )
    assert res_unsafe["validated"] is False
    assert res_unsafe["cypher"] is None
    assert "private-vendor" not in json.dumps(res_unsafe)


def test_frontend_exposes_interactive_text_to_cypher_showcase() -> None:
    graph_src = (REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "GraphPanel.tsx").read_text(
        encoding="utf-8"
    )
    api_src = (REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "api.ts").read_text(encoding="utf-8")
    assert "Text-to-Cypher" in graph_src
    assert "Run Text-to-Cypher" in graph_src
    assert "External AI Text-to-Cypher" in graph_src
    assert "Local Text-to-Cypher (offline)" in graph_src
    assert "allow_local_fallback" in api_src
