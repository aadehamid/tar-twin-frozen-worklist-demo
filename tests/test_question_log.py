"""Tests for the persisted Relate Question Log and admin-only read API (Issue #114)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import shutil
import subprocess
import sys
import tempfile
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
    QuestionLog,
    classify_planning_mode,
    normalize_mode,
    normalize_route,
    redact_metadata_field,
    redact_question_and_reason,
    resolve_question_log_dir,
)

# Independent expected vocabularies and placeholders (do not import from twin.question_log).
EXPECTED_MODES = frozenset({"live", "cached", "local", "fallback", "clarified", "refused"})
EXPECTED_ROUTES = frozenset({"table", "cypher", "tool", "topic", "graph_query"})
EXPECTED_BLOCKED_PLACEHOLDER = "[blocked: non-synthetic input]"
EXPECTED_BLOCKED_REASON = "non-synthetic input"
EXPECTED_DEFAULT_DIR = Path("/var/lib/twin/question_log")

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
    rows: list[dict] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        if isinstance(obj, dict) and not ("rows" in obj and "elapsedMs" in obj and len(obj) <= 3):
            rows.append(obj)
    return rows


def _dir_contains_text(root: Path, needle: str) -> bool:
    needle_bytes = needle.encode("utf-8").lower()
    for p in root.rglob("*"):
        if p.is_file():
            if needle_bytes in p.read_bytes().lower():
                return True
    return False


def test_mode_route_and_dir_resolution(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert normalize_mode("declined") == "refused"
    assert normalize_mode("DECLINED") == "refused"
    assert normalize_mode("clarify") == "clarified"
    assert normalize_mode("external_ai") == "live"
    assert normalize_mode("something_unexpected") in EXPECTED_MODES
    for m in EXPECTED_MODES:
        assert normalize_mode(m) == m

    assert normalize_route("graph_query") == "graph_query"
    assert normalize_route(" TABLE ") == "table"
    assert normalize_route("unknown_route") in EXPECTED_ROUTES

    monkeypatch.delenv("TWIN_QUESTION_LOG_DIR", raising=False)
    assert resolve_question_log_dir() == EXPECTED_DEFAULT_DIR
    env_dir = tmp_path / "env_qlog"
    monkeypatch.setenv("TWIN_QUESTION_LOG_DIR", str(env_dir))
    assert resolve_question_log_dir() == env_dir
    explicit_dir = tmp_path / "explicit_qlog"
    assert resolve_question_log_dir(explicit_dir) == explicit_dir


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

    # Pure helper checks.
    qt, rr = redact_question_and_reason(
        "secret text", "echoed secret text", question_is_synthetic=False, reason_is_synthetic=False
    )
    assert qt == EXPECTED_BLOCKED_PLACEHOLDER
    assert rr == EXPECTED_BLOCKED_REASON
    assert redact_metadata_field("ExxonMobil", is_synthetic=False, default="EX-DEMO") == EXPECTED_BLOCKED_PLACEHOLDER
    assert redact_metadata_field("  ", is_synthetic=False, default="EX-DEMO") == "EX-DEMO"
    assert redact_metadata_field(" EX-DEMO ", is_synthetic=True, default="fallback") == "EX-DEMO"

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
        assert rows[qid]["question_text"] == EXPECTED_BLOCKED_PLACEHOLDER
        assert rows[qid]["rejected_reason"] == EXPECTED_BLOCKED_REASON

    assert not _dir_contains_text(db_dir, "ExxonMobil")
    assert not _dir_contains_text(db_dir, "Baytown")
    assert not _dir_contains_text(db_dir, "123-45-6789")
    assert not _dir_contains_text(db_dir, "CanaryTokenValue")


def test_non_synthetic_metadata_redaction_and_adhoc_exercise_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_dir = tmp_path / "question_log"
    qlog = QuestionLog(db_dir=db_dir)

    # Every persisted string metadata field must redact unsafe input, and unsafe tag must omit ABOUT_TAG.
    qid = qlog.record(
        exercise_id="ExxonMobil-EX1",
        view="Baytown-view",
        panel="Chevron-panel",
        as_of_month="123-45-6789",
        shift=12,
        budget_usd=None,
        route="graph_query",
        mode="local",
        row_count=0,
        latency_ms=3,
        rejected_reason="Refused Valero input",
        question_text="Show summary",
        user_id="usr-Halliburton",
        user_email="ops@aramco.example",
        user_name="BP Engineer",
        tag="CDU-101",
    )
    assert qid is not None

    rows = qlog.list_questions(limit=10)
    assert len(rows) == 1
    row = rows[0]
    assert row["exercise_id"] == EXPECTED_BLOCKED_PLACEHOLDER
    assert row["view"] == EXPECTED_BLOCKED_PLACEHOLDER
    assert row["panel"] == EXPECTED_BLOCKED_PLACEHOLDER
    assert row["as_of_month"] == EXPECTED_BLOCKED_PLACEHOLDER
    assert row["user_id"] == EXPECTED_BLOCKED_PLACEHOLDER
    assert row["user_email"] == EXPECTED_BLOCKED_PLACEHOLDER
    assert row["user_name"] == EXPECTED_BLOCKED_PLACEHOLDER
    assert row["rejected_reason"] == EXPECTED_BLOCKED_REASON
    assert row["tag"] is None

    # Verify no ABOUT_TAG edge was created for the unsafe tag.
    tag_edges = _read_relate_jsonl(
        db_dir,
        "MATCH (:Question {id: '" + qid + "'})-[:ABOUT_TAG]->(eq:Equipment) RETURN eq.tag AS tag;",
    )
    assert tag_edges == []

    for token in ("ExxonMobil", "Baytown", "Chevron", "123-45-6789", "Valero", "Halliburton", "aramco", "CDU-101"):
        assert not _dir_contains_text(db_dir, token)

    # HTTP regression test: non-synthetic exercise_id posted to adhoc-cypher in local mode.
    http_db = tmp_path / "http_question_log"
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    monkeypatch.delenv("PPC_OBSERVABLE_API_URL", raising=False)
    monkeypatch.delenv("DECIDER_API_KEY", raising=False)
    app = create_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="local",
        jwt_secret="test-jwt-secret",
        question_log_dir=http_db,
    )
    with TestClient(app) as client:
        res = client.post(
            GRAPH_QUERY_PATH,
            json={
                "exercise_id": "ExxonMobil Baytown CDU-101",
                "question": "List valves",
                "allow_local_fallback": True,
            },
        )
        assert res.status_code == 200, res.text
    for token in ("ExxonMobil", "Baytown", "CDU-101"):
        assert not _dir_contains_text(http_db, token)
    logged = QuestionLog(db_dir=http_db).list_questions(limit=10)
    assert len(logged) == 1
    assert logged[0]["exercise_id"] == EXPECTED_BLOCKED_PLACEHOLDER


def test_adhoc_cypher_exercise_id_boundaries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    http_db = tmp_path / "http_boundary_log"
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    monkeypatch.delenv("PPC_OBSERVABLE_API_URL", raising=False)
    monkeypatch.delenv("DECIDER_API_KEY", raising=False)
    app = create_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="local",
        jwt_secret="test-jwt-secret",
        question_log_dir=http_db,
    )
    with TestClient(app) as client:
        for bad_exercise_id in ("", "   ", "A" * 81):
            res = client.post(
                GRAPH_QUERY_PATH,
                json={
                    "exercise_id": bad_exercise_id,
                    "question": "List valves",
                    "allow_local_fallback": True,
                },
            )
            assert res.status_code == 422, (bad_exercise_id, res.text)
        res_ok = client.post(
            GRAPH_QUERY_PATH,
            json={
                "exercise_id": "  EX-DEMO  ",
                "question": "List valves",
                "allow_local_fallback": True,
            },
        )
        assert res_ok.status_code == 200, res_ok.text
    logged = QuestionLog(db_dir=http_db).list_questions(limit=10)
    assert len(logged) == 1
    assert logged[0]["exercise_id"] == "EX-DEMO"


def test_redacted_and_blank_user_ids_do_not_collide(tmp_path: Path) -> None:
    db_dir = tmp_path / "question_log"
    qlog = QuestionLog(db_dir=db_dir)

    # Two distinct callers whose user_id values match NON_SYNTHETIC_TAG_PATTERN and collapse to the placeholder.
    q_alice = qlog.record(
        exercise_id="EX-DEMO",
        view="plot",
        panel="scope",
        as_of_month="T-0",
        shift=24,
        budget_usd=None,
        route="table",
        mode="local",
        row_count=1,
        latency_ms=4,
        rejected_reason=None,
        question_text="Alice question",
        user_id="USR-10001",
        user_email="alice@demo.local",
        user_name="Alice",
    )
    q_bob = qlog.record(
        exercise_id="EX-DEMO",
        view="plot",
        panel="scope",
        as_of_month="T-0",
        shift=24,
        budget_usd=None,
        route="table",
        mode="local",
        row_count=1,
        latency_ms=4,
        rejected_reason=None,
        question_text="Bob question",
        user_id="USR-10002",
        user_email="bob@demo.local",
        user_name="Bob",
    )
    # Two distinct callers with blank user_id values defaulting to "guest".
    q_carol = qlog.record(
        exercise_id="EX-DEMO",
        view="plot",
        panel="scope",
        as_of_month="T-0",
        shift=24,
        budget_usd=None,
        route="table",
        mode="local",
        row_count=1,
        latency_ms=4,
        rejected_reason=None,
        question_text="Carol question",
        user_id="",
        user_email="carol@demo.local",
        user_name="Carol",
    )
    q_dave = qlog.record(
        exercise_id="EX-DEMO",
        view="plot",
        panel="scope",
        as_of_month="T-0",
        shift=24,
        budget_usd=None,
        route="table",
        mode="local",
        row_count=1,
        latency_ms=4,
        rejected_reason=None,
        question_text="Dave question",
        user_id="",
        user_email="dave@demo.local",
        user_name="Dave",
    )
    # Two callers with both user_id and user_email redacted must not overwrite each other's full_name.
    q_safe_name = qlog.record(
        exercise_id="EX-DEMO",
        view="plot",
        panel="scope",
        as_of_month="T-0",
        shift=24,
        budget_usd=None,
        route="table",
        mode="local",
        row_count=1,
        latency_ms=4,
        rejected_reason=None,
        question_text="Safe name question",
        user_id="USR-10003",
        user_email="ops1@aramco.example",
        user_name="Safe Name",
    )
    q_redacted_name = qlog.record(
        exercise_id="EX-DEMO",
        view="plot",
        panel="scope",
        as_of_month="T-0",
        shift=24,
        budget_usd=None,
        route="table",
        mode="local",
        row_count=1,
        latency_ms=4,
        rejected_reason=None,
        question_text="Redacted name question",
        user_id="USR-10004",
        user_email="ops2@aramco.example",
        user_name="BP Engineer",
    )
    assert all((q_alice, q_bob, q_carol, q_dave, q_safe_name, q_redacted_name))

    by_id = {r["id"]: r for r in qlog.list_questions(limit=20)}
    assert by_id[q_alice]["user_id"] == EXPECTED_BLOCKED_PLACEHOLDER
    assert by_id[q_alice]["user_email"] == "alice@demo.local"
    assert by_id[q_alice]["user_name"] == "Alice"
    assert by_id[q_bob]["user_id"] == EXPECTED_BLOCKED_PLACEHOLDER
    assert by_id[q_bob]["user_email"] == "bob@demo.local"
    assert by_id[q_bob]["user_name"] == "Bob"
    assert by_id[q_carol]["user_id"] == "guest"
    assert by_id[q_carol]["user_email"] == "carol@demo.local"
    assert by_id[q_carol]["user_name"] == "Carol"
    assert by_id[q_dave]["user_id"] == "guest"
    assert by_id[q_dave]["user_email"] == "dave@demo.local"
    assert by_id[q_dave]["user_name"] == "Dave"
    assert by_id[q_safe_name]["user_email"] == EXPECTED_BLOCKED_PLACEHOLDER
    assert by_id[q_safe_name]["user_name"] == "Safe Name"
    assert by_id[q_redacted_name]["user_email"] == EXPECTED_BLOCKED_PLACEHOLDER
    assert by_id[q_redacted_name]["user_name"] == EXPECTED_BLOCKED_PLACEHOLDER

    assert [r["id"] for r in qlog.list_questions(user="alice@demo.local")] == [q_alice]
    assert [r["id"] for r in qlog.list_questions(user="bob@demo.local")] == [q_bob]
    assert [r["id"] for r in qlog.list_questions(user="carol@demo.local")] == [q_carol]
    assert [r["id"] for r in qlog.list_questions(user="dave@demo.local")] == [q_dave]
    for token in ("USR-10001", "USR-10002", "USR-10003", "USR-10004", "aramco", "BP Engineer"):
        assert not _dir_contains_text(db_dir, token)


def test_refused_planning_mode_classification_all_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Local or fallback unsupported plan (zero facts/tables, topic="analysis").
    assert (
        classify_planning_mode(
            explanation="local", decision="local", has_facts=False, has_tables=False, has_clarifications=False
        )
        == "refused"
    )
    # 2. Live or cached decider rejecting as unknown (decision="live"/"cached", zero facts/tables).
    assert (
        classify_planning_mode(
            explanation="local", decision="live", has_facts=False, has_tables=False, has_clarifications=False
        )
        == "refused"
    )
    assert (
        classify_planning_mode(
            explanation="local", decision="cached", has_facts=False, has_tables=False, has_clarifications=False
        )
        == "refused"
    )
    # 3. Live planner fallback with plan=None (explanation="fallback", zero facts/tables).
    assert (
        classify_planning_mode(
            explanation="fallback", decision="local", has_facts=False, has_tables=False, has_clarifications=False
        )
        == "refused"
    )
    # 4. Failed stored clarification choice (explanation="clarified", zero facts/tables/clarifications).
    assert (
        classify_planning_mode(
            explanation="clarified", decision="local", has_facts=False, has_tables=False, has_clarifications=False
        )
        == "refused"
    )
    # 5. Valid clarification prompt still logs as clarified; valid local/live answers keep their modes.
    assert (
        classify_planning_mode(
            explanation="local", decision="local", has_facts=False, has_tables=False, has_clarifications=True
        )
        == "clarified"
    )
    assert (
        classify_planning_mode(
            explanation="live", decision="live", has_facts=True, has_tables=False, has_clarifications=False
        )
        == "live"
    )
    assert (
        classify_planning_mode(
            explanation="local", decision="local", has_facts=False, has_tables=True, has_clarifications=False
        )
        == "local"
    )

    # HTTP checks for refused Ask the Twin responses logging mode="refused" and non-empty rejected_reason.
    db_dir = tmp_path / "question_log"
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    monkeypatch.delenv("PPC_OBSERVABLE_API_URL", raising=False)
    monkeypatch.delenv("DECIDER_API_KEY", raising=False)
    app = create_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="local",
        jwt_secret="test-jwt-secret",
        question_log_dir=db_dir,
    )
    app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)

    fake_refusals = [
        {
            "topic": "analysis",
            "turn": "t-unsup",
            "decision": "local",
            "explanation": "local",
            "limit": "Unsupported read.",
            "facts": [],
            "tables": [],
            "clarifications": [],
        },
        {
            "topic": "unknown",
            "turn": "t-decider",
            "decision": "live",
            "explanation": "local",
            "limit": "Decider declined.",
            "facts": [],
            "tables": [],
            "clarifications": [],
        },
        {
            "topic": "unknown",
            "turn": "t-fb",
            "decision": "local",
            "explanation": "fallback",
            "limit": "Planner fallback had no evidence.",
            "facts": [],
            "tables": [],
            "clarifications": [],
        },
        {
            "topic": "unknown",
            "turn": "t-clar",
            "decision": "local",
            "explanation": "clarified",
            "limit": "I could not run that stored option on the current plan.",
            "facts": [],
            "tables": [],
            "clarifications": [],
        },
        {
            "topic": "scope",
            "decision": "local",
            "explanation": "local",
            "limit": "No estimate basis is available for this role and date.",
            "facts": [],
        },
    ]

    with TestClient(app) as client:
        for idx, payload in enumerate(fake_refusals):
            target = "twin.app.investigate" if "turn" in payload else "twin.app.answer"
            body = {**BAY, "question": f"Refusal case {idx}"}
            if "turn" in payload:
                body["turn"] = ""
            with patch(target, return_value=payload):
                resp = client.post(PLANNING_PATH, json=body)
                assert resp.status_code == 200, resp.text

    rows = QuestionLog(db_dir=db_dir).list_questions(limit=20)
    assert len(rows) == 5
    for row in rows:
        assert row["mode"] == "refused"
        assert row["rejected_reason"]


def test_follows_edges_scoped_and_require_validated_turn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_dir = tmp_path / "question_log"
    qlog = QuestionLog(db_dir=db_dir)

    q_alice = qlog.record(
        exercise_id="EX-1",
        view="plot",
        panel="scope",
        as_of_month="T-0",
        shift=24,
        budget_usd=None,
        route="table",
        mode="local",
        row_count=1,
        latency_ms=5,
        rejected_reason=None,
        question_text="Alice first question",
        user_id="usr-alice",
        user_email="alice@demo.local",
        user_name="Alice",
        new_turn_token="turn-shared",
    )
    assert q_alice is not None

    # Different user with same turn token must NOT link to Alice's question.
    q_bob = qlog.record(
        exercise_id="EX-1",
        view="plot",
        panel="scope",
        as_of_month="T-0",
        shift=24,
        budget_usd=None,
        route="table",
        mode="local",
        row_count=1,
        latency_ms=5,
        rejected_reason=None,
        question_text="Bob question with Alice token",
        user_id="usr-bob",
        user_email="bob@demo.local",
        user_name="Bob",
        prev_turn_token="turn-shared",
    )
    # Same user, different exercise_id must NOT link either.
    q_other_ex = qlog.record(
        exercise_id="EX-2",
        view="plot",
        panel="scope",
        as_of_month="T-0",
        shift=24,
        budget_usd=None,
        route="table",
        mode="local",
        row_count=1,
        latency_ms=5,
        rejected_reason=None,
        question_text="Alice question in other exercise",
        user_id="usr-alice",
        user_email="alice@demo.local",
        user_name="Alice",
        prev_turn_token="turn-shared",
    )
    # Same user and exercise_id MUST link.
    q_alice_2 = qlog.record(
        exercise_id="EX-1",
        view="plot",
        panel="scope",
        as_of_month="T-0",
        shift=24,
        budget_usd=None,
        route="table",
        mode="local",
        row_count=1,
        latency_ms=5,
        rejected_reason=None,
        question_text="Alice valid follow-up",
        user_id="usr-alice",
        user_email="alice@demo.local",
        user_name="Alice",
        prev_turn_token="turn-shared",
    )
    assert q_bob and q_other_ex and q_alice_2
    by_id = {r["id"]: r for r in qlog.list_questions(limit=10)}
    assert by_id[q_bob]["follows_id"] is None
    assert by_id[q_other_ex]["follows_id"] is None
    assert by_id[q_alice_2]["follows_id"] == q_alice

    # HTTP test: selection-only brief (question="") carrying body.turn must NOT create a FOLLOWS edge,
    # and UnsafeModelInput raised before Threads.load must NOT create a FOLLOWS edge.
    http_db = tmp_path / "http_follows_log"
    secret = "test-jwt-secret"
    edge_secret = "test-edge-secret"
    monkeypatch.delenv("PPC_OBSERVABLE_API_URL", raising=False)

    class FakeIW:
        def list_memberships(self, exercise_id: str) -> list[dict]:
            return [
                {
                    "user_id": "usr-facilitator",
                    "email": "facilitator@demo.local",
                    "full_name": "A. Facilitator",
                    "role": "facilitator",
                    "is_global_admin": True,
                }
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
    with patch.object(AiClientConfig, "from_env", return_value=live_cfg):
        fake_iw = FakeIW()
        app = create_app(
            scenario_dir=REPO_ROOT / "data" / "scenario",
            auth_mode="exe",
            edge_auth_secret=edge_secret,
            impactweb_client=fake_iw,
            jwt_secret=secret,
            question_log_dir=http_db,
        )
        app.state.sync_engine.impactweb_client = None
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        app.state.sync_engine.impactweb_client = fake_iw
        with TestClient(app) as client:
            r1 = client.post(
                PLANNING_PATH,
                json={**BAY, "turn": "", "question": "How many active work requests?"},
                headers=admin_hdr,
            )
            assert r1.status_code == 200, r1.text
            turn1 = r1.json()["turn"]
            assert turn1

            # Selection-only brief with question="" carrying turn1.
            r_brief = client.post(PLANNING_PATH, json={**BAY, "turn": turn1, "question": ""}, headers=admin_hdr)
            assert r_brief.status_code == 200, r_brief.text

            # Live UnsafeModelInput raised before Threads.load carrying turn1.
            r_block = client.post(
                PLANNING_PATH,
                json={**BAY, "turn": turn1, "question": "Check ExxonMobil records", "use_live_ai": True},
                headers=admin_hdr,
            )
            assert r_block.status_code == 422

            rows = client.get(ADMIN_LOG_PATH, headers=admin_hdr).json()["questions"]
            assert len(rows) == 3
            assert all(r["follows_id"] is None for r in rows)


def test_run_relate_temp_file_cleanup_mkdir_guard_and_lock_retry(tmp_path: Path) -> None:
    db_dir = tmp_path / "nested" / "question_log"
    qlog = QuestionLog(db_dir=db_dir)

    tmp_root = Path(tempfile.gettempdir())
    before = set(tmp_root.glob("twin-qlog-*.json"))
    with patch("twin.question_log.json.dump", side_effect=OSError("ENOSPC")):
        res = qlog._run_relate("RETURN 1;", {"k": "v"}, read_only=False)
    after = set(tmp_root.glob("twin-qlog-*.json"))
    assert res is None
    assert after == before

    # mkdir failure inside _run_relate must degrade safely and return None.
    with patch.object(Path, "mkdir", side_effect=PermissionError("read-only fs")):
        res_mkdir = qlog._run_relate("RETURN 1;", {"k": "v"}, read_only=False)
    assert res_mkdir is None

    # Writer-lock exit code 5 retries and succeeds on next attempt.
    locked = subprocess.CompletedProcess(args=["relate"], returncode=5, stdout="", stderr="store locked")
    ok = subprocess.CompletedProcess(args=["relate"], returncode=0, stdout='{"ok": true}\n', stderr="")
    with patch("twin.question_log.subprocess.run", side_effect=[locked, ok]) as mock_run:
        with patch("twin.question_log.time.sleep"):
            proc = qlog._run_relate("RETURN true AS ok;", {"k": "v"}, read_only=False)
    assert proc is not None
    assert proc.returncode == 0
    assert mock_run.call_count == 2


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
        assert all(r["mode"] in EXPECTED_MODES for r in rows)

        # Follow-up link persisted between r1 and r2.
        q_r1 = next(r for r in rows if r["question_text"] == "How many active work requests?")
        q_r2 = next(r for r in rows if r["question_text"] == "How many are mandatory?")
        assert q_r1["tag"] == "E-5101C"
        assert q_r2["follows_id"] == q_r1["id"]

        # Both blocked questions redacted on disk.
        assert not _dir_contains_text(db_dir, "ExxonMobil")
        assert not _dir_contains_text(db_dir, "Baytown")
        blocked_rows = [r for r in rows if r["question_text"] == EXPECTED_BLOCKED_PLACEHOLDER]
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
            assert rows[0]["question_text"] == EXPECTED_BLOCKED_PLACEHOLDER
            assert rows[0]["rejected_reason"] == EXPECTED_BLOCKED_REASON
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


def test_issued_account_multiturn_all_four_views_and_graph_query(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end Ticket #117 verification across Plot, Clusters, P&ID, Plant graph, and Graph Query."""
    db_dir = tmp_path / "question_log"
    secret = "test-issued-jwt-secret"
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "false")
    monkeypatch.setenv("DISABLE_DEMO_LOGINS", "true")
    monkeypatch.delenv("PPC_OBSERVABLE_API_URL", raising=False)
    monkeypatch.delenv("DECIDER_API_KEY", raising=False)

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
                    "user_id": "usr-teammate-1",
                    "email": "teammate1@demo.local",
                    "full_name": "T. Teammate",
                    "role": "planner",
                    "is_global_admin": False,
                },
            ]

        def get_exercise(self, exercise_id: str) -> dict:
            return {"id": exercise_id, "allow_external_ai": True, "mode": "planning", "epoch": 1}

    live_cfg = AiClientConfig(
        api_key="fake-key",
        decider_url="https://ai.example.invalid/decisions",
        decider_model="fake-decider",
        chat_url="https://ai.example.invalid/chat",
        reason_model="fake-reason",
    )
    fake_iw = FakeIW()
    with patch.object(AiClientConfig, "from_env", return_value=live_cfg):
        app = create_app(
            scenario_dir=REPO_ROOT / "data" / "scenario",
            auth_mode="local",
            jwt_secret=secret,
            impactweb_client=fake_iw,
            question_log_dir=db_dir,
        )
        app.state.sync_engine.impactweb_client = None
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        app.state.sync_engine.impactweb_client = fake_iw

        admin_hdr = {"Authorization": f"Bearer {_make_jwt('usr-facilitator', 'facilitator@demo.local', secret)}"}
        issued_hdr = {"Authorization": f"Bearer {_make_jwt('usr-teammate-1', 'teammate1@demo.local', secret)}"}

        with TestClient(app) as client:
            # Anonymous caller is rejected in private Issued Account mode.
            anon = client.post(
                PLANNING_PATH,
                json={"exercise_id": "EX-DEMO", "view": "plot", "panel": "scope", "question": "How many active work requests?"},
            )
            assert anon.status_code == 401

            # 1. Plot plan: multi-turn chain with tag E-5101C; verify non-admin Issued Account gets live_access='available'.
            p1 = client.post(
                PLANNING_PATH,
                json={"exercise_id": "EX-DEMO", "view": "plot", "panel": "scope", "tag": "E-5101C", "turn": "", "question": "How many active work requests?"},
                headers=issued_hdr,
            )
            assert p1.status_code == 200, p1.text
            assert p1.json()["live_access"] == "available"
            p1_turn = p1.json().get("turn")
            assert p1_turn
            p2 = client.post(
                PLANNING_PATH,
                json={"exercise_id": "EX-DEMO", "view": "plot", "panel": "scope", "tag": "E-5101C", "turn": p1_turn, "question": "How many are mandatory?"},
                headers=issued_hdr,
            )
            assert p2.status_code == 200, p2.text
            assert p2.json()["tables"][0]["rows"]

            # 2. Clusters and cut line: unit-wide with budget_usd (no tag).
            c1 = client.post(
                PLANNING_PATH,
                json={"exercise_id": "EX-DEMO", "view": "clusters", "panel": "scope", "budget_usd": 20_000_000, "turn": "", "question": "Show shared setups by kind"},
                headers=issued_hdr,
            )
            assert c1.status_code == 200, c1.text

            # 3. P&ID: sheet + envelope + optional tag.
            pid1 = client.post(
                PLANNING_PATH,
                json={"exercise_id": "EX-DEMO", "view": "pid", "panel": "pack", "sheet": "510-PID-002", "envelope": "ENV-510-02", "tag": "E-5101B", "turn": "", "question": "Which equipment is on this sheet?"},
                headers=issued_hdr,
            )
            assert pid1.status_code == 200, pid1.text

            # 4. Plant graph: Ask the Twin with envelope context.
            g1 = client.post(
                PLANNING_PATH,
                json={"exercise_id": "EX-DEMO", "view": "graph", "panel": "scope", "envelope": "ENV-510-01", "turn": "", "question": "Which equipment is in this envelope?"},
                headers=issued_hdr,
            )
            assert g1.status_code == 200, g1.text

            # 5. Graph Query run under the same Issued Account.
            gq = client.post(
                GRAPH_QUERY_PATH,
                json={"exercise_id": "EX-DEMO", "question": "Show all boundary valves on ENV-510-02", "allow_external_ai": False, "allow_local_fallback": True},
                headers=issued_hdr,
            )
            assert gq.status_code == 200, gq.text
            assert gq.json()["validated"] is True

            # 6. Non-synthetic blocked input redacted on disk.
            blocked = client.post(
                PLANNING_PATH,
                json={"exercise_id": "EX-DEMO", "view": "plot", "panel": "scope", "tag": "E-5101C", "question": "Compare with ExxonMobil Baytown"},
                headers=issued_hdr,
            )
            assert blocked.status_code == 200, blocked.text

            # Non-admin Issued Account receives HTTP 403 on admin question log.
            assert client.get(ADMIN_LOG_PATH, headers=issued_hdr).status_code == 403

            # Admin sees all 7 entries attributed to the Issued Account.
            log_resp = client.get(ADMIN_LOG_PATH, params={"user": "usr-teammate-1"}, headers=admin_hdr)
            assert log_resp.status_code == 200, log_resp.text
            rows = log_resp.json()["questions"]
            assert len(rows) == 7
            assert all(r["user_id"] == "usr-teammate-1" for r in rows)
            assert all(r["user_email"] == "teammate1@demo.local" for r in rows)

            by_text = {r["question_text"]: r for r in rows}
            row_p1 = by_text["How many active work requests?"]
            row_p2 = by_text["How many are mandatory?"]
            row_c1 = by_text["Show shared setups by kind"]
            row_pid1 = by_text["Which equipment is on this sheet?"]
            row_g1 = by_text["Which equipment is in this envelope?"]
            row_gq = by_text["Show all boundary valves on ENV-510-02"]
            row_blocked = by_text[EXPECTED_BLOCKED_PLACEHOLDER]

            # Every legitimate turn succeeded locally with non-zero rows/facts (not HTTP 200 refusals).
            for rec in (row_p1, row_p2, row_c1, row_pid1, row_g1, row_gq):
                assert rec["mode"] == "local", rec
                assert rec["row_count"] > 0, rec

            # Per-row view attribution (g1 is NOT masked by graph_query).
            assert row_p1["view"] == "plot" and row_p1["tag"] == "E-5101C"
            assert row_p2["view"] == "plot" and row_p2["tag"] == "E-5101C"
            assert row_p2["follows_id"] == row_p1["id"]
            assert row_c1["view"] == "clusters" and row_c1["tag"] is None and row_c1["budget_usd"] == 20_000_000
            assert row_pid1["view"] == "pid" and row_pid1["tag"] == "E-5101B"
            assert row_g1["view"] == "graph" and row_g1["route"] != "graph_query" and row_g1["tag"] is None
            assert row_gq["view"] == "graph" and row_gq["route"] == "graph_query"

            # Verify non-synthetic text and reason are redacted both in API response and on disk.
            assert row_blocked["mode"] == "refused"
            assert row_blocked["rejected_reason"] == EXPECTED_BLOCKED_REASON
            assert not _dir_contains_text(db_dir, "ExxonMobil")
            assert not _dir_contains_text(db_dir, "Baytown")

            # Verify actual graph edges directly in the Relate store.
            edges = _read_relate_jsonl(
                db_dir,
                "MATCH (u:User)-[:ASKED]->(q:Question) "
                "OPTIONAL MATCH (q)-[:ABOUT_TAG]->(eq:Equipment) "
                "OPTIONAL MATCH (q)-[:FOLLOWS]->(prev:Question) "
                "RETURN q.id AS id, u.id AS user_id, eq.tag AS tag, prev.id AS follows_id;",
            )
            assert len(edges) == 7
            edge_by_id = {e["id"]: e for e in edges}
            assert len(edge_by_id) == 7
            assert edge_by_id[row_p1["id"]]["tag"] == "E-5101C"
            assert edge_by_id[row_p2["id"]]["follows_id"] == row_p1["id"]
            assert edge_by_id[row_pid1["id"]]["tag"] == "E-5101B"
            assert all(e["user_id"] == "usr-teammate-1" for e in edge_by_id.values())


def test_lock_retry_exhaustion_returns_none_cleanly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Writer-lock exit 5 retries exactly 5 times with backoff then returns None without caching turn."""
    from subprocess import CompletedProcess

    qlog = QuestionLog(tmp_path / "question_log")
    attempts: list[int] = []
    sleeps: list[float] = []

    def fake_run(*args, **kwargs):
        attempts.append(1)
        return CompletedProcess(args[0], returncode=5, stdout="", stderr="database locked")

    monkeypatch.setattr("twin.question_log.shutil.which", lambda _name: "/usr/local/bin/relate")
    monkeypatch.setattr("twin.question_log.subprocess.run", fake_run)
    monkeypatch.setattr("twin.question_log.time.sleep", lambda s: sleeps.append(round(s, 2)))
    result = qlog.record(
        exercise_id="EX-DEMO",
        view="plot",
        panel="scope",
        as_of_month="T-0",
        shift=24,
        budget_usd=None,
        route="table",
        mode="local",
        row_count=1,
        latency_ms=5,
        rejected_reason=None,
        question_text="How many active work requests?",
        user_id="usr-1",
        user_email="u1@demo.local",
        user_name="U One",
        new_turn_token="turn-exhaust",
    )
    assert result is None
    assert len(attempts) == 5
    assert sleeps == [0.1, 0.2, 0.3, 0.4]
    assert not qlog._turn_to_question_id
