"""Tests for D25 typed table plans, schema enums, field classes, validators,
rank-then-aggregate queries, plain-language reading, and stored clarifications (PR 4).
"""
from __future__ import annotations

import os
from pathlib import Path
import sys

from pydantic import ValidationError
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps/twin/backend"))

from twin.analyst_plan import Context  # noqa: E402
from twin.analyst_query import InvalidRead, Plan, Read, Result, SizeMismatch, query  # noqa: E402
from twin.analyst_schema import (  # noqa: E402
    Filter,
    ModelEnvelope,
    SCHEMA_ENUMS,
    TypedRead,
    TypedTablePlan,
    canonical_plan,
    render_plan_sentence,
    validate_typed_plan,
)
from twin.analyst_sources import Evidence  # noqa: E402
from twin.app import create_app  # noqa: E402
from twin.asset_context import build_equipment_adjacency  # noqa: E402
from twin.planning_evidence import PlanningQuestion  # noqa: E402


@pytest.fixture(scope="module")
def evidence():
    with pytest.MonkeyPatch.context() as env:
        for name in ("PPC_OBSERVABLE_API_URL", "PPC_ROLE", "DECISION_ENV_FILE", "DECISION_API_KEY", "DECIDER_API_KEY"):
            env.delenv(name, raising=False)
        env.setenv("DEMO_OPEN_ACCESS", "true")
        app = create_app(scenario_dir=ROOT / "data/scenario", auth_mode="local")
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        st = app.state
        q = PlanningQuestion(panel="pack", tag="E-5101B", request_id="WR-5A-0147", as_of_month="T-0", shift=25, question="seed")
        return Evidence(st, q, st.store.list_equipment(), build_equipment_adjacency(st.scenario_dir))


def test_tilde_substring_operator_is_rejected_by_filter_schema() -> None:
    with pytest.raises(ValidationError):
        Filter(field="risk", op="~", value="High")  # type: ignore[arg-type]


def test_valid_zero_match_enum_values_pass_validation(evidence) -> None:
    for source, field, val, q in (
        ("work", "risk", "Low", "How many low risk jobs are there?"),
        ("repairs", "closed", "yes", "How many temporary repairs are closed?"),
        ("reviews", "status", "approved", "How many shift reviews are approved?"),
    ):
        tp = TypedTablePlan(reads=[TypedRead(source=source, op="count", where=[Filter(field=field, op="=", value=val)])])
        plan = validate_typed_plan(tp, q, evidence=evidence, last=Context(), tag=None)
        res = Result()
        rows = query(res, plan.reads[0], evidence.dataset(source))
        assert rows == []


def test_unknown_enum_or_unknown_entity_id_is_refused(evidence) -> None:
    bad_enum = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="risk", op="=", value="Extreme")])])
    with pytest.raises(InvalidRead):
        validate_typed_plan(bad_enum, "How many extreme risk jobs?", evidence=evidence, last=Context(), tag=None)

    bad_id = TypedTablePlan(reads=[TypedRead(source="work", op="list", where=[Filter(field="request", op="=", value="WR-5A-9999")])])
    with pytest.raises(InvalidRead):
        validate_typed_plan(bad_id, "Show WR-5A-9999", evidence=evidence, last=Context(), tag=None)

    bad_tag = TypedTablePlan(reads=[TypedRead(source="equipment", op="list", where=[Filter(field="tag", op="=", value="E-9901")])])
    with pytest.raises(InvalidRead):
        validate_typed_plan(bad_tag, "Show equipment E-9901", evidence=evidence, last=Context(), tag=None)


@pytest.mark.parametrize(
    "source,op,measure,q",
    [
        ("activities", "avg", "shift", "What is the average shift of activities?"),
        ("activities", "avg", "start", "What is the average start shift?"),
        ("coverage", "sum", "day", "What is the sum of days?"),
        ("handback", "avg", "revision", "What is the average revision?"),
        ("equipment", "sum", "operating_barg", "What is the total operating pressure?"),
    ],
)
def test_non_aggregatable_calendar_and_index_fields_are_refused(evidence, source, op, measure, q) -> None:
    tp = TypedTablePlan(reads=[TypedRead(source=source, op=op, measure=measure)])
    with pytest.raises(InvalidRead):
        validate_typed_plan(tp, q, evidence=evidence, last=Context(), tag=None)


def test_average_people_per_task_validates_and_computes_accurately(evidence) -> None:
    tp = TypedTablePlan(reads=[TypedRead(source="activities", op="avg", measure="people")])
    plan = validate_typed_plan(tp, "What is the average number of people per task?", evidence=evidence, last=Context(), tag=None)
    res = Result()
    rows = query(res, plan.reads[0], evidence.dataset("activities"))
    assert len(rows) == 26
    assert res.tables[0]["rows"][0][-1] == "14.31"
    sentence = render_plan_sentence(plan, res)
    assert "average" in sentence.lower() and "people" in sentence.lower() and "activities" in sentence.lower()


def test_rank_then_aggregate_in_single_query(evidence) -> None:
    """'What is the average cost of the top 3 jobs by hours?' runs in one validated Read."""
    tp = TypedTablePlan(
        reads=[
            TypedRead(
                source="work",
                op="avg",
                measure="cost",
                rank_by="hours",
                selection_mode="top",
                limit=3,
                order="desc",
            )
        ]
    )
    plan = validate_typed_plan(tp, "What is the average cost of the top 3 jobs by hours?", evidence=evidence, last=Context(), tag=None)
    res = Result()
    selected = query(res, plan.reads[0], evidence.dataset("work"))
    assert len(selected) == 3
    top3 = sorted(evidence.dataset("work").rows, key=lambda r: (-r["hours"], r["id"]))[:3]
    expected_avg = round(sum(r["cost"] for r in top3) / 3, 2)
    got_text = res.tables[0]["rows"][0][-1].replace("$", "").replace(",", "")
    assert abs(float(got_text) - expected_avg) < 0.02
    assert "top 3" in render_plan_sentence(plan, res).lower()


def test_grounded_number_and_unit_validator_rejects_dropped_numbers_and_swapped_units(evidence) -> None:
    # Dropping "1000" from "jobs over 1000 hours" must fail
    dropped = TypedTablePlan(reads=[TypedRead(source="work", op="count")])
    with pytest.raises(InvalidRead):
        validate_typed_plan(dropped, "How many jobs exceed 1000 hours?", evidence=evidence, last=Context(), tag=None)

    # Swapping hours for cost ("cost>400" on "over 400 hours") must fail
    swapped = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="cost", op=">", value="400")])])
    with pytest.raises(InvalidRead):
        validate_typed_plan(swapped, "How many jobs exceed 400 hours?", evidence=evidence, last=Context(), tag=None)

    # Spelled number ("three") must bind to limit=3
    spelled_ok = TypedTablePlan(
        reads=[TypedRead(source="work", op="list", measure="cost", selection_mode="top", limit=3, order="desc")]
    )
    plan = validate_typed_plan(spelled_ok, "Show the top three jobs by cost", evidence=evidence, last=Context(), tag=None)
    assert plan.reads[0].limit == 3


def test_subject_where_cannot_cheat_stated_size(evidence) -> None:
    # Valid: "Which of all 46 jobs in 510-C are optional?" -> subject_where=[area=510-C], where=[area=510-C, mandatory=no]
    ok = TypedTablePlan(
        reads=[
            TypedRead(
                source="work",
                op="list",
                where=[Filter(field="area", op="=", value="510-C"), Filter(field="mandatory", op="=", value="no")],
                subject_where=[Filter(field="area", op="=", value="510-C")],
                expected_subject_size=46,
                show_all_rows=True,
            )
        ]
    )
    plan = validate_typed_plan(ok, "Which of all 46 jobs in 510-C are optional?", evidence=evidence, last=Context(), tag=None)
    res = Result()
    selected = query(res, plan.reads[0], evidence.dataset("work"))
    assert len(selected) == 30

    # Cheating: subject_where omits area=510-C when area=510-C is in where and expected_subject_size=200
    cheat = TypedTablePlan(
        reads=[
            TypedRead(
                source="work",
                op="sum",
                measure="cost",
                where=[Filter(field="area", op="=", value="510-C")],
                subject_where=[],
                expected_subject_size=200,
            )
        ]
    )
    plan_cheat = validate_typed_plan(cheat, "What is the total cost of all 200 jobs in 510-C?", evidence=evidence, last=Context(), tag=None)
    with pytest.raises(SizeMismatch):
        query(Result(), plan_cheat.reads[0], evidence.dataset("work"))


def test_work_grouped_by_tag_excludes_unmatched_by_default(evidence) -> None:
    tp = TypedTablePlan(reads=[TypedRead(source="work", op="count", by="tag", selection_mode="top", limit=3)])
    plan = validate_typed_plan(tp, "Which equipment tag has the most jobs?", evidence=evidence, last=Context(), tag=None)
    assert "match=accepted" in plan.reads[0].where


def test_from_prior_expands_server_side_without_echoing_prior_values(evidence) -> None:
    prior_read = Read(source="work", op="list", measure="cost", limit=3, order="desc")
    prior_read._explicit_rank = True
    last = Context(plan=Plan(reads=[prior_read]), shown=3)

    follow = TypedTablePlan(
        reads=[TypedRead(source="work", op="sum", measure="hours", from_prior="same_population")]
    )
    plan = validate_typed_plan(follow, "How many direct hours for those jobs?", evidence=evidence, last=last, tag=None)
    res = Result()
    selected = query(res, plan.reads[0], evidence.dataset("work"))
    assert len(selected) == 3
    assert res.tables[0]["rows"][0][-1] == "4,896"

    # Deictic follow-up with from_prior="none" must fail validation
    bad_follow = TypedTablePlan(reads=[TypedRead(source="work", op="sum", measure="hours", from_prior="none")])
    with pytest.raises(InvalidRead):
        validate_typed_plan(bad_follow, "How many direct hours for those jobs?", evidence=evidence, last=last, tag=None)


def test_repair_fields_attach_for_not_equals_and_group_by(evidence) -> None:
    from twin.analyst import _needs_repairs

    r_neq = Read(source="work", op="count", where=["open_repair!=yes"])
    r_by = Read(source="work", op="count", by="open_repair")
    r_plain = Read(source="work", op="count", where=["mandatory=yes"])
    assert _needs_repairs(r_neq) is True
    assert _needs_repairs(r_by) is True
    assert _needs_repairs(r_plain) is False


def test_canonical_plan_ignores_cosmetic_differences() -> None:
    a = Plan(reads=[Read(source="work", op="count", where=["area=510-C", "mandatory=yes"], limit=8)])
    b = Plan(reads=[Read(source="work", op="count", where=["mandatory=yes", "area=510-C"], limit=15)])
    assert canonical_plan(a) == canonical_plan(b)


def test_threads_clarifications_execute_stored_plan_without_clobbering_context() -> None:
    from twin.analyst import Threads

    threads = Threads()
    scope = ("EX-DEMO", "u1", "facilitator", True)
    base_plan = Plan(reads=[Read(source="work", op="list", measure="cost", limit=3)])
    turn = threads.save(scope, Context(plan=base_plan, shown=3))

    opt_a = Plan(reads=[Read(source="work", op="count", where=["mandatory=no"])])
    opt_b = Plan(reads=[Read(source="work", op="count", where=["risk=High"])])
    threads.store_clarifications(turn, scope, {"c1": opt_a, "c2": opt_b})

    # Prior context stays untouched while clarifications wait
    ctx = threads.load(turn, scope)
    assert ctx.plan == base_plan and ctx.shown == 3

    # Mismatched scope MUST return None BEFORE valid pick, and MUST NOT consume the entry
    assert threads.take_clarification(turn, ("EX-DEMO", "other", "facilitator", True), "c1") is None
    picked = threads.take_clarification(turn, scope, "c1")
    assert picked == opt_a
    # Consumed entry cannot be replayed
    assert threads.take_clarification(turn, scope, "c1") is None


def test_model_envelope_enforces_zero_prose_discriminated_shape() -> None:
    env = ModelEnvelope(action="unsupported", route="none")
    assert env.action == "unsupported"
    # Unknown extra field (prose) is rejected
    with pytest.raises(ValidationError):
        ModelEnvelope(action="unsupported", route="none", prose="hello")  # type: ignore[call-arg]
    # Execute without matching payload is rejected
    with pytest.raises(ValidationError):
        ModelEnvelope(action="execute", route="table")
    # Clarify requires 2 to 3 structured options with zero model-written prose labels
    tp1 = TypedTablePlan(reads=[TypedRead(source="work", op="count")])
    with pytest.raises(ValidationError):
        ModelEnvelope(action="clarify", route="none", options=[{"route": "table", "table_plan": tp1}])  # type: ignore[list-item]
    # Unsupported cannot carry a plan
    with pytest.raises(ValidationError):
        ModelEnvelope(action="unsupported", route="table", table_plan=tp1)


def test_adversarial_stated_size_cannot_drop_shift_or_area_bounds(evidence) -> None:
    # Trigger 1: "total hours of all 26 activities on shift 3" cannot drop shift=3 from subject_where
    tp1 = TypedTablePlan(
        reads=[
            TypedRead(
                source="activities",
                op="sum",
                measure="hours",
                where=[Filter(field="shift", op="=", value=3)],
                subject_where=[],
                expected_subject_size=26,
            )
        ]
    )
    plan1 = validate_typed_plan(tp1, "What are the total hours of all 26 activities on shift 3?", evidence=evidence, last=Context(), tag=None)
    with pytest.raises(SizeMismatch):
        query(Result(), plan1.reads[0], evidence.dataset("activities"))

    # Trigger 2: "Which of all 200 510-C jobs are optional?" cannot drop area=510-C from subject_where
    tp2 = TypedTablePlan(
        reads=[
            TypedRead(
                source="work",
                op="list",
                where=[Filter(field="area", op="=", value="510-C"), Filter(field="mandatory", op="=", value="no")],
                subject_where=[],
                expected_subject_size=200,
            )
        ]
    )
    plan2 = validate_typed_plan(tp2, "Which of all 200 510-C jobs are optional?", evidence=evidence, last=Context(), tag=None)
    with pytest.raises(SizeMismatch):
        query(Result(), plan2.reads[0], evidence.dataset("work"))


def test_from_prior_rejects_cross_table_switch_and_renders_inherited_ranking(evidence) -> None:
    prior_act = Read(source="activities", op="list", measure="hours", limit=3, order="desc")
    prior_act._explicit_rank = True
    last_act = Context(plan=Plan(reads=[prior_act]), shown=3)

    bad_cross = TypedTablePlan(
        reads=[TypedRead(source="work", op="sum", measure="cost", from_prior="regroup_leaders")]
    )
    with pytest.raises(InvalidRead, match="cannot switch tables"):
        validate_typed_plan(bad_cross, "Total cost for those by area", evidence=evidence, last=last_act, tag=None)

    # Inherited ranking must appear in the plain-English reading
    prior_work = Read(source="work", op="list", measure="cost", limit=3, order="desc")
    prior_work._explicit_rank = True
    last_work = Context(plan=Plan(reads=[prior_work]), shown=3)
    ok_follow = TypedTablePlan(
        reads=[TypedRead(source="work", op="sum", measure="hours", from_prior="same_population")]
    )
    plan = validate_typed_plan(ok_follow, "How many hours for those jobs?", evidence=evidence, last=last_work, tag=None)
    sentence = render_plan_sentence(plan)
    assert "top 3" in sentence.lower() and "cost" in sentence.lower()


def test_bare_numbers_comparator_direction_ungrounded_ids_and_work_kind_enum(evidence) -> None:
    # Bare number ("shift 25") cannot be dropped
    dropped_shift = TypedTablePlan(reads=[TypedRead(source="activities", op="count")])
    with pytest.raises(InvalidRead, match="Bare number"):
        validate_typed_plan(dropped_shift, "How many activities run on shift 25?", evidence=evidence, last=Context(), tag=None)

    # Inverted comparator ("exceed 1000 hours" with hours<1000) is refused
    inverted = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op="<", value=1000)])])
    with pytest.raises(InvalidRead, match="Comparator mismatch"):
        validate_typed_plan(inverted, "How many jobs exceed 1000 hours?", evidence=evidence, last=Context(), tag=None)

    # Authorized but ungrounded entity ID (WR-5A-0001 not in question or context) is refused
    fabricated = TypedTablePlan(reads=[TypedRead(source="work", op="list", where=[Filter(field="request", op="=", value="WR-5A-0001")])])
    with pytest.raises(InvalidRead, match="Ungrounded entity"):
        validate_typed_plan(fabricated, "Show active jobs", evidence=evidence, last=Context(), tag=None)

    # Unknown work.kind enum value is refused
    bad_kind = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="kind", op="=", value="FakeWorkKind")])])
    with pytest.raises(InvalidRead, match="Unknown enum"):
        validate_typed_plan(bad_kind, "How many fake work kind jobs are there?", evidence=evidence, last=Context(), tag=None)


def test_rank_by_generalizes_without_keyerror_and_generic_in_operator_executes(evidence) -> None:
    # activities list ranked by people (previously crashed _rank_summary with KeyError)
    act_tp = TypedTablePlan(
        reads=[TypedRead(source="activities", op="list", measure="hours", rank_by="people", selection_mode="top", limit=3)]
    )
    act_plan = validate_typed_plan(act_tp, "Show hours for the top 3 activities by people", evidence=evidence, last=Context(), tag=None)
    act_res = Result()
    act_rows = query(act_res, act_plan.reads[0], evidence.dataset("activities"))
    assert len(act_rows) == 3

    # orders list ranked by weeks (orders has no "area" column; must not crash with KeyError)
    ord_tp = TypedTablePlan(
        reads=[TypedRead(source="orders", op="list", measure="slack_days", rank_by="weeks", selection_mode="top", limit=3)]
    )
    ord_plan = validate_typed_plan(ord_tp, "Show slack days for the top 3 orders by weeks", evidence=evidence, last=Context(), tag=None)
    ord_res = Result()
    ord_rows = query(ord_res, ord_plan.reads[0], evidence.dataset("orders"))
    assert len(ord_rows) == 3

    # Generic 'in' operator works on non-trade fields AND underscored trade/enum values
    in_tp = TypedTablePlan(
        reads=[TypedRead(source="work", op="count", where=[Filter(field="area", op="in", value="510-A,510-B")])]
    )
    in_plan = validate_typed_plan(in_tp, "How many jobs are in 510-A and 510-B?", evidence=evidence, last=Context(), tag=None)
    in_res = Result()
    in_rows = query(in_res, in_plan.reads[0], evidence.dataset("work"))
    assert len(in_rows) == 71  # 39 in 510-A + 32 in 510-B

    # Underscored trade values in labor (regression guard for trade in pipefitter,instrument_tech)
    labor_in = TypedTablePlan(
        reads=[TypedRead(source="labor", op="sum", measure="hours", by="trade", where=[Filter(field="trade", op="in", value="pipefitter,instrument_tech")])]
    )
    labor_plan = validate_typed_plan(labor_in, "Total labor hours for pipefitter and instrument tech", evidence=evidence, last=Context(), tag=None)
    labor_res = Result()
    labor_rows = query(labor_res, labor_plan.reads[0], evidence.dataset("labor"))
    assert any(r["trade"] == "instrument_tech" for r in labor_rows)

    # Dropped area on stated-size question ("all 200 jobs in 510-C" with where=[]) is refused
    dropped_area = TypedTablePlan(reads=[TypedRead(source="work", op="sum", measure="cost", expected_subject_size=200)])
    with pytest.raises(InvalidRead, match="510-C"):
        validate_typed_plan(dropped_area, "What is the total cost of all 200 jobs in 510-C?", evidence=evidence, last=Context(), tag=None)

    # Unprompted area filter added by model is refused
    added_area = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="area", op="=", value="510-C")])])
    with pytest.raises(InvalidRead, match="Ungrounded area"):
        validate_typed_plan(added_area, "How many mandatory jobs are there?", evidence=evidence, last=Context(), tag=None)

    # Exact comparator check: "exceed 1000 hours" with "=" is refused; "at least 1000" with ">" is refused
    eq_exceed = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op="=", value=1000)])])
    with pytest.raises(InvalidRead, match="Comparator mismatch"):
        validate_typed_plan(eq_exceed, "How many jobs exceed 1000 hours?", evidence=evidence, last=Context(), tag=None)
    gt_atleast = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op=">", value=1000)])])
    with pytest.raises(InvalidRead, match="Comparator mismatch"):
        validate_typed_plan(gt_atleast, "How many jobs have at least 1000 hours?", evidence=evidence, last=Context(), tag=None)

    # Negated phrases ("no more than 1000 hours") require <= and reject >
    lte_ok = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op="<=", value=1000)])])
    validate_typed_plan(lte_ok, "How many jobs have no more than 1000 hours?", evidence=evidence, last=Context(), tag=None)
    gt_nomore = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op=">", value=1000)])])
    with pytest.raises(InvalidRead, match="Comparator mismatch"):
        validate_typed_plan(gt_nomore, "How many jobs have no more than 1000 hours?", evidence=evidence, last=Context(), tag=None)

    # Currency multipliers with or without "$" ("$500k", "500k", "1.5 million", "500 thousand dollars")
    bad_500k = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="cost", op="<", value=500000)])])
    with pytest.raises(InvalidRead, match="Comparator mismatch"):
        validate_typed_plan(bad_500k, "How many jobs cost over $500k?", evidence=evidence, last=Context(), tag=None)
    ok_1m = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="cost", op=">", value=1000000)])])
    validate_typed_plan(ok_1m, "How many jobs cost over $1 million?", evidence=evidence, last=Context(), tag=None)
    # Without "$" sign: dropped filter or unscaled wrong value MUST be rejected; scaled value MUST pass
    dropped_500k = TypedTablePlan(reads=[TypedRead(source="work", op="count")])
    with pytest.raises(InvalidRead):
        validate_typed_plan(dropped_500k, "How many jobs cost over 500k?", evidence=evidence, last=Context(), tag=None)
    ok_500k = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="cost", op=">", value=500000)])])
    validate_typed_plan(ok_500k, "How many jobs cost over 500k?", evidence=evidence, last=Context(), tag=None)
    wrong_1_5m = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="cost", op=">", value=1.5)])])
    with pytest.raises(InvalidRead):
        validate_typed_plan(wrong_1_5m, "How many jobs cost over 1.5 million?", evidence=evidence, last=Context(), tag=None)
    ok_1_5m = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="cost", op=">", value=1500000)])])
    validate_typed_plan(ok_1_5m, "How many jobs cost over 1.5 million?", evidence=evidence, last=Context(), tag=None)
    wrong_500t = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="cost", op=">", value=500)])])
    with pytest.raises(InvalidRead):
        validate_typed_plan(wrong_500t, "How many jobs cost over 500 thousand dollars?", evidence=evidence, last=Context(), tag=None)
    ok_500t = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="cost", op=">", value=500000)])])
    validate_typed_plan(ok_500t, "How many jobs cost over 500 thousand dollars?", evidence=evidence, last=Context(), tag=None)


@pytest.mark.parametrize(
    "phrase,want_op,bad_op",
    [
        ("no greater than", "<=", ">"),
        ("not greater than", "<=", ">"),
        ("no higher than", "<=", ">"),
        ("not higher than", "<=", ">"),
        ("doesn't exceed", "<=", ">"),
        ("doesnt exceed", "<=", ">"),
        ("don\u2019t exceed", "<=", ">"),
        ("isn't over", "<=", ">"),
        ("not to exceed", "<=", ">"),
        ("won't exceed", "<=", ">"),
        ("without exceeding", "<=", ">"),
        ("doesn't go over", "<=", ">"),
        ("hasn't exceeded", "<=", ">"),
        ("up to", "<=", ">"),
        ("at or below", "<=", ">"),
        ("a maximum of", "<=", ">"),
        ("not fewer than", ">=", "<"),
        ("no lower than", ">=", "<"),
        ("not lower than", ">=", "<"),
        ("won't drop below", ">=", "<"),
        ("at or above", ">=", "<"),
        ("a minimum of", ">=", "<"),
        ("go above", ">", "<="),
        ("goes over", ">", "<="),
        ("fall under", "<", ">="),
        ("go under", "<", ">="),
        ("drops below", "<", ">="),
    ],
)
def test_all_negated_comparators_enforce_exact_operator(evidence, phrase: str, want_op: str, bad_op: str) -> None:
    q = f"How many jobs have {phrase} 1000 hours?"
    good = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op=want_op, value=1000)])])
    validate_typed_plan(good, q, evidence=evidence, last=Context(), tag=None)
    bad = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op=bad_op, value=1000)])])
    with pytest.raises(InvalidRead, match="Comparator mismatch"):
        validate_typed_plan(bad, q, evidence=evidence, last=Context(), tag=None)


def test_postfix_comparators_unmatched_negation_window_and_ungrounded_inequality(evidence) -> None:
    # Postfix "or less" / "or more" enforce exact <= / >=
    q_le = "How many jobs have 1000 hours or less?"
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op="<=", value=1000)])]),
        q_le,
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    with pytest.raises(InvalidRead, match="Comparator mismatch"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op=">", value=1000)])]),
            q_le,
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    q_ge = "How many jobs have 1000 hours or more?"
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op=">=", value=1000)])]),
        q_ge,
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    with pytest.raises(InvalidRead, match="Comparator mismatch"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op="<", value=1000)])]),
            q_ge,
            evidence=evidence,
            last=Context(),
            tag=None,
        )

    # 4-word fail-closed negation & exclusion window catches adverbs, negated postfix, and exclusions
    for tricky_q, op in (
        ("How many jobs doesn't really exceed 1000 hours?", ">"),
        ("How many jobs hasn't dropped below 1000 hours?", "<"),
        ("How many jobs don't have 1000 hours or more?", ">="),
        ("How many jobs are not at or above 1000 hours?", ">="),
        ("How many jobs don't have at least 1000 hours?", ">="),
        ("How many jobs excluding those over 1000 hours?", ">"),
        ("How many jobs except those over 1000 hours?", ">"),
        ("How many jobs other than those over 1000 hours?", ">"),
        ("How many jobs apart from those over 1000 hours?", ">"),
        ("How many jobs besides those over 1000 hours?", ">"),
    ):
        with pytest.raises(InvalidRead, match="Negated comparator"):
            validate_typed_plan(
                TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op=op, value=1000)])]),
                tricky_q,
                evidence=evidence,
                last=Context(),
                tag=None,
            )

    # Specific multi-word field hints (planned_hours vs actual_hours, planned_cost vs actual_cost) bind bidirectionally
    for q_hist, good_fld, bad_fld, val in (
        ("How many history records have planned hours over 100 hours?", "planned_hours", "actual_hours", 100),
        ("How many history records have actual hours over 100 hours?", "actual_hours", "planned_hours", 100),
        ("How many history records have planned cost over $50k?", "planned_cost", "actual_cost", 50000),
        ("How many history records have actual cost over $50k?", "actual_cost", "planned_cost", 50000),
    ):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="history", op="count", where=[Filter(field=good_fld, op=">", value=val)])]),
            q_hist,
            evidence=evidence,
            last=Context(),
            tag=None,
        )
        with pytest.raises(InvalidRead, match="Comparator field mismatch"):
            validate_typed_plan(
                TypedTablePlan(reads=[TypedRead(source="history", op="count", where=[Filter(field=bad_fld, op=">", value=val)])]),
                q_hist,
                evidence=evidence,
                last=Context(),
                tag=None,
            )

    # Unhinted "activities under 24 hours" binds to base field hours, rejecting float_hours<24
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="activities", op="count", where=[Filter(field="hours", op="<", value=24)])]),
        "How many activities run under 24 hours?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    with pytest.raises(InvalidRead, match="Comparator field mismatch"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="activities", op="count", where=[Filter(field="float_hours", op="<", value=24)])]),
            "How many activities run under 24 hours?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )

    # Single-filter field mismatch MUST fail closed ("float under 24 hours" cannot bind to hours<24; "score above 12" cannot bind to hours>12)
    with pytest.raises(InvalidRead, match="Comparator field mismatch"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="activities", op="count", where=[Filter(field="hours", op="<", value=24)])]),
            "How many activities have float under 24 hours?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    with pytest.raises(InvalidRead, match="Comparator field mismatch"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op=">", value=12)])]),
            "How many jobs have score above 12?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )

    # Two-pass binding accepts unhinted duration + hinted float ("activities over 24 hours with float under 24 hours")
    validate_typed_plan(
        TypedTablePlan(
            reads=[
                TypedRead(
                    source="activities",
                    op="count",
                    where=[Filter(field="hours", op=">", value=24), Filter(field="float_hours", op="<", value=24)],
                )
            ]
        ),
        "How many activities over 24 hours with float under 24 hours?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )

    # Postfix "or greater" / "or higher" / "or lower" and row-limit "up to 5 jobs" work cleanly
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op=">=", value=1000)])]),
        "How many jobs have 1000 hours or greater?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="work", op="list", limit=5, where=[Filter(field="hours", op=">", value=1000)])]),
        "Show up to 5 jobs over 1000 hours",
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="work", op="list", limit=8, where=[Filter(field="hours", op=">", value=1000)])]),
        "Show up to 8 large jobs over 1000 hours",
        evidence=evidence,
        last=Context(),
        tag=None,
    )

    # Row limit and filter sharing the same number ("top 3 ... on shift 3") must bind one-to-one
    q_top3_s3 = "List the top 3 activities by hours on shift 3"
    with pytest.raises(InvalidRead, match="Bare number 3"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="activities", op="list", measure="hours", selection_mode="top", limit=3)]),
            q_top3_s3,
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    with pytest.raises(InvalidRead, match="Grounded rank limit 3"):
        validate_typed_plan(
            TypedTablePlan(
                reads=[
                    TypedRead(
                        source="activities",
                        op="list",
                        measure="hours",
                        selection_mode="top",
                        limit=8,
                        where=[Filter(field="shift", op="=", value=3)],
                    )
                ]
            ),
            q_top3_s3,
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    validate_typed_plan(
        TypedTablePlan(
            reads=[
                TypedRead(
                    source="activities",
                    op="list",
                    measure="hours",
                    selection_mode="top",
                    limit=3,
                    where=[Filter(field="shift", op="=", value=3)],
                )
            ]
        ),
        q_top3_s3,
        evidence=evidence,
        last=Context(),
        tag=None,
    )

    # Reverse numeric grounding refuses ungrounded numeric equality filter (e.g. invented shift=3)
    with pytest.raises(InvalidRead, match="not grounded in the question"):
        validate_typed_plan(
            TypedTablePlan(
                reads=[
                    TypedRead(
                        source="activities",
                        op="count",
                        where=[Filter(field="area", op="=", value="510-C"), Filter(field="shift", op="=", value=3)],
                    )
                ]
            ),
            "How many activities are in 510-C?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )

    # Post-comparator hint does not collide with a following prepositional restriction ("float over 10 on shift 3")
    validate_typed_plan(
        TypedTablePlan(
            reads=[
                TypedRead(
                    source="activities",
                    op="count",
                    where=[Filter(field="float_hours", op=">", value=10), Filter(field="shift", op="=", value=3)],
                )
            ]
        ),
        "How many activities have float over 10 on shift 3?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )

    # Repeated numbers across comparator+equality or two equalities bind one-to-one ("float over 10 on shift 10", "shift 3 on day 3")
    with pytest.raises(InvalidRead, match="Bare number 10"):
        validate_typed_plan(
            TypedTablePlan(
                reads=[TypedRead(source="activities", op="count", where=[Filter(field="float_hours", op=">", value=10)])]
            ),
            "How many activities have float over 10 on shift 10?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    with pytest.raises(InvalidRead, match="Bare number 3"):
        validate_typed_plan(
            TypedTablePlan(
                reads=[TypedRead(source="coverage", op="count", where=[Filter(field="shift", op="=", value=3)])]
            ),
            "How many crew assignments on shift 3 on day 3?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )

    # "up to N" followed by preposition+all+noun ("score up to 12 across all areas", "float up to 10 for all jobs")
    # is treated as a <= comparator, NOT a row limit
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="work", op="list", where=[Filter(field="score", op="<=", value=12)])]),
        "Which jobs have a score up to 12 across all areas?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    with pytest.raises(InvalidRead, match="Comparator phrase <= 12"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="work", op="list")]),
            "Which jobs have a score up to 12 across all areas?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="activities", op="list", where=[Filter(field="float_hours", op="<=", value=10)])]),
        "Which activities have float up to 10 for all jobs?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    with pytest.raises(InvalidRead, match="Comparator phrase <= 10"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="activities", op="list", limit=10)]),
            "Which activities have float up to 10 for all jobs?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )

    # Repeated unit quantities outside comparators bind one-to-one WITH field hints
    q_dup_cost = "How many history records have $5k planned cost and $5k actual cost?"
    validate_typed_plan(
        TypedTablePlan(
            reads=[
                TypedRead(
                    source="history",
                    op="count",
                    where=[Filter(field="planned_cost", op="=", value=5000), Filter(field="actual_cost", op="=", value=5000)],
                )
            ]
        ),
        q_dup_cost,
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    for bad_where in (
        [Filter(field="planned_cost", op="=", value=5000)],
        [Filter(field="planned_cost", op="=", value=5000), Filter(field="planned_cost", op="=", value=5000)],
        [Filter(field="planned_cost", op="=", value=5000), Filter(field="variance_cost", op="=", value=5000)],
    ):
        with pytest.raises(InvalidRead, match="Grounded quantity 5000"):
            validate_typed_plan(
                TypedTablePlan(reads=[TypedRead(source="history", op="count", where=bad_where)]),
                q_dup_cost,
                evidence=evidence,
                last=Context(),
                tag=None,
            )
    # Earlier-quantity field hints must NOT override the next quantity's post-hint across "but" or comparators
    q_but = "How many history records had $5k planned cost but $8k actual cost?"
    validate_typed_plan(
        TypedTablePlan(
            reads=[
                TypedRead(
                    source="history",
                    op="count",
                    where=[Filter(field="planned_cost", op="=", value=5000), Filter(field="actual_cost", op="=", value=8000)],
                )
            ]
        ),
        q_but,
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    with pytest.raises(InvalidRead, match="Grounded quantity 8000"):
        validate_typed_plan(
            TypedTablePlan(
                reads=[
                    TypedRead(
                        source="history",
                        op="count",
                        where=[Filter(field="planned_cost", op="=", value=5000), Filter(field="planned_cost", op="=", value=8000)],
                    )
                ]
            ),
            q_but,
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    q_comp_two = "How many history records have over $5k of planned cost and over $8k of actual cost?"
    validate_typed_plan(
        TypedTablePlan(
            reads=[
                TypedRead(
                    source="history",
                    op="count",
                    where=[Filter(field="planned_cost", op=">", value=5000), Filter(field="actual_cost", op=">", value=8000)],
                )
            ]
        ),
        q_comp_two,
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    with pytest.raises(InvalidRead, match="Comparator field mismatch"):
        validate_typed_plan(
            TypedTablePlan(
                reads=[
                    TypedRead(
                        source="history",
                        op="count",
                        where=[Filter(field="planned_cost", op=">", value=5000), Filter(field="planned_cost", op=">", value=8000)],
                    )
                ]
            ),
            q_comp_two,
            evidence=evidence,
            last=Context(),
            tag=None,
        )

    # Positional span cuts prevent cross-family hint leakage in either comparator family order
    with pytest.raises(InvalidRead, match="Ambiguous unhinted comparator"):
        validate_typed_plan(
            TypedTablePlan(
                reads=[
                    TypedRead(
                        source="history",
                        op="count",
                        where=[Filter(field="planned_cost", op=">", value=5000), Filter(field="planned_cost", op="<=", value=8000)],
                    )
                ]
            ),
            "How many history records have planned cost over $5k actual at most $8k?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    with pytest.raises(InvalidRead, match="Ambiguous unhinted comparator"):
        validate_typed_plan(
            TypedTablePlan(
                reads=[
                    TypedRead(
                        source="history",
                        op="count",
                        where=[Filter(field="planned_cost", op="<=", value=8000), Filter(field="planned_cost", op=">", value=5000)],
                    )
                ]
            ),
            "How many history records have planned cost at most $8k actual over $5k?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )

    # Single-field ranges ("score at least 5 and at most 9", "planned cost over $5k and under $8k") inherit cleanly
    # and refuse moving one bound to another field
    validate_typed_plan(
        TypedTablePlan(
            reads=[
                TypedRead(
                    source="work",
                    op="count",
                    where=[Filter(field="score", op=">=", value=5), Filter(field="score", op="<=", value=9)],
                )
            ]
        ),
        "How many jobs have score at least 5 and at most 9?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    with pytest.raises(InvalidRead, match="Comparator field mismatch"):
        validate_typed_plan(
            TypedTablePlan(
                reads=[
                    TypedRead(
                        source="work",
                        op="count",
                        where=[Filter(field="score", op=">=", value=5), Filter(field="hours", op="<=", value=9)],
                    )
                ]
            ),
            "How many jobs have score at least 5 and at most 9?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    validate_typed_plan(
        TypedTablePlan(
            reads=[
                TypedRead(
                    source="history",
                    op="count",
                    where=[Filter(field="planned_cost", op=">", value=5000), Filter(field="planned_cost", op="<", value=8000)],
                )
            ]
        ),
        "How many history records have planned cost over $5k and under $8k?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )

    # Single equality field swap and bare-number field swap ("shift 3" -> coverage.day=3) MUST be refused
    with pytest.raises(InvalidRead, match="Grounded quantity 5000"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="history", op="count", where=[Filter(field="planned_cost", op="=", value=5000)])]),
            "How many history records have $5k actual cost?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    with pytest.raises(InvalidRead, match="Bare number 3"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="coverage", op="count", where=[Filter(field="day", op="=", value=3)])]),
            "How many crew assignments on shift 3?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )

    # Same-clause "up to" hint check accepts comma and "and" clauses, and Step 4b refuses wrong limit
    for q_up_to in ("Show jobs over 1000 hours, up to 5 jobs", "Show jobs over 1000 hours and up to 5 jobs"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="work", op="list", limit=5, where=[Filter(field="hours", op=">", value=1000)])]),
            q_up_to,
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    with pytest.raises(InvalidRead, match="Grounded row limit 5"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="work", op="list", limit=8)]),
            "Show up to 5 jobs",
            evidence=evidence,
            last=Context(),
            tag=None,
        )

    # Default limit=8 MUST NEVER absorb a dropped shift or unit quantity filter
    with pytest.raises(InvalidRead, match="Bare number 8"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="activities", op="list", limit=8)]),
            "List activities on shift 8",
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    with pytest.raises(InvalidRead, match="Grounded quantity 8"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="activities", op="list", limit=8)]),
            "List activities that take 8 hours",
            evidence=evidence,
            last=Context(),
            tag=None,
        )

    # Post-comparator field hints ("under 24 hours of float", "over $5k of actual cost") bind in both directions
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="activities", op="count", where=[Filter(field="float_hours", op="<", value=24)])]),
        "How many activities have under 24 hours of float?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    with pytest.raises(InvalidRead, match="Comparator field mismatch"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="activities", op="count", where=[Filter(field="hours", op="<", value=24)])]),
            "How many activities have under 24 hours of float?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="history", op="count", where=[Filter(field="actual_cost", op=">", value=5000)])]),
        "How many history records have over $5k of actual cost?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    with pytest.raises(InvalidRead, match="Comparator field mismatch"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="history", op="count", where=[Filter(field="planned_cost", op=">", value=5000)])]),
            "How many history records have over $5k of actual cost?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )

    # Ungrounded inequality filter (question has no recognized comparator phrase) fails closed
    with pytest.raises(InvalidRead, match="not grounded by a recognized comparator"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op=">", value=1000)])]),
            "How many jobs have 1000 hours?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )


def test_comparator_binding_checks_unit_field_and_non_currency_multipliers(evidence) -> None:
    # Swapped operators across two different units with the same numeric threshold MUST be refused
    q_swap = "How many jobs have no more than 50 hours and cost over 50 dollars?"
    swapped = TypedTablePlan(
        reads=[
            TypedRead(
                source="work",
                op="count",
                where=[Filter(field="hours", op=">", value=50), Filter(field="cost", op="<=", value=50)],
            )
        ]
    )
    with pytest.raises(InvalidRead, match="Comparator mismatch"):
        validate_typed_plan(swapped, q_swap, evidence=evidence, last=Context(), tag=None)
    good_swap = TypedTablePlan(
        reads=[
            TypedRead(
                source="work",
                op="count",
                where=[Filter(field="hours", op="<=", value=50), Filter(field="cost", op=">", value=50)],
            )
        ]
    )
    validate_typed_plan(good_swap, q_swap, evidence=evidence, last=Context(), tag=None)

    # Swapped operators across same-unit fields (hours vs float_hours) and unit-less fields MUST be refused
    q_same_unit = "How many activities have hours over 24 hours with float under 24 hours?"
    swapped_act = TypedTablePlan(
        reads=[
            TypedRead(
                source="activities",
                op="count",
                where=[Filter(field="hours", op="<", value=24), Filter(field="float_hours", op=">", value=24)],
            )
        ]
    )
    with pytest.raises(InvalidRead, match="Comparator mismatch"):
        validate_typed_plan(swapped_act, q_same_unit, evidence=evidence, last=Context(), tag=None)
    good_act = TypedTablePlan(
        reads=[
            TypedRead(
                source="activities",
                op="count",
                where=[Filter(field="hours", op=">", value=24), Filter(field="float_hours", op="<", value=24)],
            )
        ]
    )
    validate_typed_plan(good_act, q_same_unit, evidence=evidence, last=Context(), tag=None)

    q_unitless = "How many jobs have hours over 50 and cost under 50?"
    swapped_ul = TypedTablePlan(
        reads=[
            TypedRead(
                source="work",
                op="count",
                where=[Filter(field="hours", op="<", value=50), Filter(field="cost", op=">", value=50)],
            )
        ]
    )
    with pytest.raises(InvalidRead, match="Comparator mismatch"):
        validate_typed_plan(swapped_ul, q_unitless, evidence=evidence, last=Context(), tag=None)

    # Non-currency multipliers ("over 10k hours", "1.5 thousand hours") and spaced "$5 m"
    ok_10k_h = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op=">", value=10000)])])
    validate_typed_plan(ok_10k_h, "How many jobs have over 10k hours?", evidence=evidence, last=Context(), tag=None)
    ok_1500_h = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op=">", value=1500)])])
    validate_typed_plan(ok_1500_h, "How many jobs have over 1.5 thousand hours?", evidence=evidence, last=Context(), tag=None)
    ok_5m = TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="cost", op=">", value=5000000)])])
    validate_typed_plan(ok_5m, "How many jobs cost over $5 m?", evidence=evidence, last=Context(), tag=None)


def test_regroup_all_preserves_inherited_ranking(evidence) -> None:
    prior_top3 = Read(source="work", op="list", measure="cost", limit=3, order="desc")
    prior_top3._explicit_rank = True
    reg_tp = TypedTablePlan(reads=[TypedRead(source="work", op="count", by="area", from_prior="regroup_all")])
    reg_plan = validate_typed_plan(
        reg_tp,
        "Break those down by area",
        evidence=evidence,
        last=Context(plan=Plan(reads=[prior_top3]), shown=3),
        tag=None,
    )
    reg_res = Result()
    reg_rows = query(reg_res, reg_plan.reads[0], evidence.dataset("work"))
    assert len(reg_rows) == 3


def test_clarification_choice_id_executes_once_and_rejects_replay() -> None:
    from fastapi.testclient import TestClient

    with pytest.MonkeyPatch.context() as env:
        for name in ("PPC_OBSERVABLE_API_URL", "PPC_ROLE", "DECISION_ENV_FILE", "DECISION_API_KEY", "DECIDER_API_KEY"):
            env.delenv(name, raising=False)
        env.setenv("DEMO_OPEN_ACCESS", "true")
        app = create_app(scenario_dir=ROOT / "data/scenario", auth_mode="local")
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        with TestClient(app) as client:
            base = client.post(
                "/api/v1/planning/answer",
                json={
                    "tag": "E-5101B",
                    "request_id": "WR-5A-0147",
                    "panel": "pack",
                    "as_of_month": "T-0",
                    "shift": 25,
                    "turn": "",
                    "question": "How many jobs are mandatory?",
                    "use_live_ai": False,
                },
            ).json()
            turn = base["turn"]
            # Store a clarification plan under the active turn's exact scope
            threads = app.state.planning_threads
            with threads._lock:
                _, exact_scope, _ = threads._entries[turn]
            opt_plan = Plan(reads=[Read(source="work", op="count", where=["mandatory=no"])])
            threads.store_clarifications(turn, exact_scope, {"opt_a": opt_plan})

            picked = client.post(
                "/api/v1/planning/answer",
                json={
                    "tag": "E-5101B",
                    "request_id": "WR-5A-0147",
                    "panel": "pack",
                    "as_of_month": "T-0",
                    "shift": 25,
                    "turn": turn,
                    "choice_id": "opt_a",
                    "question": "optional jobs",
                    "use_live_ai": False,
                },
            )
            assert picked.status_code == 200
            body = picked.json()
            assert body["explanation"] == "clarified"
            assert body["tables"][0]["rows"][0][-1] == "113"

            # Replaying the consumed choice_id must return 409
            replay = client.post(
                "/api/v1/planning/answer",
                json={
                    "tag": "E-5101B",
                    "request_id": "WR-5A-0147",
                    "panel": "pack",
                    "as_of_month": "T-0",
                    "shift": 25,
                    "turn": turn,
                    "choice_id": "opt_a",
                    "question": "optional jobs",
                    "use_live_ai": False,
                },
            )
            assert replay.status_code == 409


def test_dropped_stated_subject_size_is_rejected(evidence) -> None:
    omitted = TypedTablePlan(
        reads=[TypedRead(source="work", op="sum", measure="cost", where=[Filter(field="area", op="=", value="510-C")])]
    )
    with pytest.raises(InvalidRead, match="expected_subject_size"):
        validate_typed_plan(omitted, "What is the total cost of all 200 jobs in 510-C?", evidence=evidence, last=Context(), tag=None)


def test_schema_prompt_summary_lists_all_21_tables_with_no_row_data() -> None:
    from twin.analyst_schema import schema_prompt_summary
    from twin.analyst_sources import FIELDS

    summary = schema_prompt_summary()
    for tbl in FIELDS:
        assert f"- {tbl}:" in summary
    for forbidden in ("WR-5A-", "ACT-5A-", "PO-REF-A-", "E-5101B"):
        assert forbidden not in summary


def test_render_plan_sentence_preserves_two_char_operators() -> None:
    plan = Plan(
        reads=[
            Read(
                source="work",
                op="count",
                where=["hours>=1000", "hours<=50", "risk!=High"],
            )
        ]
    )
    sentence = render_plan_sentence(plan)
    assert "hours >= 1000" in sentence
    assert "hours <= 50" in sentence
    assert "risk != High" in sentence
    assert "> =" not in sentence
    assert "< =" not in sentence
    assert "! =" not in sentence


def test_numeric_equality_and_inequality_consumed_one_to_one_including_prior(evidence) -> None:
    q = "How many jobs exceed 1000 hours?"
    for extra in (
        Filter(field="cost", op="=", value=1000),
        Filter(field="hours", op="=", value=1000),
        Filter(field="cost", op="!=", value=1000),
    ):
        bad = TypedTablePlan(
            reads=[
                TypedRead(
                    source="work",
                    op="count",
                    where=[Filter(field="hours", op=">", value=1000), extra],
                )
            ]
        )
        with pytest.raises(InvalidRead, match="not grounded in the question|Ambiguous comparator binding"):
            validate_typed_plan(bad, q, evidence=evidence, last=Context(), tag=None)

    prior_ctx = Context(plan=Plan(reads=[Read(source="work", op="count", where=["hours>1000"])]))
    # Repeating exact inherited numeric filter on follow-up passes
    ok_follow = TypedTablePlan(
        reads=[
            TypedRead(
                source="work",
                op="count",
                from_prior="same_population",
                where=[Filter(field="risk", op="=", value="High"), Filter(field="hours", op=">", value=1000)],
            )
        ]
    )
    validate_typed_plan(ok_follow, "Of those, how many are high risk?", evidence=evidence, last=prior_ctx, tag=None)
    # Changing operator or field on inherited numeric value is refused
    for bad_inherited in (
        Filter(field="hours", op="=", value=1000),
        Filter(field="cost", op="=", value=1000),
        Filter(field="cost", op="!=", value=1000),
    ):
        bad_follow = TypedTablePlan(
            reads=[
                TypedRead(
                    source="work",
                    op="count",
                    from_prior="same_population",
                    where=[Filter(field="risk", op="=", value="High"), bad_inherited],
                )
            ]
        )
        with pytest.raises(InvalidRead, match="not grounded in the question|Ambiguous comparator binding"):
            validate_typed_plan(bad_follow, "Of those, how many are high risk?", evidence=evidence, last=prior_ctx, tag=None)


def test_multi_read_aggregation_binds_area_and_stated_size_per_read(evidence) -> None:
    q = "What is the total cost of all 46 jobs in 510-C?"
    dropped_both = TypedTablePlan(
        reads=[
            TypedRead(
                source="work",
                op="count",
                where=[Filter(field="area", op="=", value="510-C")],
                expected_subject_size=46,
            ),
            TypedRead(source="work", op="sum", measure="cost"),
        ]
    )
    with pytest.raises(InvalidRead, match="dropped stated population size|dropped named area"):
        validate_typed_plan(dropped_both, q, evidence=evidence, last=Context(), tag=None)

    dropped_area = TypedTablePlan(
        reads=[
            TypedRead(
                source="work",
                op="count",
                where=[Filter(field="area", op="=", value="510-C")],
                expected_subject_size=46,
            ),
            TypedRead(source="work", op="sum", measure="cost", expected_subject_size=46),
        ]
    )
    with pytest.raises(InvalidRead, match="dropped named area"):
        validate_typed_plan(dropped_area, q, evidence=evidence, last=Context(), tag=None)

    ok_both = TypedTablePlan(
        reads=[
            TypedRead(
                source="work",
                op="count",
                where=[Filter(field="area", op="=", value="510-C")],
                expected_subject_size=46,
            ),
            TypedRead(
                source="work",
                op="sum",
                measure="cost",
                where=[Filter(field="area", op="=", value="510-C")],
                expected_subject_size=46,
            ),
        ]
    )
    validate_typed_plan(ok_both, q, evidence=evidence, last=Context(), tag=None)

    # Whole-plant comparison query still permits an unfiltered baseline sum alongside the area sum
    comp_plan = TypedTablePlan(
        reads=[
            TypedRead(source="work", op="sum", measure="cost", where=[Filter(field="area", op="=", value="510-C")]),
            TypedRead(source="work", op="sum", measure="cost"),
        ]
    )
    validate_typed_plan(
        comp_plan,
        "Compare total cost in 510-C vs total unit cost",
        evidence=evidence,
        last=Context(),
        tag=None,
    )


def test_rank_limit_requires_explicit_rank_and_matching_by_measure(evidence) -> None:
    q = "Show the top three jobs by cost"
    unranked = TypedTablePlan(reads=[TypedRead(source="work", op="list", limit=3, selection_mode="default")])
    with pytest.raises(InvalidRead, match="explicitly ranked"):
        validate_typed_plan(unranked, q, evidence=evidence, last=Context(), tag=None)

    wrong_measure = TypedTablePlan(
        reads=[TypedRead(source="work", op="list", limit=3, selection_mode="top", measure="hours")]
    )
    with pytest.raises(InvalidRead, match="does not match plan measure"):
        validate_typed_plan(wrong_measure, q, evidence=evidence, last=Context(), tag=None)

    ok_ranked = TypedTablePlan(
        reads=[TypedRead(source="work", op="list", limit=3, selection_mode="top", measure="cost")]
    )
    compiled = validate_typed_plan(ok_ranked, q, evidence=evidence, last=Context(), tag=None)
    assert compiled.reads[0]._explicit_rank is True
    assert compiled.reads[0].measure == "cost"

    q_bottom = "Show the bottom 3 jobs by hours"
    wrong_dir = TypedTablePlan(
        reads=[TypedRead(source="work", op="list", limit=3, selection_mode="top", measure="hours")]
    )
    with pytest.raises(InvalidRead, match="effective ascending order"):
        validate_typed_plan(wrong_dir, q_bottom, evidence=evidence, last=Context(), tag=None)

    # selection_mode='top' overwrites raw order='asc' at compile time, so it MUST be refused for 'bottom 3'
    overwritten_asc = TypedTablePlan(
        reads=[TypedRead(source="work", op="list", limit=3, selection_mode="top", order="asc", measure="hours")]
    )
    with pytest.raises(InvalidRead, match="effective ascending order"):
        validate_typed_plan(overwritten_asc, q_bottom, evidence=evidence, last=Context(), tag=None)

    # selection_mode='default' with rank_by and order='asc' stays ascending, so it MUST be refused for 'top three'
    wrong_top_asc = TypedTablePlan(
        reads=[TypedRead(source="work", op="list", limit=3, selection_mode="default", rank_by="cost", order="asc")]
    )
    with pytest.raises(InvalidRead, match="effective descending order"):
        validate_typed_plan(wrong_top_asc, q, evidence=evidence, last=Context(), tag=None)

    ok_bottom = TypedTablePlan(
        reads=[TypedRead(source="work", op="list", limit=3, selection_mode="bottom", measure="hours")]
    )
    validate_typed_plan(ok_bottom, q_bottom, evidence=evidence, last=Context(), tag=None)

    # Ungrounded zero-threshold filters (hours > 0 or slack_days < 0 without cue) MUST be refused
    with pytest.raises(InvalidRead, match="not grounded"):
        validate_typed_plan(
            TypedTablePlan(
                reads=[
                    TypedRead(
                        source="work",
                        op="count",
                        where=[Filter(field="area", op="=", value="510-C"), Filter(field="hours", op=">", value=0)],
                    )
                ]
            ),
            "How many jobs are in 510-C?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    with pytest.raises(InvalidRead, match="not grounded"):
        validate_typed_plan(
            TypedTablePlan(
                reads=[
                    TypedRead(
                        source="orders",
                        op="list",
                        where=[Filter(field="slack_days", op="<", value=0)],
                    )
                ]
            ),
            "List purchase orders",
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    # Grounded zero-threshold domain cues (late orders -> slack_days < 0, over-capacity trades -> gap > 0) pass
    validate_typed_plan(
        TypedTablePlan(
            reads=[TypedRead(source="orders", op="list", where=[Filter(field="slack_days", op="<", value=0)])]
        ),
        "Which purchase orders are late?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    validate_typed_plan(
        TypedTablePlan(
            reads=[TypedRead(source="trades", op="list", where=[Filter(field="gap", op=">", value=0)])]
        ),
        "Which trades are over capacity?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )

    # Zero/sign polarity and field scoping: bare zero != above/more-than/at-least zero; negated headroom/slip/positive rejected;
    # and a second ranked read at the same limit with opposite direction MUST be refused.
    for q_z, src_z, flt_z in (
        ("How many jobs have zero hours?", "work", Filter(field="hours", op="!=", value=0)),
        ("How many jobs have hours above zero?", "work", Filter(field="hours", op="=", value=0)),
        ("How many jobs have hours more than zero?", "work", Filter(field="hours", op="=", value=0)),
        ("How many jobs have hours at least zero?", "work", Filter(field="hours", op="=", value=0)),
        ("How many jobs have hours up to zero?", "work", Filter(field="hours", op="=", value=0)),
        ("How many jobs have hours no more than zero?", "work", Filter(field="hours", op=">", value=0)),
        ("How many jobs have hours no less than zero?", "work", Filter(field="hours", op="<", value=0)),
        ("How many jobs have hours zero or less?", "work", Filter(field="hours", op="=", value=0)),
        ("How many jobs have zero hours or less?", "work", Filter(field="hours", op="=", value=0)),
        ("How many jobs have hours zero or more?", "work", Filter(field="hours", op="=", value=0)),
        ("How many jobs have zero hours or more?", "work", Filter(field="hours", op="=", value=0)),
        ("How many jobs have hours zero or more?", "work", Filter(field="hours", op="<", value=0)),
        ("How many jobs have hours at or below zero?", "work", Filter(field="hours", op="=", value=0)),
        ("How many jobs have hours at or above zero?", "work", Filter(field="hours", op="=", value=0)),
        ("How many jobs have hours not at or below zero?", "work", Filter(field="hours", op="<=", value=0)),
        ("How many jobs have hours not zero or less?", "work", Filter(field="hours", op="<=", value=0)),
        ("How many jobs have hours not at or above zero?", "work", Filter(field="hours", op=">=", value=0)),
        ("How many jobs have hours that are not positive?", "work", Filter(field="hours", op=">", value=0)),
        ("Which trades have no headroom but positive gap?", "trades", Filter(field="headroom", op=">", value=0)),
        ("Which activities have not slipped with positive float?", "activities", Filter(field="slip", op=">", value=0)),
        ("Exclude activities with positive float", "activities", Filter(field="float_hours", op=">", value=0)),
        ("Do not show activities with positive float", "activities", Filter(field="float_hours", op=">", value=0)),
    ):
        with pytest.raises(InvalidRead, match="not grounded"):
            validate_typed_plan(
                TypedTablePlan(reads=[TypedRead(source=src_z, op="count", where=[flt_z])]),
                q_z,
                evidence=evidence,
                last=Context(),
                tag=None,
            )

    # Positive comparator-with-zero phrases ("more than zero", "at least zero", "up to zero", "no more than zero")
    # and "not slipped with positive float" pass
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op=">", value=0)])]),
        "How many jobs have hours more than zero?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op=">=", value=0)])]),
        "How many jobs have hours at least zero?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op="<=", value=0)])]),
        "How many jobs have hours up to zero?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op="<=", value=0)])]),
        "How many jobs have hours no more than zero?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    for q_z_ok, op_z_ok in (
        ("How many jobs have hours zero or less?", "<="),
        ("How many jobs have zero hours or less?", "<="),
        ("How many jobs have hours zero or more?", ">="),
        ("How many jobs have zero hours or more?", ">="),
        ("How many jobs have hours at or below zero?", "<="),
        ("How many jobs have hours at or above zero?", ">="),
    ):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="work", op="count", where=[Filter(field="hours", op=op_z_ok, value=0)])]),
            q_z_ok,
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="activities", op="list", where=[Filter(field="float_hours", op=">", value=0)])]),
        "Which activities have not slipped with positive float?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    # Dropping the unnegated positive-float filter on activities is refused (and critical!=no does NOT satisfy it)
    with pytest.raises(InvalidRead, match="positive-float"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="activities", op="list")]),
            "Which activities have not slipped with positive float?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    with pytest.raises(InvalidRead, match="positive-float"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="activities", op="list", where=[Filter(field="critical", op="!=", value="no")])]),
            "Which critical activities have positive float?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )

    # Second ranked read with opposite direction at the same limit is rejected (including "first 3")
    mixed_dir = TypedTablePlan(
        reads=[
            TypedRead(source="work", op="list", limit=3, selection_mode="bottom", measure="hours"),
            TypedRead(source="work", op="list", limit=3, selection_mode="top", measure="hours"),
        ]
    )
    with pytest.raises(InvalidRead, match="does not match any rank phrase"):
        validate_typed_plan(mixed_dir, q_bottom, evidence=evidence, last=Context(), tag=None)
    with pytest.raises(InvalidRead, match="does not match any rank phrase"):
        validate_typed_plan(mixed_dir, "Show the first 3 jobs by hours", evidence=evidence, last=Context(), tag=None)


def test_filter_coercion_link_normalization_and_duplicate_read_rejection(evidence) -> None:
    # Filter bool/list coercion and null rejection
    assert Filter(field="mandatory", op="=", value=True).value == "yes"
    assert Filter(field="mandatory", op="=", value=False).value == "no"
    assert Filter(field="area", op="in", value=["510-C", "510-D"]).value == "510-C,510-D"
    with pytest.raises(ValidationError):
        Filter(field="mandatory", op="=", value=None)

    # First-read link is normalized away and synonym links coerce cleanly
    p = TypedTablePlan(
        reads=[
            TypedRead(source="work", op="list", link="equipment"),
            TypedRead(source="activities", op="list", link="equipment_tag"),
        ]
    )
    assert p.reads[0].link == ""
    assert p.reads[1].link == "tag"

    # Duplicate identical reads are rejected
    dup = TypedTablePlan(
        reads=[
            TypedRead(source="work", op="count"),
            TypedRead(source="work", op="count"),
        ]
    )
    with pytest.raises(InvalidRead, match="Duplicate read"):
        validate_typed_plan(dup, "How many work requests are there?", evidence=evidence, last=Context(), tag=None)


def test_measure_unit_strip_preserves_asked_unit_and_in_disjunction_coverage(evidence) -> None:
    from twin.analyst_guards import HardGuardError

    # Asking total cost over 500 hours MUST still reject sum(hours) and accept sum(cost).
    with pytest.raises(InvalidRead, match="Cost question cannot aggregate hours"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="work", op="sum", measure="hours", where=[Filter(field="hours", op=">", value=500)])]),
            "What is the total cost over 500 hours?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="work", op="sum", measure="cost", where=[Filter(field="hours", op=">", value=500)])]),
        "What is the total cost over 500 hours?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    # Multi-threshold question with one leading unit word keeps that asked unit word.
    with pytest.raises(InvalidRead, match="Cost question cannot aggregate hours"):
        validate_typed_plan(
            TypedTablePlan(
                reads=[
                    TypedRead(
                        source="work",
                        op="sum",
                        measure="hours",
                        where=[Filter(field="hours", op=">", value=500), Filter(field="hours", op="<", value=1000)],
                    )
                ]
            ),
            "What is the total cost over 500 hours and under 1000 hours?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    # Asking total hours over $500 MUST still reject sum(cost) and accept sum(hours).
    with pytest.raises(InvalidRead, match="Hours question cannot aggregate cost"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="work", op="sum", measure="cost", where=[Filter(field="cost", op=">", value=500)])]),
            "What are the total hours over $500?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="work", op="sum", measure="hours", where=[Filter(field="cost", op=">", value=500)])]),
        "What are the total hours over $500?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )
    # When another unit word remains ("total hours ... with a cost over $100,000"), the filter's leading unit word is stripped.
    with pytest.raises(InvalidRead, match="Hours question cannot aggregate cost"):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="work", op="sum", measure="cost", where=[Filter(field="cost", op=">", value=100000)])]),
            "What are the total hours for jobs with a cost over $100,000?",
            evidence=evidence,
            last=Context(),
            tag=None,
        )
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="work", op="sum", measure="hours", where=[Filter(field="cost", op=">", value=100000)])]),
        "What are the total hours for jobs with a cost over $100,000?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )

    # Disjunctive 'or' on table plans: 1-branch IN, dropped 3rd branch, and cross-field OR must all fail closed.
    for q_bad, src_bad, flt_bad in (
        ("Which orders are Ordered or In Transit?", "orders", Filter(field="status", op="in", value="In Transit")),
        ("Which orders are At Risk, Ordered, or In Transit?", "orders", Filter(field="status", op="in", value="Ordered,In Transit")),
        ("Which jobs are mandatory or high risk?", "work", Filter(field="risk", op="in", value="High,Medium-High")),
    ):
        with pytest.raises(HardGuardError):
            validate_typed_plan(
                TypedTablePlan(reads=[TypedRead(source=src_bad, op="list", where=[flt_bad])]),
                q_bad,
                evidence=evidence,
                last=Context(),
                tag=None,
            )
    # Complete same-field multi-value IN covers all disjuncts and passes.
    validate_typed_plan(
        TypedTablePlan(reads=[TypedRead(source="orders", op="list", where=[Filter(field="status", op="in", value="At Risk,Ordered,In Transit")])]),
        "Which orders are At Risk, Ordered, or In Transit?",
        evidence=evidence,
        last=Context(),
        tag=None,
    )

    # Orders kitting=Kitted rejects "missing", "not staged", "not yet staged", "not staging", "aren't staged",
    # mixed positive/negated ("ready but aren't staged"), bare "kitting status", and ungrounded questions.
    for q_not_kit in (
        "Which orders are not staged?",
        "Which orders are not yet staged?",
        "Which orders are not staging?",
        "Which orders aren't staged?",
        "Which orders are ready but aren't staged?",
        "What is the kitting status?",
        "Which orders have missing items?",
        "Which POs are promised after the TAR start?",
    ):
        with pytest.raises(InvalidRead):
            validate_typed_plan(
                TypedTablePlan(reads=[TypedRead(source="orders", op="list", where=[Filter(field="kitting", op="=", value="Kitted")])]),
                q_not_kit,
                evidence=evidence,
                last=Context(),
                tag=None,
            )

    # "promised after/past the TAR start" and "due past the turnaround start" ground both late=yes and slack_days<0.
    for q_late in (
        "Which POs are promised after the TAR start?",
        "Which POs are promised past the TAR start?",
        "Which purchase orders are due past the turnaround start?",
    ):
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="orders", op="list", where=[Filter(field="late", op="=", value="yes")])]),
            q_late,
            evidence=evidence,
            last=Context(),
            tag=None,
        )
        validate_typed_plan(
            TypedTablePlan(reads=[TypedRead(source="orders", op="list", where=[Filter(field="slack_days", op="<", value=0)])]),
            q_late,
            evidence=evidence,
            last=Context(),
            tag=None,
        )

    # "Which POs are promised past the TAR start?" MUST reject non-orders table reads (history and activities, list and count).
    for bad_src in ("history", "activities"):
        for op_h in ("list", "count"):
            with pytest.raises(InvalidRead):
                validate_typed_plan(
                    TypedTablePlan(reads=[TypedRead(source=bad_src, op=op_h)]),
                    "Which POs are promised past the TAR start?",
                    evidence=evidence,
                    last=Context(),
                    tag=None,
                )
