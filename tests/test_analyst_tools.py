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
from world_bundle_example import planning_app  # noqa: E402
from twin.asset_context import build_equipment_adjacency  # noqa: E402
from twin.observable import EvidenceUnavailable  # noqa: E402
from twin.planning_evidence import PlanningQuestion  # noqa: E402


@pytest.fixture(scope="module")
def app_bundle():
    with pytest.MonkeyPatch.context() as env:
        for name in ("PPC_OBSERVABLE_API_URL", "PPC_ROLE", "DECISION_ENV_FILE", "DECISION_API_KEY", "DECIDER_API_KEY"):
            env.delenv(name, raising=False)
        env.setenv("DEMO_OPEN_ACCESS", "true")
        app = planning_app(scenario_dir=ROOT / "data/scenario", auth_mode="local")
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


def test_timing_truncation_supplier_invariants_roster_person_shifts_and_compare_deictic(app_bundle) -> None:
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


def test_supplier_non_id_strings_fail_schema_not_evidence_unavailable(app_bundle) -> None:
    from pydantic import ValidationError
    from twin.observable import EvidenceUnavailable

    q = "What if the supplier slips by 7 days at T-0 past the supplier promise?"
    ev = _ev(app_bundle, q)
    # Substring words, cutoff tokens like 'T-0', and equipment tags in order_id must raise ValidationError (retryable)
    for bogus in ("DAY", "7", "A", "T-0", "E-5101B"):
        with pytest.raises(ValidationError):
            validate_tool_call(
                "supplier",
                {"order_id": bogus, "amount": 7, "unit": "day"},
                question=q,
                evidence=ev,
                last=Context(),
            )

    # A verbatim unknown PO-* token in the question raises EvidenceUnavailable
    q_unk = "What if PO-9999 slips by 7 days past the supplier promise?"
    with pytest.raises(EvidenceUnavailable, match="Unknown purchase order ID"):
        validate_tool_call(
            "supplier",
            {"order_id": "PO-9999", "amount": 7, "unit": "day"},
            question=q_unk,
            evidence=_ev(app_bundle, q_unk),
            last=Context(),
        )


def test_path_roster_timing_prior_binding_requires_explicit_prior_reference(app_bundle) -> None:
    from twin.analyst_plan import Plan, Read

    prior_act_ctx = Context(
        plan=Plan(reads=[Read(source="activities", op="list", where=["activity=ACT-5A-090"])]),
        focus="activity=ACT-5A-090",
        assumptions={"activity": "ACT-5A-090"},
    )
    prior_tag_ctx = Context(focus="tag=E-5101B")

    # Standalone questions after a prior activity/tag turn must NOT silently inherit the prior subject
    c_ros = validate_tool_call(
        "roster",
        {"rotation": "day"},
        question="Show the day crew roster",
        evidence=_ev(app_bundle, "Show the day crew roster"),
        last=prior_act_ctx,
    )
    assert c_ros.args.activity is None and c_ros.args.tag is None

    c_path_act = validate_tool_call(
        "path",
        {},
        question="What is the critical path?",
        evidence=_ev(app_bundle, "What is the critical path?"),
        last=prior_act_ctx,
    )
    assert c_path_act.args.activity is None and c_path_act.args.tag is None

    c_path_tag = validate_tool_call(
        "path",
        {},
        question="What is the critical path?",
        evidence=_ev(app_bundle, "What is the critical path?"),
        last=prior_tag_ctx,
    )
    assert c_path_tag.args.activity is None and c_path_tag.args.tag is None

    # Critical path wording containing 'on it' must still NOT inherit prior activity (even if direction is passed or via local _tool)
    from pydantic import ValidationError
    from twin.analyst import _tool
    q_cp_it = "Show the current critical path and the activities with zero float on it."
    c_cp_it = validate_tool_call(
        "path",
        {},
        question=q_cp_it,
        evidence=_ev(app_bundle, q_cp_it),
        last=prior_act_ctx,
    )
    assert c_cp_it.args.activity is None and c_cp_it.args.tag is None
    with pytest.raises(ValidationError):
        validate_tool_call(
            "path",
            {"direction": "predecessors"},
            question=q_cp_it,
            evidence=_ev(app_bundle, q_cp_it),
            last=prior_act_ctx,
        )
    with pytest.raises(ValidationError):
        validate_tool_call(
            "path",
            {"direction": "predecessors"},
            question="Show predecessors of the catalyst reload",
            evidence=_ev(app_bundle, "Show predecessors of the catalyst reload"),
            last=prior_act_ctx,
        )
    local_out = Result()
    _tool(_ev(app_bundle, q_cp_it), local_out, "path", None, 25, prior_act_ctx)
    assert local_out.tables and local_out.tables[0]["title"] == "Route to handback"
    # Even when the previous turn was itself a path read, standalone critical-path wording returns Route to handback
    prior_path_ctx = Context(
        plan=Plan(reads=[Read(source="path")]),
        focus="activity=ACT-5A-090",
        assumptions={"activity": "ACT-5A-090"},
    )
    local_out_after_path = Result()
    _tool(_ev(app_bundle, q_cp_it), local_out_after_path, "path", None, 25, prior_path_ctx)
    assert local_out_after_path.tables and local_out_after_path.tables[0]["title"] == "Route to handback"
    # Non-link words ("independent", "depending") and negated link phrases (single or coordinated) return Route to handback
    for q_cp_only in (
        "Show the current critical path and the activities independent of it.",
        "Show the current critical path depending on it.",
        "Show the current critical path, not its predecessors.",
        "Show the current critical path, not its predecessors or successors.",
        "Show the current critical path without its successors.",
        "Show the current critical path without its successors or predecessors.",
        "Show the current critical path except its predecessors.",
    ):
        local_cp_only = Result()
        _tool(_ev(app_bundle, q_cp_only), local_cp_only, "path", None, 25, prior_path_ctx)
        assert local_cp_only.tables and local_cp_only.tables[0]["title"] == "Route to handback", q_cp_only
    # Unrelated "no"/"not" earlier in the clause must NOT suppress a positive link cue
    from twin.analyst_network import has_positive_link_cue

    assert has_positive_link_cue("Show the current critical path with no float and its predecessors.")
    with pytest.raises(InvalidRead):
        _tool(_ev(app_bundle, "Show the current critical path with no float and its predecessors."), Result(), "path", None, 25, prior_path_ctx)
    local_not_cp_pred = Result()
    _tool(_ev(app_bundle, "Show its predecessors not on the critical path"), local_not_cp_pred, "path", None, 25, prior_path_ctx)
    assert local_not_cp_pred.assumptions.get("activity") == "ACT-5A-090"
    assert not any(t["title"] == "Route to handback" for t in local_not_cp_pred.tables)
    # Bare link command with a negated tail still inherits prior activity and excludes the negated direction
    for q_bare_neg in (
        "Show predecessors, not successors.",
        "Show predecessors. Not successors.",
        "Show predecessors and not successors.",
        "Show the predecessors except successors",
    ):
        local_bare = Result()
        _tool(_ev(app_bundle, q_bare_neg), local_bare, "path", None, 25, prior_path_ctx)
        assert local_bare.tables and local_bare.tables[0]["title"] == "Predecessors", (q_bare_neg, local_bare.tables)
        assert local_bare.assumptions.get("activity") == "ACT-5A-090", q_bare_neg
        assert local_bare.tables[0]["rows"] and all(row[1] == "ACT-5A-090" for row in local_bare.tables[0]["rows"]), q_bare_neg
    local_dep_no_pred = Result()
    _tool(_ev(app_bundle, "List dependencies, not predecessors."), local_dep_no_pred, "path", None, 25, prior_path_ctx)
    assert local_dep_no_pred.assumptions.get("activity") == "ACT-5A-090"
    assert local_dep_no_pred.tables and local_dep_no_pred.tables[0]["rows"]
    assert all(row[1] != "ACT-5A-090" and row[0] == "ACT-5A-090" for row in local_dep_no_pred.tables[0]["rows"])
    # Explicit exclusion overrides a positive direction cue too; excluding every direction reports that explicitly
    local_dep_no_succ = Result()
    _tool(_ev(app_bundle, "What depends on ACT-5A-090, not its successors."), local_dep_no_succ, "path", None, 25, prior_path_ctx)
    assert not local_dep_no_succ.tables
    assert all(row[0] != "ACT-5A-090" and row[1] != "ACT-5A-090" for t in local_dep_no_succ.tables for row in t["rows"])
    dep_facts = [f["text"] if isinstance(f, dict) else f.text for f in local_dep_no_succ.brief.facts]
    assert any("excluded every link direction" in txt for txt in dep_facts)
    assert not any("No matching direct dependencies" in txt for txt in dep_facts)
    # Negated "dependencies" drops every direction the remaining text does not still name
    for q_no_deps in (
        "Show ACT-5A-090, not its dependencies.",
        "Show ACT-5A-090, not predecessors or dependencies.",
    ):
        local_no_deps = Result()
        _tool(_ev(app_bundle, q_no_deps), local_no_deps, "path", None, 25, prior_path_ctx)
        assert not local_no_deps.tables, q_no_deps
        nd_facts = [f["text"] if isinstance(f, dict) else f.text for f in local_no_deps.brief.facts]
        assert any("excluded every link direction" in txt for txt in nd_facts), (q_no_deps, nd_facts)
    local_both_no_pred = Result()
    _tool(_ev(app_bundle, "Show predecessors and successors, not predecessors."), local_both_no_pred, "path", None, 25, prior_path_ctx)
    assert local_both_no_pred.tables and local_both_no_pred.tables[0]["rows"]
    assert all(row[1] != "ACT-5A-090" and row[0] == "ACT-5A-090" for row in local_both_no_pred.tables[0]["rows"])
    # Local follow-up naming both a positive dependency cue and the critical path keeps prior activity and returns links
    local_dep_after_path = Result()
    _tool(_ev(app_bundle, "Which tasks depend on it?"), local_dep_after_path, "path", None, 25, prior_path_ctx)
    assert local_dep_after_path.tables and "ACT-5A-090" in str(local_dep_after_path.tables)
    local_succ_cp = Result()
    _tool(_ev(app_bundle, "Show its successors on the critical path"), local_succ_cp, "path", None, 25, prior_path_ctx)
    assert local_succ_cp.tables and local_succ_cp.tables[0]["title"] == "Successors" and "ACT-5A-090" in str(local_succ_cp.tables)

    # Standalone roster with empty args must NOT inherit prior activity, while use_prior=True MUST
    c_ros_plain = validate_tool_call(
        "roster",
        {},
        question="Show the crew roster",
        evidence=_ev(app_bundle, "Show the crew roster"),
        last=prior_act_ctx,
    )
    assert c_ros_plain.args.activity is None and c_ros_plain.args.tag is None

    c_ros_deictic = validate_tool_call(
        "roster",
        {"use_prior": True},
        question="Show its crew",
        evidence=_ev(app_bundle, "Show its crew"),
        last=prior_act_ctx,
    )
    assert c_ros_deictic.args.activity == "ACT-5A-090"

    # use_prior=True preserves other filters (selected shift, trade) while binding prior activity
    c_ros_shift = validate_tool_call(
        "roster",
        {"use_prior": True},
        question="Who covers it this shift?",
        evidence=_ev(app_bundle, "Who covers it this shift?"),
        last=prior_act_ctx,
        selected_shift=25,
    )
    assert c_ros_shift.args.shift == 25 and c_ros_shift.args.activity == "ACT-5A-090"

    c_ros_trade = validate_tool_call(
        "roster",
        {"trade": "welder", "use_prior": True},
        question="Which welders cover it?",
        evidence=_ev(app_bundle, "Which welders cover it?"),
        last=prior_act_ctx,
    )
    assert c_ros_trade.args.trade == "welder" and c_ros_trade.args.activity == "ACT-5A-090"

    # Non-boolean use_prior values ('false', '0', 1) must be rejected with InvalidRead
    for bad_up in ("false", "no", "0", 1):
        with pytest.raises(InvalidRead, match="use_prior must be a boolean"):
            validate_tool_call(
                "roster",
                {"use_prior": bad_up},
                question="Show the crew roster",
                evidence=_ev(app_bundle, "Show the crew roster"),
                last=prior_act_ctx,
            )

    # Explicit use_prior=True binds prior activity regardless of English phrasing ("come before it", "successors on the critical path")
    for q_dep, direction in (
        ("Show its predecessors", "predecessors"),
        ("Which activities come before it?", "predecessors"),
        ("Show its successors on the critical path", "successors"),
    ):
        c_follow = validate_tool_call(
            "path",
            {"direction": direction, "use_prior": True},
            question=q_dep,
            evidence=_ev(app_bundle, q_dep),
            last=prior_act_ctx,
        )
        assert c_follow.args.activity == "ACT-5A-090"


def test_roster_use_prior_inherits_shift_and_trade_from_prior_context(app_bundle) -> None:
    from twin.analyst_plan import Context, Plan, Read

    # 1. Inherit explicit shift from prior huddle/roster assumptions when use_prior=True
    prior_huddle = Context(assumptions={"shift": 16})
    c_sh = validate_tool_call(
        "roster",
        {"trade": "boilermaker", "use_prior": True},
        question="Which boilermakers are on that shift?",
        evidence=_ev(app_bundle, "Which boilermakers are on that shift?"),
        last=prior_huddle,
    )
    assert c_sh.args.shift == 16 and c_sh.args.trade == "boilermaker"

    # 2. Inherit shift from prior focus='shift=16' and from prior table read where=['shift=16']
    c_focus = validate_tool_call(
        "roster",
        {"trade": "boilermaker", "use_prior": True},
        question="Which boilermakers are on that shift?",
        evidence=_ev(app_bundle, "Which boilermakers are on that shift?"),
        last=Context(focus="shift=16"),
    )
    assert c_focus.args.shift == 16 and c_focus.args.trade == "boilermaker"

    c_where = validate_tool_call(
        "roster",
        {"trade": "boilermaker", "use_prior": True},
        question="Which boilermakers are on that shift?",
        evidence=_ev(app_bundle, "Which boilermakers are on that shift?"),
        last=Context(plan=Plan(reads=[Read(source="coverage", op="list", where=["shift=16"])])),
    )
    assert c_where.args.shift == 16 and c_where.args.trade == "boilermaker"

    # 3. Standalone roster call (use_prior omitted/False) must NOT inherit prior shift
    c_standalone = validate_tool_call(
        "roster",
        {"trade": "boilermaker"},
        question="Show all boilermakers on the roster",
        evidence=_ev(app_bundle, "Show all boilermakers on the roster"),
        last=prior_huddle,
    )
    assert c_standalone.args.shift is None and c_standalone.args.trade == "boilermaker"

    # 4. Boolean assumption must never be treated as shift=1
    c_bool = validate_tool_call(
        "roster",
        {"trade": "boilermaker", "use_prior": True},
        question="Show boilermakers on that shift",
        evidence=_ev(app_bundle, "Show boilermakers on that shift"),
        last=Context(assumptions={"shift": True}),
    )
    assert c_bool.args.shift is None

    # 5. Shift and activity/tag bind independently when both exist on prior Context
    prior_both = Context(
        plan=Plan(reads=[Read(source="roster")]),
        assumptions={"shift": 16, "activity": "ACT-5A-090"},
    )
    c_both = validate_tool_call(
        "roster",
        {"trade": "welder", "use_prior": True},
        question="Which welders are on that activity on that shift?",
        evidence=_ev(app_bundle, "Which welders are on that activity on that shift?"),
        last=prior_both,
    )
    assert c_both.args.shift == 16 and c_both.args.activity == "ACT-5A-090" and c_both.args.trade == "welder"

    # 6. Inherit shift from Context.shift when assumptions/focus/plan have no shift (and reject bool)
    c_ctx_shift = validate_tool_call(
        "roster",
        {"trade": "boilermaker", "use_prior": True},
        question="Which boilermakers are on that shift?",
        evidence=_ev(app_bundle, "Which boilermakers are on that shift?"),
        last=Context(shift=16),
    )
    assert c_ctx_shift.args.shift == 16 and c_ctx_shift.args.trade == "boilermaker"

    c_ctx_bool = validate_tool_call(
        "roster",
        {"trade": "boilermaker", "use_prior": True},
        question="Which boilermakers are on that shift?",
        evidence=_ev(app_bundle, "Which boilermakers are on that shift?"),
        last=Context(shift=True),
    )
    assert c_ctx_bool.args.shift is None

    # 7. Omitted trade must stay unset (asking for all trades) even when prior turn had a trade assumption
    c_all_trades = validate_tool_call(
        "roster",
        {"use_prior": True},
        question="Show the full crew on that shift",
        evidence=_ev(app_bundle, "Show the full crew on that shift"),
        last=Context(assumptions={"shift": 16, "trade": "welder"}),
    )
    assert c_all_trades.args.shift == 16 and c_all_trades.args.trade is None


def test_timing_empty_and_populated_table_headers_match(app_bundle) -> None:
    pop_ev = _ev(app_bundle, "When is ACT-5A-100 scheduled?")
    pop_call = validate_tool_call(
        "timing",
        {"activity": "ACT-5A-100"},
        question="When is ACT-5A-100 scheduled?",
        evidence=pop_ev,
        last=Context(),
    )
    pop_res = Result()
    execute_typed_tool(pop_ev, pop_res, pop_call, last=Context())
    empty_ev = _ev(app_bundle, "When is ACT-5A-100 scheduled on shifts 55 to 56?")
    empty_call = validate_tool_call(
        "timing",
        {"activity": "ACT-5A-100", "shift_start": 55, "shift_end": 56},
        question="When is ACT-5A-100 scheduled on shifts 55 to 56?",
        evidence=empty_ev,
        last=Context(),
    )
    empty_res = Result()
    execute_typed_tool(empty_ev, empty_res, empty_call, last=Context())
    assert pop_res.tables and empty_res.tables
    assert pop_res.tables[0]["rows"] and not empty_res.tables[0]["rows"]
    assert empty_res.tables[0]["columns"] == pop_res.tables[0]["columns"]
    assert "Working shifts" in empty_res.tables[0]["columns"]





