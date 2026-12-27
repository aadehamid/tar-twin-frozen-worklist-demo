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
from world_bundle_example import planning_app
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
        app = planning_app(scenario_dir=ROOT / "data/scenario", auth_mode="local")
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
    # Only the in-process model double can see these invented fixtures.
    monkeypatch.setattr("twin.app._planning_config", lambda **_: fake_from_env())
    monkeypatch.setattr("twin.app.resolve_authenticated_member", fake_member)
    monkeypatch.setattr(planning_answers, "call_live_decider", fake_decider)
    monkeypatch.setattr(planning_answers, "call_live_ai_chat", fake_chat)

    app = planning_app(scenario_dir=ROOT / "data/scenario", impactweb_client=FakeReader(), auth_mode="local")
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
    assert "Try Ask external AI for this wording" in r_avail["limit"]

    # live_access == "sign_in" (non-admin when AI is enabled)
    state["admin"] = False
    r_signin = _ask(client, unparseable, use_live_ai=False)
    assert not r_signin["facts"]
    assert "Sign in as an administrator to use Ask external AI" in r_signin["limit"]

    # live_access == "off"
    state["allow_ai"] = False
    r_off = _ask(client, unparseable, use_live_ai=False)
    assert not r_off["facts"]
    assert "Rephrase with a named measure, area, trade or record" in r_off["limit"]

    # Hard refusal NEVER shows "Try Ask external AI" even when live_access == "available".
    state["allow_ai"] = True
    state["admin"] = True
    r_eur = _ask(client, "Which jobs cost more than 100 EUR?", use_live_ai=False)
    assert not r_eur["facts"]
    assert "Try Ask external AI" not in r_eur["limit"]
    assert "USD" in r_eur["limit"]

    r_elec = _ask(client, "How many electricians work on shift 26?", use_live_ai=False)
    assert not r_elec["facts"]
    assert "Try Ask external AI" not in r_elec["limit"]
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
    for qual in ("welder", "scaffolding", "instrument", "rigging", "NDE", "critical"):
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




def test_deterministic_prior_basis_grouped_size_repairs_cutoff_and_retry(live_env):
    """Cover prior_basis, grouped expected_subject_size, repairs.condition refusal, T-3 cutoff, deictic delay, and retry short-circuit."""
    client, state = live_env

    # 1. prior_basis after narrowing count over ranked top 3 sums all 3 ranked jobs (4,896 hours).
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

    state["envelopes"] = [
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "work", "op": "sum", "measure": "hours", "from_prior": "prior_basis"}]}},
    ]
    t2 = _ask(client, "How many direct hours?", use_live_ai=True, turn=t1["turn"])
    assert t2["explanation"] == "live" and "4,896" in _said(t2), t2

    # 2. Grouped expected_subject_size ("all 3 areas") checks distinct group count (3), not row count.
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

    # 3. repairs.condition='temporary' rejected on table route; clean Cypher join runs live.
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
        "cypher": "MATCH (e:Equipment)<-[:ON_EQUIPMENT]-(r:Repair) MATCH (o:Order)-[:FOR_EQUIPMENT]->(e) WHERE r.closed = false AND o.late = true RETURN DISTINCT e.tag LIMIT 30",
    }]
    ok_rep_cyp = _ask(client, "Which equipment with open temporary repairs also has a late purchase order?", use_live_ai=True)
    assert ok_rep_cyp["explanation"] == "live" and "E-5101B" in _said(ok_rep_cyp) and "H-5101" in _said(ok_rep_cyp), ok_rep_cyp

    # 4. reviews.status='review_required' and trades gap > 0 execute live.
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

    # 5. T-0 work list cutoff refused up front at T-3 without invoking planner.
    state["calls"].clear()
    state["envelopes"] = []
    t3_ref = _ask(client, "Show the current work list at T-3", use_live_ai=True, as_of_month="T-3")
    assert len(state["calls"]) == 0 and not t3_ref["facts"] and "t-0" in t3_ref["limit"].lower(), t3_ref

    # 6. Deictic delay follow-up resolves prior inspected activity ID without leaking it to the model.
    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "timing", "tool_args": {"activity": "ACT-5A-100"}}]
    d0 = _ask(client, "When is ACT-5A-100 scheduled?", use_live_ai=True)
    assert d0["explanation"] == "live" and "shift 8" in _said(d0).lower(), d0

    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "delay", "tool_args": {"amount": 2, "unit": "shift"}}]
    d1 = _ask(client, "What if it starts 2 shifts late?", use_live_ai=True, turn=d0["turn"])
    assert d1["explanation"] == "live" and "ACT-5A-100" in _said(d1), d1

    # 7. Repeatedly invalid model plans short-circuit on identical repeat and never leak non-synthetic error text.
    state["calls"].clear()
    state["envelopes"] = [
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "signals", "op": "list", "measure": "tag"}]}},
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "signals", "op": "list", "measure": "tag"}]}},
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "signals", "op": "list", "measure": "tag"}]}},
    ]
    empty_ref = _ask(client, "Which operating signals are in critical exceedance?", use_live_ai=True)
    assert len(state["calls"]) == 2
    assert not empty_ref["facts"] and not empty_ref["tables"] and empty_ref["explanation"] == "fallback", empty_ref

    state["calls"].clear()
    state["envelopes"] = [
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "work", "op": "alice@corp.example"}]}},
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "work", "op": "count"}]}},
    ]
    no_422 = _ask(client, "How many jobs are in 510-C?", use_live_ai=True)
    assert no_422["explanation"] in {"live", "fallback"}
    assert all("alice@corp.example" not in call[1]["user_prompt"] for call in state["calls"]), state["calls"]

    # 8. Grouped rank-then-aggregate preserves _rank_by (top 10 jobs by hours, summed by area != all 200 jobs).
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "work", "op": "sum", "measure": "hours", "by": "area", "rank_by": "hours", "selection_mode": "top", "limit": 10}]},
    }]
    grp_rank = _ask(client, "Show hours by area for the top 10 highest-hour jobs", use_live_ai=True)
    assert grp_rank["explanation"] == "live" and "top 10" in grp_rank["reading"].lower(), grp_rank
    assert len(grp_rank["tables"][0]["records"]) == 10, grp_rank

    # 9. prior_basis after a list narrowing ("Which of those are mandatory?") keeps mandatory=yes.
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


def test_live_route_disjunction_in_runtime_error_and_compare_deictic(live_env, monkeypatch) -> None:
    from twin.analyst_cypher import EvidenceUnavailable

    client, state = live_env

    # 1. Positive multi-value IN [...] on Cypher and table passes disjunction guard cleanly.
    state["envelopes"] = [{
        "action": "execute",
        "route": "cypher",
        "cypher": "MATCH (o:Order) WHERE o.status IN ['Ordered', 'In Transit'] RETURN o.id AS id, o.status AS status LIMIT 20",
    }]
    in_cyp = _ask(client, "Which orders are Ordered or In Transit?", use_live_ai=True)
    assert in_cyp["explanation"] == "live" and in_cyp["facts"], in_cyp

    state["envelopes"] = [{
        "action": "execute",
        "route": "cypher",
        "cypher": "MATCH (o:Order) WHERE NOT (o.late = false) AND o.status IN ['Ordered', 'In Transit'] RETURN o.id AS id, o.status AS status LIMIT 20",
    }]
    in_cyp_prev_not = _ask(client, "Which orders are Ordered or In Transit?", use_live_ai=True)
    assert in_cyp_prev_not["explanation"] == "live" and in_cyp_prev_not["facts"], in_cyp_prev_not

    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "orders", "op": "list", "where": [{"field": "status", "op": "in", "value": "Ordered,In Transit"}]}]},
    }]
    in_tbl = _ask(client, "Which orders are Ordered or In Transit?", use_live_ai=True)
    assert in_tbl["explanation"] == "live" and in_tbl["facts"], in_tbl

    # 2. Single-value IN, duplicate IN, negated IN, and tool bypass do NOT release held disjunction refusal.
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
            "Which orders are Ordered or In Transit?",
            {"action": "execute", "route": "cypher", "cypher": "MATCH (o:Order) WHERE NOT\n  o.status IN ['Ordered', 'In Transit'] RETURN o.id AS id LIMIT 20"},
        ),
        (
            "Which orders are Ordered or In Transit?",
            {"action": "execute", "route": "cypher", "cypher": "MATCH (o:Order) WHERE NOT\to.status IN ['Ordered', 'In Transit'] RETURN o.id AS id LIMIT 20"},
        ),
        (
            "Which orders are Ordered or In Transit?",
            {"action": "execute", "route": "cypher", "cypher": "MATCH (o:Order) WHERE NOT (o.late = false AND NOT (o.status IN ['Ordered', 'In Transit'])) RETURN o.id AS id LIMIT 20"},
        ),
        (
            "Which orders are Ordered or In Transit?",
            {"action": "execute", "route": "cypher", "cypher": "MATCH (o:Order) WHERE o.late = true RETURN o.id AS id, 'o.status IN [''Ordered'', ''In Transit'']' AS note LIMIT 20"},
        ),
        (
            "Which orders are Ordered or In Transit?",
            {"action": "execute", "route": "cypher", "cypher": "MATCH (o:Order) WHERE o.status NOT IN ['Ordered', 'In Transit'] RETURN o.id AS id LIMIT 20"},
        ),
        (
            "Which orders are Ordered or In Transit?",
            {"action": "execute", "route": "cypher", "cypher": "MATCH (o:Order) WHERE NOT (o.late = false AND o.status IN ['Ordered', 'In Transit']) RETURN o.id AS id LIMIT 20"},
        ),
        (
            "Which orders are Ordered or In Transit?",
            {"action": "execute", "route": "cypher", "cypher": "MATCH (o:Order) WHERE NOT ((o.status IN ['Ordered', 'In Transit'])) RETURN o.id AS id LIMIT 20"},
        ),
        (
            "Which orders are Ordered or In Transit?",
            {"action": "execute", "route": "cypher", "cypher": "MATCH (o:Order) WHERE NOT (o.late = false) AND NOT (o.status IN ['Ordered', 'In Transit']) RETURN o.id AS id LIMIT 20"},
        ),
        (
            "Which orders are Ordered or In Transit?",
            {"action": "execute", "route": "cypher", "cypher": "MATCH (o:Order) WHERE o.status IN ['Ordered, In Transit'] RETURN o.id AS id LIMIT 20"},
        ),
        (
            "Which orders are Ordered or In Transit?",
            {"action": "execute", "route": "cypher", "cypher": "MATCH (o:Order) WHERE o.status IN ['Ordered', 'In Transit'] OR o.late = true RETURN o.id AS id LIMIT 20"},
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

    # 3. Deictic compare without prior scope_option is refused (never defaults to all-options table).
    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "compare", "tool_args": {}}]
    no_opt = _ask(client, "Compare that option.", use_live_ai=True)
    assert no_opt["explanation"] != "live" and not no_opt["tables"], no_opt

    # 4. Unsupported response never poisons Threads with source="unsupported".
    state["envelopes"] = [{"action": "unsupported", "route": "none", "reason_code": "outside_scope"}]
    unsup = _ask(client, "What will crude oil prices be in 2030?", use_live_ai=True)
    assert not unsup["facts"]

    # 5. RuntimeError from run_cypher is caught gracefully (no HTTP 500).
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

    # 5b. RuntimeError during stored Cypher clarification replay is caught gracefully (no HTTP 500).
    state["envelopes"] = [{
        "action": "clarify",
        "route": "none",
        "options": [
            {"route": "cypher", "cypher": "MATCH (w:Work) WHERE w.risk = 'High' RETURN count(w) AS total LIMIT 10"},
            {"route": "cypher", "cypher": "MATCH (w:Work) WHERE w.mandatory = true RETURN count(w) AS total LIMIT 10"},
        ],
    }]
    clar = _ask(client, "Show high risk or mandatory jobs", use_live_ai=True)
    assert clar["clarifications"]
    pick = _ask(
        client,
        "Show high risk or mandatory jobs",
        use_live_ai=True,
        turn=clar["turn"],
        choice_id=clar["clarifications"][0]["choice_id"],
    )
    assert not pick["facts"] and "could not run" in pick["limit"].lower()

    # 5c. drop_fields widens a prior filter cleanly while keeping other prior filters (zero row data leaked).
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "coverage", "op": "sum", "measure": "people", "where": [{"field": "trade", "op": "=", "value": "pipefitter"}, {"field": "area", "op": "=", "value": "510-B"}, {"field": "shift", "op": "=", "value": "26"}]}]},
    }]
    cov0 = _ask(client, "How many pipefitters work in 510-B on shift 26?", use_live_ai=True)
    assert cov0["explanation"] == "live" and "10" in _said(cov0), cov0
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "coverage", "op": "sum", "measure": "hours", "from_prior": "replace_filter", "drop_fields": ["area"]}]},
    }]
    cov1 = _ask(client, "What about all hours across all areas?", use_live_ai=True, turn=cov0["turn"])
    assert cov1["explanation"] == "live" and "120" in _said(cov1), cov1
    assert "area=510-B" not in (cov1["validated_plan"]["reads"][0]["where"] or [])
    assert "trade=pipefitter" in (cov1["validated_plan"]["reads"][0]["where"] or [])

    # 6. EvidenceUnavailable from validate_tool_call is caught as refused (no HTTP 503).
    def _unavail_tool(*_args, **_kwargs):
        raise EvidenceUnavailable("Schedule evidence is not issued at this milestone.")

    monkeypatch.setattr(analyst_mod, "validate_tool_call", _unavail_tool)
    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "compare", "tool_args": {"option": "hold"}}]
    unav = _ask(client, "Summarize the hold option", use_live_ai=True)
    assert not unav["facts"] and "not issued" in unav["limit"].lower()


def test_selected_shift_and_relative_shift_privacy(live_env) -> None:
    """Enforce zero shift-ID leakage to external LLMs for this/current/next/previous shift and handover briefs."""
    client, state = live_env

    # 1. Huddle "this shift" sends selected_shift=true (never the panel shift integer) and binds q.shift server-side.
    state["calls"].clear()
    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "huddle", "tool_args": {}}]
    hud = _ask(client, "Give me the huddle brief for this shift", use_live_ai=True, shift=25)
    assert hud["explanation"] == "live" and "shift 25" in _said(hud).lower(), hud
    chat_calls = [kw for kind, kw in state["calls"] if kind == "chat"]
    assert len(chat_calls) == 1
    assert json.loads(chat_calls[0]["user_prompt"]).get("selected_shift") is True
    assert "25" not in chat_calls[0]["user_prompt"]

    # 2. Table "this shift" binds shift=25 server-side (enabling single-shift people sum on coverage).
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

    # 3. Roster "this shift" binds shift=25 server-side and catches day/night mismatch cleanly.
    state["calls"].clear()
    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "roster", "tool_args": {"rotation": "night"}}]
    mismatch = _ask(client, "Show the night roster for this shift", use_live_ai=True, shift=25)
    assert not mismatch["facts"] and "day shift" in mismatch["limit"].lower(), mismatch

    # 4. Relative shift wording ("current/next/previous shift") keeps relative text in prompt and binds offset server-side.
    state["calls"].clear()
    state["envelopes"] = [None]
    cur_blk = _ask(client, "What is blocking the current shift?", use_live_ai=True, shift=25)
    cur_calls = [kw for kind, kw in state["calls"] if kind == "chat"]
    assert len(cur_calls) == 1 and "current shift" in cur_calls[0]["user_prompt"].lower()
    assert "25" not in cur_calls[0]["user_prompt"] and json.loads(cur_calls[0]["user_prompt"]).get("selected_shift") is True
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

    # 5. Relative-shift handover brief ("What changes next shift?") never invokes _compose with resolved shift integers.
    state["calls"].clear()
    state["envelopes"] = []
    handover_ans = _ask(client, "What changes next shift?", use_live_ai=True, shift=25, panel="shift")
    assert handover_ans["facts"]
    assert not [kw for kind, kw in state["calls"] if kind == "chat"], state["calls"]


@pytest.mark.parametrize("question", ["Show the equipment", "Show the equipment or the work requests"])
def test_clarification_explains_date_cutoff_without_reporting_graph_outage(live_env, question):
    client, state = live_env
    state["calls"].clear()
    state["envelopes"] = [{"action": "clarify", "route": "none", "options": [
        {"route": "cypher", "cypher": "MATCH (e:Equipment) RETURN e.tag"},
        {"route": "cypher", "cypher": "MATCH (w:Work) RETURN w.id"},
    ]}]
    reply = _ask(client, question, as_of_month="T-3", use_live_ai=True)
    assert reply["explanation"] == "refused" and not reply["tables"]
    assert "role or date cutoff" in reply["limit"] and "graph is available" not in reply["limit"]
    assert len([c for c in state["calls"] if c[0] == "chat"]) == 1


@pytest.mark.parametrize("route", ["table", "cypher"])
def test_unissued_read_is_not_cached_or_returned_as_an_error(live_env, monkeypatch, route):
    client, state = live_env
    monkeypatch.setattr(planning_answers, "store_validated_ai_cache", lambda *a, **kw: pytest.fail("cached unavailable plan"))
    payload = ({"table_plan": {"reads": [{"source": "work", "op": "count"}]}} if route == "table"
               else {"cypher": "MATCH (w:Work) RETURN count(w) AS n"})
    state["envelopes"] = [{"action": "execute", "route": route, **payload}]
    reply = _ask(client, "How many jobs are there?", as_of_month="T-3", use_live_ai=True)
    assert reply["explanation"] == "refused" and not reply["facts"] and not reply["tables"]


@pytest.mark.parametrize("route", ["table", "tool"])
def test_unavailable_during_execution_preserves_warning_and_skips_cache(live_env, monkeypatch, route):
    from twin import analyst
    from twin.observable import EvidenceUnavailable

    client, state = live_env
    monkeypatch.setattr(planning_answers, "store_validated_ai_cache", lambda *a, **kw: pytest.fail("cached incomplete result"))
    if route == "table":
        def unavailable(*args):
            raise EvidenceUnavailable("Missing repair register")
        monkeypatch.setattr(analyst.Evidence, "attach_repairs", unavailable)
        payload = {"table_plan": {"reads": [{"source": "work", "op": "count",
                   "where": [{"field": "open_repair", "op": "=", "value": "yes"}]}]}}
        question = "How many jobs have open temporary repairs?"
    else:
        def warn(e, out, call, **kwargs):
            out.warn("Missing repair register")
            return ""
        monkeypatch.setattr(analyst, "execute_typed_tool", warn)
        payload = {"tool_name": "compare", "tool_args": {"option": "hold"}}
        question = "Summarize the hold option"
    state["envelopes"] = [{"action": "execute", "route": route, **payload}]
    reply = _ask(client, question, use_live_ai=True)
    assert reply["explanation"] == "refused" and "Missing repair register" in reply["limit"]
    assert not reply["tables"] and not reply["facts"]


def test_graph_failure_during_clarification_does_not_crash(live_env, monkeypatch):
    from twin.analyst_cypher import CypherGraphCache

    def unavailable(*args, **kwargs):
        raise RuntimeError("Graph failed")

    monkeypatch.setattr(CypherGraphCache, "acquire", unavailable)
    client, state = live_env
    state["envelopes"] = [{"action": "clarify", "route": "none", "options": [
        {"route": "cypher", "cypher": "MATCH (e:Equipment) RETURN e.tag"},
        {"route": "cypher", "cypher": "MATCH (r:Risk) RETURN r.id"},
    ]}] * 3
    state["calls"].clear()
    reply = _ask(client, "Show the equipment", use_live_ai=True)
    assert not reply["clarifications"] and not reply["tables"] and not reply["facts"]
    assert reply["explanation"] == "refused"
    assert len([c for c in state["calls"] if c[0] == "chat"]) == 1


def test_click_prior_cypher_without_replanning(live_env):
    client, state = live_env
    state["envelopes"] = [
        {"action": "execute", "route": "table", "table_plan": {"reads": [
            {"source": "equipment", "op": "list", "where": [{"field": "tag", "op": "=", "value": "E-5101B"}]}
        ]}},
        {"action": "clarify", "route": "none", "options": [
            {"route": "cypher", "cypher": "MATCH (e:Equipment {tag: $prior_tag}) RETURN e.tag AS tag"},
            {"route": "cypher", "cypher": "MATCH (e:Equipment) RETURN e.tag AS tag"},
        ]},
    ]
    first = _ask(client, "Show equipment E-5101B", use_live_ai=True)
    question = "Show that equipment or all equipment"
    reply = _ask(client, question, use_live_ai=True, turn=first["turn"])
    assert len(reply["clarifications"]) == 2
    assert reply["clarifications"][0]["plan"]["params"]["prior_tag"] == "E-5101B"
    assert reply["clarifications"][0]["label"] != reply["clarifications"][1]["label"]
    state["calls"].clear()
    picked = _ask(client, question, use_live_ai=False, turn=reply["turn"],
                  choice_id=reply["clarifications"][0]["choice_id"])
    assert picked["tables"][0]["rows"] == [["E-5101B"]]
    assert not state["calls"]
    state["envelopes"] = [{"action": "execute", "route": "cypher",
                           "cypher": "MATCH (e:Equipment) WHERE e.tag IN $prior_tags RETURN e.tag AS tag"}]
    follow = _ask(client, "List those equipment tags", use_live_ai=True, turn=picked["turn"])
    assert follow["tables"][0]["rows"] == [["E-5101B"]]


def test_risk_failure_column_s3_021_no_fallback_prompt_cache_and_prior_bindings(live_env):
    client, state = live_env

    # 1. risk list with measure='excursion_hours' keeps all 5 columns including Failure mode
    state["calls"].clear()
    state["envelopes"] = [{
        "action": "execute",
        "route": "table",
        "table_plan": {"reads": [{"source": "risk", "op": "list", "measure": "excursion_hours", "where": [{"field": "excursion_hours", "op": ">", "value": "0"}]}]},
    }]
    rk = _ask(client, "Show discovery risk rows with positive excursion hours", use_live_ai=True)
    assert rk["explanation"] == "live" and rk["tables"], rk
    assert "Failure" in " ".join(rk["tables"][0]["columns"])
    assert state["calls"][0][1].get("cache_system_prompt") is True

    # 2. Invalid calendar avg(shift) followed by unsupported returns refused (never fallback)
    state["calls"].clear()
    state["envelopes"] = [
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "activities", "op": "avg", "measure": "shift"}]}},
        {"action": "unsupported", "route": "none", "reason_code": "unsupported_operation"},
    ]
    s3 = _ask(client, "What is the average shift number across all activities?", use_live_ai=True)
    assert s3["explanation"] == "refused", s3
    assert not s3["facts"] and not s3["tables"]

    # 3. Multi-turn Cypher receives prior_params names only (never tag values) and binds $prior_tag server-side
    state["calls"].clear()
    state["envelopes"] = [
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "equipment", "op": "list", "where": [{"field": "tag", "op": "=", "value": "E-5101B"}]}]}},
        {"action": "execute", "route": "cypher", "cypher": "MATCH (e:Equipment {tag: $prior_tag})-[:ON_EQUIPMENT]-(rk:Risk) RETURN e.tag, rk.probability LIMIT 10"},
    ]
    t0 = _ask(client, "Show equipment E-5101B", use_live_ai=True)
    assert t0["explanation"] == "live"
    t1 = _ask(client, "What is its discovery risk?", use_live_ai=True, turn=t0["turn"])
    assert t1["explanation"] == "live" and t1["tables"]
    t1_user = state["calls"][-1][1]["user_prompt"]
    assert "prior_tag" in t1_user and "E-5101B" not in t1_user

    # 4. Supplier tool follow-up after an orders turn binds prior order_id server-side
    state["calls"].clear()
    state["envelopes"] = [
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "orders", "op": "list", "where": [{"field": "id", "op": "=", "value": "PO-REF-A-2027-0122"}]}]}},
        {"action": "execute", "route": "tool", "tool_name": "supplier", "tool_args": {"amount": 7, "unit": "day"}},
    ]
    o0 = _ask(client, "Show order PO-REF-A-2027-0122", use_live_ai=True)
    assert o0["explanation"] == "live"
    o1 = _ask(client, "What if the supplier slips 7 days past the supplier promise?", use_live_ai=True, turn=o0["turn"])
    assert o1["explanation"] == "live" and o1["facts"] and o1["validated_plan"]["args"]["order_id"] == "PO-REF-A-2027-0122", o1.get("limit")

    # 5. Schema InvalidRead on attempt 0 followed by unsupported on attempt 1 gets attempt 2 retry when local_ok is true
    state["calls"].clear()
    state["envelopes"] = [
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "activities", "op": "list", "measure": "shift", "where": [{"field": "area", "op": "=", "value": "510-B"}]}]}},
        {"action": "unsupported", "route": "none", "reason_code": "unsupported_operation"},
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "activities", "op": "list", "where": [{"field": "area", "op": "=", "value": "510-B"}]}]}},
    ]
    rec = _ask(client, "Show scheduled activities in 510-B", use_live_ai=True)
    assert rec["explanation"] == "live" and rec["facts"], rec
    assert len(state["calls"]) == 3
    retry2 = json.loads(state["calls"][-1][1]["user_prompt"]).get("previous_validation_error", "")
    assert "not numeric on activities" in retry2 and "emit action='execute'" in retry2, retry2

    # 6. Clarification roster choice records option shift (not panel shift 24) and shiftless choice records no shift
    state["calls"].clear()
    state["envelopes"] = [{
        "action": "clarify",
        "route": "none",
        "options": [
            {"route": "tool", "tool_name": "roster", "tool_args": {"shift": 16}},
            {"route": "tool", "tool_name": "roster", "tool_args": {"trade": "welder"}},
        ],
    }]
    c_ros = _ask(client, "Show the shift 16 roster or all welders", use_live_ai=True, shift=24)
    assert len(c_ros["clarifications"]) == 2, c_ros
    picked_16 = _ask(
        client,
        "Show the shift 16 roster or all welders",
        use_live_ai=True,
        shift=24,
        turn=c_ros["turn"],
        choice_id=c_ros["clarifications"][0]["choice_id"],
    )
    assert picked_16["explanation"] == "clarified" and picked_16["facts"], picked_16
    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "roster", "tool_args": {"trade": "boilermaker", "use_prior": True}}]
    fu_16 = _ask(client, "Show the boilermaker roster for that crew", use_live_ai=True, shift=24, turn=picked_16["turn"])
    assert fu_16["explanation"] == "live" and fu_16["validated_plan"]["args"]["shift"] == 16, fu_16

    state["envelopes"] = [{
        "action": "clarify",
        "route": "none",
        "options": [
            {"route": "tool", "tool_name": "roster", "tool_args": {"trade": "welder"}},
            {"route": "tool", "tool_name": "roster", "tool_args": {"trade": "pipefitter"}},
        ],
    }]
    c_nosh = _ask(client, "Show all welders or all pipefitters on the roster", use_live_ai=True, shift=24)
    picked_nosh = _ask(
        client,
        "Show all welders or all pipefitters on the roster",
        use_live_ai=True,
        shift=24,
        turn=c_nosh["turn"],
        choice_id=c_nosh["clarifications"][0]["choice_id"],
    )
    assert picked_nosh["explanation"] == "clarified" and picked_nosh["facts"], picked_nosh
    state["envelopes"] = [{"action": "execute", "route": "tool", "tool_name": "roster", "tool_args": {"use_prior": True}}]
    fu_nosh = _ask(client, "Show the full roster for that crew", use_live_ai=True, shift=24, turn=picked_nosh["turn"])
    assert fu_nosh["explanation"] == "live" and fu_nosh["validated_plan"]["args"]["shift"] is None, fu_nosh

    # 7. Invalid SupplierArgs ID/tag pattern error guides model to action='unsupported' (no fallback ping-pong)
    state["calls"].clear()
    state["envelopes"] = [
        {"action": "execute", "route": "tool", "tool_name": "supplier", "tool_args": {"order_id": "BAD-ORDER-999", "amount": 5, "unit": "day"}},
        {"action": "unsupported", "route": "none", "reason_code": "out_of_scope"},
    ]
    bad_sup = _ask(client, "What if vendor order BAD-ORDER-999 slips 5 days?", use_live_ai=True)
    assert bad_sup["explanation"] == "refused" and not bad_sup["facts"], bad_sup
    sup_retry = json.loads(state["calls"][-1][1]["user_prompt"]).get("previous_validation_error", "")
    assert "action='unsupported'" in sup_retry and "pass tag instead" not in sup_retry, sup_retry

    # 7b. First-attempt action='unsupported' on ungrounded supplier ID honors refusal immediately (never falls back to panel/pack/prior order)
    state["calls"].clear()
    state["envelopes"] = [{"action": "unsupported", "route": "none", "reason_code": "out_of_scope"}]
    bad_sup_first = _ask(client, "What if supplier order BAD-ORDER-999 slips 5 days?", use_live_ai=True, tag="E-5101B")
    assert bad_sup_first["explanation"] == "refused" and not bad_sup_first["facts"] and len(state["calls"]) == 1, bad_sup_first

    state["calls"].clear()
    state["envelopes"] = [{"action": "unsupported", "route": "none", "reason_code": "out_of_scope"}]
    bad_sup_pack = _ask(client, "What if supplier order bad-order-999 slips 5 days?", use_live_ai=True, panel="pack", request_id="WR-5A-002", tag="E-5101B")
    assert bad_sup_pack["explanation"] == "refused" and not bad_sup_pack["facts"] and len(state["calls"]) == 1, bad_sup_pack

    state["calls"].clear()
    state["envelopes"] = [{"action": "unsupported", "route": "none", "reason_code": "out_of_scope"}]
    bad_sup_prior = _ask(client, "What if supplier order BAD-ORDER-999 slips 5 days?", use_live_ai=True, turn=o0["turn"], tag="E-5101B")
    assert bad_sup_prior["explanation"] == "refused" and not bad_sup_prior["facts"] and len(state["calls"]) == 1, bad_sup_prior

    state["calls"].clear()
    state["envelopes"] = [{"action": "unsupported", "route": "none", "reason_code": "out_of_scope"}]
    bad_sup_sel = _ask(client, "What if supplier order BAD-ORDER-999 for this equipment slips 5 days?", use_live_ai=True, tag="E-5101B")
    assert bad_sup_sel["explanation"] == "refused" and not bad_sup_sel["facts"] and len(state["calls"]) == 1, bad_sup_sel

    # 8. Cypher returning a single-tag list property (e.g. a.tag) records focus/prior_tag for Turn 1
    state["calls"].clear()
    state["envelopes"] = [
        {"action": "execute", "route": "cypher", "cypher": "MATCH (a:Activity {id: 'ACT-5A-100'}) RETURN a.id, a.tag LIMIT 10"},
        {"action": "execute", "route": "cypher", "cypher": "MATCH (e:Equipment {tag: $prior_tag})-[:ON_EQUIPMENT]-(rk:Risk) RETURN e.tag, rk.probability LIMIT 10"},
    ]
    lt0 = _ask(client, "Show activity ACT-5A-100 and its equipment tag", use_live_ai=True)
    assert lt0["explanation"] == "live" and lt0["tables"], lt0
    lt1 = _ask(client, "What is its discovery risk?", use_live_ai=True, turn=lt0["turn"])
    assert lt1["explanation"] == "live" and lt1["tables"], lt1
    assert "prior_tag" in state["calls"][-1][1]["user_prompt"]

    # 9. Grouping connections by 'origin' when already filtered to one origin (via from_prior) is rejected for retry
    state["calls"].clear()
    state["envelopes"] = [
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "connections", "op": "list", "where": [{"field": "origin", "op": "=", "value": "E-5101B"}]}]}},
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "connections", "op": "count", "by": "origin", "from_prior": "same_population"}]}},
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "connections", "op": "list", "from_prior": "same_population"}]}},
    ]
    cn0 = _ask(client, "Show connections for E-5101B", use_live_ai=True)
    assert cn0["explanation"] == "live" and cn0["tables"], cn0
    cn1 = _ask(client, "Show all connected equipment for it", use_live_ai=True, turn=cn0["turn"])
    assert cn1["explanation"] == "live" and cn1["validated_plan"]["reads"][0]["op"] == "list" and not cn1["validated_plan"]["reads"][0]["by"], cn1
    assert "Cannot group connections by 'origin'" in json.loads(state["calls"][-1][1]["user_prompt"]).get("previous_validation_error", "")

    # 10. Schema prompt and live route cover excursion_hours presence (>0), zero (=0), and whole-population reads
    from twin.analyst_schema import schema_prompt_summary

    summary = schema_prompt_summary()
    assert "status is the latest IOW state while excursion_hours is cumulative hours" in summary
    assert "filter where excursion_hours > 0 rather than status alone" in summary
    assert "for none or zero excursions filter where excursion_hours = 0 only" in summary
    assert "do not add an excursion_hours > 0 filter to whole-population lists, minimums, sums, or averages" in summary

    state["calls"].clear()
    state["envelopes"] = [
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "risk", "op": "list", "measure": "excursion_hours", "where": [{"field": "excursion_hours", "op": ">", "value": "0"}]}]}},
    ]
    exc_pos = _ask(client, "Which equipment in discovery risk has recorded IOW excursions?", use_live_ai=True)
    assert exc_pos["explanation"] == "live" and exc_pos["validated_plan"]["reads"][0]["where"] == ["excursion_hours>0"], exc_pos
    pos_cols = [c.lower() for c in exc_pos["tables"][0]["columns"]]
    pos_idx = next(i for i, c in enumerate(pos_cols) if "excursion" in c)
    assert exc_pos["tables"][0]["rows"] and all(float(str(r[pos_idx]).replace(",", "").split()[0]) > 0 for r in exc_pos["tables"][0]["rows"]), exc_pos

    state["envelopes"] = [
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "signals", "op": "list", "measure": "excursion_hours", "where": [{"field": "excursion_hours", "op": "=", "value": "0"}]}]}},
    ]
    exc_zero = _ask(client, "Which operating signals have zero recorded excursions?", use_live_ai=True)
    assert exc_zero["explanation"] == "live" and exc_zero["validated_plan"]["reads"][0]["where"] == ["excursion_hours=0"], exc_zero
    z_cols = [c.lower() for c in exc_zero["tables"][0]["columns"]]
    z_idx = next(i for i, c in enumerate(z_cols) if "excursion" in c)
    assert exc_zero["tables"][0]["rows"] and all(float(str(r[z_idx]).replace(",", "").split()[0]) == 0 for r in exc_zero["tables"][0]["rows"]), exc_zero

    state["envelopes"] = [
        {"action": "execute", "route": "table", "table_plan": {"reads": [{"source": "signals", "op": "list", "measure": "excursion_hours", "order": "asc", "limit": 1, "selection_mode": "extreme"}]}},
    ]
    exc_min = _ask(client, "Which operating signal has the lowest excursion hours?", use_live_ai=True)
    assert exc_min["explanation"] == "live" and exc_min["validated_plan"]["reads"][0]["where"] == [], exc_min
    m_cols = [c.lower() for c in exc_min["tables"][0]["columns"]]
    m_idx = next(i for i, c in enumerate(m_cols) if "excursion" in c)
    assert exc_min["tables"][0]["rows"] and float(str(exc_min["tables"][0]["rows"][0][m_idx]).replace(",", "").split()[0]) == 0, exc_min
