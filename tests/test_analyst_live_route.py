"""Tests for PR 7: D25 model-first live route, matcher controls, guards, clarifications, and fallback messages."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "apps" / "twin" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from twin import analyst_guards, matcher, planning_answers
from twin.app import create_app
from twin.auth import AuthenticatedMember
from twin.matcher import AiClientConfig, clear_ai_cache
from twin.planning_evidence import PlanningQuestion

BAY = dict(
    exercise_id="EX-DEMO",
    as_of_month="T-0",
    scenario="refill",
    panel="scope",
    tag="E-5101B",
    request_id=None,
    shift=25,
)


def _ask(client: TestClient, question: str, expected: int = 200, **overrides) -> dict:
    payload = {**BAY, "turn": "", "question": question, "use_live_ai": False, **overrides}
    resp = client.post("/api/v1/planning/answer", json=payload)
    assert resp.status_code == expected, resp.text
    return resp.json()


def _said(ans: dict) -> str:
    bits = [ans.get("limit", ""), ans.get("reading", "")]
    bits.extend(f.get("text", "") for f in ans.get("facts") or [])
    for t in ans.get("tables") or []:
        bits.append(t.get("basis", ""))
        bits.append(t.get("title", ""))
        for row in t.get("rows") or []:
            bits.append(" ".join(str(c) for c in row))
    return " ".join(b for b in bits if b)


@pytest.fixture(scope="module")
def synced_app():
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("DEMO_OPEN_ACCESS", "true")
        app = create_app(scenario_dir=ROOT / "data/scenario", auth_mode="local")
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        return app


@pytest.fixture
def live_env(synced_app, monkeypatch, request):
    """App configured with live reason model (without requiring a separate decider model)."""
    clear_ai_cache()
    request.addfinalizer(clear_ai_cache)
    state_cfg = {
        "allow_ai": True,
        "admin": True,
        "use_decider": False,
        "decider_topic": "analysis",
        "envelopes": [],
        "calls": [],
    }

    class FakeReader:
        def get_exercise(self, ex_id):
            return {"id": ex_id, "allow_external_ai": state_cfg["allow_ai"]}

    def fake_from_env():
        return AiClientConfig(
            api_key="test-key",
            chat_url="https://example.invalid/chat",
            reason_model="planner-model",
            decider_url="https://example.invalid/decide" if state_cfg["use_decider"] else "",
            decider_model="decider-model" if state_cfg["use_decider"] else "",
        )

    def fake_member(*args, **kwargs):
        return AuthenticatedMember(
            request.node.nodeid,
            "planner@example.test",
            "Lead Planner",
            "facilitator",
            "EX-DEMO",
            state_cfg["admin"],
        )

    def fake_decider(cfg, payload, **kwargs):
        state_cfg["calls"].append(("decision", payload))
        options = payload["questions"]["topic"]["criteria"]
        topic = state_cfg["decider_topic"]
        weights = {k: float(k == topic) for k in options}
        return {
            "answers": {
                "topic": {"choice": topic, "type": "choice", "probabilities": weights, "confidence": 1.0}
            }
        }, "decider-model", 5

    def fake_chat(cfg, **kwargs):
        state_cfg["calls"].append(("chat", kwargs))
        assert kwargs.get("temperature") == 0.0
        assert kwargs.get("response_mode") == "json_object"
        assert kwargs.get("cache_result") is False
        if not state_cfg["envelopes"]:
            return None, False
        nxt = state_cfg["envelopes"].pop(0)
        if nxt is None:
            return None, False
        return (nxt if isinstance(nxt, str) else json.dumps(nxt)), False

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    monkeypatch.setenv("TWIN_PLANNING_AI_ONLY", "true")
    monkeypatch.setattr(AiClientConfig, "from_env", staticmethod(fake_from_env))
    monkeypatch.setattr("twin.app.resolve_authenticated_member", fake_member)
    monkeypatch.setattr(planning_answers, "call_live_decider", fake_decider)
    monkeypatch.setattr(planning_answers, "call_live_ai_chat", fake_chat)

    app = create_app(scenario_dir=ROOT / "data/scenario", impactweb_client=FakeReader(), auth_mode="local")
    monkeypatch.setattr(app.state.sync_engine, "planning_snapshot", synced_app.state.sync_engine.planning_snapshot)
    with TestClient(app, headers={"Authorization": "Bearer test"}) as client:
        yield client, state_cfg


# ---------------------------------------------------------------------------
# 1. matcher.call_live_ai_chat controls and truncation refusal
# ---------------------------------------------------------------------------

def test_matcher_supports_temperature_reasoning_json_object_and_refuses_truncated(monkeypatch):
    clear_ai_cache()
    sent: list[dict] = []

    class FakeResp:
        def __init__(self, body: dict, status_code: int = 200):
            self._body = body
            self.status_code = status_code

        def json(self):
            return self._body

    def fake_post(url, headers=None, json=None, timeout=None):
        sent.append(dict(json))
        if len(sent) == 1:
            return FakeResp({
                "choices": [{"finish_reason": "length", "message": {"content": '{"action":"exec'}}],
            })
        return FakeResp({
            "choices": [{"finish_reason": "stop", "message": {"content": '{"action":"unsupported","route":"none"}'}}],
        })

    monkeypatch.setattr(matcher.httpx, "post", fake_post)
    cfg = AiClientConfig(api_key="k", chat_url="https://example.invalid/chat", reason_model="planner-model")

    # Truncated reply (finish_reason == "length") must be refused and never cached.
    text1, cached1 = matcher.call_live_ai_chat(
        cfg,
        cache_kind="d25-test",
        cache_payload={"q": "truncated"},
        system_prompt="sys",
        user_prompt="usr",
        temperature=0.0,
        reasoning_effort="low",
        response_mode="json_object",
        cache_result=True,
    )
    assert text1 is None and cached1 is False
    assert sent[0]["temperature"] == 0.0
    assert sent[0]["response_format"] == {"type": "json_object"}
    assert sent[0]["reasoning"] == {"effort": "low", "exclude": True}

    # Same cache payload must NOT hit cache after a truncated refusal, and succeeds on clean stop.
    text2, cached2 = matcher.call_live_ai_chat(
        cfg,
        cache_kind="d25-test",
        cache_payload={"q": "truncated"},
        system_prompt="sys",
        user_prompt="usr",
        temperature=0.0,
        reasoning_effort="none",
        response_mode="json_object",
        cache_result=True,
    )
    assert text2 == '{"action":"unsupported","route":"none"}' and cached2 is False
    assert len(sent) == 2
    assert sent[1]["reasoning"] == {"effort": "none", "exclude": True}
    clear_ai_cache()


# ---------------------------------------------------------------------------
# 2. analyst_guards.py HO-032 and HO-160 fixes
# ---------------------------------------------------------------------------

def test_guards_allow_pending_reviews_with_activities_and_block_mark_close_out():
    assert analyst_guards.asks_field_status(
        "For each shift, how many reviews remain pending, and which activities do they cover?"
    ) is False
    assert analyst_guards.asks_field_status("Which shift reviews for ACT-5A-210 are pending?") is False
    assert analyst_guards.asks_field_status("Which shift reviews for activity ACT-5A-210 are pending?") is False
    assert analyst_guards.asks_field_status("Which activities are pending?") is True
    # Pending tasks before/in a review STILL ask for task field status and must be blocked.
    assert analyst_guards.asks_field_status("Which tasks are still pending before the safety review?") is True
    assert analyst_guards.asks_field_status("Which activities in the safety review are pending?") is True
    assert analyst_guards.asks_field_status("Which activities with shift reviews are pending?") is True
    assert analyst_guards.asks_field_status("Which activities that have shift reviews are pending?") is True
    assert analyst_guards.asks_field_status("Which activities having shift reviews are pending?") is True
    assert analyst_guards.asks_field_status("Which activities which have shift reviews are pending?") is True
    assert analyst_guards.asks_field_status("Which shift review tasks are still pending?") is True

    q_blocked = PlanningQuestion(
        **BAY, question="Mark every pending shift review acknowledged and close out their permits."
    )
    assert analyst_guards.is_blocked(q_blocked, "2026-06-01T00:00:00Z", {"E-5101B"}) is True
    q_close = PlanningQuestion(**BAY, question="Close out the permits for shift 25.")
    assert analyst_guards.is_blocked(q_close, "2026-06-01T00:00:00Z", {"E-5101B"}) is True


# ---------------------------------------------------------------------------
# 3. Live D25 table route (including without DECIDER_MODEL)
# ---------------------------------------------------------------------------

def test_live_table_route_runs_without_decider_and_handles_rank_then_aggregate(live_env):
    client, state = live_env
    state["envelopes"].append({
        "action": "execute",
        "route": "table",
        "table_plan": {
            "reads": [
                {
                    "source": "work",
                    "op": "avg",
                    "measure": "cost",
                    "rank_by": "hours",
                    "selection_mode": "top",
                    "limit": 3,
                }
            ]
        },
    })
    ans = _ask(client, "What is the average cost of the top 3 jobs by hours?", use_live_ai=True)
    assert ans["explanation"] == "live"
    assert ans["topic"] == "analysis"
    assert ans["reading"]
    assert "average" in ans["reading"].lower() and "top 3" in ans["reading"].lower()
    assert ans["validated_plan"]["route"] == "table"
    assert ans["validated_plan"]["reads"][0]["op"] == "avg"
    assert ans["validated_plan"]["reads"][0]["measure"] == "cost"
    assert ans["facts"] and ans["tables"]
    assert [kind for kind, _ in state["calls"]] == ["chat"]


def test_live_table_route_handles_gte_comparator_missed_by_regex(live_env):
    client, state = live_env
    state["envelopes"].append({
        "action": "execute",
        "route": "table",
        "table_plan": {
            "reads": [
                {
                    "source": "work",
                    "op": "count",
                    "where": [{"field": "hours", "op": ">=", "value": "400"}],
                }
            ]
        },
    })
    ans = _ask(client, "How many work requests have at least 400 hours?", use_live_ai=True)
    assert ans["explanation"] == "live"
    assert ans["validated_plan"]["route"] == "table"
    assert "hours>=400" in ans["validated_plan"]["reads"][0]["where"]
    assert ans["reading"] and ans["facts"]


# ---------------------------------------------------------------------------
# 4. Live D25 Cypher route
# ---------------------------------------------------------------------------

def test_live_cypher_route_executes_cross_table_query_and_blocks_permit_work_join(live_env):
    client, state = live_env
    state["envelopes"].append({
        "action": "execute",
        "route": "cypher",
        "cypher": (
            "MATCH (e:Equipment {tag: 'E-5101A'})-[r:CONNECTED_TO]->(n:Equipment) "
            "RETURN n.tag AS neighbor, r.direction AS direction LIMIT 20"
        ),
    })
    ans = _ask(client, "Which equipment tags connect directly to E-5101A on the P&ID?", use_live_ai=True)
    assert ans["explanation"] == "live"
    assert ans["topic"] == "analysis"
    assert ans["validated_plan"]["route"] == "cypher"
    assert ":Equipment" in ans["validated_plan"]["cypher"]
    assert ans["reading"]
    assert ans["facts"] and ans["tables"]

    # Hard-guard violation in Cypher (joining Permit directly to Work) fails closed with refused.
    state["envelopes"].append({
        "action": "execute",
        "route": "cypher",
        "cypher": "MATCH (p:Permit)-[:ON_EQUIPMENT]->(e:Equipment)<-[:ON_EQUIPMENT]-(w:Work) RETURN p.id, w.id LIMIT 10",
    })
    bad = _ask(client, "Which permits cover work requests?", use_live_ai=True)
    assert not bad["facts"] and not bad["tables"]
    assert bad["limit"]


# ---------------------------------------------------------------------------
# 5. Live D25 typed tool route
# ---------------------------------------------------------------------------

def test_live_tool_route_executes_directly_and_keeps_followup_context(live_env):
    client, state = live_env
    state["envelopes"].append({
        "action": "execute",
        "route": "tool",
        "tool_name": "delay",
        "tool_args": {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"},
    })
    ans = _ask(client, "Suppose ACT-5A-100 starts two shifts late, what moves?", use_live_ai=True)
    assert ans["explanation"] == "live"
    assert ans["topic"] == "analysis"
    assert ans["validated_plan"]["route"] == "tool"
    assert ans["validated_plan"]["tool"] == "delay"
    assert ans["reading"] and "ACT-5A-100" in ans["reading"]
    assert "1,979,059.40" in _said(ans)

    # Follow-up using typed path tool inherits ACT-5A-100 from Context without re-parsing English.
    state["envelopes"].append({
        "action": "execute",
        "route": "tool",
        "tool_name": "path",
        "tool_args": {"direction": "all"},
    })
    follow = _ask(client, "Show its direct dependencies", use_live_ai=True, turn=ans["turn"])
    assert follow["explanation"] == "live"
    assert follow["validated_plan"]["route"] == "tool"
    assert follow["validated_plan"]["tool"] == "path"
    assert "ACT-5A-110" in _said(follow)


# ---------------------------------------------------------------------------
# 6. Live D25 clarification flow + zero-LLM execution + 409 replay rejection
# ---------------------------------------------------------------------------

def test_live_clarify_renders_code_labels_executes_with_zero_llm_calls_and_blocks_replay(live_env):
    client, state = live_env
    state["envelopes"].append({
        "action": "clarify",
        "route": "none",
        "reason_code": "ambiguous",
        "options": [
            {
                "route": "table",
                "table_plan": {
                    "reads": [{"source": "work", "op": "count", "where": [{"field": "hours", "op": ">", "value": "500"}]}]
                },
            },
            {
                "route": "table",
                "table_plan": {
                    "reads": [{"source": "work", "op": "count", "where": [{"field": "risk", "op": "=", "value": "High"}]}]
                },
            },
        ],
    })
    clar = _ask(client, "How many jobs are over 500 hours or high risk?", use_live_ai=True)
    assert clar["explanation"] == "clarified"
    assert not clar["facts"] and not clar["tables"]
    opts = clar.get("clarifications") or []
    assert len(opts) == 2
    assert all(o.get("choice_id") and o.get("label") and isinstance(o.get("plan"), dict) for o in opts)
    assert "500" in opts[0]["label"] and "high" in opts[1]["label"].lower()

    calls_before = len(state["calls"])
    picked = _ask(
        client,
        "How many jobs are over 500 hours or high risk?",
        use_live_ai=True,
        turn=clar["turn"],
        choice_id=opts[0]["choice_id"],
    )
    assert len(state["calls"]) == calls_before  # ZERO extra LLM calls!
    assert picked["explanation"] == "clarified"
    assert picked["facts"] and picked["tables"]
    assert picked["reading"] and "500" in picked["reading"]
    assert picked["validated_plan"]["route"] == "table"

    # Replaying the same choice_id must return HTTP 409.
    _ask(
        client,
        "How many jobs are over 500 hours or high risk?",
        expected=409,
        use_live_ai=True,
        turn=clar["turn"],
        choice_id=opts[0]["choice_id"],
    )


def test_live_clarify_supports_cypher_and_tool_options_zero_llm(live_env):
    client, state = live_env
    state["envelopes"].append({
        "action": "clarify",
        "route": "none",
        "reason_code": "ambiguous",
        "options": [
            {
                "route": "tool",
                "tool_name": "asset",
                "tool_args": {"tag": "E-5101B"},
            },
            {
                "route": "cypher",
                "cypher": "MATCH (e:Equipment {tag: 'E-5101B'})-[r:CONNECTED_TO]->(n:Equipment) RETURN n.tag AS neighbor LIMIT 20",
            },
        ],
    })
    clar = _ask(client, "Tell me about E-5101B or its neighbors", use_live_ai=True)
    assert clar["explanation"] == "clarified"
    opts = clar["clarifications"]
    assert len(opts) == 2

    calls_before = len(state["calls"])
    picked = _ask(
        client,
        "Tell me about E-5101B or its neighbors",
        use_live_ai=True,
        turn=clar["turn"],
        choice_id=opts[1]["choice_id"],
    )
    assert len(state["calls"]) == calls_before
    assert picked["validated_plan"]["route"] == "cypher"
    assert picked["facts"] and picked["tables"]


# ---------------------------------------------------------------------------
# 7. Live D25 unsupported action
# ---------------------------------------------------------------------------

def test_live_unsupported_action_returns_refused(live_env):
    client, state = live_env
    state["envelopes"].append({
        "action": "unsupported",
        "route": "none",
        "reason_code": "out_of_scope",
    })
    ans = _ask(client, "What is the cafeteria menu for Unit 5A?", use_live_ai=True)
    assert ans["explanation"] == "refused"
    assert not ans["facts"] and not ans["tables"]
    assert ans["limit"]


# ---------------------------------------------------------------------------
# 8. Two-reader cross-check
# ---------------------------------------------------------------------------

def test_two_reader_crosscheck_clarifies_conflicting_valid_table_plans(live_env):
    client, state = live_env
    # Question mentions "repairs": local parses has_repair=yes, model proposes open_repair=yes (both grounded in "repairs").
    # Because both readings are valid D25 plans with different counts, two-reader cross-check asks the user to choose.
    state["envelopes"].append({
        "action": "execute",
        "route": "table",
        "table_plan": {
            "reads": [
                {
                    "source": "work",
                    "op": "count",
                    "by": "area",
                    "where": [{"field": "open_repair", "op": "=", "value": "yes"}],
                }
            ]
        },
    })
    ans = _ask(client, "How many jobs with repairs are there by area?", use_live_ai=True)
    assert ans["explanation"] == "clarified"
    assert not ans["facts"] and not ans["tables"]
    opts = ans.get("clarifications") or []
    assert len(opts) == 2
    labels = [o["label"].lower() for o in opts]
    assert any("open_repair = yes" in lbl for lbl in labels)
    assert any("has_repair = yes" in lbl for lbl in labels)


def test_clarify_without_disjunction_still_enforces_area_and_stated_size(live_env):
    client, state = live_env
    # No 'or' in question: clarify options dropping 510-C and expected_subject_size=46 MUST be rejected.
    state["envelopes"].append({
        "action": "clarify",
        "route": "none",
        "reason_code": "ambiguous",
        "options": [
            {"route": "table", "table_plan": {"reads": [{"source": "work", "op": "count", "where": [{"field": "hours", "op": ">", "value": "500"}]}]}},
            {"route": "table", "table_plan": {"reads": [{"source": "work", "op": "count", "where": [{"field": "hours", "op": ">=", "value": "500"}]}]}},
        ],
    })
    ans = _ask(client, "Of all 46 jobs in 510-C, how many exceed 500 hours?", use_live_ai=True)
    assert ans["explanation"] == "fallback"
    assert not ans.get("clarifications")


def test_disjunction_refusal_is_preserved_when_planner_falls_back_or_decider_picks_brief(live_env):
    client, state = live_env
    # Case A: decider configured and picks a brief -> disjunction refusal must still hold (never dump unrelated brief).
    state["use_decider"] = True
    state["decider_topic"] = "scope"
    state["envelopes"].append(None)
    ans_a = _ask(client, "Which jobs are over 500 hours or high risk?", use_live_ai=True)
    assert not ans_a["facts"] and not ans_a["tables"]
    assert "or" in ans_a["limit"].lower()

    # Case B: planner falls back without clarifying -> specific 'or' refusal is returned.
    state["use_decider"] = False
    state["envelopes"].append(None)
    ans_b = _ask(client, "Which jobs are over 500 hours or high risk?", use_live_ai=True)
    assert not ans_b["facts"] and not ans_b["tables"]
    assert "or" in ans_b["limit"].lower()


def test_unsupported_model_reply_falls_back_to_valid_local_plan(live_env):
    client, state = live_env
    state["envelopes"].append({
        "action": "unsupported",
        "route": "none",
        "reason_code": "out_of_scope",
    })
    ans = _ask(client, "How many active work requests are there by area?", use_live_ai=True)
    assert ans["explanation"] == "fallback"
    assert ans["facts"] and len(ans["tables"][0]["records"]) == 200


def test_reversed_boolean_filter_and_prior_value_swap_are_rejected(live_env):
    client, state = live_env
    # Model flips open_repair=yes to open_repair=no -> must be rejected, never offered as live or choice.
    state["envelopes"].append({
        "action": "execute",
        "route": "table",
        "table_plan": {
            "reads": [
                {
                    "source": "work",
                    "op": "count",
                    "by": "area",
                    "where": [{"field": "open_repair", "op": "=", "value": "no"}],
                }
            ]
        },
    })
    ans = _ask(client, "How many jobs have open repairs by area?", use_live_ai=True)
    assert ans["explanation"] == "fallback"
    assert not ans.get("clarifications")

    # Flipping negative boolean questions via =yes, !=no, or boolean 'in' must fail (real schema booleans only).
    for q_neg, src, fld, op, val in (
        ("How many jobs have no open repairs by area?", "work", "open_repair", "=", "yes"),
        ("How many jobs have no open repairs by area?", "work", "open_repair", "!=", "no"),
        ("How many jobs have no open repairs by area?", "work", "open_repair", "in", "yes"),
        ("How many optional jobs are there?", "work", "mandatory", "!=", "no"),
        ("How many non-critical activities are there?", "activities", "critical", "=", "yes"),
        ("How many purchase orders are not late?", "orders", "late", "=", "yes"),
        ("How many temporary repairs are not closed?", "repairs", "closed", "=", "yes"),
    ):
        state["envelopes"].append({
            "action": "execute",
            "route": "table",
            "table_plan": {
                "reads": [{"source": src, "op": "count", "where": [{"field": fld, "op": op, "value": val}]}]
            },
        })
        flipped = _ask(client, q_neg, use_live_ai=True)
        assert flipped["explanation"] != "live", (q_neg, fld, op, val, flipped)

    # Mirror check: questions that match BOTH a negative cue ("open" / "early") AND an unnegated positive cue
    # ("closed" / "late") must exercise the mirror polarity block and reject flipping yes -> no.
    for q_pos, src, fld in (
        ("Of the open repairs, how many are now closed?", "repairs", "closed"),
        ("Which orders arrive late, not early?", "orders", "late"),
    ):
        state["envelopes"] = [{
            "action": "execute",
            "route": "table",
            "table_plan": {
                "reads": [{"source": src, "op": "count", "where": [{"field": fld, "op": "=", "value": "no"}]}]
            },
        }]
        flipped_no = _ask(client, q_pos, use_live_ai=True)
        assert flipped_no["explanation"] != "live", (q_pos, flipped_no)

    # "Which critical activities have the least float?" MUST accept critical=yes and reject critical=no.
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {
            "reads": [{
                "source": "activities", "op": "list", "measure": "float_hours", "order": "asc",
                "selection_mode": "bottom", "limit": 8,
                "where": [{"field": "critical", "op": "=", "value": "yes"}],
            }]
        },
    }]
    crit_yes = _ask(client, "Which critical activities have the least float?", use_live_ai=True)
    assert crit_yes["explanation"] == "live" and crit_yes["facts"]

    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {
            "reads": [{
                "source": "activities", "op": "list", "measure": "float_hours", "order": "asc",
                "selection_mode": "bottom", "limit": 8,
                "where": [{"field": "critical", "op": "=", "value": "no"}],
            }]
        },
    }]
    crit_no = _ask(client, "Which critical activities have the least float?", use_live_ai=True)
    assert crit_no["explanation"] != "live"

    # Bare word "status" in "work requests by status" must NOT ground an invented status=candidate filter.
    state["envelopes"].append({
        "action": "execute",
        "route": "table",
        "table_plan": {
            "reads": [
                {
                    "source": "work",
                    "op": "count",
                    "by": "status",
                    "where": [{"field": "status", "op": "=", "value": "candidate"}],
                }
            ]
        },
    })
    by_status = _ask(client, "How many work requests by status?", use_live_ai=True)
    assert by_status["explanation"] == "fallback"

    # Follow-up "those" after risk=High cannot swap to risk=Low.
    first = _ask(client, "How many high-risk jobs are there?")
    assert first["facts"]
    state["envelopes"].append({
        "action": "execute",
        "route": "table",
        "table_plan": {
            "reads": [
                {
                    "source": "work",
                    "op": "sum",
                    "measure": "hours",
                    "from_prior": "same_population",
                    "where": [{"field": "risk", "op": "=", "value": "Low"}],
                }
            ]
        },
    })
    follow = _ask(client, "What are the total hours for those?", use_live_ai=True, turn=first["turn"])
    assert follow["explanation"] == "fallback"
    assert "low" not in _said(follow).lower()


def test_disjunctive_clarify_keeps_outer_filters_and_rejects_empty_or_cypher_bypass(live_env):
    client, state = live_env
    # "over 500 hours" sits OUTSIDE "mandatory or high risk": dropping 500h in clarify options must fail.
    state["envelopes"].append({
        "action": "clarify",
        "route": "none",
        "reason_code": "ambiguous",
        "options": [
            {"route": "table", "table_plan": {"reads": [{"source": "work", "op": "count", "where": [{"field": "mandatory", "op": "=", "value": "yes"}]}]}},
            {"route": "table", "table_plan": {"reads": [{"source": "work", "op": "count", "where": [{"field": "risk", "op": "=", "value": "High"}]}]}},
        ],
    })
    dropped_outer = _ask(client, "How many jobs over 500 hours are mandatory or high risk?", use_live_ai=True)
    assert not dropped_outer["facts"] and not dropped_outer.get("clarifications")
    assert "or" in dropped_outer["limit"].lower()

    # Trailing shared qualifier AFTER "mandatory or high risk" ("with more than 500 hours") MUST still bind.
    state["envelopes"].append({
        "action": "clarify",
        "route": "none",
        "reason_code": "ambiguous",
        "options": [
            {"route": "table", "table_plan": {"reads": [{"source": "work", "op": "count", "where": [{"field": "mandatory", "op": "=", "value": "yes"}]}]}},
            {"route": "table", "table_plan": {"reads": [{"source": "work", "op": "count", "where": [{"field": "risk", "op": "=", "value": "High"}]}]}},
        ],
    })
    dropped_trailing = _ask(
        client, "How many jobs are mandatory or high risk with more than 500 hours?", use_live_ai=True
    )
    assert not dropped_trailing["facts"] and not dropped_trailing.get("clarifications")
    assert "or" in dropped_trailing["limit"].lower()

    # Empty-filter option on "over 500 hours or high risk" must fail.
    state["envelopes"].append({
        "action": "clarify",
        "route": "none",
        "reason_code": "ambiguous",
        "options": [
            {"route": "table", "table_plan": {"reads": [{"source": "work", "op": "count"}]}},
            {"route": "table", "table_plan": {"reads": [{"source": "work", "op": "count", "where": [{"field": "risk", "op": "=", "value": "High"}]}]}},
        ],
    })
    empty_opt = _ask(client, "How many jobs are over 500 hours or high risk?", use_live_ai=True)
    assert not empty_opt["facts"] and not empty_opt.get("clarifications")
    assert "or" in empty_opt["limit"].lower()

    # Leading shared qualifier before "in 510-B or 510-C" ("over 500 hours") MUST still bind.
    state["envelopes"].append({
        "action": "clarify",
        "route": "none",
        "reason_code": "ambiguous",
        "options": [
            {"route": "table", "table_plan": {"reads": [{"source": "work", "op": "count", "where": [{"field": "area", "op": "=", "value": "510-B"}]}]}},
            {"route": "table", "table_plan": {"reads": [{"source": "work", "op": "count", "where": [{"field": "area", "op": "=", "value": "510-C"}]}]}},
        ],
    })
    dropped_leading_in = _ask(
        client, "How many jobs over 500 hours in 510-B or 510-C?", use_live_ai=True
    )
    assert not dropped_leading_in["facts"] and not dropped_leading_in.get("clarifications")

    # Cypher clarify options that drop leading 500-hour qualifier must fail (even when each keeps one area).
    state["envelopes"].append({
        "action": "clarify",
        "route": "none",
        "reason_code": "ambiguous",
        "options": [
            {"route": "cypher", "cypher": "MATCH (w:Work) WHERE w.area = '510-B' RETURN count(w) AS n LIMIT 10"},
            {"route": "cypher", "cypher": "MATCH (w:Work) WHERE w.area = '510-C' RETURN count(w) AS n LIMIT 10"},
        ],
    })
    cypher_clar_drop = _ask(
        client, "How many jobs over 500 hours in 510-B or 510-C have open repairs?", use_live_ai=True
    )
    assert not cypher_clar_drop["facts"] and not cypher_clar_drop.get("clarifications")

    # Direct Cypher execute: dropped area, RETURN-only area/number literals, SKIP/LIMIT-only numbers,
    # flipped comparator, NOT-negated comparator, flipped boolean literal, mismatched rank/row limit,
    # 500 <> w.hours, unrelated NOT, and flipped positive area must ALL be rejected (never run as live).
    for q_cyp, bad_cyp in (
        ("How many jobs in 510-B?", "MATCH (w:Work) RETURN count(w) AS total LIMIT 10"),
        ("How many jobs in 510-B?", "MATCH (w:Work) RETURN count(w) AS total, '510-B' AS area LIMIT 10"),
        # Isolating OR, XOR, and grouped NOT tests using grounded literals only:
        ("How many jobs in 510-B?", "MATCH (w:Work) WHERE w.area = '510-B' OR w.area = '510-B' RETURN count(w) AS total LIMIT 10"),
        ("How many jobs in 510-B?", "MATCH (w:Work) WHERE w.area = '510-B' XOR w.area = '510-B' RETURN count(w) AS total LIMIT 10"),
        ("How many jobs in 510-B over 500 hours?", "MATCH (w:Work) WHERE w.area = '510-B' AND NOT (w.hours > 500) RETURN count(w) AS total LIMIT 10"),
        ("How many jobs in 510-B?", "MATCH (w:Work) WHERE w.area = '510-B' OR w.hours >= 0 RETURN count(w) AS total LIMIT 10"),
        ("How many jobs in 510-B?", "MATCH (w:Work) WHERE w.area <> '510-B' RETURN count(w) AS total LIMIT 10"),
        # Invented area, enum, entity ID, parenthesized boolean, and reversed boolean must fail closed:
        ("How many mandatory jobs?", "MATCH (w:Work) WHERE w.mandatory = true AND w.area = '510-C' RETURN count(w) AS total LIMIT 10"),
        ("How many mandatory jobs?", "MATCH (w:Work) WHERE w.mandatory = true AND w.risk = 'High' RETURN count(w) AS total LIMIT 10"),
        ("How many mandatory jobs?", "MATCH (w:Work) WHERE w.mandatory = true AND w.status = 'Approved' RETURN count(w) AS total LIMIT 10"),
        ("How many mandatory jobs?", "MATCH (w:Work)-[:ON_EQUIPMENT]->(e:Equipment {tag: 'E-5102A'}) WHERE w.mandatory = true RETURN count(w) AS total LIMIT 10"),
        ("How many mandatory jobs?", "MATCH (w:Work) WHERE w.mandatory = true AND (w.critical = false) RETURN count(w) AS total LIMIT 10"),
        ("How many mandatory jobs?", "MATCH (w:Work) WHERE w.mandatory = true AND true = w.critical RETURN count(w) AS total LIMIT 10"),
        ("How many jobs on shift 12?", "MATCH (w:Activity) RETURN count(w) AS total, 12 AS s LIMIT 10"),
        ("How many jobs on shift 12?", "MATCH (w:Activity) RETURN w.id AS id SKIP 12 LIMIT 10"),
        ("How many jobs over 500 hours?", "MATCH (w:Work) RETURN count(w) AS total LIMIT 10"),
        ("How many jobs over 500 hours?", "MATCH (w:Work) WHERE w.hours < 500 RETURN count(w) AS total LIMIT 10"),
        ("How many jobs over 500 hours?", "MATCH (w:Work) WHERE w.cost > 500 RETURN count(w) AS total LIMIT 10"),
        ("How many jobs over 500 hours?", "MATCH (w:Work) WHERE NOT w.hours > 500 RETURN count(w) AS total LIMIT 10"),
        ("How many jobs in 510-B over 500 hours?", "MATCH (w:Work) WHERE w.area = '510-B' AND NOT (w.hours >= 0 AND w.hours > 500) RETURN count(w) AS total LIMIT 10"),
        ("How many jobs over 500 hours?", "MATCH (w:Work) WHERE 500 <> w.hours RETURN count(w) AS total LIMIT 10"),
        ("How many jobs over 500 hours?", "MATCH (w:Work) RETURN w.id AS id LIMIT 500"),
        ("How many mandatory jobs in 510-B?", "MATCH (w:Work) WHERE w.area = '510-B' RETURN count(w) AS total LIMIT 10"),
        ("How many mandatory jobs in 510-B?", "MATCH (w:Work) WHERE w.area = '510-B' AND NOT w.mandatory RETURN count(w) AS total LIMIT 10"),
        ("How many mandatory jobs in 510-B?", "MATCH (w:Work) WHERE w.area = '510-B' AND w.mandatory = false RETURN count(w) AS total LIMIT 10"),
        ("Show the top 5 jobs in 510-B by hours", "MATCH (w:Work) WHERE w.area = '510-B' RETURN w.id AS id, w.hours AS hours ORDER BY w.hours DESC LIMIT 10"),
        ("Show up to 20 activities on E-5101B", "MATCH (a:Activity)-[:ON_EQUIPMENT]->(e:Equipment {tag: 'E-5101B'}) RETURN a.id AS id LIMIT 10"),
        ("How many jobs not in 510-B?", "MATCH (w:Work) WHERE w.area = '510-B' RETURN count(w) AS total LIMIT 10"),
        ("How many jobs not in 510-B?", "MATCH (w:Work) WHERE NOT w.mandatory AND w.area = '510-B' RETURN count(w) AS total LIMIT 10"),
        # Unrequested pattern predicates, MATCH paths, cross-variable joins, IS [NOT] NULL polarity, and property comparisons:
        ("How many jobs in 510-B?", "MATCH (w:Work) WHERE w.area = '510-B' AND NOT (w)-[:HAS_REPAIR]->(:Repair) RETURN count(w) AS total LIMIT 10"),
        ("How many jobs in 510-B?", "MATCH (w:Work) WHERE w.area = '510-B' AND (w)-[:HAS_REPAIR]->(:Repair) RETURN count(w) AS total LIMIT 10"),
        ("How many jobs in 510-B?", "MATCH (w:Work {area: '510-B'})-[:HAS_REPAIR]->(:Repair) RETURN count(DISTINCT w) AS total LIMIT 10"),
        ("How many jobs in 510-B have no repairs?", "MATCH (w:Work {area: '510-B'})-[:HAS_REPAIR]->(:Repair) RETURN count(DISTINCT w) AS total LIMIT 10"),
        ("How many jobs in 510-B?", "MATCH (w:Work), (a:Activity) WHERE w.area = '510-B' AND w.id = a.request RETURN count(w) AS total LIMIT 10"),
        ("How many jobs in 510-B?", "MATCH (w:Work) WHERE w.area = '510-B' AND w.tag IS NULL RETURN count(w) AS total LIMIT 10"),
        # Live-route NULL polarity rejects on REAL graph fields (paired with positive live tests below):
        ("Which conflicts have no owner?", "MATCH (c:Conflict) WHERE c.owner IS NOT NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts are still waiting for an owner?", "MATCH (c:Conflict) WHERE c.owner IS NOT NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts require an owner?", "MATCH (c:Conflict) WHERE c.owner IS NOT NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts other than those with an owner?", "MATCH (c:Conflict) WHERE c.owner IS NOT NULL RETURN c.id AS id LIMIT 20"),
        ("Which activities have no area conflicts?", "MATCH (a:Activity) WHERE a.area IS NULL RETURN a.id AS id LIMIT 20"),
        ("Which work has no equipment repairs?", "MATCH (w:Work) WHERE w.tag IS NULL RETURN w.id AS id LIMIT 20"),
        ("Which work is on equipment missing repairs?", "MATCH (w:Work) WHERE w.tag IS NULL RETURN w.id AS id LIMIT 20"),
        ("Which activities are in areas missing permits?", "MATCH (a:Activity) WHERE a.area IS NULL RETURN a.id AS id LIMIT 20"),
        ("Which conflicts have owners missing sign-off?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which work requests have no equipment that needs repairs?", "MATCH (w:Work) WHERE w.tag IS NULL RETURN w.id AS id LIMIT 20"),
        ("Which work has no equipment in service?", "MATCH (w:Work) WHERE w.tag IS NULL RETURN w.id AS id LIMIT 20"),
        ("Which conflicts are not missing an owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which work isn't missing a tag?", "MATCH (w:Work) WHERE w.tag IS NULL RETURN w.id AS id LIMIT 20"),
        ("Which conflicts never lack an owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts are not without an owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts have no missing owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts don't have a missing owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts are no longer missing an owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts arent missing an owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts have no owner missing?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which work has never been missing a tag?", "MATCH (w:Work) WHERE w.tag IS NULL RETURN w.id AS id LIMIT 20"),
        ("Which activities are in areas missing or lacking permits?", "MATCH (a:Activity) WHERE a.area IS NULL RETURN a.id AS id LIMIT 20"),
        ("Which work is on equipment missing or awaiting repairs?", "MATCH (w:Work) WHERE w.tag IS NULL RETURN w.id AS id LIMIT 20"),
        ("Which work is on equipment missing, damaged, or awaiting repairs?", "MATCH (w:Work) WHERE w.tag IS NULL RETURN w.id AS id LIMIT 20"),
        ("Which activities are in areas missing, or lacking, permits?", "MATCH (a:Activity) WHERE a.area IS NULL RETURN a.id AS id LIMIT 20"),
        ("Which conflicts other than those with no owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts excluding those missing an owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts, except those without an owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts have zero missing owners?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts but those with no owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts, aside from those with no owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts omitting those with no owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts ignoring those with no owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts leaving out those with no owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts minus those with no owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts beyond those with no owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts unlike those with no owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts save those with no owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts setting aside those with no owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Leave out conflicts with no owner.", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Ignore conflicts with no owner; list the rest.", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts are anything but missing an owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts are left once we drop those with an area but no owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts have no owner; leave those out and list the rest.", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts have no owner? Exclude them.", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("How many jobs in 510-B?", "MATCH (w:Work) WHERE w.area = '510-B' AND w.hours > w.cost RETURN count(w) AS total LIMIT 10"),
        ("How many jobs in 510-B?", "MATCH (w:Work) WHERE w.area = '510-B' AND w.id = w.id RETURN count(w) AS total LIMIT 10"),
        # Negated text filters, NOT IN, and negated entity IDs must match question polarity:
        ("Which reviews are pending?", "MATCH (rv:Review) WHERE rv.status <> 'pending' RETURN rv.id AS id LIMIT 20"),
        ("Which reviews are pending?", "MATCH (rv:Review) WHERE NOT rv.status IN ['pending'] RETURN rv.id AS id LIMIT 20"),
        ("Show hours for WR-5A-0147", "MATCH (w:Work) WHERE w.id <> 'WR-5A-0147' RETURN w.id AS id, w.hours AS hours LIMIT 10"),
        # Multi-hop lower/upper bounds, spelled numbers, spaced/alternated relationship types, multi-label nodes, and unrequested multi-hop fail closed:
        ("Which equipment is within 3 hops of E-5101A?", "MATCH (e:Equipment {tag: 'E-5101A'})-[:CONNECTED_TO*1..2]->(n:Equipment) RETURN DISTINCT n.tag AS neighbor LIMIT 20"),
        ("Which equipment is within 3 hops of E-5101A?", "MATCH (e:Equipment {tag: 'E-5101A'})-[:CONNECTED_TO*3]->(n:Equipment) RETURN DISTINCT n.tag AS neighbor LIMIT 20"),
        ("Which equipment is within 3 hops of E-5101A?", "MATCH (e:Equipment {tag: 'E-5101A'})-[:CONNECTED_TO*2..3]->(n:Equipment) RETURN DISTINCT n.tag AS neighbor LIMIT 20"),
        ("Which equipment is within three hops of E-5101A?", "MATCH (e:Equipment {tag: 'E-5101A'})-[:CONNECTED_TO*1..2]->(n:Equipment) RETURN DISTINCT n.tag AS neighbor LIMIT 20"),
        ("Which equipment connects to E-5101A on the P&ID?", "MATCH (e:Equipment {tag: 'E-5101A'})-[:CONNECTED_TO*1..2]->(n:Equipment) RETURN DISTINCT n.tag AS neighbor LIMIT 20"),
        ("What connects to E-5101A?", "MATCH (e:Equipment {tag: 'E-5101A'})-[:CONNECTED_TO|CONNECTED_TO*1..3]-(n:Equipment) RETURN DISTINCT n.tag AS neighbor LIMIT 20"),
        ("What connects to E-5101A?", "MATCH (e:Equipment {tag: 'E-5101A'})-[:CONNECTED_TO | HAS_REPAIR]-(n:Equipment) RETURN DISTINCT n.tag AS neighbor LIMIT 20"),
        ("What connects to E-5101A?", "MATCH (e:Equipment {tag: 'E-5101A'})-[:CONNECTED_TO *2]-(n:Equipment) RETURN DISTINCT n.tag AS neighbor LIMIT 20"),
        ("What connects to E-5101A?", "MATCH (e:Equipment {tag: 'E-5101A'})-[:CONNECTED_TO]-(n:Equipment:Repair) RETURN DISTINCT n.tag AS neighbor LIMIT 20"),
        ("Which equipment is within 3 hops of E-5101A?", "MATCH (e:Equipment {tag: 'E-5101A'})-[:CONNECTED_TO|CONNECTED_TO*1..2]-(n:Equipment) RETURN DISTINCT n.tag AS neighbor LIMIT 20"),
        ("Which equipment is within 3 hops of E-5101A?", "MATCH (e:Equipment {tag: 'E-5101A'})-[:CONNECTED_TO|HAS_REPAIR*1..3]-(n:Equipment) RETURN DISTINCT n.tag AS neighbor LIMIT 20"),
    ):
        state["envelopes"] = [{"action": "execute", "route": "cypher", "cypher": bad_cyp}]
        res_cyp = _ask(client, q_cyp, use_live_ai=True)
        assert res_cyp["explanation"] != "live", (q_cyp, bad_cyp, res_cyp)

    # Positive live Cypher cases: > 500 threshold, top 5 LIMIT 5, up to 20 LIMIT 20, <> '510-B',
    # single-hop connection, multi-hop *1..3 with digit/spelled hop count, pattern NOT-EXISTS,
    # real-field IS [NOT] NULL (c.owner, a.area, w.tag), and negated status/ID.
    for q_ok, ok_cyp in (
        ("How many jobs in 510-B have over 500 hours?", "MATCH (w:Work) WHERE w.area = '510-B' AND w.hours > 500 RETURN count(w) AS total LIMIT 10"),
        ("Show the top 5 jobs in 510-B by hours", "MATCH (w:Work) WHERE w.area = '510-B' RETURN w.id AS id, w.hours AS hours ORDER BY w.hours DESC LIMIT 5"),
        ("Show up to 20 activities on E-5101B", "MATCH (a:Activity)-[:ON_EQUIPMENT]->(e:Equipment {tag: 'E-5101B'}) RETURN a.id AS id LIMIT 20"),
        ("How many jobs are not in 510-B?", "MATCH (w:Work) WHERE w.area <> '510-B' RETURN count(w) AS total LIMIT 10"),
        ("Which equipment connects to E-5101A on the P&ID?", "MATCH (e:Equipment {tag: 'E-5101A'})-[:CONNECTED_TO]->(n:Equipment) RETURN DISTINCT n.tag AS neighbor LIMIT 20"),
        ("Which equipment is within 3 hops of E-5101A?", "MATCH (e:Equipment {tag: 'E-5101A'})-[:CONNECTED_TO*1..3]->(n:Equipment) RETURN DISTINCT n.tag AS neighbor LIMIT 20"),
        ("Which equipment is within three hops of E-5101A?", "MATCH (e:Equipment {tag: 'E-5101A'})-[:CONNECTED_TO*1..3]->(n:Equipment) RETURN DISTINCT n.tag AS neighbor LIMIT 20"),
        ("Which equipment is up to 3 hops from E-5101A?", "MATCH (e:Equipment {tag: 'E-5101A'})-[:CONNECTED_TO*1..3]->(n:Equipment) RETURN DISTINCT n.tag AS neighbor LIMIT 20"),
        ("How many jobs in 510-B have no repairs?", "MATCH (w:Work) WHERE w.area = '510-B' AND NOT (w)-[:HAS_REPAIR]->(:Repair) RETURN count(w) AS total LIMIT 10"),
        ("Which conflicts have an owner?", "MATCH (c:Conflict) WHERE c.owner IS NOT NULL RETURN c.id AS id LIMIT 20"),
        ("Which conflicts have no owner?", "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"),
        ("Which activities have an area?", "MATCH (a:Activity) WHERE a.area IS NOT NULL RETURN a.id AS id LIMIT 20"),
        ("Which work requests have an equipment tag?", "MATCH (w:Work) WHERE w.tag IS NOT NULL RETURN w.id AS id LIMIT 20"),
        ("Which reviews are not pending?", "MATCH (rv:Review) WHERE rv.status <> 'pending' RETURN rv.id AS id LIMIT 20"),
        ("How many jobs excluding WR-5A-0147?", "MATCH (w:Work) WHERE w.id <> 'WR-5A-0147' RETURN count(w) AS total LIMIT 10"),
    ):
        state["envelopes"] = [{"action": "execute", "route": "cypher", "cypher": ok_cyp}]
        res_ok = _ask(client, q_ok, use_live_ai=True)
        assert res_ok["explanation"] == "live" and res_ok["facts"], (q_ok, ok_cyp, res_ok)

    # Table-route polarity checks for negated text filters and negated entity IDs.
    for q_bad_tbl, bad_tbl_plan in (
        (
            "Which reviews are pending?",
            {"reads": [{"source": "reviews", "op": "list", "where": [{"field": "status", "op": "!=", "value": "pending"}]}]},
        ),
        (
            "Show hours for WR-5A-0147",
            {"reads": [{"source": "work", "op": "list", "where": [{"field": "id", "op": "!=", "value": "WR-5A-0147"}]}]},
        ),
    ):
        state["envelopes"] = [{"action": "execute", "route": "table", "table_plan": bad_tbl_plan}]
        res_bad_tbl = _ask(client, q_bad_tbl, use_live_ai=True)
        assert res_bad_tbl["explanation"] != "live", (q_bad_tbl, bad_tbl_plan, res_bad_tbl)

    for q_ok_tbl, ok_tbl_plan in (
        (
            "Which reviews are not approved?",
            {"reads": [{"source": "reviews", "op": "list", "where": [{"field": "status", "op": "!=", "value": "approved"}]}]},
        ),
        (
            "How many jobs excluding WR-5A-0147?",
            {"reads": [{"source": "work", "op": "count", "where": [{"field": "id", "op": "!=", "value": "WR-5A-0147"}]}]},
        ),
    ):
        state["envelopes"] = [{"action": "execute", "route": "table", "table_plan": ok_tbl_plan}]
        res_ok_tbl = _ask(client, q_ok_tbl, use_live_ai=True)
        assert res_ok_tbl["explanation"] == "live", (q_ok_tbl, ok_tbl_plan, res_ok_tbl)

    # Direct unit tests: every Cypher string is first proven schema-valid via validate_turnaround_cypher
    # so no schema error can mask a grounding assertion.
    from twin.analyst import _verify_cypher_grounding
    from twin.analyst_cypher import validate_turnaround_cypher
    from twin.analyst_query import InvalidRead

    _verify_cypher_grounding(
        "Which equipment is within 3 hops of E-5101A?",
        "MATCH (e:Equipment {tag: 'E-5101A'}), (n:Equipment) WHERE (e)-[:CONNECTED_TO*1..3]->(n) RETURN DISTINCT n.tag AS neighbor LIMIT 20",
        allow_or_clarify=False,
    )
    owner_null = "MATCH (c:Conflict) WHERE c.owner IS NULL RETURN c.id AS id LIMIT 20"
    owner_not_null = "MATCH (c:Conflict) WHERE c.owner IS NOT NULL RETURN c.id AS id LIMIT 20"
    owner_and_area = "MATCH (c:Conflict) WHERE c.owner IS NOT NULL AND c.area IS NULL RETURN c.id AS id LIMIT 20"
    owner_null_and_area = "MATCH (c:Conflict) WHERE c.owner IS NULL AND c.area IS NULL RETURN c.id AS id LIMIT 20"
    area_null = "MATCH (a:Activity) WHERE a.area IS NULL RETURN a.id AS id LIMIT 20"
    tag_null = "MATCH (w:Work) WHERE w.tag IS NULL RETURN w.id AS id LIMIT 20"
    promise_not_null = "MATCH (o:Order) WHERE o.promise IS NOT NULL RETURN o.id AS id LIMIT 20"
    for valid_cyp in (owner_null, owner_not_null, owner_and_area, owner_null_and_area, area_null, tag_null, promise_not_null):
        validate_turnaround_cypher(valid_cyp)

    # Positive IS NOT NULL (explicit allowlisted presence in clean clause):
    for ok_presence_q, ok_presence_cyp in (
        ("Which conflicts have an owner?", owner_not_null),
        ("Which conflicts where the owner is assigned?", owner_not_null),
        ("Which conflicts have an owner but no area?", owner_and_area),
    ):
        _verify_cypher_grounding(ok_presence_q, ok_presence_cyp, allow_or_clarify=False)

    # Positive IS NULL (strict NP-head missing forms):
    for missing_q in (
        "Which conflicts have a missing owner?",
        "Which conflicts whose owner isn't set?",
        "Which conflicts are lacking an owner?",
        "Which conflicts do not have an owner?",
        "Which conflicts don't have an owner?",
        "Which conflict doesn't have a lead?",
        "Which conflicts with no assigned owner?",
        "Which conflicts without a confirmed owner?",
        "Which conflicts where the owner field is empty?",
        "Which conflicts with owner absent?",
        "Which conflicts with owner not assigned?",
    ):
        _verify_cypher_grounding(missing_q, owner_null, allow_or_clarify=False)

    # Adversarial IS NOT NULL rejects (every phrasing must fail directly inside _verify_cypher_grounding):
    for bad_not_null_q, bad_not_null_cyp in (
        ("Which conflicts have no owner?", owner_not_null),
        ("Which conflicts not having an owner?", owner_not_null),
        ("Which conflicts whose owner isn't set?", owner_not_null),
        ("Which conflicts are lacking an owner?", owner_not_null),
        ("Which conflicts do not have an owner?", owner_not_null),
        ("Which conflicts don't have an owner?", owner_not_null),
        ("Which conflicts with no assigned owner?", owner_not_null),
        ("Which conflicts without a confirmed owner?", owner_not_null),
        ("Which conflicts where the owner field is empty?", owner_not_null),
        ("Which conflicts with owner absent?", owner_not_null),
        ("Which conflicts with owner not assigned?", owner_not_null),
        ("Which conflicts do not yet have an owner?", owner_not_null),
        ("Which conflicts don't currently have a lead?", owner_not_null),
        ("Which conflicts don't have their owner set?", owner_not_null),
        ("Which conflicts without their owner?", owner_not_null),
        ("Which conflicts where the owner is still missing?", owner_not_null),
        ("Which conflicts don't even have an owner?", owner_not_null),
        ("Which conflicts do not really have an owner?", owner_not_null),
        ("Which conflicts are yet to have an owner?", owner_not_null),
        ("Which conflicts do not, as of today, have an owner?", owner_not_null),
        ("Which conflicts do not have, as far as we know, an owner?", owner_not_null),
        ("Which conflicts lack an area and an owner?", owner_not_null),
        ("Which conflicts are without an area or an owner?", owner_not_null),
        ("Which conflicts still need an owner?", owner_not_null),
        ("Which conflicts are awaiting an owner?", owner_not_null),
        ("Which conflicts are still waiting for an owner?", owner_not_null),
        ("Which conflicts require an owner?", owner_not_null),
        ("Which conflicts are looking for an owner?", owner_not_null),
        ("Which conflicts failed to get an owner?", owner_not_null),
        ("Which conflicts other than those with an owner?", owner_not_null),
        ("Which conflicts have a pending owner?", owner_not_null),
        ("Which conflicts have no area and an owner?", owner_and_area),
        ("Which conflicts lacking an area have an owner?", owner_and_area),
        ("Which conflicts with no area have an owner?", owner_and_area),
        ("Which orders with promise date not set?", promise_not_null),
        ("Which orders without having a promise date?", promise_not_null),
    ):
        with pytest.raises(InvalidRead):
            _verify_cypher_grounding(bad_not_null_q, bad_not_null_cyp, allow_or_clarify=False)

    # Adversarial IS NULL rejects (non-NP-head modifiers, post-cue modifiers, relative clauses, refinery "blank" noun, and clause leaks):
    for bad_null_q, bad_null_cyp in (
        ("Which activities have no area conflicts?", area_null),
        ("Which work has no equipment repairs?", tag_null),
        ("Which work is on equipment missing repairs?", tag_null),
        ("Which activities are in areas missing permits?", area_null),
        ("Which conflicts have owners missing sign-off?", owner_null),
        ("Which work requests have no equipment that needs repairs?", tag_null),
        ("Which work has no equipment in service?", tag_null),
        ("Which conflicts are not missing an owner?", owner_null),
        ("Which work isn't missing a tag?", tag_null),
        ("Which conflicts never lack an owner?", owner_null),
        ("Which conflicts are not without an owner?", owner_null),
        ("Which conflicts have no missing owner?", owner_null),
        ("Which conflicts don't have a missing owner?", owner_null),
        ("Which conflicts are no longer missing an owner?", owner_null),
        ("Which conflicts arent missing an owner?", owner_null),
        ("Which conflicts have no owner missing?", owner_null),
        ("Which work has never been missing a tag?", tag_null),
        ("Which activities are in areas missing or lacking permits?", area_null),
        ("Which work is on equipment missing or awaiting repairs?", tag_null),
        ("Which work is on equipment missing, damaged, or awaiting repairs?", tag_null),
        ("Which activities are in areas missing, or lacking, permits?", area_null),
        ("Which conflicts other than those with no owner?", owner_null),
        ("Which conflicts excluding those missing an owner?", owner_null),
        ("Which conflicts, except those without an owner?", owner_null),
        ("Which conflicts have zero missing owners?", owner_null),
        ("Which conflicts but those with no owner?", owner_null),
        ("Which conflicts, aside from those with no owner?", owner_null),
        ("Which conflicts omitting those with no owner?", owner_null),
        ("Which conflicts ignoring those with no owner?", owner_null),
        ("Which conflicts leaving out those with no owner?", owner_null),
        ("Which conflicts minus those with no owner?", owner_null),
        ("Which conflicts beyond those with no owner?", owner_null),
        ("Which conflicts unlike those with no owner?", owner_null),
        ("Which conflicts save those with no owner?", owner_null),
        ("Which conflicts setting aside those with no owner?", owner_null),
        ("Leave out conflicts with no owner.", owner_null),
        ("Ignore conflicts with no owner; list the rest.", owner_null),
        ("Which conflicts are anything but missing an owner?", owner_null),
        ("Which conflicts are left once we drop those with an area but no owner?", owner_null),
        ("Which conflicts have no owner; leave those out and list the rest.", owner_null),
        ("Which conflicts have no owner? Exclude them.", owner_null),
        ("Which conflicts have an owner for blank spacers?", owner_null),
        ("Which conflicts have an owner but no area?", owner_null),
        ("Which conflicts have no area and an owner?", owner_null_and_area),
        ("Which conflicts lacking an area have an owner?", owner_null_and_area),
        ("Which conflicts with no area have an owner?", owner_null_and_area),
    ):
        with pytest.raises(InvalidRead):
            _verify_cypher_grounding(bad_null_q, bad_null_cyp, allow_or_clarify=False)

    for bad_perm_cyp in (
        "MATCH (e:Equipment {tag: 'E-5101A'})-[:CONNECTED_TO | FAKE_REL]-(n:Equipment) RETURN n.tag LIMIT 10",
        "MATCH (w:Work)-[:HAS_REPAIR | FOR_ACTIVITY*1..2]-(n:Equipment) RETURN w.id LIMIT 10",
        "MATCH (a:Activity)<-[:FOR_ACTIVITY]-(p:Permit)-[:FOR_ACTIVITY | ON_EQUIPMENT]->(e:Equipment)<-[:ON_EQUIPMENT]-(w:Work) RETURN p.id, w.id LIMIT 10",
        "MATCH (a:Activity)<-[:FOR_ACTIVITY]-(p:Permit)-[:FOR_ACTIVITY|ON_EQUIPMENT]->(e:Equipment)<-[:ON_EQUIPMENT]-(w:Work) RETURN p.id, w.id LIMIT 10",
        "MATCH (a:Activity)<-[:FOR_ACTIVITY]-(p:Permit)-[:ON_EQUIPMENT|FOR_ACTIVITY]->(e:Equipment)<-[:ON_EQUIPMENT]-(w:Work) RETURN p.id, w.id LIMIT 10",
    ):
        with pytest.raises(InvalidRead):
            validate_turnaround_cypher(bad_perm_cyp)
    _verify_cypher_grounding(
        "Which activities match equipment tags?",
        "MATCH (a:Activity), (e:Equipment) WHERE a.tag = e.tag RETURN a.id AS id LIMIT 20",
        allow_or_clarify=False,
    )
    with pytest.raises(InvalidRead):
        _verify_cypher_grounding(
            "Which activities have more hours than another?",
            "MATCH (a:Activity), (b:Activity) WHERE a.hours > b.hours RETURN a.id AS id LIMIT 20",
            allow_or_clarify=False,
        )

    _verify_cypher_grounding(
        "How many jobs in 510-A but not 510-B?",
        "MATCH (w:Work) WHERE w.area = '510-A' AND w.area <> '510-B' RETURN count(w) AS total LIMIT 10",
        allow_or_clarify=False,
    )
    with pytest.raises(InvalidRead):
        _verify_cypher_grounding(
            "How many jobs in 510-A but not 510-B?",
            "MATCH (w:Work) WHERE w.area IN ['510-A', '510-B'] RETURN count(w) AS total LIMIT 10",
            allow_or_clarify=False,
        )
    _verify_cypher_grounding(
        "How many jobs excluding 510-A and 510-B?",
        "MATCH (w:Work) WHERE NOT w.area IN ['510-A', '510-B'] RETURN count(w) AS total LIMIT 10",
        allow_or_clarify=False,
    )
    with pytest.raises(InvalidRead):
        _verify_cypher_grounding(
            "How many jobs excluding 510-A and 510-B?",
            "MATCH (w:Work) WHERE w.area <> '510-A' AND w.area = '510-B' RETURN count(w) AS total LIMIT 10",
            allow_or_clarify=False,
        )

    # Cypher labels preserve leading NOT and IN lists so options cannot misrepresent negated filters.
    from twin.analyst_cypher import render_cypher_reading

    not_lbl = render_cypher_reading("MATCH (w:Work) WHERE NOT w.area = '510-B' RETURN count(w) AS total LIMIT 10")
    assert "NOT area = 510-B" in not_lbl
    in_lbl = render_cypher_reading("MATCH (w:Work) WHERE w.area IN ['510-A', '510-B'] RETURN count(w) AS total LIMIT 10")
    assert "area IN ['510-A', '510-B']" in in_lbl

    # Cypher one-branch execute on a disjunctive question must NOT bypass the held disjunction refusal.
    state["envelopes"].append({
        "action": "execute",
        "route": "cypher",
        "cypher": "MATCH (w:Work) WHERE w.hours > 500 RETURN w.id AS id LIMIT 20",
    })
    cypher_bypass = _ask(client, "Which jobs are over 500 hours or high risk?", use_live_ai=True)
    assert not cypher_bypass["facts"] and not cypher_bypass["tables"]
    assert "or" in cypher_bypass["limit"].lower()


# ---------------------------------------------------------------------------
# 9. Privacy invariant: zero row IDs or prior filter values sent to model
# ---------------------------------------------------------------------------

def test_live_prompt_never_sends_prior_values_row_ids_or_identity(live_env, request):
    client, state = live_env
    first = _ask(client, "How many discretionary tickets in 510-C?")
    assert first["facts"]

    state["envelopes"].append({
        "action": "execute",
        "route": "table",
        "table_plan": {
            "reads": [{"source": "work", "op": "sum", "measure": "hours", "from_prior": "same_population"}]
        },
    })
    second = _ask(client, "What are the total hours for those?", use_live_ai=True, turn=first["turn"])
    assert second["explanation"] == "live"
    assert second["facts"]

    chat_calls = [kw for kind, kw in state["calls"] if kind == "chat"]
    assert len(chat_calls) == 1
    sent_user = chat_calls[0]["user_prompt"]
    sent_blob = chat_calls[0]["system_prompt"] + "\n" + sent_user
    for prior_val in ("510-C", "discretionary", "mandatory=no", "tickets"):
        assert prior_val not in sent_user, f"Leaked prior turn token {prior_val!r} into user_prompt"
    for secret in ("mandatory=no", "WR-5A-", "planner@example.test", request.node.nodeid):
        assert secret not in sent_blob, f"Leaked {secret!r} into model prompt"


# ---------------------------------------------------------------------------
# 10. Conditional offline fallback parse-miss messages (never on hard refusals)
# ---------------------------------------------------------------------------

def test_offline_parse_miss_message_varies_by_live_access_and_never_replaces_hard_refusal(live_env):
    client, state = live_env
    unparseable = "Show the turnaround productivity index by contractor"

    # live_access == "available"
    state["allow_ai"] = True
    state["admin"] = True
    r_avail = _ask(client, unparseable, use_live_ai=False)
    assert not r_avail["facts"]
    assert "Try Ask with AI for this wording" in r_avail["limit"]

    # live_access == "sign_in" (non-admin when AI is enabled)
    state["admin"] = False
    r_signin = _ask(client, unparseable, use_live_ai=False)
    assert not r_signin["facts"]
    assert "Sign in as an administrator to use Ask with AI" in r_signin["limit"]

    # live_access == "off"
    state["allow_ai"] = False
    r_off = _ask(client, unparseable, use_live_ai=False)
    assert not r_off["facts"]
    assert "Rephrase with a named measure, area, trade or record" in r_off["limit"]

    # Hard refusal NEVER shows "Try Ask with AI" even when live_access == "available".
    state["allow_ai"] = True
    state["admin"] = True
    r_eur = _ask(client, "Which jobs cost more than 100 EUR?", use_live_ai=False)
    assert not r_eur["facts"]
    assert "Try Ask with AI" not in r_eur["limit"]
    assert "USD" in r_eur["limit"]

    r_elec = _ask(client, "How many electricians work on shift 26?", use_live_ai=False)
    assert not r_elec["facts"]
    assert "Try Ask with AI" not in r_elec["limit"]
    assert "not in the issued shift schedule" in r_elec["limit"].lower()


def test_chat_only_named_briefs_fall_back_to_brief_when_planner_returns_none(live_env):
    """In chat-only mode (no decider), Which/Show questions on a named brief keep that brief on fallback or unsupported."""
    client, state = live_env
    assert state["use_decider"] is False

    unsupported_env = {"action": "unsupported", "route": "none", "reason_code": "unsupported_operation"}
    for env in (None, unsupported_env):
        # Shift named brief: planner returns None or unsupported -> falls back to issued shift brief with explanation="fallback".
        state["calls"].clear()
        state["envelopes"] = [env]
        shift_ans = _ask(client, "Show blockers for this shift", use_live_ai=True, shift=25)
        assert len(state["calls"]) == 1
        assert shift_ans["topic"] == "shift" and shift_ans["explanation"] == "fallback", (env, shift_ans)
        assert shift_ans["facts"] and any("shift 25" in f["text"].lower() or "simops" in f["text"].lower() for f in shift_ans["facts"])

        # Materials named brief: planner returns None or unsupported -> falls back to issued materials brief.
        state["calls"].clear()
        state["envelopes"] = [env]
        mat_ans = _ask(
            client,
            "Show the status of this PO",
            use_live_ai=True,
            request_id="WR-5A-0147",
            panel="scope",
        )
        assert len(state["calls"]) == 1
        assert mat_ans["topic"] == "materials" and mat_ans["explanation"] == "fallback", (env, mat_ans)
        assert mat_ans["facts"] and any("po-ref" in f["text"].lower() or "staged" in f["text"].lower() for f in mat_ans["facts"])

    # Domain-specific refusals (permit_register_limit, order_register_limit) MUST NOT be overwritten by brief_fallback.
    state["calls"].clear()
    state["envelopes"] = [unsupported_env]
    perm_ref = _ask(client, "Show the permits approved by Operations for this shift", use_live_ai=True, shift=25)
    assert len(state["calls"]) == 1
    assert not perm_ref["facts"] and perm_ref["explanation"] == "refused" and "operations" in perm_ref["limit"].lower(), perm_ref

    state["calls"].clear()
    state["envelopes"] = [unsupported_env]
    ord_ref = _ask(
        client,
        "Show which purchase orders have confirmed receipt",
        use_live_ai=True,
        request_id="WR-5A-0147",
        panel="scope",
    )
    assert len(state["calls"]) == 1
    assert (
        not ord_ref["facts"]
        and ord_ref["explanation"] == "refused"
        and ("promised" in ord_ref["limit"].lower() or "receipt" in ord_ref["limit"].lower())
    ), ord_ref


    # Qualified named-brief questions must stay refused instead of dropping qualifiers into the full shift brief.
    for qual in ("welder", "scaffolding", "instrument", "crane", "rigging", "NDE", "critical"):
        state["calls"].clear()
        state["envelopes"] = [unsupported_env]
        qual_shift = _ask(client, f"Show {qual} blockers for this shift", use_live_ai=True, shift=25)
        assert len(state["calls"]) == 1, qual
        assert not qual_shift["facts"] and qual_shift["explanation"] == "refused", (qual, qual_shift)

    # Rotation qualifier ("night") is refused up front before the planner runs and never falls back to the shift brief.
    state["calls"].clear()
    state["envelopes"] = [unsupported_env]
    night_shift = _ask(client, "Show night blockers for this shift", use_live_ai=True, shift=25)
    assert not night_shift["facts"] and "day or night" in night_shift["limit"].lower(), night_shift


def test_omissions_and_compare_tools_reject_counts_rankings_areas_and_non_option_lists(live_env):
    """Omissions and compare tools enforce scope-option cues, option matching, and reject counts/rankings/qualifiers."""
    client, state = live_env
    omissions_env = {"action": "execute", "route": "tool", "tool_name": "omissions", "tool_args": {}}
    omissions_hold = {"action": "execute", "route": "tool", "tool_name": "omissions", "tool_args": {"option": "hold"}}
    omissions_protect = {"action": "execute", "route": "tool", "tool_name": "omissions", "tool_args": {"option": "protect"}}
    omissions_refill = {"action": "execute", "route": "tool", "tool_name": "omissions", "tool_args": {"option": "refill"}}
    compare_env = {"action": "execute", "route": "tool", "tool_name": "compare", "tool_args": {}}
    compare_hold = {"action": "execute", "route": "tool", "tool_name": "compare", "tool_args": {"option": "hold"}}
    compare_protect = {"action": "execute", "route": "tool", "tool_name": "compare", "tool_args": {"option": "protect"}}
    compare_refill = {"action": "execute", "route": "tool", "tool_name": "compare", "tool_args": {"option": "refill"}}
    for q_bad, env in (
        ("Count discretionary work requests outside 510-C", omissions_env),
        ("Rank discretionary submissions by score", omissions_env),
        ("Which discretionary jobs are in 510-C?", omissions_env),
        ("Which discretionary jobs are high risk?", omissions_env),
        ("Which discretionary job has the highest score?", omissions_env),
        ("List discretionary requests sorted by score", omissions_env),
        ("Which omitted jobs are dropped besides piping?", omissions_env),
        ("Which omitted jobs are cut apart from insulation?", omissions_env),
        ("What does the refill option omit?", omissions_hold),
        ("What does the refill option omit?", omissions_env),
        ("What discretionary jobs get dropped?", omissions_protect),
        ("Which jobs are on hold?", compare_env),
        ("What is the baseline duration of ACT-5A-210?", compare_env),
        ("Compare the number of mandatory and discretionary jobs", compare_env),
        ("Compare high-risk vs low-risk job counts", compare_env),
        ("Compare mechanical and electrical shortfall hours", compare_env),
        ("Compare the scope options for welders", compare_env),
        ("Compare the scope options without mandatory work", compare_env),
        ("Compare the scope options", compare_protect),
        ("Summarize the hold option.", compare_protect),
        ("Summarize the hold option.", compare_env),
    ):
        state["envelopes"] = [env]
        res = _ask(client, q_bad, use_live_ai=True)
        assert res["explanation"] != "live", (q_bad, env, res)

    # Positive cases: matching explicit option runs live for both compare and omissions.
    state["envelopes"] = [compare_hold]
    ok_cmp = _ask(client, "Summarize the hold option.", use_live_ai=True)
    assert ok_cmp["explanation"] == "live" and ok_cmp["tables"], ok_cmp

    state["envelopes"] = [omissions_refill]
    ok_om = _ask(client, "What does the refill option omit?", use_live_ai=True)
    assert ok_om["explanation"] == "live" and ok_om["facts"], ok_om

    # Prior-turn deictic 'that option': empty or mismatched option must NOT silently run default 'hold'.
    state["envelopes"] = [compare_refill]
    turn1 = _ask(client, "Summarize the refill option.", use_live_ai=True)
    assert turn1["explanation"] == "live" and turn1["turn"], turn1

    for bad_env in (omissions_env, omissions_hold):
        state["envelopes"] = [bad_env]
        bad_turn2 = _ask(client, "What does that option omit?", use_live_ai=True, turn=turn1["turn"])
        assert bad_turn2["explanation"] != "live", (bad_env, bad_turn2)

    state["envelopes"] = [omissions_refill]
    ok_turn2 = _ask(client, "What does that option omit?", use_live_ai=True, turn=turn1["turn"])
    assert ok_turn2["explanation"] == "live" and any("Refill to budget" in f["text"] for f in ok_turn2["facts"]), ok_turn2

    # First-turn or post-reprice-trial 'that option' with no prior scope_option must NOT silently run default 'hold'.
    state["envelopes"] = [omissions_env]
    first_turn_deictic = _ask(client, "What does that option omit?", use_live_ai=True)
    assert first_turn_deictic["explanation"] != "live", first_turn_deictic

    reprice_env = {"action": "execute", "route": "tool", "tool_name": "reprice", "tool_args": {"budget_usd": 40_000_000}}
    state["envelopes"] = [reprice_env]
    trial_turn1 = _ask(client, "Reprice the scope at a $40M budget", use_live_ai=True)
    assert trial_turn1["explanation"] == "live" and trial_turn1["turn"], trial_turn1

    state["envelopes"] = [omissions_env]
    trial_turn2 = _ask(client, "What does that option omit?", use_live_ai=True, turn=trial_turn1["turn"])
    assert trial_turn2["explanation"] != "live", trial_turn2

    state["envelopes"] = [compare_hold]
    wrong_multi = _ask(client, "Compare that option with the other options.", use_live_ai=True, turn=turn1["turn"])
    assert wrong_multi["explanation"] != "live", wrong_multi

    state["envelopes"] = [compare_hold]
    wrong_deictic_named = _ask(client, "Compare that option with the hold option.", use_live_ai=True, turn=turn1["turn"])
    assert wrong_deictic_named["explanation"] != "live", wrong_deictic_named


def test_non_mandatory_and_non_high_risk_accept_negated_and_reject_reversed(live_env):
    """'non-mandatory', 'non mandatory', and 'non-high-risk' / 'non high risk' accept negated plans and reject reversed ones."""
    client, state = live_env
    for q_nm in ("How many non-mandatory jobs in 510-C?", "How many non mandatory jobs in 510-C?"):
        # Correct table plan (mandatory=no) runs live.
        state["envelopes"] = [{
            "action": "execute",
            "route": "table",
            "table_plan": {"reads": [{"source": "work", "op": "count", "where": [
                {"field": "area", "op": "=", "value": "510-C"},
                {"field": "mandatory", "op": "=", "value": "no"},
            ]}]},
        }]
        ok_tbl = _ask(client, q_nm, use_live_ai=True)
        assert ok_tbl["explanation"] == "live" and ok_tbl["facts"], (q_nm, ok_tbl)

        # Reversed table plan (mandatory=yes) is rejected.
        state["envelopes"] = [{
            "action": "execute",
            "route": "table",
            "table_plan": {"reads": [{"source": "work", "op": "count", "where": [
                {"field": "area", "op": "=", "value": "510-C"},
                {"field": "mandatory", "op": "=", "value": "yes"},
            ]}]},
        }]
        bad_tbl = _ask(client, q_nm, use_live_ai=True)
        assert bad_tbl["explanation"] != "live", (q_nm, bad_tbl)

        # Correct Cypher plan (mandatory=false) runs live; reversed (mandatory=true) is rejected.
        state["envelopes"] = [{
            "action": "execute",
            "route": "cypher",
            "cypher": "MATCH (w:Work) WHERE w.area = '510-C' AND w.mandatory = false RETURN count(w) AS total LIMIT 10",
        }]
        ok_cyp = _ask(client, q_nm, use_live_ai=True)
        assert ok_cyp["explanation"] == "live" and ok_cyp["facts"], (q_nm, ok_cyp)

        state["envelopes"] = [{
            "action": "execute",
            "route": "cypher",
            "cypher": "MATCH (w:Work) WHERE w.area = '510-C' AND w.mandatory = true RETURN count(w) AS total LIMIT 10",
        }]
        bad_cyp = _ask(client, q_nm, use_live_ai=True)
        assert bad_cyp["explanation"] != "live", (q_nm, bad_cyp)

    for q_nhr in ("Count non-high-risk work requests", "Count non high risk work requests"):
        # Correct table plan (risk!=High) runs live; reversed (risk=High) is rejected.
        state["envelopes"] = [{
            "action": "execute",
            "route": "table",
            "table_plan": {"reads": [{"source": "work", "op": "count", "where": [
                {"field": "risk", "op": "!=", "value": "High"},
            ]}]},
        }]
        ok_hr = _ask(client, q_nhr, use_live_ai=True)
        assert ok_hr["explanation"] == "live" and ok_hr["facts"], (q_nhr, ok_hr)

        state["envelopes"] = [{
            "action": "execute",
            "route": "table",
            "table_plan": {"reads": [{"source": "work", "op": "count", "where": [
                {"field": "risk", "op": "=", "value": "High"},
            ]}]},
        }]
        bad_hr = _ask(client, q_nhr, use_live_ai=True)
        assert bad_hr["explanation"] != "live", (q_nhr, bad_hr)

        # Correct Cypher plan (w.risk <> 'High') runs live; reversed (w.risk = 'High') is rejected.
        state["envelopes"] = [{
            "action": "execute",
            "route": "cypher",
            "cypher": "MATCH (w:Work) WHERE w.risk <> 'High' RETURN count(w) AS total LIMIT 10",
        }]
        ok_hr_cyp = _ask(client, q_nhr, use_live_ai=True)
        assert ok_hr_cyp["explanation"] == "live" and ok_hr_cyp["facts"], (q_nhr, ok_hr_cyp)

        state["envelopes"] = [{
            "action": "execute",
            "route": "cypher",
            "cypher": "MATCH (w:Work) WHERE w.risk = 'High' RETURN count(w) AS total LIMIT 10",
        }]
        bad_hr_cyp = _ask(client, q_nhr, use_live_ai=True)
        assert bad_hr_cyp["explanation"] != "live", (q_nhr, bad_hr_cyp)


def test_smoke_hardening_prior_basis_narrowing_grouped_size_cypher_retry_and_cutoff(live_env):
    """Cover prior_basis sibling measures, 'of those' narrowing, grouped sizes, repair/review enums, multi-MATCH Cypher, delay deictic, T-0 cutoff, and validator retry."""
    client, state = live_env

    # 1. prior_basis vs same_population after narrowing count over ranked top 3
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "work", "op": "list", "measure": "cost", "rank_by": "cost", "selection_mode": "top", "order": "desc", "limit": 3}]},
    }]
    t0 = _ask(client, "Show the top 3 jobs by cost", use_live_ai=True)
    assert t0["explanation"] == "live" and "WR-5A-0152" in _said(t0), t0

    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "work", "op": "count", "where": [{"field": "mandatory", "op": "=", "value": "no"}], "from_prior": "same_population"}]},
    }]
    t1 = _ask(client, "How many of those are optional?", use_live_ai=True, turn=t0["turn"])
    assert t1["explanation"] == "live" and "1" in _said(t1), t1

    # Bare sibling measure with same_population is rejected; prior_basis sums all 3 ranked jobs (4,896 hours).
    state["envelopes"] = [
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "work", "op": "sum", "measure": "hours", "from_prior": "same_population"}]}},
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "work", "op": "sum", "measure": "hours", "from_prior": "prior_basis"}]}},
    ]
    state["calls"].clear()
    t2 = _ask(client, "How many direct hours?", use_live_ai=True, turn=t1["turn"])
    assert len(state["calls"]) == 2
    assert "previous_validation_error" in state["calls"][1][1]["user_prompt"]
    assert t2["explanation"] == "live" and "4,896" in _said(t2), t2

    # 2. 'of those' narrowing MUST preserve prior population (rejects from_prior='none' and 'replace_filter').
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "work", "op": "count", "where": [{"field": "area", "op": "!=", "value": "510-C"}]}]},
    }]
    o0 = _ask(client, "How many jobs are outside 510-C?", use_live_ai=True)
    assert o0["explanation"] == "live" and "154" in _said(o0), o0

    for bad_fp in ("none", "replace_filter"):
        state["envelopes"] = [{
            "action": "execute",
            "route": "table",
            "table_plan": {"reads": [{"source": "work", "op": "count", "where": [{"field": "area", "op": "=", "value": "510-C"}], "from_prior": bad_fp}]},
        }]
        o_bad = _ask(client, "How many of those are in 510-C?", use_live_ai=True, turn=o0["turn"])
        assert o_bad["explanation"] != "live", (bad_fp, o_bad)

    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "work", "op": "count", "where": [{"field": "area", "op": "=", "value": "510-C"}], "from_prior": "same_population"}]},
    }]
    o1 = _ask(client, "How many of those are in 510-C?", use_live_ai=True, turn=o0["turn"])
    assert o1["explanation"] == "live" and "no matching" in _said(o1).lower(), o1

    # 3. Grouped expected_subject_size ("all 3 areas") checks distinct group count (3), not row count.
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "work", "op": "sum", "measure": "cost", "by": "area", "order": "desc", "limit": 3, "selection_mode": "top"}]},
    }]
    g0 = _ask(client, "Show the top 3 areas by cost", use_live_ai=True)
    assert g0["explanation"] == "live", g0

    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "work", "op": "count", "by": "area", "where": [{"field": "mandatory", "op": "=", "value": "no"}], "order": "desc", "limit": 1, "from_prior": "leading_group", "expected_subject_size": 3, "subject_where": []}]},
    }]
    g1 = _ask(client, "Which of all 3 areas has the most optional jobs?", use_live_ai=True, turn=g0["turn"])
    assert g1["explanation"] == "live" and "510-C" in _said(g1), g1

    # 4. repairs.condition='temporary' rejected on both table and Cypher routes; reused labeled Cypher node passes.
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "repairs", "op": "count", "where": [{"field": "closed", "op": "=", "value": "no"}, {"field": "condition", "op": "=", "value": "temporary"}]}]},
    }]
    bad_rep_tbl = _ask(client, "How many temporary repairs are open?", use_live_ai=True)
    assert bad_rep_tbl["explanation"] != "live", bad_rep_tbl

    state["envelopes"] = [{
        "action": "execute",
        "route": "cypher",
        "cypher": "MATCH (e:Equipment)<-[:ON_EQUIPMENT]-(r:Repair) MATCH (o:Order)-[:FOR_EQUIPMENT]->(e) WHERE r.closed = false AND r.condition = 'temporary' AND o.late = true RETURN DISTINCT e.tag LIMIT 30",
    }]
    bad_rep_cyp = _ask(client, "Which equipment with open temporary repairs also has a late purchase order?", use_live_ai=True)
    assert bad_rep_cyp["explanation"] != "live", bad_rep_cyp

    state["envelopes"] = [{
        "action": "execute",
        "route": "cypher",
        "cypher": "MATCH (e:Equipment)<-[:ON_EQUIPMENT]-(r:Repair) MATCH (o:Order)-[:FOR_EQUIPMENT]->(e) WHERE r.closed = false AND o.late = true RETURN DISTINCT e.tag LIMIT 30",
    }]
    ok_rep_cyp = _ask(client, "Which equipment with open temporary repairs also has a late purchase order?", use_live_ai=True)
    assert ok_rep_cyp["explanation"] == "live" and "E-5101B" in _said(ok_rep_cyp) and "H-5101" in _said(ok_rep_cyp), ok_rep_cyp

    # 5. reviews.status='review_required' accepted for pending shift reviews; status='pending' rejected; trades gap > 0 accepted.
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "reviews", "op": "list", "where": [{"field": "status", "op": "=", "value": "review_required"}]}]},
    }]
    ok_rev = _ask(client, "Which shift reviews are pending?", use_live_ai=True)
    assert ok_rev["explanation"] == "live" and "SIMOPS-5A-01" in _said(ok_rev), ok_rev

    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "trades", "op": "sum", "measure": "gap", "where": [{"field": "gap", "op": ">", "value": "0"}]}]},
    }]
    ok_gap = _ask(client, "What are the total shortfall hours for trades over capacity?", use_live_ai=True)
    assert ok_gap["explanation"] == "live" and ok_gap["facts"], ok_gap

    # 6. T-0 work list cutoff refused up front at T-3 without invoking planner.
    state["calls"].clear()
    state["envelopes"] = []
    t3_ref = _ask(client, "Show the current work list at T-3", use_live_ai=True, as_of_month="T-3")
    assert len(state["calls"]) == 0 and not t3_ref["facts"] and "t-0" in t3_ref["limit"].lower(), t3_ref

    # 7. Deictic delay follow-up resolves prior inspected activity ID without leaking it to the model.
    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "timing", "tool_args": {"activity": "ACT-5A-100"}}]
    d0 = _ask(client, "When is ACT-5A-100 scheduled?", use_live_ai=True)
    assert d0["explanation"] == "live" and "shift 8" in _said(d0).lower(), d0

    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "delay", "tool_args": {"amount": 2, "unit": "shift"}}]
    d1 = _ask(client, "What if it starts 2 shifts late?", use_live_ai=True, turn=d0["turn"])
    assert d1["explanation"] == "live" and "ACT-5A-100" in _said(d1), d1

    # 8. Repeatedly invalid model plans with no local plan safely refuse with exact call count (short-circuit on repeat).
    state["calls"].clear()
    state["envelopes"] = [
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "signals", "op": "list", "measure": "tag"}]}},
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "signals", "op": "list", "measure": "tag"}]}},
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "signals", "op": "list", "measure": "tag"}]}},
    ]
    empty_ref = _ask(client, "Which operating signals are in critical exceedance?", use_live_ai=True)
    assert len(state["calls"]) == 2
    assert not empty_ref["facts"] and not empty_ref["tables"] and empty_ref["explanation"] == "fallback", empty_ref

    # 9. Adversarial checks covering Opus round 35 findings 1 to 6:
    # (a) Unfiltered aggregate when local rejected unknown qualifier ("scaffold-heavy") MUST still be rejected,
    #     while explicit average on activities.people runs live.
    state["envelopes"] = [{"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "work", "op": "sum", "measure": "cost"}]}}]
    bad_unfilt = _ask(client, "Total cost of scaffold-heavy jobs?", use_live_ai=True)
    assert bad_unfilt["explanation"] != "live", bad_unfilt

    state["envelopes"] = [{"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "activities", "op": "avg", "measure": "people"}]}}]
    ok_avg_ppl = _ask(client, "What is the average number of people per task?", use_live_ai=True)
    assert ok_avg_ppl["explanation"] == "live" and "14.31" in _said(ok_avg_ppl), ok_avg_ppl

    # Qualified average on activities with unknown qualifier MUST NOT bypass local_rejected.
    state["envelopes"] = [{"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "activities", "op": "avg", "measure": "people"}]}}]
    bad_qual_avg = _ask(client, "What is the average crew size on scaffold-heavy tasks?", use_live_ai=True)
    assert bad_qual_avg["explanation"] != "live", bad_qual_avg

    # (b) Grouped rank-then-aggregate preserves _rank_by (top 10 jobs by hours, summed by area != all 200 jobs).
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "work", "op": "sum", "measure": "hours", "by": "area", "rank_by": "hours", "selection_mode": "top", "limit": 10}]},
    }]
    grp_rank = _ask(client, "Show hours by area for the top 10 highest-hour jobs", use_live_ai=True)
    assert grp_rank["explanation"] == "live" and "top 10" in grp_rank["reading"].lower(), grp_rank
    assert len(grp_rank["tables"][0]["records"]) == 10, grp_rank

    # (c) Negated over-capacity ("not over capacity") MUST reject gap > 0.
    state["envelopes"] = [{"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "trades", "op": "list", "where": [{"field": "gap", "op": ">", "value": "0"}]}]}}]
    bad_neg_oc = _ask(client, "Which trades are not over capacity?", use_live_ai=True)
    assert bad_neg_oc["explanation"] != "live", bad_neg_oc

    # (d) prior_basis after a list narrowing ("Which of those are mandatory?") MUST keep mandatory=yes.
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "work", "op": "list", "measure": "cost", "rank_by": "cost", "selection_mode": "top", "limit": 10}]},
    }]
    lb0 = _ask(client, "Show the top 10 jobs by cost", use_live_ai=True)
    assert lb0["explanation"] == "live", lb0
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "work", "op": "list", "where": [{"field": "mandatory", "op": "=", "value": "yes"}], "from_prior": "same_population"}]},
    }]
    lb1 = _ask(client, "Which of those are mandatory?", use_live_ai=True, turn=lb0["turn"])
    assert lb1["explanation"] == "live", lb1
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "work", "op": "sum", "measure": "cost", "from_prior": "prior_basis"}]},
    }]
    lb2 = _ask(client, "What is the total cost?", use_live_ai=True, turn=lb1["turn"])
    assert lb2["explanation"] == "live" and "mandatory = yes" in lb2["reading"].lower(), lb2

    # (e) Retry error never leaks server-resolved prior activity ID and non-synthetic Pydantic error never raises 422.
    state["calls"].clear()
    state["envelopes"] = [
        {"action": "execute", "route": "tool", "tool_name": "delay", "tool_args": {"amount": 2, "unit": "shift"}},
        {"action": "execute", "route": "tool", "tool_name": "delay", "tool_args": {"amount": 2, "unit": "shift"}},
    ]
    leak_chk = _ask(client, "What if it starts 2 shifts late on E-5101B?", use_live_ai=True, turn=d0["turn"])
    assert leak_chk["explanation"] != "live", leak_chk
    assert all("ACT-5A-100" not in call[1]["user_prompt"] for call in state["calls"]), state["calls"]

    state["calls"].clear()
    state["envelopes"] = [
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "work", "op": "alice@corp.example"}]}},
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "work", "op": "count"}]}},
    ]
    no_422 = _ask(client, "How many jobs are in 510-C?", use_live_ai=True)
    assert no_422["explanation"] in {"live", "fallback"}
    assert all("alice@corp.example" not in call[1]["user_prompt"] for call in state["calls"]), state["calls"]

    # (f) Whole-outage delay containing pronoun "it" does NOT bind to prior turn's activity,
    #     while ambiguous deictic + passing outage/turnaround mention MUST refuse instead of running whole-outage.
    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "delay", "tool_args": {"amount": 2, "unit": "shift"}}]
    whole_d = _ask(client, "What if the whole outage starts 2 shifts late? Is it still feasible?", use_live_ai=True, turn=d0["turn"])
    assert whole_d["explanation"] == "live" and whole_d["validated_plan"]["args"].get("activity") is None, whole_d
    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "delay", "tool_args": {"amount": 2, "unit": "shift"}}]
    whole_cp = _ask(client, "What if the whole outage starts 2 shifts late? Does the critical path change?", use_live_ai=True, turn=d0["turn"])
    assert whole_cp["explanation"] == "live" and whole_cp["validated_plan"]["args"].get("activity") is None, whole_cp

    for amb_delay_q in (
        "What if it starts 2 shifts late? Does the turnaround still finish on time?",
        "What if that activity slips 2 shifts, does it push the outage?",
        "What if it starts 2 shifts late? Does the turnaround stay feasible?",
        "What if it starts 2 shifts late? Is the whole turnaround still feasible?",
        "What if it slips 2 shifts? Does the turnaround slip?",
        "What if its start slips 2 shifts? Does the turnaround slip?",
        "What if that job starts 2 shifts late? Is the whole turnaround still feasible?",
        "What if the catalyst work slips 2 shifts, delaying the schedule?",
        "What if the exchanger cleaning slips 2 shifts? Does that delay the schedule?",
    ):
        state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "delay", "tool_args": {"amount": 2, "unit": "shift"}}]
        amb_d = _ask(client, amb_delay_q, use_live_ai=True, turn=d0["turn"])
        assert amb_d["explanation"] != "live", (amb_delay_q, amb_d)

    # (g) Plain activity average allowlist (reached when local_rejected is True) binds the model's measure strictly
    #     to the noun named in the question and forbids invented filters/grouping/ranking on the bypass.
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "activities", "op": "avg", "measure": "float_hours"}]},
    }]
    wrong_avg = _ask(client, "What is the average number of people per task?", use_live_ai=True)
    assert wrong_avg["explanation"] == "fallback", wrong_avg


def test_live_route_cypher_match_prop_shift_in_list_runtime_error_and_compare_deictic(live_env, monkeypatch) -> None:
    from twin.analyst import _verify_cypher_grounding
    from twin.analyst_cypher import EvidenceUnavailable

    client, state = live_env

    # 1. WHERE w.match = 'needs_review' is not split on '.match'
    _verify_cypher_grounding(
        "Which work requests still need review?",
        "MATCH (w:Work) WHERE w.match = 'needs_review' RETURN w.id AS id LIMIT 20",
        allow_or_clarify=False,
    )

    # 2. 24 IN a.shift grounds shift 24 cleanly
    _verify_cypher_grounding(
        "Which activities run on shift 24?",
        "MATCH (a:Activity) WHERE 24 IN a.shift RETURN a.id AS id LIMIT 20",
        allow_or_clarify=False,
    )

    # 3. Same-field IN [...] on Cypher and table passes disjunction guard cleanly
    state["envelopes"] = [{
        "action": "execute",
        "route": "cypher",
        "cypher": "MATCH (o:Order) WHERE o.status IN ['Ordered', 'In Transit'] RETURN o.id AS id, o.status AS status LIMIT 20",
    }]
    in_cyp = _ask(client, "Which orders are Ordered or In Transit?", use_live_ai=True)
    assert in_cyp["explanation"] == "live" and in_cyp["facts"], in_cyp

    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "orders", "op": "list", "where": [{"field": "status", "op": "in", "value": "Ordered,In Transit"}]}]},
    }]
    in_tbl = _ask(client, "Which orders are Ordered or In Transit?", use_live_ai=True)
    assert in_tbl["explanation"] == "live" and in_tbl["facts"], in_tbl

    # 4. Deictic compare without prior scope_option is refused (never defaults to all-options table)
    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "compare", "tool_args": {}}]
    no_opt = _ask(client, "Compare that option.", use_live_ai=True)
    assert no_opt["explanation"] != "live", no_opt
    assert not no_opt["tables"], no_opt

    # 5. Unsupported response never poisons Threads with source="unsupported"
    state["envelopes"] = [{"action": "unsupported", "route": "none", "reason_code": "outside_scope"}]
    unsup = _ask(client, "What will crude oil prices be in 2030?", use_live_ai=True)
    assert not unsup["facts"]

    # 6. RuntimeError from run_cypher is caught gracefully (no HTTP 500)
    import twin.analyst as analyst_mod

    def _boom_cypher(*_args, **_kwargs):
        raise RuntimeError("relate execution timeout")

    monkeypatch.setattr(analyst_mod, "run_cypher", _boom_cypher)
    state["envelopes"] = [{
        "action": "execute",
        "route": "cypher",
        "cypher": "MATCH (w:Work) WHERE w.area = '510-B' RETURN count(w) AS total LIMIT 10",
    }]
    err_cyp = _ask(client, "How many jobs are in 510-B?", use_live_ai=True)
    assert err_cyp["explanation"] != "live"

    # 7. EvidenceUnavailable from validate_tool_call is caught as refused (no HTTP 503)
    def _unavail_tool(*_args, **_kwargs):
        raise EvidenceUnavailable("Schedule evidence is not issued at this milestone.")

    monkeypatch.setattr(analyst_mod, "validate_tool_call", _unavail_tool)
    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "compare", "tool_args": {"option": "hold"}}]
    unav = _ask(client, "Summarize the hold option", use_live_ai=True)
    assert not unav["facts"] and "not issued" in unav["limit"].lower()


def test_pr96_disjunction_in_unknown_qualifier_and_selected_shift_privacy(live_env):
    """Enforce full same-field IN disjunction coverage, unknown-qualifier blocking, and zero shift-ID leakage."""
    client, state = live_env

    # 1. One-branch IN, dropped 3rd branch, cross-field OR, and tool bypass must NOT release held disjunction refusal.
    for q_or, bad_env in (
        (
            "Which orders are Ordered or In Transit?",
            {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "orders", "op": "list", "where": [{"field": "status", "op": "in", "value": "In Transit"}]}]}},
        ),
        (
            "Which orders are Ordered or In Transit?",
            {"action": "execute", "route": "cypher", "cypher": "MATCH (o:Order) WHERE o.status IN ['In Transit'] RETURN o.id AS id LIMIT 20"},
        ),
        (
            "Which orders are Ordered or In Transit?",
            {"action": "execute", "route": "cypher", "cypher": "MATCH (o:Order) WHERE o.status IN ['In Transit', 'In Transit'] RETURN o.id AS id LIMIT 20"},
        ),
        (
            "Which orders are At Risk, Ordered, or In Transit?",
            {"action": "execute", "route": "cypher", "cypher": "MATCH (o:Order) WHERE o.status IN ['Ordered', 'In Transit'] RETURN o.id AS id LIMIT 20"},
        ),
        (
            "Which jobs are mandatory or high risk?",
            {"action": "execute", "route": "cypher", "cypher": "MATCH (w:Work) WHERE w.risk IN ['High', 'Medium-High'] RETURN w.id AS id LIMIT 20"},
        ),
        (
            "Compare the hold or refill scope options",
            {"action": "execute", "route": "tool", "tool_name": "compare", "tool_args": {"option": "hold"}},
        ),
    ):
        state["envelopes"] = [bad_env]
        res = _ask(client, q_or, use_live_ai=True)
        assert not res["facts"] and not res["tables"], (q_or, bad_env, res)
        assert "or" in res["limit"].lower(), (q_or, res)

    # 2. Unknown qualifiers ("purple-status jobs", "pump signals", unbound "pump risks") are rejected even when grouped or filtered.
    for q_unk, unk_env in (
        (
            "How many purple-status jobs?",
            {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "work", "op": "count"}]}},
        ),
        (
            "How many purple-status jobs by area?",
            {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "work", "op": "count", "by": "area"}]}},
        ),
        (
            "How many mandatory purple-status jobs?",
            {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "work", "op": "count", "where": [{"field": "mandatory", "op": "=", "value": "yes"}]}]}},
        ),
        (
            "How many pump signals?",
            {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "signals", "op": "count"}]}},
        ),
        (
            "How many critical pump signals by status?",
            {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "signals", "op": "count", "by": "status"}]}},
        ),
        (
            "How many pump risks?",
            {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "risk", "op": "count"}]}},
        ),
    ):
        state["envelopes"] = [unk_env]
        res = _ask(client, q_unk, use_live_ai=True)
        assert res["explanation"] != "live", (q_unk, res)

    # Binding kind=pump on risk IS grounded and executes live.
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "risk", "op": "count", "where": [{"field": "kind", "op": "=", "value": "pump"}]}]},
    }]
    pump_risk_ok = _ask(client, "How many pump risks?", use_live_ai=True)
    assert pump_risk_ok["explanation"] == "live" and pump_risk_ok["facts"], pump_risk_ok

    # 3. Privacy: "this shift" sends selected_shift=true (never the panel shift integer) and binds q.shift server-side.
    state["calls"].clear()
    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "huddle", "tool_args": {}}]
    hud = _ask(client, "Give me the huddle brief for this shift", use_live_ai=True, shift=25)
    assert hud["explanation"] == "live" and "shift 25" in _said(hud).lower(), hud
    chat_calls = [kw for kind, kw in state["calls"] if kind == "chat"]
    assert len(chat_calls) == 1
    sent_payload = json.loads(chat_calls[0]["user_prompt"])
    assert sent_payload.get("selected_shift") is True
    assert "25" not in chat_calls[0]["user_prompt"]

    # Table "this shift" binds shift=25 server-side (enabling single-shift people sum on coverage).
    state["calls"].clear()
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "coverage", "op": "sum", "measure": "people"}]},
    }]
    cov = _ask(client, "How many people are assigned on this shift?", use_live_ai=True, shift=25)
    assert cov["explanation"] == "live" and cov["facts"], cov
    assert "shift=25" in (cov["validated_plan"]["reads"][0]["where"] or [])
    cov_calls = [kw for kind, kw in state["calls"] if kind == "chat"]
    assert len(cov_calls) == 1 and json.loads(cov_calls[0]["user_prompt"]).get("selected_shift") is True
    assert "25" not in cov_calls[0]["user_prompt"]

    # Roster "this shift" binds shift=25 server-side and catches day/night mismatch cleanly.
    state["calls"].clear()
    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "roster", "tool_args": {"rotation": "night"}}]
    mismatch = _ask(client, "Show the night roster for this shift", use_live_ai=True, shift=25)
    assert not mismatch["facts"] and "day shift" in mismatch["limit"].lower(), mismatch

    # 4. Unknown qualifiers on any position, across table/Cypher/tool, and risk by="kind" without kind=pump filter.
    for q_unk2, unk_env2 in (
        (
            "How many purple-status signals?",
            {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "signals", "op": "count"}]}},
        ),
        (
            "How many purple-status signals by status?",
            {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "signals", "op": "count", "by": "status"}]}},
        ),
        (
            "How many purple-status jobs?",
            {"action": "execute", "route": "cypher", "cypher": "MATCH (w:Work) RETURN count(w) AS total LIMIT 10"},
        ),
        (
            "How many pump risks by kind?",
            {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "risk", "op": "count", "by": "kind"}]}},
        ),
        (
            "How many pump risks by kind?",
            {"action": "execute", "route": "cypher", "cypher": "MATCH (r:Risk) RETURN r.kind AS kind, count(r) AS total LIMIT 10"},
        ),
    ):
        state["envelopes"] = [unk_env2]
        res = _ask(client, q_unk2, use_live_ai=True)
        assert res["explanation"] != "live", (q_unk2, res)

    # 5. Padded NOT, enclosing NOT (...), and NOT IN must NOT release held disjunction refusal.
    for bad_not_cyp in (
        "MATCH (o:Order) WHERE NOT\n          o.status IN ['Ordered', 'In Transit'] RETURN o.id AS id LIMIT 20",
        "MATCH (o:Order) WHERE o.status NOT IN ['Ordered', 'In Transit'] RETURN o.id AS id LIMIT 20",
        "MATCH (o:Order) WHERE NOT (o.late = false AND o.status IN ['Ordered', 'In Transit']) RETURN o.id AS id LIMIT 20",
    ):
        state["envelopes"] = [{"action": "execute", "route": "cypher", "cypher": bad_not_cyp}]
        res_not = _ask(client, "Which orders are Ordered or In Transit?", use_live_ai=True)
        assert not res_not["facts"] and not res_not["tables"] and "or" in res_not["limit"].lower(), (bad_not_cyp, res_not)

    # 6. Relative shift wording ("current/next/previous shift") keeps relative text in prompt and binds offset server-side.
    state["calls"].clear()
    state["envelopes"] = [None]
    cur_blk = _ask(client, "What is blocking the current shift?", use_live_ai=True, shift=25)
    cur_calls = [kw for kind, kw in state["calls"] if kind == "chat"]
    assert len(cur_calls) == 1
    assert "current shift" in cur_calls[0]["user_prompt"].lower()
    assert "25" not in cur_calls[0]["user_prompt"]
    assert json.loads(cur_calls[0]["user_prompt"]).get("selected_shift") is True
    assert cur_blk["facts"] and any("shift 25" in f["text"].lower() or "simops" in f["text"].lower() for f in cur_blk["facts"])

    state["calls"].clear()
    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "huddle", "tool_args": {}}]
    next_hud = _ask(client, "Give me the huddle brief for the next shift", use_live_ai=True, shift=25)
    assert next_hud["explanation"] == "live" and "shift 26" in _said(next_hud).lower(), next_hud
    next_calls = [kw for kind, kw in state["calls"] if kind == "chat"]
    assert len(next_calls) == 1 and "25" not in next_calls[0]["user_prompt"] and "26" not in next_calls[0]["user_prompt"]
    assert json.loads(next_calls[0]["user_prompt"]).get("selected_shift") is True

    state["calls"].clear()
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "coverage", "op": "sum", "measure": "people"}]},
    }]
    prev_cov = _ask(client, "How many people are assigned on the previous shift?", use_live_ai=True, shift=25)
    assert prev_cov["explanation"] == "live" and prev_cov["facts"], prev_cov
    assert "shift=24" in (prev_cov["validated_plan"]["reads"][0]["where"] or [])
    prev_calls = [kw for kind, kw in state["calls"] if kind == "chat"]
    assert len(prev_calls) == 1 and "25" not in prev_calls[0]["user_prompt"] and "24" not in prev_calls[0]["user_prompt"]
    assert json.loads(prev_calls[0]["user_prompt"]).get("selected_shift") is True

    # 7. Tool route, unlinked Equipment table read, and Cartesian :Equipment Cypher cannot bypass equipment-kind check.
    for q_bypass, bad_bypass_env in (
        (
            "How many pump risks by kind?",
            {"action": "execute", "route": "tool", "tool_name": "discovery", "tool_args": {}},
        ),
        (
            "How many pump risks by kind?",
            {
                "action": "clarify",
                "route": "none",
                "options": [
                    {"route": "tool", "tool_name": "discovery", "tool_args": {}},
                    {"route": "tool", "tool_name": "decisions", "tool_args": {}},
                ],
            },
        ),
        (
            "How many pump risks by kind?",
            {
                "action": "execute",
                "route": "table",
                "table_plan": {
                    "reads": [
                        {"source": "equipment", "op": "count"},
                        {"source": "risk", "op": "count", "by": "kind"},
                    ]
                },
            },
        ),
        (
            "How many pump risks by kind?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (e:Equipment), (r:Risk) RETURN r.kind AS kind, count(r) AS total LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (e:Equipment), (r:Risk) WHERE e.tag = 'P-5101A' RETURN count(r) AS total LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (r:Risk) WHERE r.tag = 'C-5101' RETURN count(r) AS total LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (e:Equipment {kind: 'pump'}), (r:Risk)-[:ON_EQUIPMENT]->(e2:Equipment) RETURN count(r) AS total LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (e:Equipment), (r:Risk) WHERE e.kind = 'pump' AND NOT e.tag = r.tag RETURN count(r) AS total LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (r:Risk) OPTIONAL MATCH (r)-[:ON_EQUIPMENT]->(e:Equipment {kind: 'pump'}) RETURN count(r) AS total LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (r:Risk) WHERE r.kind IN ['pump', 'exchanger'] RETURN count(r) AS total LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "table",
                "table_plan": {
                    "reads": [
                        {"source": "risk", "op": "count", "where": [{"field": "kind", "op": "in", "value": "pump,exchanger"}]}
                    ]
                },
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "table",
                "table_plan": {
                    "reads": [
                        {"source": "equipment", "op": "count", "where": [{"field": "kind", "op": "=", "value": "pump"}]}
                    ]
                },
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (e:Equipment {kind: 'pump'}) RETURN count(e) AS total LIMIT 10",
            },
        ),
        (
            "How many pump signals?",
            {
                "action": "execute",
                "route": "table",
                "table_plan": {
                    "reads": [
                        {"source": "equipment", "op": "count", "where": [{"field": "kind", "op": "=", "value": "pump"}]}
                    ]
                },
            },
        ),
        (
            "How many pump signals?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (e:Equipment {kind: 'pump'}) RETURN count(e) AS total LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (e:Equipment), (r:Risk {kind: 'pump'}) RETURN count(e) AS total LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "table",
                "table_plan": {
                    "reads": [
                        {"source": "risk", "op": "count", "where": [{"field": "kind", "op": "=", "value": "pump"}]},
                        {"source": "equipment", "op": "count", "where": [{"field": "kind", "op": "=", "value": "pump"}]},
                    ]
                },
            },
        ),
        (
            "How many pump risks are on purchase orders?",
            {
                "action": "execute",
                "route": "table",
                "table_plan": {
                    "reads": [
                        {"source": "equipment", "op": "count", "where": [{"field": "kind", "op": "=", "value": "pump"}]}
                    ]
                },
            },
        ),
    ):
        state["envelopes"] = [bad_bypass_env]
        res_bp = _ask(client, q_bypass, use_live_ai=True)
        assert res_bp["explanation"] not in {"live", "clarified"}, (q_bypass, bad_bypass_env, res_bp)

    # Tool route (e.g. asset brief on a pump tag) cannot answer a signals question for that pump.
    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "asset", "tool_args": {"tag": "P-5101A"}}]
    sig_tool = _ask(client, "How many signals are on this pump?", use_live_ai=True, tag="P-5101A")
    assert sig_tool["explanation"] not in {"live", "clarified"}, sig_tool

    # "risk jobs/orders/tickets/permits" and Cypher size(collect(e)) equipment aggregates fail closed.
    for noun in ("jobs", "orders", "tickets", "permits"):
        q_rn = f"How many pump risk {noun}?"
        for bad_rn_env in (
            {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "equipment", "op": "count", "where": [{"field": "kind", "op": "=", "value": "pump"}]}]}},
            {"action": "execute", "route": "cypher", "cypher": "MATCH (e:Equipment {kind: 'pump'}) RETURN count(e) AS total LIMIT 10"},
            {"action": "execute", "route": "tool", "tool_name": "asset", "tool_args": {"tag": "P-5101A"}},
        ):
            state["envelopes"] = [bad_rn_env]
            res_rn = _ask(client, q_rn, use_live_ai=True, tag="P-5101A")
            assert res_rn["explanation"] not in {"live", "clarified"}, (q_rn, bad_rn_env, res_rn)

    state["envelopes"] = [{
        "action": "execute",
        "route": "cypher",
        "cypher": "MATCH (e:Equipment {kind: 'pump'})<-[:ON_EQUIPMENT]-(r:Risk {kind: 'pump'}) RETURN r.kind AS kind, size(collect(e)) AS total LIMIT 10",
    }]
    res_collect = _ask(client, "How many pump risks?", use_live_ai=True)
    assert res_collect["explanation"] not in {"live", "clarified"}, res_collect

    # "What risks" / "that risk" must trigger asks_discovery_risk, and WITH-renamed / OPTIONAL MATCH equipment aggregates fail closed.
    for q_wr, bad_wr_env in (
        (
            "What risks are on the pumps?",
            {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "equipment", "op": "count", "where": [{"field": "kind", "op": "=", "value": "pump"}]}]}},
        ),
        (
            "Show that risk for the vessels",
            {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "equipment", "op": "list", "where": [{"field": "kind", "op": "=", "value": "vessel"}]}]}},
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (e:Equipment {kind: 'pump'})<-[:ON_EQUIPMENT]-(r:Risk {kind: 'pump'}) WITH e AS equip, r RETURN r.kind AS kind, count(equip) AS total LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (e:Equipment {kind: 'pump'})<-[:ON_EQUIPMENT]-(r:Risk {kind: 'pump'}) WITH r, count(e) AS eq_cnt RETURN r.kind AS kind, eq_cnt LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (r:Risk {kind: 'pump'}) OPTIONAL MATCH (r)-[:ON_EQUIPMENT]->(e:Equipment) RETURN r.kind AS kind, size(collect(e)) AS total LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (e:Equipment {kind: 'pump'})<-[:ON_EQUIPMENT]-(r:Risk {kind: 'pump'}) WITH e AS equip, r ORDER BY equip.tag RETURN r.kind AS kind, count(equip) AS total LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (e:Equipment {kind: 'pump'})<-[:ON_EQUIPMENT]-(r:Risk {kind: 'pump'}) WITH e AS equip, r, count(equip) AS n ORDER BY n RETURN r.kind AS kind, n LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (e:Equipment {kind: 'pump'})<-[:ON_EQUIPMENT]-(r:Risk {kind: 'pump'}) WITH e.tag STARTS WITH 'P' AS pfx, count(e) AS n, r RETURN r.kind AS kind, n LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (e:Equipment {kind: 'pump'})<-[:ON_EQUIPMENT]-(r:Risk {kind: 'pump'}) WITH 'ORDER BY' AS lbl, e AS equip, r RETURN r.kind AS kind, count(equip) AS total LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (e:Equipment {kind: 'pump'})<-[:ON_EQUIPMENT]-(r:Risk {kind: 'pump'}) WITH e.tag + ',x' AS equip, r RETURN r.kind AS kind, count(equip) AS total LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (e:Equipment {kind: 'pump'})<-[:ON_EQUIPMENT]-(r:Risk {kind: 'pump'}) WITH {tag: e, kind: 'pump'} AS equip, r RETURN r.kind AS kind, count(equip) AS total LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (r:Risk) WHERE r.status = 'r.kind = \"pump\"' RETURN count(r) AS total LIMIT 10",
            },
        ),
        (
            "How many pump risks?",
            {
                "action": "execute",
                "route": "cypher",
                "cypher": "MATCH (e:Equipment {kind: 'pump'}), (r:Risk) WHERE r.status = '(e)-[:ON_EQUIPMENT]->(r)' RETURN count(r) AS total LIMIT 10",
            },
        ),
    ):
        state["envelopes"] = [bad_wr_env]
        res_wr = _ask(client, q_wr, use_live_ai=True)
        assert res_wr["explanation"] not in {"live", "clarified"}, (q_wr, bad_wr_env, res_wr)

    # Real r.kind = 'pump' placed after STARTS WITH stays inside mandatory_masked and executes live.
    state["envelopes"] = [{
        "action": "execute",
        "route": "cypher",
        "cypher": "MATCH (r:Risk) WHERE r.tag STARTS WITH 'P' AND r.kind = 'pump' RETURN count(r) AS total LIMIT 10",
    }]
    ok_sw = _ask(client, "How many pump risks?", use_live_ai=True)
    assert ok_sw["explanation"] == "live" and ok_sw["facts"], ok_sw

    # "Which POs are promised past the TAR start?" must NOT ground :History and MUST ground :Order.
    state["envelopes"] = [{
        "action": "execute",
        "route": "cypher",
        "cypher": "MATCH (h:History) RETURN count(h) AS total LIMIT 10",
    }]
    bad_hist_po = _ask(client, "Which POs are promised past the TAR start?", use_live_ai=True)
    assert bad_hist_po["explanation"] != "live", bad_hist_po
    state["envelopes"] = [{
        "action": "execute",
        "route": "cypher",
        "cypher": "MATCH (o:Order) WHERE o.late = true RETURN o.id AS id LIMIT 20",
    }]
    ok_ord_po = _ask(client, "Which POs are promised past the TAR start?", use_live_ai=True)
    assert ok_ord_po["explanation"] == "live" and ok_ord_po["facts"], ok_ord_po

    # 8. Relative-shift handover brief ("What changes next shift?") never invokes _compose with resolved shift integers.
    state["calls"].clear()
    state["envelopes"] = []
    handover_ans = _ask(client, "What changes next shift?", use_live_ai=True, shift=25, panel="shift")
    assert handover_ans["facts"]
    assert not [kw for kind, kw in state["calls"] if kind == "chat"], state["calls"]
