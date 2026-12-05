"""Tests for Step 5a vendored PPC unit5a-v1/ bundle integrity, negative tamper guards, and XML reconciliation."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TWIN_BACKEND = REPO_ROOT / "apps" / "twin" / "backend"
IW_BACKEND = REPO_ROOT / "apps" / "impactweb" / "backend"
for p in (TWIN_BACKEND, IW_BACKEND):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

VERIFIER = REPO_ROOT / "scripts" / "verify_upstream_unit5a.py"


def _run_verifier(repo_dir: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(VERIFIER), "--repo", str(repo_dir)],
        capture_output=True,
        text=True,
        check=False,
    )


def _copy_minimal_repo(tmp_path: Path) -> Path:
    dst = tmp_path / "repo"
    shutil.copytree(REPO_ROOT / "data" / "upstream", dst / "data" / "upstream")
    shutil.copytree(REPO_ROOT / "data" / "scenario", dst / "data" / "scenario")
    return dst


def test_twin_and_impactweb_upstream_paths_are_byte_identical() -> None:
    twin_mod = (TWIN_BACKEND / "twin" / "upstream_paths.py").read_bytes()
    iw_mod = (IW_BACKEND / "impactweb" / "upstream_paths.py").read_bytes()
    assert twin_mod == iw_mod, "twin/upstream_paths.py and impactweb/upstream_paths.py drifted apart"


def test_verify_upstream_unit5a_passes_clean_and_fails_closed_on_mutations(tmp_path: Path) -> None:
    clean = _run_verifier(REPO_ROOT)
    assert clean.returncode == 0, clean.stdout + clean.stderr

    # 1. Single-byte tamper in vendored equipment-master.json fails SHA-256 verification
    r1 = _copy_minimal_repo(tmp_path / "m1")
    em_path = r1 / "data" / "upstream" / "unit5a-v1" / "plant" / "equipment-master.json"
    em_path.write_bytes(em_path.read_bytes() + b" ")
    res1 = _run_verifier(r1)
    assert res1.returncode != 0
    assert "digest mismatch" in res1.stderr

    # 2. Unlisted extra file inside data/upstream/unit5a-v1/ fails closed
    r2 = _copy_minimal_repo(tmp_path / "m2")
    (r2 / "data" / "upstream" / "unit5a-v1" / "plant" / "rogue.json").write_text("{}", encoding="utf-8")
    res2 = _run_verifier(r2)
    assert res2.returncode != 0
    assert "unlisted files" in res2.stderr

    # 3. Duplicate upstream file re-added under data/scenario/ fails closed
    r3 = _copy_minimal_repo(tmp_path / "m3")
    shutil.copy2(
        r3 / "data" / "upstream" / "unit5a-v1" / "plant" / "equipment-master.json",
        r3 / "data" / "scenario" / "equipment-master.json",
    )
    res3 = _run_verifier(r3)
    assert res3.returncode != 0
    assert "duplicate upstream asset" in res3.stderr

    # 4. Missing D18 SVG <g id="E_5101B"> fails closed
    r4 = _copy_minimal_repo(tmp_path / "m4")
    svg2 = r4 / "data" / "scenario" / "dexpi" / "510-PID-002.svg"
    svg2.write_text(svg2.read_text(encoding="utf-8").replace('id="E_5101B"', 'id="E_5101B_BROKEN"'), encoding="utf-8")
    res4 = _run_verifier(r4)
    assert res4.returncode != 0
    assert "E-5101B" in res4.stderr

    # 5. Unknown drawing_tag in ot/unit5a-ice-mapping.yaml fails closed (even if manifest hash updated)
    r5 = _copy_minimal_repo(tmp_path / "m5")
    ice_map = r5 / "data" / "upstream" / "unit5a-v1" / "ot" / "unit5a-ice-mapping.yaml"
    ice_map.write_text(
        ice_map.read_text(encoding="utf-8").replace("drawing_tag: FI-5101", "drawing_tag: FI-9999", 1),
        encoding="utf-8",
    )
    res5 = _run_verifier(r5)
    assert res5.returncode != 0
    assert "FI-9999" in res5.stderr or "SHA-256 mismatch" in res5.stderr

    # 6. External CDN script injected into Stage 2 Plotly HTML fails closed
    r6 = _copy_minimal_repo(tmp_path / "m6")
    plotly = r6 / "data" / "upstream" / "unit5a-v1" / "context" / "documents" / "art-u5a-02-plotly.html"
    plotly.write_text(
        plotly.read_text(encoding="utf-8") + '<script src="https://cdn.example.invalid/plotly.js"></script>',
        encoding="utf-8",
    )
    res6 = _run_verifier(r6)
    assert res6.returncode != 0
    assert "external network" in res6.stderr or "SHA-256 mismatch" in res6.stderr


def test_plant_graph_reconciles_xml_psvs_and_instruments_without_inflating_equipment() -> None:
    from twin.graph_store import MemoryPlantStore
    from twin.plant_loader import build_plant_graph

    plant = build_plant_graph(REPO_ROOT / "data" / "scenario")
    store = MemoryPlantStore(shapes_path=REPO_ROOT / "specs" / "shapes.ttl")
    store.load_plant_graph(plant)

    by_key = {n["key"]: n for n in plant["nodes"]}
    eq_nodes = [n for n in plant["nodes"] if "Equipment" in n["labels"]]
    psv_nodes = [n for n in plant["nodes"] if "ReliefValve" in n["labels"]]
    inst_nodes = [n for n in plant["nodes"] if "Instrument" in n["labels"]]
    doc_nodes = [n for n in plant["nodes"] if "Document" in n["labels"]]

    # XML SpringLoadedAngleGlobeSafetyValve & ProcessInstrumentationFunction MUST NEVER inflate :Equipment
    assert len(eq_nodes) == 32
    assert len(psv_nodes) == 30
    assert len(inst_nodes) == 143
    assert len(doc_nodes) == 18

    # Verify XML reconciliation metadata on PSVs and new OT-backed instruments
    assert all(
        n["props"].get("dexpi_id", "").startswith("psv_")
        and n["props"].get("dexpi_class") == "SpringLoadedAngleGlobeSafetyValve"
        for n in psv_nodes
    )
    assert all(
        n["props"].get("dexpi_id", "").startswith("pif_")
        and n["props"].get("dexpi_class") == "ProcessInstrumentationFunction"
        for n in inst_nodes
    )

    for tag, expected_unit, expected_ot in (
        ("FI-5101", "t/day", "REFA.DHT.FI_5101.PV"),
        ("AI-5102", "ppmw", "REFA.DHT.AI_5102.PV"),
        ("AIC-5102", "pct", "REFA.DHT.AIC_5102.SP"),
    ):
        node = by_key[f"inst:{tag}"]
        assert node["props"]["unit"] == expected_unit
        ot_tags = json.loads(node["props"]["ot_tags_json"])
        assert expected_ot in ot_tags

    # Verify all 3 timeline stages are present as :Document nodes in the plant graph
    stages = {int(n["props"]["stage"]) for n in doc_nodes}
    assert stages == {1, 2, 3}


def test_ppc_ot_instrument_tags_match_exact_and_parse_in_explorer() -> None:
    """FI-5101, AI-5102, and AIC-5102 must match deterministically via exact-tag parsing."""
    from twin.explorer import TAG_RE
    from twin.graph_store import MemoryPlantStore
    from twin.plant_loader import build_plant_graph
    from twin.sync import SyncEngine

    scenario_dir = REPO_ROOT / "data" / "scenario"
    plant = build_plant_graph(scenario_dir)
    store = MemoryPlantStore(shapes_path=REPO_ROOT / "specs" / "shapes.ttl")
    store.load_plant_graph(plant)
    pipeline = SyncEngine(plant_store=store, scenario_dir=scenario_dir)._ensure_pipeline()

    for tag in ("FI-5101", "AI-5102", "AIC-5102"):
        assert TAG_RE.findall(f"Inspect {tag} calibration") == [tag]
        res = pipeline.match_work_request(
            {
                "id": f"WR-TEST-{tag}",
                "equipment_text": tag,
                "description": f"Calibrate {tag} loop before startup",
                "area": "510-F" if tag == "FI-5101" else "510-C",
                "work_type_label": "InstrumentWork",
            }
        )
        assert res["match_status"] == "accepted", res
        assert res["match_method"] == "exact", res
        assert res["resolved_tag"] == tag, res
