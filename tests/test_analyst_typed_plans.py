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

    picked = threads.take_clarification(turn, scope, "c1")
    assert picked == opt_a
    # Unknown or mismatched scope returns None
    assert threads.take_clarification(turn, ("EX-DEMO", "other", "facilitator", True), "c2") is None


def test_model_envelope_enforces_zero_prose_discriminated_shape() -> None:
    env = ModelEnvelope(action="unsupported", route="none")
    assert env.action == "unsupported"
    with pytest.raises(ValidationError):
        ModelEnvelope(action="execute", route="table", plans=[], extra_prose="bad")  # type: ignore[call-arg]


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
