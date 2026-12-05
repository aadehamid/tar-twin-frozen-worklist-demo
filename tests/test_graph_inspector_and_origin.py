"""Tests for Graph Node Inspector metadata, sync AI-cache upgrade, and Code vs AI provenance."""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
TWIN_BACKEND = REPO_ROOT / "apps" / "twin" / "backend"
IW_BACKEND = REPO_ROOT / "apps" / "impactweb" / "backend"
for p in (TWIN_BACKEND, IW_BACKEND):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from impactweb.app import create_app as create_iw_app  # noqa: E402
from twin.app import create_app as create_twin_app  # noqa: E402
from twin.clients import CmmsClient, ImpactWebClient  # noqa: E402
from twin.sync import SyncEngine  # noqa: E402

SCENARIO_DIR = REPO_ROOT / "data" / "scenario"
SHAPES_PATH = REPO_ROOT / "specs" / "shapes.ttl"


def test_sync_upgrades_cached_items_when_ai_turns_on_and_preserves_provenance(tmp_path: Path) -> None:
    iw_app = create_iw_app(
        database_url=f"sqlite:///{tmp_path / 'iw.db'}",
        scenario_dir=SCENARIO_DIR,
        auth_mode="local",
        twin_sync_token="sync-tok",
        twin_raise_token="raise-tok",
    )
    iw_tc = TestClient(iw_app)
    iw_client = ImpactWebClient(base_url="http://testserver", sync_token="sync-tok", http_client=iw_tc)
    cmms_client = CmmsClient(base_url="http://testserver", sync_token="sync-tok", http_client=iw_tc)
    twin_app = create_twin_app(
        scenario_dir=SCENARIO_DIR,
        shapes_path=SHAPES_PATH,
        impactweb_client=iw_client,
        cmms_client=cmms_client,
        auth_mode="local",
    )
    tc = TestClient(twin_app)

    # Step 1: initial sync with use_ai=False leaves all 200 items deterministic-only
    # Unmatched rows MUST be stamped code_unmatched (never ai_abstained when AI never ran)
    r0 = tc.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=false")
    assert r0.status_code == 200
    assert r0.json()["ai_used"] is False
    sum0 = tc.get("/api/v1/matching/summary?exercise_id=EX-DEMO").json()
    assert sum0["by_origin"] == {
        "deterministic_code": 186,
        "code_unmatched": 14,
        "ai_proposed": 0,
        "ai_abstained": 0,
        "ai_rejected": 0,
        "human_override": 0,
    }

    # Step 2: subsequent sync with use_ai=True MUST NOT hit the version cache; it upgrades unresolved items to AI
    r1 = tc.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=true")
    assert r1.status_code == 200
    assert r1.json()["ai_used"] is True
    sum1 = tc.get("/api/v1/matching/summary?exercise_id=EX-DEMO").json()
    assert sum1["by_origin"] == {
        "deterministic_code": 146,
        "code_unmatched": 0,
        "ai_proposed": 47,
        "ai_abstained": 7,
        "ai_rejected": 0,
        "human_override": 0,
    }
    assert sum(sum1["by_origin"].values()) == sum1["total_active"] == 200

    # Verify AI-abstained items do NOT receive a sneaky fuzzy fallback proposal
    items = tc.get("/api/v1/scope-items?exercise_id=EX-DEMO").json()
    abstained = [it for it in items if it["classification_origin"] == "ai_abstained"]
    assert len(abstained) == 7
    for ab in abstained:
        assert ab["proposal"] is None
        assert ab["match_method"] == "unmatched"

    # Verify AI-proposed items carry picked_tag, model_version, source, and evidence_text on ai_proposal
    ai_items = [it for it in items if it["classification_origin"] == "ai_proposed"]
    assert len(ai_items) == 47
    for ai_it in ai_items[:5]:
        ap = ai_it["mapping_trace"]["ai_proposal"]
        assert ap is not None
        assert ap["picked_tag"] == ai_it["proposal"]["tag"]
        assert ap["model_version"]
        assert ap["source"] == "recorded_fixture"
        assert ai_it["ai_source"] == "recorded_fixture"

    # Verify featured_walkthrough returns a distinct deterministic item and AI-proposed item
    fw = tc.get("/api/v1/matching/featured-walkthrough?exercise_id=EX-DEMO").json()
    assert fw["deterministic"]["request_id"] != fw["ai_decider"]["request_id"]
    assert fw["ai_decider"]["location"]["tag"] is not None

    # Verify exported Cypher includes classification_origin and ai_source on ScopeItem nodes
    cypher = tc.get("/api/v1/graph/export.cypher?exercise_id=EX-DEMO").text
    assert "classification_origin:" in cypher
    assert "ai_source:" in cypher


def test_classification_origin_edge_cases_rejected_unavailable_legacy_and_override() -> None:
    # 1. Checker-rejected AI verdict must stamp ai_rejected, never ai_abstained
    rejected_item = {
        "match_status": "needs_review",
        "match_method": "unmatched",
        "proposal": None,
        "mapping_trace": {
            "ai_proposal": {"source": "live_ai", "verdict": {"outcome": "rejected", "kind": "incompatible_class"}},
        },
    }
    SyncEngine._stamp_classification(rejected_item)
    assert rejected_item["classification_origin"] == "ai_rejected"
    assert rejected_item["ai_source"] == "live_ai"

    # 2. Failed live AI call must stamp ai_source == unavailable rather than claiming zero AI calls
    unavail_item = {
        "match_status": "needs_review",
        "match_method": "fuzzy",
        "proposal": {"tag": "E-5101B", "method": "fuzzy"},
        "mapping_trace": {"ai_proposal": None, "ai_error": "Live AI endpoint unavailable"},
    }
    SyncEngine._stamp_classification(unavail_item)
    assert unavail_item["classification_origin"] == "deterministic_code"
    assert unavail_item["ai_source"] == "unavailable"

    # 3. Legacy hydrated ai_proposal without source must stamp ai_source == unknown (never guess recorded_fixture)
    legacy_item = {
        "match_status": "needs_review",
        "match_method": "ai",
        "proposal": {"tag": "E-5101B", "method": "ai"},
        "mapping_trace": {"ai_proposal": {"model": "legacy-model", "verdict": {"outcome": "proposal", "tag": "E-5101B"}}},
    }
    SyncEngine._stamp_classification(legacy_item)
    assert legacy_item["classification_origin"] == "ai_proposed"
    assert legacy_item["ai_source"] == "unknown"

    # 4. Human override (different tag or rejected) stamps human_override
    human_item = {
        "match_status": "accepted",
        "match_method": "human_review",
        "resolved_tag": "R-5102",
        "proposal": {"tag": "R-5101", "method": "ai"},
        "mapping_trace": {"ai_proposal": {"source": "recorded_fixture", "verdict": {"outcome": "proposal", "tag": "R-5101"}}},
    }
    SyncEngine._stamp_classification(human_item)
    assert human_item["classification_origin"] == "human_override"


def test_live_ai_unconfigured_and_decide_review_override_end_to_end(tmp_path: Path) -> None:
    from twin.graph_store import MemoryPlantStore
    from twin.matcher import AiClientConfig, MatchingPipeline
    from twin.plant_loader import build_plant_graph

    store = MemoryPlantStore(shapes_path=SHAPES_PATH)
    store.load_plant_graph(build_plant_graph(SCENARIO_DIR))

    # Build real ImpactWeb + CMMS clients
    iw_app = create_iw_app(
        database_url=f"sqlite:///{tmp_path / 'iw2.db'}",
        scenario_dir=SCENARIO_DIR,
        auth_mode="local",
        twin_sync_token="sync-tok",
        twin_raise_token="raise-tok",
    )
    iw_tc = TestClient(iw_app)
    iw_client = ImpactWebClient(base_url="http://testserver", sync_token="sync-tok", http_client=iw_tc)
    cmms_client = CmmsClient(base_url="http://testserver", sync_token="sync-tok", http_client=iw_tc)

    pipeline = MatchingPipeline(
        cmms_rows=cmms_client.list_equipment(),
        plant_equipment=store.list_equipment(),
        envelopes=store.list_envelopes(),
        ai_config=AiClientConfig(api_key="", decider_url="", decider_model="mock"),
        recorded_ai_responses={},
    )
    res = pipeline.match_work_request(
        {
            "id": "WR-5A-LIVE-ERR",
            "title": "Check middle feed effluent exchanger",
            "description": "Pull bundle for cleaning",
            "equipment_text": "feed eff middle shell",
            "area": "510-C",
            "work_type_label": "BundlePull",
            "updated_at": "",
        },
        use_ai=True,
        live_ai=True,
    )
    assert res["mapping_trace"]["ai_error"]
    SyncEngine._stamp_classification(res)
    assert res["ai_source"] == "unavailable"

    # End-to-end decide_review: accepting with a different tag from proposal stamps human_override
    engine = SyncEngine(
        plant_store=store,
        scenario_dir=SCENARIO_DIR,
        impactweb_client=iw_client,
        cmms_client=cmms_client,
    )
    engine.sync_exercise("EX-DEMO", use_ai=True)
    ai_items = [it for it in engine.list_scope_items("EX-DEMO") if it["classification_origin"] == "ai_proposed"]
    target = ai_items[0]
    other_tag = "R-5102" if target["proposal"]["tag"] != "R-5102" else "R-5101"
    decided = engine.decide_review(
        exercise_id="EX-DEMO",
        request_id=target["request_id"],
        action="accept",
        tag=other_tag,
        reviewer="j.planner@demo.local",
        reason="Manual override during review",
    )
    assert decided["match_method"] == "human_review"
    assert decided["classification_origin"] == "human_override"


def test_planner_decision_before_ai_sync_never_relabels_as_ai_proposed(tmp_path: Path) -> None:
    from twin.graph_store import MemoryPlantStore
    from twin.plant_loader import build_plant_graph

    store = MemoryPlantStore(shapes_path=SHAPES_PATH)
    store.load_plant_graph(build_plant_graph(SCENARIO_DIR))
    iw_app = create_iw_app(
        database_url=f"sqlite:///{tmp_path / 'iw3.db'}",
        scenario_dir=SCENARIO_DIR,
        auth_mode="local",
        twin_sync_token="sync-tok",
        twin_raise_token="raise-tok",
    )
    iw_tc = TestClient(iw_app)
    engine = SyncEngine(
        plant_store=store,
        scenario_dir=SCENARIO_DIR,
        impactweb_client=ImpactWebClient(base_url="http://testserver", sync_token="sync-tok", http_client=iw_tc),
        cmms_client=CmmsClient(base_url="http://testserver", sync_token="sync-tok", http_client=iw_tc),
    )

    # 1. Sync rules-only (no AI)
    engine.sync_exercise("EX-DEMO", use_ai=False)
    fuzzy_items = [it for it in engine.list_scope_items("EX-DEMO") if it["match_method"] == "fuzzy"]
    target = fuzzy_items[0]

    # 2. Planner accepts the deterministic fuzzy proposal before AI ever ran
    engine.decide_review(
        exercise_id="EX-DEMO",
        request_id=target["request_id"],
        action="accept",
        reviewer="j.planner@demo.local",
        reason="Confirmed fuzzy code candidate",
    )

    # 3. Later sync turns AI on: the already-decided row must NOT be relabeled ai_proposed
    engine.sync_exercise("EX-DEMO", use_ai=True)
    after = engine.get_scope_item("EX-DEMO", target["request_id"])
    assert after is not None
    assert after["resolved_tag"] == target["proposal"]["tag"]
    assert after["classification_origin"] == "human_override"
    assert after["match_method"] != "ai"
