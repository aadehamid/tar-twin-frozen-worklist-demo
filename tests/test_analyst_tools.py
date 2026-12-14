"""Tests for D25 typed scenario and schedule tool argument schemas (PR 6)."""
from __future__ import annotations

import sys
from pathlib import Path

from pydantic import ValidationError
import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = str(ROOT / "apps/twin/backend")
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

from twin.analyst_guards import HardGuardError  # noqa: E402
from twin.analyst_plan import Context  # noqa: E402
from twin.analyst_query import InvalidRead, Result  # noqa: E402
from twin.analyst_sources import Evidence  # noqa: E402
from twin.analyst_tools import (  # noqa: E402
    TYPED_TOOLS,
    execute_typed_tool,
    render_tool_reading,
    tool_schema_prompt,
    validate_tool_call,
)
from twin.app import create_app  # noqa: E402
from twin.asset_context import build_equipment_adjacency  # noqa: E402
from twin.observable import EvidenceUnavailable  # noqa: E402
from twin.planning_evidence import PlanningQuestion  # noqa: E402


def _make_evidence(question: str = "seed", *, as_of_month: str = "T-0") -> Evidence:
    with pytest.MonkeyPatch.context() as env:
        for name in ("PPC_OBSERVABLE_API_URL", "PPC_ROLE", "DECISION_ENV_FILE", "DECISION_API_KEY", "DECIDER_API_KEY"):
            env.delenv(name, raising=False)
        env.setenv("DEMO_OPEN_ACCESS", "true")
        app = create_app(scenario_dir=ROOT / "data/scenario", auth_mode="local")
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        st = app.state
        q = PlanningQuestion(
            panel="pack",
            tag="E-5101B",
            request_id="WR-5A-0147",
            as_of_month=as_of_month,
            shift=25,
            question=question,
        )
        return Evidence(st, q, st.store.list_equipment(), build_equipment_adjacency(st.scenario_dir))


@pytest.fixture(scope="module")
def evidence():
    return _make_evidence()


def test_tool_schema_prompt_lists_typed_tools_without_row_data() -> None:
    prompt = tool_schema_prompt()
    for name in ("delay", "staffing", "supplier", "reprice", "omissions", "compare", "path", "roster", "timing"):
        assert name in TYPED_TOOLS
        assert name in prompt
    for forbidden in ("WR-5A-", "ACT-5A-", "PO-REF-A-", "E-5101B"):
        assert forbidden not in prompt


def test_delay_tool_runs_from_typed_args_without_english_parsing_and_enforces_d23(evidence) -> None:
    # Ad-hoc wording that the old English regexes could miss executes cleanly from typed args
    call = validate_tool_call(
        "delay",
        {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"},
        question="Push the start of ACT-5A-100 back by two full shifts and show what moves.",
        evidence=evidence,
        last=Context(),
    )
    out = Result()
    reading = execute_typed_tool(evidence, out, call, last=Context())
    assert "ACT-5A-100" in reading and "24 h" in reading
    combined = " ".join(f["text"] for f in out.brief.facts)
    assert "58" in combined and "$1,979,059.40" in combined

    # D23: return-to-service / finish delay (not start delay) MUST be refused
    with pytest.raises(InvalidRead, match="start delay"):
        validate_tool_call(
            "delay",
            {"activity": "ACT-5A-100", "amount": 2, "unit": "shift"},
            question="What if ACT-5A-100 is 2 shifts late to return to service?",
            evidence=evidence,
            last=Context(),
        )

    # Unknown activity ID MUST be refused
    with pytest.raises(InvalidRead, match="Unknown activity"):
        validate_tool_call(
            "delay",
            {"activity": "ACT-5A-999", "amount": 1, "unit": "shift"},
            question="Delay ACT-5A-999 by 1 shift",
            evidence=evidence,
            last=Context(),
        )


def test_reprice_and_omissions_protect_mandatory_scope_and_reject_foreign_currency(evidence) -> None:
    # Valid optional omission runs cleanly with typed args (WR-5A-0012 is optional and in original option)
    call = validate_tool_call(
        "reprice",
        {"remove_ids": ["WR-5A-0012"]},
        question="Leave WR-5A-0012 out of the executable scope and show the cost impact.",
        evidence=evidence,
        last=Context(),
    )
    out = Result()
    reading = execute_typed_tool(evidence, out, call, last=Context())
    assert "WR-5A-0012" in reading
    assert out.tables

    # Removing mandatory WR-5A-0007 is refused by mandatory-scope protection
    mand_call = validate_tool_call(
        "reprice",
        {"remove_ids": ["WR-5A-0007"]},
        question="Drop WR-5A-0007 from scope",
        evidence=evidence,
        last=Context(),
    )
    with pytest.raises(EvidenceUnavailable, match="mandatory"):
        execute_typed_tool(evidence, Result(), mand_call, last=Context())

    # Foreign currency (GBP) is refused by domain guard
    with pytest.raises(HardGuardError):
        validate_tool_call(
            "reprice",
            {"budget_usd": 2000000},
            question="Reprice the turnaround to a GBP 2 million cap.",
            evidence=evidence,
            last=Context(),
        )

    # Cannot combine budget_usd and remove_ids in one reprice call
    with pytest.raises(ValidationError):
        validate_tool_call(
            "reprice",
            {"budget_usd": 2500000, "remove_ids": ["WR-5A-0088"]},
            question="Reprice to $2.5M and remove WR-5A-0088",
            evidence=evidence,
            last=Context(),
        )


def test_supplier_tool_validates_issued_order_and_refuses_unknown_po(evidence) -> None:
    # Unknown PO ID (e.g. PO-REF-A-001) fails schema or issued-order validation
    with pytest.raises((ValidationError, InvalidRead)):
        validate_tool_call(
            "supplier",
            {"order_id": "PO-REF-A-2027-9999", "amount": 3, "unit": "week"},
            question="Delay PO-REF-A-2027-9999 by 3 weeks",
            evidence=evidence,
            last=Context(),
        )

    # Valid issued order runs and computes shifted promise / slack
    call = validate_tool_call(
        "supplier",
        {"order_id": "PO-REF-A-2027-0122", "amount": 2, "unit": "week"},
        question="Assume PO-REF-A-2027-0122 arrives 2 weeks later.",
        evidence=evidence,
        last=Context(),
    )
    out = Result()
    reading = execute_typed_tool(evidence, out, call, last=Context())
    assert "PO-REF-A-2027-0122" in reading
    assert out.brief.facts and "PO-REF-A-2027-0122" in " ".join(f["text"] for f in out.brief.facts)


def test_staffing_roster_timing_and_path_execute_cleanly(evidence) -> None:
    # Staffing: add 1 scaffolder crew of 6 people for 5 shifts
    s_call = validate_tool_call(
        "staffing",
        {"trade": "scaffolder", "direction": "add", "crews": 1, "crew_size": 6, "shifts": 5},
        question="Add one scaffolder crew of 6 people for 5 shifts",
        evidence=evidence,
        last=Context(),
    )
    s_out = Result()
    execute_typed_tool(evidence, s_out, s_call, last=Context())
    assert s_out.tables and "scaffolder" in " ".join(f["text"] for f in s_out.brief.facts).lower()

    # Roster for shift 26
    r_call = validate_tool_call(
        "roster",
        {"shift": 26},
        question="Give me the shift 26 roster by crew, trade, and activity.",
        evidence=evidence,
        last=Context(),
    )
    r_out = Result()
    execute_typed_tool(evidence, r_out, r_call, last=Context())
    assert r_out.tables and "96" in " ".join(f["text"] for f in r_out.brief.facts)

    # Timing for ACT-5A-170
    t_call = validate_tool_call(
        "timing",
        {"activity": "ACT-5A-170"},
        question="When is ACT-5A-170 scheduled, and how much float does it have?",
        evidence=evidence,
        last=Context(),
    )
    t_out = Result()
    execute_typed_tool(evidence, t_out, t_call, last=Context())
    text_t = " ".join(f["text"] for f in t_out.brief.facts)
    assert "ACT-5A-170" in text_t and "9" in text_t and "21" in text_t and "12" in text_t

    # Critical path
    p_call = validate_tool_call(
        "path",
        {},
        question="Show the current critical path and the activities with zero float on it.",
        evidence=evidence,
        last=Context(),
    )
    p_out = Result()
    execute_typed_tool(evidence, p_out, p_call, last=Context())
    assert p_out.tables and "ACT-5A-010" in str(p_out.tables)


def test_unknown_tool_and_extra_args_are_rejected(evidence) -> None:
    with pytest.raises(InvalidRead, match="Unknown tool"):
        validate_tool_call("delete_all", {}, question="Delete everything", evidence=evidence, last=Context())
    with pytest.raises(ValidationError):
        validate_tool_call(
            "delay",
            {"activity": "ACT-5A-100", "amount": 1, "unit": "shift", "extra_prose": "nope"},
            question="Delay ACT-5A-100 by 1 shift",
            evidence=evidence,
            last=Context(),
        )
