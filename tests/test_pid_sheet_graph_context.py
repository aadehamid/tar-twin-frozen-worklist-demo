"""Tests for P&ID sheet contextualization in the Digital Twin plant graph, Cypher export, and UI."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
TWIN_BACKEND = REPO_ROOT / "apps" / "twin" / "backend"
if str(TWIN_BACKEND) not in sys.path:
    sys.path.insert(0, str(TWIN_BACKEND))

from twin.app import create_app as create_twin_app  # noqa: E402
from twin.graph_store import MemoryPlantStore, export_browser_cypher  # noqa: E402
from twin.plant_loader import build_plant_graph  # noqa: E402


def test_pid_sheets_contextualized_across_assets_envelopes_peer_sheets_and_documents() -> None:
    plant = build_plant_graph(REPO_ROOT / "data" / "scenario")
    store = MemoryPlantStore(shapes_path=REPO_ROOT / "specs" / "shapes.ttl")
    store.load_plant_graph(plant)

    by_key = {n["key"]: n for n in plant["nodes"]}
    rels = plant["rels"]
    summary = store.summary()

    assert summary["sheet_count"] == 5
    assert summary["document_count"] == 10

    # Every asset class on a valid Unit 5A sheet carries an ON_SHEET edge to its PidSheet
    on_sheet_sources = {r["from"] for r in rels if r["type"] == "ON_SHEET"}
    for label, expected_min in (
        ("Equipment", 32),
        ("Valve", 120),
        ("ReliefValve", 30),
        ("Instrument", 140),
        ("PipingSegment", 64),
        ("OffPageConnector", 20),
    ):
        linked = [n["key"] for n in plant["nodes"] if label in n["labels"] and n["key"] in on_sheet_sources]
        assert len(linked) >= expected_min, f"Expected >= {expected_min} {label} nodes with ON_SHEET, got {len(linked)}"

    # Cross-sheet off-page connectivity links neighboring PidSheets
    sheet_links = {(r["from"], r["to"]) for r in rels if r["type"] == "CONNECTS_TO_SHEET"}
    assert ("sheet:510-PID-001", "sheet:510-PID-002") in sheet_links
    assert ("sheet:510-PID-002", "sheet:510-PID-003") in sheet_links
    assert ("sheet:510-PID-002", "sheet:510-PID-004") in sheet_links
    assert ("sheet:510-PID-003", "sheet:510-PID-005") in sheet_links
    continues = [r for r in rels if r["type"] == "CONTINUES_ON_SHEET"]
    assert len(continues) >= 10

    # All 6 isolation envelopes span at least one PidSheet
    env_spans = {r["from"] for r in rels if r["type"] == "SPANS_SHEET"}
    assert len(env_spans) == 6
    assert any(r["from"] == "env:ENV-510-02" and r["to"] == "sheet:510-PID-002" for r in rels if r["type"] == "SPANS_SHEET")

    # All 10 supporting documents load as :Document nodes linked to assets and sheets
    doc_nodes = [n for n in plant["nodes"] if "Document" in n["labels"]]
    assert len(doc_nodes) == 10
    doc_sheet_rels = [r for r in rels if r["type"] == "DOCUMENTS_SHEET"]
    doc_asset_rels = [r for r in rels if r["type"] == "DOCUMENTS_ASSET"]
    assert len(doc_sheet_rels) >= 10
    assert len(doc_asset_rels) >= 20
    assert any(r["from"] == "doc:DOC-PDF-02" and r["to"] == "sheet:510-PID-002" for r in doc_sheet_rels)
    assert any(r["from"] == "doc:DOC-PDF-02" and r["to"] == "eq:E-5101B" for r in doc_asset_rels)
    assert by_key["doc:DOC-CSV-01"]["props"]["filename"] == "unit-5a-master-blinds-list.csv"

    # Browser Relate WASM Cypher export includes all new P&ID contextual relationships
    cypher = export_browser_cypher(plant_nodes=plant["nodes"], plant_rels=rels)
    for token in (":Document", ":ON_SHEET", ":CONNECTS_TO_SHEET", ":CONTINUES_ON_SHEET", ":SPANS_SHEET", ":DOCUMENTS_SHEET", ":DOCUMENTS_ASSET"):
        assert token in cypher, f"Browser Cypher export missing {token}"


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
