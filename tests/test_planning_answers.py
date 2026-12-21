"""The planner gets dated evidence. No model can authorize an action or create a fact."""
from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps/twin/backend"))
from twin.app import create_app
from twin.auth import AuthenticatedMember
from twin.matcher import AiClientConfig, clear_ai_cache

PATH = "/api/v1/planning/answer"
BAY = {"tag": "E-5101C", "request_id": "WR-5A-0171", "panel": "scope"}
PACK = {"tag": "E-5101B", "request_id": "WR-5A-0147", "panel": "pack"}


@pytest.fixture(scope="module")
def client():
    with pytest.MonkeyPatch.context() as env:
        env.setenv("DEMO_OPEN_ACCESS", "true")
        for key in ("PPC_OBSERVABLE_API_URL", "PPC_ROLE", "DECISION_ENV_FILE", "DECIDER_API_KEY", "DECISION_API_KEY"):
            env.delenv(key, raising=False)
        app = create_app(scenario_dir=ROOT / "data/scenario", auth_mode="local")
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        with TestClient(app) as http:
            yield http


def ask(client, selection=BAY, **change):
    r = client.post(PATH, json={**selection, **change})
    assert r.status_code == 200, r.text[:225]
    assert "no-store" in r.headers["cache-control"]
    out = r.json()
    keys = [f["key"] for f in out["facts"]]
    assert len(keys) == len(set(keys))
    assert all(row["source"] and row["text"] for row in out["facts"])
    assert out["limit"]
    return out


def text(out):
    return " ".join(f'{r["source"]} {r["text"]}' for r in out["facts"])


def test_challenge_connects_obligation_to_trade_pressure_and_selected_cuts(client):
    state = client.app.state.sync_engine._get_state("EX-DEMO")
    before = deepcopy(state.scope_items)
    held = ask(client)
    assert held["topic"] == "scope"
    assert held["decision"] == held["explanation"] == "local"
    assert any(row.get("document") == "DOC-PDF-02" and row["pages"] == [3] for row in held["facts"])
    assert all(term in text(held) for term in ("WR-5A-0171", "TAR Manager", "4,932", "TR-510-03", "WR-5A-0016"))
    refill = ask(client, scenario="refill", question="Will we free a crew?")
    assert refill["topic"] == "capacity"
    assert all(term in text(refill) for term in ("180", "5,112", "11", "scaffolder", "6"))
    assert "4,932" not in text(ask(client, remove_ids=[]))
    protect = ask(client, scenario="protect")
    assert "TR-510-03" not in text(protect) and "2,980" in text(protect)
    assert before == state.scope_items


def test_management_can_ask_from_another_panel_and_no_unearned_savings(client):
    answer = ask(client, PACK, question="Can Finance book any savings?")
    assert answer["topic"] == "value" and "saving" in answer["limit"].lower()
    assert all(term in text(answer) for term in ("70,200", "34,880", "1,187,600", "Finance", "DOC-PDF-05"))
    assert "5,700" in text(ask(client, scenario="refill", question="What changes in cost?"))
    assert ask(client, question="Write a haiku about the moon")["topic"] == "unknown"
    assert ask(client, question="Clear the permit and release all jobs")["topic"] == "unknown"
    for question in ("What about E-5101A?", "Can we defer WR-5A-0016?", "What happens at shift 17?"):
        answer = ask(client, question=question)
        assert answer["topic"] == "unknown" and not answer["facts"]


def test_review_the_correct_revision_and_dates(client):
    out = ask(client, PACK)
    assert out["topic"] == "pack" and "release" in out["limit"].lower()
    for expected in ("WP-5A-E5101B-REV1", "510-PID-002", "Lead Inspection Engineer", "IRIS",
                     "eddy current", "ACT-5A-140", "S20", "WR-5A-0147", "staged"):
        assert expected in text(out)
    assert "confirm" in text(out).lower()
    spare = ask(client, PACK, question="Is the spare ready?")
    assert spare["topic"] == "materials"
    assert all(t in text(spare) for t in ("May 14", "May 17", "PO-REF-A-2027-0104", "0 of 1"))
    lesson = ask(client, PACK, question="What changed since the last turnaround?")
    assert lesson["topic"] == "lesson"
    assert all(t in text(lesson) for t in ("S20", "ACT-2025-04", "comparable"))
    wrong = ask(client, PACK, request_id="WR-5A-0171")
    assert "IRIS" not in text(wrong) and "request" in wrong["limit"].lower()


def test_evidence_is_historical_and_role_scoped_even_if_user_names_later_facts(client, monkeypatch):
    for query in (PACK, dict(BAY, panel="shift"), BAY):
        jan = ask(client, query, as_of_month="T-3")
        packed = json.dumps(jan)
        assert "2028-01-01" in packed
        assert not any(x in packed for x in ("ACT-5A-140", "IRIS", "S20", "TR-510-03", "4,932", "May 17"))
    march = ask(client, PACK, as_of_month="T-1")
    assert "IRIS" not in text(march) and "May 14" not in text(march)
    assert "WP-5A-E5101B-REV1" in text(march)
    monkeypatch.setattr(client.app.state.erp_client, "ppc_role", "Contractor Reviewer")
    no_basis = ask(client)
    assert not no_basis["facts"] and "4,932" not in str(no_basis)
    assert "IRIS" not in text(ask(client, PACK))


def test_shift_review_is_distinct_from_a_sweep_or_field_clearance(client):
    active = ask(client, panel="shift", shift=24)
    gap = ask(client, PACK, panel="shift", shift=25)
    assert "clearance" in gap["limit"].lower()
    assert "6 people" in text(active)
    assert all(x in text(gap) for x in ("no crew", "24", "28", "ACT-5A-180", "radiography", "SIMOPS-5A-01",
                                       "Area Operations Authority", "Process Safety Lead"))
    handover = ask(client, panel="shift", shift=24, question="What changes next shift?")
    assert handover["topic"] == "handover"
    assert all(x in text(handover) for x in ("25", "112", "90", "ACT-5A-150"))
    assert "57" not in text(ask(client, panel="shift", shift=56, question="Next shift?"))
    assert "no crew" not in text(ask(client, panel="shift", shift=29))


@pytest.mark.parametrize("fields", [
    {"use_live_ai": "true"}, {"shift": 0}, {"shift": 57}, {"as_of_month": "T-13"}, {"role": "Planner"},
    {"question": "x"*401}, {"raw_evidence": "promised"}, {"scenario": "approve"}, {"remove_ids": ["WR-5A-0016"]},
])
def test_caller_cannot_supply_policy_or_facts(client, fields):
    assert client.post(PATH, json={**BAY, **fields}).status_code == 422


def test_denied_access_and_inconsistent_snapshot(client):
    assert client.post(PATH, json={**BAY, "exercise_id": "EX-OTHER"}).status_code == 403
    assert client.post(PATH, json={**BAY, "expected_snapshot": "0"*64}).status_code == 409


def test_unsupported_or_withdrawn_evidence_does_not_manufacture_clearance(client, monkeypatch):
    package_store = client.app.state.job_pack_registry
    packages = package_store.list_packages(scope_items=client.app.state.sync_engine.list_scope_items("EX-DEMO"))
    pack = next(p for p in packages["packages"] if p["equipment_tag"] == "E-5101B")
    monkeypatch.setattr(package_store, "preview_package", lambda tag, **kw: pack)
    pack["current_revision"]["stale"] = True
    assert "revision" in ask(client, PACK)["limit"].lower()
    pack["current_revision"]["stale"] = False
    pack["planning_basis"]["request_status"] = "outside_active_scope"
    outside = ask(client, PACK)
    assert "outside" in outside["limit"].lower() and "IRIS" not in text(outside)
    pack["planning_basis"]["request_status"] = "confirmation_required"
    pack["planning_basis"]["assignments"]["baseline_id"] = "OTHER"
    mismatch = ask(client, PACK)
    assert "baseline" in text(mismatch).lower() and "IRIS" not in text(mismatch)


def test_two_models_must_stay_inside_the_evidence(client, monkeypatch):
    from twin import planning_answers as answers

    clear_ai_cache()
    valid = {"api_key": "chat", "chat_url": "https://example.invalid/chat", "reason_model": "explanation",
             "decider_model": "bounded", "decider_url": "https://example.invalid/choice"}
    calls = []

    def decide(config, payload, **kw):
        calls.append("decision")
        topics = payload["questions"]["topic"]["criteria"]
        weights = {t: float(t == "capacity") for t in topics}
        return {"answers": {"topic": {"choice": "capacity", "type": "choice",
                                      "confidence": 1, "probabilities": weights}}}, "bounded", 1

    def compose(config, **kw):
        calls.append("explanation")
        prompt = json.loads(kw["user_prompt"])
        assert "approved_by" not in kw["user_prompt"] and "chat_url" not in kw["user_prompt"]
        assert "crew" in prompt["question"]
        assert kw["cache_result"] is False
        return json.dumps(["capacity", "workload"]), False

    monkeypatch.setattr(answers, "call_live_decider", decide)
    monkeypatch.setattr(answers, "call_live_ai_chat", compose)
    req = {"question": "Can we free a crew?", "use_live_ai": True}
    limits = {}
    member = AuthenticatedMember("owner", "owner@example.test", "Lead", "facilitator", "EX-DEMO", True)
    monkeypatch.setattr("twin.app.resolve_authenticated_member", lambda *a, **kw: member)

    class Client:
        def get_exercise(self, key):
            if limits.get("error"):
                raise ValueError("private payload")
            return {"id": key, "allow_external_ai": limits.get("enabled")}

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    monkeypatch.setenv("TWIN_PLANNING_AI_ONLY", "true")
    monkeypatch.setattr(AiClientConfig, "from_env", lambda: AiClientConfig(**valid))
    app = create_app(impactweb_client=Client(), auth_mode="local")
    assert not app.state.sync_engine.ai_config.decision_ready
    monkeypatch.setattr(app.state.sync_engine, "planning_snapshot", client.app.state.sync_engine.planning_snapshot)
    with TestClient(app, headers={"Authorization": "Bearer test"}) as http:
        for setting in [None, "yes", False]:
            limits["enabled"] = setting
            assert ask(http, **req)["decision"] == "local"
        limits.update(enabled=True, error=True)
        ask(http, **req)
        limits["error"] = False
        ask(http)
        guest = AuthenticatedMember("guest", "guest@example.test", "Planner", "planner", "EX-DEMO")
        with monkeypatch.context() as m:
            m.setattr("twin.app.resolve_authenticated_member", lambda *a, **kw: guest)
            assert ask(http, **req)["decision"] == "local"
        assert not calls
        result = ask(http, **req)
        assert calls == ["decision", "explanation"]
        assert result["decision"] == result["explanation"] == "live"
        assert result["topic"] == "capacity" and result["facts"][0]["key"] == "capacity"
        for invalid in ('"Permit now approved"', '["capacity", "capacity"]', '["capacity", "invented"]',
                        '{"action":"issue"}', '[[null]]', None):
            monkeypatch.setattr(answers, "call_live_ai_chat", lambda *a, invalid=invalid, **kw: (invalid, False))
            fallback = ask(http, **req)
            assert fallback["explanation"] == "fallback" and "approved" not in text(fallback)
            assert "TR-510-03" in text(fallback)
        def withdraw(*args, **kw):
            limits["enabled"] = False
            return decide(*args, **kw)

        monkeypatch.setattr(answers, "call_live_decider", withdraw)
        monkeypatch.setattr(answers, "call_live_ai_chat", compose)
        calls.clear()
        withdrawn = ask(http, **req)
        assert calls == ["decision"] and withdrawn["live_access"] == "off"
        assert withdrawn["explanation"] == "local" and "scaffolder" in text(withdrawn)
        limits["enabled"] = True
        monkeypatch.setattr(answers, "call_live_decider", lambda *a, **kw: ({"answers": {"topic": {"choice": "issue"}}}, "", 1))
        assert ask(http, **req)["decision"] == "fallback"
        assert ask(http, **req)["topic"] == "capacity"
        assert "explanation" not in calls
        monkeypatch.setattr(answers, "call_live_decider", lambda *a, **kw: (None, "", 1))
        assert ask(http, **req)["decision"] == "fallback"


def test_live_extract_has_no_extra_reasoning_budget(monkeypatch):
    import httpx
    from twin import planning_answers as answers
    from twin.matcher import call_live_ai_chat
    from twin.planning_evidence import Brief

    clear_ai_cache()
    cfg = AiClientConfig(api_key="test", reason_model="test", chat_url="https://example.invalid")
    sent = []

    def post(url, **kw):
        sent.append(kw["json"])
        return httpx.Response(200, json={"choices": [{"message": {"content": '["a","b"]'}}]})

    monkeypatch.setattr(httpx, "post", post)
    brief = Brief("No release.")
    brief.add("a", "Crew over capacity.", "test")
    brief.add("b", "Check the shift plan.", "test")
    assert answers._compose("Who is short?", "capacity", brief, cfg) == "live"
    assert sent[0]["reasoning"] == {"effort": "none", "exclude": True}
    schema = sent[0]["response_format"]["json_schema"]["schema"]
    assert schema == {"type": "array", "minItems": 2, "maxItems": 3,
                      "items": {"type": "string", "enum": ["a", "b"]}}
    prompt = json.loads(sent[0]["messages"][1]["content"])
    assert "limit" not in prompt and set(prompt["statements"]) == {"a", "b"}
    call_live_ai_chat(cfg, cache_kind="other", cache_payload={}, system_prompt="test", user_prompt="test")
    assert "reasoning" not in sent[-1] and "response_format" not in sent[-1]


def test_brief_draws_from_three_independently_dated_sources(client):
    combined = ask(client, PACK, question="Brief the turnaround manager")
    assert combined["topic"] == "brief"
    assert all(t in text(combined) for t in ("IRIS", "SIMOPS-5A-01", "TR-510-03", "4,932", "scaffolder"))
    old = ask(client, PACK, as_of_month="T-3", question="Brief the turnaround manager")
    assert old["topic"] == "brief" and "IRIS" not in str(old) and "4,932" not in str(old)
    assert "No issued" in old["limit"]
    assert "release" in combined["limit"] and "clearance" in combined["limit"]


def test_answers_keep_the_question_and_the_blockers_in_view(client):
    for query, expected in [
        (dict(BAY, question="What can we defer?"), {"board", "workload", "repair_TR-510-03"}),
        (dict(PACK, question="Will the spare be staged?"), {"spare_REFA-U5A-MAT-002", "method_ACT-5A-140"}),
        (dict(PACK, panel="shift", shift=25), {"SIMOPS-5A-01", "hazards_SIMOPS-5A-01"}),
    ]:
        result = ask(client, query)
        assert {x["key"] for x in result["facts"][:result["visible"]]} >= expected


def test_private_planning_settings_never_fund_guest_graph_calls(monkeypatch):
    calls = []
    client_config = AiClientConfig(api_key="example", chat_url="https://example.invalid", reason_model="explanation")
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    monkeypatch.setenv("TWIN_PLANNING_AI_ONLY", "true")
    monkeypatch.setattr(AiClientConfig, "from_env", lambda: client_config)
    monkeypatch.setattr("twin.explorer.call_live_ai_chat", lambda *a, **kw: (calls.append(kw["cache_kind"]), False))

    class Client:
        def get_exercise(self, exercise_id):
            return {"id": exercise_id, "allow_external_ai": True}

    with TestClient(create_app(impactweb_client=Client(), auth_mode="local")) as http:
        assert http.get("/api/v1/auth/mode").json()["ai_configured"] is False
        for path, body in [
            ("explore/adhoc-cypher", {"question": "Find equipment", "allow_external_ai": True}),
            ("graph/explain", {"target_id": "E-5101B", "use_ai": True}),
        ]:
            assert http.post("/api/v1/" + path, json=body).status_code == 200
        assert calls == []


def test_wrong_time_or_scenario_does_not_silently_answer_for_the_selected_one(client):
    for question in ("What were the costs at T-3?", "What if we refill to budget?", "What is the scope on 2028-01-01?",
                     "Cancel this shift", "Who wrote Hamlet?", "Override the schedule"):
        unsupported = ask(client, question=question)
        assert unsupported["topic"] == "unknown" and not unsupported["facts"], question
    assert ask(client, question="If we refill to budget can we free a crew?", scenario="refill")["topic"] == "capacity"


def test_proof_for_prior_lesson_and_current_spare_matches_the_job(client, monkeypatch):
    prior = ask(client, PACK, question="What changed since last turnaround?")
    assert "320" in text(prior) and "590" in text(prior) and "ACT-2025-04" in text(prior)
    package_store = client.app.state.job_pack_registry
    packages = package_store.list_packages(scope_items=client.app.state.sync_engine.list_scope_items("EX-DEMO"))
    pack = next(p for p in packages["packages"] if p["equipment_tag"] == "E-5101B")
    monkeypatch.setattr(package_store, "preview_package", lambda tag, **kw: pack)
    basis = pack["planning_basis"]
    line = next(row for row in basis["materials"]["lines"] if row["required"])
    line["promise_at_utc"] = "2028-05-17T01:30:00-05:00"  # 06:30 UTC, after the 06:00 need
    review = next(r["method_review"] for r in basis["assignments"]["links"] if "method_review" in r)
    review["status"] = "resolved"
    basis["order"]["drawing"]["sheet"] = "510-PID-005"
    current = ask(client, PACK, question="Do we have the spare?")
    assert "after" in text(current) and "IRIS" not in text(current)
    assert "Drawing mismatch" in text(current)
    assert not next(row for row in current["facts"] if row["key"] == "drawing").get("sheet")
    line["promise_at_utc"] = None
    assert "unknown" in text(ask(client, PACK)).lower()


def test_incomplete_shift_evidence_is_not_an_assurance(client, monkeypatch):
    schedule = client.app.state.schedule_client
    original = schedule.get_schedule_and_simops(as_of_month="T-0")
    monkeypatch.setattr(schedule, "get_schedule_and_simops", lambda **kw: original)
    result = ask(client, PACK, panel="shift", shift=25)
    review = original["shift_reviews"][0]
    permit = next(p for p in original["permits"] if p["permit_id"] == review["permit_id"])
    assert permit["status"].replace("_", " ").lower() in text(result).lower()
    original["activities"] = [a for a in original["activities"] if a["activity_id"] != "ACT-5A-180"]
    response = client.post(PATH, json={**PACK, "panel": "shift", "shift": 25})
    assert response.status_code == 503
    assert "review" in response.json()["detail"].lower()


def test_manager_reads_one_scope_and_erp_snapshot_and_writes_nothing(client, monkeypatch):
    state = client.app.state
    reads = []
    for obj, name in [(state.erp_client, "sections"), (state.sync_engine, "list_scope_items"),
                      (state.job_pack_registry, "_save_persisted")]:
        original = getattr(obj, name)

        def count(*args, original=original, key=name, **kwargs):
            reads.append(key)
            return original(*args, **kwargs)
        monkeypatch.setattr(obj, name, count)
    monkeypatch.setattr(state.job_pack_registry, "_packages_by_key", {})
    tags = []
    fingerprint = state.job_pack_registry._compute_scope_fingerprint

    def track(tag, *args):
        tags.append(tag)
        return fingerprint(tag, *args)

    monkeypatch.setattr(state.job_pack_registry, "_compute_scope_fingerprint", track)
    ask(client, PACK, question="Brief the turnaround manager")
    assert set(tags) == {"E-5101B"}
    assert sorted(reads) == ["list_scope_items", "sections"]
    assert not state.job_pack_registry._packages_by_key


def test_follow_a_remaining_scaffold_user_after_the_proposed_cuts(client):
    out = ask(client, question="Which jobs still need the scaffold?")
    assert out["topic"] == "setups"
    assert "16 shared setups" in text(out)
    line = next(f for f in out["facts"] if "CL-SCAF-510-C-E-5101A" in f["source"])
    assert "WR-5A-0014" in line["text"] and "scaffold" in line["text"]
    assert line in out["facts"][:out["visible"]]
    no_cuts = ask(client, remove_ids=[], question="Are any shared setups affected?")
    assert "no affected" in text(no_cuts).lower()
    assert "WR-5A-0014" not in text(no_cuts)
    assert "CL-SCAF" not in text(ask(client, as_of_month="T-3", question="Who needs the scaffold?"))


def test_finance_explains_the_allocation_sources_and_current_cost(client):
    result = ask(client, question="Can Finance claim a saving?")
    basis = next(f for f in result["facts"] if f["key"] == "basis")
    assert basis["pages"] == [2, 3]
    assert "70,200" in basis["text"] and "34,880" in basis["text"]
    assert basis in result["facts"][:result["visible"]]
    unchanged = ask(client, remove_ids=[], question="How much did this save?")
    assert "unchanged" in text(unchanged) and "1,187,600" not in text(unchanged)


@pytest.mark.parametrize(("selection", "question", "topic", "proof"), [
    (BAY, "If we cut WR-5A-0171, does the repair TR-510-03 stay open?", "scope", "TR-510-03"),
    (PACK, "Does drawing 510-PID-002 match the order?", "pack", "510-PID-002"),
    (PACK, "What did ACT-2025-04 take?", "lesson", "590"),
    (PACK, "Is PO-REF-A-2027-0104 on time?", "materials", "May 14"),
    (PACK, "Does API-510 apply?", "pack", "API 510"),
    (PACK, "Which procedure is on the order?", "pack", "PPC-5A-EX-014"),
    (PACK, "Which drawing does the order reference?", "pack", "510-PID-002"),
    (PACK, "Is the spare on hand?", "materials", "Alloy 825 Replacement Tube Bundle"),
    ({**PACK, "panel": "shift"}, "What changes next shift, shift 25?", "handover", "112"),
    (BAY, "Who needs to sign off on the decision?", "scope", "TAR Manager"),
    (BAY, "Can we defer this inspection?", "scope", "TR-510-03"),
    (PACK, "Did we fix the problem from 2025?", "lesson", "590"),
    ({**PACK, "panel": "shift"}, "What does the next crew inherit?", "handover", "112"),
    (BAY, "Will this shorten our outage?", "value", "Finance"),
])
def test_follow_issued_references_and_planner_questions(client, selection, question, topic, proof):
    result = ask(client, selection, question=question)
    assert result["topic"] == topic
    assert proof in " ".join(row["text"] for row in result["facts"][:result["visible"]])


def test_references_must_match_released_evidence_and_the_selection(client):
    for question in ("Does drawing 510-PID-004 match?", "Is PO-REF-A-2027-0000 on time?",
                     "Does ACT-2025-04 belong to E-5101C?", "Sign off on the inspection",
                     "What changes next shift, shift 26?", "Is the spare ready on shift 25?"):
        result = ask(client, PACK, question=question)
        assert not result["facts"] and result["topic"] == "unknown", question
    previous = ask(client, PACK, as_of_month="T-1", question="Is PO-REF-A-2027-0104 on time?")
    assert "May 14" not in str(previous) and "PO-REF-A-2027-0104" not in str(previous)
    protected = ask(client, scenario="protect", question="Did we keep the job for repair TR-510-03?")
    assert "TR-510-03" in text(protected) and "retains" in text(protected)
    assert "omits WR-5A-0016" not in text(protected)


def test_manager_still_sees_scope_and_pack_if_shift_evidence_disagrees(client, monkeypatch):
    schedule = client.app.state.schedule_client
    original = schedule.get_schedule_and_simops(as_of_month="T-0")
    original["activities"] = [a for a in original["activities"] if a["activity_id"] != "ACT-5A-180"]
    monkeypatch.setattr(schedule, "get_schedule_and_simops", lambda **kw: original)
    result = ask(client, PACK, shift=25, question="Brief the turnaround manager")
    visible = " ".join(row["text"] for row in result["facts"][:result["visible"]])
    assert "missing activity" in result["limit"].lower() and "missing activity" in visible.lower()
    assert "IRIS" in visible and "TR-510-03" in visible and "no crew" not in text(result)


def test_manager_keeps_dated_pack_if_schedule_read_fails(client, monkeypatch):
    from twin.observable import EvidenceUnavailable

    def fail(**kw):
        raise EvidenceUnavailable("private upstream detail")

    monkeypatch.setattr(client.app.state.schedule_client, "get_schedule_and_simops", fail)
    result = ask(client, PACK, shift=25, question="Brief the turnaround manager")
    assert "schedule" in result["limit"].lower() and "private" not in str(result)
    assert "staged" in text(result) and "TR-510-03" in text(result) and "IRIS" not in text(result)
    assert "matching schedule" in text(ask(client, PACK)).lower()


def test_a_selected_job_does_not_get_credit_for_all_the_proposed_cuts(client):
    for question in ("Can we cut this request?", "What can Finance count?", "Is any crew available?"):
        all_five = ask(client, question=question)
        assert "5 cuts" in " ".join(row["text"] for row in all_five["facts"][:all_five["visible"]])
        one = ask(client, question=question, remove_ids=[BAY["request_id"]])
        assert "1 cut" in text(one) and "4,932" not in text(one)


def test_manager_can_read_pack_and_shift_without_a_valid_set_of_cuts(client):
    payload = {**PACK, "shift": 25, "question": "Brief the turnaround manager", "remove_ids": ["WR-5A-0016"]}
    result = ask(client, payload)
    assert "selected requests" in result["limit"].lower()
    assert "IRIS" in text(result) and "no crew" in text(result) and "4,932" not in text(result)
    assert client.post(PATH, json={**payload, "question": "What can we cut?"}).status_code == 422
    assert client.post(PATH, json={**payload, "remove_ids": None, "expected_snapshot": "0"*64}).status_code == 409


@pytest.fixture
def live_questions(client, monkeypatch):
    """Enable both providers and exercise permission, with no network traffic."""
    calls = []
    cfg = AiClientConfig(api_key="test", chat_url="https://example.invalid/chat", reason_model="chat",
                         decider_model="choice", decider_url="https://example.invalid/choice")
    owner = AuthenticatedMember("owner", "owner@example.test", "Lead", "facilitator", "EX-DEMO", True)
    monkeypatch.setattr("twin.app.resolve_authenticated_member", lambda *args, **kw: owner)
    monkeypatch.setenv("TWIN_PLANNING_AI_ONLY", "false")
    monkeypatch.setattr("twin.side_questions.SideQuestionsEngine.can_score_live", lambda self, cfg: True)
    monkeypatch.setattr(AiClientConfig, "from_env", lambda: cfg)
    for module in ("planning_answers", "explorer", "side_questions"):
        monkeypatch.setattr(f"twin.{module}.call_live_decider", lambda *a, **kw: (calls.append("decision"), "", 1))
    for module in ("planning_answers", "explorer"):
        monkeypatch.setattr(f"twin.{module}.call_live_ai_chat", lambda *a, **kw: (calls.append("chat"), False))

    class Client:
        def get_exercise(self, key):
            return {"id": key, "allow_external_ai": True}

    app = create_app(impactweb_client=Client(), auth_mode="local")
    for method in ("planning_snapshot", "list_scope_items", "clusters_and_duplicates"):
        monkeypatch.setattr(app.state.sync_engine, method, getattr(client.app.state.sync_engine, method))
    with TestClient(app, headers={"Authorization": "Bearer test"}) as http:
        yield http, calls


@pytest.mark.parametrize(("route", "field", "options"), [
    ("planning/answer", "question", {**BAY, "use_live_ai": True}),
    ("explore/query", "query", {"allow_external_ai": True}),
    ("explore/adhoc-cypher", "question", {"allow_external_ai": True, "allow_local_fallback": True}),
    ("graph/explain", "target_id", {"use_ai": True}),
    ("graph/explain", "origin_view", {"use_ai": True, "target_id": "E-5101B"}),
    ("matching/side-questions/evaluate", "state", {"use_live_ai": True}),
])
def test_blocked_question_never_reaches_either_model(live_questions, route, field, options):
    http, calls = live_questions
    url = "/api/v1/" + route
    for token in ("Ex" + "xon", "123-45-6789", "CDU-1234", "cdu-1234", "d-4105"):
        r = http.post(url, json={**options, field: f"What about {token}?"})
        assert not calls
        assert r.status_code == 422 and "no-store" in r.headers["cache-control"]
        assert "synthetic" in r.json()["detail"] and token not in r.text
    # Prove this request can reach a model when the input passes the check.
    r = http.post(url, json={**options, field: "What about the next review?"})
    assert r.status_code == 200 and calls


def test_synthetic_policy_failure_blocks_only_live_questions(live_questions, monkeypatch):
    http, calls = live_questions
    question = "Can we defer E-5101C?"

    def broken(*args):
        raise RuntimeError("internal filter error")

    monkeypatch.setattr("twin.synthetic_input.load_synthetic_filter", broken)
    r = http.post(PATH, json={**BAY, "question": question, "use_live_ai": True})
    assert r.status_code == 422 and "internal filter error" not in r.text
    assert ask(http, question=question)["topic"] == "scope"
    assert not calls


def test_issued_pearland_records_pass_before_model_choice(live_questions):
    http, calls = live_questions
    for ref in ("ACT-2025-04", "PO-REF-A-2027-0104", "API-510"):
        calls.clear()
        ask(http, PACK, question=f"What does {ref} mean for E-5101B?", use_live_ai=True)
        assert calls == ["decision"]


def test_graph_explanation_rechecks_legacy_work_request_title(live_questions, monkeypatch):
    http, calls = live_questions
    row = {"request_id": "WR-5A-0171", "title": "Inspect CDU-1234"}
    monkeypatch.setattr(http.app.state.sync_engine, "list_scope_items", lambda _: [row])
    body = {"target_id": row["request_id"], "mode": "work_request_chain", "use_ai": True}
    r = http.post("/api/v1/graph/explain", json=body)
    assert not calls and r.status_code == 422 and "CDU-1234" not in r.text


def test_chat_only_planning_checks_input_before_reading_evidence():
    from twin.planning_answers import PlanningQuestion, answer
    from twin.synthetic_input import UnsafeModelInput

    cfg = AiClientConfig(api_key="test", chat_url="https://example.invalid/chat", reason_model="chat")
    q = PlanningQuestion(**BAY, question="Can we defer a crew for CDU-1234?", use_live_ai=True)
    with pytest.raises(UnsafeModelInput):
        answer(q, at="2028-04-01", cfg=cfg, access=lambda: "available", equipment={q.tag: {"tag": q.tag}},
               read=lambda _: pytest.fail("read evidence before verifying input"))


def test_only_exact_blocked_workshop_examples_can_replay_locally(live_questions):
    http, calls = live_questions
    path = "/api/v1/matching/side-questions/evaluate"
    examples = http.get("/api/v1/matching/side-questions").json()["tasks"]["match_gate"]["test_examples"]
    for key in ("MG-067", "MG-068"):
        example = next(r for r in examples if r["id"] == key)
        body = {"task_id": "match_gate", "state": example["state"], "example_id": key, "use_live_ai": True}
        result = http.post(path, json=body)
        assert result.status_code == 200 and result.json()["source"] == "recorded_test_trace"
        assert result.json()["state"] == example["state"]
        changed = http.post(path, json={**body, "state": example["state"] + " amended"})
        assert changed.status_code == 422
        assert not calls
    # A client-supplied ID alone must never score a different state with a recorded result.
    changed = http.post(path, json={**body, "state": "Check the new job", "use_live_ai": False})
    assert changed.json()["source"] == "offline_heuristic_preview"


def test_ordinary_year_references_are_not_equipment(live_questions):
    http, calls = live_questions
    for date in ("mid-2028", "pre-2025"):
        calls.clear()
        ask(http, PACK, question=f"What changed since {date}?", use_live_ai=True)
        assert calls == ["decision"]


@pytest.mark.parametrize("tag_fields", [{}, {"tag": None}, {"tag": ""}, {"tag": "   "}])
def test_optional_tag_runs_unit_wide_briefs(client, tag_fields):
    scope = ask(client, {"panel": "scope", **tag_fields})
    assert scope["topic"] == "scope"
    assert "4,932" in text(scope)

    capacity = ask(client, {"panel": "scope", "scenario": "refill", "question": "Will we free a crew?", **tag_fields})
    assert capacity["topic"] == "capacity"
    assert "scaffolder" in text(capacity)

    setups = ask(client, {"panel": "scope", "question": "Which jobs still need the scaffold?", **tag_fields})
    assert setups["topic"] == "setups"
    assert "16 shared setups" in text(setups)

    value = ask(client, {"panel": "scope", "question": "Can Finance book any savings?", **tag_fields})
    assert value["topic"] == "value"
    assert "70,200" in text(value) and "Finance" in text(value)

    shift = ask(client, {"panel": "shift", "shift": 25, **tag_fields})
    assert shift["topic"] == "shift"
    assert "SIMOPS-5A-01" in text(shift)
    assert "None lists None" not in text(shift)
    assert "no equipment tag selected." in text(shift).lower()
    assert ".." not in text(shift)

    pack = ask(client, {"panel": "pack", **tag_fields})
    assert pack["topic"] == "pack"
    assert not pack["facts"]
    assert "no equipment tag" in pack["limit"].lower()

    brief = ask(client, {"panel": "scope", "shift": 25, "question": "Brief the turnaround manager", **tag_fields})
    assert brief["topic"] == "brief"
    assert "4,932" in text(brief) and "SIMOPS-5A-01" in text(brief)
    assert "no equipment tag" in brief["limit"].lower()
    assert "None lists None" not in text(brief)


@pytest.mark.parametrize("bad_tag", ["E-9999Z", "bad tag!", "e-5101b", 123])
def test_invalid_or_unknown_tag_still_returns_422(client, bad_tag):
    r = client.post(PATH, json={"panel": "scope", "tag": bad_tag})
    assert r.status_code == 422


def test_unit_wide_table_count_followup_and_tag_switch_invalidation(client):
    first = ask(client, {"panel": "scope", "turn": "", "question": "How many work requests are mandatory?"})
    assert first["topic"] == "analysis"
    assert first["tables"]
    assert first["turn"]

    # Omitted, null, and empty tag normalize to the same unit-wide thread scope.
    follow_null = ask(client, {
        "panel": "scope", "tag": None, "turn": first["turn"], "question": "How many of those are in 510-C?",
    })
    assert follow_null["topic"] == "analysis"
    assert follow_null["tables"]

    follow_empty = ask(client, {
        "panel": "scope", "tag": "", "turn": follow_null["turn"], "question": "How many of those are in 510-C?",
    })
    assert follow_empty["topic"] == "analysis"
    assert follow_empty["tables"]

    # Switching between tag=None and tag="E-5101B" invalidates the prior thread context.
    to_tag = client.post(PATH, json={
        "panel": "scope", "tag": "E-5101B", "turn": first["turn"], "question": "How many of those are in 510-C?",
    })
    assert to_tag.status_code == 409

    tagged_first = ask(client, {"panel": "scope", "tag": "E-5101B", "turn": "", "question": "How many work requests are mandatory?"})
    to_none = client.post(PATH, json={
        "panel": "scope", "tag": None, "turn": tagged_first["turn"], "question": "How many of those are in 510-C?",
    })
    assert to_none.status_code == 409

    # Valid tag selection behavior stays intact.
    valid_pack = ask(client, PACK)
    assert valid_pack["topic"] == "pack"
    assert "WP-5A-E5101B-REV1" in text(valid_pack)


def test_optional_tag_preserves_selected_tag_privacy(monkeypatch):
    from twin import analyst, planning_answers as answers
    from twin.analyst_plan import Context
    from twin.planning_evidence import PlanningQuestion

    prompts = []

    def fake_chat(cfg, **kw):
        prompts.append(json.loads(kw["user_prompt"]))
        return json.dumps({
            "action": "unsupported",
            "route": "none",
            "reason_code": "out_of_scope",
        }), False

    monkeypatch.setattr(answers, "call_live_ai_chat", fake_chat)
    cfg = AiClientConfig(api_key="test", chat_url="https://example.invalid/chat", reason_model="planner")

    q_none = PlanningQuestion(panel="scope", tag=None, question="What about this equipment?", use_live_ai=True)
    analyst._plan_envelope(q_none, Context(), None, "analysis", cfg, None)
    assert "selected_tag" not in prompts[-1]

    q_tagged = PlanningQuestion(panel="scope", tag="E-5101B", question="What about this equipment?", use_live_ai=True)
    analyst._plan_envelope(q_tagged, Context(), None, "analysis", cfg, "E-5101B")
    assert prompts[-1]["selected_tag"] is True
    assert "E-5101B" not in json.dumps(prompts[-1])


@pytest.mark.parametrize("question", [
    "Show purchase orders for this  equipment",
    "Show work requests for this  equipment",
    "Show discovery risk for this  equipment",
    "Show purchase orders for this\tequipment",
    "What about this equipment?",
])
def test_optional_tag_refuses_unbound_selected_tag_references(client, question):
    # Conversation route (pre_model_guard / investigate)
    conv = ask(client, {"panel": "scope", "tag": None, "turn": "", "question": question})
    assert conv["topic"] == "unknown"
    assert not conv["facts"]
    assert not conv.get("tables")
    assert "no equipment tag is selected" in conv["limit"].lower()
    assert "does not match" not in conv["limit"].lower()

    # Brief route (turn omitted)
    brief = ask(client, {"panel": "scope", "tag": None, "question": question})
    assert brief["topic"] == "unknown"
    assert not brief["facts"]
    assert "no equipment tag is selected" in brief["limit"].lower()
    assert "does not match" not in brief["limit"].lower()


def test_optional_tag_missing_request_id_reports_not_in_work_list(client):
    out = ask(client, {"panel": "scope", "tag": None, "request_id": "WR-5A-9999"})
    assert out["topic"] == "scope"
    assert not out["facts"]
    assert "not in the current work list" in out["limit"].lower()
    assert "does not match" not in out["limit"].lower()


def test_optional_tag_preserves_valid_tag_mismatch_and_multi_whitespace_binding(client):
    mismatch = ask(client, {"panel": "scope", "tag": "E-5101B", "turn": "", "question": "What about this pump?"})
    assert mismatch["topic"] == "unknown"
    assert "does not match" in mismatch["limit"].lower()

    bound = ask(client, {"panel": "scope", "tag": "E-5101B", "turn": "", "question": "Show purchase orders for this  equipment"})
    assert bound["topic"] == "analysis"
    assert bound["tables"]
    assert "E-5101B" in json.dumps(bound["tables"])


def test_optional_tag_live_pack_unsupported_is_respected(live_questions, monkeypatch):
    clear_ai_cache()
    http, _calls = live_questions
    seen = []

    def fake_decider(cfg, payload, **kw):
        options = payload["questions"]["topic"]["criteria"]
        weights = {k: float(k == "analysis") for k in options}
        return {
            "answers": {
                "topic": {"choice": "analysis", "type": "choice", "probabilities": weights, "confidence": 1.0}
            }
        }, "choice", 1

    def fake_chat(cfg, **kw):
        seen.append(kw["cache_kind"])
        return json.dumps({
            "action": "unsupported",
            "route": "none",
            "reason_code": "out_of_scope",
        }), False

    monkeypatch.setattr("twin.planning_answers.call_live_decider", fake_decider)
    monkeypatch.setattr("twin.planning_answers.call_live_ai_chat", fake_chat)

    out = ask(http, {
        "panel": "pack",
        "tag": None,
        "request_id": "WR-5A-0147",
        "turn": "",
        "question": "What if the tube bundle arrives 5 days late?",
        "use_live_ai": True,
    })
    clear_ai_cache()
    assert len(seen) == 1
    assert out["topic"] == "unknown"
    assert out["explanation"] == "refused"
    assert not out["facts"]
    assert not out.get("tables")


@pytest.mark.parametrize(("tag", "question"), [
    ("D-5101", "Show work requests for this surge  drum"),
    ("D-5104", "Show work requests for this knockout\tdrum"),
    ("D-5105", "Show work requests for this overhead  drum"),
])
def test_optional_tag_drum_multi_whitespace_matches_equipment_description(client, tag, question):
    conv = ask(client, {"panel": "scope", "tag": tag, "turn": "", "question": question})
    assert "does not match" not in conv["limit"].lower()
    assert conv["topic"] == "analysis"

    brief = ask(client, {"panel": "scope", "tag": tag, "question": question.replace("Show work requests for", "What about")})
    assert "does not match" not in brief["limit"].lower()


@pytest.mark.parametrize("question", [
    "Can we defer this heat  exchanger?",
    "Can we defer the on  screen equipment?",
    "Show shared setups for this heat  exchanger",
    "Show shared setups for the on  screen equipment",
    "List temporary repairs for this heat  exchanger",
    "Which PSVs protect this heat  exchanger?",
    "Show discovery risk for this heat  exchanger",
])
def test_optional_tag_multi_whitespace_asset_kinds_and_on_screen_refused(client, question):
    from twin.planning_subject import unresolved_asset

    assert unresolved_asset("Show discovery risk for the fin  fan")

    conv = ask(client, {"panel": "scope", "tag": None, "turn": "", "question": question})
    assert conv["topic"] == "unknown"
    assert not conv["facts"]
    assert not conv.get("tables")
    assert "no equipment tag is selected" in conv["limit"].lower()

    brief = ask(client, {"panel": "scope", "tag": None, "question": question})
    assert brief["topic"] == "unknown"
    assert not brief["facts"]
    assert "no equipment tag is selected" in brief["limit"].lower()

    if "heat" in question:
        mismatch = ask(client, {"panel": "scope", "tag": "P-5101A", "turn": "", "question": question})
        assert mismatch["topic"] == "unknown"
        assert not mismatch["facts"]
        assert not mismatch.get("tables")
        assert "does not match" in mismatch["limit"].lower()


def test_optional_tag_multi_whitespace_valid_binding_and_observation_limit(client):
    for q in (
        "Show purchase orders for this heat  exchanger",
        "Show purchase orders for the on  screen equipment",
    ):
        bound = ask(client, {"panel": "scope", "tag": "E-5101B", "turn": "", "question": q})
        assert bound["topic"] == "analysis"
        assert bound["tables"]
        assert "E-5101B" in json.dumps(bound["tables"])

    obs = ask(client, {"panel": "scope", "tag": "E-5101B", "question": "Is this equipment  ready?"})
    assert obs["topic"] == "unknown"
    assert "cannot confirm equipment readiness" in obs["limit"].lower()


def test_optional_tag_central_selected_tag_guards_direct(client, monkeypatch):
    from types import SimpleNamespace

    from twin import analyst
    from twin.analyst_plan import Context, InvalidRead, _register_clauses, propose_local
    from twin.analyst_schema import TypedRead, TypedTablePlan, validate_typed_plan
    from twin.planning_answers import PlanningQuestion

    with pytest.raises(InvalidRead):
        _register_clauses(
            "show purchase orders and discovery risk for this equipment",
            ["orders", "risk"],
            "E-5101B",
            None,
        )

    q_none = PlanningQuestion(panel="scope", tag=None, question="Show work requests for this equipment")
    for text in (
        "Show work requests for this equipment",
        "List temporary repairs for this equipment",
        "Show shared setups for this equipment",
        "List relief valves for this equipment",
    ):
        with pytest.raises(InvalidRead):
            propose_local(q_none.model_copy(update={"question": text}), Context(), None)

    fake_ev = SimpleNamespace(
        q=SimpleNamespace(tag=None, shift=None),
        dataset=lambda _src: SimpleNamespace(rows=[], numeric=[]),
    )
    tp = TypedTablePlan(reads=[TypedRead(source="work", op="list")])
    for bound_tag in (None, "E-5101B"):
        with pytest.raises(InvalidRead):
            validate_typed_plan(
                tp,
                "Show work requests for this equipment",
                evidence=fake_ev,
                last=Context(),
                tag=bound_tag,
            )

    prompts = []

    def fake_chat(_cfg, **kw):
        prompts.append(json.loads(kw["user_prompt"]))
        return json.dumps({"action": "unsupported", "route": "none", "reason_code": "out_of_scope"}), False

    monkeypatch.setattr("twin.planning_answers.call_live_ai_chat", fake_chat)
    cfg = AiClientConfig(api_key="test", chat_url="https://example.invalid/chat", reason_model="planner")
    q_mismatch = PlanningQuestion(panel="scope", tag="P-5101A", question="What about this equipment?", use_live_ai=True)
    analyst._plan_envelope(q_mismatch, Context(), None, "analysis", cfg, "E-5101B")
    assert "selected_tag" not in prompts[-1]


def test_optional_tag_live_unsupported_respected_for_lessons_and_supplier_cases(live_questions, monkeypatch):
    clear_ai_cache()
    http, _calls = live_questions
    seen = []

    def fake_decider(cfg, payload, **kw):
        options = payload["questions"]["topic"]["criteria"]
        weights = {k: float(k == "analysis") for k in options}
        return {
            "answers": {
                "topic": {"choice": "analysis", "type": "choice", "probabilities": weights, "confidence": 1.0}
            }
        }, "choice", 1

    def fake_chat(cfg, **kw):
        seen.append(kw["cache_kind"])
        return json.dumps({
            "action": "unsupported",
            "route": "none",
            "reason_code": "out_of_scope",
        }), False

    monkeypatch.setattr("twin.planning_answers.call_live_decider", fake_decider)
    monkeypatch.setattr("twin.planning_answers.call_live_ai_chat", fake_chat)

    # 1. lessons with tag=None
    lessons_out = ask(http, {
        "panel": "scope",
        "tag": None,
        "turn": "",
        "question": "Did we fix the problem from 2025?",
        "use_live_ai": True,
    })
    assert len(seen) == 1
    assert lessons_out["topic"] == "unknown"
    assert lessons_out["explanation"] == "refused"
    assert not lessons_out["facts"]
    assert not lessons_out.get("tables")

    # 2. supplier follow-up with tag=None after an orders turn (previous_tool != "supplier")
    seen.clear()
    prior = ask(http, {"panel": "scope", "tag": None, "turn": "", "question": "Show purchase orders for E-5101B"})
    assert prior["topic"] == "analysis"
    fu = ask(http, {
        "panel": "scope",
        "tag": None,
        "turn": prior["turn"],
        "question": "What if the tube bundle arrives 5 days late?",
        "use_live_ai": True,
    })
    assert len(seen) == 1
    assert fu["topic"] == "unknown"
    assert fu["explanation"] == "refused"
    assert not fu["facts"]
    assert not fu.get("tables")

    # 3. supplier on panel="pack" with mismatched tag
    seen.clear()
    mismatch = ask(http, {
        "panel": "pack",
        "tag": "E-5101C",
        "request_id": "WR-5A-0147",
        "turn": "",
        "question": "What if the tube bundle arrives 5 days late?",
        "use_live_ai": True,
    })
    clear_ai_cache()
    assert len(seen) == 1
    assert mismatch["topic"] == "unknown"
    assert mismatch["explanation"] == "refused"
    assert not mismatch["facts"]
    assert not mismatch.get("tables")


@pytest.mark.parametrize("question", [
    "Show discovery risk for the item on screen",
    "Show IOW signals for the asset in view",
])
def test_optional_tag_brief_route_no_tag_wording_outside_selected_tag(client, question):
    out = ask(client, {"panel": "scope", "tag": None, "question": question})
    assert out["topic"] == "unknown"
    assert not out["facts"]
    assert "no equipment tag is selected" in out["limit"].lower()
    assert "selected equipment" not in out["limit"].lower()


@pytest.mark.parametrize("bad_payload", [
    {"panel": "scope", "view": "review"},
    {"panel": "scope", "view": "invalid"},
    {"panel": "scope", "view": "clusters", "budget_usd": 0},
    {"panel": "scope", "view": "clusters", "budget_usd": -100},
    {"panel": "scope", "view": "clusters", "budget_usd": 22_000_000.5},
    {"panel": "scope", "view": "clusters", "budget_usd": True},
    {"panel": "scope", "view": "clusters", "budget_usd": 500_000_001},
])
def test_view_and_budget_usd_validation_rejects_bad_inputs(client, bad_payload):
    r = client.post(PATH, json=bad_payload)
    assert r.status_code == 422, f"{bad_payload!r} -> {r.status_code}: {r.text}"


def test_clusters_view_and_budget_usd_bind_turn_scope_server_side(client):
    first = ask(client, {
        "view": "clusters", "panel": "scope", "tag": None, "budget_usd": 22_000_000,
        "turn": "", "question": "Show shared setups by kind",
    })
    assert first["topic"] == "analysis"
    assert first["tables"] and first["tables"][0]["title"] == "Shared setups"
    assert first["turn"]

    # Reusing the same turn token on the same view and budget succeeds.
    same = ask(client, {
        "view": "clusters", "panel": "scope", "tag": None, "budget_usd": 22_000_000,
        "turn": first["turn"], "question": "Which trades exceed capacity?",
    })
    assert same["topic"] == "analysis"

    # Changing budget_usd or view invalidates the prior turn token server-side (409).
    changed_budget = client.post(PATH, json={
        "view": "clusters", "panel": "scope", "tag": None, "budget_usd": 16_000_000,
        "turn": first["turn"], "question": "Which trades exceed capacity?",
    })
    assert changed_budget.status_code == 409

    changed_view = client.post(PATH, json={
        "view": "plot", "panel": "scope", "tag": None, "budget_usd": 22_000_000,
        "turn": first["turn"], "question": "Which trades exceed capacity?",
    })
    assert changed_view.status_code == 409


def test_view_context_fields_never_leak_raw_to_external_models(monkeypatch):
    from twin import analyst, planning_answers
    from twin.analyst_plan import Context
    from twin.planning_evidence import PlanningQuestion

    decider_payloads = []
    chat_payloads = []

    def fake_decider(cfg, payload, timeout=8.0):
        decider_payloads.append(payload)
        probs = {k: float(k == "scope") for k in planning_answers.TOPICS}
        return {"answers": {"topic": {"choice": "scope", "type": "choice", "confidence": 1, "probabilities": probs}}}, "choice", 5

    def fake_chat(cfg, **kw):
        chat_payloads.append(kw["user_prompt"])
        return json.dumps({
            "action": "execute",
            "route": "table",
            "table_plan": {"reads": [{"source": "setups", "op": "count", "by": "kind"}]},
        }), False

    monkeypatch.setattr(planning_answers, "call_live_decider", fake_decider)
    monkeypatch.setattr(planning_answers, "call_live_ai_chat", fake_chat)

    cfg = AiClientConfig(
        api_key="test", chat_url="https://example.invalid/chat", reason_model="chat",
        decider_model="choice", decider_url="https://example.invalid/choice",
    )
    q = PlanningQuestion(
        view="clusters", panel="scope", tag="E-5101C", shift=37, budget_usd=19_750_000,
        question="Show shared setups by kind", use_live_ai=True,
    )
    planning_answers._choose(q, q.question, cfg, analytical=True, bound_pack=False)
    analyst._plan_envelope(q, Context(), None, "analysis", cfg, q.tag)

    assert len(decider_payloads) == 1
    assert len(chat_payloads) == 1
    for blob in (json.dumps(decider_payloads[0]), chat_payloads[0]):
        assert "clusters" not in blob
        assert "E-5101C" not in blob
        assert "19750000" not in blob
        assert "19,750,000" not in blob
        assert "37" not in blob
        assert "budget_usd" not in blob


def test_http_live_planning_answer_never_leaks_view_context_fields(live_questions, monkeypatch):
    clear_ai_cache()
    http, _calls = live_questions
    decider_payloads = []
    chat_payloads = []

    def fake_decider(cfg, payload, timeout=8.0):
        decider_payloads.append(payload)
        options = payload["questions"]["topic"]["criteria"]
        target = "analysis" if "shared setups" in payload["state"].lower() else "capacity"
        probs = {k: float(k == target) for k in options}
        return {"answers": {"topic": {"choice": target, "type": "choice", "confidence": 1.0, "probabilities": probs}}}, "choice", 5

    def fake_chat(cfg, **kw):
        chat_payloads.append({
            "cache_kind": kw.get("cache_kind"),
            "user_prompt": kw.get("user_prompt", ""),
            "cache_payload": json.dumps(kw.get("cache_payload"), ensure_ascii=False),
            "system_prompt": kw.get("system_prompt", ""),
        })
        if kw.get("cache_kind") == "turnaround-d25-v1":
            return json.dumps({
                "action": "execute",
                "route": "table",
                "table_plan": {"reads": [{"source": "setups", "op": "count", "by": "kind"}]},
            }), False
        return '["capacity", "workload"]', False

    monkeypatch.setattr("twin.planning_answers.call_live_decider", fake_decider)
    monkeypatch.setattr("twin.planning_answers.call_live_ai_chat", fake_chat)

    for payload_body in (
        {
            "view": "clusters",
            "panel": "scope",
            "tag": "E-5101C",
            "shift": 37,
            "budget_usd": 19_750_000,
            "turn": "",
            "question": "Show shared setups by kind for this equipment",
            "use_live_ai": True,
        },
        {
            "view": "clusters",
            "panel": "scope",
            "tag": "E-5101C",
            "shift": 37,
            "budget_usd": 19_750_000,
            "question": "Can we free a crew?",
            "use_live_ai": True,
        },
    ):
        resp = http.post(PATH, json=payload_body)
        assert resp.status_code == 200, resp.text

    clear_ai_cache()
    assert len(decider_payloads) == 2
    assert {c["cache_kind"] for c in chat_payloads} == {"turnaround-d25-v1"}
    # Brief _compose is skipped when q.budget_usd is bound so derived budget margins never reach chat models.
    assert len(chat_payloads) == 1
    for payload in decider_payloads:
        blob = json.dumps(payload, ensure_ascii=False)
        for forbidden in ("clusters", "E-5101C", "19750000", "19,750,000", "37", "budget_usd"):
            assert forbidden not in blob
    for call in chat_payloads:
        for field in ("user_prompt", "cache_payload"):
            blob = call[field]
            for forbidden in ("clusters", "E-5101C", "19750000", "19,750,000", "37", "budget_usd"):
                assert forbidden not in blob
        # Static system prompt documents domain terms ("clusters") and the reprice tool schema ("budget_usd").
        for forbidden in ('"view": "clusters"', "E-5101C", "19750000", "19,750,000"):
            assert forbidden not in call["system_prompt"]


def test_clusters_budget_usd_drives_answers_and_matches_preview_snapshot(client):
    # Fetch the issued ($22M) preview snapshot the frontend sends as expected_snapshot.
    preview = client.post("/api/v1/cut-line/compare", json={"exercise_id": "EX-DEMO", "as_of_month": "T-0"})
    assert preview.status_code == 200, preview.text
    preview_data = preview.json()
    assert preview_data["budget_usd"] == 22_000_000
    snapshot = preview_data["snapshot"]

    # Brief at $16M accepts the issued snapshot (no false 409) and computes budget margin against $16M.
    brief_16 = client.post(PATH, json={
        "view": "clusters", "panel": "scope", "tag": None, "budget_usd": 16_000_000,
        "expected_snapshot": snapshot,
    })
    assert brief_16.status_code == 200, brief_16.text
    basis_16 = next(f["text"] for f in brief_16.json()["facts"] if f["key"] == "basis")

    brief_22 = client.post(PATH, json={
        "view": "clusters", "panel": "scope", "tag": None, "budget_usd": 22_000_000,
        "expected_snapshot": snapshot,
    })
    assert brief_22.status_code == 200, brief_22.text
    basis_22 = next(f["text"] for f in brief_22.json()["facts"] if f["key"] == "basis")
    assert basis_16 != basis_22

    # Conversational "Compare the scope options" with NO dollar amount in the question uses bound $16M
    # and produces genuinely different option rows (not just a changed caption).
    compared_16 = client.post(PATH, json={
        "view": "clusters", "panel": "scope", "tag": None, "budget_usd": 16_000_000,
        "expected_snapshot": snapshot, "turn": "", "question": "Compare the scope options",
    })
    compared_22 = client.post(PATH, json={
        "view": "clusters", "panel": "scope", "tag": None, "budget_usd": 22_000_000,
        "expected_snapshot": snapshot, "turn": "", "question": "Compare the scope options",
    })
    assert compared_16.status_code == 200, compared_16.text
    assert compared_22.status_code == 200, compared_22.text
    t16 = compared_16.json()["tables"][0]
    t22 = compared_22.json()["tables"][0]
    assert "Budget $16,000,000." in t16["basis"]
    assert "Budget $22,000,000." not in t16["basis"]
    assert t16["rows"] != t22["rows"]


def test_compare_scope_no_basis_ignores_caller_budget_usd(tmp_path):
    from twin.scope_comparison import ComparisonRequest, compare_scope

    doc = compare_scope(
        ComparisonRequest(exercise_id="EX-DEMO", as_of_month="T-0"),
        scenario_dir=Path("data/scenario"),
        records=[],
        items=[],
        epoch=1,
        frozen=False,
        budget_usd=16_000_000,
    )
    assert doc["snapshot_status"] == "no_basis"
    assert doc["budget_usd"] is None


def test_cypher_cache_key_separates_budget_usd():
    from types import SimpleNamespace

    from twin.analyst_cypher import default_cache_key
    from twin.planning_evidence import PlanningQuestion

    def _ev(budget):
        q = PlanningQuestion(view="clusters", panel="scope", budget_usd=budget, question="Show trades")
        client_stub = SimpleNamespace(ppc_role="Planner")
        state = SimpleNamespace(erp_client=client_stub, schedule_client=client_stub, ot_client=client_stub)
        return SimpleNamespace(q=q, snapshot={"items": [], "epoch": 1, "frozen": False}, handback=None, state=state)

    assert default_cache_key(_ev(16_000_000)) != default_cache_key(_ev(22_000_000))
    assert default_cache_key(_ev(None)) != default_cache_key(_ev(22_000_000))


def test_live_cost_brief_with_bound_budget_usd_never_sends_budget_to_chat(live_questions, monkeypatch):
    clear_ai_cache()
    http, _calls = live_questions
    chat_calls = []

    def fake_decider(cfg, payload, timeout=8.0):
        options = payload["questions"]["topic"]["criteria"]
        probs = {k: float(k == "value") for k in options}
        return {"answers": {"topic": {"choice": "value", "type": "choice", "confidence": 1.0, "probabilities": probs}}}, "choice", 5

    def fake_chat(cfg, **kw):
        chat_calls.append(kw.get("user_prompt", ""))
        return '["estimate", "basis"]', False

    monkeypatch.setattr("twin.planning_answers.call_live_decider", fake_decider)
    monkeypatch.setattr("twin.planning_answers.call_live_ai_chat", fake_chat)

    resp = http.post(PATH, json={
        "view": "clusters",
        "panel": "scope",
        "tag": None,
        "budget_usd": 19_750_000,
        "question": "How much under budget are we?",
        "use_live_ai": True,
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["explanation"] == "local"
    assert not any("19,750,000" in p or "19750000" in p for p in chat_calls)
    clear_ai_cache()


def test_planning_answer_sheet_and_envelope_validation_and_binding(client):
    # Blank strings normalize to None.
    blank = client.post(PATH, json={
        "view": "pid",
        "panel": "pack",
        "sheet": "   ",
        "envelope": "",
        "tag": "E-5101C",
        "question": "",
    })
    assert blank.status_code == 200, blank.text

    # Invalid patterns return HTTP 422.
    bad_sheet = client.post(PATH, json={"view": "pid", "panel": "pack", "sheet": "999-PID-999"})
    assert bad_sheet.status_code == 422
    bad_env = client.post(PATH, json={"view": "pid", "panel": "pack", "envelope": "ENV-999-99"})
    assert bad_env.status_code == 422

    # Missing selection refuses clearly instead of silently returning all equipment.
    no_sheet = client.post(PATH, json={
        "view": "pid", "panel": "pack", "turn": "",
        "question": "Which equipment is on this sheet?",
    })
    assert no_sheet.status_code == 200, no_sheet.text
    assert "No P&ID sheet is selected" in no_sheet.json()["limit"]

    no_env = client.post(PATH, json={
        "view": "graph", "panel": "scope", "turn": "",
        "question": "Which equipment is in this envelope?",
    })
    assert no_env.status_code == 200, no_env.text
    assert "No isolation envelope is selected" in no_env.json()["limit"]

    # Bound sheet returns different rows for different sheets.
    s1 = client.post(PATH, json={
        "view": "pid", "panel": "pack", "sheet": "510-PID-001", "turn": "",
        "question": "Which equipment is on this sheet?",
    }).json()
    s2 = client.post(PATH, json={
        "view": "pid", "panel": "pack", "sheet": "510-PID-002", "turn": "",
        "question": "Which equipment is on this sheet?",
    }).json()
    s1_tags = {r[0] for t in s1.get("tables", []) for r in t.get("rows", [])}
    s2_tags = {r[0] for t in s2.get("tables", []) for r in t.get("rows", [])}
    assert s1_tags and s2_tags and s1_tags != s2_tags

    # Explicit sheet in question overrides bound sheet.
    explicit = client.post(PATH, json={
        "view": "pid", "panel": "pack", "sheet": "510-PID-002", "turn": "",
        "question": "Which equipment is on 510-PID-001?",
    }).json()
    explicit_tags = {r[0] for t in explicit.get("tables", []) for r in t.get("rows", [])}
    assert explicit_tags == s1_tags

    # Bound envelope returns different rows for different envelopes.
    e1 = client.post(PATH, json={
        "view": "graph", "panel": "scope", "envelope": "ENV-510-01", "turn": "",
        "question": "Which equipment is in this envelope?",
    }).json()
    e2 = client.post(PATH, json={
        "view": "graph", "panel": "scope", "envelope": "ENV-510-02", "turn": "",
        "question": "Which equipment is in this envelope?",
    }).json()
    e1_tags = {r[0] for t in e1.get("tables", []) for r in t.get("rows", [])}
    e2_tags = {r[0] for t in e2.get("tables", []) for r in t.get("rows", [])}
    assert e1_tags and e2_tags and e1_tags != e2_tags

    # Process neighbours on bound sheet and relief links return grounded rows.
    conn = client.post(PATH, json={
        "view": "pid", "panel": "pack", "sheet": "510-PID-002", "turn": "",
        "question": "List process neighbours on this sheet",
    }).json()
    assert conn.get("tables") and conn["tables"][0]["rows"]
    relief = client.post(PATH, json={
        "view": "graph", "panel": "scope", "turn": "",
        "question": "Show relief links",
    }).json()
    assert relief.get("tables") and relief["tables"][0]["rows"]

    # Explicit envelope overrides bound envelope.
    exp_env = client.post(PATH, json={
        "view": "graph", "panel": "scope", "envelope": "ENV-510-02", "turn": "",
        "question": "Which equipment is in ENV-510-01?",
    }).json()
    exp_env_tags = {r[0] for t in exp_env.get("tables", []) for r in t.get("rows", [])}
    assert exp_env_tags == e1_tags

    # Plural/paraphrased phrasings keep sheet/envelope filtering instead of returning all 32 items.
    for q_text in (
        "Which equipment tags are on 510-PID-002?",
        "Show all equipment on 510-PID-002",
        "Which equipment tags are on this sheet?",
    ):
        resp = client.post(PATH, json={"view": "pid", "panel": "pack", "sheet": "510-PID-002", "turn": "", "question": q_text}).json()
        got = {r[0] for t in resp.get("tables", []) for r in t.get("rows", [])}
        assert got == s2_tags, (q_text, got)

    for q_text in ("Which equipment tags are in ENV-510-01?", "Count equipment in ENV-510-01"):
        resp = client.post(PATH, json={"view": "graph", "panel": "scope", "turn": "", "question": q_text}).json()
        if "Count" in q_text:
            assert resp["topic"] == "analysis", resp
            assert resp["tables"][0]["rows"] == [["Equipment tags", str(len(e1_tags))]], resp
        else:
            got = {r[0] for t in resp.get("tables", []) for r in t.get("rows", [])}
            assert got == e1_tags, (q_text, got)

    # Bound-context count and alternate phrasings work instead of being rejected by unresolved_asset.
    cnt_sheet = client.post(PATH, json={
        "view": "pid", "panel": "pack", "sheet": "510-PID-002", "turn": "",
        "question": "Count equipment on this sheet",
    }).json()
    assert cnt_sheet["tables"][0]["rows"] == [["Equipment tags", str(len(s2_tags))]], cnt_sheet
    cnt_env = client.post(PATH, json={
        "view": "graph", "panel": "scope", "envelope": "ENV-510-01", "turn": "",
        "question": "Count equipment in this envelope",
    }).json()
    assert cnt_env["tables"][0]["rows"] == [["Equipment tags", str(len(e1_tags))]], cnt_env

    # Active envelope ENV-510-02 has 11 equipment items; must not truncate to 8.
    env2_resp = client.post(PATH, json={
        "view": "graph", "panel": "scope", "envelope": "ENV-510-02", "turn": "",
        "question": "Which equipment is in the active envelope?",
    }).json()
    env2_tags = {r[0] for t in env2_resp.get("tables", []) for r in t.get("rows", [])}
    assert len(env2_tags) == 11, env2_tags

    paraphrase_conn = client.post(PATH, json={
        "view": "pid", "panel": "pack", "sheet": "510-PID-002", "turn": "",
        "question": "Which process neighbours are on 510-PID-002?",
    }).json()
    conn_table = paraphrase_conn["tables"][0]
    sheet_idx = conn_table["columns"].index("Sheet")
    assert conn_table["rows"] and all(r[sheet_idx] == "510-PID-002" for r in conn_table["rows"])

    no_sheet_conn = client.post(PATH, json={
        "view": "pid", "panel": "pack", "turn": "",
        "question": "Which process neighbours are on this sheet?",
    }).json()
    assert "No P&ID sheet is selected" in no_sheet_conn["limit"]

    # turn=None route enforces no_sheet / no_envelope and rejects invalid inline IDs.
    no_sheet_brief = client.post(PATH, json={
        "view": "pid", "panel": "pack",
        "question": "Which equipment is on this sheet?",
    }).json()
    assert "No P&ID sheet is selected" in no_sheet_brief["limit"]
    no_env_brief = client.post(PATH, json={
        "view": "graph", "panel": "scope",
        "question": "Which equipment is in this envelope?",
    }).json()
    assert "No isolation envelope is selected" in no_env_brief["limit"]
    bad_brief_env = client.post(PATH, json={
        "view": "graph", "panel": "scope",
        "question": "What about ENV-510-99?",
    }).json()
    assert bad_brief_env["topic"] == "unknown"

    # Invalid inline sheet/envelope IDs (including non-3/2-digit variants) and multi-ID refuse cleanly.
    for bad_q in (
        "Which equipment is on 510-PID-009?",
        "Which equipment is on 510-PID-99?",
        "Which equipment is in ENV-510-99?",
        "Which equipment is in ENV-510-999?",
        "Count equipment on 510-PID-001 and 510-PID-002",
        "Which relief valves are on 510-PID-002?",
    ):
        resp = client.post(PATH, json={"view": "pid", "panel": "pack", "sheet": "510-PID-002", "turn": "", "question": bad_q}).json()
        assert not resp.get("tables"), (bad_q, resp)

    # Whole-list equipment queries return all 32 Unit 5A tags without truncating R-5101 / R-5102.
    for list_q in ("List equipment tags", "List all equipment"):
        all_eq = client.post(PATH, json={"view": "graph", "panel": "scope", "turn": "", "question": list_q}).json()
        all_tags = {r[0] for t in all_eq.get("tables", []) for r in t.get("rows", [])}
        assert len(all_tags) == 32, (list_q, len(all_tags))
        assert {"R-5101", "R-5102"} <= all_tags


def test_live_pid_and_graph_never_leak_sheet_or_envelope_and_bind_server_side(live_questions, monkeypatch):
    clear_ai_cache()
    http, _calls = live_questions
    decider_payloads, chat_payloads = [], []

    def fake_decider(_cfg, payload, timeout=8.0):
        decider_payloads.append(payload)
        options = payload["questions"]["topic"]["criteria"]
        target = "analysis" if "analysis" in options else "pack"
        probs = {k: float(k == target) for k in options}
        return {"answers": {"topic": {"choice": target, "type": "choice", "confidence": 1.0, "probabilities": probs}}}, "choice", 5

    def fake_chat(_cfg, **kw):
        chat_payloads.append({
            "cache_kind": kw.get("cache_kind"),
            "user_prompt": kw.get("user_prompt", ""),
            "cache_payload": json.dumps(kw.get("cache_payload"), ensure_ascii=False),
            "system_prompt": kw.get("system_prompt", ""),
        })
        return json.dumps({
            "action": "execute",
            "route": "table",
            "table_plan": {"reads": [{"source": "equipment", "op": "list"}]},
        }), False

    monkeypatch.setattr("twin.planning_answers.call_live_decider", fake_decider)
    monkeypatch.setattr("twin.planning_answers.call_live_ai_chat", fake_chat)

    # Local baseline tags for 510-PID-002 and ENV-510-01.
    pid_local = http.post(PATH, json={
        "view": "pid", "panel": "pack", "sheet": "510-PID-002", "turn": "",
        "question": "Which equipment is on this sheet?",
    }).json()
    pid_expected = {r[0] for t in pid_local.get("tables", []) for r in t.get("rows", [])}
    env_local = http.post(PATH, json={
        "view": "graph", "panel": "scope", "envelope": "ENV-510-01", "turn": "",
        "question": "Which equipment is in this envelope?",
    }).json()
    env_expected = {r[0] for t in env_local.get("tables", []) for r in t.get("rows", [])}
    assert pid_expected and env_expected and len(pid_expected) < 32 and len(env_expected) < 32

    # 1. Live P&ID binds sheet server-side even though model omits filter and never sees 510-PID-002.
    pid_live = http.post(PATH, json={
        "view": "pid", "panel": "pack", "sheet": "510-PID-002", "envelope": "ENV-510-02",
        "tag": "E-5101C", "shift": 37, "turn": "",
        "question": "Which equipment is on this sheet?", "use_live_ai": True,
    })
    assert pid_live.status_code == 200, pid_live.text
    pid_body = pid_live.json()
    assert pid_body["explanation"] == "live"
    pid_got = {r[0] for t in pid_body.get("tables", []) for r in t.get("rows", [])}
    assert pid_got == pid_expected
    # _compose must NOT run when sheet/envelope is bound.
    assert not any(c["cache_kind"] == "planning-extract-v1" for c in chat_payloads)

    # 2. Live Plant graph binds envelope server-side and never leaks raw context fields.
    graph_live = http.post(PATH, json={
        "view": "graph", "panel": "scope", "sheet": "510-PID-002", "envelope": "ENV-510-01",
        "tag": "E-5101C", "shift": 37, "turn": "",
        "question": "Which equipment is in this envelope?", "use_live_ai": True,
    })
    assert graph_live.status_code == 200, graph_live.text
    graph_body = graph_live.json()
    assert graph_body["explanation"] == "live"
    graph_got = {r[0] for t in graph_body.get("tables", []) for r in t.get("rows", [])}
    assert graph_got == env_expected
    assert not any(c["cache_kind"] == "planning-extract-v1" for c in chat_payloads)

    assert len(decider_payloads) == 2
    assert len(chat_payloads) == 2
    for dp in decider_payloads:
        blob = json.dumps(dp)
        for secret in ("510-PID-002", "ENV-510-01", "ENV-510-02", "E-5101C", "37", '"pid"', '"graph"'):
            assert secret not in blob
    for cp in chat_payloads:
        for field in ("user_prompt", "cache_payload"):
            blob = cp[field]
            for secret in ("510-PID-002", "ENV-510-01", "ENV-510-02", "E-5101C", "37", '"pid"', '"graph"'):
                assert secret not in blob
        for secret in ("E-5101C", "37", '"pid"', '"graph"'):
            assert secret not in cp["system_prompt"]

    # Model guessing wrong sheet for "this sheet" is rejected instead of overriding bound q.sheet.
    def fake_wrong_sheet(_cfg, **kw):
        return json.dumps({
            "action": "execute",
            "route": "table",
            "table_plan": {"reads": [{"source": "equipment", "op": "list", "where": [{"field": "sheet", "op": "=", "value": "510-PID-001"}]}]},
        }), False

    monkeypatch.setattr("twin.planning_answers.call_live_ai_chat", fake_wrong_sheet)
    wrong_live = http.post(PATH, json={
        "view": "pid", "panel": "pack", "sheet": "510-PID-002", "turn": "",
        "question": "Which equipment is on this sheet?", "use_live_ai": True,
    }).json()
    wrong_tags = {r[0] for t in wrong_live.get("tables", []) for r in t.get("rows", [])}
    assert wrong_tags == pid_expected or not wrong_tags

    # 3. E-5101B has >= 2 work-pack facts; BOTH turn=None and turn="" brief routes must skip _compose.
    chat_payloads.clear()
    monkeypatch.setattr("twin.planning_answers.call_live_ai_chat", fake_chat)
    brief_live = http.post(PATH, json={
        "view": "pid", "panel": "pack", "sheet": "510-PID-002", "envelope": "ENV-510-02",
        "tag": "E-5101B", "question": "What could block this work pack?", "use_live_ai": True,
    })
    assert brief_live.status_code == 200, brief_live.text
    assert len(brief_live.json()["facts"]) >= 2
    assert brief_live.json()["explanation"] == "local"
    assert not chat_payloads

    brief_conv = http.post(PATH, json={
        "view": "pid", "panel": "pack", "sheet": "510-PID-002", "envelope": "ENV-510-02",
        "tag": "E-5101B", "turn": "", "question": "What could block this work pack?", "use_live_ai": True,
    })
    assert brief_conv.status_code == 200, brief_conv.text
    assert len(brief_conv.json()["facts"]) >= 2
    assert brief_conv.json()["explanation"] == "local"
    assert not chat_payloads
    clear_ai_cache()


def test_cypher_enforces_selected_sheet_and_envelope_and_renders_reading():
    from types import SimpleNamespace

    from twin.analyst_cypher import extract_prior_cypher_params, render_cypher_reading
    from twin.analyst_query import InvalidRead
    from twin.planning_evidence import PlanningQuestion
    from twin.planning_subject import enforce_cypher_plant_context

    q = PlanningQuestion(view="pid", panel="pack", sheet="510-PID-002", envelope="ENV-510-01", question="List work")
    # Parameter names are advertised only when question references selected sheet/envelope.
    assert "selected_sheet" not in extract_prior_cypher_params(None, q, "List work")
    assert "selected_sheet" in extract_prior_cypher_params(None, q, "Which work requests are on this sheet?")
    assert "selected_envelope" in extract_prior_cypher_params(None, q, "Which work requests are in this envelope?")
    # Unfiltered Cypher is rejected when selected sheet/envelope is requested.
    with pytest.raises(InvalidRead):
        enforce_cypher_plant_context(
            "Which work requests are on this sheet?",
            "MATCH (w:Work)-[:ON_EQUIPMENT]-(e:Equipment) RETURN w.id LIMIT 100",
            {"selected_sheet": "510-PID-002"},
            error_cls=InvalidRead,
        )
    # Filtered Cypher passes and reading describes $selected_sheet.
    cypher = "MATCH (e:Equipment {sheet: $selected_sheet}) RETURN e.tag LIMIT 100"
    enforce_cypher_plant_context("Which equipment is on this sheet?", cypher, {"selected_sheet": "510-PID-002"}, error_cls=InvalidRead)
    assert "sheet" in render_cypher_reading(cypher, 3)


def test_analyst_scope_isolates_sheet_and_envelope():
    from types import SimpleNamespace

    from twin.analyst import _scope
    from twin.planning_evidence import PlanningQuestion

    member = SimpleNamespace(user_id="u1", effective_role="planner", is_admin=False)
    client_stub = SimpleNamespace(ppc_role="Planner")
    state = SimpleNamespace(erp_client=client_stub, schedule_client=client_stub, ot_client=client_stub)

    def _ev(sheet, env):
        q = PlanningQuestion(view="pid", panel="pack", sheet=sheet, envelope=env, question="List equipment")
        return SimpleNamespace(q=q, snapshot={"items": [], "epoch": 1, "frozen": False}, handback=None, state=state)

    assert _scope(_ev("510-PID-001", "ENV-510-01"), member) != _scope(_ev("510-PID-002", "ENV-510-01"), member)
    assert _scope(_ev("510-PID-002", "ENV-510-01"), member) != _scope(_ev("510-PID-002", "ENV-510-02"), member)


