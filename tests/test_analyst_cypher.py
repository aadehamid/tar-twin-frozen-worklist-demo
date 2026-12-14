"""Tests for D25 scoped native Relate graph and validated read-only Cypher route (PR 5)."""
from __future__ import annotations

import shutil
import sys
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
    default_cache_key,
    render_cypher_result,
    run_cypher,
    validate_turnaround_cypher,
)
from twin.analyst_guards import HardGuardError  # noqa: E402
from twin.analyst_query import InvalidRead, Result  # noqa: E402
from twin.analyst_sources import Evidence, FIELDS  # noqa: E402
from twin.app import create_app  # noqa: E402
from twin.asset_context import build_equipment_adjacency  # noqa: E402
from twin.observable import EvidenceUnavailable  # noqa: E402
from twin.planning_evidence import PlanningQuestion  # noqa: E402


def _make_evidence(*, as_of_month: str = "T-0", ppc_role: str | None = None, scenario: str = "hold") -> Evidence:
    with pytest.MonkeyPatch.context() as env:
        for name in ("PPC_OBSERVABLE_API_URL", "PPC_ROLE", "DECISION_ENV_FILE", "DECISION_API_KEY", "DECIDER_API_KEY"):
            env.delenv(name, raising=False)
        env.setenv("DEMO_OPEN_ACCESS", "true")
        if ppc_role:
            env.setenv("PPC_ROLE", ppc_role)
        app = create_app(scenario_dir=ROOT / "data/scenario", auth_mode="local")
        app.state.sync_engine.sync_exercise(use_ai=True, live_ai=False)
        st = app.state
        q = PlanningQuestion(
            panel="pack",
            tag="E-5101B",
            request_id="WR-5A-0147",
            as_of_month=as_of_month,
            shift=25,
            scenario=scenario,
            question="seed",
        )
        return Evidence(st, q, st.store.list_equipment(), build_equipment_adjacency(st.scenario_dir))


@pytest.fixture(scope="module")
def evidence_t0():
    return _make_evidence(as_of_month="T-0")


@pytest.fixture(scope="module")
def evidence_t3():
    return _make_evidence(as_of_month="T-3")


def test_relate_cli_is_installed_for_cypher_tests() -> None:
    assert shutil.which("relate") is not None, "relate CLI must be on PATH for PR 5 Cypher tests"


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
        "MATCH (e:Equipment) RETURN CASE WHEN e.area = '510-C' THEN 1 ELSE 0 END",
        "MATCH (e:Equipment)-[:CONNECTED_TO*]->(f:Equipment) RETURN e.tag, f.tag",
        "MATCH (e:Equipment)-[:CONNECTED_TO*1..10]->(f:Equipment) RETURN e.tag, f.tag",
        "MATCH (n:UnknownLabel) RETURN n.id",
        "MATCH (n:Nope {area: toLower('510-C')}) RETURN n.id",
        "MATCH (n) WHERE n:Nope RETURN n.id",
        "MATCH (e:Equipment) RETURN e['tag']",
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


def test_cross_table_cypher_uses_default_cache_key_and_hits_cache(evidence_t0) -> None:
    cache = CypherGraphCache(max_entries=2)
    try:
        cypher = (
            "MATCH (r:Repair {closed: false})-[:ON_EQUIPMENT]->(e:Equipment)<-[:FOR_EQUIPMENT]-(o:Order {late: true}) "
            "RETURN DISTINCT e.tag AS tag, r.id AS repair, o.id AS order_id ORDER BY e.tag"
        )
        # Exercise default_cache_key (cache_key=None)
        validated, rows, reading = run_cypher(evidence_t0, cypher, cache=cache)
        assert cache.build_count == 1
        assert [row["tag"] for row in rows] == ["E-5101B", "H-5101"]
        assert "Repair" in reading and "Equipment" in reading

        res = Result()
        render_cypher_result(res, validated, rows)
        assert len(res.tables) == 1
        assert res.tables[0]["rows"][0][0] == "E-5101B"

        # Second call with default cache key MUST hit the cache (build_count stays 1)
        _, rows2, _ = run_cypher(evidence_t0, cypher, cache=cache)
        assert cache.build_count == 1
        assert rows2 == rows

        # Changing scenario changes default_cache_key
        ev_refill = _make_evidence(as_of_month="T-0", scenario="refill")
        assert default_cache_key(ev_refill) != default_cache_key(evidence_t0)
    finally:
        cache.close()


def test_named_parameters_and_computed_pressure_margin_in_cypher(evidence_t0) -> None:
    cache = CypherGraphCache(max_entries=2)
    try:
        param_q = (
            "MATCH (w:Work) WHERE w.area = $area AND w.mandatory = true "
            "RETURN count(w) AS jobs, sum(w.cost) AS total_cost"
        )
        _, rows, _ = run_cypher(evidence_t0, param_q, params={"area": "510-C"}, cache=cache)
        assert int(rows[0]["jobs"]) == 16

        margin_q = (
            "MATCH (e:Equipment) WHERE e.design_barg IS NOT NULL AND e.operating_barg IS NOT NULL "
            "RETURN e.tag AS tag, e.design_barg - e.operating_barg AS margin "
            "ORDER BY margin ASC, e.tag ASC LIMIT 5"
        )
        _, rows2, _ = run_cypher(evidence_t0, margin_q, cache=cache)
        assert len(rows2) == 5
        assert rows2[0]["tag"] == "D-5101"
        assert float(rows2[0]["margin"]) == 4.5
    finally:
        cache.close()


def test_cypher_refuses_unknown_entity_ids_and_domain_guards(evidence_t0) -> None:
    cache = CypherGraphCache(max_entries=2)
    try:
        with pytest.raises(InvalidRead, match="Unknown or unauthorized entity"):
            run_cypher(evidence_t0, "MATCH (w:Work {id: 'WR-5A-9999'}) RETURN w.id", cache=cache)
        with pytest.raises(InvalidRead, match="Unknown or unauthorized entity"):
            run_cypher(evidence_t0, "MATCH (e:Equipment {tag: $t}) RETURN e.tag", params={"t": "E-9901"}, cache=cache)
        with pytest.raises(HardGuardError):
            run_cypher(
                evidence_t0,
                "MATCH (w:Work) RETURN sum(w.cost) AS c",
                question="Convert total request cost into EUR",
                cache=cache,
            )
    finally:
        cache.close()


def test_cypher_refuses_unavailable_evidence_at_t3_and_restricted_role(evidence_t3) -> None:
    cache = CypherGraphCache(max_entries=4)
    try:
        # At T-3, current T-0 Work is unavailable and MUST refuse (not return a false 0).
        with pytest.raises(EvidenceUnavailable, match="Work"):
            run_cypher(evidence_t3, "MATCH (w:Work) RETURN count(w) AS n", cache=cache)

        # Contractor Reviewer cannot access restricted tables (e.g. Orders or History depending on role policy).
        ev_contractor = _make_evidence(as_of_month="T-0", ppc_role="Contractor Reviewer")
        entry = cache.acquire(ev_contractor, cache_key=default_cache_key(ev_contractor))
        unavailable = set(entry.unavailable)
        cache.release(entry)
        # Verify role-isolated cache key differs from facilitator and any unavailable table refuses cleanly.
        assert default_cache_key(ev_contractor) != default_cache_key(evidence_t3)
        for lbl in sorted(unavailable):
            with pytest.raises(EvidenceUnavailable, match=lbl):
                run_cypher(ev_contractor, f"MATCH (n:{lbl}) RETURN count(n) AS c", cache=cache)
    finally:
        cache.close()


def test_relate_read_only_engine_blocks_write_even_if_validator_bypassed(evidence_t0) -> None:
    cache = CypherGraphCache(max_entries=2)
    try:
        db_path = cache.get_or_build(evidence_t0, cache_key=default_cache_key(evidence_t0))
        with pytest.raises(RuntimeError):
            cache.execute_raw_readonly(db_path, "CREATE (e:Equipment {tag: 'E-9999'}) RETURN e.tag")
    finally:
        cache.close()
