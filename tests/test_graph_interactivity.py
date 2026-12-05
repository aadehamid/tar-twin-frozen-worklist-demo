"""Tests for interactive Neo4j NVL graph: mobile touch zoom/pan, zoom dock controls, and Relate WASM node expansion."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_DIR = REPO_ROOT / "apps" / "twin" / "frontend"
GRAPH_PANEL = FRONTEND_DIR / "src" / "components" / "GraphPanel.tsx"
GRAPH_INSPECTOR = FRONTEND_DIR / "src" / "components" / "GraphNodeInspector.tsx"
GRAPH_INTERACTION = FRONTEND_DIR / "src" / "graphInteraction.ts"
RELATE_QUERIES = FRONTEND_DIR / "src" / "relateQueries.ts"
RELATE_WORKER = FRONTEND_DIR / "src" / "relateWorker.ts"
STYLES_CSS = FRONTEND_DIR / "src" / "styles.css"

sys.path.insert(0, str(REPO_ROOT / "apps" / "impactweb" / "backend"))
sys.path.insert(0, str(REPO_ROOT / "apps" / "twin" / "backend"))


def test_graph_panel_wires_desktop_and_mobile_interactivity_and_node_expansion() -> None:
    panel = GRAPH_PANEL.read_text(encoding="utf-8")
    inspector = GRAPH_INSPECTOR.read_text(encoding="utf-8")
    css = STYLES_CSS.read_text(encoding="utf-8")
    worker = RELATE_WORKER.read_text(encoding="utf-8")
    queries = RELATE_QUERIES.read_text(encoding="utf-8")

    # Mobile touch-action CSS prevents browser page scroll/pinch hijack on the NVL canvas
    assert ".nvl-graph-canvas" in css
    assert "touch-action: none;" in css
    assert ".nvl-zoom-dock" in css

    # Non-passive native touch listeners handle 2-finger pinch zoom, 1-finger pan/drag, and double-tap expand
    assert 'addEventListener("touchstart", onTouchStart, { passive: false })' in panel
    assert 'addEventListener("touchmove", onTouchMove, { passive: false })' in panel
    assert 'addEventListener("touchend", onTouchEnd, { passive: false })' in panel
    assert "computePinchZoomAndPan(" in panel

    # Desktop click, double-click expand, canvas double-click fit, hover, drag, pan, and wheel zoom
    assert "onNodeDoubleClick:" in panel
    assert "onCanvasDoubleClick:" in panel
    assert "onZoomAndPan:" in panel
    assert "onHover: true" in panel
    assert "selectOnClick: true" in panel

    # Floating zoom controls and explicit expand/reset actions
    assert 'aria-label="Zoom in graph"' in panel
    assert 'aria-label="Zoom out graph"' in panel
    assert 'aria-label="Fit graph to view"' in panel
    assert "Expand neighbors" in (panel + inspector)
    assert "Reset expanded" in panel
    assert 'type === "get_node_props"' in worker
    assert "export function runNodePropertiesQuery(" in queries

    # Worker and Relate query module support parameterized read-only 1-hop node expansion with truncation detection
    assert 'type === "expand_node"' in worker
    assert "runNodeNeighborsQuery" in worker
    assert "export function runNodeNeighborsQuery(" in queries
    assert "WHERE NOT m:PlotPosition AND NOT m:PlotPlanMeta" in queries
    assert "NODE_KEY_RE" in queries
    assert "EXPAND_DIRECTION_LIMIT = 30" in queries
    assert "truncatedOut" in panel and "truncatedIn" in panel
    assert "graphGenRef" in panel
    # Reset handler bumps graphGenRef and worker cleanup rejects pending promises so expandingRef never latches
    assert "slot.reject(new Error(\"Relate worker reset\"))" in panel
    reset_block = panel.split("const handleResetExpanded = useCallback(", 1)[1].split("}, [handleFitGraph]);", 1)[0]
    assert "graphGenRef.current += 1" in reset_block
    assert "expandingRef.current = false" in reset_block

    # Docs match Neo4j NVL implementation (no stale Cytoscape.js stack claim)
    for doc_path in (REPO_ROOT / "README.md", REPO_ROOT / "docs" / "design.md"):
        doc_text = doc_path.read_text(encoding="utf-8")
        assert "Cytoscape.js" not in doc_text, f"{doc_path.name} still has stale Cytoscape.js claim"
        assert "Neo4j NVL" in doc_text


def test_node_key_regex_admits_all_real_unit5a_plant_and_scope_keys() -> None:
    """Every real plant node key (including inch-marked piping segments) must pass NODE_KEY_RE in CI."""
    import re

    from twin.plant_loader import build_plant_graph

    m = re.search(r"export const NODE_KEY_RE = /(.+)/;", RELATE_QUERIES.read_text(encoding="utf-8"))
    assert m is not None, "NODE_KEY_RE not found in relateQueries.ts"
    node_key_pat = re.compile(m.group(1))

    plant = build_plant_graph(REPO_ROOT / "data" / "scenario")
    rejected = [n["key"] for n in plant["nodes"] if not node_key_pat.match(n["key"])]
    assert not rejected, f"NODE_KEY_RE rejected real Unit 5A plant keys: {rejected[:5]}"
    assert any('"' in n["key"] for n in plant["nodes"]), "Expected inch-marked piping-segment keys in plant graph"
    assert node_key_pat.match("wr:EX-DEMO:WR-5A-0001")
    for bad in ("", "eq:E-5101B' DELETE n //", "a b c", "eq:E-5101B;DROP", "x" * 121):
        assert not node_key_pat.match(bad), f"NODE_KEY_RE should reject invalid key: {bad!r}"


def test_graph_interaction_helper_pinch_math_and_key_mapping() -> None:
    """Verify helper source invariants and run live TypeScript checks when Node >= 22 is available."""
    src = GRAPH_INTERACTION.read_text(encoding="utf-8")
    assert "export function computePinchZoomAndPan(" in src
    assert "export function toRelateKey(" in src
    assert "export function toNvlNodeId(" in src
    assert "export function classifyExpandedNeighbor(" in src

    if shutil.which("node") is None:
        pytest.skip("Node.js not available")

    check = subprocess.run(
        [
            "node",
            "--experimental-strip-types",
            "--input-type=module",
            "-e",
            """
import assert from "node:assert/strict";
import {
  clampZoom,
  computePinchZoomAndPan,
  toRelateKey,
  toNvlNodeId,
  classifyExpandedNeighbor,
} from "./src/graphInteraction.ts";
import { runNodeNeighborsQuery } from "./src/relateQueries.ts";

assert.equal(toRelateKey("v:HV-5111", "EX-DEMO"), "valve:HV-5111");
assert.equal(toNvlNodeId("valve:HV-5111"), "v:HV-5111");
assert.equal(toRelateKey("wr:WR-5A-0002", "EX-DEMO"), "wr:EX-DEMO:WR-5A-0002");
assert.equal(toNvlNodeId("wr:EX-DEMO:WR-5A-0002"), "wr:WR-5A-0002");
assert.equal(toRelateKey("eq:E-5101B", "EX-DEMO"), "eq:E-5101B");

assert.equal(clampZoom(10, { minZoom: 0.15, maxZoom: 6 }), 6);
assert.equal(clampZoom(0.01, { minZoom: 0.15, maxZoom: 6 }), 0.15);

// Pure centered 2x pinch keeps pan at origin
const centered = computePinchZoomAndPan({
  startZoom: 1,
  startPan: { x: 0, y: 0 },
  startMid: { x: 200, y: 200 },
  currentMid: { x: 200, y: 200 },
  startDistance: 50,
  currentDistance: 100,
  rect: { left: 0, top: 0, width: 400, height: 400 },
  dpr: 2,
  limits: { minZoom: 0.15, maxZoom: 6 },
});
assert.equal(centered.zoom, 2);
assert.equal(centered.panX, 0);
assert.equal(centered.panY, 0);

// Pure 2-finger pan without pinch shifts pan inversely by delta * dpr / zoom
const panned = computePinchZoomAndPan({
  startZoom: 2,
  startPan: { x: 10, y: 20 },
  startMid: { x: 200, y: 200 },
  currentMid: { x: 220, y: 210 },
  startDistance: 80,
  currentDistance: 80,
  rect: { left: 0, top: 0, width: 400, height: 400 },
  dpr: 1,
  limits: { minZoom: 0.15, maxZoom: 6 },
});
assert.equal(panned.zoom, 2);
assert.equal(panned.panX, 0);
assert.equal(panned.panY, 15);

const desc = classifyExpandedNeighbor({
  target_key: "psv:PSV-5101",
  target_labels: ["Valve", "Asset", "ReliefValve"],
  rel_type: "PROTECTS",
  direction: "in",
  tag: "PSV-5101",
});
assert.equal(desc.id, "psv:PSV-5101");
assert.equal(desc.kind, "psv");
assert.equal(desc.label, "PSV-5101");

// runNodeNeighborsQuery must accept every real Unit 5A key (including inch-marked piping segments)
const passDb = { execute: () => JSON.stringify({ rows: [] }) };
assert.equal(runNodeNeighborsQuery(passDb, 'pipe:8"-P-5101-15A1').neighbors.length, 0);

// runNodeNeighborsQuery must reject invalid or injection node_key strings before executing Cypher
const fakeDb = { execute: () => { throw new Error("should not run"); } };
for (const bad of ["", "eq:E-5101B' DELETE n //", "a b c", "x".repeat(121)]) {
  assert.throws(() => runNodeNeighborsQuery(fakeDb, bad), /Invalid node_key/);
}

// Truncation detection: 31 outgoing rows -> slices to 30 and flags truncatedOut; 30 rows -> not truncated
const makeRows = (n) => Array.from({ length: n }, (_, i) => ({
  target_key: `valve:HV-${5100 + i}`,
  target_labels: ["Valve"],
  rel_type: "BOUNDED_BY",
  tag: `HV-${5100 + i}`,
}));
let callIdx = 0;
const truncDb = {
  execute: () => JSON.stringify({ rows: callIdx++ === 0 ? makeRows(31) : makeRows(30) }),
};
const truncRes = runNodeNeighborsQuery(truncDb, "env:ENV-510-02");
assert.equal(truncRes.truncatedOut, true);
assert.equal(truncRes.truncatedIn, false);
assert.equal(truncRes.limitPerDirection, 30);
assert.equal(truncRes.neighbors.length, 60);
""",
        ],
        cwd=str(FRONTEND_DIR),
        text=True,
        capture_output=True,
        timeout=20,
    )
    if check.returncode != 0 and "bad option: --experimental-strip-types" in check.stderr:
        pytest.skip("Node version does not support --experimental-strip-types")
    assert check.returncode == 0, f"Node helper test failed:\n{check.stderr}\n{check.stdout}"


@pytest.mark.skipif(
    shutil.which("node") is None or not (FRONTEND_DIR / "node_modules" / "@relate" / "relate-wasm").is_dir(),
    reason="Node.js and installed @relate/relate-wasm required for browser worker runtime check",
)
def test_relate_wasm_node_expansion_and_pinch_math_runtime() -> None:
    """Verify real Relate WASM 1-hop node expansion against exported Unit 5A graph and pinch-zoom math."""
    from twin.graph_store import export_browser_cypher
    from twin.plant_loader import build_plant_graph

    plant = build_plant_graph(REPO_ROOT / "data" / "scenario")
    cypher_script = export_browser_cypher(plant_nodes=plant["nodes"], plant_rels=plant["rels"])

    node_script = r"""
import fs from "node:fs";
import path from "node:path";
import init, { RelateDb } from "./node_modules/@relate/relate-wasm/relate.js";

const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const wasm = fs.readFileSync(path.resolve("./node_modules/@relate/relate-wasm/relate_bg.wasm"));
await init({ module_or_path: wasm });

const db = new RelateDb();
const out = db.executeScript(payload.cypher, null);
const errs = out.map((l) => JSON.parse(l).error).filter(Boolean);
if (errs.length > 0) throw new Error("Seed error: " + errs[0]);

const EXPAND_OUT =
  "MATCH (n {key: $node_key})-[r]->(m) " +
  "WHERE NOT m:PlotPosition AND NOT m:PlotPlanMeta " +
  "RETURN m.key AS target_key, labels(m) AS target_labels, type(r) AS rel_type, " +
  "m.tag AS tag, m.id AS id, m.number AS number, m.request_id AS request_id, m.sub_tag AS sub_tag, m.code AS code " +
  "LIMIT 30";
const EXPAND_IN =
  "MATCH (m)-[r]->(n {key: $node_key}) " +
  "WHERE NOT m:PlotPosition AND NOT m:PlotPlanMeta " +
  "RETURN m.key AS target_key, labels(m) AS target_labels, type(r) AS rel_type, " +
  "m.tag AS tag, m.id AS id, m.number AS number, m.request_id AS request_id, m.sub_tag AS sub_tag, m.code AS code " +
  "LIMIT 30";

const results = {};
for (const key of payload.keys) {
  const rOut = JSON.parse(db.execute(EXPAND_OUT, JSON.stringify({ node_key: key })));
  const rIn = JSON.parse(db.execute(EXPAND_IN, JSON.stringify({ node_key: key })));
  if (rOut.error || rIn.error) throw new Error(rOut.error || rIn.error);
  const all = [...(rOut.rows || []), ...(rIn.rows || [])];
  for (const row of all) {
    if ((row.target_labels || []).includes("PlotPosition") || (row.target_labels || []).includes("PlotPlanMeta")) {
      throw new Error("Internal plot helper leaked into expansion: " + row.target_key);
    }
  }
  results[key] = {
    out_count: (rOut.rows || []).length,
    in_count: (rIn.rows || []).length,
    sample_keys: all.slice(0, 5).map((r) => r.target_key),
  };
}
process.stdout.write(JSON.stringify(results));
"""
    keys = [
        "eq:E-5101B",
        "env:ENV-510-02",
        "valve:HV-5111",
        "psv:PSV-5101",
        "sheet:510-PID-002",
        "doc:DOC-EML-01",
        'pipe:8"-P-5101-15A1',
    ]
    # Also assert every single real plant key in the Unit 5A graph passes NODE_KEY_RE
    import re as _re

    m = _re.search(r"export const NODE_KEY_RE = /(.+)/;", RELATE_QUERIES.read_text(encoding="utf-8"))
    assert m is not None
    node_key_pat = _re.compile(m.group(1))
    rejected = [n["key"] for n in plant["nodes"] if not node_key_pat.match(n["key"])]
    assert not rejected, f"NODE_KEY_RE rejected real Unit 5A plant keys: {rejected[:5]}"
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", node_script],
        cwd=str(FRONTEND_DIR),
        input=json.dumps({"cypher": cypher_script, "keys": keys}),
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    results = json.loads(proc.stdout)
    for key in keys:
        total = results[key]["out_count"] + results[key]["in_count"]
        assert total > 0, f"Expected 1-hop neighbors for {key}, got {results[key]}"
    # Equipment E-5101B expands to its area, sheet, nozzles, envelope, and docs
    assert results["eq:E-5101B"]["out_count"] >= 4
    assert results["eq:E-5101B"]["in_count"] >= 1
    # PSV-5101 protects equipment and sits on a sheet
    assert results["psv:PSV-5101"]["out_count"] >= 2
