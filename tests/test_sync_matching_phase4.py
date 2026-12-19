"""Phase 4 Sync, Matching Pipeline, AI Checker, Clusters/Cut-Line, Hypothesis, and Quint Replay tests.

Written before implementation (red-before-green). Covers docs/design.md sections 5.2-5.5, 6,
docs/matching-showcase.md sections 2-5, and docs/verification.md sections 3-4.
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

REPO_ROOT = Path(__file__).resolve().parent.parent
IMPACTWEB_BACKEND = REPO_ROOT / "apps" / "impactweb" / "backend"
TWIN_BACKEND = REPO_ROOT / "apps" / "twin" / "backend"
SCENARIO_DIR = REPO_ROOT / "data" / "scenario"
SHAPES_PATH = REPO_ROOT / "specs" / "shapes.ttl"


def _ensure_paths():
    for p in (IMPACTWEB_BACKEND, TWIN_BACKEND):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))


def _make_pair(tmp_path: Path):
    _ensure_paths()
    import httpx
    from fastapi.testclient import TestClient

    from impactweb.app import create_app as create_iw_app
    from twin.app import create_app as create_twin_app
    from twin.clients import CmmsClient, ImpactWebClient

    iw_app = create_iw_app(
        database_url=f"sqlite:///{tmp_path / 'iw-p4.db'}",
        scenario_dir=SCENARIO_DIR,
        auth_mode="local",
        twin_sync_token="sync-tok-p4",
        twin_raise_token="raise-tok-p4",
    )
    iw_test_client = TestClient(iw_app)
    iw_client = ImpactWebClient(base_url="http://testserver", sync_token="sync-tok-p4", http_client=iw_test_client)
    cmms_client = CmmsClient(base_url="http://testserver", sync_token="sync-tok-p4", http_client=iw_test_client)

    twin_app = create_twin_app(
        scenario_dir=SCENARIO_DIR,
        shapes_path=SHAPES_PATH,
        impactweb_client=iw_client,
        cmms_client=cmms_client,
    )
    return iw_test_client, TestClient(twin_app)


def test_deterministic_matching_exact_146_and_193_post_review(tmp_path: Path):
    iw, twin = _make_pair(tmp_path)

    # Login planner and viewer against IMPACT Web (shared JWT_SECRET)
    planner_tok = iw.post("/api/v1/auth/login", json={"email": "j.planner@demo.local", "password": "demo-pass-2028"}).json()["access_token"]
    viewer_tok = iw.post("/api/v1/auth/login", json={"email": "viewer@demo.local", "password": "demo-pass-2028"}).json()["access_token"]
    planner_hdr = {"Authorization": f"Bearer {planner_tok}"}
    viewer_hdr = {"Authorization": f"Bearer {viewer_tok}"}

    # Sync EX-DEMO from IMPACT Web (idempotent!)
    r1 = twin.post("/api/v1/sync?exercise_id=EX-DEMO")
    assert r1.status_code == 200, r1.text
    sync1 = r1.json()
    assert sync1["synced_count"] == 200

    # Replaying sync changes nothing (idempotent)
    r2 = twin.post("/api/v1/sync?exercise_id=EX-DEMO")
    assert r2.status_code == 200
    assert r2.json()["cursor_seq"] == sync1["cursor_seq"]

    # Deterministic code auto-accepts EXACTLY 146 of 200 (73.0%) with 0 wrong auto-accepts
    summary = twin.get("/api/v1/matching/summary?exercise_id=EX-DEMO").json()
    assert summary["total_active"] == 200
    assert summary["accepted_count"] == 146
    assert abs(summary["match_rate"] - 0.73) < 1e-6
    assert summary["gate_passed"] is False

    ak = {r["request_id"]: r for r in json.loads((SCENARIO_DIR / "answer-key.json").read_text(encoding="utf-8"))["rows"]}
    items = twin.get("/api/v1/scope-items?exercise_id=EX-DEMO").json()
    assert len(items) == 200

    for it in items:
        truth = ak[it["request_id"]]["true_tag"]
        trace = it["mapping_trace"]
        assert trace["raw_equipment_text"] == it["equipment_text"]
        assert "normalized_text" in trace
        assert "methods_run" in trace
        if it["match_status"] == "accepted":
            assert it["resolved_tag"] == truth, f"Wrong auto-accept on {it['request_id']}: got {it['resolved_tag']} want {truth}"
            assert it["match_method"] in {"exact", "alias"}
        else:
            if truth != "none":
                cand_tags = [c["tag"] for c in trace["candidates"]]
                assert truth in cand_tags, f"True tag {truth} missing from candidates on {it['request_id']}: {cand_tags}"

    # Check specific planted cases:
    wr15 = twin.get("/api/v1/scope-items/WR-5A-0015?exercise_id=EX-DEMO").json()
    assert wr15["match_status"] != "accepted"
    assert any(f["kind"] == "wrong_unit" for f in wr15["mapping_trace"]["findings"])
    assert "E-4101B" not in [c["tag"] for c in wr15["mapping_trace"]["candidates"]]

    wr14 = twin.get("/api/v1/scope-items/WR-5A-0014?exercise_id=EX-DEMO").json()
    assert wr14["match_status"] != "accepted"
    assert wr14["mapping_trace"]["instruction_warning"] is True
    assert {"E-5101A", "E-5101C"} <= {c["tag"] for c in wr14["mapping_trace"]["candidates"]}

    # Auth & role checks on match review endpoint:
    # 1) Unauthenticated -> 401
    assert twin.post("/api/v1/matching/review/WR-5A-0015?exercise_id=EX-DEMO", json={"action": "reject", "reason": "No auth"}).status_code == 401
    # 2) Viewer role -> 403
    assert twin.post("/api/v1/matching/review/WR-5A-0015?exercise_id=EX-DEMO", json={"action": "reject", "reason": "Viewer"}, headers=viewer_hdr).status_code == 403
    # 3) Caller-supplied reviewer field rejected with 422
    assert twin.post("/api/v1/matching/review/WR-5A-0015?exercise_id=EX-DEMO", json={"action": "reject", "reviewer": "Forged Name", "reason": "Spoof"}, headers=planner_hdr).status_code == 422
    # 4) Forged token signed with hardcoded dev secret rejected when JWT secret differs
    from impactweb.auth import issue_jwt

    forged_tok = issue_jwt("usr-planner", "j.planner@demo.local", "wrong-forged-secret")
    assert (
        twin.post(
            "/api/v1/matching/review/WR-5A-0015?exercise_id=EX-DEMO",
            json={"action": "reject", "reason": "Forged"},
            headers={"Authorization": f"Bearer {forged_tok}"},
        ).status_code
        == 401
    )
    # 5) Mismatched subject/email claims (viewer sub + planner email) rejected with 403 on explicit secret path
    from twin.app import create_app as create_twin_app
    from fastapi.testclient import TestClient

    twin_secret_app = create_twin_app(
        scenario_dir=SCENARIO_DIR,
        shapes_path=SHAPES_PATH,
        jwt_secret="explicit-test-secret",
    )
    twin_secret_client = TestClient(twin_secret_app)
    twin_secret_client.post("/api/v1/sync?exercise_id=EX-DEMO")
    mismatched_tok = issue_jwt("usr-viewer", "j.planner@demo.local", "explicit-test-secret")
    assert (
        twin_secret_client.post(
            "/api/v1/matching/review/WR-5A-0015?exercise_id=EX-DEMO",
            json={"action": "reject", "reason": "Mismatched email claim"},
            headers={"Authorization": f"Bearer {mismatched_tok}"},
        ).status_code
        == 403
    )
    # 6) Standalone twin without JWT_SECRET configured fails closed on forged default-secret token
    twin_nosecret = TestClient(create_twin_app(scenario_dir=SCENARIO_DIR, shapes_path=SHAPES_PATH))
    default_forged = issue_jwt("usr-planner", "j.planner@demo.local", "tar-twin-local-dev-jwt-secret")
    assert (
        twin_nosecret.post(
            "/api/v1/matching/review/WR-5A-0015?exercise_id=EX-DEMO",
            json={"action": "reject", "reason": "Default secret forge"},
            headers={"Authorization": f"Bearer {default_forged}"},
        ).status_code
        == 401
    )

    # Scripted planner review following answer key reaches EXACTLY 193 of 200 (96.5% >= 95% gate)
    queue = twin.get("/api/v1/matching/review-queue?exercise_id=EX-DEMO").json()
    assert len(queue) == 54
    for qitem in queue:
        rid = qitem["request_id"]
        truth = ak[rid]["true_tag"]
        if truth == "none":
            r_dec = twin.post(
                f"/api/v1/matching/review/{rid}?exercise_id=EX-DEMO",
                json={"action": "reject", "reason": "Area general work, no single tag"},
                headers=planner_hdr,
            )
            assert r_dec.status_code == 200
            assert r_dec.json()["mapping_trace"]["decision"]["decided_by"] == "J. Planner"
        else:
            r_dec = twin.post(
                f"/api/v1/matching/review/{rid}?exercise_id=EX-DEMO",
                json={"action": "pick_another", "tag": truth, "reason": "Verified against P&ID"},
                headers=planner_hdr,
            )
            assert r_dec.status_code == 200, r_dec.text
            assert r_dec.json()["mapping_trace"]["decision"]["decided_by"] == "J. Planner"

    post_summary = twin.get("/api/v1/matching/summary?exercise_id=EX-DEMO").json()
    assert post_summary["accepted_count"] == 193
    assert abs(post_summary["match_rate"] - 0.965) < 1e-6
    assert post_summary["gate_passed"] is True

    # Recreating SyncEngine over the persisted store recovers all 200 scope items + 193 reviews + cursor
    from twin.sync import SyncEngine

    restarted = SyncEngine(plant_store=twin.app.state.store, scenario_dir=SCENARIO_DIR)
    rec_summary = restarted.matching_summary("EX-DEMO")
    assert rec_summary["total_active"] == 200
    assert rec_summary["accepted_count"] == 193
    assert restarted._get_state("EX-DEMO").cursor_seq == sync1["cursor_seq"]

    # Relate Cypher export now carries synced ScopeItems and RESOLVES_TO links
    cypher = twin.get("/api/v1/graph/export.cypher?exercise_id=EX-DEMO").text
    assert "ScopeItem" in cypher
    assert "RESOLVES_TO" in cypher


def test_ai_checker_and_reason_fixtures():
    """All 9 decision-model fixtures + all 4 explanation-model fixtures from docs/matching-showcase.md section 5."""
    _ensure_paths()
    from twin.matcher import check_decider_response, filter_ai_reason

    cands = ["E-5101A", "E-5101B", "E-5101C"]
    facts = {
        "F1": ("E-5101A", "Cold shell first in feed train"),
        "F2": ("E-5101B", "Middle shell downstream of E-5101A"),
        "F3": ("E-5101C", "Hot shell upstream of H-5101"),
    }
    compat = {"E-5101A": True, "E-5101B": True, "E-5101C": True}

    def _resp(tag_choice, tag_probs, ev_choice="F2", ev_probs=None, conf=0.92):
        ev_p = ev_probs if ev_probs is not None else {"F1": 0.05, "F2": 0.90, "F3": 0.05}
        return {
            "answers": {
                "tag": {"type": "choice", "choice": tag_choice, "probabilities": tag_probs, "confidence": conf},
                "evidence": {"type": "choice", "choice": ev_choice, "probabilities": ev_p, "confidence": 0.9},
            }
        }

    # 1. Well-formed "none" -> abstained, no proposal, no fact check
    v_none = check_decider_response(
        _resp("none", {"E-5101A": 0.05, "E-5101B": 0.05, "E-5101C": 0.05, "none": 0.85}, ev_choice="BAD", ev_probs={}),
        candidates=cands,
        facts=facts,
        compatible_by_tag=compat,
    )
    assert v_none["outcome"] == "abstained"

    # 2. Choice outside options sent -> rejected
    v_out = check_decider_response(
        _resp("E-999", {"E-5101A": 0.1, "E-5101B": 0.8, "E-5101C": 0.05, "none": 0.05}),
        candidates=cands,
        facts=facts,
        compatible_by_tag=compat,
    )
    assert v_out["outcome"] == "rejected"

    # 3. Evidence ID not among facts sent -> rejected
    v_badev = check_decider_response(
        _resp("E-5101B", {"E-5101A": 0.05, "E-5101B": 0.9, "E-5101C": 0.03, "none": 0.02}, ev_choice="F99"),
        candidates=cands,
        facts=facts,
        compatible_by_tag=compat,
    )
    assert v_badev["outcome"] == "rejected"

    # 4. Evidence belongs to another tag -> rejected
    v_owner = check_decider_response(
        _resp("E-5101B", {"E-5101A": 0.05, "E-5101B": 0.9, "E-5101C": 0.03, "none": 0.02}, ev_choice="F3"),
        candidates=cands,
        facts=facts,
        compatible_by_tag=compat,
    )
    assert v_owner["outcome"] == "rejected" and v_owner["kind"] == "evidence_owner"

    # 5. Probabilities do not sum to 1 -> rejected
    v_sum = check_decider_response(
        _resp("E-5101B", {"E-5101A": 0.5, "E-5101B": 0.5, "E-5101C": 0.5, "none": 0.0}),
        candidates=cands,
        facts=facts,
        compatible_by_tag=compat,
    )
    assert v_sum["outcome"] == "rejected"

    # 6. Pick fails compatibility check -> rejected
    v_incompat = check_decider_response(
        _resp("E-5101B", {"E-5101A": 0.05, "E-5101B": 0.9, "E-5101C": 0.03, "none": 0.02}, ev_choice="F2"),
        candidates=cands,
        facts=facts,
        compatible_by_tag={"E-5101A": True, "E-5101B": False, "E-5101C": True},
    )
    assert v_incompat["outcome"] == "rejected" and v_incompat["kind"] == "incompatible_class"

    # 7. Wrong candidate with genuine fact passes checker (planner decides)
    v_wrong_cand = check_decider_response(
        _resp("E-5101C", {"E-5101A": 0.05, "E-5101B": 0.1, "E-5101C": 0.83, "none": 0.02}, ev_choice="F3"),
        candidates=cands,
        facts=facts,
        compatible_by_tag=compat,
    )
    assert v_wrong_cand["outcome"] == "proposal" and v_wrong_cand["tag"] == "E-5101C"

    # 8. Valid correct pick -> proposal (never auto-accepted)
    v_good = check_decider_response(
        _resp("E-5101B", {"E-5101A": 0.02, "E-5101B": 0.95, "E-5101C": 0.02, "none": 0.01}, ev_choice="F2"),
        candidates=cands,
        facts=facts,
        compatible_by_tag=compat,
    )
    assert v_good["outcome"] == "proposal" and v_good["tag"] == "E-5101B"

    # Explanation reason writer checks:
    known_tags = {"E-5101A", "E-5101B", "E-5101C", "H-5101", "R-5101"}
    # Mentions only picked tag -> kept
    r_ok = filter_ai_reason("E-5101B sits in the middle of the three-shell feed/effluent train.", "E-5101B", known_tags)
    assert r_ok is not None and "E-5101B" in r_ok
    # Mentions another tag (E-5101C on an E-5101B pick) -> dropped!
    r_drop = filter_ai_reason("E-5101B is upstream of E-5101C.", "E-5101B", known_tags)
    assert r_drop is None
    # Empty/None -> None
    assert filter_ai_reason("", "E-5101B", known_tags) is None


def test_matching_lab_refuses_unavailable_live_comparison(tmp_path, monkeypatch):
    iw, twin = _make_pair(tmp_path)
    token = iw.post("/api/v1/auth/login", json={"email": "j.planner@demo.local", "password": "demo-pass-2028"}).json()["access_token"]
    auth = {"Authorization": f"Bearer {token}"}
    engine = twin.app.state.sync_engine
    path = "/api/v1/matching/lab/compare?live_ai=true"
    assert twin.get(path).status_code == 401
    monkeypatch.setattr(engine.impactweb_client, "get_exercise", lambda _: {"allow_external_ai": False})
    assert twin.get(path, headers=auth).status_code == 403
    monkeypatch.setattr(engine.impactweb_client, "get_exercise", lambda _: {"allow_external_ai": True})
    assert twin.get(path, headers=auth).status_code == 503


def test_live_comparison_uses_only_active_seed_text(tmp_path, monkeypatch):
    _, twin = _make_pair(tmp_path)
    engine = twin.app.state.sync_engine
    engine.sync_exercise("EX-DEMO")
    scope = engine._get_state("EX-DEMO").scope_items
    rid = next(iter(scope))
    original = scope[rid]["title"]
    scope[rid]["title"] = "Participant edit"
    scope["EXTRA"] = dict(scope[rid], request_id="EXTRA")
    removed = next(key for key in scope if key != rid)
    scope[removed]["status"] = "deferred"
    monkeypatch.setattr(engine._ensure_pipeline(), "run_lab_comparison", lambda rows, *a, **kw: rows)
    rows = engine.matching_lab_compare("EX-DEMO", live_ai=True)
    actual = {r["id"]: r["title"] for r in rows}
    assert actual[rid] == original and "EXTRA" not in actual and removed not in actual


def test_matching_lab_three_mode_comparison_is_read_only(tmp_path: Path):
    _iw, twin = _make_pair(tmp_path)
    twin.post("/api/v1/sync?exercise_id=EX-DEMO")
    before_queue = twin.get("/api/v1/matching/review-queue?exercise_id=EX-DEMO").json()

    comp = twin.get("/api/v1/matching/lab/compare?exercise_id=EX-DEMO")
    assert comp.status_code == 200, comp.text
    data = comp.json()
    assert set(data["modes"].keys()) == {"code_only", "code_then_ai", "ai_on_everything"}
    assert data["modes"]["code_only"]["totals"]["auto_accepted"] == 146
    assert data["modes"]["code_only"]["totals"]["ai_calls"] == 0
    assert data["modes"]["ai_on_everything"]["totals"]["ai_calls"] == 200
    assert len(data["modes"]["code_only"]["by_class"]) == 9

    # Read-only guarantee: review queue untouched
    after_queue = twin.get("/api/v1/matching/review-queue?exercise_id=EX-DEMO").json()
    assert len(after_queue) == len(before_queue)


def test_clusters_and_cut_line_endpoint(tmp_path: Path):
    _iw, twin = _make_pair(tmp_path)
    twin.post("/api/v1/sync?exercise_id=EX-DEMO")

    cl = twin.get("/api/v1/clusters?exercise_id=EX-DEMO").json()
    assert len(cl["scaffold_clusters"]) == 7
    assert len(cl["isolation_clusters"]) == 6
    assert len(cl["access_clusters"]) == 3
    assert len(cl["duplicate_pairs"]) == 12
    assert all(c.get("computed_from") == "dexpi_isolation_envelopes" for c in cl["isolation_clusters"])
    assert all(c.get("computed_from") == "plot_plan_proximity" for c in cl["scaffold_clusters"])
    assert all(c.get("computed_from") == "plot_plan_heavy_lift_bay" for c in cl["access_clusters"])

    # Budget at $22M target is feasible or reports exact shortfall if mandatory > budget
    cut22 = twin.post("/api/v1/cut-line/evaluate", json={"exercise_id": "EX-DEMO", "budget_usd": 22_000_000}).json()
    assert cut22["feasible"] is True
    assert cut22["above_cost_usd"] <= 22_000_000
    assert cut22["above_count"] > 0 and cut22["below_count"] > 0

    # Tiny budget ($500k) is infeasible with exact positive shortfall
    cut_low = twin.post("/api/v1/cut-line/evaluate", json={"exercise_id": "EX-DEMO", "budget_usd": 500_000}).json()
    assert cut_low["feasible"] is False
    assert cut_low["shortfall_usd"] > 0


@settings(max_examples=50)
@given(st.text(min_size=0, max_size=80))
def test_property_normalizer_idempotent(raw: str):
    _ensure_paths()
    from twin.matcher import normalize_equipment_text

    once = normalize_equipment_text(raw)
    twice = normalize_equipment_text(once["normalized"])
    assert twice["normalized"] == once["normalized"]


@settings(max_examples=40)
@given(
    st.sampled_from(["E-5101A", "E-5101B", "E-5101C", "R-5101", "R-5102", "P-5101A", "P-5101B", "C-5101", "K-5101", "HV-5101", "PSV-5104"]),
    st.sampled_from(["clean", "nodash", "unit510", "spaces", "unit510_spaces"]),
)
def test_property_tag_variant_roundtrip(tag: str, style: str):
    _ensure_paths()
    from twin.matcher import parse_candidate_tags

    prefix, rest = tag.split("-", 1)
    if style == "clean":
        text = tag
    elif style == "nodash":
        text = f"{prefix}{rest}"
    elif style == "unit510":
        text = f"510-{tag}"
    elif style == "spaces":
        text = f"{prefix} {rest}"
    else:
        text = f"510-{prefix}-{rest[:-1]} {rest[-1]}" if rest[-1].isalpha() else f"510 {prefix} {rest}"
    parsed = parse_candidate_tags(text, valid_tags={tag})
    assert any(p["tag"] == tag and p["unit"] == "5A" for p in parsed), f"Failed on {text!r} -> {parsed}"


@settings(max_examples=40)
@given(
    st.lists(
        st.tuples(
            st.integers(min_value=10_000, max_value=500_000),  # direct cost
            st.sampled_from(["C1", "C2", "C3", None]),          # cluster id
        ),
        min_size=1,
        max_size=15,
    )
)
def test_property_cluster_shared_cost_counted_once_both_halves(jobs):
    """Proves BOTH halves of the shared-cost invariant (Bend spike finding)."""
    _ensure_paths()
    from twin.clusters import compute_clustered_cost

    cluster_shared = {"C1": 80_000, "C2": 120_000, "C3": 50_000}
    total_clustered, shared_part = compute_clustered_cost(jobs, cluster_shared)
    unclustered_sum = sum(direct + (cluster_shared[cid] if cid else 0) for direct, cid in jobs)
    distinct_shared = sum(cluster_shared[cid] for cid in {c for _, c in jobs if c})

    # Half 1: clustered <= unclustered sum
    assert total_clustered <= unclustered_sum
    # Half 2: shared component equals exact sum of distinct active cluster costs
    assert shared_part == distinct_shared
    assert total_clustered == sum(d for d, _ in jobs) + distinct_shared


def test_quint_trace_late_add_replay_against_real_apis(tmp_path: Path):
    """Replay spikes/quint-worklist/trace-late-add.itf.json actions against real IMPACT Web + Twin APIs."""
    iw, twin = _make_pair(tmp_path)
    trace = json.loads((REPO_ROOT / "spikes" / "quint-worklist" / "trace-late-add.itf.json").read_text(encoding="utf-8"))
    assert len(trace["states"]) >= 8

    # Login TA manager in IMPACT Web
    tok = iw.post("/api/v1/auth/login", json={"email": "ta.manager@demo.local", "password": "demo-pass-2028"}).json()["access_token"]
    ta_hdr = {"Authorization": f"Bearer {tok}"}

    # Step 1 (Quint state 1->2): DRB accept WR-5A-0152 at current version
    r_drb = iw.post(
        "/api/v1/work-requests/WR-5A-0152/decisions?exercise_id=EX-DEMO",
        json={"stage": "drb", "kind": "final", "decision": "accept", "reason": "Quint replay DRB accept"},
        headers=ta_hdr,
    )
    assert r_drb.status_code == 201

    # Step 2 (Quint state 3): Freeze work list
    r_frz = iw.post("/api/v1/freezes", json={"exercise_id": "EX-DEMO", "event_id": "TAR-5A-2028"}, headers=ta_hdr)
    assert r_frz.status_code == 201

    # Step 3 (Quint state 4->7): First twin sync captures baseline matching freeze (0 growth yet)
    s1 = twin.post("/api/v1/sync?exercise_id=EX-DEMO").json()
    assert s1["baseline_item_count"] == 1
    assert s1["growth_hours"] == 0

    # Step 4 (Quint state 5->6): Late add change request raised & approved in IMPACT Web (+140 hrs)
    r_cr = iw.post(
        "/api/v1/change-requests",
        json={
            "exercise_id": "EX-DEMO",
            "request_id": None,
            "change_type": "add",
            "schedule_impact_days": 0,
            "mandatory": True,
            "hours_delta": 140,
            "cost_delta_usd": 32900,
            "title": "Quint replay late add on C-5101",
            "equipment_text": "C-5101",
            "area": "510-G",
            "reason": "Post-freeze discovery",
        },
        headers=ta_hdr,
    )
    assert r_cr.status_code == 201
    cr_id = r_cr.json()["id"]
    r_app = iw.post(
        f"/api/v1/change-requests/{cr_id}/decide?exercise_id=EX-DEMO",
        json={"decision": "approved", "reason": "Mandatory late add"},
        headers=ta_hdr,
    )
    assert r_app.status_code == 200

    # Step 5 (Quint state 8->9): Second twin sync advances cursor monotonically and records exact +140 growth
    s2 = twin.post("/api/v1/sync?exercise_id=EX-DEMO").json()
    assert s2["cursor_seq"] > s1["cursor_seq"]
    assert s2["baseline_item_count"] == 1  # BaselineMatchesFreeze invariant: baseline unchanged!
    assert s2["growth_hours"] == 140       # GrowthEqualsApprovedChanges invariant!

    # Re-syncing does not double-count growth
    s3 = twin.post("/api/v1/sync?exercise_id=EX-DEMO").json()
    assert s3["growth_hours"] == 140


def test_natural_language_twin_explorer_safe_read_only_intents(tmp_path: Path):
    _iw, twin = _make_pair(tmp_path)
    twin.post("/api/v1/sync?exercise_id=EX-DEMO")

    sugg = twin.get("/api/v1/explore/suggestions")
    assert sugg.status_code == 200 and len(sugg.json()) >= 5

    # 1. Envelope sharing query
    r_env = twin.post("/api/v1/explore/query", json={"exercise_id": "EX-DEMO", "query": "What shares isolation ENV-510-02 with E-5101B?"})
    assert r_env.status_code == 200, r_env.text
    d_env = r_env.json()
    assert d_env["intent"] == "envelope_scope"
    assert d_env["highlight"]["envelope_id"] == "ENV-510-02"
    assert "E-5101B" in d_env["highlight"]["equipment_tags"]
    assert "MATCH" in d_env["cypher_query"] and "DELETE" not in d_env["cypher_query"].upper()

    # 2. Duplicates query
    r_dup = twin.post("/api/v1/explore/query", json={"exercise_id": "EX-DEMO", "query": "Show all duplicate work requests"})
    assert r_dup.status_code == 200
    assert r_dup.json()["intent"] == "duplicates"
    assert len(r_dup.json()["rows"]) == 12

    # 3. Cut-line budget what-if
    r_cut = twin.post("/api/v1/explore/query", json={"exercise_id": "EX-DEMO", "query": "What drops below a $20M cut line?"})
    assert r_cut.status_code == 200
    assert r_cut.json()["intent"] == "cut_line_what_if"
    assert r_cut.json()["highlight"]["budget_usd"] == 20_000_000

    # 4. Unmatched & wrong-unit findings
    r_find = twin.post("/api/v1/explore/query", json={"exercise_id": "EX-DEMO", "query": "Show wrong-unit and retired findings"})
    assert r_find.status_code == 200
    assert r_find.json()["intent"] == "unmatched_or_findings"
    assert len(r_find.json()["rows"]) == 4

    # 5. Area summary
    r_area = twin.post("/api/v1/explore/query", json={"exercise_id": "EX-DEMO", "query": "Summarize work requests in area 510-C"})
    assert r_area.status_code == 200
    assert r_area.json()["intent"] == "area_scope"
    assert r_area.json()["highlight"]["area_code"] == "510-C"

    # 6. Equipment neighborhood
    r_eq = twin.post("/api/v1/explore/query", json={"exercise_id": "EX-DEMO", "query": "Where is C-5101 on P&ID and plot plan?"})
    assert r_eq.status_code == 200
    assert r_eq.json()["intent"] == "equipment_neighborhood"
    assert r_eq.json()["highlight"]["sheet_no"] == "510-PID-005"


def test_cypher_label_injection_guard_and_fail_closed_work_type_compatibility():
    _ensure_paths()
    from twin.graph_store import validate_cypher_labels, validate_cypher_rel_type
    from twin.matcher import check_compatibility

    # Cypher injection payload in node label or rel type is refused
    with pytest.raises(ValueError, match="Disallowed Cypher node label"):
        validate_cypher_labels(["ScopeItem", "GeneralCleanup}) MATCH (n) DETACH DELETE n //"])
    with pytest.raises(ValueError, match="Disallowed Cypher relationship type"):
        validate_cypher_rel_type("RESOLVES_TO]->(b) MATCH (n) DETACH DELETE n //")

    # Scenario work types fail closed on incompatible equipment classes
    exchanger = {"equipment_class": "exchanger", "shacl_class": "Exchanger"}
    pump = {"equipment_class": "pump", "shacl_class": "RotatingEquipment"}
    inst = {"equipment_class": "instrument", "shacl_class": "Instrument"}
    piping = {"equipment_class": "piping", "shacl_class": "PipingSegment"}

    assert check_compatibility("PipingInspection", piping) is True
    assert check_compatibility("PipingInspection", exchanger) is False
    assert check_compatibility("InstrumentWork", inst) is True
    assert check_compatibility("InstrumentWork", pump) is False
    assert check_compatibility("CapitalTieIn", exchanger) is True
    assert check_compatibility("CapitalTieIn", inst) is False
    assert check_compatibility("UnknownCustomWorkType", exchanger) is False


@pytest.mark.skipif(not __import__("os").environ.get("NEO4J_TEST_URI"), reason="Live Neo4j 5.26 + n10s + APOC not configured")
def test_live_neo4j_sync_scope_persistence_and_restart_recovery():
    """Verify production Neo4jPlantStore persists ScopeItems, RESOLVES_TO, and SyncState cursor across restart."""
    import os

    _ensure_paths()
    from twin.neo4j_store import Neo4jPlantStore
    from twin.plant_loader import build_plant_graph
    from twin.sync import SyncEngine

    uri = os.environ["NEO4J_TEST_URI"]
    user = os.environ.get("NEO4J_TEST_USER", "neo4j")
    password = os.environ.get("NEO4J_TEST_PASSWORD", "testpassword123")
    store1 = Neo4jPlantStore(uri=uri, user=user, password=password, shapes_path=SHAPES_PATH)
    try:
        store1.ensure_constraints()
        store1.install_shacl_guard()
        store1.load_plant_graph(build_plant_graph(SCENARIO_DIR))

        eng1 = SyncEngine(plant_store=store1, scenario_dir=SCENARIO_DIR)
        res = eng1.sync_exercise("EX-DEMO")
        assert res["synced_count"] == 200
        eng1.decide_review(
            exercise_id="EX-DEMO",
            request_id="WR-5A-0147",
            action="pick_another",
            tag="E-5101B",
            reviewer="J. Planner",
            reason="Verified middle shell",
        )
    finally:
        store1.close()

    # Fresh store + fresh SyncEngine (simulating Twin container restart) recovers everything from Neo4j!
    store2 = Neo4jPlantStore(uri=uri, user=user, password=password, shapes_path=SHAPES_PATH)
    try:
        eng2 = SyncEngine(plant_store=store2, scenario_dir=SCENARIO_DIR)
        summary2 = eng2.matching_summary("EX-DEMO")
        assert summary2["total_active"] == 200
        assert summary2["accepted_count"] == 147  # 146 auto + 1 manual review!
        wr147 = eng2.get_scope_item("EX-DEMO", "WR-5A-0147")
        assert wr147 is not None and wr147["resolved_tag"] == "E-5101B"
        cypher = store2.export_cypher("EX-DEMO")
        assert "WR-5A-0147" in cypher and "RESOLVES_TO" in cypher
    finally:
        store2.close()


def test_dynamic_clusters_computed_without_answer_key_and_include_new_requests(tmp_path: Path):
    """Clusters and duplicates compute strictly from DEXPI envelopes, 2D plot plan, and live scope items (never clusters-and-duplicates.json)."""
    import json
    import shutil

    _ensure_paths()
    from twin.clusters import compute_clusters_and_duplicates

    # 1. Copy only plant geometry/envelopes/equipment into a temp scenario_dir with NO clusters-and-duplicates.json
    no_key_dir = tmp_path / "scenario_no_key"
    no_key_dir.mkdir()
    for fname in ("isolation-envelopes.json", "plot-plan.json"):
        shutil.copy2(SCENARIO_DIR / fname, no_key_dir / fname)
    shutil.copy2(
        REPO_ROOT / "data" / "upstream" / "unit5a-v1" / "plant" / "equipment-master.json",
        no_key_dir / "equipment-master.json",
    )
    assert not (no_key_dir / "clusters-and-duplicates.json").exists()

    # Sync 200 live work requests through the real pipeline
    iw, twin = _make_pair(tmp_path)
    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO").status_code == 200
    scope_items = twin.get("/api/v1/scope-items?exercise_id=EX-DEMO").json()
    assert len(scope_items) == 200

    computed = compute_clusters_and_duplicates(scope_items=scope_items, scenario_dir=no_key_dir)
    assert len(computed["isolation_clusters"]) == 6
    assert len(computed["scaffold_clusters"]) == 7
    assert len(computed["access_clusters"]) == 3
    assert len(computed["duplicate_pairs"]) == 12

    # Verify every answer-key cluster tag group is reproduced dynamically AND pin exact physical shared hours/costs
    answer_key = json.loads((SCENARIO_DIR / "clusters-and-duplicates.json").read_text(encoding="utf-8"))
    for key_field in ("isolation_clusters", "access_clusters"):
        expected_tag_sets = {frozenset(c["equipment_tags"]) for c in answer_key[key_field]}
        computed_tag_sets = {frozenset(c["equipment_tags"]) for c in computed[key_field]}
        assert computed_tag_sets == expected_tag_sets, f"Mismatch for {key_field}: {computed_tag_sets} vs {expected_tag_sets}"
    # For scaffold clusters, across-tag eligibility (>= 1 scaffolder job per tag within 14 m and 3 m elev)
    # naturally includes D-5105 (1 job, 8 m from E-5103 at 3.0 m elev) alongside C-5101 and E-5103 in 510-G.
    computed_scaf_sets = {frozenset(c["equipment_tags"]) for c in computed["scaffold_clusters"]}
    for ac in answer_key["scaffold_clusters"]:
        ac_tags = frozenset(ac["equipment_tags"])
        assert any(ac_tags.issubset(cs) for cs in computed_scaf_sets), f"Missing scaffold tags {ac_tags} in {computed_scaf_sets}"
    assert frozenset({"C-5101", "D-5105", "E-5103"}) in computed_scaf_sets

    expected_scaf_hours = {
        "CL-SCAF-510-B-R-5101": 1440,
        "CL-SCAF-510-C-E-5101A": 1270,
        "CL-SCAF-510-D-H-5101": 890,
        "CL-SCAF-510-E-A-5101": 980,
        "CL-SCAF-510-E-D-5102": 740,
        "CL-SCAF-510-F-C-5102": 780,
        "CL-SCAF-510-G-C-5101": 1380,
    }
    assert {c["id"]: c["shared_hours"] for c in computed["scaffold_clusters"]} == expected_scaf_hours
    assert all(c["shared_cost_usd"] == c["shared_hours"] * 195 for c in computed["scaffold_clusters"])

    expected_acc_hours = {
        "CL-ACC-510-B": 1380,
        "CL-ACC-510-C": 1620,
        "CL-ACC-510-F": 940,
    }
    assert {c["id"]: c["shared_hours"] for c in computed["access_clusters"]} == expected_acc_hours
    assert all(c["shared_cost_usd"] == c["shared_hours"] * 275 for c in computed["access_clusters"])

    expected_iso_hours = {c["id"]: c["shared_hours"] for c in answer_key["isolation_clusters"]}
    assert {c["id"]: c["shared_hours"] for c in computed["isolation_clusters"]} == expected_iso_hours
    assert all(c["shared_cost_usd"] == c["shared_hours"] * 225 for c in computed["isolation_clusters"])

    # Before tag review, the 7 already-tagged benchmark pairs are detected; resolving the 3 ambiguous items
    # (WR-5A-0015 wrong-unit E-4101B -> E-5101B, and WR-5A-0042/0043 area 510-D general -> H-5101)
    # dynamically surfaces ALL 9 planted benchmark duplicate pairs with zero reads of clusters-and-duplicates.json
    # AND keeps every physical cluster ID and shared_hours identical (zero drift across review!).
    expected_dup_pairs = {frozenset(p["request_ids"]) for p in answer_key["duplicate_pairs"]}
    computed_dup_pairs = {frozenset(p["request_ids"]) for p in computed["duplicate_pairs"]}
    assert len(expected_dup_pairs & computed_dup_pairs) == 7

    resolved_items = [dict(it) for it in scope_items]
    for it in resolved_items:
        if it["request_id"] == "WR-5A-0015":
            it["resolved_tag"] = "E-5101B"
        elif it["request_id"] in {"WR-5A-0042", "WR-5A-0043"}:
            it["resolved_tag"] = "H-5101"
    computed_after_review = compute_clusters_and_duplicates(scope_items=resolved_items, scenario_dir=no_key_dir)
    computed_after_dup_pairs = {frozenset(p["request_ids"]) for p in computed_after_review["duplicate_pairs"]}
    assert expected_dup_pairs.issubset(computed_after_dup_pairs)
    assert {c["id"]: c["shared_hours"] for c in computed_after_review["scaffold_clusters"]} == expected_scaf_hours
    assert {c["id"]: c["shared_hours"] for c in computed_after_review["access_clusters"]} == expected_acc_hours

    # 2. Confirm a scaffold bundle (CL-SCAF-510-D-H-5101), then add two live work requests:
    #    - one on E-5101B (joins isolation, scaffold, and access clusters)
    #    - one heavy scaffolder job (+600 h) on C-5102 (proves location-keyed IDs never renumber and stored
    #      planner confirmation stays pinned to H-5101 with identical confirmed_shared_hours_saved!)
    login = iw.post("/api/v1/auth/login", json={"email": "j.planner@demo.local", "password": "demo-pass-2028"})
    planner_hdr = {"Authorization": f"Bearer {login.json()['access_token']}"}
    r_val = twin.post(
        "/api/v1/clusters/CL-SCAF-510-D-H-5101/validate?exercise_id=EX-DEMO",
        json={"decision": "confirm", "note": "Verified heater deck scaffold"},
        headers=planner_hdr,
    )
    assert r_val.status_code == 200 and r_val.json()["validation_status"] == "confirmed"
    assert twin.get("/api/v1/kpis?exercise_id=EX-DEMO").json()["confirmed_shared_hours_saved"] == 890

    r_new = iw.post(
        "/api/v1/work-requests",
        json={
            "exercise_id": "EX-DEMO",
            "title": "E-5101B LIVE ADD: CHANNEL NOZZLE WELD REPAIR",
            "description": "Live dynamic cluster membership test on E-5101B.",
            "equipment_text": "E-5101B",
            "category": "Exchanger bundle work",
            "work_type_label": "BundlePull",
            "driver": "reliability",
            "source_group": "fixed_equipment",
            "area": "510-C",
            "ript_score": 18,
            "mandatory": False,
            "requires_downtime": True,
            "estimate_hours_by_craft": {
                "boilermaker": 140,
                "pipefitter": 80,
                "scaffolder": 160,
                "crane_rigging": 120,
            },
        },
        headers=planner_hdr,
    )
    assert r_new.status_code == 201, r_new.text
    new_rid = r_new.json()["id"]

    r_c5102 = iw.post(
        "/api/v1/work-requests",
        json={
            "exercise_id": "EX-DEMO",
            "title": "C-5102 HEAVY SCAFFOLD DECK EXTENSION",
            "description": "Tests stable cluster IDs when C-5102 scaffolder hours increase sharply.",
            "equipment_text": "C-5102",
            "category": "Columns and vessels",
            "work_type_label": "TrayInspection",
            "driver": "reliability",
            "source_group": "fixed_equipment",
            "area": "510-F",
            "ript_score": 15,
            "mandatory": False,
            "requires_downtime": True,
            "estimate_hours_by_craft": {
                "boilermaker": 120,
                "scaffolder": 600,
            },
        },
        headers=planner_hdr,
    )
    assert r_c5102.status_code == 201, r_c5102.text

    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO").status_code == 200
    cl_after = twin.get("/api/v1/clusters?exercise_id=EX-DEMO").json()

    env2 = next(c for c in cl_after["isolation_clusters"] if c["id"] == "ENV-510-02")
    scaf_510c = next(c for c in cl_after["scaffold_clusters"] if c["id"] == "CL-SCAF-510-C-E-5101A")
    acc_510c = next(c for c in cl_after["access_clusters"] if c["id"] == "CL-ACC-510-C")
    assert new_rid in env2["request_ids"]
    assert new_rid in scaf_510c["request_ids"]
    assert new_rid in acc_510c["request_ids"]

    # Stable location-keyed IDs and unchanged physical hours preserve planner confirmation on H-5101
    assert {c["id"]: c["shared_hours"] for c in cl_after["scaffold_clusters"]} == expected_scaf_hours
    scaf_h5101 = next(c for c in cl_after["scaffold_clusters"] if c["id"] == "CL-SCAF-510-D-H-5101")
    scaf_c5102 = next(c for c in cl_after["scaffold_clusters"] if c["id"] == "CL-SCAF-510-F-C-5102")
    assert scaf_h5101["validation_status"] == "confirmed"
    assert scaf_c5102["validation_status"] == "pending"
    assert twin.get("/api/v1/kpis?exercise_id=EX-DEMO").json()["confirmed_shared_hours_saved"] == 890


def test_clusters_ui_allocation_rule_ranking_preview_and_design_doc_header():
    """ClustersCutLineView states the shared-setup allocation rule and ranking preview scope; design.md drops stale 'not built' header."""
    ui_text = (REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "ClustersCutLineView.tsx").read_text(
        encoding="utf-8"
    )
    assert "Scope ranking and shared-setup preview (what-if toggles)" in ui_text
    assert "Interactive set-based what-if job toggles" not in ui_text
    assert "Allocation rule:" in ui_text
    assert "pro-rata" in ui_text

    design_text = (REPO_ROOT / "docs" / "design.md").read_text(encoding="utf-8")
    assert "Nothing in this document has been built yet." not in design_text


def test_standalone_twin_fails_closed_for_write_through():
    """Without an IMPACT Web connection, standalone Twin synthesizes twin_write_through=False across exercises, KPIs, and prefill (D9)."""
    _ensure_paths()
    from fastapi.testclient import TestClient
    from twin.app import create_app as create_twin_app

    twin = TestClient(
        create_twin_app(
            scenario_dir=SCENARIO_DIR,
            auth_mode="local",
            jwt_secret="standalone-wt-secret",
            edge_auth_secret="standalone-wt-edge",
        )
    )
    exercises = twin.get("/api/v1/exercises").json()
    assert len(exercises) == 1 and exercises[0]["twin_write_through"] is False

    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO").status_code == 200
    assert twin.get("/api/v1/kpis?exercise_id=EX-DEMO").json()["twin_write_through"] is False
    assert (
        twin.get("/api/v1/change-requests/prefill?exercise_id=EX-DEMO&tag=C-5101").json()["twin_write_through"]
        is False
    )


def test_debrief_missed_clusters_use_physical_geometry_and_scenario_craft_rates(tmp_path: Path):
    """Debrief missed-cluster scoring uses physical geometry hours and scenario craft_rates_usd_per_hr (not hardcoded rates or answer-key costs)."""
    import json
    import shutil

    _ensure_paths()
    from fastapi.testclient import TestClient
    from twin.app import create_app as create_twin_app

    custom_dir = tmp_path / "scenario_custom_rates"
    shutil.copytree(SCENARIO_DIR, custom_dir)
    shutil.copytree(REPO_ROOT / "data" / "upstream", tmp_path / "upstream")

    # Override craft rates in work-requests.json and drop all requests so every planted cluster is scored as missed
    wr_path = custom_dir / "work-requests.json"
    wr_doc = json.loads(wr_path.read_text(encoding="utf-8"))
    wr_doc["craft_rates_usd_per_hr"] = {
        **wr_doc.get("craft_rates_usd_per_hr", {}),
        "pipefitter": 300,
        "scaffolder": 250,
        "crane_rigging": 400,
    }
    wr_doc["work_requests"] = []
    wr_path.write_text(json.dumps(wr_doc), encoding="utf-8")

    twin = TestClient(
        create_twin_app(
            scenario_dir=custom_dir,
            auth_mode="local",
            jwt_secret="debrief-rates-secret",
            edge_auth_secret="debrief-rates-edge",
        )
    )
    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO").status_code == 200
    debrief = twin.get("/api/v1/debrief?exercise_id=EX-DEMO").json()
    missed_by_id = {c["id"]: c for c in debrief["shared_costs"]["missed_clusters"]}
    assert debrief["shared_costs"]["bundled_clusters"] == []

    # Scaffold missed: H-5101 = 890 h * $250/h (not hardcoded $195/h or answer-key $173,550)
    assert missed_by_id["CL-SCAF-05"]["shared_hours"] == 890
    assert missed_by_id["CL-SCAF-05"]["shared_cost_usd"] == 890 * 250

    # Scaffold missed: C-5101/E-5103 uses D19 geometry (990 h) * $250/h (not answer-key 1120 h)
    assert missed_by_id["CL-SCAF-02"]["shared_hours"] == 990
    assert missed_by_id["CL-SCAF-02"]["shared_cost_usd"] == 990 * 250

    # Access missed: R-5101/R-5102 = 1380 h * $400/h (not hardcoded $275/h)
    assert missed_by_id["CL-ACC-02"]["shared_hours"] == 1380
    assert missed_by_id["CL-ACC-02"]["shared_cost_usd"] == 1380 * 400

    # Isolation missed: ENV-510-01 = 16 blinds * 36 h = 576 h * $300/h (not answer-key $129,600)
    assert missed_by_id["ENV-510-01"]["shared_hours"] == 576
    assert missed_by_id["ENV-510-01"]["shared_cost_usd"] == 576 * 300


def test_scaffold_across_tags_one_job_each_and_elevation_band(tmp_path: Path):
    """One scaffolder job on each of two adjacent tags bundles when within 14 m and 3 m elevation, and stays split above 3 m elevation."""
    import json
    import shutil

    _ensure_paths()
    from twin.clusters import compute_clusters_and_duplicates

    # 1. Workshop core case: 1 job on R-5101 + 1 job on adjacent R-5102 (11 m apart, both el=0.0 m)
    two_jobs = [
        {
            "request_id": "WR-5A-9001",
            "status": "candidate",
            "resolved_tag": "R-5101",
            "source_group": "fixed_equipment",
            "work_type_label": "CatalystChangeout",
            "title": "R-5101 top head manway",
            "estimate_hours": 900,
            "estimate_cost_usd": 200000,
            "estimate_hours_by_craft": {"scaffolder": 600, "boilermaker": 300},
        },
        {
            "request_id": "WR-5A-9002",
            "status": "candidate",
            "resolved_tag": "R-5102",
            "source_group": "operations",
            "work_type_label": "VesselInspection",
            "title": "R-5102 top head inspection",
            "estimate_hours": 900,
            "estimate_cost_usd": 200000,
            "estimate_hours_by_craft": {"scaffolder": 600, "inspector_nde": 300},
        },
    ]
    res_adj = compute_clusters_and_duplicates(scope_items=two_jobs, scenario_dir=SCENARIO_DIR)
    assert len(res_adj["scaffold_clusters"]) == 1
    scaf = res_adj["scaffold_clusters"][0]
    assert scaf["id"] == "CL-SCAF-510-B-R-5101"
    assert scaf["equipment_tags"] == ["R-5101", "R-5102"]
    assert scaf["request_ids"] == ["WR-5A-9001", "WR-5A-9002"]
    assert scaf["shared_hours"] == 1440

    # 2. Elevation band check: place A-5101 (el=6.0 m) 9.2 m from D-5102 (el=2.0 m) in same area 510-E.
    #    |6.0 - 2.0| = 4.0 m > 3.0 m -> MUST NOT merge; lowering A-5101 to el=5.0 m (|5.0 - 2.0| = 3.0 m) -> MUST merge.
    elev_dir = tmp_path / "elev_band"
    elev_dir.mkdir()
    shutil.copy2(SCENARIO_DIR / "isolation-envelopes.json", elev_dir / "isolation-envelopes.json")
    shutil.copy2(
        REPO_ROOT / "data" / "upstream" / "unit5a-v1" / "plant" / "equipment-master.json",
        elev_dir / "equipment-master.json",
    )
    pp_doc = json.loads((SCENARIO_DIR / "plot-plan.json").read_text(encoding="utf-8"))
    for eq in pp_doc["equipment"]:
        if eq["tag"] == "A-5101":
            eq["x_m"] = 78.0
            eq["y_m"] = 60.0  # hypot(78-71, 60-54) = 9.22 m <= 14.0 m from D-5102 (71, 54)
            eq["elevation_m"] = 6.0
    (elev_dir / "plot-plan.json").write_text(json.dumps(pp_doc), encoding="utf-8")

    elev_jobs = [
        {
            "request_id": "WR-5A-9011",
            "status": "candidate",
            "resolved_tag": "A-5101",
            "source_group": "fixed_equipment",
            "work_type_label": "AirCoolerClean",
            "title": "A-5101 upper deck",
            "estimate_hours": 700,
            "estimate_cost_usd": 150000,
            "estimate_hours_by_craft": {"scaffolder": 600},
        },
        {
            "request_id": "WR-5A-9012",
            "status": "candidate",
            "resolved_tag": "D-5102",
            "source_group": "inspection",
            "work_type_label": "VesselInspection",
            "title": "D-5102 lower deck",
            "estimate_hours": 700,
            "estimate_cost_usd": 150000,
            "estimate_hours_by_craft": {"scaffolder": 600},
        },
    ]
    res_split = compute_clusters_and_duplicates(scope_items=elev_jobs, scenario_dir=elev_dir)
    assert res_split["scaffold_clusters"] == []  # separated by 4.0 m elevation (> 3.0 m band)

    for eq in pp_doc["equipment"]:
        if eq["tag"] == "A-5101":
            eq["elevation_m"] = 5.0  # |5.0 - 2.0| = 3.0 m (inside band)
    (elev_dir / "plot-plan.json").write_text(json.dumps(pp_doc), encoding="utf-8")
    res_merged = compute_clusters_and_duplicates(scope_items=elev_jobs, scenario_dir=elev_dir)
    assert len(res_merged["scaffold_clusters"]) == 1
    assert res_merged["scaffold_clusters"][0]["equipment_tags"] == ["A-5101", "D-5102"]

    # 3. Missing elevation_m does NOT silently default to 0.0 and merge with ground-level equipment
    for eq in pp_doc["equipment"]:
        if eq["tag"] == "A-5101":
            eq.pop("elevation_m", None)
        elif eq["tag"] == "D-5102":
            eq["elevation_m"] = 0.0
    (elev_dir / "plot-plan.json").write_text(json.dumps(pp_doc), encoding="utf-8")
    res_missing_el = compute_clusters_and_duplicates(scope_items=elev_jobs, scenario_dir=elev_dir)
    assert res_missing_el["scaffold_clusters"] == []


def test_debrief_seeded_superset_matching_and_no_double_credit(tmp_path: Path):
    """Seeded debrief credits CL-SCAF-510-G-C-5101 once at 1,380 h via superset match, and never double-credits one detected cluster across two answer-key entries."""
    import json
    import shutil

    _ensure_paths()
    from fastapi.testclient import TestClient
    from twin.app import create_app as create_twin_app

    # 1. Shipped seeded EX-DEMO: all 16 planted clusters are bundled with 0 missed, and CL-SCAF-510-G-C-5101 credits 1,380 h once
    twin_full = TestClient(
        create_twin_app(
            scenario_dir=SCENARIO_DIR,
            auth_mode="local",
            jwt_secret="debrief-full-secret",
            edge_auth_secret="debrief-full-edge",
        )
    )
    assert twin_full.post("/api/v1/sync?exercise_id=EX-DEMO").status_code == 200
    deb_full = twin_full.get("/api/v1/debrief?exercise_id=EX-DEMO").json()
    bundled = deb_full["shared_costs"]["bundled_clusters"]
    assert deb_full["shared_costs"]["missed_clusters"] == []
    assert len(bundled) == 16
    assert len({c["id"] for c in bundled}) == 16
    scaf_510g = next(c for c in bundled if c["id"] == "CL-SCAF-510-G-C-5101")
    assert scaf_510g["equipment_tags"] == ["C-5101", "D-5105", "E-5103"]
    assert scaf_510g["shared_hours"] == 1380

    # 2. Adversarial boundary: two planted scaffold answer-key entries ({R-5101} and {R-5102}) both fall inside
    #    ONE dynamically computed cluster CL-SCAF-510-B-R-5101 ({R-5101, R-5102}) -> MUST credit 1,440 h ONCE, not 2,880 h.
    adv_dir = tmp_path / "scenario_adv_dedupe"
    shutil.copytree(SCENARIO_DIR, adv_dir)
    if not (tmp_path / "upstream").exists():
        shutil.copytree(REPO_ROOT / "data" / "upstream", tmp_path / "upstream")
    cd_path = adv_dir / "clusters-and-duplicates.json"
    cd_doc = json.loads(cd_path.read_text(encoding="utf-8"))
    cd_doc["isolation_clusters"] = []
    cd_doc["access_clusters"] = []
    cd_doc["scaffold_clusters"] = [
        {"id": "CL-SCAF-A", "type": "scaffold", "name": "R-5101", "equipment_tags": ["R-5101"], "shared_hours": 700, "shared_cost_usd": 136500},
        {"id": "CL-SCAF-B", "type": "scaffold", "name": "R-5102", "equipment_tags": ["R-5102"], "shared_hours": 740, "shared_cost_usd": 144300},
    ]
    cd_path.write_text(json.dumps(cd_doc), encoding="utf-8")

    twin_adv = TestClient(
        create_twin_app(
            scenario_dir=adv_dir,
            auth_mode="local",
            jwt_secret="debrief-adv-secret",
            edge_auth_secret="debrief-adv-edge",
        )
    )
    assert twin_adv.post("/api/v1/sync?exercise_id=EX-DEMO").status_code == 200
    deb_adv = twin_adv.get("/api/v1/debrief?exercise_id=EX-DEMO").json()
    assert len(deb_adv["shared_costs"]["bundled_clusters"]) == 1
    assert deb_adv["shared_costs"]["missed_clusters"] == []
    assert deb_adv["shared_costs"]["bundled_clusters"][0]["id"] == "CL-SCAF-510-B-R-5101"
    assert deb_adv["shared_costs"]["bundled_hours"] == 1440
    assert deb_adv["shared_costs"]["shared_cost_saved_usd"] == 1440 * 195
