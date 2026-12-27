"""Planner checks against one Unit 5A intake. Examples are expectations, never model inputs."""
from __future__ import annotations

from itertools import combinations
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps/twin/backend"))
from world_bundle_example import planning_app

PATH = "/api/v1/cut-line/compare"
BAY = [f"WR-5A-{i:04}" for i in (22, 25, 31, 32, 171)]


@pytest.fixture(scope="module")
def client():
    with pytest.MonkeyPatch.context() as settings:
        settings.setenv("DEMO_OPEN_ACCESS", "true")
        for name in ("PPC_OBSERVABLE_API_URL", "PPC_ROLE"):
            settings.delenv(name, raising=False)
        app = planning_app(scenario_dir=ROOT / "data/scenario", auth_mode="local")
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        with TestClient(app) as http:
            yield http


def compare(client, **params):
    response = client.post(PATH, json=params)
    assert response.status_code == 200, response.text[:200]
    return response.json()


def test_one_preview_two_answers_and_an_alternative(client):
    doc = compare(client)
    assert doc["budget_usd"] == 22_000_000
    assert doc["selected_ids"] == BAY
    assert doc["basis"]["authority"] == "planning_only"
    assert doc["challenge"]["request_id"] == BAY[-1] and doc["challenge"]["page"] == 3
    assert not doc["challenge"]["decision"]
    assert doc["calendar"]["actual_freeze_utc"] is None
    assert len(doc["repairs"]) == 8
    assert all(not r["closed"] for r in doc["repairs"])
    cases = doc["cases"]
    for name, totals in {
        "original": (120, 77220, 93284, 21965120, 6),
        "hold": (115, 72288, 88352, 20777520, 6),
        "refill": (126, 77400, 93464, 21970820, 6),
        "protect": (117, 74240, 90304, 21246220, 6),
        "mandatory": (87, 52132, 68196, 15932660, 4),
    }.items():
        c = cases[name]
        assert (c["count"], c["direct_hours"], c["hours"], c["cost_usd"], c["over_capacity_count"]) == totals
        assert c["within_budget"] and c["shared_hours"] == 16064
        assert c["setup_count"] == 16 and c["shared_usd"] == 3587000
        assert c["delta_hours"] == c["hours"] - 93284
        assert c["delta_usd"] == c["cost_usd"] - 21965120
        assert c["delta_shared_usd"] == 0 and c["outage_change_days"] is None
        assert c["outside_repairs"] == ([] if name == "protect" else ["TR-510-03"])
        assert len(c["included_ids"]) == c["count"]
        assert set(cases["mandatory"]["included_ids"]) <= set(c["included_ids"])
    assert set(cases["hold"]["removed_ids"]) == set(BAY)
    assert cases["hold"]["added_ids"] == []
    assert len(cases["refill"]["added_ids"]) == 11
    assert cases["refill"]["added_direct_hours"] == 5112
    assert cases["refill"]["crafts"]["pipefitter"]["delta_hours"] == 1072
    assert cases["refill"]["crafts"]["crane_rigging"]["delta_hours"] == -536
    assert cases["protect"]["added_ids"] == ["WR-5A-0016"]
    assert "WR-5A-0171" in cases["protect"]["included_ids"]
    assert {c["type"] for c in cases["hold"]["affected_setups"]} == {"access", "isolation", "scaffold"}
    scaffold, = (c for c in cases["hold"]["affected_setups"] if c["type"] == "scaffold")
    assert len(scaffold["retained_ids"]) == 4
    assert doc["drills"]["setup"]["hours"] == 24 and len(doc["drills"]["tag_cases"]) >= 2


def test_pairs_use_request_identity_and_setup_bases_do_not_net(client):
    doc = compare(client)
    register = doc["register"]
    assert (register["board_pairs"], register["computed_pairs"]) == (9, 13)
    assert (register["allocation_hours"], register["allocation_usd"]) == (15704, 3516800)
    assert (register["estimate_hours"], register["estimate_usd"]) == (16064, 3587000)
    assert register["source_id"] == "DOC-PDF-05"
    assert sum(p["in_minutes"] for p in register["pair_review"]) == 9
    assert sum(p["computed"] for p in register["pair_review"]) == 13
    assert register["estimate_usd"] - register["allocation_usd"] == 70200
    original = doc["cases"]["original"]["pairs"]
    assert sum(p["in_minutes"] for p in original) == 6 and len(original) == 9
    refill = doc["cases"]["refill"]["pairs"]
    assert sum(p["in_minutes"] for p in refill) == 7
    assert any(set(p["request_ids"]) == {"WR-5A-0019", "WR-5A-0028"} and p["in_minutes"] for p in refill)
    assert all(not p["decision"] for p in original)
    assert register["worked_example"]["page"] == 4


def test_every_subset_and_near_line_preview_preserve_the_mandatory_floor(client):
    original = compare(client)["cases"]["original"]
    engine = client.app.state.sync_engine
    before = engine.list_scope_items("EX-DEMO")
    for n in range(6):
        for choice in combinations(BAY, n):
            cases = compare(client, remove_ids=list(choice))["cases"]
            assert set(cases["hold"]["included_ids"]) == set(original["included_ids"]) - set(choice)
            assert cases["refill"]["delta_hours"] > 0 if n else cases["refill"]["delta_hours"] == 0
            assert cases["refill"]["cost_usd"] <= 22_000_000
            assert not set(choice).intersection(cases["refill"]["included_ids"])
    near = compare(client, preset="last_five")
    assert near["cases"]["hold"]["delta_hours"] == -5244
    assert near["cases"]["refill"]["delta_hours"] == 396
    assert near["cases"]["refill"]["delta_usd"] == 21360
    assert engine.list_scope_items("EX-DEMO") == before
    assert not engine.list_cut_line_runs("EX-DEMO")


@pytest.mark.parametrize("payload", [
    {"remove_ids": ["WR-5A-0147"]}, {"remove_ids": ["WR-5A-0000"]}, {"remove_ids": [BAY[1], BAY[1]]},
    {"as_of_month": "T-13"}, {"ppc_role": "Planner"}, {"budget_usd": 2},
])
def test_refuse_overrides_outside_the_selected_preset(client, payload):
    assert client.post(PATH, json=payload).status_code == 422


def test_keep_publication_and_permission_bounds(client, monkeypatch):
    jan = compare(client, as_of_month="T-3")
    assert jan["cases"] == {} and jan["drills"] is None and jan["snapshot_status"] == "historical"
    assert jan["challenge"] and jan["calendar"]
    early = compare(client, as_of_month="T-12")
    assert not early["challenge"] and not early["register"]
    monkeypatch.setattr(client.app.state.erp_client, "ppc_role", "Contractor Reviewer")
    denied = compare(client)
    assert denied["snapshot_status"] == "no_basis"
    assert all(not denied[key] for key in ("cases", "budget_usd", "challenge", "repairs", "register", "drills"))


def test_synchronization_changes_the_question_without_mutating_the_issued_records(client, monkeypatch):
    engine = client.app.state.sync_engine
    state = engine._get_state("EX-DEMO")
    monkeypatch.setitem(state.scope_items[BAY[0]], "mandatory", True)
    after = compare(client)
    assert BAY[0] not in after["selected_ids"]
    assert BAY[0] in after["cases"]["mandatory"]["included_ids"]
    assert client.post(PATH, json={"remove_ids": BAY}).status_code == 422
    monkeypatch.setitem(state.scope_items["WR-5A-0016"], "status", "deleted")
    missing = compare(client)
    assert missing["cases"]["protect"]["outside_repairs"] == ["TR-510-03"]


def test_growth_requires_a_freeze_and_a_denominator_and_never_auto_ranks(client, monkeypatch):
    state = client.app.state.sync_engine._get_state("EX-DEMO")
    def kpis():
        return client.get("/api/v1/kpis").json()
    assert kpis()["growth_pct_of_baseline"] is None
    assert kpis()["scope_growth_benchmark"]["quartile_band"] is None
    monkeypatch.setattr(state, "baseline_freeze_id", "test")
    assert kpis()["growth_pct_of_baseline"] is None
    monkeypatch.setattr(state, "baseline_items", [dict(state.scope_items[BAY[0]], request_version=1)])
    assert kpis()["growth_pct_of_baseline"] == 0
    assert kpis()["scope_growth_benchmark"]["quartile_band"] is None


def test_no_invented_savings_claims_or_duration_credit(client):
    ledger = client.get("/api/v1/ledgers/lifecycle").json()
    for claim in ledger["value_claims"]:
        assert claim["estimated_value_usd"] is None
        assert claim["stage"] == "identified"
        assert claim["approved_usd"] is None and claim["realized_usd"] is None
        assert claim["source_id"] and claim["basis_description"]
    assert ledger["margin_usd_per_day"] == 1979059.4
    lp, = (c for c in ledger["value_claims"] if c["valuation_basis"] == "synthetic_lp_outage_margin")
    assert lp["source_id"] == "World Model v2 · example · projections/unit5a/outage_economics.json"
    assert ledger["value_claims"]
    cases = compare(client)["cases"]
    for case, delta in (("hold", 1187600), ("refill", -5700), ("protect", 718900)):
        v = cases[case]["value"]
        assert v["stage"] == "estimated" and v["estimate_change_usd"] == -delta == cases[case]["delta_usd"]
        assert v["approved_usd"] is None and v["realized_usd"] is None
        assert v["source_id"] == "EST-5A-2028-01" and v["estimate_key"]
    assert len({cases[c]["value"]["estimate_key"] for c in ("hold", "refill", "protect")}) == 3



def test_no_double_counting_or_approval_by_inference(client, monkeypatch):
    # Dropping no jobs has no estimate. Different paths to the same selection
    # must never generate two cost reductions.
    same = compare(client, remove_ids=[])
    assert same["cases"]["hold"]["value"] is None
    state = client.app.state.sync_engine._get_state("EX-DEMO")
    monkeypatch.setitem(state.scope_items["WR-5A-0016"], "mandatory", True)
    cases = compare(client, remove_ids=BAY[:1])["cases"]
    assert cases["hold"]["included_ids"] == cases["protect"]["included_ids"]
    assert cases["hold"]["value"]["estimate_key"] == cases["protect"]["value"]["estimate_key"]
    assert cases["hold"]["value"]["approval_role"] == "Finance Controller"
    assert cases["hold"]["value"]["realization_status"] == "no_comparable_outcome"
    before = cases["hold"]["value"]["estimate_key"]
    monkeypatch.setitem(state.scope_items[BAY[0]], "version", 75)
    revised = compare(client, remove_ids=BAY[:1])["cases"]["hold"]["value"]
    assert before != revised["estimate_key"]
    assert revised["approved_usd"] is None


def test_no_grading_if_evidence_is_unsupported_or_budget_changes(client, monkeypatch):
    source = client.app.state.erp_client
    original = source.sections

    def edited(dataset, month):
        rows = original(dataset, month)
        basis = next(r for r in rows["review_records"] if r["kind"] == "estimate_basis")
        basis["budget_usd"] = 10_000_000
        basis["financial_approval"] = {"approved_by": "planner"}
        return rows

    monkeypatch.setattr(source, "sections", edited)
    result = compare(client)
    assert not result["cases"]["original"]["within_budget"]
    assert result["cases"]["original"]["count"] == result["cases"]["mandatory"]["count"] == 87
    assert result["cases"]["protect"]["value"]["approved_usd"] is None
    assert result["cases"]["protect"]["value"]["review_status"] == "unverified_financial_record"


def test_empty_clusters_and_unpublished_computation_are_distinct():
    from twin.scope_comparison import _register

    minutes = {"allocations": [], "duplicates": []}
    assert _register(minutes)["estimate_hours"] is None
    computed = _register(minutes, [{"request_ids": ["a", "b"]}], [])
    assert computed["estimate_hours"] == 0 and computed["computed_pairs"] == 1


@pytest.mark.parametrize("decision", ["keep", "defer", {"owner": "board"}])
def test_decision_needs_a_reconciled_issue_instead_of_guessing_a_new_status(client, monkeypatch, decision):
    source = client.app.state.erp_client
    original = source.sections

    def revised(dataset, month):
        rows = original(dataset, month)
        row = next(r for r in rows["review_records"] if r["kind"] == "challenge")
        row["decision"] = decision
        return rows

    monkeypatch.setattr(source, "sections", revised)
    doc = compare(client)
    assert doc["snapshot_status"] == "reconcile_decision"
    assert doc["cases"] == {} and doc["candidate_ids"] == []
    assert client.post(PATH, json={"remove_ids": BAY}).status_code == 422


def test_full_membership_and_historical_coverage(client):
    jan = compare(client, as_of_month="T-3")
    assert len(jan["repairs"]) == 8
    assert all(r["covered"] is None and r["covered_by_request_ids"] is None for r in jan["repairs"])
    doc = compare(client)
    assert doc["candidate_count"] == len(doc["candidate_ids"]) == 5
    assert doc["cases"]["mandatory"]["value"] is None
    assert doc["cases"]["original"]["value"] is None
    res = client.post("/api/v1/cut-line/evaluate", json={"budget_usd": 22_000_000})
    assert res.status_code == 200
    result = res.json()
    active = set(result["active_clusters"])
    expected = {(r["request_id"], cid) for r in result["item_breakdowns"] if not r["above_line"]
                for cid in r["cluster_ids"] if cid in active}
    assert len(expected) > 12
    assert {(w["request_id"], w["cluster_id"]) for w in result["broken_bundle_warnings"]} == expected


def test_keep_a_protected_option_visible_even_when_it_cannot_fit(client, monkeypatch):
    source = client.app.state.erp_client
    original = source.sections

    def revised(dataset, month):
        rows = original(dataset, month)
        next(r for r in rows["review_records"] if r["kind"] == "estimate_basis")["budget_usd"] = 15_932_660
        return rows

    monkeypatch.setattr(source, "sections", revised)
    cases = compare(client)["cases"]
    assert cases["original"]["within_budget"] and not cases["protect"]["within_budget"]
    assert set(cases["protect"]["added_ids"]) == {"WR-5A-0171", "WR-5A-0016"}
    assert cases["protect"]["value"]["approved_usd"] is None


def test_historical_context_and_repairs_cannot_know_today_or_accept_new_cuts(client):
    jan = {"as_of_month": "T-3"}
    assert client.post(PATH, json={**jan, "remove_ids": BAY}).status_code == 422
    records = client.get("/api/v1/plant/temporary-repairs", params=jan).json()
    assert len(records) == 8 and all(r["covered"] is None and r["covered_by_request_ids"] is None for r in records)
    context = client.get("/api/v1/plant/equipment/E-5104/context", params=jan).json()
    assert context["active_total_hours"] is None
    assert context["temporary_repairs"] and all(r["covered"] is None for r in context["temporary_repairs"])


def test_every_affected_below_line_job_appears_in_the_impact_list(client):
    path = "/api/v1/cut-line/evaluate"
    body = {"budget_usd": 22_000_000}
    ranked = client.post(path, json=body).json()
    fixed = client.post(path, json={**body, "force_exclude_ids": ranked["below_ids"]}).json()
    assert set(ranked["above_ids"]) == set(fixed["above_ids"])
    assert len(fixed["knock_on_warnings"]) > 15
    assert ranked["knock_on_warnings"] == fixed["knock_on_warnings"]


def test_no_live_requests_has_no_budget_or_readiness_verdict(client, monkeypatch):
    engine = client.app.state.sync_engine
    state = engine._get_state("EX-DEMO")
    for row in state.scope_items.values():
        monkeypatch.setitem(row, "status", "deferred")
    doc = compare(client)
    assert doc["snapshot_status"] == "no_active_scope" and doc["cases"] == {}
    assert len(doc["inactive_mandatory"]) == 87
    assert all(r["covered"] is False for r in doc["repairs"])
    assert engine.matching_summary("EX-DEMO")["match_rate"] is None
    assert engine.review_queue("EX-DEMO") == []
    ledger = client.get("/api/v1/ledgers/lifecycle?as_of_month=T-0").json()
    current, future = ledger["bow_wave_cycles"][1:]
    assert current["planned_hours"] == current["planned_cost_usd"] == 0
    assert "0 active requests" in current["notes"]
    assert "200 explicitly deferred" in future["notes"]
    assert not engine.kpis_summary("EX-DEMO")["cold_eyes_checklist"]["ready_for_cold_eyes"]
    historical = compare(client, as_of_month="T-3")
    assert not historical["inactive_mandatory"]
    assert all(r["covered"] is None for r in historical["repairs"])
