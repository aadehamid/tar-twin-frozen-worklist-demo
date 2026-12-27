"""Acceptance tests for Pearland Refinery A Unit 5A (510-series) alignment, hybrid structured+unstructured
data split, Option 2 Supporting Documents viewer, and all 6 industry/workshop 3.1 enhancements.

Written BEFORE implementation per CONTRIBUTING.md Rule 1 (Validation before code).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
IMPACTWEB_BACKEND = REPO_ROOT / "apps" / "impactweb" / "backend"
if str(IMPACTWEB_BACKEND) not in sys.path:
    sys.path.insert(0, str(IMPACTWEB_BACKEND))
SCENARIO_DIR = REPO_ROOT / "data" / "scenario"
UPSTREAM_DIR = REPO_ROOT / "data" / "upstream" / "unit5a-v1"
UPSTREAM_PLANT_DIR = UPSTREAM_DIR / "plant"
UPSTREAM_DOCS_DIR = UPSTREAM_DIR / "context" / "documents"
DOCS_DIR = SCENARIO_DIR / "documents"
DEXPI_DIR = SCENARIO_DIR / "dexpi"

EXPECTED_SHEETS = (
    "510-PID-001",
    "510-PID-002",
    "510-PID-003",
    "510-PID-004",
    "510-PID-005",
)

EXPECTED_ENVELOPES = {
    "ENV-510-01": 14,
    "ENV-510-02": 38,
    "ENV-510-03": 16,
    "ENV-510-04": 12,
    "ENV-510-05": 10,
    "ENV-510-06": 22,
}

# Tags owned by PPC Unit 4B (HCU) / LINE-VGO-HCU that MUST NOT appear as active Unit 5A tags.
PPC_COLLISION_TAGS = {"K-201", "P-201A", "P-201B"}


def _load(name: str) -> dict:
    if name in {"equipment-master.json", "process-basis.json", "battery-limit-stream-map.json"}:
        p = UPSTREAM_PLANT_DIR / name
    else:
        p = SCENARIO_DIR / name
    assert p.is_file(), f"Missing required artifact: {p}"
    return json.loads(p.read_text(encoding="utf-8"))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_scenario_config_anchors_ppc_refinery_a_unit_5a():
    cfg = _load("scenario-config.json")
    assert cfg["enterprise"] == "Pearland Petroleum Corporation"
    assert cfg["facility_id"] == "SITE-REF-A"
    assert cfg["unit_id"] == "5A"
    assert cfg["unit_code"] == "510"
    assert cfg["event_id"] == "TAR-5A-2028"
    assert cfg["prior_event_id"] == "TAR-5A-2025"
    assert cfg["functional_location_prefix"] == "REFA-U5A"
    assert cfg["work_request_prefix"] == "WR-5A"
    assert cfg["change_request_prefix"] == "CR-5A"
    assert cfg["envelope_prefix"] == "ENV-510"
    assert cfg["sheet_prefix"] == "510-PID"
    assert cfg["ot_h2_tag"] == "REFA.DHT.FI_5101.PV"
    assert "ppc_lp_lpo_usd_per_day" not in cfg
    assert cfg["workshop_default_lpo_usd_per_day"] == 2_000_000
    assert cfg["ap_networks_benchmarks"]["industry_avg_scope_growth_pct"] == 19.0
    assert cfg["ap_networks_benchmarks"]["top_quartile_scope_growth_pct"] == 7.0
    assert tuple(cfg["sheets"]) == EXPECTED_SHEETS


def test_archived_process_basis_matches_original_issue():
    basis = _load("process-basis.json")
    assert basis["event_id"] == "TAR-5A-2028"
    assert basis["unit"] == "Unit 5A Diesel Hydrotreater"
    assert basis["feed"]["capacity_bbl_day"] == 60_000.0
    assert 0.0 <= basis["feed"]["lco_wt_fraction"] <= 0.20

    # PPC EQ-07 exact H2 uptake factors
    h2 = basis["hydrogen"]
    assert math.isclose(h2["c_h2_sr_wt_fraction"], 0.0045, rel_tol=1e-6)
    assert math.isclose(h2["c_h2_lco_wt_fraction"], 0.0160, rel_tol=1e-6)
    assert 0.0 < h2["makeup_h2_t_day"] <= 80.0  # REFA.DHT.FI_5101.PV eu_range

    # PPC SRU Unit 9 sulfur capacity closure
    assert basis["products"]["sour_offgas"]["h2s_t_day"] * (32.065 / 34.0809) <= 250.0

    # PPC WM-3 catalyst aging block
    wm3 = basis["catalyst_aging"]
    assert wm3["sor_wabt_c"] == 335.0
    assert wm3["eor_wabt_c"] == 385.0
    assert wm3["base_aging_c_per_1000h"] == 1.80
    assert 375.0 <= wm3["current_wabt_c"] <= 385.0

    # PPC Pyomo LP LPO block
    lpo = basis["lpo_economics"]
    assert lpo["ppc_lp_lpo_usd_per_day"] == 1_979_059
    assert lpo["workshop_default_lpo_usd_per_day"] == 2_000_000
    assert lpo["planned_duration_days"] == 28


def test_zero_collision_with_ppc_cfg0_and_real_neighbor_traps():
    master = _load("equipment-master.json")
    active_major = {e["tag"] for e in master["major_equipment"]}
    assert len(active_major) == 32
    assert active_major.isdisjoint(PPC_COLLISION_TAGS), f"Collision with PPC Unit 4B: {active_major & PPC_COLLISION_TAGS}"
    for eq in master["major_equipment"]:
        assert eq["functional_location"].startswith("REFA-U5A-")
        assert eq["sheet"] in EXPECTED_SHEETS
        assert eq["area"].startswith("510-")

    # Real neighboring Pearland Refinery A units (4A FCC, 4B HCU K-201, 5C Reformer) planted as external traps
    external_units = {r["unit"] for r in master["inactive_or_external_tags"] if r["status"] == "other_unit"}
    assert {"4A", "4B", "5C"}.issubset(external_units)
    assert any(r["tag"] == "K-201" and r["unit"] == "4B" and r["status"] == "other_unit" for r in master["inactive_or_external_tags"])


def test_work_requests_carry_all_six_best_practice_fields():
    wl = _load("work-requests.json")
    assert wl["event_id"] == "TAR-5A-2028"
    wrs = wl["work_requests"]
    assert len(wrs) == 200

    # Enhancement 2: API 571 damage mechanisms, RBI tier, NII deferral candidates
    assert all(wr.get("damage_mechanism") for wr in wrs)
    assert all(wr.get("rbi_tier") in {"High", "Medium-High", "Medium", "Low"} for wr in wrs)
    assert any(wr.get("nii_candidate") is True for wr in wrs)

    # Enhancement 3: Critical-path flag on R-5101 / R-5102 catalyst reload
    assert any(wr.get("critical_path") is True for wr in wrs)

    # Enhancement 4: T-18 capital tie-in IFC gate on the 4 capital tie-ins (3 verified, 1 missing warning)
    cap_wrs = [wr for wr in wrs if wr["category"] == "Capital tie-in"]
    assert len(cap_wrs) == 4
    assert sum(1 for wr in cap_wrs if wr.get("ifc_gate_status") == "ifc_verified") == 3
    assert sum(1 for wr in cap_wrs if wr.get("ifc_gate_status") == "missing_ifc_warning") == 1

    # Enhancement 5: 2025 Phase 7 lookback temporary repair locks (510-P-0412 clamp + C-5101 tray clip)
    locked = [wr for wr in wrs if wr.get("lookback_temp_repair_id")]
    assert len(locked) >= 2

    # Enhancement 6: Downtime test (some online-executable items) + prior 2025 TAR man-hours
    assert any(wr.get("requires_downtime") is False for wr in wrs)
    assert sum(1 for wr in wrs if isinstance(wr.get("prior_tar_2025_hours"), int) and wr["prior_tar_2025_hours"] > 0) >= 100


def test_unstructured_svgs_valid_xml_and_complete_highlight_ids():
    master = _load("equipment-master.json")
    envs = _load("isolation-envelopes.json")
    unstructured_manifest = _load("unstructured-manifest.json")
    assert unstructured_manifest["generator"] == "ai-assisted-unstructured-authoring"

    eq_by_sheet: dict[str, set[str]] = {s: set() for s in EXPECTED_SHEETS}
    for eq in master["major_equipment"]:
        eq_by_sheet[eq["sheet"]].add(eq["tag"])

    valve_sheet = {v["tag"]: v["sheet"] for v in master["valves"]}
    bv_by_sheet: dict[str, set[str]] = {s: set() for s in EXPECTED_SHEETS}
    for env in envs["envelopes"]:
        for vtag in env["boundary_valves"]:
            bv_by_sheet[valve_sheet[vtag]].add(vtag)

    for sheet in EXPECTED_SHEETS:
        rel = f"dexpi/{sheet}.svg"
        svg_path = SCENARIO_DIR / rel
        assert svg_path.is_file(), f"Missing P&ID SVG: {svg_path}"
        assert rel in unstructured_manifest["files"]
        assert _sha256(svg_path) == unstructured_manifest["files"][rel]

        root = ET.fromstring(svg_path.read_text(encoding="utf-8"))
        g_ids = {
            el.attrib["id"]
            for el in root.iter()
            if el.tag.endswith("}g") or el.tag == "g"
            if "id" in el.attrib
        }
        for tag in eq_by_sheet[sheet]:
            expected_id = tag.replace("-", "_")
            assert expected_id in g_ids, f"{sheet}.svg missing equipment highlight group <g id='{expected_id}'>"
        for vtag in bv_by_sheet[sheet]:
            expected_id = vtag.replace("-", "_")
            assert expected_id in g_ids, f"{sheet}.svg missing boundary valve highlight group <g id='{expected_id}'>"

        # Verify every SVG text node passes strict filter.py (stripping only exact Unit 5A DEXPI pipe-size tokens on lineLabel nodes)
        import re
        from impactweb.filter import assert_synthetic_text

        pipe_token_pat = re.compile(r'\b\d{1,2}"-[PGWS]-(?:[1-5]0\d{2}|51\d{2})(?:\s*/\s*\d{4})?(?:-(?:1A1|3A1|6A1|15A1))?\b')
        for el in root.iter():
            local = el.tag.split("}")[-1]
            if local not in {"text", "title", "desc"}:
                continue
            txt = "".join(el.itertext()).strip()
            if not txt:
                continue
            if el.attrib.get("class") == "lineLabel":
                cleaned = pipe_token_pat.sub("", txt).strip()
                if cleaned:
                    assert_synthetic_text(cleaned)
            else:
                assert_synthetic_text(txt)


def test_supporting_documents_pack_indexed_hashed_and_synthetic_clean():
    from pypdf import PdfReader
    from impactweb.filter import assert_synthetic_text
    from impactweb.upstream_paths import load_supporting_documents_index, resolve_supporting_document_path

    docs = load_supporting_documents_index(SCENARIO_DIR)
    assert len(docs) == 18

    stages = {int(d["stage"]) for d in docs}
    assert stages == {1, 2, 3}
    emls = [d for d in docs if d["filename"].endswith(".eml")]
    pdfs = [d for d in docs if d["filename"].endswith(".pdf")]
    blinds = [d for d in docs if d["filename"].endswith(".csv")]
    assert len(emls) == 5
    assert len(pdfs) == 6
    assert len(blinds) == 1

    bundle_manifest = json.loads((UPSTREAM_DIR / "bundle_manifest.json").read_text(encoding="utf-8"))
    manifest_files = bundle_manifest["files"]
    for doc in docs:
        fpath = resolve_supporting_document_path(SCENARIO_DIR, doc["filename"])
        assert fpath is not None and fpath.is_file(), f"Indexed document missing: {doc['filename']}"
        assert _sha256(fpath) == doc["sha256"], f"SHA-256 drift on {doc['filename']}"
        rel = f"context/documents/{doc['filename']}"
        assert rel in manifest_files, f"Missing {rel} in bundle_manifest.json"
        assert manifest_files[rel]["sha256"] == doc["sha256"]

        # Verify every supporting document (text, PDF, OOXML, and Plotly HTML) passes filter.py
        suf = fpath.suffix.lower()
        if suf in {".eml", ".csv", ".vtt", ".json"}:
            assert_synthetic_text(fpath.read_text(encoding="utf-8"))
        elif suf == ".pdf":
            assert fpath.read_bytes().startswith(b"%PDF-"), f"Invalid PDF header in {fpath}"
            reader = PdfReader(str(fpath))
            extracted = "\n".join((page.extract_text() or "") for page in reader.pages)
            assert len(extracted.strip()) > 300, f"PDF text extraction unexpectedly empty for {fpath}"
            assert_synthetic_text(extracted)
        elif suf in {".docx", ".xlsx", ".pptx"}:
            import xml.etree.ElementTree as ET
            import zipfile

            with zipfile.ZipFile(fpath) as zf:
                chunks = [
                    " ".join(t.strip() for t in ET.fromstring(zf.read(name)).itertext() if t and t.strip())
                    for name in sorted(zf.namelist())
                    if name.endswith(".xml")
                ]
            extracted = "\n".join(chunks)
            assert len(extracted.strip()) > 200, f"OOXML text extraction unexpectedly empty for {fpath}"
            assert_synthetic_text(extracted)
        elif suf == ".html":
            raw_html = fpath.read_text(encoding="utf-8")
            # Strip only the single vendored inline plotly.js library bundle before running synthetic-text scan
            stripped_html = re.sub(
                r"<script[^>]*>\s*/\*\*\s*\n\*\s*plotly\.js\b.*?</script>",
                "",
                raw_html,
                count=1,
                flags=re.DOTALL | re.IGNORECASE,
            )
            assert_synthetic_text(stripped_html)
        if doc.get("preview_text"):
            assert_synthetic_text(doc["preview_text"])

    # Also verify non-document vendored files (OT YAML, plant XMLs, plant/context JSONs) directly against filter.py
    from impactweb.filter import BLOCKED_PATTERNS

    for rel in sorted(manifest_files):
        if rel.startswith("context/documents/"):
            continue
        fpath = UPSTREAM_DIR / rel
        raw_txt = fpath.read_text(encoding="utf-8")
        for label, pat in BLOCKED_PATTERNS:
            assert not pat.search(raw_txt), f"{rel} matched blocked pattern {label}"
        assert_synthetic_text(raw_txt)


def test_docs_record_hybrid_split_and_d18():
    from impactweb.filter import assert_synthetic_text

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    agents = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    decisions = (REPO_ROOT / "docs" / "decisions.md").read_text(encoding="utf-8")
    beyond = (REPO_ROOT / "docs" / "beyond-workshop-value.md").read_text(encoding="utf-8")
    assert "unstructured-manifest.json" in readme
    assert "unstructured-manifest.json" in agents
    assert "## D18." in decisions
    assert "## D19." in decisions
    assert "## D20." in decisions
    assert "## D21." in decisions
    assert "## D22." in decisions
    assert "## D23." in decisions
    assert "## D24." in decisions
    assert "## D25." in decisions
    assert "D1 to D26" in agents
    d26 = decisions.split("## D26.", 1)[1]
    answer = (REPO_ROOT / "docs/answers/2026-12-26-unit5a-history.md").read_text(encoding="utf-8")
    direction = "Please go ahead and make World Model v2 hold the only current Unit 5A history."
    assert direction in d26 and direction in answer
    assert "amended by D26" in decisions.split("## D21.", 1)[1].split("## D22.", 1)[0]
    assert "amended by D26" in decisions.split("## D22.", 1)[1].split("## D23.", 1)[0]
    assert "docs/beyond-workshop-value.md" in readme
    assert "v1.0-workshop-baseline" in beyond
    assert_synthetic_text(beyond)


def test_supporting_documents_and_six_enhancements_api_contracts(tmp_path: Path):
    """End-to-end API contract check for Supporting Documents viewer and all 6 best-practice endpoints."""
    from fastapi.testclient import TestClient

    twin_backend = REPO_ROOT / "apps" / "twin" / "backend"
    if str(twin_backend) not in sys.path:
        sys.path.insert(0, str(twin_backend))

    from impactweb.app import create_app as create_iw_app
    from world_bundle_example import SCHEDULE, example_app, planning_files

    iw_app = create_iw_app(
        database_url=f"sqlite:///{(tmp_path / 'iw_u5a.db').as_posix()}",
        scenario_dir=SCENARIO_DIR,
        auth_mode="local",
        jwt_secret="test-secret-u5a",
        twin_sync_token="test-sync-u5a",
    )
    iw_cli = TestClient(iw_app)
    assert iw_cli.get("/api/v1/scenario/config").json()["event_id"] == "TAR-5A-2028"
    iw_docs = iw_cli.get("/api/v1/documents").json()
    assert len(iw_docs) == 18
    assert iw_cli.get("/api/v1/documents/email-01-c5101-nozzle-n3-late-add.eml").status_code == 200

    legacy = {"DOC-EML-02", "DOC-PDF-01", "DOC-PDF-02", "DOC-PDF-03", "DOC-PDF-05"}
    fallback = json.loads((DOCS_DIR / "index.json").read_bytes())["documents"]
    assert {r["id"] for r in fallback if r.get("archive_only")} == legacy

    def check_archives(client):
        index = client.get("/api/v1/documents").json()
        archived = [r for r in index if r.get("archive_only")]
        stage_two = {r["id"] for r in index if r["stage"] == 2}
        assert len(stage_two) == 8
        assert {r["id"] for r in archived} == stage_two | legacy
        assert all("Archive" in r["title"] and "World Model v2" in r["summary"] for r in archived)
        for figure in ("382.1", "1,644", "1,979,059", "55,413,652", "13.3639"):
            assert figure not in json.dumps(index + fallback)
        for row in archived:
            path = "/api/v1/documents/" + row["filename"]
            assert client.get(path).status_code == 410
            raw = client.get(path, params={"archive": "true"})
            assert raw.status_code == 200
            assert raw.headers["content-disposition"].startswith('attachment; filename="archive-unit5a-v1-')
            assert hashlib.sha256(raw.content).hexdigest() == row["sha256"]
            if row["filename"].endswith(".html"):
                assert raw.headers.get("content-security-policy") == "sandbox"
    check_archives(iw_cli)
    assert iw_cli.get("/api/v1/documents/..%2Fmanifest.json").status_code in {400, 404}

    files = planning_files()
    daily = files[SCHEDULE]["economics"]["lp_daily_outage_margin_usd"]
    tw_app = example_app(
        files=files,
        scenario_dir=SCENARIO_DIR,
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        auth_mode="local",
        jwt_secret="test-secret-u5a",
    )
    tw_cli = TestClient(tw_app)
    check_archives(tw_cli)
    assert tw_cli.post("/api/v1/sync?exercise_id=EX-DEMO").status_code == 200
    assert tw_cli.get("/api/v1/scenario/config").json()["unit_id"] == "5A"
    assert tw_cli.get("/api/v1/process-basis").json()["lpo_economics"]["ppc_lp_lpo_usd_per_day"] == daily
    tw_docs = tw_cli.get("/api/v1/documents?tag=C-5101").json()
    assert len(tw_docs) >= 2
    assert tw_cli.get("/api/v1/documents/unit-5a-master-blinds-list.csv").status_code == 200
    assert tw_cli.get("/api/v1/documents/..%2Fscenario-config.json").status_code in {400, 404}

    kpis = tw_cli.get("/api/v1/kpis?exercise_id=EX-DEMO").json()
    assert kpis["scope_growth_benchmark"]["ppc_lp_lpo_usd_per_day"] == daily
    assert kpis["scope_growth_benchmark"]["ap_networks_avg_pct"] == 19.0
    assert kpis["scope_growth_benchmark"]["top_quartile_pct"] == 7.0
    assert kpis["cold_eyes_checklist"]["total_gates"] == 5
    assert kpis["rbi_and_nii_summary"]["nii_candidate_count"] >= 1
    assert len(kpis["capital_tie_ins"]) == 4
    assert kpis["critical_path_summary"]["item_count"] >= 1
    assert len(kpis["one_in_one_out_offsets"]) >= 3
    assert kpis["prior_tar_2025_comparison"]["prior_event_id"] == "TAR-5A-2025"

    cut = tw_cli.post(
        "/api/v1/cut-line/evaluate",
        json={"exercise_id": "EX-DEMO", "budget_usd": 16_000_000},
    ).json()
    assert len(cut["lookback_expiry_warnings"]) >= 1
    prefill = tw_cli.get("/api/v1/change-requests/prefill?exercise_id=EX-DEMO&tag=C-5101").json()
    assert len(prefill["one_in_one_out_offsets"]) >= 3


def test_synthetic_filter_allows_all_unit_5a_work_requests_and_blocks_adversarial_inputs():
    from impactweb.filter import assert_synthetic_text

    # Every shipped Unit 5A work request and late-scope change request must pass the fail-closed filter
    wl = _load("work-requests.json")
    for wr in wl["work_requests"]:
        assert_synthetic_text(wr["title"], wr["equipment_text"], wr["description"])

    late = _load("late-scope.json")
    for cr in late["scripted_changes"]:
        assert_synthetic_text(cr["title"], cr.get("equipment_tag"), cr["reason"])

    # Unit-prefixed synthetic tags such as 510-HV-5103 and 510-P-0412 must pass
    assert_synthetic_text("510-HV-5103", "510-P-0412", "E-5101B", "ENV-510-02")

    # Adversarial real-company, hyphenated site, email-domain, and quote-prefixed tag inputs must be blocked
    blocked_samples = [
        "Deer-Park hydrotreater inspection",
        "Port-Arthur unit turnaround",
        "Baton-Rouge exchanger bundle",
        "john.doe@exxon.com",
        "Marathon refinery scope add",
        "Texas_City compressor seal",
        "CDU-101 real tag",
        'x"-P-4001',
        'bad"-P-1001',
        '8"-P-2014',
        "&quot;-P-4001",
    ]
    for sample in blocked_samples:
        with pytest.raises(ValueError):
            assert_synthetic_text(sample)
