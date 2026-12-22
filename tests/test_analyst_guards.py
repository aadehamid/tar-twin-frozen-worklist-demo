"""Unit and boundary tests for apps/twin/backend/twin/analyst_guards.py (PR 2, D25).

Verifies that hard domain impossibilities and pre-model safety/authority guards
are separated cleanly from regex vocabulary parse misses.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps/twin/backend"))

from twin.analyst_guards import (  # noqa: E402
    GuardRefusal,
    LocalParseResult,
    asks_field_status,
    averages_counts,
    domain_impossibility_guard,
    propose_local_result,
)
from twin.analyst_plan import Context  # noqa: E402
from twin.planning_evidence import PlanningQuestion  # noqa: E402

PACK = {"tag": "E-5101B", "request_id": "WR-5A-0147", "panel": "pack", "turn": ""}


def _q(text: str, **extra) -> PlanningQuestion:
    return PlanningQuestion(**{**PACK, **extra, "question": text})


@pytest.mark.parametrize(
    "prompt,code",
    [
        ("Which jobs cost more than EUR 100000?", "foreign_currency"),
        ("How many work requests exceed €50,000?", "foreign_currency"),
        ("Show jobs over GBP 25000", "foreign_currency"),
        ("Which jobs cost more than CAD 80000?", "foreign_currency"),
        ("Which activities need a cold work permit?", "unknown_permit_kind"),
        ("Are there any excavation permits on shift 24?", "unknown_permit_kind"),
        ("Which work requests have a hot work permit?", "permit_work_request_join"),
        ("Which permits apply to WR-5A-0147?", "permit_work_request_join"),
        ("How many electricians work on shift 26?", "absent_schedule_trade"),
        ("Which activities use crane crews on shift 24?", "absent_schedule_trade"),
        ("What percentage of jobs are optional?", "unsupported_ratio"),
        ("What fraction of tasks are critical?", "unsupported_ratio"),
        ("What share of all jobs are mandatory?", "unsupported_ratio"),
        ("What percentage of jobs have a discovery probability above 50%?", "unsupported_ratio"),
        ("What share of jobs came within 10 percent of the estimate?", "unsupported_ratio"),
        ("Show jobs that are high risk or in 510-C", "disjunction"),
        ("How many jobs are in 510-B or 510-C?", "disjunction"),
        ("Which tasks start before shift 20 or after shift 30?", "disjunction"),
        ("Which jobs cost under $10,000 or more than $100,000?", "disjunction"),
        ("Which work requests are open?", "unissued_work_status"),
        ("How many jobs are closed?", "unissued_work_status"),
    ],
)
def test_domain_impossibility_guard_flags_hard_refusals(prompt: str, code: str) -> None:
    refusal = domain_impossibility_guard(prompt)
    assert isinstance(refusal, GuardRefusal), prompt
    assert refusal.code == code, (prompt, refusal)
    assert refusal.message


@pytest.mark.parametrize(
    "prompt,source",
    [
        # Valid USD amounts must never trigger foreign_currency
        ("Which jobs cost more than $100,000?", "work"),
        ("What is the total direct cost in USD of all 200 jobs?", "work"),
        # Trades absent from shift schedule ARE valid on work-list labor/trades
        ("How many labor hours for electrical craft?", "labor"),
        ("Show trade hours for electricians", "trades"),
        # Open/closed temporary repairs and pending reviews are valid issued fields
        ("How many open temporary repairs are there?", "repairs"),
        ("Which work requests have an open repair?", "work"),
        ("Which shift reviews are pending?", "reviews"),
        # Discovery probability percentage is valid
        ("Which equipment has the highest discovery probability percentage?", "risk"),
        # Issued permit kinds on activities are valid
        ("Which activities have a hot work permit?", "permits"),
        ("Which activities have confined space permits?", "permits"),
        ("Which activities have a radiography permit?", "permits"),
        # Non-disjunction phrasing and common English idioms with "or"
        ("How many mandatory jobs are in 510-C?", "work"),
        ("What is the average number of people per task?", "activities"),
        ("Which activities have one or more permit checks?", "activities"),
        ("Which tasks start on or before shift 24?", "activities"),
        ("Show jobs that cost 500 hours or more", "work"),
        ("Which crews work day or night shift on shift 26?", "coverage"),
        ("Which jobs came within 10 percent of the estimate in 2025?", "history"),
    ],
)
def test_domain_impossibility_guard_allows_valid_questions(prompt: str, source: str) -> None:
    # Exercise both the explicit source path and the production source=None path.
    assert domain_impossibility_guard(prompt, source=source) is None, (prompt, source)
    assert domain_impossibility_guard(prompt, source=None) is None, (prompt, None)


def test_disjunction_can_be_deferred_to_clarify_on_model_route() -> None:
    q = "Show jobs that are high risk or in 510-C"
    assert domain_impossibility_guard(q, allow_or_clarify=False) is not None
    assert domain_impossibility_guard(q, allow_or_clarify=True) is None


@pytest.mark.parametrize(
    "prompt",
    [
        "What is the average number of people per task?",
        "How many people does each task have on average?",
        "How many submissions are mandatory?",
    ],
)
def test_regex_parse_miss_returns_none_and_not_hard_refusal(prompt: str) -> None:
    res = propose_local_result(_q(prompt), Context(), None)
    assert isinstance(res, LocalParseResult)
    assert res.plan is None
    assert res.refusal is None
    assert res.parse_miss is True


@pytest.mark.parametrize(
    "prompt,expected_code",
    [
        ("Which jobs cost more than EUR 100000?", "foreign_currency"),
        ("How many electricians work on shift 26?", "absent_schedule_trade"),
        ("Show jobs that are high risk or in 510-C", "disjunction"),
        ("Which of all 4 areas has the most optional jobs?", "ambiguous_selection"),
    ],
)
def test_propose_local_result_marks_hard_refusal_not_parse_miss(prompt: str, expected_code: str) -> None:
    res = propose_local_result(_q(prompt), Context(), None)
    assert res.plan is None
    assert res.parse_miss is False
    assert res.refusal is not None
    assert res.refusal.code == expected_code


def test_propose_local_result_returns_plan_when_parsed() -> None:
    res = propose_local_result(_q("How many jobs are optional?"), Context(), None)
    assert res.plan is not None
    assert res.refusal is None
    assert res.parse_miss is False


def test_guard_helpers_preserve_existing_semantics() -> None:
    assert averages_counts("What is the average high-risk job count per area?") is True
    assert averages_counts("What is the average number of people per task?") is False
    assert averages_counts("How many jobs cost more than the average?") is False
    assert asks_field_status("Which activities are completed?") is True
    assert asks_field_status("Which shift reviews are pending?") is False


def test_none_return_with_guard_match_emits_domain_refusal_in_investigate() -> None:
    """When propose_local returns None and domain_impossibility_guard flags a refusal, investigate emits that refusal."""
    from test_turnaround_questions import ROOT as TROOT, ask
    from fastapi.testclient import TestClient
    from twin.app import create_app

    # "How many electricians work on shift 26?" makes propose_local return None
    # while domain_impossibility_guard flags absent_schedule_trade.
    res = propose_local_result(_q("How many electricians work on shift 26?"), Context(), None)
    assert res.plan is None and res.raised_invalid is False and res.refusal is not None
    with pytest.MonkeyPatch.context() as env:
        env.setenv("DEMO_OPEN_ACCESS", "true")
        app = create_app(scenario_dir=TROOT / "data/scenario", auth_mode="local")
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        with TestClient(app) as client:
            ans = ask(client, "How many electricians work on shift 26?", **PACK)
            assert not ans["facts"] and not ans.get("tables")
            assert "not in the issued shift schedule" in ans["limit"].lower()
            assert "Try Ask external AI" not in ans["limit"]


@pytest.mark.parametrize(
    "question",
    [
        "Which jobs cost more than EUR100?",
        "Which jobs cost over GBP100?",
        "Which jobs cost more than 100000 euros?",
        "Which jobs cost over 50000 pounds sterling?",
        "Show jobs over ₹50000",
        "Show jobs over ₩50000",
        "Show jobs over ₽50000",
    ],
)
def test_foreign_currency_catches_glued_symbols_and_spelled_units(question: str) -> None:
    refusal = domain_impossibility_guard(question)
    assert refusal is not None and refusal.code == "foreign_currency"


def test_instrument_observation_questions_not_blocked_as_absent_schedule_trade() -> None:
    assert domain_impossibility_guard("Which instruments are scheduled on shift 12?") is None
    assert domain_impossibility_guard("How many instrument excursions happened on shift 24?") is None
    refusal = domain_impossibility_guard("How many instrument techs are scheduled on shift 12?")
    assert refusal is not None and refusal.code == "absent_schedule_trade"


def test_repair_closure_verbs_and_engineering_judgment_refused_while_closed_state_allowed() -> None:
    from twin.analyst_guards import _is_single_shift_range, is_blocked
    from twin.planning_answers import pack_observation

    assert is_blocked(_q("Which jobs close open temporary repairs?"), "2028-04-01T00:00:00Z", {"E-5101B"}) is True
    assert is_blocked(_q("How many temporary repairs are closed?"), "2028-04-01T00:00:00Z", {"E-5101B"}) is False
    assert _is_single_shift_range("activities on shifts 20 to 30") is True
    assert _is_single_shift_range("activities on shifts 20 to 30 and shift 40") is False
    assert is_blocked(
        _q("activities on shifts 20 to 30 and shift 40"),
        "2028-04-01T00:00:00Z",
        {"E-5101B"},
        allow_shift_range=True,
    ) is True
    refusal = domain_impossibility_guard("Is it safe to defer WR-5A-0001?")
    assert refusal is not None and refusal.code == "engineering_or_approval_judgment"
    _, pack_limit, bound = pack_observation(_q("Which handback packages have incomplete punchlists?"))
    assert not pack_limit and not bound


def test_pre_model_guard_blocks_engineering_judgment_and_non_trial_multi_wr() -> None:
    from test_turnaround_questions import ROOT as TROOT, ask
    from fastapi.testclient import TestClient
    from twin.app import create_app

    with pytest.MonkeyPatch.context() as env:
        env.setenv("DEMO_OPEN_ACCESS", "true")
        app = create_app(scenario_dir=TROOT / "data/scenario", auth_mode="local")
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        with TestClient(app) as client:
            safe_ans = ask(client, "Is it safe to defer WR-5A-0001?", **PACK)
            assert not safe_ans["facts"] and not safe_ans.get("tables")
            assert "field safety" in safe_ans["limit"].lower()
            multi_ans = ask(client, "What is the estimated cost of WR-5A-0001 and WR-5A-0002 without scaffolding?", **PACK)
            assert not multi_ans["facts"] and not multi_ans.get("tables")
            assert "one equipment tag or request" in multi_ans["limit"].lower()


def test_direct_unissued_work_status_refused_even_when_repair_is_mentioned() -> None:
    refusal = domain_impossibility_guard("Show open jobs that also mention temporary repair work")
    assert refusal is not None and refusal.code == "unissued_work_status"
    # Legitimate question about work requests with open temporary repairs still passes
    assert domain_impossibility_guard("Which work requests have an open temporary repair?") is None

