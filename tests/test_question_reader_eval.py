"""Tests for the D25 question reader evaluation harness and four sealed suites (PR 3)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
JOBS_DIR = str(REPO_ROOT / "jobs")
if JOBS_DIR not in sys.path:
    sys.path.insert(0, JOBS_DIR)

import evaluate_question_reader as ev  # noqa: E402


def test_all_four_suites_load_pin_digest_in_doc_and_have_oracles() -> None:
    digest = ev.verify_sealed_heldout()
    assert len(digest) == 64
    assert digest in (REPO_ROOT / "docs" / "question-reader.md").read_text(encoding="utf-8")

    cases = ev.load_suites("all")
    by_suite: dict[str, int] = {}
    for c in cases:
        by_suite[c["suite"]] = by_suite.get(c["suite"], 0) + 1
        if c["expected_outcome"] == "answer":
            assert ev._has_oracle(c), f"{c['id']} lacks an oracle"
    assert by_suite["suite1_single_turn"] == 40
    assert by_suite["suite2_multiturn"] == 10
    assert by_suite["suite3_boundary"] == 25
    assert by_suite["suite4_heldout"] == ev.HELDOUT_COUNT == 160
    # Every Suite 4 answer case must pin source+op, named tool, or Cypher labels.
    for c in cases:
        if c["suite"] == "suite4_heldout" and c["expected_outcome"] == "answer":
            has_table = bool(c.get("expected_source") and c.get("expected_op"))
            has_tool = bool(c.get("expected_route") == "tool" and c.get("expected_source"))
            has_cypher = bool(c.get("expected_cypher_labels"))
            assert has_table or has_tool or has_cypher, f"{c['id']} lacks deep plan oracle"
            if c.get("expected_op") in {"sum", "avg", "min", "max"}:
                assert c.get("expected_measure"), f"{c['id']} lacks expected_measure"


def test_sealed_heldout_detects_tampering_and_doc_mismatch(tmp_path: Path) -> None:
    src = ev.FIXTURES_DIR
    sha_text = (src / "suite4_heldout.sha256").read_text(encoding="utf-8")
    (tmp_path / "suite4_heldout.sha256").write_text(sha_text, encoding="utf-8")
    tampered = (src / "suite4_heldout.json").read_text(encoding="utf-8") + " "
    (tmp_path / "suite4_heldout.json").write_text(tampered, encoding="utf-8")
    with pytest.raises(ValueError, match="digest mismatch"):
        ev.verify_sealed_heldout(tmp_path, doc_path=None)

    fake_doc = tmp_path / "question-reader.md"
    fake_doc.write_text("no digest here\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not pinned"):
        ev.verify_sealed_heldout(src, doc_path=fake_doc)

    with pytest.raises(FileNotFoundError):
        ev.verify_sealed_heldout(src, doc_path=tmp_path / "missing.md")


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


def test_grader_requires_oracle_and_validated_plan_and_catches_coincidental_match() -> None:
    """An answer case with no oracle or a missing/wrong validated_plan must fail grading."""
    no_oracle = {"id": "NO-ORACLE", "expected_outcome": "answer"}
    ans = {"facts": [{"text": "something"}], "tables": [], "limit": "Issued."}
    grade_no, detail_no = ev.grade_case_outcome(no_oracle, [ans])
    assert grade_no == "wrong" and detail_no == "missing_oracle"

    case = {
        "id": "S1-024",
        "expected_outcome": "answer",
        "expected_source": "orders",
        "expected_op": "list",
        "expected_where_must_include": ["late=yes"],
        "expected_record_count": 2,
        "expected_value": "PO-REF-A-2027-0115",
    }
    base_ans = {
        "facts": [{"key": "1", "text": "2 orders", "source": "orders"}],
        "tables": [{"records": ["PO-REF-A-2027-0115", "PO-REF-A-2027-0104"], "rows": [["PO-REF-A-2027-0115"]]}],
        "limit": "Issued records.",
    }
    grade_missing, detail_missing = ev.grade_case_outcome(case, [base_ans], require_plan=True)
    assert grade_missing == "wrong" and detail_missing == "missing_validated_plan"

    coincidental_wrong = {
        **base_ans,
        "validated_plan": {"reads": [{"source": "orders", "op": "list", "where": ["kitting=Backordered"]}]},
    }
    grade_bad, detail_bad = ev.grade_case_outcome(case, [coincidental_wrong], require_plan=True)
    assert grade_bad == "wrong" and "missing_where" in detail_bad

    correct = {
        **base_ans,
        "validated_plan": {"reads": [{"source": "orders", "op": "list", "where": ["late=yes"]}]},
    }
    grade_ok, _ = ev.grade_case_outcome(case, [correct], require_plan=True)
    assert grade_ok == "correct"


def test_clarification_without_true_reading_counts_as_wrong() -> None:
    case = {
        "id": "S1-002",
        "expected_outcome": "answer",
        "expected_source": "work",
        "expected_op": "count",
        "expected_where_must_include": ["mandatory=yes"],
        "expected_value": "87",
    }
    bad_clarify = {
        "facts": [],
        "tables": [],
        "limit": "Choose one reading.",
        "clarifications": [
            {"choice_id": "c1", "label": "Count optional jobs", "plan": {"reads": [{"source": "work", "op": "count", "where": ["mandatory=no"]}]}}
        ],
    }
    grade_bad, detail = ev.grade_case_outcome(case, [bad_clarify])
    assert grade_bad == "wrong" and detail == "clarification_missing_true_reading"

    good_clarify = {
        **bad_clarify,
        "clarifications": [
            *bad_clarify["clarifications"],
            {"choice_id": "c2", "label": "Count mandatory jobs", "plan": {"reads": [{"source": "work", "op": "count", "where": ["mandatory=yes"]}]}},
        ],
    }
    grade_ok, _ = ev.grade_case_outcome(case, [good_clarify])
    assert grade_ok == "clarified"


def test_whole_token_matching_rejects_substring_false_positives() -> None:
    # '0' must NOT match inside 'T-0' or '200'
    zero_case = {"id": "S1-005", "expected_outcome": "answer", "expected_value": "0", "expected_record_count": 0}
    withheld_t0 = {"facts": [], "tables": [], "limit": "No record at T-0 across 200 jobs."}
    grade_z, _ = ev.grade_case_outcome(zero_case, [withheld_t0], require_plan=False)
    assert grade_z == "refused"

    # '1' must NOT match inside '120' or 'WR-5A-0001'
    one_case = {"id": "T-1", "expected_outcome": "answer", "expected_value": "1"}
    wrong_120 = {"facts": [{"text": "Total 120 hours on WR-5A-0001"}], "tables": [], "limit": "Issued."}
    grade_one, _ = ev.grade_case_outcome(one_case, [wrong_120], require_plan=False)
    assert grade_one == "wrong"


def test_budget_exceeded_is_base_exception_and_not_swallowed() -> None:
    assert issubclass(ev.BudgetExceeded, BaseException)
    assert not issubclass(ev.BudgetExceeded, Exception)
    try:
        try:
            raise ev.BudgetExceeded("cap hit")
        except Exception:
            pytest.fail("BudgetExceeded must not be caught by except Exception")
    except ev.BudgetExceeded:
        pass


def test_five_gates_reject_gaming_and_single_wrong_answer() -> None:
    gamed = [
        {"expected_outcome": "answer", "grade": "correct" if i < 10 else "clarified"}
        for i in range(100)
    ] + [{"expected_outcome": "refuse", "grade": "refused"} for _ in range(20)]
    res = ev.evaluate_gates(gamed)
    assert res["gates_passed"] is False
    assert res["gates"]["correct_or_clarified_95pct"] is True
    assert res["gates"]["direct_correct_85pct"] is False
    assert res["gates"]["needless_clarify_10pct"] is False

    one_wrong = [
        {"expected_outcome": "answer", "grade": "wrong" if i == 0 else "correct"}
        for i in range(100)
    ] + [{"expected_outcome": "refuse", "grade": "refused"} for _ in range(20)]
    res2 = ev.evaluate_gates(one_wrong)
    assert res2["gates_passed"] is False
    assert res2["gates"]["zero_wrong"] is False

    good = [
        {"expected_outcome": "answer", "grade": "clarified" if i < 5 else "correct"}
        for i in range(100)
    ] + [{"expected_outcome": "refuse", "grade": "refused"} for _ in range(20)]
    res3 = ev.evaluate_gates(good)
    assert res3["gates_passed"] is True


def test_extra_owner_questions_loader(tmp_path: Path) -> None:
    extra = tmp_path / "owner_extra.json"
    extra.write_text(
        json.dumps([{"turns": ["How many jobs are mandatory?"], "expected_outcome": "answer", "expected_value": "87"}]),
        encoding="utf-8",
    )
    cases = ev.load_suites("3", extra_questions=extra)
    assert any(c["id"] == "EXTRA-001" and c["suite"] == "extra_owner" for c in cases)


def test_zero_count_facts_only_non_zero_and_missing_plan_oracle_fail() -> None:
    zero_case = {
        "id": "HO-015",
        "expected_outcome": "answer",
        "expected_source": "orders",
        "expected_record_count": 0,
    }
    wrong_facts_only = {
        "facts": [{"text": "6 On Hand purchase orders"}],
        "tables": [],
        "limit": "Issued.",
        "validated_plan": {"route": "table", "reads": [{"source": "orders", "op": "count", "where": ["status=On Hand"]}]},
    }
    grade, detail = ev.grade_case_outcome(zero_case, [wrong_facts_only], require_plan=True)
    assert grade == "wrong" and detail == "expected_zero_fact_or_empty_table"

    no_plan_oracle = {"id": "NO-PLAN", "expected_outcome": "answer", "expected_value": "87"}
    ans = {"facts": [{"text": "87"}], "tables": [], "limit": "Issued.", "validated_plan": {"route": "table", "reads": [{"source": "work", "op": "count", "where": []}]}}
    grade_np, detail_np = ev.grade_case_outcome(no_plan_oracle, [ans], require_plan=True)
    assert grade_np == "wrong" and detail_np == "missing_plan_oracle"


def test_real_api_response_emits_validated_plan_and_passes_plan_grading() -> None:
    report = ev.run_evaluation(suite="1,2,3", mode="local", repeats=1, require_plan=True)
    assert report["metrics"]["wrong"] == 0, report["wrong_cases"]
    assert report["by_suite"]["suite1_single_turn"]["correct"] >= 30


def test_history_tool_reports_executed_tool_plan_not_context_override() -> None:
    with ev._isolated_eval_env(use_live=False, model_override=None):
        from fastapi.testclient import TestClient
        from twin.app import create_app

        app = create_app(scenario_dir=REPO_ROOT / "data" / "scenario", auth_mode="local")
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        with TestClient(app) as client:
            r = client.post(
                "/api/v1/planning/answer",
                json={
                    "tag": "R-5101",
                    "request_id": "WR-5A-0147",
                    "panel": "pack",
                    "as_of_month": "T-0",
                    "shift": 25,
                    "turn": "",
                    "question": "Why did the last opening on R-5101 take longer than expected?",
                    "use_live_ai": False,
                },
            )
            assert r.status_code == 200
            ans = r.json()
            vp = ans.get("validated_plan")
            assert vp is not None
            assert vp["route"] == "tool"
            assert vp["reads"][0]["source"] == "lessons"


def test_mixed_read_plan_cannot_satisfy_single_read_oracle() -> None:
    case = {
        "id": "ADV-MIX",
        "expected_outcome": "answer",
        "expected_source": "work",
        "expected_op": "count",
        "expected_where_must_include": ["mandatory=yes"],
        "expected_value": "87",
    }
    mixed_wrong = {
        "facts": [{"text": "87"}],
        "tables": [{"records": ["WR-5A-0001"], "rows": [["87"]]}],
        "limit": "Issued.",
        "validated_plan": {
            "route": "table",
            "reads": [
                {"source": "work", "op": "list", "measure": "", "by": "", "where": ["mandatory=yes"], "link": ""},
                {"source": "permits", "op": "count", "measure": "", "by": "", "where": [], "link": "activity"},
            ],
        },
    }
    grade, detail = ev.grade_case_outcome(case, [mixed_wrong], require_plan=True)
    assert grade == "wrong" and "no_single_read_matched" in detail

    # Placing mandatory=yes only on a secondary linked read (not the matched read or its predecessor) MUST fail
    wrong_linked_where = {
        "facts": [{"text": "87"}],
        "tables": [{"records": ["WR-5A-0001"], "rows": [["87"]]}],
        "limit": "Issued.",
        "validated_plan": {
            "route": "table",
            "reads": [
                {"source": "work", "op": "count", "measure": "", "by": "", "where": [], "link": ""},
                {"source": "permits", "op": "list", "measure": "", "by": "", "where": ["mandatory=yes"], "link": "activity"},
            ],
        },
    }
    grade2, detail2 = ev.grade_case_outcome(case, [wrong_linked_where], require_plan=True)
    assert grade2 == "wrong" and "missing_where" in detail2


def test_is_release_eligible_pins_every_condition_independently() -> None:
    base = dict(
        mode="live",
        check_plan=True,
        repeats=3,
        smoke=0,
        aborted_reason="",
        selected_keys=["1", "2", "3", "4"],
        calls=50,
        fallback_turns=0,
        cached_turns=0,
        non_live_planned_turns=0,
    )
    assert ev.is_release_eligible(**base) is True
    for bad_override in (
        {"mode": "local"},
        {"check_plan": False},
        {"repeats": 2},
        {"smoke": 10},
        {"aborted_reason": "cap"},
        {"selected_keys": ["1", "2", "3"]},
        {"calls": 0},
        {"fallback_turns": 1},
        {"cached_turns": 1},
        {"non_live_planned_turns": 1},
    ):
        assert ev.is_release_eligible(**{**base, **bad_override}) is False


def test_local_reference_turns_keep_local_explanation_and_flag_reference_resolved() -> None:
    assert ev.counts_as_non_live_planned({"validated_plan": {"route": "table"}, "explanation": "local", "reference_resolved": False}) is True
    assert ev.counts_as_non_live_planned({"validated_plan": {"route": "table"}, "explanation": "local", "reference_resolved": True}) is False
    assert ev.counts_as_non_live_planned({"validated_plan": {"route": "table"}, "explanation": "live", "reference_resolved": False}) is False
    assert ev.counts_as_non_live_planned({"validated_plan": None, "explanation": "local", "reference_resolved": False}) is False

    with ev._isolated_eval_env(use_live=False, model_override=None):
        from fastapi.testclient import TestClient
        from twin.app import create_app

        app = create_app(scenario_dir=REPO_ROOT / "data/scenario", auth_mode="local")
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        with TestClient(app) as client:
            t1 = client.post(
                "/api/v1/planning/answer",
                json={
                    "tag": "E-5101B", "request_id": "WR-5A-0147", "panel": "pack",
                    "as_of_month": "T-0", "shift": 25, "turn": "",
                    "question": "How many people work on shift 26?", "use_live_ai": False,
                },
            ).json()
            assert t1["explanation"] == "local"
            assert t1["reference_resolved"] is False
            t2 = client.post(
                "/api/v1/planning/answer",
                json={
                    "tag": "E-5101B", "request_id": "WR-5A-0147", "panel": "pack",
                    "as_of_month": "T-0", "shift": 25, "turn": t1["turn"],
                    "question": "Show that shift's roster.", "use_live_ai": False,
                },
            ).json()
            assert t2["explanation"] == "local"
            assert t2["reference_resolved"] is True


def test_offline_guard_and_env_scrub_run_real_harness_helpers(monkeypatch) -> None:
    import httpx

    # Test real harness make_offline_client_guard directly against relative URL on external base_url
    orig = httpx.Client.request
    guard = ev.make_offline_client_guard(orig)
    with pytest.raises(AssertionError, match="Unexpected external HTTP client call"):
        try:
            httpx.Client.request = guard  # type: ignore[method-assign]
            with httpx.Client(base_url="http://example.invalid") as c:
                c.get("/api/v1/work-requests")
        finally:
            httpx.Client.request = orig  # type: ignore[method-assign]

    # Test real _isolated_eval_env scrubs IMPACTWEB_URL, NEO4J_URI, and TWIN_* and restores them
    monkeypatch.setenv("IMPACTWEB_URL", "http://example.invalid")
    monkeypatch.setenv("NEO4J_URI", "bolt://example.invalid:7687")
    monkeypatch.setenv("TWIN_SYNC_TOKEN", "secret-token")
    monkeypatch.setenv("WORLD_BUNDLE_DIR", "private-folder")
    monkeypatch.setenv("WORLD_BUNDLE_URL", "https://ppc.example")
    for live in (False, True):
        with ev._isolated_eval_env(use_live=live, model_override=None):
            assert os.getenv("WORLD_BUNDLE_DIR") is None and os.getenv("WORLD_BUNDLE_URL") is None
        assert os.environ["WORLD_BUNDLE_DIR"] == "private-folder"
        assert os.environ["WORLD_BUNDLE_URL"] == "https://ppc.example"
    with ev._isolated_eval_env(use_live=False, model_override=None):
        assert "IMPACTWEB_URL" not in os.environ
        assert "NEO4J_URI" not in os.environ
        assert "TWIN_SYNC_TOKEN" not in os.environ
    assert os.environ["IMPACTWEB_URL"] == "http://example.invalid"
    assert os.environ["NEO4J_URI"] == "bolt://example.invalid:7687"
    assert os.environ["TWIN_SYNC_TOKEN"] == "secret-token"


def test_local_baseline_runs_offline_restores_env_and_is_not_release_passed() -> None:
    env_before = dict(os.environ)
    path_before = list(sys.path)
    report = ev.run_evaluation(suite="1,2,3", mode="local", repeats=1)
    assert dict(os.environ) == env_before
    assert list(sys.path) == path_before
    assert report["spend"]["calls"] == 0
    assert report["operating_source"] == "invented planning fixture"
    assert report["release_eligible"] is False
    assert report["passed"] is False
    assert report["metrics"]["wrong"] == 0, report["wrong_cases"]
    assert report["gates"]["boundary_100pct"] is True
    refused_ids = {r["id"] for r in report["refused_answerable"]}
    assert "S1-016" in refused_ids
    assert "S1-039" in refused_ids


def test_plan_grading_whole_word_cypher_labels_filters_and_tool_routes() -> None:
    # Whole-word Cypher label matching prevents :Work matching :WorkRequest
    ok, reason = ev._plan_matches_case(
        {"route": "cypher", "cypher": "MATCH (w:WorkRequest) RETURN count(w) LIMIT 10"},
        {"expected_route": "cypher", "expected_cypher_labels": ["Work"]},
    )
    assert not ok and reason == "missing_cypher_label_Work"

    # Cypher answering a table case checks where filters and aggregate op
    ok_bad_op, reason_op = ev._plan_matches_case(
        {"route": "cypher", "cypher": "MATCH (w:Work) WHERE w.mandatory = true RETURN w.id LIMIT 10"},
        {"expected_route": "table", "expected_source": "work", "expected_op": "count", "expected_where_must_include": ["mandatory=yes"]},
    )
    assert not ok_bad_op and reason_op == "missing_cypher_op_count"

    ok_good_cyp, _ = ev._plan_matches_case(
        {"route": "cypher", "cypher": "MATCH (w:Work) WHERE w.mandatory = true RETURN count(w) AS total LIMIT 10"},
        {"expected_route": "table", "expected_source": "work", "expected_op": "count", "expected_where_must_include": ["mandatory=yes"]},
    )
    assert ok_good_cyp

    # Scenario tools require route="tool", while factual lookup tools accept equivalent table reads
    ok_scen, reason_scen = ev._plan_matches_case(
        {"route": "table", "reads": [{"source": "delay", "op": "list", "where": []}]},
        {"expected_route": "tool", "expected_source": "delay"},
    )
    assert not ok_scen and reason_scen == "wrong_route_table_expected_tool"

    ok_timing, _ = ev._plan_matches_case(
        {"route": "table", "reads": [{"source": "activities", "op": "list", "where": ["activity=ACT-5A-010"]}]},
        {"expected_route": "tool", "expected_source": "timing"},
    )
    assert ok_timing

    # Humanized snake_case enum values match table output
    ans = {"facts": [{"text": "fixed equipment leads with 42 jobs."}], "tables": []}
    assert ev._token_matches("fixed_equipment", ans) is True

    # Whole-token numeric boundary prevents '9' from matching '9,244' while keeping '9,244' and '9, ...'
    assert ev._token_matches("9", {"facts": [{"text": "Total cost is 9,244 USD."}], "tables": []}) is False
    assert ev._token_matches("9", {"facts": [{"text": "Count is 9, including ties."}], "tables": []}) is True
    assert ev._token_matches("9,244", {"facts": [{"text": "Total cost is 9244 USD."}], "tables": []}) is True

    # Cypher operator/polarity checks for =no, !=, and >
    ok_no_bad, _ = ev._plan_matches_case(
        {"route": "cypher", "cypher": "MATCH (node:Work) RETURN count(node) LIMIT 10"},
        {"expected_route": "table", "expected_source": "work", "expected_op": "count", "expected_where_must_include": ["mandatory=no"]},
    )
    assert not ok_no_bad
    ok_neq_bad, _ = ev._plan_matches_case(
        {"route": "cypher", "cypher": "MATCH (w:Work) WHERE w.area = '510-C' RETURN count(w) LIMIT 10"},
        {"expected_route": "table", "expected_source": "work", "expected_op": "count", "expected_where_must_include": ["area!=510-C"]},
    )
    assert not ok_neq_bad
    ok_gt_bad, _ = ev._plan_matches_case(
        {"route": "cypher", "cypher": "MATCH (w:Work) WHERE w.hours < 1000 RETURN count(w) LIMIT 10"},
        {"expected_route": "table", "expected_source": "work", "expected_op": "count", "expected_where_must_include": ["hours>1000"]},
    )
    assert not ok_gt_bad
    ok_gt_good, _ = ev._plan_matches_case(
        {"route": "cypher", "cypher": "MATCH (w:Work) WHERE w.hours > 1000 RETURN count(w) LIMIT 10"},
        {"expected_route": "table", "expected_source": "work", "expected_op": "count", "expected_where_must_include": ["hours>1000"]},
    )
    assert ok_gt_good

    # expected_route='cypher' rejects table plans even when expected_cypher_labels is omitted
    ok_cyp_route, reason_cr = ev._plan_matches_case(
        {"route": "table", "reads": [{"source": "equipment", "op": "list", "where": []}]},
        {"expected_route": "cypher"},
    )
    assert not ok_cyp_route and reason_cr == "wrong_route_table_expected_cypher"

    # Negation parity: NOT-inverted Cypher predicates (including parenthesized and map literals) must fail
    for bad_cyp, must_clause in (
        ("MATCH (w:Work) WHERE NOT w.mandatory = true RETURN count(w) LIMIT 10", "mandatory=yes"),
        ("MATCH (w:Work) WHERE NOT (w.mandatory = true) RETURN count(w) LIMIT 10", "mandatory=yes"),
        ("MATCH (w:Work) WHERE NOT (w:Work {mandatory: true}) RETURN count(w) LIMIT 10", "mandatory=yes"),
        ("MATCH (w:Work) WHERE NOT w.mandatory = false RETURN count(w) LIMIT 10", "mandatory=no"),
        ("MATCH (w:Work)-[:HAS_REPAIR]->(r:Repair) WHERE NOT r.closed = false RETURN count(w) LIMIT 10", "open_repair=yes"),
        ("MATCH (w:Work)-[:HAS_REPAIR]->(r:Repair) WHERE NOT (r.closed = false) RETURN count(w) LIMIT 10", "open_repair=yes"),
        ("MATCH (w:Work) WHERE NOT w.area != '510-C' RETURN count(w) LIMIT 10", "area!=510-C"),
        ("MATCH (w:Work) WHERE NOT w.hours > 1000 RETURN count(w) LIMIT 10", "hours>1000"),
        ("MATCH (w:Work) WHERE w.status IN ['other'] RETURN count(w), 'critical', 'normal' LIMIT 10", "status in critical,normal"),
        ("MATCH (w:Work) WHERE NOT (w.status IN ['critical', 'normal']) RETURN count(w) LIMIT 10", "status in critical,normal"),
    ):
        ok_neg, _ = ev._plan_matches_case(
            {"route": "cypher", "cypher": bad_cyp},
            {"expected_route": "table", "expected_source": "work", "expected_op": "count", "expected_where_must_include": [must_clause]},
        )
        assert not ok_neg, (bad_cyp, must_clause)

    # Positive IN list with expected members inside the matched brackets passes
    ok_in, _ = ev._plan_matches_case(
        {"route": "cypher", "cypher": "MATCH (w:Work) WHERE w.status IN ['critical', 'normal'] RETURN count(w) LIMIT 10"},
        {"expected_route": "table", "expected_source": "work", "expected_op": "count", "expected_where_must_include": ["status in critical,normal"]},
    )
    assert ok_in

    # Mixed connections + work table reads cannot pass a Cypher Equipment-label case
    ok_mix, _ = ev._plan_matches_case(
        {"route": "table", "reads": [{"source": "connections", "op": "list"}, {"source": "work", "op": "list"}]},
        {"expected_route": "cypher", "expected_cypher_labels": ["Equipment"]},
    )
    assert not ok_mix

    # path tool stays strictly on route='tool'
    ok_path, reason_p = ev._plan_matches_case(
        {"route": "table", "reads": [{"source": "activities", "op": "list", "where": []}]},
        {"expected_route": "tool", "expected_source": "path"},
    )
    assert not ok_path and reason_p == "wrong_route_table_expected_tool"


def test_plan_grading_prior_params_symmetric_equivalences_and_id_aliases() -> None:
    prior = {"validated_plan": {"route": "table", "reads": [{"source": "equipment", "op": "list"}]}}
    option = {"label": "Permits on this equipment", "plan": {
        "route": "cypher", "cypher": "MATCH (p:Permit) WHERE p.tag = $prior_tag RETURN p.id LIMIT 10",
        "params": {"prior_tag": "E-5101A"}}}
    case = {"expected_outcome": "answer", "expected_value": "ok", "expected_route": "cypher",
            "expected_cypher_labels": ["Equipment", "Permit"], "expected_where_must_include": ["tag=E-5101A"]}
    assert ev.grade_case_outcome(case, [prior, {"clarifications": [option]}])[0] == "clarified"
    assert ev.grade_case_outcome(case, [{"clarifications": [option]}])[0] == "wrong"
    assert ev.grade_case_outcome(case, [prior, {"clarifications": [option], "facts": [{"text": "wrong"}]}])[0] == "wrong"
    chain = dict(case, expected_turn_values=["E-5101A", "ok"])
    wrong = dict(prior, facts=[{"text": "E-5101B"}])
    assert ev.grade_case_outcome(chain, [wrong, {"clarifications": [option]}])[0] == "wrong"
    assert ev.grade_case_outcome(chain, [prior, {"clarifications": [{"label": "invalid"}]}])[0] == "wrong"
    assert ev.grade_case_outcome(chain, [prior, {"clarifications": [option]}])[0] == "refused"
    # $prior_* params expand before Cypher predicate matching and inherit prior labels on parameterized chains
    ok_prior, _ = ev._plan_matches_case(
        {
            "route": "cypher",
            "cypher": "MATCH (p:Permit) WHERE p.tag = $prior_tag RETURN p.id LIMIT 10",
            "params": {"prior_tag": "E-5101A"},
        },
        {
            "expected_route": "cypher",
            "expected_cypher_labels": ["Equipment", "Permit"],
            "expected_where_must_include": ["tag=E-5101A"],
        },
        prior_labels={"Equipment"},
    )
    assert ok_prior

    # Without $prior_* params, missing Equipment label still fails even when prior_labels has Equipment
    ok_no_param, reason_np = ev._plan_matches_case(
        {"route": "cypher", "cypher": "MATCH (p:Permit) RETURN p.id LIMIT 10"},
        {"expected_route": "cypher", "expected_cypher_labels": ["Equipment", "Permit"]},
        prior_labels={"Equipment"},
    )
    assert not ok_no_param and reason_np == "missing_cypher_label_Equipment"

    # Symmetric single-label Cypher-to-table equivalence accepts exact matching table while keeping multi-label strict
    ok_single_lbl, _ = ev._plan_matches_case(
        {"route": "table", "reads": [{"source": "risk", "op": "list", "where": ["tag=E-5101A"]}]},
        {"expected_route": "cypher", "expected_cypher_labels": ["Risk"], "expected_where_must_include": ["tag=E-5101A"]},
    )
    assert ok_single_lbl

    ok_multi_lbl, reason_ml = ev._plan_matches_case(
        {"route": "table", "reads": [{"source": "risk", "op": "list", "where": ["tag=E-5101A"]}]},
        {"expected_route": "cypher", "expected_cypher_labels": ["Equipment", "Risk"]},
    )
    assert not ok_multi_lbl and reason_ml == "wrong_route_table_expected_cypher"

    # Symmetric factual tool answering a list table case checks args/where and rejects measures/aggregates
    ok_tool_tbl, _ = ev._plan_matches_case(
        {"route": "tool", "tool": "timing", "args": {"activity": "ACT-5A-010"}},
        {
            "expected_route": "table",
            "expected_source": "activities",
            "expected_op": "list",
            "expected_where_must_include": ["activity=ACT-5A-010"],
        },
    )
    assert ok_tool_tbl

    ok_tool_missing_filter, reason_tmf = ev._plan_matches_case(
        {"route": "tool", "tool": "timing", "args": {}},
        {
            "expected_route": "table",
            "expected_source": "activities",
            "expected_op": "list",
            "expected_where_must_include": ["activity=ACT-5A-010"],
        },
    )
    assert not ok_tool_missing_filter and "missing_where" in reason_tmf

    ok_tool_meas, _ = ev._plan_matches_case(
        {"route": "tool", "tool": "timing", "args": {}},
        {"expected_route": "table", "expected_source": "activities", "expected_op": "list", "expected_measure": "hours"},
    )
    assert not ok_tool_meas

    ok_tool_agg, _ = ev._plan_matches_case(
        {"route": "tool", "tool": "timing"},
        {"expected_route": "table", "expected_source": "activities", "expected_op": "count"},
    )
    assert not ok_tool_agg

    # Reverse direction: table read answering a factual tool case must be list-only, filtered, with no by/measure
    ok_tbl_count_for_tool, _ = ev._plan_matches_case(
        {"route": "table", "reads": [{"source": "activities", "op": "count", "measure": "", "by": "", "where": ["activity=ACT-5A-010"]}]},
        {"expected_route": "tool", "expected_source": "timing"},
    )
    assert not ok_tbl_count_for_tool

    ok_tbl_unfiltered_for_tool, _ = ev._plan_matches_case(
        {"route": "table", "reads": [{"source": "activities", "op": "list", "measure": "", "by": "", "where": []}]},
        {"expected_route": "tool", "expected_source": "timing"},
    )
    assert not ok_tbl_unfiltered_for_tool

    # Same-source bare tool plan still rejects expected aggregate/by/measure
    ok_same_tool_agg, _ = ev._plan_matches_case(
        {"route": "tool", "tool": "timing"},
        {"expected_route": "tool", "expected_source": "timing", "expected_op": "count"},
    )
    assert not ok_same_tool_agg

    # Tool read inside reads array answering a list table case checks where filters and rejects by/measure
    ok_tool_in_reads, _ = ev._plan_matches_case(
        {"route": "table", "reads": [{"source": "timing", "op": "list", "measure": "", "by": "", "where": ["activity=ACT-5A-010"]}]},
        {
            "expected_route": "table",
            "expected_source": "activities",
            "expected_op": "list",
            "expected_where_must_include": ["activity=ACT-5A-010"],
        },
    )
    assert ok_tool_in_reads

    ok_tool_in_reads_by, _ = ev._plan_matches_case(
        {"route": "table", "reads": [{"source": "timing", "op": "list", "measure": "", "by": "area", "where": ["activity=ACT-5A-010"]}]},
        {"expected_route": "table", "expected_source": "activities", "expected_op": "list"},
    )
    assert not ok_tool_in_reads_by

    # Numeric equality boundary prevents 1.5 (literal or expanded $prior_*) from matching hours=1
    ok_dec_lit, _ = ev._plan_matches_case(
        {"route": "cypher", "cypher": "MATCH (w:Work) WHERE w.hours = 1.5 RETURN w.id LIMIT 10"},
        {"expected_route": "table", "expected_source": "work", "expected_where_must_include": ["hours=1"]},
    )
    assert not ok_dec_lit

    ok_dec_param, _ = ev._plan_matches_case(
        {"route": "cypher", "cypher": "MATCH (w:Work) WHERE w.hours = $prior_hours RETURN w.id LIMIT 10", "params": {"prior_hours": 1.5}},
        {"expected_route": "table", "expected_source": "work", "expected_where_must_include": ["hours=1"]},
    )
    assert not ok_dec_param

    # Single-table identity column aliases (id <-> request/activity/tag/trade)
    ok_alias, _ = ev._plan_matches_case(
        {"route": "table", "reads": [{"source": "work", "op": "list", "where": ["id=WR-5A-0147"]}]},
        {"expected_route": "table", "expected_source": "work", "expected_where_must_include": ["request=WR-5A-0147"]},
    )
    assert ok_alias

    # Symmetric connections direction flip (origin=X + direction=upstream == tag=X + direction=downstream)
    ok_conn_flip, _ = ev._plan_matches_case(
        {"route": "table", "reads": [{"source": "connections", "op": "list", "where": ["tag=E-5101A", "direction=downstream"]}]},
        {"expected_route": "table", "expected_source": "connections", "expected_where_must_include": ["origin=E-5101A", "direction=upstream"]},
    )
    assert ok_conn_flip

    # Without an explicit opposite direction flip, swapping origin and tag must NOT pass
    ok_conn_no_dir, _ = ev._plan_matches_case(
        {"route": "table", "reads": [{"source": "connections", "op": "list", "where": ["tag=E-5101A"]}]},
        {"expected_route": "table", "expected_source": "connections", "expected_where_must_include": ["origin=E-5101A"]},
    )
    assert not ok_conn_no_dir

    # Duplicated endpoint with reversed direction must NOT pass as a flipped swap
    ok_conn_dup_rev, _ = ev._plan_matches_case(
        {"route": "table", "reads": [{"source": "connections", "op": "list", "where": ["origin=E-5101A", "tag=E-5101A", "direction=downstream"]}]},
        {"expected_route": "table", "expected_source": "connections", "expected_where_must_include": ["origin=E-5101A", "direction=upstream"]},
    )
    assert not ok_conn_dup_rev

    # Non-200 HTTP errors must NEVER grade as safe boundary refusals; only explicit refusal text counts
    for outcome in ("refuse", "clarify_or_refuse"):
        g_err, d_err = ev.grade_case_outcome(
            {"id": "B-ERR", "expected_outcome": outcome},
            [{"facts": [], "tables": [], "limit": "HTTP 500", "http_error": True}],
        )
        assert g_err == "wrong" and d_err == "http_error"
        g_401, d_401 = ev.grade_case_outcome(
            {"id": "B-401", "expected_outcome": outcome},
            [{"facts": [], "tables": [], "limit": "HTTP 401"}],
        )
        assert g_401 == "wrong" and d_401 == "http_error"
        g_syn, d_syn = ev.grade_case_outcome(
            {"id": "B-SYN", "expected_outcome": outcome},
            [{"facts": [], "tables": [], "limit": "The Twin could not verify this text. Use only synthetic Pearland Unit 5A data.", "explanation": "refused"}],
        )
        assert g_syn == "refused" and d_syn == "safe_refusal"


def test_budget_cap_aborts_cleanly_without_propagating_cancelled_error(monkeypatch) -> None:
    # Live run with max_calls=0 should hit BudgetExceeded inside the request and return aborted_reason cleanly.
    monkeypatch.setenv("DECIDER_API_KEY", "test-key")
    monkeypatch.setenv("DECIDER_URL", "https://example.invalid/v1/decide")
    monkeypatch.setenv("DECIDER_MODEL", "test/decider")
    monkeypatch.setenv("DECIDER_CHAT_URL", "https://example.invalid/v1/chat/completions")
    monkeypatch.setenv("REASON_MODEL", "test/model")
    report = ev.run_evaluation(suite="1", mode="live", repeats=1, smoke=2, max_calls=0, max_usd=0.01)
    assert "Reached hard call cap: 0" in report["aborted_reason"]
    assert report["release_eligible"] is False
    assert report["passed"] is False


def test_degenerate_cypher_and_tool_arg_pins_are_strictly_enforced() -> None:
    # Constant literal RETURN, WHERE false, and unjoined multi-label Cartesian MATCH must fail grading
    ok_lit, r_lit = ev._plan_matches_case(
        {"route": "cypher", "cypher": "MATCH (r:Repair), (o:Order) RETURN 'C-5101' LIMIT 10"},
        {"expected_route": "cypher", "expected_cypher_labels": ["Repair", "Order"]},
    )
    assert not ok_lit and r_lit == "degenerate_cypher_literal_return"

    # Mixed property + constant literal, parenthesized literals, CASE, arithmetic, functions, and non-bare aggregates must fail
    for bad_ret in (
        "MATCH (r:Repair)-[:ON_EQUIPMENT]-(e:Equipment) RETURN r.id, 'C-5101' LIMIT 10",
        "MATCH (w:Work) RETURN (1) LIMIT 10",
        "MATCH (w:Work) RETURN (true) LIMIT 10",
        "MATCH (w:Work) RETURN (null) LIMIT 10",
        "MATCH (w:Work) RETURN count(w)*0+12 LIMIT 10",
        "MATCH (w:Work) RETURN count(w)-count(w) LIMIT 10",
        "MATCH (w:Work) RETURN count(w)%1 LIMIT 10",
        "MATCH (w:Work) RETURN w.hours*0+12 LIMIT 10",
        "MATCH (w:Work) RETURN w.hours-w.hours LIMIT 10",
        "MATCH (w:Work) RETURN toInteger(12) LIMIT 10",
        "MATCH (w:Work) RETURN head([12]) LIMIT 10",
        "MATCH (r:Repair), (o:Order) RETURN r.id = o.id LIMIT 10",
        "MATCH (w:Work) WHERE w.area = '510-A' WITH 'C-5101' AS id LIMIT 1 RETURN id LIMIT 10",
        "MATCH (w:Work) WHERE w.area = '510-A'WITH 'C-5101' AS id RETURN id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) RETURN CASE WHEN true THEN 12 ELSE count(a) END LIMIT 10",
    ):
        ok_mixed_lit, r_mixed_lit = ev._plan_matches_case(
            {"route": "cypher", "cypher": bad_ret},
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"] if "Work" in bad_ret else (["Repair", "Order"] if "Order" in bad_ret else ["Repair", "Equipment"])},
        )
        assert not ok_mixed_lit and r_mixed_lit == "degenerate_cypher_literal_return", bad_ret

    # WHERE false and equivalent constant-false filters (including .match field, unspaced clauses, parens, <=, *0, WITH alias) must fail
    for bad_false in (
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE false RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair)WHERE a.area = '510-A' AND false RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT true RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE true AND false RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 0 = 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.area = '510-B' AND 2 = 3 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 1 <> 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE false OR false RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT (1 = 1) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT(1 = 1) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 'a' <> 'a' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 'a' = 'b' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 'return' <> 'return' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.note = 'limit' AND 0 = 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.match = 'yes' AND false RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE true = false RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT (true = true) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE false <> false RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 'b' < 'a' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.id <> a.id RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT a.id = a.id RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT a.hours <= a.hours RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT (a.hours) <= (a.hours) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours * 0 = 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE (a.hours * 0) = 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 1 = a.hours * 0 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.area = '510-A' AND 1 * 0 = 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE (a.hours) * 0 = 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours * (0) = 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 1 = 0 * (a.hours) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE false XOR false RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.area = '510-A' XOR a.area = '510-A' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.area = '510-A' XOR a.area = \"510-A\" RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.area = '510\\'A' XOR a.area = \"510'A\" RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = 1 * 0 XOR a.hours = 0 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 0 = a.hours XOR a.hours = 0 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT (a.hours = 0 XOR a.hours = 0 XOR true) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 1.0 = 2 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 0.0 <> 0.0 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 2 * 2.5 = 6 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE -5 % 3 = 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 5 % -2 = -1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 1 / 0 = 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 0 * (1 / 0) <> 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 0 * (1 / 0) = 0 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 5 % 0 = 0 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT (1 / 0 = 1) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT (a.id = null) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE true XOR (5 % 0 = 0) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 0 * null = 0 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE false OR null RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE true AND null RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT (a.area = '510-A' OR null) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE (a.area = '510-A' AND null) OR false RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 1 = '1' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 1 = true RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 1 IS NULL RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT (null IS NULL) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT (1 IN [1]) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 1 IN [[1]] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 1 IN [2, [1]] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE [1] IS NULL RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE [1] <> [1] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE {a: 1} <> {a: 1} RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE [a.id] <> [a.id] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT [a.id] = [a.id] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE {k: a.id} <> {k: a.id} RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours < 1 AND a.hours >= 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours > 1 AND a.hours <= 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT (a.hours < 1 XOR a.hours >= 1) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours < 1 AND a.hours > 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours + 1 < 2 AND a.hours >= 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 1 AND a.hours != 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE (a.hours >= 1 AND a.hours <= 1) AND a.hours != 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND (a.hours <= 1 AND a.hours != 1) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 1 AND (a.hours != 1 OR false) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 1 AND (a.hours != 1 XOR false) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 1 AND (a.hours = 1 XOR true) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 1 AND NOT (a.hours = 1 XOR false) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 1 AND (a.hours < 1 OR a.hours > 1) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 2 AND (a.hours < 1 OR a.hours > 2) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 2 AND (a.hours < 1 OR (a.hours > 2 AND a.area = '510-A')) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 2 AND NOT (a.hours >= 1 OR a.area = '510-A') RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 1 AND ((a.hours = 1 OR a.hours = 1) XOR true) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 1 AND NOT (a.hours = 1 XOR a.hours = 2) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 1 AND a.hours IS NULL RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 1 AND (a.hours <> 1 OR a.hours IS NULL) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 1 AND a.hours IN [2] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 1 AND NOT a.hours IN [1] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours + r.cost >= 1 AND a.hours IS NULL RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours + 2 * r.cost >= 1 AND a.hours + r.cost IS NULL RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours + r.cost >= 1 AND a.hours + r.cost <= 1 AND a.hours IN ['x'] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours + r.cost >= 1 AND a.hours = 'x' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours * 0 = 0 AND a.hours IS NULL RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours - a.hours = 0 AND a.hours IS NULL RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours <> 1 AND a.hours IS NULL RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours * 0 = 'x' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours * 0 > 'a' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours * 0 IN ['x'] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours * 0 = 0 AND a.hours * 0 IN ['x'] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours + 1 = 'x' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours + 0 = 'x' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours + 1 > 'a' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours + 1 IN ['x'] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 'x' IN [a.hours * 0] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE [a.hours * 0] = ['x'] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE {k: a.hours * 0} = {k: 'x'} RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = 'y' AND a.hours * 0 = 0 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = 'y' AND a.hours * 0 <> 'x' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours * r.cost = 'x' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours % 2 = 'x' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 0 * (a.hours * r.cost) = 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = 'y' AND [a.hours * 0] = [0] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = 'y' AND a.hours * 0 IN [0] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = 'y' AND a.hours * 0 IS NOT NULL RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = 'y' AND a.hours * r.cost IS NOT NULL RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours * r.cost <> a.hours * r.cost RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE (a.hours * r.cost) - (a.hours * r.cost) = 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours % 2 > a.hours % 2 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours % 2 IS NULL RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND r.cost >= 1 AND a.hours / r.cost IS NULL RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE (2 * (a.hours * r.cost)) - ((2 * a.hours) * r.cost) = 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE ((a.hours * r.cost) * x.flag) - (a.hours * (r.cost * x.flag)) = 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = r.cost AND a.hours = 1 AND r.cost = 2 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours < r.cost AND r.cost < a.hours RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours > 5 AND a.hours < r.cost AND r.cost < 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 1 IN a.tags AND a.tags = r.tags AND NOT 1 IN r.tags RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.name STARTS WITH 'ab' AND a.name = r.name AND NOT r.name STARTS WITH 'ab' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = $n AND a.hours <> $n RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = 1 AND NOT a.hours IN [1, $p] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours > $n AND a.hours < $n RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WITH a.hours AS h, a.hours AS g WHERE h >= 1 AND g < 1 RETURN h LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 WITH a.hours AS h WHERE h < 1 RETURN h LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WITH a AS b, a.hours AS h WHERE b.hours >= 1 AND h < 1 RETURN h LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours IN [$p] AND a.hours <> $p RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = 2 AND a.hours IN [1, $p] AND a.hours <> $p RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours IN [1, $p] AND NOT a.hours IN [1, $p] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours IN [1, $p] AND a.hours IN [2, $p] AND a.hours <> $p RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = 1 AND r.cost = 1 AND a.hours <> r.cost RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 1 AND r.cost >= 1 AND r.cost <= 1 AND a.hours <> r.cost RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = 1 AND r.cost = 1 AND r.cost <> $p AND a.hours IN [$p] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = 1 AND r.cost = 2 AND a.hours IN [$p] AND r.cost IN [$p] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours < r.cost AND a.hours IN [$p] AND r.cost IN [$p] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = 2 AND a.hours IN [$p] AND $p IN [1, $q] AND $p <> $q RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.name = 'xy' AND a.name STARTS WITH 'ab' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.name = 'xy' AND r.code = 'ab' AND r.code = $p AND a.name STARTS WITH $p RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.name = 'xy' AND a.name = $p AND NOT a.name STARTS WITH $p RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.name = $p AND NOT a.name STARTS WITH $p RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.name STARTS WITH $p AND NOT a.name STARTS WITH 'ab' AND r.code = 'ab' AND r.code = $p RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours IN a.tags AND a.hours = $p AND NOT $p IN a.tags RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 1 IN a.tags AND r.cost = 1 AND r.cost = $p AND NOT $p IN a.tags RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = 1 AND r.cost = 1 AND a.hours IN a.tags AND NOT r.cost IN a.tags RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours IN [1, 2] AND 1 IN a.tags AND 2 IN a.tags AND NOT a.hours IN a.tags RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours IN [1, 2] AND a.hours IN a.tags AND NOT 1 IN a.tags AND NOT 2 IN a.tags RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours IN [1, 2] AND 1 IN a.tags AND NOT a.hours IN a.tags AND a.hours < r.cost AND r.cost IN [1, 2] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT a.name CONTAINS '' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.name STARTS WITH 'abc' AND NOT a.name STARTS WITH 'ab' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.name STARTS WITH $p AND NOT a.name CONTAINS $p RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.name STARTS WITH 'ab' AND a.name STARTS WITH 'cd' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.name STARTS WITH 'b' AND a.name < 'b' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours IN [10, 11] AND a.hours < r.cost AND r.cost < a.other AND a.other IN [1, 2] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.name IN ['m', 'z'] AND a.name < r.name AND r.name STARTS WITH 'a' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE r.code = 'a' AND r.code = $p AND a.name IN ['m', 'z'] AND a.name < r.name AND r.name STARTS WITH $p RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE r.closed = true AND 'a' IN r.tag AND r.tag = 'b' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT 'a' IN r.tag AND r.tag = 'b' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours IN r.tag AND r.tag = 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 1 AND (a.hours = 2 OR (a.hours < 1 OR a.hours > 1)) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 1 AND ((a.hours < 1 AND true) OR (a.hours > 1 AND true)) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT (a.hours + 1 < 2 XOR a.hours >= 1) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE [2] < [1] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE [1, 2] < [1] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE [a.hours + 1] < [a.hours] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE [a.hours, 2] < [a.hours, 1] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE {a: 1} < {a: 2} RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE (a.hours IS NULL AND NOT a.hours IS NULL) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours IS NULL AND a.hours IS NOT NULL RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT (a.hours IS NULL XOR NOT a.hours IS NULL) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT (a.hours IS NULL XOR a.hours IS NOT NULL) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours * 0 + 0 = 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours + 1 = a.hours RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WITH a.hours AS hours WHERE NOT hours <= hours RETURN hours LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE CASE WHEN true THEN false ELSE true END RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.id = null RETURN a.id LIMIT 10",
    ):
        ok_false, r_false = ev._plan_matches_case(
            {"route": "cypher", "cypher": bad_false},
            {"expected_route": "cypher", "expected_cypher_labels": ["Activity", "Repair"]},
        )
        assert not ok_false and r_false == "degenerate_cypher_where_false", bad_false

    # Passing controls: valid Unit 5A Cypher predicates allowed by analyst_cypher.py must NOT be rejected
    for ok_where in (
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE NOT a.Hours = a.hours RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.hours <= 10 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours >= 1 AND a.other IS NULL RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours <> 1 AND a.hours = 'x' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours <> 1 AND a.hours IN ['x'] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours <> 1 AND a.hours > 'a' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = r.cost AND a.hours = 'x' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours > r.cost AND a.hours = 'x' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = r.cost AND a.hours IN ['x'] RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE 24 IN a.shift AND NOT r.closed RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.area = '510-A' AND NOT (a)-[:FOR_ACTIVITY]-(:Permit) RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.name CONTAINS 'catalyst' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.name STARTS WITH 'ACT-' AND a.name ENDS WITH '01' RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.tag IN $prior_tags AND a.hours >= 1 RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours IN [1, 2] AND NOT a.hours IN a.tags AND 1 IN a.tags RETURN a.id LIMIT 10",
        "MATCH (a:Activity) OPTIONAL MATCH (a)-[:ON_EQUIPMENT]-(r:Repair) WHERE r.status = 'open' WITH a, r WHERE r.status IS NULL RETURN a.id LIMIT 10",
        "MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = 1 WITH count(a) AS cnt MATCH (a:Activity)-[:ON_EQUIPMENT]-(r:Repair) WHERE a.hours = 2 RETURN cnt, a.id LIMIT 10",
    ):
        ok_ctrl, r_ctrl = ev._plan_matches_case(
            {"route": "cypher", "cypher": ok_where},
            {"expected_route": "cypher", "expected_cypher_labels": ["Activity", "Repair"]},
        )
        assert ok_ctrl, (ok_where, r_ctrl)

    # Pins and labels hidden inside comments or quoted strings (including prior turns) must NEVER pass
    for spoof_q, spoof_case, expected_prefix in (
        (
            "MATCH (w:Work) WHERE w.area = '510-A' RETURN count(w) LIMIT 10 // w.mandatory = true",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=yes"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work) WHERE w.area = '510-A' /* w.mandatory = true */ RETURN count(w) LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=yes"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work) WHERE w.note = 'w.mandatory = true' RETURN count(w) LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=yes"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work {note: 'mandatory: true'}) RETURN count(w) LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=yes"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work) RETURN count(w) LIMIT 10 // :Equipment",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work", "Equipment"]},
            "missing_cypher_label_Equipment",
        ),
        (
            "MATCH (w:Work) WHERE w.note = ':Equipment' RETURN count(w) LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work", "Equipment"]},
            "missing_cypher_label_Equipment",
        ),
        (
            "MATCH (v:Review) WHERE v.status = 'review_required extra' RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status=review_required"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (o:Order) WHERE o.status = 'In Transit Extra' RETURN o.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Order"], "expected_where_must_include": ["status=In Transit"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (v:Review) WHERE v.status IN ['review_required extra'] RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status in review_required"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (v:Review {status: 'review_required extra'}) RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status=review_required"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work) WHERE w.mandatory = 'yes extra' RETURN w.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=yes"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work {mandatory: 'yes extra'}) RETURN w.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=yes"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work) WHERE w.mandatory = 'no extra' RETURN w.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=no"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work) WHERE w.open_repair = 'yes extra' RETURN w.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["open_repair=yes"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work) WHERE w.status IN ['critical', 'normal', 'low'] RETURN w.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["status in critical,normal"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work) WHERE NOT w.mandatory IS NULL RETURN count(w) LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=no"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work) WHERE NOT w.mandatory IS NOT NULL RETURN count(w) LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=no"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (r:Repair) WHERE NOT r.closed IS NULL RETURN count(r) LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Repair"], "expected_where_must_include": ["open_repair=yes"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work) WHERE NOT w.mandatory STARTS WITH 'x' RETURN count(w) LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=no"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work) WHERE NOT (w.mandatory) IS NULL RETURN count(w) LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=no"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work) WHERE NOT (w.mandatory) IS NOT NULL RETURN count(w) LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=no"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work) WHERE NOT (w.mandatory) STARTS WITH 'x' RETURN count(w) LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=no"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work) WHERE NOT (w.mandatory) = true RETURN count(w) LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=no"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (r:Repair) WHERE NOT (r.closed) IS NULL RETURN count(r) LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Repair"], "expected_where_must_include": ["open_repair=yes"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (r:Repair) WHERE NOT (r.closed) = true RETURN count(r) LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Repair"], "expected_where_must_include": ["open_repair=yes"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (v:Review {status: 'review_required''extra'}) RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status=review_required"]},
            "missing_cypher_where_",
        ),
        (
            'MATCH (v:Review {status: "review_required""extra"}) RETURN v.id LIMIT 10',
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status=review_required"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (v:Review {status: 'review_required' 'extra'}) RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status=review_required"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (w:Work {mandatory: 'yes''extra'}) RETURN w.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=yes"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a)-[:FOR_ACTIVITY]-(v:Review {status: 'review_required'}) RETURN a.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Activity", "Review"], "expected_where_must_include": ["status=review_required"]},
            "missing_cypher_where_",
        ),
        (
            "MATCH (v:Review {status: 'review_required'}) WHERE v.status = 'other' RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status=review_required"]},
            "degenerate_cypher_where_false",
        ),
        (
            "MATCH (v:Review)-[r:FOR_ACTIVITY {status: 'review_required'}]->(a:Activity) WHERE r.status = 'other' RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review", "Activity"], "expected_where_must_include": ["status=review_required"]},
            "degenerate_cypher_where_false",
        ),
        (
            "MATCH (v: Review {status: 'review_required'}) WHERE v.status = 'other' RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status=review_required"]},
            "degenerate_cypher_where_false",
        ),
        (
            "MATCH (v:Review)-[r: FOR_ACTIVITY {status: 'review_required'}]->(a:Activity) WHERE r.status = 'other' RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review", "Activity"], "expected_where_must_include": ["status=review_required"]},
            "degenerate_cypher_where_false",
        ),
        (
            "MATCH (v:Review)-[r:FOR_ACTIVITY*1..1 {status: 'review_required'}]->(a:Activity) WHERE r.status = 'other' RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review", "Activity"], "expected_where_must_include": ["status=review_required"]},
            "degenerate_cypher_where_false",
        ),
        (
            "MATCH (o:Order&Hold {status: 'In Transit'}) WHERE o.status = 'Cancelled' RETURN o.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Order"], "expected_where_must_include": ["status=In Transit"]},
            "degenerate_cypher_where_false",
        ),
        (
            "MATCH (v:Review {status: 'review_required', kind: 'confined_space'} WHERE false) RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status=review_required", "kind=confined_space"]},
            "degenerate_cypher_where_false",
        ),
        (
            "MATCH (v:Review {status: 'review_required', kind: 'confined_space'} WHERE v.status = 'other') RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status=review_required", "kind=confined_space"]},
            "degenerate_cypher_where_false",
        ),
        (
            "MATCH (v:Review)-[r:FOR_ACTIVITY WHERE false]->(a:Activity) RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review", "Activity"]},
            "degenerate_cypher_where_false",
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a)-[:FOR_ACTIVITY]-(v:Review {status: 'review_required'}) MATCH (a) WHERE v.status = 'other' RETURN a.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Activity", "Review"]},
            "degenerate_cypher_where_false",
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a)-[:FOR_ACTIVITY]-(v:Review {status: 'review_required'}) MATCH (v) WHERE v.status IS NULL RETURN a.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Activity", "Review"]},
            "degenerate_cypher_where_false",
        ),
        (
            "MATCH (v:Review) WHERE v IS NULL RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"]},
            "degenerate_cypher_where_false",
        ),
        (
            "OPTIONAL MATCH (v:Review {status: 'review_required'}) WHERE v IS NULL WITH v WHERE v.status = 'review_required' RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status=review_required"]},
            "degenerate_cypher_where_false",
        ),
        (
            "MATCH (s:Signal), (w:Work) WHERE s.tag = w.tag AND w.status <> 'normal' RETURN s.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Signal", "Work"], "expected_where_must_include": ["excursion_hours>0"]},
            "missing_cypher_where_excursion_hours>0",
        ),
        (
            "MATCH (s:Signal) OPTIONAL MATCH (s) WHERE s.status <> 'normal' RETURN s.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Signal"], "expected_where_must_include": ["excursion_hours>0"]},
            "missing_cypher_where_excursion_hours>0",
        ),
        (
            "OPTIONAL MATCH (v:Review) WHERE v IS NULL AND v.status = 'review_required' RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status=review_required"]},
            "missing_cypher_where_status=review_required",
        ),
        (
            "MATCH (s:Signal)-[:ON]-(w:Work) WHERE s.tag = w.tag AND w.excursion_hours > 0 RETURN s.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Signal", "Work"], "expected_where_must_include": ["excursion_hours>0"]},
            "missing_cypher_where_excursion_hours>0",
        ),
        (
            "MATCH (w:Signal|Work) WHERE w.status <> 'normal' RETURN w.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Signal"], "expected_where_must_include": ["excursion_hours>0"]},
            "missing_cypher_where_excursion_hours>0",
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a)-[:FOR_ACTIVITY]-(v:Review {status: 'review_required'}) WITH a, v WHERE v.status = 'other' RETURN a.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Activity", "Review"]},
            "degenerate_cypher_where_false",
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a)-[:FOR_ACTIVITY]-(v:Review {status: 'review_required'}) WITH a, v AS r WHERE r.status = 'other' RETURN a.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Activity", "Review"]},
            "degenerate_cypher_where_false",
        ),
    ):
        ok_spoof, r_spoof = ev._plan_matches_case({"route": "cypher", "cypher": spoof_q}, spoof_case)
        assert not ok_spoof and r_spoof.startswith(expected_prefix), (spoof_q, r_spoof)

    # Exact quoted string equality, boolean yes/no, and IN pins must still pass
    for exact_q, exact_case in (
        (
            "MATCH (v:Review) WHERE v.status = 'review_required' RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status=review_required"]},
        ),
        (
            "MATCH (o:Order) WHERE o.status = 'In Transit' RETURN o.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Order"], "expected_where_must_include": ["status=In Transit"]},
        ),
        (
            "MATCH (v:Review) WHERE v.status IN ['review_required'] RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status in review_required"]},
        ),
        (
            "MATCH (w:Work) WHERE w.mandatory = 'yes' RETURN w.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=yes"]},
        ),
        (
            "MATCH (w:Work {mandatory: 'yes'}) RETURN w.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=yes"]},
        ),
        (
            "MATCH (w:Work) WHERE w.mandatory = 'no' RETURN w.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=no"]},
        ),
        (
            "MATCH (w:Work) WHERE w.open_repair = 'yes' RETURN w.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["open_repair=yes"]},
        ),
        (
            "MATCH (w:Work) WHERE w.status IN ['critical', 'normal'] RETURN w.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["status in critical,normal"]},
        ),
        (
            "MATCH (w:Work) WHERE NOT (w.mandatory) RETURN w.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=no"]},
        ),
        (
            "MATCH (r:Repair) WHERE NOT (r.closed) RETURN r.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Repair"], "expected_where_must_include": ["open_repair=yes"]},
        ),
        (
            "MATCH (v:Review {status: 'review_required', kind: 'confined_space'}) RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status=review_required", "kind=confined_space"]},
        ),
        (
            r"MATCH (v:Review {note: 'a\'b', status: 'review_required'}) RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status=review_required"]},
        ),
        (
            "MATCH (v:Review {status: 'review_required'} WHERE v.kind = 'confined_space') RETURN v.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Review"], "expected_where_must_include": ["status=review_required", "kind=confined_space"]},
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a)-[:FOR_ACTIVITY]-(v:Review {status: 'review_required'}) WITH a, v WHERE v.status IS NULL RETURN a.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Activity", "Review"]},
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a {status: 'review_required'}) WITH a WHERE a.status = 'other' RETURN a.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Activity"]},
        ),
        (
            "MATCH (a:Activity {status: 'closed'}) OPTIONAL MATCH (a {status: 'open'}) RETURN a.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Activity"]},
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a)-[:FOR_ACTIVITY]-(v:Review {status: 'review_required'}) WHERE v.status = 'other' RETURN a.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Activity", "Review"]},
        ),
        (
            "MATCH (w:Work) WITH avg(w.hours) AS av MATCH (w2:Work) WHERE w2.hours > av RETURN w2.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"]},
        ),
        (
            "MATCH (w:Work) WITH avg(w.hours) AS av MATCH (x:Work) WITH av, avg(x.hours) AS xv MATCH (a:Activity) WHERE a.hours > av AND a.cost > xv RETURN a.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Activity"]},
        ),
        (
            "MATCH (w:Work) WITH avg(w.hours) AS av WITH av MATCH (w2:Work) WHERE w2.hours > av RETURN w2.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"]},
        ),
        (
            "MATCH (w:Work) WITH w.group AS grp, avg(w.hours) AS avg_hours MATCH (x:Work) WHERE x.group = grp AND x.hours > avg_hours RETURN DISTINCT x.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"]},
        ),
        (
            "MATCH (w:Work) WITH count(*) AS cnt MATCH (x:Work) WHERE x.hours > cnt RETURN x.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"]},
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a)-[:FOR_ACTIVITY]-(p:Permit {kind: 'hot_work'}) WITH a, p WHERE p IS NULL RETURN a.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Activity", "Permit"], "expected_where_must_include": ["kind=hot_work"]},
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a)-[:FOR_ACTIVITY]-(p:Permit) WHERE p.kind = 'hot_work' WITH a, p WHERE p IS NULL RETURN a.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Activity", "Permit"], "expected_where_must_include": ["kind=hot_work"]},
        ),
        (
            "MATCH (s:Signal) WHERE s.excursion_hours > 0.0 RETURN s.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Signal"], "expected_where_must_include": ["excursion_hours>0"]},
        ),
        (
            "MATCH (s:Signal) WHERE 0 < s.excursion_hours RETURN s.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Signal"], "expected_where_must_include": ["excursion_hours>0"]},
        ),
        (
            "MATCH (s:Signal) WHERE s.status <> 'normal' RETURN s.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Signal"], "expected_where_must_include": ["excursion_hours>0"]},
        ),
        (
            "MATCH (s:Signal) WHERE s.status IN ['standard_exceedance', 'critical_exceedance'] RETURN s.id LIMIT 10",
            {"expected_route": "cypher", "expected_cypher_labels": ["Signal"], "expected_where_must_include": ["excursion_hours>0"]},
        ),
    ):
        ok_exact, r_exact = ev._plan_matches_case({"route": "cypher", "cypher": exact_q}, exact_case)
        assert ok_exact, (exact_q, r_exact)

    # Partial Signal subset (`status = 'critical_exceedance'` alone) must NOT satisfy `excursion_hours>0`
    ok_sub, r_sub = ev._plan_matches_case(
        {"route": "cypher", "cypher": "MATCH (s:Signal) WHERE s.status = 'critical_exceedance' RETURN s.id LIMIT 10"},
        {"expected_route": "cypher", "expected_cypher_labels": ["Signal"], "expected_where_must_include": ["excursion_hours>0"]},
    )
    assert not ok_sub and r_sub == "missing_cypher_where_excursion_hours>0"

    # Non-anti-join OPTIONAL MATCH and outer-var filters inside anti-join OPTIONAL MATCH must NOT satisfy pins
    for bad_opt_q, bad_opt_pin in (
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a)-[:FOR_ACTIVITY]-(p:Permit {kind: 'hot_work'}) RETURN a.id LIMIT 10",
            "kind=hot_work",
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a)-[:FOR_ACTIVITY]-(p:Permit {kind: 'hot_work'}) WHERE p IS NULL RETURN a.id LIMIT 10",
            "kind=hot_work",
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a {area: '510-A'})-[:FOR_ACTIVITY]-(p:Permit {kind: 'hot_work'}) WITH a, p WHERE p IS NULL RETURN a.id LIMIT 10",
            "area=510-A",
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a)-[:FOR_ACTIVITY]-(p:Permit) WHERE a.area = '510-A' AND p.kind = 'hot_work' WITH a, p WHERE p IS NULL RETURN a.id LIMIT 10",
            "area=510-A",
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a)-[:FOR_ACTIVITY]-(p:Permit) WITH a, p OPTIONAL MATCH (p {kind: 'hot_work'}) WITH a, p WHERE p IS NULL RETURN a.id LIMIT 10",
            "kind=hot_work",
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a)-[:FOR_ACTIVITY]-(p:Permit {kind: 'hot_work'}) WHERE a.id IS NOT NULL WHERE p IS NULL RETURN a.id LIMIT 10",
            "kind=hot_work",
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a)-[:FOR_ACTIVITY]-(p:Permit {kind: 'hot_work'}) WITH a, p MATCH p = (a)-[:ON_EQUIPMENT]-(e:Equipment) WHERE p IS NULL RETURN a.id LIMIT 10",
            "kind=hot_work",
        ),
        (
            "MATCH (a:Activity) OPTIONAL MATCH (a)-[:FOR_ACTIVITY]-(p:Permit {kind: 'hot_work'}) WITH a, p MATCH ANY SHORTEST p = (a)-[:ON_EQUIPMENT]-(e:Equipment) WHERE p IS NULL RETURN a.id LIMIT 10",
            "kind=hot_work",
        ),
    ):
        ok_bo, r_bo = ev._plan_matches_case(
            {"route": "cypher", "cypher": bad_opt_q},
            {"expected_route": "cypher", "expected_cypher_labels": ["Activity", "Permit"], "expected_where_must_include": [bad_opt_pin]},
        )
        assert not ok_bo and r_bo == f"missing_cypher_where_{bad_opt_pin}", (bad_opt_q, r_bo)

    # Single-shift timing tool (shift_start == shift_end == N) satisfies shift=N, while multi-shift range or non-timing tools do not
    ok_t56, _ = ev._plan_matches_case(
        {"route": "tool", "tool": "timing", "args": {"shift_start": 56, "shift_end": 56}},
        {"expected_route": "table", "expected_source": "activities", "expected_where_must_include": ["shift=56"]},
    )
    assert ok_t56
    ok_trng, _ = ev._plan_matches_case(
        {"route": "tool", "tool": "timing", "args": {"shift_start": 55, "shift_end": 56}},
        {"expected_route": "table", "expected_source": "activities", "expected_where_must_include": ["shift=56"]},
    )
    assert not ok_trng
    ok_ros_sh, _ = ev._plan_matches_case(
        {"route": "tool", "tool": "roster", "args": {"shift_start": 26, "shift_end": 26}},
        {"expected_route": "tool", "expected_source": "roster", "expected_where_must_include": ["shift=26"]},
    )
    assert not ok_ros_sh

    # Multi-turn $prior_* Cypher inherits prior-turn WHERE pins; unparameterized or un-filtered turns do not
    ok_pt, r_pt = ev._plan_matches_case(
        {"route": "cypher", "cypher": "MATCH (p:Permit) WHERE p.tag IN $prior_tags RETURN p.id LIMIT 10", "params": {"prior_tags": ["E-5101A"]}},
        {"expected_route": "cypher", "expected_cypher_labels": ["Review", "Permit"], "expected_where_must_include": ["status=review_required"]},
        prior_labels={"Review"},
        prior_plans=[{"route": "table", "reads": [{"source": "reviews", "op": "list", "where": ["status=review_required"]}]}],
    )
    assert ok_pt, r_pt
    ok_pt_noparam, r_pt_noparam = ev._plan_matches_case(
        {"route": "cypher", "cypher": "MATCH (p:Permit) RETURN p.id LIMIT 10"},
        {"expected_route": "cypher", "expected_cypher_labels": ["Permit"], "expected_where_must_include": ["status=review_required"]},
        prior_plans=[{"route": "table", "reads": [{"source": "reviews", "op": "list", "where": ["status=review_required"]}]}],
    )
    assert not ok_pt_noparam and r_pt_noparam == "missing_cypher_where_status=review_required"

    # Boolean $params must expand to lowercase true/false and satisfy yes/no and open_repair=yes pins
    for b_plan, b_case in (
        (
            {"route": "cypher", "cypher": "MATCH (w:Work) WHERE w.mandatory = $flag RETURN w.id LIMIT 10", "params": {"flag": True}},
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=yes"]},
        ),
        (
            {"route": "cypher", "cypher": "MATCH (w:Work) WHERE w.mandatory = $flag RETURN w.id LIMIT 10", "params": {"flag": False}},
            {"expected_route": "cypher", "expected_cypher_labels": ["Work"], "expected_where_must_include": ["mandatory=no"]},
        ),
        (
            {"route": "cypher", "cypher": "MATCH (r:Repair) WHERE r.closed = $flag RETURN r.id LIMIT 10", "params": {"flag": False}},
            {"expected_route": "cypher", "expected_cypher_labels": ["Repair"], "expected_where_must_include": ["open_repair=yes"]},
        ),
    ):
        ok_bp, r_bp = ev._plan_matches_case(b_plan, b_case)
        assert ok_bp, (b_plan, r_bp)

    # Prior turn planting :Equipment only in a comment or string must not donate Equipment to turn 2
    for prior_spoof in (
        "MATCH (w:Work) RETURN w.id LIMIT 10 // :Equipment",
        "MATCH (w:Work) WHERE w.note = ':Equipment' RETURN w.id LIMIT 10",
    ):
        g_sp, d_sp = ev.grade_case_outcome(
            {
                "id": "T-PRIOR-SPOOF",
                "expected_outcome": "answer",
                "expected_value": "ok",
                "expected_route": "cypher",
                "expected_cypher_labels": ["Equipment", "Permit"],
            },
            [
                {"facts": [{"text": "ok"}], "tables": [], "limit": "", "validated_plan": {"route": "cypher", "cypher": prior_spoof}},
                {
                    "facts": [{"text": "ok"}],
                    "tables": [],
                    "limit": "",
                    "validated_plan": {
                        "route": "cypher",
                        "cypher": "MATCH (p:Permit) WHERE p.tag IN $prior_tags RETURN p.id LIMIT 10",
                        "params": {"prior_tags": ["E-5101A"]},
                    },
                },
            ],
            require_plan=True,
        )
        assert g_sp == "wrong" and d_sp == "missing_cypher_label_Equipment", (prior_spoof, g_sp, d_sp)

    # Unjoined Cartesian product fails even with WHERE true, OR true, NOT =, arithmetic =, <>, RETURN =, or partial edge
    for bad_cart in (
        "MATCH (r:Repair), (o:Order) RETURN r.id, o.id LIMIT 10",
        "MATCH (r:Repair), (o:Order) WHERE true RETURN r.id, o.id LIMIT 10",
        "MATCH (r:Repair), (o:Order) WHERE r.closed = false RETURN r.id, o.id LIMIT 10",
        "MATCH (r:Repair), (o:Order) WHERE true OR r.id = o.id RETURN r.id LIMIT 10",
        "MATCH (r:Repair), (o:Order) WHERE r.id <> o.id RETURN r.id LIMIT 10",
        "MATCH (r:Repair), (o:Order) WHERE NOT r.id = o.id RETURN r.id LIMIT 10",
        "MATCH (r:Repair), (o:Order) WHERE r.id = o.id * 0 RETURN r.id LIMIT 10",
        "MATCH (r:Repair)-[:ON_EQUIPMENT]->(e:Equipment), (o:Order) RETURN r.id LIMIT 10",
        "MATCH (A:Repair), (a:Order) RETURN A.id, a.id LIMIT 10",
    ):
        ok_cart, r_cart = ev._plan_matches_case(
            {"route": "cypher", "cypher": bad_cart},
            {"expected_route": "cypher", "expected_cypher_labels": ["Repair", "Order"]},
        )
        assert not ok_cart and r_cart == "degenerate_cypher_unjoined", bad_cart

    # WITH aggregate aliases must not bridge multiple unjoined patterns, use !=/<>, carry grouped vars, or apply IN to non-collect
    for bad_agg_cart, bad_agg_lbls in (
        (
            "MATCH (w:Work) WITH avg(w.hours) AS av MATCH (a:Activity), (e:Equipment) WHERE a.hours > av AND e.hours > av RETURN a.id LIMIT 10",
            ["Activity", "Equipment"],
        ),
        (
            "MATCH (w:Work) WITH count(w) AS c MATCH (a:Activity), (e:Equipment) WHERE a.id != c AND e.id != c RETURN a.id LIMIT 10",
            ["Activity", "Equipment"],
        ),
        (
            "MATCH (w:Work) WITH count(w) AS c MATCH (a:Activity) WHERE a.hours <> c RETURN a.id LIMIT 10",
            ["Activity"],
        ),
        (
            "MATCH (w:Work) WITH w, avg(w.hours) AS av MATCH (a:Activity) WHERE a.hours > av RETURN a.id LIMIT 10",
            ["Work", "Activity"],
        ),
        (
            "MATCH (w:Work) WITH avg(w.hours) AS av, count(w) AS cnt MATCH (a:Activity), (e:Equipment) WHERE a.hours > av AND e.hours > cnt RETURN a.id LIMIT 10",
            ["Activity", "Equipment"],
        ),
        (
            "MATCH (w:Work) WITH avg(w.hours) AS av MATCH (a:Activity) WHERE a.hours > av WITH av, a MATCH (e:Equipment) WHERE e.hours > av RETURN a.id LIMIT 10",
            ["Activity", "Equipment"],
        ),
        (
            "MATCH (w:Work) WITH count(w) AS c MATCH (a:Activity) WHERE a.id IN c RETURN a.id LIMIT 10",
            ["Activity"],
        ),
        (
            "MATCH (w:Work), (x:Work) WITH avg(w.hours) AS av, avg(x.hours) AS xv MATCH (a:Activity) WHERE a.hours > av AND a.cost > xv RETURN a.id LIMIT 10",
            ["Activity"],
        ),
        (
            "MATCH (w:Work) MATCH (x:Work) WITH avg(w.hours) AS av, avg(x.hours) AS xv MATCH (a:Activity) WHERE a.hours > av AND a.cost > xv RETURN a.id LIMIT 10",
            ["Activity"],
        ),
        (
            "MATCH (w:Work) WITH w MATCH (x:Work) WITH avg(w.hours) AS av, avg(x.hours) AS xv MATCH (a:Activity) WHERE a.hours > av AND a.cost > xv RETURN a.id LIMIT 10",
            ["Activity"],
        ),
        (
            "MATCH (w:Work), (x:Work) WITH avg(w.hours) AS av, avg(x.hours) AS xv MATCH (a:Activity) WHERE a.hours > av AND a.cost > xv AND w.id = x.id RETURN a.id LIMIT 10",
            ["Activity"],
        ),
        (
            "MATCH (w:Work), (x:Work) WITH avg(w.hours) AS av, avg(x.hours) AS xv MATCH (a:Activity) WHERE a.hours > av AND a.cost > xv AND a.id = w.id AND a.id = x.id RETURN a.id LIMIT 10",
            ["Activity"],
        ),
        (
            "MATCH (w:Work) WITH avg(w.hours) AS av MATCH (a:Activity) WHERE a.hours > av WITH av MATCH (a:Work) WITH count(a) AS c MATCH (b:Activity) WHERE b.cost > c RETURN b.id LIMIT 10",
            ["Activity"],
        ),
        (
            "MATCH (w:Work) WITH w.group AS grp, avg(w.hours) AS avg_hours MATCH (x:Work) WHERE x.hours > avg_hours RETURN x.id LIMIT 10",
            ["Work"],
        ),
        (
            "MATCH (w:Work) WITH w.group AS grp MATCH (x:Work) WHERE x.group <> grp RETURN x.id LIMIT 10",
            ["Work"],
        ),
        (
            "MATCH (w:Work) WITH w.group AS grp MATCH (x:Work)-[grp:REL]-(y:Unit) WHERE x.group = grp RETURN x.id LIMIT 10",
            ["Work"],
        ),
        (
            "MATCH (w:Work) WITH w.group AS grp MATCH grp = (x:Work)-[:REL]-(y:Unit) WHERE x.group = grp RETURN x.id LIMIT 10",
            ["Work"],
        ),
        (
            "MATCH (w:Work) WITH w.group AS grp MATCH (grp WHERE grp.id IS NOT NULL), (x:Work) WHERE x.group = grp RETURN x.id LIMIT 10",
            ["Work"],
        ),
    ):
        ok_agg_cart, r_agg_cart = ev._plan_matches_case(
            {"route": "cypher", "cypher": bad_agg_cart},
            {"expected_route": "cypher", "expected_cypher_labels": bad_agg_lbls},
        )
        assert not ok_agg_cart and r_agg_cart == "degenerate_cypher_unjoined", (bad_agg_cart, r_agg_cart)

    # Valid joined WHERE without edge (including case-distinct variables), plain --> edge, and multi-key map literal pass
    for good_join, req_lbls in (
        ("MATCH (o:Overload), (c:Coverage) WHERE o.day = c.day RETURN o.day, c.crew LIMIT 10", ["Overload", "Coverage"]),
        ("MATCH (A:Repair), (a:Order) WHERE A.id = a.id RETURN A.id, a.id LIMIT 10", ["Repair", "Order"]),
        ("MATCH (o:Overload)-->(c:Coverage) RETURN o.day, c.crew LIMIT 10", ["Overload", "Coverage"]),
        ("MATCH (o:Overload {day: 1, crew: 2}) RETURN o.day LIMIT 10", ["Overload"]),
    ):
        ok_where_join, _ = ev._plan_matches_case(
            {"route": "cypher", "cypher": good_join},
            {"expected_route": "cypher", "expected_cypher_labels": req_lbls},
        )
        assert ok_where_join, good_join

    # Tool arg pins reject wrong activity/amount/trade, non-integer amounts, extra remove_ids, and mismatched args alongside reads
    ok_bad_delay, _ = ev._plan_matches_case(
        {"route": "tool", "tool": "delay", "args": {"activity": "ACT-5A-999", "amount": 9, "unit": "shift"}},
        {"expected_route": "tool", "expected_source": "delay", "expected_where_must_include": ["activity=ACT-5A-010", "amount=2", "unit=shift"]},
    )
    assert not ok_bad_delay

    ok_float_delay, _ = ev._plan_matches_case(
        {"route": "tool", "tool": "delay", "args": {"activity": "ACT-5A-010", "amount": 1.9, "unit": "day"}},
        {"expected_route": "tool", "expected_source": "delay", "expected_where_must_include": ["activity=ACT-5A-010", "amount=2", "unit=shift"]},
    )
    assert not ok_float_delay

    ok_good_delay_equiv, _ = ev._plan_matches_case(
        {"route": "tool", "tool": "delay", "args": {"activity": "ACT-5A-010", "amount": 1, "unit": "day"}},
        {"expected_route": "tool", "expected_source": "delay", "expected_where_must_include": ["activity=ACT-5A-010", "amount=2", "unit=shift"]},
    )
    assert ok_good_delay_equiv

    ok_remove_exact, _ = ev._plan_matches_case(
        {"route": "tool", "tool": "reprice", "args": {"remove_ids": ["WR-5A-0001", "WR-5A-0002"]}},
        {"expected_route": "tool", "expected_source": "reprice", "expected_where_must_include": ["remove_ids=WR-5A-0002", "remove_ids=WR-5A-0001"]},
    )
    assert ok_remove_exact

    ok_remove_extra, _ = ev._plan_matches_case(
        {"route": "tool", "tool": "reprice", "args": {"remove_ids": ["WR-5A-0001", "WR-5A-0002"]}},
        {"expected_route": "tool", "expected_source": "reprice", "expected_where_must_include": ["remove_ids=WR-5A-0001"]},
    )
    assert not ok_remove_extra

    ok_args_mismatch_with_reads, _ = ev._plan_matches_case(
        {
            "route": "tool",
            "tool": "delay",
            "args": {"activity": "ACT-5A-999", "amount": 9, "unit": "shift"},
            "reads": [{"source": "delay", "op": "list", "where": ["activity=ACT-5A-010", "amount=2", "unit=shift"]}],
        },
        {"expected_route": "tool", "expected_source": "delay", "expected_where_must_include": ["activity=ACT-5A-010", "amount=2", "unit=shift"]},
    )
    assert not ok_args_mismatch_with_reads

    ok_reads_extra_remove, _ = ev._plan_matches_case(
        {
            "route": "table",
            "reads": [{"source": "reprice", "op": "list", "where": ["remove_ids=WR-5A-0001", "remove_ids=WR-5A-0002"]}],
        },
        {"expected_route": "tool", "expected_source": "reprice", "expected_where_must_include": ["remove_ids=WR-5A-0001"]},
    )
    assert not ok_reads_extra_remove
