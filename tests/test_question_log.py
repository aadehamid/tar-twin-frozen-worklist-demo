"""Tests for the persisted Relate Question Log and admin-only read API (Issue #114)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "apps" / "impactweb" / "backend"))
sys.path.insert(0, str(REPO_ROOT / "apps" / "twin" / "backend"))

from twin.app import create_app  # noqa: E402
from twin.matcher import AiClientConfig  # noqa: E402
from twin.question_log import (  # noqa: E402
    ALLOWED_MODES,
    BLOCKED_PLACEHOLDER,
    BLOCKED_REASON,
    QuestionLog,
    escape_cypher_string,
    normalize_mode,
    redact_question_and_reason,
)

PLANNING_PATH = "/api/v1/planning/answer"
GRAPH_QUERY_PATH = "/api/v1/explore/adhoc-cypher"
ADMIN_LOG_PATH = "/api/v1/admin/question-log"
BAY = {"tag": "E-5101C", "request_id": "WR-5A-0171", "panel": "scope"}


def _make_jwt(sub: str, email: str, secret: str) -> str:
    header = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).decode().rstrip("=")
    payload = base64.urlsafe_b64encode(
        json.dumps({"sub": sub, "email": email, "exp": int(time.time()) + 3600}).encode()
    ).decode().rstrip("=")
    sig = base64.urlsafe_b64encode(
        hmac.new(secret.encode("utf-8"), f"{header}.{payload}".encode("ascii"), hashlib.sha256).digest()
    ).decode().rstrip("=")
    return f"{header}.{payload}.{sig}"


def _read_relate_jsonl(db_dir: Path, cypher: str) -> list[dict]:
    relate_bin = shutil.which("relate")
    assert relate_bin, "relate CLI must be installed for Question Log tests"
    proc = subprocess.run(
        [relate_bin, "query", "--database", str(db_dir), "--read-only", "--no-agent-mode", "--mode", "jsonl"],
        input=cypher,
        capture_output=True,
        text=True,
        check=True,
    )
    return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]


def _dir_contains_text(root: Path, needle: str) -> bool:
    needle_bytes = needle.encode("utf-8").lower()
    for p in root.rglob("*"):
        if p.is_file():
            if needle_bytes in p.read_bytes().lower():
                return True
    return False


def test_escape_cypher_string_and_mode_normalization() -> None:
    raw = "it's a \"test\" with \\backslash\nline2\r\t\x00end\\"
    escaped = escape_cypher_string(raw)
    assert "\x00" not in escaped
    assert "\n" not in escaped
    assert "\r" not in escaped
    assert "\t" not in escaped
    # Every single quote must be preceded by an odd number of backslashes.
    for idx, ch in enumerate(escaped):
        if ch == "'":
            bs = 0
            j = idx - 1
            while j >= 0 and escaped[j] == "\\":
                bs += 1
                j -= 1
            assert bs % 2 == 1
    # Must never end with an odd number of backslashes.
    trailing_bs = len(escaped) - len(escaped.rstrip("\\"))
    assert trailing_bs % 2 == 0

    assert normalize_mode("declined") == "refused"
    assert normalize_mode("DECLINED") == "refused"
    assert normalize_mode("clarify") == "clarified"
    assert normalize_mode("external_ai") == "live"
    assert normalize_mode("something_unexpected") in ALLOWED_MODES
    for m in ALLOWED_MODES:
        assert normalize_mode(m) == m


def test_relate_persistence_links_and_injection_safety(tmp_path: Path) -> None:
    db_dir = tmp_path / "question_log"
    qlog = QuestionLog(db_dir=db_dir)

    q1 = qlog.record(
        exercise_id="EX-DEMO",
        view="plot",
        panel="scope",
        as_of_month="T-0",
        shift=24,
        budget_usd=1200000,
        route="table",
        mode="local",
        row_count=3,
        latency_ms=14,
        rejected_reason=None,
        question_text="What if 'x' OR 1=1;\nMATCH (n) DETACH DELETE n // \"quote\" \\ end\\",
        user_id="usr-facilitator",
        user_email="facilitator@demo.local",
        user_name="A. Facilitator",
        tag="E-5101C",
        new_turn_token="turn-aaa",
    )
    assert q1 is not None

    q2 = qlog.record(
        exercise_id="EX-DEMO",
        view="plot",
        panel="scope",
        as_of_month="T-0",
        shift=24,
        budget_usd=1200000,
        route="table",
        mode="declined",
        row_count=0,
        latency_ms=9,
        rejected_reason="Cannot compute forecast on E-5101C",
        question_text="Forecast next year's spend",
        user_id="usr-facilitator",
        user_email="facilitator@demo.local",
        user_name="A. Facilitator",
        tag=None,
        prev_turn_token="turn-aaa",
        new_turn_token="turn-bbb",
    )
    assert q2 is not None

    # Re-open from disk to prove persistence across instances.
    qlog_reopened = QuestionLog(db_dir=db_dir)
    rows = qlog_reopened.list_questions(limit=10)
    assert len(rows) == 2
    by_id = {r["id"]: r for r in rows}

    assert by_id[q1]["question_text"] == "What if 'x' OR 1=1;\nMATCH (n) DETACH DELETE n // \"quote\" \\ end\\"
    assert by_id[q1]["mode"] == "local"
    assert by_id[q1]["route"] == "table"
    assert by_id[q1]["budget_usd"] == 1200000
    assert by_id[q1]["shift"] == 24
    assert by_id[q1]["row_count"] == 3
    assert by_id[q1]["latency_ms"] == 14
    assert by_id[q1]["tag"] == "E-5101C"
    assert by_id[q1]["follows_id"] is None

    # Mode "declined" must be normalized to "refused".
    assert by_id[q2]["mode"] == "refused"
    assert by_id[q2]["tag"] is None
    assert by_id[q2]["follows_id"] == q1

    # Confirm actual graph relationships exist via direct read-only Relate query.
    edges = _read_relate_jsonl(
        db_dir,
        "MATCH (u:User)-[:ASKED]->(q:Question) "
        "OPTIONAL MATCH (q)-[:ABOUT_TAG]->(eq:Equipment) "
        "OPTIONAL MATCH (q)-[:FOLLOWS]->(prev:Question) "
        "RETURN u.id AS user_id, q.id AS qid, eq.tag AS tag, prev.id AS follows_id "
        "ORDER BY q.asked_at ASC;",
    )
    assert edges == [
        {"user_id": "usr-facilitator", "qid": q1, "tag": "E-5101C", "follows_id": None},
        {"user_id": "usr-facilitator", "qid": q2, "tag": None, "follows_id": q1},
    ]


def test_non_synthetic_redaction_local_live_and_filter_failure(tmp_path: Path) -> None:
    db_dir = tmp_path / "question_log"
    qlog = QuestionLog(db_dir=db_dir)

    # Pure helper check.
    qt, rr = redact_question_and_reason(
        "secret text", "echoed secret text", question_is_synthetic=False, reason_is_synthetic=False
    )
    assert qt == BLOCKED_PLACEHOLDER
    assert rr == BLOCKED_REASON

    # Local mode blocked company/site.
    local_id = qlog.record(
        exercise_id="EX-DEMO",
        view="graph",
        panel=None,
        as_of_month=None,
        shift=None,
        budget_usd=None,
        route="graph_query",
        mode="local",
        row_count=0,
        latency_ms=5,
        rejected_reason="Refused ExxonMobil Baytown reference",
        question_text="Show work requests for ExxonMobil Baytown",
        user_id="usr-planner",
        user_email="j.planner@demo.local",
        user_name="J. Planner",
    )
    assert local_id is not None

    # Live mode blocked SSN.
    live_id = qlog.record(
        exercise_id="EX-DEMO",
        view="plot",
        panel="scope",
        as_of_month="T-0",
        shift=24,
        budget_usd=None,
        route="topic",
        mode="live",
        row_count=0,
        latency_ms=4,
        rejected_reason="Blocked 123-45-6789",
        question_text="Who owns badge 123-45-6789?",
        user_id="usr-planner",
        user_email="j.planner@demo.local",
        user_name="J. Planner",
    )
    assert live_id is not None

    # Filter failure must fail closed and redact raw text!
    with patch("twin.question_log.require_synthetic_input", side_effect=RuntimeError("filter unavailable")):
        fail_id = qlog.record(
            exercise_id="EX-DEMO",
            view="plot",
            panel="scope",
            as_of_month="T-0",
            shift=24,
            budget_usd=None,
            route="topic",
            mode="local",
            row_count=0,
            latency_ms=2,
            rejected_reason="Echoed CanaryTokenValue",
            question_text="CanaryTokenValue question",
            user_id="usr-planner",
            user_email="j.planner@demo.local",
            user_name="J. Planner",
        )
    assert fail_id is not None

    rows = {r["id"]: r for r in qlog.list_questions(limit=10)}
    for qid in (local_id, live_id, fail_id):
        assert rows[qid]["question_text"] == BLOCKED_PLACEHOLDER
        assert rows[qid]["rejected_reason"] == BLOCKED_REASON

    assert not _dir_contains_text(db_dir, "ExxonMobil")
    assert not _dir_contains_text(db_dir, "Baytown")
    assert not _dir_contains_text(db_dir, "123-45-6789")
    assert not _dir_contains_text(db_dir, "CanaryTokenValue")


def test_missing_relate_binary_degrades_safely(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    db_dir = tmp_path / "question_log"
    qlog = QuestionLog(db_dir=db_dir)
    with patch("twin.question_log.shutil.which", return_value=None):
        with caplog.at_level("WARNING"):
            qid = qlog.record(
                exercise_id="EX-DEMO",
                view="plot",
                panel="scope",
                as_of_month="T-0",
                shift=24,
                budget_usd=None,
                route="topic",
                mode="local",
                row_count=1,
                latency_ms=1,
                rejected_reason=None,
                question_text="What needs review?",
                user_id="usr-planner",
                user_email="j.planner@demo.local",
                user_name="J. Planner",
            )
            assert qid is None
            assert qlog.list_questions() == []
    assert any("relate" in rec.message.lower() for rec in caplog.records)


def test_http_endpoints_log_and_admin_auth_local(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_dir = tmp_path / "question_log"
    secret = "test-jwt-secret"
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    monkeypatch.delenv("PPC_OBSERVABLE_API_URL", raising=False)
    monkeypatch.delenv("DECIDER_API_KEY", raising=False)

    app = create_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="local",
        jwt_secret=secret,
        question_log_dir=db_dir,
    )
    app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)

    admin_hdr = {"Authorization": f"Bearer {_make_jwt('usr-facilitator', 'facilitator@demo.local', secret)}"}
    planner_hdr = {"Authorization": f"Bearer {_make_jwt('usr-planner', 'j.planner@demo.local', secret)}"}

    with TestClient(app) as client:
        # 1. Planning answer (initial turn + follow-up turn).
        r1 = client.post(PLANNING_PATH, json={**BAY, "turn": "", "question": "How many active work requests?"})
        assert r1.status_code == 200, r1.text
        turn1 = r1.json().get("turn")
        assert turn1

        r2 = client.post(PLANNING_PATH, json={**BAY, "turn": turn1, "question": "How many are mandatory?"})
        assert r2.status_code == 200, r2.text

        # 2. Local blocked non-synthetic input on planning/answer must redact before writing.
        r_blocked_local = client.post(
            PLANNING_PATH,
            json={**BAY, "question": "Compare with ExxonMobil Baytown", "use_live_ai": False},
        )
        assert r_blocked_local.status_code == 200, r_blocked_local.text

        # 3. Graph Query (local mode, with non-synthetic input) must log & redact.
        r_gq = client.post(
            GRAPH_QUERY_PATH,
            json={"exercise_id": "EX-DEMO", "question": "Show jobs on ExxonMobil CDU-101", "allow_local_fallback": True},
            headers=planner_hdr,
        )
        assert r_gq.status_code == 200, r_gq.text

        # 4. Graph Query (synthetic).
        r_gq_ok = client.post(
            GRAPH_QUERY_PATH,
            json={"exercise_id": "EX-DEMO", "question": "Show work requests on E-5101C", "allow_local_fallback": True},
            headers=admin_hdr,
        )
        assert r_gq_ok.status_code == 200, r_gq_ok.text

        # 5. Admin-only access checks on GET /api/v1/admin/question-log.
        assert client.get(ADMIN_LOG_PATH).status_code == 403
        assert client.get(ADMIN_LOG_PATH, headers=planner_hdr).status_code == 403

        res_all = client.get(ADMIN_LOG_PATH, headers=admin_hdr)
        assert res_all.status_code == 200, res_all.text
        body = res_all.json()
        rows = body["questions"]
        assert len(rows) == 5
        assert all(r["mode"] in ALLOWED_MODES for r in rows)

        # Follow-up link persisted between r1 and r2.
        q_r1 = next(r for r in rows if r["question_text"] == "How many active work requests?")
        q_r2 = next(r for r in rows if r["question_text"] == "How many are mandatory?")
        assert q_r1["tag"] == "E-5101C"
        assert q_r2["follows_id"] == q_r1["id"]

        # Both blocked questions redacted on disk.
        assert not _dir_contains_text(db_dir, "ExxonMobil")
        assert not _dir_contains_text(db_dir, "Baytown")
        blocked_rows = [r for r in rows if r["question_text"] == BLOCKED_PLACEHOLDER]
        assert len(blocked_rows) == 2

        # Filters: view, user, exercise_id, limit.
        res_graph = client.get(ADMIN_LOG_PATH, params={"view": "graph"}, headers=admin_hdr)
        assert res_graph.status_code == 200
        assert len(res_graph.json()["questions"]) == 2
        assert all(r["route"] == "graph_query" for r in res_graph.json()["questions"])

        res_user = client.get(ADMIN_LOG_PATH, params={"user": "usr-facilitator"}, headers=admin_hdr)
        assert res_user.status_code == 200
        assert len(res_user.json()["questions"]) == 1

        res_ex = client.get(ADMIN_LOG_PATH, params={"exercise_id": "EX-OTHER"}, headers=admin_hdr)
        assert res_ex.status_code == 200
        assert res_ex.json()["questions"] == []

        res_lim = client.get(ADMIN_LOG_PATH, params={"limit": 2}, headers=admin_hdr)
        assert res_lim.status_code == 200
        assert len(res_lim.json()["questions"]) == 2


def test_http_endpoints_live_blocked_and_safe_degradation_and_exe_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_dir = tmp_path / "question_log"
    edge_secret = "test-edge-secret"
    monkeypatch.delenv("PPC_OBSERVABLE_API_URL", raising=False)

    # Enable live AI config + allow_external_ai so planning/answer invokes require_synthetic_input.
    class FakeIW:
        def list_memberships(self, exercise_id: str) -> list[dict]:
            return [
                {
                    "user_id": "usr-facilitator",
                    "email": "facilitator@demo.local",
                    "full_name": "A. Facilitator",
                    "role": "facilitator",
                    "is_global_admin": True,
                },
                {
                    "user_id": "usr-planner",
                    "email": "j.planner@demo.local",
                    "full_name": "J. Planner",
                    "role": "planner",
                    "is_global_admin": False,
                },
            ]

        def get_exercise(self, exercise_id: str) -> dict:
            return {"id": exercise_id, "allow_external_ai": True, "mode": "demo", "epoch": 1}

    live_cfg = AiClientConfig(
        api_key="fake-key",
        decider_url="https://ai.example.invalid/decisions",
        decider_model="fake-decider",
        chat_url="https://ai.example.invalid/chat",
        reason_model="fake-reason",
    )

    admin_hdr = {"X-Edge-Auth": edge_secret, "X-ExeDev-Email": "facilitator@demo.local"}
    planner_hdr = {"X-Edge-Auth": edge_secret, "X-ExeDev-Email": "j.planner@demo.local"}

    with patch.object(AiClientConfig, "from_env", return_value=live_cfg):
        fake_iw = FakeIW()
        app_live = create_app(
            scenario_dir=REPO_ROOT / "data" / "scenario",
            auth_mode="exe",
            edge_auth_secret=edge_secret,
            impactweb_client=fake_iw,
            question_log_dir=db_dir,
        )
        # Seed local scenario scope offline before exercising auth + live guard.
        app_live.state.sync_engine.impactweb_client = None
        app_live.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        app_live.state.sync_engine.impactweb_client = fake_iw
        with TestClient(app_live) as client:
            r_live_block = client.post(
                PLANNING_PATH,
                json={**BAY, "question": "Check ExxonMobil Baytown records", "use_live_ai": True},
                headers=admin_hdr,
            )
            assert r_live_block.status_code == 422

            # Non-admin exe caller gets 403 on admin endpoint.
            assert client.get(ADMIN_LOG_PATH, headers=planner_hdr).status_code == 403

            # Admin exe caller gets 200 and sees redacted live refusal.
            res = client.get(ADMIN_LOG_PATH, headers=admin_hdr)
            assert res.status_code == 200
            rows = res.json()["questions"]
            assert len(rows) == 1
            assert rows[0]["mode"] == "refused"
            assert rows[0]["question_text"] == BLOCKED_PLACEHOLDER
            assert rows[0]["rejected_reason"] == BLOCKED_REASON
            assert not _dir_contains_text(db_dir, "ExxonMobil")

            # Safe degradation: if QuestionLog.record raises, API still succeeds.
            with patch.object(app_live.state.question_log, "record", side_effect=RuntimeError("disk full")):
                r_ok = client.post(PLANNING_PATH, json={**BAY}, headers=admin_hdr)
                assert r_ok.status_code == 200
                r_gq = client.post(
                    GRAPH_QUERY_PATH,
                    json={"exercise_id": "EX-DEMO", "question": "Show work requests on E-5101C", "allow_local_fallback": True},
                    headers=admin_hdr,
                )
                assert r_gq.status_code == 200
