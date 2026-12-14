"""Tests for D25 typed scenario and schedule tool argument schemas (PR 6)."""
from __future__ import annotations

import copy
import sys
from pathlib import Path

from pydantic import ValidationError
import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = str(ROOT / "apps/twin/backend")
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

from twin.analyst_guards import HardGuardError  # noqa: E402
from twin.analyst_plan import Context, Plan, Read  # noqa: E402
from twin.analyst_query import InvalidRead, Result  # noqa: E402
from twin.analyst_sources import Evidence  # noqa: E402
from twin.analyst_tools import (  # noqa: E402
    TYPED_TOOLS,
    execute_typed_tool,
    tool_schema_prompt,
    validate_tool_call,
)
from twin.app import create_app  # noqa: E402
from twin.asset_context import build_equipment_adjacency  # noqa: E402
from twin.observable import EvidenceUnavailable  # noqa: E402
from twin.planning_evidence import PlanningQuestion  # noqa: E402


@pytest.fixture(scope="module")
def app_bundle():
    with pytest.MonkeyPatch.context() as env:
        for name in ("PPC_OBSERVABLE_API_URL", "PPC_ROLE", "DECISION_ENV_FILE", "DECISION_API_KEY", "DECIDER_API_KEY"):
            env.delenv(name, raising=False)
        env.setenv("DEMO_OPEN_ACCESS", "true")
        app = create_app(scenario_dir=ROOT / "data/scenario", auth_mode="local")
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        st = app.state
        return st, st.store.list_equipment(), build_equipment_adjacency(st.scenario_dir)


def _ev(bundle, question: str, *, as_of_month: str = "T-0") -> Evidence:
    st, equipment, adjacency = bundle
    q = PlanningQuestion(
        panel="pack",
        tag="E-5101B",
        request_id="WR-5A-0147",
        as_of_month=as_of_month,
        shift=25,
        question=question,
    )
    return Evidence(st, q, equipment, adjacency)


def test_tool_schema_prompt_lists_typed_tools_without_row_data() -> None:
    prompt = tool_schema_prompt()
    for name in ("delay", "staffing", "supplier", "reprice", "omissions", "compare", "path", "roster", "timing", "lessons"):
        assert name in TYPED_TOOLS
        assert name in prompt
    for forbidden in ("WR-5A-", "ACT-5A-", "PO-REF-A-", "E-5101B", "ACT-2025-"):
        assert forbidden not in prompt
    assert "basis" not in prompt.split("supplier:")[1].split("\n")[0]


def test_delay_tool_runs_from_typed_args_and_enforces_d23_case_insensitively(app_bundle) -> None:
    q = "Push the start of ACT-5A-100 back by two full shifts and show what moves."
    ev = _ev(app_bundle, q)
    call = validate_tool_call(
        "delay",
        {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"},
        question=q,
        evidence=ev,
        last=Context(),
    )
    out = Result()
    reading = execute_typed_tool(ev, out, call, last=Context())
    assert "ACT-5A-100" in reading and "24 h" in reading
    combined = " ".join(f["text"] for f in out.brief.facts)
    assert "58" in combined and "$1,979,059.40" in combined

    # D23: ambiguous late / finish / return-to-service phrasing MUST be refused even with uppercase IDs/words
    for bad_q in (
        "What if ACT-5A-100 is 2 shifts late?",
        "What if ACT-5A-100 Finishes 2 shifts late?",
        "What if ACT-5A-100 is 2 shifts late to return to service?",
    ):
        with pytest.raises(InvalidRead, match="start delay"):
            validate_tool_call(
                "delay",
                {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"},
                question=bad_q,
                evidence=_ev(app_bundle, bad_q),
                last=Context(),
            )

    # Unknown activity ID MUST be refused
    q_unk = "Delay ACT-5A-999 start by 1 shift"
    with pytest.raises(InvalidRead, match="Unknown activity"):
        validate_tool_call(
            "delay",
            {"activity": "ACT-5A-999", "amount": 1, "unit": "shift"},
            question=q_unk,
            evidence=_ev(app_bundle, q_unk),
            last=Context(),
        )


def test_delay_refuses_missing_shift_hours_and_unavailable_schedule_month(app_bundle) -> None:
    # Schedule-unavailable month (T-6) MUST raise EvidenceUnavailable
    q_t6 = "Push the start of ACT-5A-100 back by 1 shift"
    with pytest.raises(EvidenceUnavailable, match="schedule"):
        validate_tool_call(
            "delay",
            {"activity": "ACT-5A-100", "amount": 1, "unit": "shift"},
            question=q_t6,
            evidence=_ev(app_bundle, q_t6, as_of_month="T-6"),
            last=Context(),
        )

    # Missing shift_hours must NOT silently default to 12
    ev = _ev(app_bundle, q_t6)
    sched_copy = copy.deepcopy(ev.schedule)
    sched_copy["shift_hours"] = None
    ev.__dict__["schedule"] = sched_copy
    with pytest.raises(EvidenceUnavailable, match="shift length"):
        validate_tool_call(
            "delay",
            {"activity": "ACT-5A-100", "amount": 1, "unit": "shift"},
            question=q_t6,
            evidence=ev,
            last=Context(),
        )


def test_reprice_omissions_and_compare_direct_execution_and_boundaries(app_bundle) -> None:
    # Valid optional omission runs cleanly without English re-parsing
    q_rep = "Leave WR-5A-0012 out of the executable scope and show the cost impact."
    ev_rep = _ev(app_bundle, q_rep)
    call = validate_tool_call("reprice", {"remove_ids": ["WR-5A-0012"]}, question=q_rep, evidence=ev_rep, last=Context())
    out = Result()
    reading = execute_typed_tool(ev_rep, out, call, last=Context())
    assert "WR-5A-0012" in reading and out.tables

    # Duplicate remove_ids MUST be rejected
    with pytest.raises(ValidationError, match="Duplicate"):
        validate_tool_call(
            "reprice",
            {"remove_ids": ["WR-5A-0012", "WR-5A-0012"]},
            question=q_rep,
            evidence=ev_rep,
            last=Context(),
        )

    # Removing mandatory WR-5A-0007 is refused by mandatory-scope protection
    q_mand = "Drop WR-5A-0007 from scope"
    ev_mand = _ev(app_bundle, q_mand)
    mand_call = validate_tool_call("reprice", {"remove_ids": ["WR-5A-0007"]}, question=q_mand, evidence=ev_mand, last=Context())
    with pytest.raises(EvidenceUnavailable, match="mandatory"):
        execute_typed_tool(ev_mand, Result(), mand_call, last=Context())

    # Foreign currency (GBP) is refused by domain guard
    q_gbp = "Reprice the turnaround to a GBP 2 million cap."
    with pytest.raises(HardGuardError):
        validate_tool_call("reprice", {"budget_usd": 2000000}, question=q_gbp, evidence=_ev(app_bundle, q_gbp), last=Context())

    # Cannot combine budget_usd and remove_ids in one reprice call
    with pytest.raises(ValidationError):
        validate_tool_call(
            "reprice",
            {"budget_usd": 2500000, "remove_ids": ["WR-5A-0012"]},
            question="Reprice to $2.5M and remove WR-5A-0012",
            evidence=_ev(app_bundle, "Reprice to $2.5M and remove WR-5A-0012"),
            last=Context(),
        )

    # Compare with explicit option runs directly even with generic phrasing
    q_cmp = "Summarize the hold option."
    ev_cmp = _ev(app_bundle, q_cmp)
    cmp_call = validate_tool_call("compare", {"option": "hold"}, question=q_cmp, evidence=ev_cmp, last=Context())
    cmp_out = Result()
    cmp_reading = execute_typed_tool(ev_cmp, cmp_out, cmp_call, last=Context())
    assert "Leave space open" in cmp_reading and cmp_out.tables

    # Omissions with a named option runs directly; inventing an unmentioned option is rejected.
    q_om = "What discretionary jobs get dropped under the protect option?"
    ev_om = _ev(app_bundle, q_om)
    om_call = validate_tool_call("omissions", {"option": "protect"}, question=q_om, evidence=ev_om, last=Context())
    om_out = Result()
    execute_typed_tool(ev_om, om_out, om_call, last=Context())
    assert om_out.brief.facts and "removes" in " ".join(f["text"] for f in om_out.brief.facts)

    q_om_unqualified = "What discretionary jobs get dropped?"
    ev_om_u = _ev(app_bundle, q_om_unqualified)
    with pytest.raises(InvalidRead):
        validate_tool_call("omissions", {"option": "protect"}, question=q_om_unqualified, evidence=ev_om_u, last=Context())
    om_default = validate_tool_call("omissions", {}, question=q_om_unqualified, evidence=ev_om_u, last=Context())
    assert om_default.args.option is None


def test_supplier_validates_issued_order_rejects_basis_and_handles_unknown_slack(app_bundle) -> None:
    # Removed unsupported basis field must be rejected by strict extra="forbid"
    q_basis = "Delay PO-REF-A-2027-0122 by 2 weeks from need"
    with pytest.raises(ValidationError):
        validate_tool_call(
            "supplier",
            {"order_id": "PO-REF-A-2027-0122", "amount": 2, "unit": "week", "basis": "need"},
            question=q_basis,
            evidence=_ev(app_bundle, q_basis),
            last=Context(),
        )

    # Unknown PO ID fails validation
    q_unk = "Delay PO-REF-A-2027-9999 by 3 weeks"
    with pytest.raises((ValidationError, InvalidRead)):
        validate_tool_call(
            "supplier",
            {"order_id": "PO-REF-A-2027-9999", "amount": 3, "unit": "week"},
            question=q_unk,
            evidence=_ev(app_bundle, q_unk),
            last=Context(),
        )

    # Unknown equipment tag fails validation
    q_bad_tag = "Delay orders for X-9999 by 2 weeks"
    with pytest.raises(InvalidRead, match="Unknown equipment tag"):
        validate_tool_call(
            "supplier",
            {"tag": "X-9999", "amount": 2, "unit": "week"},
            question=q_bad_tag,
            evidence=_ev(app_bundle, q_bad_tag),
            last=Context(),
        )

    # Valid issued order runs and computes shifted promise / slack
    q_ok = "Assume PO-REF-A-2027-0122 arrives 2 weeks later."
    ev_ok = _ev(app_bundle, q_ok)
    call = validate_tool_call(
        "supplier",
        {"order_id": "PO-REF-A-2027-0122", "amount": 2, "unit": "week"},
        question=q_ok,
        evidence=ev_ok,
        last=Context(),
    )
    out = Result()
    reading = execute_typed_tool(ev_ok, out, call, last=Context())
    assert "PO-REF-A-2027-0122" in reading
    assert out.brief.facts and "PO-REF-A-2027-0122" in " ".join(f["text"] for f in out.brief.facts)

    # Unknown slack_days (None) MUST report Unknown feasibility, never "Ahead of outage start"
    ev_noslack = _ev(app_bundle, q_ok)
    orders_ds = copy.deepcopy(ev_noslack.dataset("orders"))
    for r in orders_ds.rows:
        if r["id"] == "PO-REF-A-2027-0122":
            r["slack_days"] = None
    orig_dataset = ev_noslack.dataset
    ev_noslack.dataset = lambda name: orders_ds if name == "orders" else orig_dataset(name)  # type: ignore[method-assign]
    out_ns = Result()
    execute_typed_tool(ev_noslack, out_ns, call, last=Context())
    ns_text = " ".join(f["text"] for f in out_ns.brief.facts)
    assert "Unknown" in ns_text and "Ahead of outage start" not in ns_text


def test_path_and_lessons_use_typed_args_without_english_reparsing(app_bundle) -> None:
    # Path with activity + direction="predecessors" even when question text has NO activity ID!
    # ACT-5A-090 is "R-5101 Guard Reactor Catalyst Unload & Screen".
    q_pred = "Show predecessors of the catalyst unload task."
    ev_pred = _ev(app_bundle, q_pred)
    p_call = validate_tool_call(
        "path",
        {"activity": "ACT-5A-090", "direction": "predecessors"},
        question=q_pred,
        evidence=ev_pred,
        last=Context(),
    )
    p_out = Result()
    p_reading = execute_typed_tool(ev_pred, p_out, p_call, last=Context())
    assert p_reading == "Predecessors lookup for ACT-5A-090."
    assert p_out.tables and p_out.tables[0]["title"] == "Predecessors"
    assert all(row[1] == "ACT-5A-090" for row in p_out.tables[0]["rows"])

    # Path with mismatched activity + tag MUST be refused
    q_mismatch = "Show links for ACT-5A-100 on H-5101"
    with pytest.raises(InvalidRead, match="not linked"):
        validate_tool_call(
            "path",
            {"activity": "ACT-5A-100", "tag": "H-5101"},
            question=q_mismatch,
            evidence=_ev(app_bundle, q_mismatch),
            last=Context(),
        )

    # Full critical path
    q_cp = "Show the current critical path and the activities with zero float on it."
    ev_cp = _ev(app_bundle, q_cp)
    cp_call = validate_tool_call("path", {}, question=q_cp, evidence=ev_cp, last=Context())
    cp_out = Result()
    execute_typed_tool(ev_cp, cp_out, cp_call, last=Context())
    assert cp_out.tables and "ACT-5A-010" in str(cp_out.tables)

    # Lessons with grounded actual_id (explicit ID in question or prior Context) executes directly
    q_les = "What happened on 2025 historical opening ACT-2025-01?"
    ev_les = _ev(app_bundle, q_les)
    l_call = validate_tool_call("lessons", {"actual_id": "ACT-2025-01"}, question=q_les, evidence=ev_les, last=Context())
    l_out = Result()
    l_reading = execute_typed_tool(ev_les, l_out, l_call, last=Context())
    assert "ACT-2025-01" in l_reading
    assert l_out.assumptions.get("actual_id") == "ACT-2025-01"
    assert l_out.brief.facts

    # Prior turn Context carrying actual_id also grounds follow-up lessons lookup
    q_les_follow = "What happened on that 2025 historical opening?"
    l_follow_call = validate_tool_call(
        "lessons",
        {"actual_id": "ACT-2025-01"},
        question=q_les_follow,
        evidence=_ev(app_bundle, q_les_follow),
        last=Context(assumptions={"actual_id": "ACT-2025-01"}),
    )
    assert l_follow_call.args.actual_id == "ACT-2025-01"

    # Unknown actual_id MUST be refused
    q_les_bad = "What happened on 2025 historical opening ACT-2025-99?"
    with pytest.raises(InvalidRead, match="Unknown historical actual"):
        validate_tool_call("lessons", {"actual_id": "ACT-2025-99"}, question=q_les_bad, evidence=_ev(app_bundle, q_les_bad), last=Context())


def test_trade_vocabulary_separation_roster_timing_and_question_mismatch(app_bundle) -> None:
    # Event-only trade "inspector_nde" MUST be rejected for schedule timing & roster
    q_insp = "Show inspector activities in the schedule."
    ev_insp = _ev(app_bundle, q_insp)
    with pytest.raises(ValidationError):
        validate_tool_call("timing", {"trade": "inspector_nde"}, question=q_insp, evidence=ev_insp, last=Context())
    with pytest.raises(ValidationError):
        validate_tool_call("roster", {"trade": "inspector_nde"}, question=q_insp, evidence=ev_insp, last=Context())

    # Valid schedule trade "inspector" returns the 4 inspector activities
    t_insp = validate_tool_call("timing", {"trade": "inspector"}, question=q_insp, evidence=ev_insp, last=Context())
    out_insp = Result()
    execute_typed_tool(ev_insp, out_insp, t_insp, last=Context())
    assert len(out_insp.tables[0]["rows"]) == 4

    # Absent schedule trade ("electrician") triggers HardGuardError via tool source="coverage"
    q_elec = "Which electrician crews work on shift 26?"
    with pytest.raises(HardGuardError):
        validate_tool_call("roster", {"shift": 26}, question=q_elec, evidence=_ev(app_bundle, q_elec), last=Context())

    # Roster with contradictory shift (26 = night) and rotation ("day") MUST raise EvidenceUnavailable
    q_rot = "Show day rotation on shift 26"
    with pytest.raises(EvidenceUnavailable, match="night shift"):
        validate_tool_call("roster", {"shift": 26, "rotation": "day"}, question=q_rot, evidence=_ev(app_bundle, q_rot), last=Context())

    # Timing invalid shift windows MUST be rejected
    q_win = "Activities in shifts"
    with pytest.raises(ValidationError, match="shift_end"):
        validate_tool_call("timing", {"shift_start": 10, "shift_end": 5}, question=q_win, evidence=_ev(app_bundle, q_win), last=Context())
    with pytest.raises(ValidationError, match="shift_start"):
        validate_tool_call("timing", {"shift_end": 10}, question=q_win, evidence=_ev(app_bundle, q_win), last=Context())

    # Exact timing assertion for ACT-5A-170
    q_170 = "When is ACT-5A-170 scheduled, and how much float does it have?"
    ev_170 = _ev(app_bundle, q_170)
    t_call = validate_tool_call("timing", {"activity": "ACT-5A-170"}, question=q_170, evidence=ev_170, last=Context())
    t_out = Result()
    execute_typed_tool(ev_170, t_out, t_call, last=Context())
    text_t = " ".join(f["text"] for f in t_out.brief.facts)
    assert "ACT-5A-170" in text_t and "starts on shift 9, finishes on shift 21, float 12 h" in text_t

    # Question mismatch between ValidatedToolCall and Evidence MUST be rejected
    ev_other = _ev(app_bundle, "A completely different question")
    with pytest.raises(InvalidRead, match="does not match"):
        execute_typed_tool(ev_other, Result(), t_call, last=Context())


def test_staffing_roster_unknown_tool_and_extra_args(app_bundle) -> None:
    q_s = "Add one scaffolder crew of 6 people for 5 shifts"
    ev_s = _ev(app_bundle, q_s)
    s_call = validate_tool_call(
        "staffing",
        {"trade": "scaffolder", "direction": "add", "crews": 1, "crew_size": 6, "shifts": 5},
        question=q_s,
        evidence=ev_s,
        last=Context(),
    )
    s_out = Result()
    execute_typed_tool(ev_s, s_out, s_call, last=Context())
    assert s_out.tables and "scaffolder" in " ".join(f["text"] for f in s_out.brief.facts).lower()

    # Staffing event-capacity trial with schedule-only trade "operator" MUST be rejected
    q_op = "Add one operator crew of 4 people for 5 shifts"
    with pytest.raises(InvalidRead, match="event capacity"):
        validate_tool_call(
            "staffing",
            {"trade": "operator", "direction": "add", "crews": 1, "crew_size": 4, "shifts": 5},
            question=q_op,
            evidence=_ev(app_bundle, q_op),
            last=Context(),
        )

    # Roster for shift 26
    q_r = "Give me the shift 26 roster by crew, trade, and activity."
    ev_r = _ev(app_bundle, q_r)
    r_call = validate_tool_call("roster", {"shift": 26}, question=q_r, evidence=ev_r, last=Context())
    r_out = Result()
    execute_typed_tool(ev_r, r_out, r_call, last=Context())
    assert r_out.tables and "96" in " ".join(f["text"] for f in r_out.brief.facts)

    # Unknown tool & extra args rejected
    q_bad = "Delete everything"
    with pytest.raises(InvalidRead, match="Unknown tool"):
        validate_tool_call("delete_all", {}, question=q_bad, evidence=_ev(app_bundle, q_bad), last=Context())
    q_d = "Delay ACT-5A-100 start by 1 shift"
    with pytest.raises(ValidationError):
        validate_tool_call(
            "delay",
            {"activity": "ACT-5A-100", "amount": 1, "unit": "shift", "extra_prose": "nope"},
            question=q_d,
            evidence=_ev(app_bundle, q_d),
            last=Context(),
        )


def test_tool_grounding_rejects_wrong_amount_dropped_activity_and_multi_change(app_bundle) -> None:
    # Wrong amount ("two shifts" vs amount=3) MUST be refused
    q_wrong_amt = "Push the start of ACT-5A-100 back by two shifts"
    with pytest.raises(InvalidRead, match="not grounded"):
        validate_tool_call(
            "delay",
            {"activity": "ACT-5A-100", "amount": 3, "unit": "shift"},
            question=q_wrong_amt,
            evidence=_ev(app_bundle, q_wrong_amt),
            last=Context(),
        )

    # Dropping named ACT-5A-170 into a whole-outage delay MUST be refused with the named-ID mismatch
    # even when the question also contains "it" and a prior turn has a different activity.
    q_drop_act = "What if ACT-5A-170 starts 1 shift late?"
    with pytest.raises(InvalidRead, match="ACT-5A-170"):
        validate_tool_call(
            "delay",
            {"amount": 1, "unit": "shift"},
            question=q_drop_act,
            evidence=_ev(app_bundle, q_drop_act),
            last=Context(),
        )
    q_drop_act_it = "What if ACT-5A-170 slips 2 shifts? Does it move handback?"
    prior_act_ctx = Context(
        plan=Plan(reads=[Read(source="timing", op="list")]),
        assumptions={"activity": "ACT-5A-100"},
    )
    assert prior_act_ctx.activity() == "ACT-5A-100"
    with pytest.raises(InvalidRead, match="ACT-5A-170"):
        validate_tool_call(
            "delay",
            {"amount": 2, "unit": "shift"},
            question=q_drop_act_it,
            evidence=_ev(app_bundle, q_drop_act_it),
            last=prior_act_ctx,
        )

    # Mid-sentence consequence phrases and outage-modified activity names
    # must fail closed on _WHOLE_OUTAGE_DELAY_RE instead of running a whole-outage delay.
    for named_act_q in (
        "What if the catalyst work slips 2 shifts, delaying the schedule?",
        "What if the exchanger cleaning slips 2 shifts? Does that delay the schedule?",
        "What if the catalyst work slips 2 shifts, delaying the outage?",
        "What if the exchanger cleaning slips 2 shifts? Does that delay the turnaround?",
        "Can we delay the turnaround catalyst reload by 2 shifts?",
        "Delay the shutdown steam-out 2 shifts",
        "What if we push back the TAR scaffold erection 2 shifts?",
        "Delay the turnaround 30-PSV bench recertification by 2 shifts",
        "Delay the TAR 510-B crane lift 2 shifts",
        "Delay the turnaround back-flush 2 shifts",
        "Delay the TAR late-shift scaffold crew 2 shifts",
        "Delay the turnaround back flush 2 shifts",
        "Delay the TAR late shift scaffold crew 2 shifts",
    ):
        with pytest.raises(InvalidRead, match="Whole-outage"):
            validate_tool_call(
                "delay",
                {"amount": 2, "unit": "shift"},
                question=named_act_q,
                evidence=_ev(app_bundle, named_act_q),
                last=Context(),
            )

    # Whole-outage imperative delay with explicit duration stays accepted with activity=None.
    whole_ok_q = "Delay the turnaround 2 shifts later."
    whole_ok = validate_tool_call(
        "delay",
        {"amount": 2, "unit": "shift"},
        question=whole_ok_q,
        evidence=_ev(app_bundle, whole_ok_q),
        last=Context(),
    )
    assert whole_ok.args.activity is None

    # Prior-activity verb "shift that" resolves to prior_act_ctx (subject and start-of-question anchors),
    # while noun "1 shift that ..." does NOT bind it.
    for shift_that_q in (
        "What if we shift that start 2 shifts late?",
        "Shift that start 2 shifts later",
    ):
        bound_shift = validate_tool_call(
            "delay",
            {"amount": 2, "unit": "shift"},
            question=shift_that_q,
            evidence=_ev(app_bundle, shift_that_q),
            last=prior_act_ctx,
        )
        assert bound_shift.args.activity == "ACT-5A-100"
    for noun_shift_q in (
        "What if the catalyst dump slips 1 shift that night?",
        "What if the catalyst dump slips 1 shift that afternoon?",
        "What if the catalyst dump slips 1 shift that weekend?",
        "What if the catalyst dump slips 1 shift that we planned?",
    ):
        with pytest.raises(InvalidRead, match="Whole-outage"):
            validate_tool_call(
                "delay",
                {"amount": 1, "unit": "shift"},
                question=noun_shift_q,
                evidence=_ev(app_bundle, noun_shift_q),
                last=prior_act_ctx,
            )

    # Whole-outage delay without outage wording MUST be refused
    q_no_outage = "Delay start by 2 shifts"
    with pytest.raises(InvalidRead, match="Whole-outage"):
        validate_tool_call(
            "delay",
            {"amount": 2, "unit": "shift"},
            question=q_no_outage,
            evidence=_ev(app_bundle, q_no_outage),
            last=Context(),
        )

    # Multi-change delay ("ACT-5A-100 by 2 shifts and ACT-5A-110 by 1 shift") MUST be refused
    q_multi = "Delay ACT-5A-100 by 2 shifts and ACT-5A-110 by 1 shift"
    with pytest.raises(InvalidRead, match="one scheduled activity"):
        validate_tool_call(
            "delay",
            {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"},
            question=q_multi,
            evidence=_ev(app_bundle, q_multi),
            last=Context(),
        )

    # Hedged, bounded, negated, range, percentage, and earlier/recovery premises MUST be refused
    with pytest.raises(HardGuardError):
        validate_tool_call(
            "delay",
            {"activity": "ACT-5A-100", "amount": 3, "unit": "shift"},
            question="What if ACT-5A-100 starts 2 or 3 shifts late?",
            evidence=_ev(app_bundle, "What if ACT-5A-100 starts 2 or 3 shifts late?"),
            last=Context(),
        )
    for hedged_q in (
        "What if ACT-5A-100 starts at least 2 shifts late?",
        "What if ACT-5A-100 does not start 2 shifts late?",
        "What if ACT-5A-100 doesn't start 2 shifts late?",
        "What if ACT-5A-100 doesn\u2019t start 2 shifts late?",
        "What if ACT-5A-100 starts up to 2 shifts late?",
        "What if ACT-5A-100 starts between 2 and 3 shifts late?",
        "What if ACT-5A-100 starts 2 to 3 shifts late?",
        "What if ACT-5A-100 starts 2-3 shifts late?",
        "What if ACT-5A-100 starts over 2 shifts late?",
        "What if ACT-5A-100 starts nearly 2 shifts late?",
        "What if ACT-5A-100 is delayed by -2 shifts?",
        "What if ACT-5A-100 is delayed by \u22122 shifts?",
        "What if ACT-5A-100 is delayed by negative 2 shifts?",
        "What if ACT-5A-100 starts a couple of hours late?",
        "What if ACT-5A-100 starts a few days late?",
        "What if ACT-5A-100 starts some shifts late?",
        "What if ACT-5A-100 starts many hours late?",
    ):
        amt = 3 if "3" in hedged_q else 2
        with pytest.raises(InvalidRead, match="exact positive trial assumption"):
            validate_tool_call(
                "delay",
                {"activity": "ACT-5A-100", "amount": amt, "unit": "shift"},
                question=hedged_q,
                evidence=_ev(app_bundle, hedged_q),
                last=Context(),
            )
    with pytest.raises(InvalidRead, match="exact positive trial assumption"):
        validate_tool_call(
            "staffing",
            {"trade": "scaffolder", "direction": "lose", "crews": 2, "rotation": "day"},
            question="What if we lose multiple scaffolder crews on the day rotation?",
            evidence=_ev(app_bundle, "What if we lose multiple scaffolder crews on the day rotation?"),
            last=Context(),
        )
    # Indefinite article quantities ("an hour", "a day", "a day/night shift", "another hour", "a further/whole/single ...")
    for indef_q in (
        "What if ACT-5A-100 starts 2 shifts and an hour late?",
        "What if ACT-5A-100 starts 2 shifts and a day late?",
        "What if ACT-5A-100 starts 2 shifts and a day shift late?",
        "What if ACT-5A-100 starts 2 shifts and a night shift late?",
        "What if ACT-5A-100 starts 2 shifts and another hour late?",
        "What if ACT-5A-100 starts 2 shifts and a single shift late?",
    ):
        with pytest.raises(InvalidRead, match="was dropped from delay"):
            validate_tool_call(
                "delay",
                {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"},
                question=indef_q,
                evidence=_ev(app_bundle, indef_q),
                last=Context(),
            )
    for indef_sup_q in (
        "What if PO-REF-A-2027-0122 arrives 2 weeks and an additional day late?",
        "What if PO-REF-A-2027-0122 arrives 2 weeks and a further day late?",
        "What if PO-REF-A-2027-0122 arrives 2 weeks and a whole day late?",
    ):
        with pytest.raises(InvalidRead, match="was dropped from supplier"):
            validate_tool_call(
                "supplier",
                {"order_id": "PO-REF-A-2027-0122", "amount": 2, "unit": "week"},
                question=indef_sup_q,
                evidence=_ev(app_bundle, indef_sup_q),
                last=Context(),
            )
    # Positive single-shift indefinite article ("a day shift late") validates cleanly as 1 shift
    q_one_ds = "What if ACT-5A-100 starts a day shift late?"
    validate_tool_call(
        "delay",
        {"activity": "ACT-5A-100", "amount": 1, "unit": "shift"},
        question=q_one_ds,
        evidence=_ev(app_bundle, q_one_ds),
        last=Context(),
    )
    # Spelled numbers > 12, "hundred", and "dozen" MUST be refused on numeric trials
    for spelled_q, tool_n, s_args in (
        ("What if ACT-5A-100 starts 2 shifts and twenty hours late?", "delay", {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"}),
        ("What if ACT-5A-100 starts two hundred hours late?", "delay", {"activity": "ACT-5A-100", "amount": 2, "unit": "hour"}),
        ("What if PO-REF-A-2027-0122 arrives 2 weeks and thirteen days late?", "supplier", {"order_id": "PO-REF-A-2027-0122", "amount": 2, "unit": "week"}),
    ):
        with pytest.raises(InvalidRead, match="numeric digits"):
            validate_tool_call(tool_n, s_args, question=spelled_q, evidence=_ev(app_bundle, spelled_q), last=Context())
    with pytest.raises(HardGuardError):
        validate_tool_call(
            "reprice",
            {"budget_usd": 2500000},
            question="Reprice scope to 90 percent of $2.5M",
            evidence=_ev(app_bundle, "Reprice scope to 90 percent of $2.5M"),
            last=Context(),
        )
    with pytest.raises(InvalidRead, match="exact positive trial assumption"):
        validate_tool_call(
            "reprice",
            {"budget_usd": 2500000},
            question="Reprice scope at nearly $2.5M with 10 percent contingency",
            evidence=_ev(app_bundle, "Reprice scope at nearly $2.5M with 10 percent contingency"),
            last=Context(),
        )
    # Earlier / early / prior / beforehand / quicker / move up / bring in / push forward / cut delay MUST be refused
    for earlier_q in (
        "What if ACT-5A-100 starts 2 shifts earlier?",
        "What if ACT-5A-100 starts 2 shifts early?",
        "What if ACT-5A-100 starts 2 shifts prior to plan?",
        "What if ACT-5A-100 is pulled forward by 2 shifts?",
        "What if the delayed ACT-5A-100 start is pushed forward 2 shifts?",
        "What if we cut the start delay on ACT-5A-100 by 2 shifts?",
        "What if the ACT-5A-100 start delay shrinks by 2 shifts?",
        "What if the ACT-5A-100 start delay decreases by 2 shifts?",
        "What if the ACT-5A-100 start delay drops by 2 shifts?",
        "What if the ACT-5A-100 start delay is trimmed by 2 shifts?",
        "What if the ACT-5A-100 start delay is lowered by 2 shifts?",
        "What if we recoup 2 shifts of start delay on ACT-5A-100?",
        "What if we regain 2 shifts of start delay on ACT-5A-100?",
        "What if we reclaim 2 shifts of start delay on ACT-5A-100?",
        "What if we win back 2 shifts of start delay on ACT-5A-100?",
        "What if we compress the ACT-5A-100 start delay by 2 shifts?",
        "What if we crash the ACT-5A-100 start delay by 2 shifts?",
        "What if we make up 2 shifts on ACT-5A-100?",
        "What if ACT-5A-100 is moved up by 2 shifts?",
        "What if ACT-5A-100 is brought in by 2 shifts?",
        "What if ACT-5A-100 starts 2 shifts quicker?",
        "What if ACT-5A-100 starts 2 shifts late instead of on time?",
    ):
        with pytest.raises(InvalidRead, match="later starts or arrivals only"):
            validate_tool_call(
                "delay",
                {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"},
                question=earlier_q,
                evidence=_ev(app_bundle, earlier_q),
                last=Context(),
            )
    for bad_sup_q in (
        "What if PO-REF-A-2027-0122 arrives 2 weeks early?",
        "What if PO-REF-A-2027-0122 arrives 2 weeks beforehand?",
    ):
        with pytest.raises(InvalidRead, match="later starts or arrivals only"):
            validate_tool_call(
                "supplier",
                {"order_id": "PO-REF-A-2027-0122", "amount": 2, "unit": "week"},
                question=bad_sup_q,
                evidence=_ev(app_bundle, bad_sup_q),
                last=Context(),
            )
    # Absolute shift position ("starts on shift 12") MUST fail grounding via shift_index
    q_pos = "What if ACT-5A-100 starts late on shift 12?"
    with pytest.raises(InvalidRead, match="not grounded"):
        validate_tool_call(
            "delay",
            {"activity": "ACT-5A-100", "amount": 12, "unit": "shift"},
            question=q_pos,
            evidence=_ev(app_bundle, q_pos),
            last=Context(),
        )
    # Compound unit ("2 day shifts" and hyphenated "2 day-shifts") MUST bind to shift, NEVER day
    for q_day_shift in ("Push ACT-5A-100 start back 2 day shifts", "Push ACT-5A-100 start back 2 day-shifts"):
        with pytest.raises(InvalidRead, match="not grounded"):
            validate_tool_call(
                "delay",
                {"activity": "ACT-5A-100", "amount": 2, "unit": "day"},
                question=q_day_shift,
                evidence=_ev(app_bundle, q_day_shift),
                last=Context(),
            )
    # D23 finish/completion/handback/overrun/duration phrasing MUST fail specifically on the start-delay rule
    for finish_q, f_args in (
        ("Delay the turnaround completion by 2 shifts", {"amount": 2, "unit": "shift"}),
        ("Push the shutdown finish back 2 shifts", {"amount": 2, "unit": "shift"}),
        ("Push the turnaround handback back 2 shifts", {"amount": 2, "unit": "shift"}),
        ("What if ACT-5A-100 runs 2 shifts late?", {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"}),
        ("What if ACT-5A-100 runs long and slips 2 shifts?", {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"}),
        ("What if ACT-5A-100 ran long and its start slipped 2 shifts?", {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"}),
        ("What if ACT-5A-100 is running long and slips 2 shifts?", {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"}),
        ("What if ACT-5A-100 goes long and slips 2 shifts?", {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"}),
        ("What if ACT-5A-100 is going long and slips 2 shifts?", {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"}),
        ("What if ACT-5A-100 went long and slips 2 shifts?", {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"}),
        ("What if ACT-5A-100 slips 2 shifts at handover?", {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"}),
        ("What if ACT-5A-100 slips 2 shifts at hand-over?", {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"}),
        ("What if ACT-5A-100 slips 2 shifts at handoff?", {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"}),
        ("What if ACT-5A-100 slips 2 shifts at turnover?", {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"}),
        ("What if ACT-5A-100 takes 2 extra shifts later?", {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"}),
        ("What if ACT-5A-100 needs 2 more shifts later?", {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"}),
    ):
        with pytest.raises(InvalidRead, match="start delay"):
            validate_tool_call("delay", f_args, question=finish_q, evidence=_ev(app_bundle, finish_q), last=Context())
    # Lookup negation/relation guards and leftover bare/ordinal digits on roster and timing
    for bad_lookup_q, tool_n, l_args, msg in (
        ("Which crews are not on shift 26?", "roster", {"shift": 26}, "negations or before/after"),
        ("Which crews work other than shift 26?", "roster", {"shift": 26}, "negations or before/after"),
        ("Which crews work shift 26 and 27?", "roster", {"shift": 26}, "Unsupported shift relation after"),
        ("Which crews work shift 26 and the 27th?", "roster", {"shift": 26}, "Unsupported shift relation after"),
        ("Give me the shift 26 roster for the 27th?", "roster", {"shift": 26}, "Unbound number"),
        ("Which crews work shift 26 and twenty-seven?", "roster", {"shift": 26}, "numeric shift digits"),
        ("Which crews work shift 26 and the twenty-seventh?", "roster", {"shift": 26}, "numeric shift digits"),
        ("Which crews work shift 26 and the next shift?", "roster", {"shift": 26}, "negations or before/after"),
        ("Which crews work shift 26 and the following shift?", "roster", {"shift": 26}, "negations or before/after"),
        ("Which activities run after shift 10?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("Which activities run shift 10 and afterwards?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("Which activities run from shift 10 forward?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("Which activities run from shift 10 on?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("Which activities run from shift 10 till the end?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("Which activities run from shift 10 through handback?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("Which activities run beyond shift 10?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("Which activities run past shift 10?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("Which activities run later than shift 10?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("Which activities run shift 10 and later?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("Which activities run in shift 10+?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("Which activities run from shift 10 to the end?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("Which activities run from shift 10 onward?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("Which activities run outside shift 10?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("From shift 10 on, which activities run?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("Which activities run up to shift 20?", "timing", {"shift_start": 20}, "negations or before/after"),
        ("Which activities run by shift 20?", "timing", {"shift_start": 20}, "negations or before/after"),
        ("Which activities run shift 20 and above?", "timing", {"shift_start": 20}, "negations or before/after"),
        ("Which activities run at least shift 20?", "timing", {"shift_start": 20}, "negations or before/after"),
        ("Which activities run starting shift 20?", "timing", {"shift_start": 20}, "negations or before/after"),
        ("Which activities run from shift 10 til shift 20?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("Which activities run at the end of shift 10?", "timing", {"shift_start": 10}, "negations or before/after"),
        ("Which activities run as of shift 20?", "timing", {"shift_start": 20}, "Unsupported shift relation before"),
        ("Which activities run as of the shift 20?", "timing", {"shift_start": 20}, "Unsupported shift relation before"),
        ("Which activities run from the shift 10?", "timing", {"shift_start": 10}, "Unsupported shift relation before"),
        ("Which activities run in shift 10 and higher?", "timing", {"shift_start": 10}, "Unsupported shift relation after"),
        ("Which activities run in shifts 10 through 20 and higher?", "timing", {"shift_start": 10, "shift_end": 20}, "Unsupported shift relation after"),
        ("Which activities run ahead of shifts 10 to 20?", "timing", {"shift_start": 10, "shift_end": 20}, "Unsupported shift relation before"),
        ("Give me the huddle brief for the shift ahead of shift 26", "huddle", {"shift": 26}, "Unsupported shift relation before"),
        ("Huddle brief for the shift ahead of the shift 26", "huddle", {"shift": 26}, "Unsupported shift relation before"),
        ("Huddle brief for the shift after shift 20", "huddle", {"shift": 20}, "negations or before/after"),
        ("Huddle brief for the shift before shift 20", "huddle", {"shift": 20}, "negations or before/after"),
        ("Huddle brief for shift twenty-five", "huddle", {"shift": 25}, "numeric shift digits"),
    ):
        with pytest.raises(InvalidRead, match=msg):
            validate_tool_call(tool_n, l_args, question=bad_lookup_q, evidence=_ev(app_bundle, bad_lookup_q), last=Context())
    # Valid huddle executes cleanly
    q_hud = "Give me the huddle brief for shift 25."
    ev_hud = _ev(app_bundle, q_hud)
    h_call = validate_tool_call("huddle", {"shift": 25}, question=q_hud, evidence=ev_hud, last=Context())
    h_out = Result()
    execute_typed_tool(ev_hud, h_out, h_call, last=Context())
    assert h_out.tables and h_out.assumptions.get("shift") == 25
    # Rotation phrase ("a night shift") on roster and rotation-only staffing MUST NOT be misread as a 1-shift quantity
    q_ros_rot = "Which crews are on shift 26, and is it a night shift?"
    ev_ros_rot = _ev(app_bundle, q_ros_rot)
    rr_call = validate_tool_call("roster", {"shift": 26}, question=q_ros_rot, evidence=ev_ros_rot, last=Context())
    rr_out = Result()
    execute_typed_tool(ev_ros_rot, rr_out, rr_call, last=Context())
    assert rr_out.tables and "96" in " ".join(f["text"] for f in rr_out.brief.facts)
    q_st_rot = "What if we lose 2 scaffolder crews on a night shift?"
    ev_st_rot = _ev(app_bundle, q_st_rot)
    sr_call = validate_tool_call(
        "staffing",
        {"trade": "scaffolder", "direction": "lose", "crews": 2, "rotation": "night"},
        question=q_st_rot,
        evidence=ev_st_rot,
        last=Context(),
    )
    sr_out = Result()
    execute_typed_tool(ev_st_rot, sr_out, sr_call, last=Context())
    assert sr_out.assumptions == {"trade": "scaffolder", "crews": 2, "add": False, "rotation": "night"}
    assert "night rotation" in " ".join(f["text"] for f in sr_out.brief.facts).lower()
    assert "need crew size" not in sr_out.brief.limit.lower()

    # One-shift crew loss ("for a single night shift" or "for 1 night shift") MUST NEVER run as loss-until-completion
    q_one_loss = "What if we lose 2 scaffolder crews for a single night shift?"
    with pytest.raises(InvalidRead, match="was dropped from staffing"):
        validate_tool_call(
            "staffing",
            {"trade": "scaffolder", "direction": "lose", "crews": 2, "rotation": "night"},
            question=q_one_loss,
            evidence=_ev(app_bundle, q_one_loss),
            last=Context(),
        )
    with pytest.raises(ValidationError, match="both crew_size and shifts"):
        validate_tool_call(
            "staffing",
            {"trade": "scaffolder", "direction": "lose", "crews": 2, "rotation": "night", "shifts": 1},
            question=q_one_loss,
            evidence=_ev(app_bundle, q_one_loss),
            last=Context(),
        )
    q_one_digit_loss = "What if we lose 2 scaffolder crews for 1 night shift?"
    with pytest.raises(ValidationError, match="both crew_size and shifts"):
        validate_tool_call(
            "staffing",
            {"trade": "scaffolder", "direction": "lose", "crews": 2, "rotation": "night", "shifts": 1},
            question=q_one_digit_loss,
            evidence=_ev(app_bundle, q_one_digit_loss),
            last=Context(),
        )
    # Supplier reverse grounding refuses ungrounded PO when question names neither PO nor tag
    q_ungrounded_po = "What if the catalyst order arrives 2 weeks late?"
    with pytest.raises(InvalidRead, match="not named or grounded|not uniquely identified"):
        validate_tool_call(
            "supplier",
            {"order_id": "PO-REF-A-2027-0122", "amount": 2, "unit": "week"},
            question=q_ungrounded_po,
            evidence=_ev(app_bundle, q_ungrounded_po),
            last=Context(),
        )

    # Context words ("Unit 5A", "turnaround") and dropped equipment tags MUST NOT pass whole-outage delay
    q_ctx = "Delay the Unit 5A catalyst unload start by 2 shifts"
    with pytest.raises(InvalidRead, match="Whole-outage"):
        validate_tool_call("delay", {"amount": 2, "unit": "shift"}, question=q_ctx, evidence=_ev(app_bundle, q_ctx), last=Context())
    q_tag_drop = "Push E-5101B start back 2 shifts in the turnaround"
    with pytest.raises(InvalidRead, match="E-5101B"):
        validate_tool_call("delay", {"amount": 2, "unit": "shift"}, question=q_tag_drop, evidence=_ev(app_bundle, q_tag_drop), last=Context())

    # Ungrounded or ambiguous activity name for delay MUST be refused
    q_inv = "Push back the start by 2 shifts"
    with pytest.raises(InvalidRead, match="not named or grounded"):
        validate_tool_call(
            "delay",
            {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"},
            question=q_inv,
            evidence=_ev(app_bundle, q_inv),
            last=Context(),
        )
    q_ambig_act = "Push back the reactor start by 2 shifts"
    with pytest.raises(InvalidRead, match="not uniquely identified"):
        validate_tool_call(
            "delay",
            {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"},
            question=q_ambig_act,
            evidence=_ev(app_bundle, q_ambig_act),
            last=Context(),
        )
    # Ungrounded remove_ids when question names no WR ID MUST be refused
    q_no_wr = "Drop that optional job from scope"
    with pytest.raises(InvalidRead, match="remove_ids"):
        validate_tool_call(
            "reprice",
            {"remove_ids": ["WR-5A-0012"]},
            question=q_no_wr,
            evidence=_ev(app_bundle, q_no_wr),
            last=Context(),
        )

    # Valid timing shift windows ("shifts 10 to 20", "10-20", "from shift 10 through shift 20", "shifts 10 through 20")
    for q_win_ok in (
        "Which activities run during shifts 10 to 20?",
        "Which activities run during shifts 10-20?",
        "Which activities run from shift 10 through shift 20?",
        "Which activities run shifts 10 through 20?",
    ):
        ev_win_ok = _ev(app_bundle, q_win_ok)
        w_call = validate_tool_call(
            "timing",
            {"shift_start": 10, "shift_end": 20},
            question=q_win_ok,
            evidence=ev_win_ok,
            last=Context(),
        )
        w_out = Result()
        execute_typed_tool(ev_win_ok, w_out, w_call, last=Context())
        assert w_out.tables and len(w_out.tables[0]["rows"]) > 0
        for row in w_out.tables[0]["rows"]:
            s_start, s_finish = int(row[3]), int(row[4])
            assert s_finish >= 10 and s_start <= 20
    # Non-shift timing question ("When does ACT-5A-170 start and end?") is NOT blocked by shift-range words
    q_act_end = "When does ACT-5A-170 start and end?"
    ev_act_end = _ev(app_bundle, q_act_end)
    ae_call = validate_tool_call("timing", {"activity": "ACT-5A-170"}, question=q_act_end, evidence=ev_act_end, last=Context())
    ae_out = Result()
    execute_typed_tool(ev_act_end, ae_out, ae_call, last=Context())
    assert "starts on shift 9, finishes on shift 21" in " ".join(f["text"] for f in ae_out.brief.facts)


def test_staffing_event_only_trades_and_total_people_basis_arithmetic(app_bundle) -> None:
    # Event-only trades allowed in _EVENT_TRADE_SET MUST NOT be blocked by schedule coverage guard
    for trade, q, crews, size, shifts, expected_hours in (
        ("instrument_tech", "Add one instrument tech crew of 4 people for 5 shifts", 1, 4, 5, "240 h"),
        ("crane_rigging", "Add two rigging crews of 5 people for 4 shifts", 2, 5, 4, "480 h"),
        ("catalyst_specialist", "Add one catalyst crew of 6 people for 3 shifts", 1, 6, 3, "216 h"),
    ):
        ev = _ev(app_bundle, q)
        call = validate_tool_call(
            "staffing",
            {"trade": trade, "direction": "add", "crews": crews, "crew_size": size, "shifts": shifts},
            question=q,
            evidence=ev,
            last=Context(),
        )
        out = Result()
        execute_typed_tool(ev, out, call, last=Context())
        assert out.tables and expected_hours in " ".join(f["text"] for f in out.brief.facts)

    # basis="total people" reports exact arithmetic expression (6 people across 2 crews x 5 shifts x 12 h = 360 h)
    q_tot = "Add 2 scaffolder crews with 6 people total for 5 shifts"
    ev_tot = _ev(app_bundle, q_tot)
    tot_call = validate_tool_call(
        "staffing",
        {
            "trade": "scaffolder",
            "direction": "add",
            "crews": 2,
            "crew_size": 6,
            "shifts": 5,
            "basis": "total people",
        },
        question=q_tot,
        evidence=ev_tot,
        last=Context(),
    )
    tot_out = Result()
    execute_typed_tool(ev_tot, tot_out, tot_call, last=Context())
    facts_text = " ".join(f["text"] for f in tot_out.brief.facts)
    assert "6 people across 2 crews × 5 shifts × 12 h changes capacity by 360 h" in facts_text
    assert "scheduled activities for this primary trade" in facts_text

    # Unrelated "total shortfall" MUST accept per crew (720 h) and reject total people (360 h)
    q_total_shortfall = "Add 2 scaffolder crews of 6 people for 5 shifts. What is the total shortfall?"
    ev_ts = _ev(app_bundle, q_total_shortfall)
    ts_call = validate_tool_call(
        "staffing",
        {"trade": "scaffolder", "direction": "add", "crews": 2, "crew_size": 6, "shifts": 5, "basis": "per crew"},
        question=q_total_shortfall,
        evidence=ev_ts,
        last=Context(),
    )
    ts_out = Result()
    execute_typed_tool(ev_ts, ts_out, ts_call, last=Context())
    assert "720 h" in " ".join(f["text"] for f in ts_out.brief.facts)
    with pytest.raises(InvalidRead, match="total/combined wording"):
        validate_tool_call(
            "staffing",
            {"trade": "scaffolder", "direction": "add", "crews": 2, "crew_size": 6, "shifts": 5, "basis": "total people"},
            question=q_total_shortfall,
            evidence=ev_ts,
            last=Context(),
        )
    with pytest.raises(InvalidRead, match="cannot be 'per crew'"):
        validate_tool_call(
            "staffing",
            {"trade": "scaffolder", "direction": "add", "crews": 2, "crew_size": 6, "shifts": 5, "basis": "per crew"},
            question=q_tot,
            evidence=ev_tot,
            last=Context(),
        )

    # Rotation mismatch and silent rotation="both" MUST be refused
    q_day_loss = "What if we lose 2 scaffolder crews on the day rotation?"
    with pytest.raises(InvalidRead, match="rotation 'night'"):
        validate_tool_call(
            "staffing",
            {"trade": "scaffolder", "direction": "lose", "crews": 2, "rotation": "night"},
            question=q_day_loss,
            evidence=_ev(app_bundle, q_day_loss),
            last=Context(),
        )
    q_silent_both = "What if we lose 2 scaffolder crews?"
    with pytest.raises(InvalidRead, match="rotation 'both'"):
        validate_tool_call(
            "staffing",
            {"trade": "scaffolder", "direction": "lose", "crews": 2, "rotation": "both"},
            question=q_silent_both,
            evidence=_ev(app_bundle, q_silent_both),
            last=Context(),
        )


def test_tool_categorical_grounding_supplier_zero_slack_roster_person_shifts_and_compare_deictic(app_bundle) -> None:
    # Staffing trade and direction must match question wording
    q_add_scaf = "Add one scaffolder crew of 6 people for 5 shifts"
    with pytest.raises(InvalidRead):
        validate_tool_call(
            "staffing",
            {"trade": "pipefitter", "direction": "lose", "crews": 1, "crew_size": 6, "shifts": 5},
            question=q_add_scaf,
            evidence=_ev(app_bundle, q_add_scaf),
            last=Context(),
        )
    with pytest.raises(InvalidRead):
        validate_tool_call(
            "staffing",
            {"trade": "scaffolder", "direction": "lose", "crews": 1, "crew_size": 6, "shifts": 5},
            question=q_add_scaf,
            evidence=_ev(app_bundle, q_add_scaf),
            last=Context(),
        )

    # Staffing lose direction requires explicit loss wording (cannot run on neutral wording)
    q_neutral_st = "What if 2 scaffolder crews work the day rotation?"
    with pytest.raises(InvalidRead, match="direction 'lose' is not grounded"):
        validate_tool_call(
            "staffing",
            {"trade": "scaffolder", "direction": "lose", "crews": 2, "rotation": "day"},
            question=q_neutral_st,
            evidence=_ev(app_bundle, q_neutral_st),
            last=Context(),
        )

    # Path direction and scope option must match question wording (including "depend on" and omitted direction='all')
    q_pred = "Show predecessors of the catalyst unload task"
    with pytest.raises(InvalidRead):
        validate_tool_call(
            "path",
            {"activity": "ACT-5A-090", "direction": "successors"},
            question=q_pred,
            evidence=_ev(app_bundle, q_pred),
            last=Context(),
        )
    with pytest.raises(InvalidRead, match="direction cannot be 'all'"):
        validate_tool_call(
            "path",
            {"activity": "ACT-5A-090"},
            question=q_pred,
            evidence=_ev(app_bundle, q_pred),
            last=Context(),
        )
    q_dep_on = "What does ACT-5A-100 depend on?"
    with pytest.raises(InvalidRead, match="direction 'successors' is not grounded"):
        validate_tool_call(
            "path",
            {"activity": "ACT-5A-100", "direction": "successors"},
            question=q_dep_on,
            evidence=_ev(app_bundle, q_dep_on),
            last=Context(),
        )
    # "What activities depend on ..." and "Which activities depend on ..." map to successors (not predecessors)
    # and require unique-best activity grounding: ACT-5A-090 (unload) passes while ACT-5A-100 (dump) and ACT-5A-120 (reload) fail.
    for q_succ_dep in (
        "What activities depend on the catalyst unload?",
        "Which activities depend on the catalyst unload?",
    ):
        ok_sd = validate_tool_call(
            "path",
            {"activity": "ACT-5A-090", "direction": "successors"},
            question=q_succ_dep,
            evidence=_ev(app_bundle, q_succ_dep),
            last=Context(),
        )
        assert ok_sd.args.direction == "successors"
        with pytest.raises(InvalidRead, match="direction 'predecessors' is not grounded"):
            validate_tool_call(
                "path",
                {"activity": "ACT-5A-090", "direction": "predecessors"},
                question=q_succ_dep,
                evidence=_ev(app_bundle, q_succ_dep),
                last=Context(),
            )
        for wrong_cat_act in ("ACT-5A-100", "ACT-5A-120"):
            with pytest.raises(InvalidRead, match="not uniquely identified"):
                validate_tool_call(
                    "path",
                    {"activity": wrong_cat_act, "direction": "successors"},
                    question=q_succ_dep,
                    evidence=_ev(app_bundle, q_succ_dep),
                    last=Context(),
                )
    # Staffing "losing" and plural "scaffolding crews" wording are recognized cleanly
    for q_losing in (
        "What is the impact of losing 2 scaffolder crews on the night rotation?",
        "What is the impact of losing 2 scaffolding crews on the night rotation?",
    ):
        ok_losing = validate_tool_call(
            "staffing",
            {"trade": "scaffolder", "direction": "lose", "crews": 2, "rotation": "night"},
            question=q_losing,
            evidence=_ev(app_bundle, q_losing),
            last=Context(),
        )
        assert ok_losing.args.direction == "lose"
    # Reverse activity grounding on path refuses unrelated ACT-5A-* ID
    with pytest.raises(InvalidRead):
        validate_tool_call(
            "path",
            {"activity": "ACT-5A-010", "direction": "predecessors"},
            question=q_pred,
            evidence=_ev(app_bundle, q_pred),
            last=Context(),
        )
    q_hold = "Summarize the hold option"
    with pytest.raises(InvalidRead):
        validate_tool_call(
            "compare",
            {"option": "protect"},
            question=q_hold,
            evidence=_ev(app_bundle, q_hold),
            last=Context(),
        )

    # Roster and timing cannot silently drop a named schedule trade (singular or plural crew nouns, even with "pipe rack")
    for q_drop_ros in (
        "Show the scaffolder crew roster across the outage",
        "Show the scaffolder crew roster for the pipe rack",
        "Show the scaffold crews across the outage",
        "Show the piping crews across the outage",
        "Show the welding crews across the outage",
    ):
        with pytest.raises(InvalidRead, match="Named schedule trade"):
            validate_tool_call(
                "roster",
                {},
                question=q_drop_ros,
                evidence=_ev(app_bundle, q_drop_ros),
                last=Context(),
            )
    with pytest.raises(InvalidRead, match="Named schedule trade"):
        validate_tool_call(
            "timing",
            {},
            question="Show inspector activities in the schedule",
            evidence=_ev(app_bundle, "Show inspector activities in the schedule"),
            last=Context(),
        )

    # Reverse grounding on lessons refuses real issued ACT-2025-04 when not in question/tag/Context
    q_hist = "What happened on that first 2025 historical opening?"
    with pytest.raises(InvalidRead, match="not grounded in the question"):
        validate_tool_call(
            "lessons",
            {"actual_id": "ACT-2025-04"},
            question=q_hist,
            evidence=_ev(app_bundle, q_hist),
            last=Context(),
        )

    # Unconditional timing truncation notice test: > 30 matching rows must cap at 30 and report "showing 30 of 35 rows"
    from dataclasses import replace as _dc_replace
    from twin.analyst_tools import TimingArgs, _run_timing

    ev_at = _ev(app_bundle, "Show all scheduled activities and their timing")
    base_ds = ev_at.dataset("activities")
    fake_rows = [
        {**base_ds.rows[i % len(base_ds.rows)], "id": f"ACT-5A-{900 + i}", "activity": f"ACT-5A-{900 + i}"}
        for i in range(35)
    ]
    fake_ds = _dc_replace(base_ds, rows=fake_rows)

    class _Over30Evidence:
        def dataset(self, name: str):
            assert name == "activities"
            return fake_ds

    at_out = Result()
    _run_timing(_Over30Evidence(), at_out, TimingArgs())
    assert len(at_out.tables[0]["rows"]) == 30
    assert at_out.tables[0]["basis"] == "35 matching scheduled activities (showing 30 of 35 rows)"

    # Supplier: "from need" refused; mismatched order_id + tag refused; new_slack == 0 labeled On outage start
    q_need = "Delay PO-REF-A-2027-0122 by 2 weeks from need"
    with pytest.raises(InvalidRead, match="promise date"):
        validate_tool_call(
            "supplier",
            {"order_id": "PO-REF-A-2027-0122", "amount": 2, "unit": "week"},
            question=q_need,
            evidence=_ev(app_bundle, q_need),
            last=Context(),
        )
    q_mismatch = "Delay PO-REF-A-2027-0122 for C-5101 by 2 weeks"
    with pytest.raises(InvalidRead, match="belongs to"):
        validate_tool_call(
            "supplier",
            {"order_id": "PO-REF-A-2027-0122", "tag": "C-5101", "amount": 2, "unit": "week"},
            question=q_mismatch,
            evidence=_ev(app_bundle, q_mismatch),
            last=Context(),
        )
    ev_sup = _ev(app_bundle, "Delay PO-REF-A-2027-0122 by 10 days")
    orders = ev_sup.dataset("orders").rows
    po_with_slack = next(
        o for o in orders if isinstance(o.get("slack_days"), (int, float)) and o["slack_days"] > 0
    )
    exact_days = int(po_with_slack["slack_days"])
    q_zero_slack = f"What if {po_with_slack['id']} arrives {exact_days} days late?"
    ev_zs = _ev(app_bundle, q_zero_slack)
    zs_call = validate_tool_call(
        "supplier",
        {"order_id": po_with_slack["id"], "amount": exact_days, "unit": "day"},
        question=q_zero_slack,
        evidence=ev_zs,
        last=Context(),
    )
    zs_out = Result()
    execute_typed_tool(ev_zs, zs_out, zs_call, last=Context())
    assert any("On outage start (zero slack)" in row for row in zs_out.tables[0]["rows"])
    assert not any("Ahead of outage start" in row for row in zs_out.tables[0]["rows"])

    # Multi-shift roster reports person-shifts and explicit truncation notice when > 30 rows
    q_multi_ros = "Show the scaffolder crew roster across the outage"
    ev_mr = _ev(app_bundle, q_multi_ros)
    mr_call = validate_tool_call(
        "roster",
        {"trade": "scaffolder"},
        question=q_multi_ros,
        evidence=ev_mr,
        last=Context(),
    )
    mr_out = Result()
    execute_typed_tool(ev_mr, mr_out, mr_call, last=Context())
    mr_facts = " ".join(f["text"] for f in mr_out.brief.facts)
    assert "person-shifts" in mr_facts
    assert "assigned people" not in mr_facts
    if len(mr_out.tables[0]["rows"]) == 30:
        assert "showing 30 of" in mr_out.tables[0]["basis"]

    # Deictic compare without prior scope_option MUST raise even when option is None
    for q_deictic in (
        "Compare that option.",
        "Compare this option.",
        "Compare that option with the other options.",
        "Compare that option with the hold option",
    ):
        with pytest.raises(InvalidRead, match="Name the scope option"):
            validate_tool_call(
                "compare",
                {},
                question=q_deictic,
                evidence=_ev(app_bundle, q_deictic),
                last=Context(),
            )


def test_compare_and_omissions_validation_messages_cover_every_rule(app_bundle) -> None:
    """Assert each CompareArgs and OmissionsArgs grounding rule fires with its specific rejection message."""
    prior_refill = Context(assumptions={"scope_option": "refill"})
    prior_trial = Context(assumptions={"scope_trial": (40_000_000, ())})
    cases = [
        # Compare cue, area/excl, field qualifier, negation/subset, count/rank, option mismatch
        ("compare", {}, "Compare the number of mandatory and discretionary jobs", Context(), "explicit scope-option"),
        ("compare", {}, "Compare high-risk vs low-risk job counts", Context(), "explicit scope-option"),
        ("compare", {}, "Compare mechanical and electrical shortfall hours", Context(), "explicit scope-option"),
        ("compare", {}, "Which jobs are on hold?", Context(), "explicit scope-option"),
        ("compare", {}, "Compare the scope options for welders", Context(), "risk tier, score, or trade"),
        ("compare", {}, "Compare the scope options for scaffolding", Context(), "risk tier, score, or trade"),
        ("compare", {}, "Compare the scope options without mandatory work", Context(), "plant area or exclusions"),
        ("compare", {}, "Compare the scope options not including discretionary work", Context(), "negation or subset"),
        ("compare", {}, "Count the scope options", Context(), "count, ranking, superlative"),
        ("compare", {}, "Rank the scope options by cost", Context(), "count, ranking, superlative"),
        ("compare", {"option": "protect"}, "Compare the scope options", Context(), "was not named"),
        ("compare", {"option": "protect"}, "Summarize the hold option.", Context(), "does not match"),
        ("compare", {}, "Summarize the hold option.", Context(), "option must match"),
        ("compare", {}, "Summarize that option.", Context(), "Name the scope option"),
        ("compare", {}, "Summarize that option.", prior_trial, "Name the scope option"),
        ("compare", {}, "Summarize that option.", prior_refill, "prior turn's scope option"),
        ("compare", {"option": "hold"}, "Summarize that option.", prior_refill, "prior turn's scope option"),
        ("compare", {"option": "hold"}, "Compare that option with the other options.", prior_refill, "does not match the prior turn"),
        ("compare", {"option": "hold"}, "Compare that option with the other options.", Context(), "Name the scope option"),
        ("compare", {"option": "hold"}, "Compare that option with the hold option.", Context(), "Name the scope option"),
        ("compare", {"option": "hold"}, "Compare that option with the hold option.", prior_trial, "Name the scope option"),
        ("compare", {"option": "hold"}, "Compare that option with the hold option.", prior_refill, "Multiple scope options"),
        # Omissions cue, area/excl, field qualifier, superlative/sorted, option mismatch, prior-turn deictic
        ("omissions", {}, "Which discretionary jobs are high risk?", Context(), "omitted, cut, dropped"),
        ("omissions", {}, "Which omitted jobs are dropped besides piping?", Context(), "plant area or exclusions"),
        ("omissions", {}, "Which omitted jobs are cut apart from insulation?", Context(), "plant area or exclusions"),
        ("omissions", {}, "Which omitted jobs are dropped without insulation?", Context(), "plant area or exclusions"),
        ("omissions", {}, "Which omitted jobs are high risk?", Context(), "risk tier, score, or trade"),
        ("omissions", {}, "Which omitted jobs are for scaffolding?", Context(), "risk tier, score, or trade"),
        ("omissions", {}, "Which omitted job has the highest priority?", Context(), "ranking, superlative, or sorted"),
        ("omissions", {}, "List omitted jobs sorted by duration", Context(), "ranking, superlative, or sorted"),
        ("omissions", {"option": "hold"}, "What does the refill option omit?", Context(), "does not match"),
        ("omissions", {}, "What does the refill option omit?", Context(), "option must match"),
        ("omissions", {"option": "protect"}, "What discretionary jobs get dropped?", Context(), "was not named"),
        ("omissions", {}, "What does that option omit?", Context(), "Name the scope option"),
        ("omissions", {}, "What does that option omit?", prior_trial, "Name the scope option"),
        ("omissions", {}, "What does that option omit?", prior_refill, "prior turn's scope option"),
        ("omissions", {"option": "hold"}, "What does that option omit?", prior_refill, "prior turn's scope option"),
        ("omissions", {"option": "hold"}, "What do that option and the hold option omit?", prior_refill, "one scope option at a time"),
        ("omissions", {"option": "hold"}, "What do that option and the hold option omit?", Context(), "Name the scope option"),
        ("omissions", {"option": "hold"}, "What do that option and the hold option omit?", prior_trial, "Name the scope option"),
        ("omissions", {"option": "hold"}, "Does that option omit more than the hold option?", prior_refill, "exact positive trial assumption"),
    ]
    for tool_name, args, q, last_ctx, pattern in cases:
        with pytest.raises(InvalidRead, match=pattern):
            validate_tool_call(tool_name, args, question=q, evidence=_ev(app_bundle, q), last=last_ctx)

    # Matching prior-turn deictic option succeeds for both omissions and compare (including multi-option compare).
    ok_om = validate_tool_call(
        "omissions",
        {"option": "refill"},
        question="What does that option omit?",
        evidence=_ev(app_bundle, "What does that option omit?"),
        last=prior_refill,
    )
    assert ok_om.args.option == "refill"
    ok_cmp = validate_tool_call(
        "compare",
        {"option": "refill"},
        question="Summarize that option.",
        evidence=_ev(app_bundle, "Summarize that option."),
        last=prior_refill,
    )
    assert ok_cmp.args.option == "refill"
    ok_cmp_all = validate_tool_call(
        "compare",
        {},
        question="Compare that option with the other options.",
        evidence=_ev(app_bundle, "Compare that option with the other options."),
        last=prior_refill,
    )
    assert ok_cmp_all.args.option is None
