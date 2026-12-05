"""Tests for P&ID sheet contextualization in the Digital Twin plant graph, SHACL guard, Neo4j loader, and UI."""

from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
TWIN_BACKEND = REPO_ROOT / "apps" / "twin" / "backend"
if str(TWIN_BACKEND) not in sys.path:
    sys.path.insert(0, str(TWIN_BACKEND))

from twin.app import create_app as create_twin_app  # noqa: E402
from twin.graph_store import MemoryPlantStore, export_browser_cypher  # noqa: E402
from twin.neo4j_store import Neo4jPlantStore  # noqa: E402
from twin.plant_loader import build_plant_graph, parse_dexpi_sheets, plant_graph_digest  # noqa: E402
from twin.upstream_paths import (  # noqa: E402
    load_supporting_documents_index,
    resolve_dexpi_xml_dir,
    resolve_equipment_master_path,
)


def test_pid_sheets_contextualized_with_exact_source_derived_counts_and_shacl_guard() -> None:
    scenario_dir = REPO_ROOT / "data" / "scenario"
    plant = build_plant_graph(scenario_dir)
    store = MemoryPlantStore(shapes_path=REPO_ROOT / "specs" / "shapes.ttl")
    store.load_plant_graph(plant)

    master = json.loads(resolve_equipment_master_path(scenario_dir).read_text(encoding="utf-8"))
    docs = load_supporting_documents_index(scenario_dir)
    dexpi = parse_dexpi_sheets(resolve_dexpi_xml_dir(scenario_dir))
    valid_sheets = {sh["number"] for sh in dexpi["sheets"]}

    by_key = {n["key"]: n for n in plant["nodes"]}
    rels = plant["rels"]
    summary = store.summary()

    assert summary["sheet_count"] == len(valid_sheets) == 5
    assert summary["document_count"] == len(docs) == 18
    assert summary["equipment_count"] == 32
    assert len(dexpi["dexpi_psvs"]) == 30
    assert len(dexpi["dexpi_instruments"]) == 143

    # Exact ON_SHEET coverage across all 6 sheet-resident asset classes
    on_sheet_sources = {r["from"] for r in rels if r["type"] == "ON_SHEET"}
    expected_on_sheet = {
        "Equipment": sum(1 for x in master["major_equipment"] if x["sheet"] in valid_sheets),
        "Valve": sum(1 for x in master["valves"] if x["sheet"] in valid_sheets)
        + sum(1 for x in master["psvs"] if x["sheet"] in valid_sheets),
        "ReliefValve": sum(1 for x in master["psvs"] if x["sheet"] in valid_sheets),
        "Instrument": sum(1 for x in master["instruments"] if x["sheet"] in valid_sheets),
        "PipingSegment": sum(1 for x in master["piping_segments"] if x["sheet"] in valid_sheets),
        "OffPageConnector": sum(1 for x in dexpi["opc_records"] if x["sheet"] in valid_sheets),
    }
    for label, expected_exact in expected_on_sheet.items():
        linked = [n["key"] for n in plant["nodes"] if label in n["labels"] and n["key"] in on_sheet_sources]
        assert len(linked) == expected_exact, f"Expected {expected_exact} {label} nodes with ON_SHEET, got {len(linked)}"

    # Exact internal cross-sheet OPC connectivity
    expected_internal_opcs = [
        opc for opc in dexpi["opc_records"] if opc["sheet"] in valid_sheets and opc["ref_sheet"] in valid_sheets and opc["ref_sheet"] != opc["sheet"]
    ]
    continues = [r for r in rels if r["type"] == "CONTINUES_ON_SHEET"]
    sheet_connects = [r for r in rels if r["type"] == "CONNECTS_TO_SHEET"]
    assert len(continues) == len(expected_internal_opcs) == 12
    assert len(sheet_connects) == len(expected_internal_opcs) == 12
    for r in sheet_connects:
        assert r["props"].get("via_opc", "").startswith("OPC-")
        assert r["props"].get("direction") in {"in", "out"}

    sheet_links = {(r["from"], r["to"]) for r in sheet_connects}
    assert ("sheet:510-PID-001", "sheet:510-PID-002") in sheet_links
    assert ("sheet:510-PID-002", "sheet:510-PID-003") in sheet_links
    assert ("sheet:510-PID-002", "sheet:510-PID-004") in sheet_links
    assert ("sheet:510-PID-003", "sheet:510-PID-005") in sheet_links

    # All 6 isolation envelopes span their exact sheets
    env_spans = [r for r in rels if r["type"] == "SPANS_SHEET"]
    assert len({r["from"] for r in env_spans}) == 6
    assert any(r["from"] == "env:ENV-510-02" and r["to"] == "sheet:510-PID-002" for r in env_spans)

    # Exact supporting document asset and sheet link counts derived from vendored unit5a-v1/context/
    tag_to_sheet: dict[str, str] = {}
    known_tags: set[str] = set()
    for grp, key_field in (
        ("major_equipment", "tag"),
        ("valves", "tag"),
        ("psvs", "tag"),
        ("instruments", "tag"),
        ("piping_segments", "line_number"),
    ):
        for item in master[grp]:
            known_tags.add(item[key_field])
            if item["sheet"] in valid_sheets:
                tag_to_sheet[item[key_field]] = item["sheet"]

    expected_doc_assets = 0
    expected_doc_sheets = 0
    for doc in docs:
        matched = {str(t).strip() for t in doc.get("equipment_tags") or [] if str(t).strip() in known_tags}
        expected_doc_assets += len(matched)
        doc_sheets = {tag_to_sheet[t] for t in matched if t in tag_to_sheet}
        for sh in doc.get("pid_sheets") or []:
            if str(sh).strip() in valid_sheets:
                doc_sheets.add(str(sh).strip())
        expected_doc_sheets += len(doc_sheets)

    doc_sheet_rels = [r for r in rels if r["type"] == "DOCUMENTS_SHEET"]
    doc_asset_rels = [r for r in rels if r["type"] == "DOCUMENTS_ASSET"]
    assert len(doc_asset_rels) == expected_doc_assets
    assert len(doc_sheet_rels) == expected_doc_sheets
    assert any(r["from"] == "doc:DOC-PDF-02" and r["to"] == "sheet:510-PID-002" for r in doc_sheet_rels)
    assert any(r["from"] == "doc:DOC-PDF-02" and r["to"] == "eq:E-5101B" for r in doc_asset_rels)
    assert any(r["from"] == "doc:ART-U5A-08-OTJSON" and r["to"] == "inst:FI-5101" for r in doc_asset_rels)
    assert by_key["doc:DOC-CSV-01"]["props"]["filename"] == "unit-5a-master-blinds-list.csv"

    # SHACL guard rejects an orphan Document with no DOCUMENTS_ASSET / DOCUMENTS_SHEET links
    bad_plant = copy.deepcopy(plant)
    bad_plant["nodes"].append(
        {
            "key": "doc:DOC-ORPHAN",
            "labels": ["Document"],
            "props": {"id": "DOC-ORPHAN", "filename": "orphan.pdf", "doc_type": "pdf"},
        }
    )
    with pytest.raises(ValueError, match="SHACL"):
        MemoryPlantStore(shapes_path=REPO_ROOT / "specs" / "shapes.ttl").load_plant_graph(bad_plant)

    # Browser Relate WASM Cypher export includes all new P&ID contextual relationships and properties
    cypher = export_browser_cypher(plant_nodes=plant["nodes"], plant_rels=rels)
    for token in (
        ":Document",
        ":ON_SHEET",
        ":CONNECTS_TO_SHEET",
        "via_opc",
        ":CONTINUES_ON_SHEET",
        ":SPANS_SHEET",
        ":DOCUMENTS_SHEET",
        ":DOCUMENTS_ASSET",
    ):
        assert token in cypher, f"Browser Cypher export missing {token}"


def test_neo4j_plant_load_preserves_relationship_properties_and_scope_links() -> None:
    plant = build_plant_graph(REPO_ROOT / "data" / "scenario")
    executed: list[tuple[str, dict[str, Any]]] = []
    existing_scope_link = {
        "from": "wr:EX-DEMO:WR-5A-0001",
        "to": "eq:E-5101A",
        "type": "RESOLVES_TO",
        "props": {"method": "exact", "confidence": 1.0, "status": "accepted"},
    }

    class _FakeTx:
        def run(self, query: str, **kwargs: Any) -> list[dict[str, Any]]:
            executed.append((query, kwargs))
            if "MATCH (s:TwinNode)-[r]->(p:TwinNode)" in query:
                return [existing_scope_link]
            return []

    class _FakeSession:
        def __enter__(self) -> _FakeSession:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def execute_write(self, fn: Any) -> Any:
            return fn(_FakeTx())

    class _FakeDriver:
        def session(self, **_kwargs: Any) -> _FakeSession:
            return _FakeSession()

    store = object.__new__(Neo4jPlantStore)
    store.shapes_path = REPO_ROOT / "specs" / "shapes.ttl"
    store.database = "neo4j"
    store._driver = _FakeDriver()
    store._lock = __import__("threading").Lock()
    store.guard_ready = lambda: True  # type: ignore[method-assign]

    store.load_plant_graph(plant)

    connects_calls = [(q, kw) for q, kw in executed if "CONNECTS_TO_SHEET" in q]
    assert len(connects_calls) == 1
    query, kwargs = connects_calls[0]
    assert "SET r += row.props" in query
    rows = kwargs["rows"]
    assert len(rows) == 12
    assert all(r["props"].get("via_opc", "").startswith("OPC-") for r in rows)

    restored_links = [(q, kw) for q, kw in executed if "RESOLVES_TO" in q]
    assert len(restored_links) == 1
    assert restored_links[0][1]["rows"] == [
        {
            "from": "wr:EX-DEMO:WR-5A-0001",
            "to": "eq:E-5101A",
            "props": {"method": "exact", "confidence": 1.0, "status": "accepted"},
        }
    ]

    meta_calls = [(q, kw) for q, kw in executed if "PlantMeta" in q]
    assert len(meta_calls) == 1
    assert meta_calls[0][1]["digest"] == plant_graph_digest(plant)


def test_neo4j_needs_plant_reload_and_export_cypher_preserves_rel_props() -> None:
    plant = build_plant_graph(REPO_ROOT / "data" / "scenario")
    want_digest = plant_graph_digest(plant)

    class _SingleResult:
        def __init__(self, row: dict[str, Any] | None) -> None:
            self._row = row

        def single(self) -> dict[str, Any] | None:
            return self._row

    state: dict[str, Any] = {"row": {"digest": None, "eq_count": 32}}

    class _FakeSession:
        def __enter__(self) -> _FakeSession:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def run(self, query: str, **_kwargs: Any) -> Any:
            if "PlantMeta" in query:
                return _SingleResult(state["row"])
            if "MATCH (n:TwinNode) WHERE NOT n:ScopeItem" in query:
                return [
                    {"key": "sheet:510-PID-001", "labels": ["TwinNode", "PidSheet"], "props": {"number": "510-PID-001"}},
                    {"key": "sheet:510-PID-002", "labels": ["TwinNode", "PidSheet"], "props": {"number": "510-PID-002"}},
                ]
            if "MATCH (a:TwinNode)-[r]->(b:TwinNode) WHERE NOT a:ScopeItem" in query:
                assert "properties(r) AS props" in query
                return [
                    {
                        "from": "sheet:510-PID-001",
                        "to": "sheet:510-PID-002",
                        "type": "CONNECTS_TO_SHEET",
                        "props": {"via_opc": "OPC-510-001", "direction": "outgoing"},
                    }
                ]
            return []

    class _FakeDriver:
        def session(self, **_kwargs: Any) -> _FakeSession:
            return _FakeSession()

    store = object.__new__(Neo4jPlantStore)
    store.shapes_path = REPO_ROOT / "specs" / "shapes.ttl"
    store.database = "neo4j"
    store._driver = _FakeDriver()

    # Legacy volume with equipment but no PlantMeta digest must reload.
    assert store.needs_plant_reload(plant) is True

    # Stale digest must reload.
    state["row"] = {"digest": "stale-digest", "eq_count": 32}
    assert store.needs_plant_reload(plant) is True

    # Matching digest with equipment present skips reload.
    state["row"] = {"digest": want_digest, "eq_count": 32}
    assert store.needs_plant_reload(plant) is False

    # Empty graph with stale/matching meta still reloads.
    state["row"] = {"digest": want_digest, "eq_count": 0}
    assert store.needs_plant_reload(plant) is True

    # export_cypher preserves plant relationship properties (via_opc, direction).
    cypher = store.export_cypher("EX-DEMO")
    assert '[:CONNECTS_TO_SHEET {direction: "outgoing", via_opc: "OPC-510-001"}]' in cypher

    # MemoryPlantStore keeps identical needs_plant_reload contract.
    mem = MemoryPlantStore(shapes_path=REPO_ROOT / "specs" / "shapes.ttl")
    assert mem.needs_plant_reload(plant) is True
    mem.load_plant_graph(plant)
    assert mem.needs_plant_reload(plant) is False


def test_pid_sheet_context_explain_endpoint_and_frontend_unit5a_tag_regex() -> None:
    app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        auth_mode="local",
    )
    client = TestClient(app)

    for sheet_no in ("510-PID-001", "510-PID-002", "510-PID-003", "510-PID-004", "510-PID-005"):
        res = client.post(
            "/api/v1/graph/explain",
            json={
                "exercise_id": "EX-DEMO",
                "mode": "pid_sheet_context",
                "target_id": sheet_no,
                "origin_view": "pid",
                "node_count": 20,
                "edge_count": 25,
                "use_ai": False,
            },
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["mode"] == "pid_sheet_context"
        assert sheet_no in data["deterministic_summary"]
        assert "off-page connectors" in data["deterministic_summary"]

    # Confirm GraphPanel.tsx TAG_EXTRACT_RE matches Unit 5A 510-series tags (not legacy 200-series)
    graph_panel = (REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "GraphPanel.tsx").read_text(encoding="utf-8")
    m = re.search(r"const TAG_EXTRACT_RE = /(.*?)/g;", graph_panel)
    assert m is not None, "TAG_EXTRACT_RE not found in GraphPanel.tsx"
    pat = re.compile(m.group(1))
    for sample in ("E-5101B", "R-5101", "C-5101", "PSV-5104", "HV-5112", "LT-5302", "KT-5101"):
        assert pat.search(sample) is not None, f"TAG_EXTRACT_RE failed to match Unit 5A tag {sample}"
    assert pat.search("E-201B") is None, "TAG_EXTRACT_RE must not match legacy 200-series tags"
