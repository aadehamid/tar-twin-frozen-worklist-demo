"""Tests for D25 scoped native Relate graph and validated read-only Cypher route (PR 5)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = str(ROOT / "apps/twin/backend")
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

from twin.analyst_cypher import (  # noqa: E402
    CYPHER_NODE_LABELS,
    CYPHER_REL_TYPES,
    CypherGraphCache,
    cypher_schema_prompt,
    default_cache_key,
    render_cypher_result,
    run_cypher,
    validate_turnaround_cypher,
)
from twin.analyst_guards import HardGuardError  # noqa: E402
from twin.analyst_query import InvalidRead, Result  # noqa: E402
from twin.analyst_sources import Evidence, FIELDS  # noqa: E402
from twin.app import create_app  # noqa: E402
from twin.asset_context import build_equipment_adjacency  # noqa: E402
from twin.observable import EvidenceUnavailable  # noqa: E402
from twin.planning_evidence import PlanningQuestion  # noqa: E402


def _make_evidence(*, as_of_month: str = "T-0", ppc_role: str | None = None, scenario: str = "hold",
                   factory=create_app) -> Evidence:
    with pytest.MonkeyPatch.context() as env:
        for name in ("PPC_OBSERVABLE_API_URL", "PPC_ROLE", "DECISION_ENV_FILE", "DECISION_API_KEY", "DECIDER_API_KEY"):
            env.delenv(name, raising=False)
        env.setenv("DEMO_OPEN_ACCESS", "true")
        if ppc_role:
            env.setenv("PPC_ROLE", ppc_role)
        app = factory(scenario_dir=ROOT / "data/scenario", auth_mode="local")
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        st = app.state
        q = PlanningQuestion(
            panel="pack",
            tag="E-5101B",
            request_id="WR-5A-0147",
            as_of_month=as_of_month,
            shift=25,
            scenario=scenario,
            question="seed",
        )
        return Evidence(st, q, st.store.list_equipment(), build_equipment_adjacency(st.scenario_dir))


@pytest.fixture(scope="module")
def evidence_t0():
    return _make_evidence(as_of_month="T-0")


@pytest.fixture(scope="module")
def evidence_t3():
    return _make_evidence(as_of_month="T-3")


def test_relate_cli_is_installed_for_cypher_tests() -> None:
    assert shutil.which("relate") is not None, "relate CLI must be on PATH for PR 5 Cypher tests"


def test_cypher_schema_covers_all_21_tables_and_has_no_row_data() -> None:
    assert len(CYPHER_NODE_LABELS) == len(FIELDS) == 21
    assert "FOR_WORK" not in CYPHER_REL_TYPES
    prompt = cypher_schema_prompt()
    for lbl in CYPHER_NODE_LABELS:
        assert lbl in prompt
    for forbidden in ("WR-5A-", "ACT-5A-", "PO-REF-A-", "E-5101B"):
        assert forbidden not in prompt


@pytest.mark.parametrize(
    "bad_query,expected_match",
    [
        ("CREATE (n:Equipment {tag: 'E-9999'}) RETURN n", "read-only|CREATE|not allowed|forbidden|write|MATCH"),
        ("MATCH (e:Equipment) DETACH DELETE e RETURN count(e)", "read-only|DELETE|DETACH|not allowed|forbidden|write"),
        ("MATCH (e:Equipment) SET e.area = '510-Z' RETURN e", "read-only|SET|not allowed|forbidden|write"),
        ("MATCH (e:Equipment) RETURN e; MATCH (w:Work) RETURN w", "single|semicolon|;"),
        ("MATCH (e:Equipment) RETURN e UNION MATCH (w:Work) RETURN w", "UNION|not allowed|forbidden"),
        ("UNWIND [1, 2, 3] AS x RETURN x", "UNWIND|not allowed|forbidden|MATCH"),
        ("MATCH (e:Equipment) WHERE EXISTS { MATCH (w:Work) RETURN w } RETURN e", "Subquery|CASE"),
        ("MATCH (e:Equipment) RETURN COUNT { MATCH (w:Work) RETURN w }", "Subquery|CASE"),
        ("MATCH (e:Equipment) RETURN CASE WHEN e.area = '510-C' THEN 1 ELSE 0 END", "Subquery|CASE"),
        ("MATCH (e:Equipment)-[:CONNECTED_TO*]->(f:Equipment) RETURN e.tag, f.tag", "Unbounded|variable-length|hops"),
        ("MATCH (e:Equipment)-[:CONNECTED_TO*1..10]->(f:Equipment) RETURN e.tag, f.tag", "between 1 and 3"),
        ("MATCH (n) WHERE n.mandatory = true RETURN count(n)", "explicit Unit 5A label"),
        ("MATCH (e:Equipment)<--(w:Work) RETURN e.tag, w.id", "Unlabeled relationship"),
        ("MATCH (e:Equipment)<-[:ON_EQUIPMENT]-(x) RETURN e.tag, x.id", "explicit Unit 5A label"),
        ("MATCH (e:Equipment) RETURN e.tag, size([(e)<--(w:Work) | w.id]) AS jobs", "comprehension|Unlabeled|subscript"),
        ("MATCH (n:UnknownLabel) RETURN n.id", "Unknown Cypher node label"),
        ("MATCH (n:Nope {area: toLower('510-C')}) RETURN n.id", "Unknown Cypher node label"),
        ("MATCH (e:Equipment) WHERE e:Nope RETURN e.id", "Unknown Cypher node label"),
        ("MATCH (e:Equipment) RETURN e['tag']", "Dynamic bracket property lookup"),
        ("MATCH (e:Equipment) RETURN (e)['secret_column']", "Dynamic bracket property lookup"),
        ("MATCH (e:Equipment) RETURN properties(e)['x']", "Dynamic bracket property lookup"),
        ("MATCH (p:Permit)-[:FOR_WORK]->(w:Work) RETURN p.id, w.id", "Unknown Cypher relationship type"),
        ("MATCH (p:Permit)-[:ON_EQUIPMENT]->(e:Equipment)<-[:ON_EQUIPMENT]-(w:Work) RETURN p.id, w.id", "FOR_ACTIVITY"),
        ("MATCH (w:Work)-[:ON_EQUIPMENT]->(e:Equipment)<-[:ON_EQUIPMENT]-(p:Permit)-[:FOR_ACTIVITY]->(a:Activity) RETURN p.id, w.id", "FOR_ACTIVITY"),
        ("MATCH (p:Permit)-[:ON_EQUIPMENT]->(e:Equipment)<-[:ON_EQUIPMENT]-(w:Work), (c:Coverage)-[:FOR_ACTIVITY]->(a:Activity) RETURN p.id, w.id", "FOR_ACTIVITY"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work)-[:ON_EQUIPMENT]->(e:Equipment) WHERE (p)-[:ON_EQUIPMENT]->(e) RETURN p.id, w.id", "FOR_ACTIVITY"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (p2:Permit)-[:FOR_ACTIVITY|ON_EQUIPMENT]->(e:Equipment)<-[:ON_EQUIPMENT]-(w:Work) RETURN p2.id, w.id", "FOR_ACTIVITY"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE p.tag = w.tag RETURN p.id, w.id", "Permit\\.tag|Activity"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity) MATCH (w:Work {tag: p.tag}) RETURN p.id, w.id", "map literals"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work)-[:ON_EQUIPMENT]->(e:Equipment) WITH p AS x, w, e WHERE (x)-[:ON_EQUIPMENT]->(e) RETURN x.id, w.id", "WITH clauses are not allowed"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work)-[:ON_EQUIPMENT]->(e:Equipment) WITH coalesce(p) AS x, w, e WHERE (x)-[:ON_EQUIPMENT]->(e) RETURN x.id, w.id", "WITH clauses are not allowed"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WITH collect(p) AS ps, w WHERE any(q IN ps WHERE q.tag = w.tag) RETURN w.id", "WITH clauses are not allowed"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WITH head(collect(p)) AS x, w RETURN x.id, w.id", "WITH clauses are not allowed"),
        ("MATCH (w:Work)-[:ON_EQUIPMENT|FOR_ACTIVITY*3..3]-(a:Activity) RETURN DISTINCT w.id, a.id", "Variable-length paths traversing Permit and Work"),
        ("MATCH path = (w:Work)-[:ON_EQUIPMENT]->(e:Equipment) RETURN count(path)", "Path variable assignments"),
        ("MATCH (w:Work)-[:ON_EQUIPMENT]->(e:Equipment) RETURN nodes(w)", "Path inspection functions"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (p:Permit)-[:ON_EQUIPMENT]- >(e:Equipment)<-[:ON_EQUIPMENT]-(w:Work) RETURN p.id, w.id", "Whitespace inside relationship arrow"),
        ("MATCH (e:Equipment)< -[:ON_EQUIPMENT]-(p:Permit) RETURN p.id", "Whitespace inside relationship arrow"),
        ("MATCH (w:Work)- [*3..3]-(a:Activity) RETURN DISTINCT w.id, a.id", "Whitespace inside relationship arrow"),
        ("MATCH (w:Work)- [*]-(a:Activity) RETURN DISTINCT w.id, a.id", "Whitespace inside relationship arrow"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (p:Permit)- -(e:Equipment)- -(w:Work) RETURN p.id, w.id", "Whitespace inside relationship arrow"),
        ("MATCH (e:Equipment)< --(w:Work) RETURN e.tag, w.id", "Whitespace inside relationship arrow"),
        ("MATCH (e:Equipment)<- -(w:Work) RETURN e.tag, w.id", "Whitespace inside relationship arrow"),
        ("MATCH (e:Equipment)- - >(w:Work) RETURN e.tag, w.id", "Whitespace inside relationship arrow"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (starts:Work) WHERE starts = starts WITH p AS x, starts AS w WHERE x.tag = w.tag RETURN x.id, w.id", "Reserved words 'starts'"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE p.tag <> w.tag RETURN p.id, w.id", "Permit\\.tag"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE p.tag STARTS WITH w.tag RETURN p.id, w.id", "Permit\\.tag"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE w.tag IN [p.tag] RETURN p.id, w.id", "Permit\\.tag"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE trim(p.tag) = w.tag RETURN p.id, w.id", "Permit\\.tag"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE w.area = p.area RETURN p.id, w.id", "only allow literal comparisons"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE trim(p.area) = w.area RETURN p.id, w.id", "outside literal filters"),
        ("MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WITH p.tag AS t, p, w WHERE w.tag = t RETURN p.id, w.id", "WITH clauses are not allowed"),
        ("MATCH (x:Equipment|Nope) RETURN x.id", "Label expressions"),
        ("MATCH (e:Equipment) WHERE (e)<-[:ON_EQUIPMENT]-() RETURN e.tag", "Anonymous unlabeled"),
        ("MATCH (w:Work) WHERE NOT (w)-->() RETURN count(w)", "Unlabeled relationship"),
        ("MATCH (e:Equipment) RETURN e.secret_column", "Unknown Cypher property"),
        ("MATCH (e:Equipment) /* comment */ RETURN e.tag", "comment"),
        ("CALL db.labels() YIELD label RETURN label", "CALL|not allowed|forbidden|MATCH"),
    ],
)
def test_adversarial_and_unknown_schema_cypher_is_refused(bad_query: str, expected_match: str) -> None:
    with pytest.raises(InvalidRead, match=expected_match):
        validate_turnaround_cypher(bad_query)


def test_valid_cypher_allows_in_list_and_activity_linked_permit_plus_work() -> None:
    q_in = validate_turnaround_cypher(
        "MATCH (w:Work) WHERE w.area IN ['510-C', '510-D'] RETURN count(w) AS n"
    )
    assert "IN ['510-C', '510-D']" in q_in and q_in.endswith("LIMIT 50")

    q_lim = validate_turnaround_cypher("MATCH (e:Equipment) RETURN e.tag ORDER BY e.tag LIMIT 999")
    assert "LIMIT 100" in q_lim

    # Permit linked through Activity (:FOR_ACTIVITY) alongside Equipment-linked Work + literal Permit filter is valid
    q_act = validate_turnaround_cypher(
        "MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity)-[:ON_EQUIPMENT]->(e:Equipment)<-[:ON_EQUIPMENT]-(w:Work) "
        "WHERE p.status = 'Open' AND w.risk = 'High' RETURN DISTINCT a.id AS act"
    )
    # Parenthesized expression in WHERE (w.cost = (w.hours * 2)) and negative comparison (x < -1) stay allowed
    q_expr = validate_turnaround_cypher(
        "MATCH (w:Work) WHERE w.cost = (w.hours * 2) AND w.hours > -1 RETURN w.id"
    )
    assert "w.cost = (w.hours * 2)" in q_expr
    q_neg = validate_turnaround_cypher(
        "MATCH (o:Order) WHERE o.slack_days < -1 RETURN o.id"
    )
    assert "o.slack_days < -1" in q_neg
    q_sub = validate_turnaround_cypher(
        "MATCH (w:Work) WHERE w.hours - -1 > 0 RETURN w.id"
    )
    assert "w.hours - -1 > 0" in q_sub


def test_unavailable_handback_stays_unavailable_for_one_question(monkeypatch):
    ev = _make_evidence()
    client = ev.state.cow_client
    original = client.preview_handback
    calls = []

    def transient(*args):
        calls.append(args)
        if len(calls) == 1:
            raise EvidenceUnavailable("Unavailable")
        return original(*args)

    monkeypatch.setattr(client, "preview_handback", transient)
    before = default_cache_key(ev)
    with pytest.raises(EvidenceUnavailable):
        ev.dataset("handback")
    assert len(calls) == 1
    assert default_cache_key(Evidence(ev.state, ev.q, ev.equipment, ev.adjacency)) != before


def test_rejected_match_filters_cannot_widen_to_equipment_or_repairs(evidence_t0):
    from twin.analyst_plan import Context, propose_local, _repair_selection
    from twin.analyst_selection import intake_filters

    with pytest.raises(InvalidRead):
        _repair_selection("temporary repairs with rejected equipment matches")
    with pytest.raises(InvalidRead):
        intake_filters("work requests with rejected match proposals", FIELDS["work"].split())
    for wording in ("How many rejected equipment matches are there?",
                    "List work requests with rejected AI matches",
                    "Count work requests where the equipment match was rejected"):
        q = evidence_t0.q.model_copy(update={"question": wording})
        plan = propose_local(q, Context(), None)
        assert plan.subject.source == "work" and "match=rejected" in plan.subject.where


def test_active_work_disposition_and_proposal_changes():
    from twin.analyst_guards import domain_impossibility_guard
    from twin.analyst_selection import intake_filters
    from twin.analyst_plan import Context
    from twin.analyst_query import query
    from twin.analyst_schema import Filter, TypedRead, TypedTablePlan, validate_typed_plan

    ev = _make_evidence()
    item = ev.active[0]
    item.update(status="accepted", work_type_label="LateScopeAdd", match_status="rejected")
    rejected = "work requests with rejected equipment matches"
    assert domain_impossibility_guard(rejected, source="work") is None
    assert domain_impossibility_guard("rejected work requests", source="work") is not None
    for phrase, clause in ((rejected, "match=rejected"), ("unmatched work requests", "match!=accepted"),
                           ("work requests needing review", "match=needs_review")):
        assert clause in intake_filters(phrase, FIELDS["work"].split())
    for field, value in (("status", "accepted"), ("kind", "LateScopeAdd"), ("match", "rejected")):
        typed = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field=field, op="=", value=value)])])
        plan = validate_typed_plan(typed, "Count work requests", evidence=ev, last=Context(), tag=None)
        assert item["request_id"] in {r["id"] for r in query(Result(), plan.subject, ev.dataset("work"))}
    item.update(match_status="needs_review", proposal=None)
    before = default_cache_key(ev)
    item["proposal"] = {"tag": "E-5101B"}
    assert before != default_cache_key(ev)


def test_warm_graph_tracks_handback_lifecycle():
    from types import SimpleNamespace
    from fastapi import HTTPException
    from twin.analyst import Threads, _scope
    from twin.analyst_plan import Context, propose_local
    from twin.analyst_query import query
    from twin.analyst_schema import Filter, TypedRead, TypedTablePlan, validate_typed_plan
    from twin.execution_handback import HandbackAcceptPayload, HandbackEvidencePayload, HandbackRevokePayload

    ev = _make_evidence()
    cow = ev.state.cow_client
    epoch = ev.snapshot["epoch"]
    envelope = ev.dataset("handback").rows[0]["id"]
    actor = dict(envelope_id=envelope, exercise_epoch=epoch, exercise_id=ev.q.exercise_id,
                 actor_name="Demo Operations", actor_user_id="demo", actor_role="operations")
    cache = CypherGraphCache(max_entries=6)
    member = SimpleNamespace(user_id="demo", effective_role="operations", is_admin=False)
    original_scope = _scope(ev, member)
    threads = Threads()
    previous = None

    def check(status):
        nonlocal ev, previous
        ev = Evidence(ev.state, ev.q, ev.equipment, ev.adjacency)
        scope = _scope(ev, member)
        if previous:
            with pytest.raises(HTTPException) as stale:
                threads.load(previous, scope)
            assert stale.value.status_code == 409
        previous = threads.save(scope, Context())
        row = next(r for r in ev.dataset("handback").rows if r["id"] == envelope)
        assert row["status"] == status
        waiting = propose_local(ev.q.model_copy(update={"question": "Which systems are waiting for PSSR handback?"}), Context(), None)
        pending = query(Result(), waiting.subject, ev.dataset("handback"))
        assert (envelope in {r["id"] for r in pending}) == (status != "operations_handback_accepted")
        _, rows, _ = run_cypher(ev, "MATCH (h:Handback) RETURN h.id AS id, h.status AS status, h.revision AS revision",
                                question="Show handback status and revision", cache=cache)
        assert next(r for r in rows if r["id"] == envelope) == {k: row[k] for k in ("id", "status", "revision")}
        return dict(expected_epoch=epoch, expected_revision=row["revision"])

    try:
        version = check("evidence_incomplete")
        cow.update_evidence(**actor, payload=HandbackEvidencePayload(
            **version, mechanical_completion_verified=True, punchlist_category_a_closed=True,
            blinds_removed_verified=True, moc_closures_verified=True, mechanical_completion_ref="MC-1",
            punchlist_ref="PL-1", blind_log_ref="BL-1", moc_closure_ref="MOC-1"))
        assert ev.dataset("handback").rows[0]["status"] == "evidence_incomplete"
        assert _scope(ev, member) == original_scope
        version = check("pssr_evidence_assembled")
        assert _scope(ev, member) != original_scope
        cow.accept_handback(**actor, payload=HandbackAcceptPayload(**version))
        version = check("operations_handback_accepted")
        accepted = Filter(field="status", op="=", value="operations_handback_accepted")
        typed = TypedTablePlan(reads=[TypedRead(source="handback", op="count", where=[accepted])])
        plan = validate_typed_plan(typed, "How many accepted handbacks?", evidence=ev, last=Context(), tag=None)
        assert [r["id"] for r in query(Result(), plan.subject, ev.dataset("handback"))] == [envelope]
        cow.revoke_handback(**actor, payload=HandbackRevokePayload(**version, revocation_reason="Verify evidence again"))
        check("pssr_evidence_assembled")
        assert threads.load(previous, _scope(ev, member))
        run_cypher(ev, "MATCH (h:Handback) RETURN h.id", question="List handbacks", cache=cache)
        assert cache.build_count == 4
        # Simulate a new epoch delivered by IMPACT Web after an exercise reset.
        ev.state.sync_engine._get_state(ev.q.exercise_id).epoch = epoch + 1
        ev = Evidence(ev.state, ev.q, ev.equipment, ev.adjacency)
        assert ev.snapshot["epoch"] != epoch
        check("evidence_incomplete")
        assert cache.build_count == 5
    finally:
        cache.close()


def test_cross_table_cypher_uses_default_cache_key_and_handles_concurrent_builds(evidence_t0) -> None:
    cache = CypherGraphCache(max_entries=2)
    try:
        cypher = (
            "MATCH (r:Repair {closed: false})-[:ON_EQUIPMENT]->(e:Equipment)<-[:FOR_EQUIPMENT]-(o:Order {late: true}) "
            "RETURN DISTINCT e.tag AS tag, r.id AS repair, o.id AS order_id ORDER BY e.tag"
        )
        # Concurrent calls for the same unbuilt key must serialize and build the graph exactly once
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(
                lambda _: run_cypher(
                    evidence_t0,
                    cypher,
                    question="Which equipment with open temporary repairs has a late purchase order?",
                    cache=cache,
                ),
                range(4),
            ))
        assert cache.build_count == 1
        validated, rows, reading = results[0]
        assert [row["tag"] for row in rows] == ["E-5101B", "H-5101"]
        assert "Repair" in reading and "Equipment" in reading
        for _, r_other, _ in results[1:]:
            assert r_other == rows

        res = Result()
        render_cypher_result(res, validated, rows)
        assert len(res.tables) == 1
        assert res.tables[0]["rows"][0][0] == "E-5101B"

        # Changing scenario changes default_cache_key
        ev_refill = _make_evidence(as_of_month="T-0", scenario="refill")
        assert default_cache_key(ev_refill) != default_cache_key(evidence_t0)
    finally:
        cache.close()


def test_in_list_named_parameters_and_computed_pressure_margin_execute(evidence_t0) -> None:
    cache = CypherGraphCache(max_entries=2)
    try:
        in_q = "MATCH (w:Work) WHERE w.area IN ['510-A', '510-B'] RETURN count(w) AS jobs"
        _, rows_in, _ = run_cypher(evidence_t0, in_q, question="How many jobs in 510-A or 510-B?", cache=cache)
        assert int(rows_in[0]["jobs"]) == 71

        param_q = (
            "MATCH (w:Work) WHERE w.area = $area AND w.mandatory = true "
            "RETURN count(w) AS jobs, sum(w.cost) AS total_cost"
        )
        _, rows, _ = run_cypher(
            evidence_t0,
            param_q,
            question="Mandatory jobs in 510-C",
            params={"area": "510-C"},
            cache=cache,
        )
        assert int(rows[0]["jobs"]) == 16

        margin_q = (
            "MATCH (e:Equipment) WHERE e.design_barg IS NOT NULL AND e.operating_barg IS NOT NULL "
            "RETURN e.tag AS tag, e.design_barg - e.operating_barg AS margin "
            "ORDER BY margin ASC, e.tag ASC LIMIT 5"
        )
        _, rows2, _ = run_cypher(
            evidence_t0,
            margin_q,
            question="Smallest margin between design pressure and operating pressure",
            cache=cache,
        )
        assert len(rows2) == 5
        assert rows2[0]["tag"] == "D-5101"
        assert float(rows2[0]["margin"]) == 4.5
    finally:
        cache.close()


def test_parameter_readings_preserve_negation_and_operand_order():
    from twin.analyst_cypher import render_cypher_reading

    labels = [render_cypher_reading(f"MATCH (a:Activity) WHERE {predicate} RETURN a.id")
              for predicate in ("$prior_tag IN a.tag", "NOT ($prior_tag IN a.tag)",
                                "a.area = $prior_area", "NOT (a.area = $prior_area)", "$prior_area = a.area")]
    assert len(set(labels)) == len(labels)
    assert "prior tag IN tag" in labels[0] and "NOT" in labels[1]
    assert "NOT" in labels[3] and "prior area = area" in labels[4]
    alias = "MATCH (w:Work) WITH w.area AS area WHERE area = $prior_area RETURN area"
    assert "area = prior area" in render_cypher_reading(alias)
    for condition in ("NOT (a.area = $prior_area AND a.trade = $prior_trade)",
                      "NOT (a)-[:ON_EQUIPMENT]->(:Equipment {tag: $prior_tag})"):
        reading = render_cypher_reading(f"MATCH (a:Activity) WHERE {condition} RETURN a.id")
        assert "NOT (" in reading


def test_stored_cypher_binds_prior_and_keeps_focus(evidence_t0):
    from twin import analyst

    last = analyst.Context(focus="tag=E-5101B")
    opt = analyst.ClarificationDraft(route="cypher", cypher="MATCH (e:Equipment {tag: $prior_tag}) RETURN e.tag AS tag")
    choice = analyst._compile_clarification_option(evidence_t0, opt, last, None)
    plan, out, _, meta = analyst._execute_clarification_choice(evidence_t0, choice, last, None, 25)
    assert out.tables[0]["rows"] == [["E-5101B"]]
    assert plan and out.focus == last.focus
    assert meta["params"]["prior_tag"] == "E-5101B"


@pytest.mark.parametrize("param", ["prior_tag", "bogus_param", "0", ""])
def test_stored_cypher_rejects_unbound_options(evidence_t0, param):
    from twin import analyst

    opt = analyst.ClarificationDraft(route="cypher", cypher=f"MATCH (e:Equipment) WHERE e.tag = ${param} RETURN e.tag")
    with pytest.raises(InvalidRead, match="Unbound"):
        analyst._compile_clarification_option(evidence_t0, opt, analyst.Context(focus="area=510-A"), None)


def test_clarification_scopes_options_and_preserves_equipment_focus(evidence_t0, evidence_t3):
    from twin import analyst

    work = analyst.ClarificationDraft(route="cypher", cypher="MATCH (w:Work) RETURN w.id")
    with pytest.raises(EvidenceUnavailable):
        analyst._compile_clarification_option(evidence_t3, work, analyst.Context(), None)
    unknown = analyst.ClarificationDraft(route="cypher", cypher="MATCH (e:Equipment {tag: 'E-9901'}) RETURN e.tag")
    with pytest.raises(InvalidRead):
        analyst._compile_clarification_option(evidence_t0, unknown, analyst.Context(), None)
    out = Result()
    render_cypher_result(out, "MATCH (s:Signal) RETURN s.tag, s.instrument", [{"tag": "R-5102", "instrument": "TT-5202"}])
    assert out.focus == "tag=R-5102" and out.assumptions["tags"] == ["R-5102"]


def test_cypher_requires_question_refuses_unknown_ids_and_domain_guards(evidence_t0) -> None:
    cache = CypherGraphCache(max_entries=2)
    try:
        with pytest.raises(InvalidRead, match="non-empty user question"):
            run_cypher(evidence_t0, "MATCH (e:Equipment) RETURN e.tag", question="", cache=cache)
        with pytest.raises(InvalidRead, match="Unknown or unauthorized entity"):
            run_cypher(evidence_t0, "MATCH (w:Work {id: 'WR-5A-9999'}) RETURN w.id", question="Show WR-5A-9999", cache=cache)
        with pytest.raises(InvalidRead, match="Unknown or unauthorized entity"):
            run_cypher(
                evidence_t0,
                "MATCH (e:Equipment {tag: $t}) RETURN e.tag",
                question="Show E-9901",
                params={"t": "E-9901"},
                cache=cache,
            )
        with pytest.raises(HardGuardError):
            run_cypher(
                evidence_t0,
                "MATCH (w:Work) RETURN sum(w.cost) AS c",
                question="Convert total request cost into EUR",
                cache=cache,
            )
    finally:
        cache.close()


def test_cypher_refuses_unavailable_tables_and_repair_flags_on_t3_and_contractor_role(evidence_t0, evidence_t3) -> None:
    cache = CypherGraphCache(max_entries=4)
    try:
        # At T-3, current T-0 Work is unavailable and MUST refuse (never return 0).
        with pytest.raises(EvidenceUnavailable, match="Work"):
            run_cypher(evidence_t3, "MATCH (w:Work) RETURN count(w) AS n", question="Count active work requests", cache=cache)

        # Contractor Reviewer at T-0 vs default facilitator at T-0
        ev_contractor = _make_evidence(as_of_month="T-0", ppc_role="Contractor Reviewer")
        assert default_cache_key(ev_contractor) != default_cache_key(evidence_t0)
        entry = cache.acquire(ev_contractor, cache_key=default_cache_key(ev_contractor))
        unavailable = set(entry.unavailable)
        unavailable_props = set(entry.unavailable_props)
        cache.release(entry)
        assert {"Repair", "Risk", "Trade"} <= unavailable
        assert {"has_repair", "open_repair", "closed_repair"} <= unavailable_props

        # Restricted label refuses cleanly
        with pytest.raises(EvidenceUnavailable, match="Repair"):
            run_cypher(ev_contractor, "MATCH (r:Repair) RETURN count(r) AS c", question="Count temporary repairs", cache=cache)
        with pytest.raises(EvidenceUnavailable, match="Risk"):
            run_cypher(ev_contractor, "MATCH (rk:Risk) RETURN count(rk) AS c", question="Count discovery risks", cache=cache)
        # Work query touching repair flags refuses cleanly instead of returning a false 0
        with pytest.raises(EvidenceUnavailable, match="open_repair"):
            run_cypher(
                ev_contractor,
                "MATCH (w:Work) WHERE w.open_repair = true RETURN count(w) AS c",
                question="Count jobs with open temporary repairs",
                cache=cache,
            )
        # Reaching unavailable Repair or Trade via labeled WHERE or varlen path MUST raise EvidenceUnavailable
        with pytest.raises(EvidenceUnavailable, match="Repair"):
            run_cypher(
                ev_contractor,
                "MATCH (w:Work) WHERE NOT (w)-[:HAS_REPAIR]->(:Repair) RETURN count(w) AS c",
                question="Count jobs with no temporary repairs",
                cache=cache,
            )
        with pytest.raises(EvidenceUnavailable, match="Trade"):
            run_cypher(
                ev_contractor,
                "MATCH (lb:Labor) WHERE NOT (lb)-[:OF_TRADE]->(:Trade) RETURN count(lb) AS c",
                question="Count labor lines with no trade",
                cache=cache,
            )
        with pytest.raises(InvalidRead, match="Variable-length paths traversing Permit and Work"):
            run_cypher(
                ev_contractor,
                "MATCH (w:Work)-[:HAS_REPAIR|ON_EQUIPMENT*2..2]->(e:Equipment) RETURN count(e) AS c",
                question="Count equipment reachable via two hops",
                cache=cache,
            )
        with pytest.raises(EvidenceUnavailable, match="Repair"):
            run_cypher(
                ev_contractor,
                "MATCH (w:Work)-[:HAS_REPAIR*1..2]-(w2:Work) RETURN count(w2) AS c",
                question="Count work requests linked via repair",
                cache=cache,
            )
        # Unlabeled variable in WHERE touching an unavailable endpoint raises EvidenceUnavailable
        with pytest.raises(EvidenceUnavailable, match="Repair"):
            run_cypher(
                ev_contractor,
                "MATCH (w:Work) WHERE NOT (w)-[:HAS_REPAIR]->(r) RETURN count(w) AS c",
                question="Count jobs without repairs",
                cache=cache,
            )
        # Legitimate bound Work-to-Equipment WHERE pattern still succeeds for Contractor Reviewer
        _, ok_rows, _ = run_cypher(
            ev_contractor,
            "MATCH (w:Work), (e:Equipment) WHERE (w)-[:ON_EQUIPMENT]->(e) RETURN count(w) AS c",
            question="Count equipment-linked work requests",
            cache=cache,
        )
        assert ok_rows and ok_rows[0]["c"] >= 1
        # Anonymous ON_EQUIPMENT at T-3 is refused by the anonymous node guard
        with pytest.raises(InvalidRead, match="Anonymous unlabeled"):
            run_cypher(
                evidence_t3,
                "MATCH (e:Equipment) WHERE (e)<-[:ON_EQUIPMENT]-() RETURN e.tag",
                question="Equipment linked to anything at T-3",
                cache=cache,
            )
    finally:
        cache.close()


def test_relate_read_only_engine_blocks_write_even_if_validator_bypassed(evidence_t0) -> None:
    cache = CypherGraphCache(max_entries=2)
    try:
        db_path = cache.get_or_build(evidence_t0, cache_key=default_cache_key(evidence_t0))
        with pytest.raises(RuntimeError):
            cache.execute_raw_readonly(db_path, "CREATE (e:Equipment {tag: 'E-9999'}) RETURN e.tag")
    finally:
        cache.close()


def test_permit_variable_wrapping_and_alias_start_finish_guards() -> None:
    # Flat, nested, function-wrapped, and parenthesized Permit expressions before RETURN
    # must ALL be refused by the structural allowlist in Work queries.
    for bad_q in (
        "MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE head([p]).tag = w.tag RETURN p.id, w.id LIMIT 10",
        "MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE any(x IN [p] WHERE x.tag = w.tag) RETURN p.id, w.id LIMIT 10",
        "MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE properties(p).tag = w.tag RETURN p.id, w.id LIMIT 10",
        "MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE w.area IN [head([p]).area] RETURN p.id, w.id LIMIT 10",
        "MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE last([head([1]), p]).tag = w.tag RETURN p.id, w.id LIMIT 10",
        "MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE any(x IN [head([1]), p] WHERE x.tag = w.tag) RETURN p.id, w.id LIMIT 10",
        "MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE coalesce(p).tag = w.tag RETURN p.id, w.id LIMIT 10",
        "MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE (p).tag = w.tag RETURN p.id, w.id LIMIT 10",
    ):
        with pytest.raises(InvalidRead, match="Permit variables before RETURN"):
            validate_turnaround_cypher(bad_q)

    # Concatenation/arithmetic after a literal RHS cannot sneak a Work join past the literal comparison check
    for bad_concat in (
        "MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE p.area = '510-B' + w.area RETURN p.id, w.id LIMIT 10",
        "MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE p.status = 'Open' + w.status RETURN p.id, w.id LIMIT 10",
        "MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE p.activity = '' + w.id RETURN p.id, w.id LIMIT 10",
        "MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity), (w:Work) WHERE p.shift = 0 + w.hours RETURN p.id, w.id LIMIT 10",
    ):
        with pytest.raises(InvalidRead, match="only allow literal comparisons"):
            validate_turnaround_cypher(bad_concat)

    # Legitimate Permit literal filter + Activity/Equipment bridge in a Work query still passes
    ok_bridge = (
        "MATCH (p:Permit)-[:FOR_ACTIVITY]->(a:Activity)-[:ON_EQUIPMENT]->(e:Equipment)<-[:ON_EQUIPMENT]-(w:Work) "
        "WHERE p.status = 'issued' RETURN p.id, w.id LIMIT 10"
    )
    assert validate_turnaround_cypher(ok_bridge) == ok_bridge

    # Aliasing .start and .finish as `AS start` / `AS finish` must not be rejected as forbidden Cypher keywords
    ok_q = "MATCH (a:Activity) RETURN a.id AS id, a.start AS start, a.finish AS finish LIMIT 10"
    assert validate_turnaround_cypher(ok_q) == ok_q


def test_prior_cypher_params_and_two_stage_setup_work_aggregation(evidence_t0) -> None:
    from twin.analyst_cypher import extract_prior_cypher_params, record_prior_tags
    from twin.analyst_plan import Context, Plan, Read

    out = Result()
    record_prior_tags(out, [{"tag": f"E-51{i:02d}"} for i in range(35)])
    assert len(out.assumptions["tags"]) == 35
    out_too_many = Result()
    record_prior_tags(out_too_many, [{"tag": f"E-51{i:02d}"} for i in range(45)])
    assert "tags" not in out_too_many.assumptions

    ctx = Context(
        focus="tag=E-5101B",
        assumptions={"tags": ["E-5101A", "E-5101B"], "order_id": "PO-REF-A-001", "setup_id": "CL-001"},
        plan=Plan(reads=[Read(source="connections", op="list", where=["origin=E-5101B", "area=510-B"])]),
    )
    params = extract_prior_cypher_params(ctx)
    assert params["prior_tag"] == "E-5101B"
    assert params["prior_tags"] == ["E-5101A", "E-5101B"]
    assert params["prior_order_id"] == "PO-REF-A-001"
    assert params["prior_setup_id"] == "CL-001"
    assert params["prior_area"] == "510-B"

    # Unbound $param reference must fail validation before execution
    with pytest.raises(InvalidRead, match="Unbound Cypher parameter"):
        run_cypher(
            evidence_t0,
            "MATCH (e:Equipment) WHERE e.tag = $missing_param RETURN e.tag LIMIT 10",
            question="Show that equipment",
            params=params,
        )

    # Two-stage Setup+Work aggregation returns exact per-area totals without fan-out double counting
    two_stage = (
        "MATCH (s:Setup)-[:FOR_REQUEST]->(w:Work) "
        "WHERE s.kind = 'isolation' "
        "WITH s, count(DISTINCT w) AS work_count "
        "RETURN s.area AS area, sum(s.cost) AS total_cost, sum(s.hours) AS total_hours, sum(work_count) AS linked_work "
        "ORDER BY total_cost DESC"
    )
    _, rows, _ = run_cypher(evidence_t0, two_stage, question="Show isolation setup cost, hours, and linked work count by area")
    assert len(rows) == 4
    by_area = {r["area"]: (r["total_cost"], r["total_hours"], r["linked_work"]) for r in rows}
    ds = evidence_t0.dataset("setups")
    expected = {}
    for row in ds.rows:
        if row["kind"] == "isolation":
            a = row["area"]
            c, h, n = expected.get(a, (0, 0, 0))
            expected[a] = (c + row["cost"], h + row["hours"], n + len(row["request"]))
    assert by_area == expected

    # _run on a single activity with multiple tags preserves both activity and tags in assumptions for $prior_tags
    from twin.analyst import _run
    multi_act = next(r for r in evidence_t0.dataset("activities").rows if len(r.get("tag") or []) >= 2)
    run_out = _run(evidence_t0, Plan(reads=[Read(source="activities", op="list", where=[f"activity={multi_act['activity']}"])]), Context(), None, 25)
    assert run_out.assumptions.get("activity") == multi_act["activity"]
    assert run_out.assumptions.get("tags") == sorted(multi_act["tag"])
    run_params = extract_prior_cypher_params(Context(focus=run_out.focus, assumptions=run_out.assumptions))
    assert run_params["prior_activity"] == multi_act["activity"]
    assert run_params["prior_tags"] == sorted(multi_act["tag"])


def test_twin_docker_packaging_includes_relate_and_reason_effort() -> None:
    raw_lines = (ROOT / "apps/twin/Dockerfile").read_text(encoding="utf-8").splitlines()
    instructions: list[str] = []
    buf = ""
    for line in raw_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.endswith("\\"):
            buf += stripped[:-1].strip() + " "
        else:
            instructions.append((buf + stripped).strip())
            buf = ""
    if buf:
        instructions.append(buf.strip())

    run_cmds = [inst for inst in instructions if inst.startswith("RUN ")]
    expected_steps = (
        "curl -sSfL https://relatedb.ai/install.sh -o /tmp/relate-install.sh",
        "bash /tmp/relate-install.sh",
        "rm -f /tmp/relate-install.sh",
        "install -m 0755 /root/.local/bin/relate /usr/local/bin/relate",
        "rm -f /root/.local/bin/relate",
        "relate --version",
    )
    matched = [cmd for cmd in run_cmds if all(step in cmd for step in expected_steps)]
    assert matched, f"Missing Relate install RUN instruction in apps/twin/Dockerfile: {run_cmds}"
    positions = [matched[0].index(step) for step in expected_steps]
    assert positions == sorted(positions), f"Relate install steps out of order: {matched[0]}"

    compose_lines = [
        ln.strip()
        for ln in (ROOT / "compose.yml").read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    assert "REASON_EFFORT: ${REASON_EFFORT:-}" in compose_lines

    for env_file in (".env.example", ".env.local.example"):
        env_lines = [ln.strip() for ln in (ROOT / env_file).read_text(encoding="utf-8").splitlines()]
        idx = env_lines.index("REASON_MODEL=")
        assert env_lines[idx + 1] == "REASON_EFFORT=", f"{env_file} must place non-comment REASON_EFFORT= immediately after REASON_MODEL="


def test_one_process_cannot_reuse_operating_evidence_between_apps():
    from world_bundle_example import planning_app

    issued = _make_evidence(factory=planning_app)
    other = _make_evidence()
    query = "MATCH (s:Signal) RETURN count(s) AS total"
    cache = CypherGraphCache(max_entries=2)
    try:
        _, rows, _ = run_cypher(issued, query, question="Count signals", cache=cache)
        assert rows == [{"total": len(issued.ot["streams"])}]
        with pytest.raises(EvidenceUnavailable, match="Signal"):
            run_cypher(other, query, question="Count signals", cache=cache)
        assert default_cache_key(issued) != default_cache_key(other)
        assert run_cypher(issued, query, question="Count signals", cache=cache)[1] == rows
    finally:
        cache.close()
