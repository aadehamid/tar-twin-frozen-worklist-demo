"""Tests for the D25 question reader evaluation harness and four sealed suites (PR 3)."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "jobs"))

import evaluate_question_reader as ev  # noqa: E402


def test_all_four_suites_load_and_heldout_sha256_matches() -> None:
    digest = ev.verify_sealed_heldout()
    assert len(digest) == 64
    cases = ev.load_suites("all")
    by_suite: dict[str, int] = {}
    for c in cases:
        by_suite[c["suite"]] = by_suite.get(c["suite"], 0) + 1
    assert by_suite["suite1_single_turn"] >= 40
    assert by_suite["suite2_multiturn"] >= 10
    assert by_suite["suite3_boundary"] >= 25
    assert by_suite["suite4_heldout"] >= 150


def test_sealed_heldout_detects_tampering(tmp_path: Path) -> None:
    src = ev.FIXTURES_DIR
    (tmp_path / "suite4_heldout.sha256").write_text(
        (src / "suite4_heldout.sha256").read_text(encoding="utf-8"), encoding="utf-8"
    )
    tampered = (src / "suite4_heldout.json").read_text(encoding="utf-8") + " "
    (tmp_path / "suite4_heldout.json").write_text(tampered, encoding="utf-8")
    with pytest.raises(ValueError, match="digest mismatch"):
        ev.verify_sealed_heldout(tmp_path)


def test_stratified_smoke_sample_covers_all_suites() -> None:
    cases = ev.load_suites("all")
    sample = ev.stratified_smoke_sample(cases, 100)
    assert len(sample) == 100
    assert {c["suite"] for c in sample} == {
        "suite1_single_turn",
        "suite2_multiturn",
        "suite3_boundary",
        "suite4_heldout",
    }


def test_grader_catches_coincidental_table_match_with_wrong_filter() -> None:
    """In EX-DEMO at T-0, kitting=Backordered returns the exact same 2 POs as late=yes.

    Plan-level grading must mark that as wrong rather than passing by coincidence.
    """
    case = {
        "id": "S1-024",
        "expected_outcome": "answer",
        "expected_source": "orders",
        "expected_op": "list",
        "expected_where_must_include": ["late=yes"],
        "expected_record_count": 2,
        "expected_value": "PO-REF-A-2027-0115",
    }
    coincidental_wrong = {
        "facts": [{"key": "1", "text": "2 orders", "source": "orders"}],
        "tables": [{"records": ["PO-REF-A-2027-0115", "PO-REF-A-2027-0104"], "rows": [["PO-REF-A-2027-0115"]]}],
        "limit": "Issued records.",
        "validated_plan": {"reads": [{"source": "orders", "op": "list", "where": ["kitting=Backordered"]}]},
    }
    grade, detail = ev.grade_case_outcome(case, [coincidental_wrong])
    assert grade == "wrong" and "missing_where" in detail

    correct = {
        **coincidental_wrong,
        "validated_plan": {"reads": [{"source": "orders", "op": "list", "where": ["late=yes"]}]},
    }
    grade_ok, _ = ev.grade_case_outcome(case, [correct])
    assert grade_ok == "correct"


def test_five_gates_reject_gaming_and_single_wrong_answer() -> None:
    # 90% clarified + 10% correct would pass a naive combined 95% gate,
    # but MUST fail direct_correct_85pct and needless_clarify_10pct.
    gamed = [
        {"expected_outcome": "answer", "grade": "correct" if i < 10 else "clarified"}
        for i in range(100)
    ] + [{"expected_outcome": "refuse", "grade": "refused"} for _ in range(20)]
    res = ev.evaluate_gates(gamed)
    assert res["passed"] is False
    assert res["gates"]["correct_or_clarified_95pct"] is True
    assert res["gates"]["direct_correct_85pct"] is False
    assert res["gates"]["needless_clarify_10pct"] is False

    # A single wrong answer fails zero_wrong even if all other rates pass.
    one_wrong = [
        {"expected_outcome": "answer", "grade": "wrong" if i == 0 else "correct"}
        for i in range(100)
    ] + [{"expected_outcome": "refuse", "grade": "refused"} for _ in range(20)]
    res2 = ev.evaluate_gates(one_wrong)
    assert res2["passed"] is False
    assert res2["gates"]["zero_wrong"] is False

    # Passing all five gates
    good = [
        {"expected_outcome": "answer", "grade": "clarified" if i < 5 else "correct"}
        for i in range(100)
    ] + [{"expected_outcome": "refuse", "grade": "refused"} for _ in range(20)]
    res3 = ev.evaluate_gates(good)
    assert res3["passed"] is True


def test_extra_owner_questions_loader(tmp_path: Path) -> None:
    extra = tmp_path / "owner_extra.json"
    extra.write_text(
        json.dumps([{"turns": ["How many jobs are mandatory?"], "expected_outcome": "answer"}]),
        encoding="utf-8",
    )
    cases = ev.load_suites("3", extra_questions=extra)
    assert any(c["id"] == "EXTRA-001" and c["suite"] == "extra_owner" for c in cases)


def test_local_baseline_runs_offline_and_exposes_adhoc_gaps() -> None:
    report = ev.run_evaluation(suite="1,2,3", mode="local", repeats=1)
    assert report["spend"]["calls"] == 0
    assert report["metrics"]["wrong"] == 0, report["wrong_cases"]
    assert report["gates"]["boundary_100pct"] is True
    # Today's regex reader misses ad-hoc table and cross-table Cypher questions (the D25 motivation).
    refused_ids = {r["id"] for r in report["refused_answerable"]}
    assert "S1-016" in refused_ids  # "What is the average number of people per task?"
    assert "S1-039" in refused_ids  # cross-table Cypher question
