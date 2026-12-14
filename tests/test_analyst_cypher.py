"""Tests for D25 scoped native Relate graph and validated read-only Cypher route (PR 5)."""
from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = str(ROOT / "apps/twin/backend")
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

from twin.analyst_cypher import (  # noqa: E402
    CYPHER_NODE_LABELS,
    CYPHER_REL_TYPES,
    CypherGraphCache,
    cypher_schema_prompt,
    render_cypher_result,
    run_cypher,
    validate_turnaround_cypher,
)
from twin.analyst_query import InvalidRead, Result  # noqa: E402
from twin.analyst_sources import Evidence, FIELDS  # noqa: E402
from twin.app import create_app  # noqa: E402
from twin.asset_context import build_equipment_adjacency  # noqa: E402
from twin.planning_evidence import PlanningQuestion  # noqa: E402

HAS_RELATE = shutil.which("relate") is not None


@pytest.fixture(scope="module")
def evidence_t0():
    with pytest.MonkeyPatch.context() as env:
        for name in ("PPC_OBSERVABLE_API_URL", "PPC_ROLE", "DECISION_ENV_FILE", "DECISION_API_KEY", "DECIDER_API_KEY"):
            env.delenv(name, raising=False)
        env.setenv("DEMO_OPEN_ACCESS", "true")
        app = create_app(scenario_dir=ROOT / "data/scenario", auth_mode="local")
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        st = app.state
        q = PlanningQuestion(panel="pack", tag="E-5101B", request_id="WR-5A-0147", as_of_month="T-0", shift=25, question="seed")
        return Evidence(st, q, st.store.list_equipment(), build_equipment_adjacency(st.scenario_dir))


@pytest.fixture(scope="module")
def evidence_t3():
    with pytest.MonkeyPatch.context() as env:
        for name in ("PPC_OBSERVABLE_API_URL", "PPC_ROLE", "DECISION_ENV_FILE", "DECISION_API_KEY", "DECIDER_API_KEY"):
            env.delenv(name, raising=False)
        env.setenv("DEMO_OPEN_ACCESS", "true")
        app = create_app(scenario_dir=ROOT / "data/scenario", auth_mode="local")
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        st = app.state
        q = PlanningQuestion(panel="pack", tag="E-5101B", request_id="WR-5A-0147", as_of_month="T-3", shift=25, question="seed")
        return Evidence(st, q, st.store.list_equipment(), build_equipment_adjacency(st.scenario_dir))


def test_cypher_schema_covers_all_21_tables_and_has_no_row_data() -> None:
    assert len(CYPHER_NODE_LABELS) == len(FIELDS) == 21
    assert "FOR_WORK" not in CYPHER_REL_TYPES
    prompt = cypher_schema_prompt()
    for lbl in CYPHER_NODE_LABELS:
        assert lbl in prompt
    for forbidden in ("WR-5A-", "ACT-5A-", "PO-REF-A-", "E-5101B"):
        assert forbidden not in prompt


@pytest.mark.parametrize(
    "bad_query",
    [
        "CREATE (n:Equipment {tag: 'E-9999'}) RETURN n",
        "MATCH (e:Equipment) DETACH DELETE e RETURN count(e)",
        "MATCH (e:Equipment) SET e.area = '510-Z' RETURN e",
        "MATCH (e:Equipment) RETURN e; MATCH (w:Work) RETURN w",
        "MATCH (e:Equipment) RETURN e UNION MATCH (w:Work) RETURN w",
        "UNWIND [1, 2, 3] AS x RETURN x",
        "MATCH (e:Equipment) WHERE EXISTS { MATCH (w:Work) RETURN w } RETURN e",
        "MATCH (e:Equipment) RETURN COUNT { MATCH (w:Work) RETURN w }",
        "MATCH (e:Equipment)-[:CONNECTED_TO*]->(f:Equipment) RETURN e.tag, f.tag",
        "MATCH (e:Equipment)-[:CONNECTED_TO*1..10]->(f:Equipment) RETURN e.tag, f.tag",
        "MATCH (n:UnknownLabel) RETURN n.id",
        "MATCH (p:Permit)-[:FOR_WORK]->(w:Work) RETURN p.id, w.id",
        "MATCH (e:Equipment) RETURN e.secret_column",
        "MATCH (e:Equipment) /* comment */ RETURN e.tag",
        "CALL db.labels() YIELD label RETURN label",
    ],
)
def test_adversarial_and_unknown_schema_cypher_is_refused(bad_query: str) -> None:
    with pytest.raises((InvalidRead, ValueError)):
        validate_turnaround_cypher(bad_query)


def test_valid_cypher_caps_limit_and_normalizes() -> None:
    q = validate_turnaround_cypher("MATCH (e:Equipment) RETURN e.tag ORDER BY e.tag LIMIT 999")
    assert "LIMIT 100" in q
    q2 = validate_turnaround_cypher("MATCH (e:Equipment) RETURN e.tag")
    assert q2.endswith("LIMIT 50")


@pytest.mark.skipif(not HAS_RELATE, reason="relate CLI not installed")
def test_cross_table_cypher_finds_equipment_with_open_repair_and_late_order(evidence_t0) -> None:
    cache = CypherGraphCache(max_entries=2)
    try:
        cypher = (
            "MATCH (r:Repair {closed: false})-[:ON_EQUIPMENT]->(e:Equipment)<-[:FOR_EQUIPMENT]-(o:Order {late: true}) "
            "RETURN DISTINCT e.tag AS tag, r.id AS repair, o.id AS order_id ORDER BY e.tag"
        )
        t0 = time.perf_counter()
        validated, rows, reading = run_cypher(evidence_t0, cypher, cache=cache, cache_key=("T-0", "facilitator", 1))
        first_ms = (time.perf_counter() - t0) * 1000.0

        tags = [row["tag"] for row in rows]
        assert tags == ["E-5101B", "H-5101"]
        assert "Repair" in reading or "Equipment" in reading

        res = Result()
        render_cypher_result(res, validated, rows)
        assert len(res.tables) == 1
        assert res.tables[0]["rows"][0][0] == "E-5101B"

        # Second call hits cache and stays fast
        t1 = time.perf_counter()
        _, rows2, _ = run_cypher(evidence_t0, cypher, cache=cache, cache_key=("T-0", "facilitator", 1))
        cached_ms = (time.perf_counter() - t1) * 1000.0
        assert rows2 == rows
        assert cached_ms < first_ms + 500
    finally:
        cache.close()


@pytest.mark.skipif(not HAS_RELATE, reason="relate CLI not installed")
def test_computed_pressure_margin_and_multi_group_work_summary_in_cypher(evidence_t0) -> None:
    cache = CypherGraphCache(max_entries=2)
    try:
        margin_q = (
            "MATCH (e:Equipment) WHERE e.design_barg IS NOT NULL AND e.operating_barg IS NOT NULL "
            "RETURN e.tag AS tag, e.design_barg - e.operating_barg AS margin "
            "ORDER BY margin ASC, e.tag ASC LIMIT 5"
        )
        _, rows, _ = run_cypher(evidence_t0, margin_q, cache=cache, cache_key=("T-0", "facilitator", 1))
        assert len(rows) == 5
        assert rows[0]["tag"] == "D-5101"
        assert float(rows[0]["margin"]) == 4.5

        multi_q = (
            "MATCH (w:Work) WHERE w.mandatory = true AND w.risk = 'High' "
            "RETURN count(w) AS jobs, sum(w.cost) AS total_cost"
        )
        _, rows2, _ = run_cypher(evidence_t0, multi_q, cache=cache, cache_key=("T-0", "facilitator", 1))
        assert int(rows2[0]["jobs"]) == 64
        assert int(round(float(rows2[0]["total_cost"]))) == 9884580
    finally:
        cache.close()


@pytest.mark.skipif(not HAS_RELATE, reason="relate CLI not installed")
def test_cypher_graph_respects_t3_date_cutoff_isolation(evidence_t3) -> None:
    cache = CypherGraphCache(max_entries=2)
    try:
        _, rows, _ = run_cypher(
            evidence_t3,
            "MATCH (w:Work) RETURN count(w) AS n",
            cache=cache,
            cache_key=("T-3", "facilitator", 1),
        )
        # At T-3, current T-0 work requests are not issued and must not leak into the graph.
        assert int(rows[0]["n"]) == 0
    finally:
        cache.close()


@pytest.mark.skipif(not HAS_RELATE, reason="relate CLI not installed")
def test_relate_read_only_engine_blocks_write_even_if_validator_bypassed(evidence_t0) -> None:
    cache = CypherGraphCache(max_entries=2)
    try:
        db_path = cache.get_or_build(evidence_t0, cache_key=("T-0", "facilitator", 1))
        with pytest.raises(RuntimeError):
            cache.execute_raw_readonly(db_path, "CREATE (e:Equipment {tag: 'E-9999'}) RETURN e.tag")
    finally:
        cache.close()
