"""Tests for live + offline Text-to-Cypher translation, safety guards, and real Relate execution."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "apps" / "impactweb" / "backend"))
sys.path.insert(0, str(REPO_ROOT / "apps" / "twin" / "backend"))

from impactweb.app import create_app as create_impactweb_app  # noqa: E402
from twin.app import create_app as create_twin_app  # noqa: E402
from twin.clients import CmmsClient, ImpactWebClient  # noqa: E402
from twin.explorer import (  # noqa: E402
    UNIT5A_RELATE_SCHEMA,
    _UNSAFE_ENGLISH_RE,
    generate_adhoc_cypher,
    translate_text_to_cypher_local,
    validate_readonly_cypher,
)
from twin.matcher import AiClientConfig  # noqa: E402


def _make_stack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, dict[str, str]]:
    from impactweb.auth import issue_jwt

    monkeypatch.delenv("TWIN_PLANNING_AI_ONLY", raising=False)
    monkeypatch.setenv("AUTH_MODE", "local")
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "false")
    monkeypatch.setenv("JWT_SECRET", "jwt-t2c-test")
    db_path = tmp_path / "impactweb_t2c.db"
    iw_app = create_impactweb_app(
        database_url=f"sqlite:///{db_path}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        twin_sync_token="sync-t2c",
        twin_raise_token="raise-t2c",
        auth_mode="local",
        jwt_secret="jwt-t2c-test",
    )
    iw = TestClient(iw_app)
    iw_cli = ImpactWebClient(
        base_url="http://testserver",
        sync_token="sync-t2c",
        raise_token="raise-t2c",
        http_client=iw,
    )
    cmms_cli = CmmsClient(base_url="http://testserver", sync_token="sync-t2c", http_client=iw)
    twin_app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        impactweb_client=iw_cli,
        cmms_client=cmms_cli,
        twin_sync_token="sync-t2c",
        auth_mode="local",
        jwt_secret="jwt-t2c-test",
    )
    twin = TestClient(twin_app)
    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=true").status_code == 200
    auth_hdr = {"Authorization": f"Bearer {issue_jwt('usr-planner', 'j.planner@demo.local', 'jwt-t2c-test')}"}
    return twin, auth_hdr


def _run_relate(relate_bin: str, db_file: Path, cypher: str) -> list[dict]:
    q_res = subprocess.run(
        [relate_bin, "query", "--database", str(db_file), "--format", "json", cypher],
        text=True,
        capture_output=True,
        check=False,
    )
    assert q_res.returncode == 0, f"Relate failed:\n{cypher}\n{q_res.stderr}"
    payload = json.loads(q_res.stdout)
    rows = payload.get("data", payload.get("rows")) if isinstance(payload, dict) else payload
    assert isinstance(rows, list), f"Unexpected Relate output: {payload!r}"
    return rows


def test_schema_prompt_matches_scenario_data_and_exported_relate_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UNIT5A_RELATE_SCHEMA matches independent scenario data bounds and actual exported Relate Cypher."""
    work_requests = json.loads(
        (REPO_ROOT / "data" / "scenario" / "work-requests.json").read_text(encoding="utf-8")
    )["work_requests"]
    ript_min = min(int(r["ript_score"]) for r in work_requests)
    ript_max = max(int(r["ript_score"]) for r in work_requests)
    assert f"ript (int {ript_min}..{ript_max})" in UNIT5A_RELATE_SCHEMA

    twin, _ = _make_stack(tmp_path, monkeypatch)
    export_script = twin.get("/api/v1/graph/export.cypher?exercise_id=EX-DEMO").text
    assert "mandatory: true" in export_script and "mandatory: false" in export_script
    for rel_type in ("CONNECTS_TO_SHEET", "DOCUMENTS_SHEET", "SPANS_SHEET", "BOUNDED_BY", "PROTECTS", "MEASURES"):
        assert f":{rel_type}" in export_script
        assert rel_type in UNIT5A_RELATE_SCHEMA


def _parse_exported_cypher_graph(export_script: str) -> dict[str, object]:
    """Parse exported Relate Cypher statements into label combos, properties, and typed edges."""
    import re
    from collections import defaultdict

    key_to_labels: dict[str, tuple[str, ...]] = {}
    key_to_props: dict[str, dict[str, object]] = {}
    props_by_label: dict[str, set[str]] = defaultdict(set)
    label_combos: set[tuple[str, ...]] = set()
    edges: list[tuple[tuple[str, ...], str, tuple[str, ...], str, str]] = []
    rel_props: dict[str, set[str]] = defaultdict(set)

    node_re = re.compile(r"CREATE \(:([A-Za-z0-9_:]+)\s*\{(.*)\}\);$")
    rel_re = re.compile(
        r'MATCH \(a \{key: ("(?:\\.|[^"\\])*")\}\), \(b \{key: ("(?:\\.|[^"\\])*")\}\)\s+'
        r"CREATE \(a\)-\[:([A-Za-z0-9_]+)(?:\s*\{(.*)\})?\]->\(b\);$"
    )
    prop_key_re = re.compile(r"(?:^|,\s*)([A-Za-z_][A-Za-z0-9_]*):\s*(?=\"|-?\d|true|false|null)")
    str_prop_re = re.compile(r'(?:^|,\s*)([A-Za-z_][A-Za-z0-9_]*):\s*("(?:\\.|[^"\\])*")')

    for raw_line in export_script.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("CREATE (:"):
            m = node_re.match(line)
            assert m, f"Could not parse exported node line: {line[:160]}"
            labels = tuple(m.group(1).split(":"))
            props_str = m.group(2)
            prop_keys = prop_key_re.findall(props_str)
            parsed_str_props = {k: json.loads(v) for k, v in str_prop_re.findall(props_str)}
            key = str(parsed_str_props["key"])
            key_to_labels[key] = labels
            key_to_props[key] = parsed_str_props
            label_combos.add(labels)
            for lbl in labels:
                props_by_label[lbl].update(prop_keys)
        elif line.startswith("MATCH (a {key: "):
            m = rel_re.match(line)
            assert m, f"Could not parse exported rel line: {line[:180]}"
            fk = str(json.loads(m.group(1)))
            tk = str(json.loads(m.group(2)))
            rtype = m.group(3)
            rprops = m.group(4) or ""
            edges.append((key_to_labels[fk], rtype, key_to_labels[tk], fk, tk))
            if rprops:
                rel_props[rtype].update(prop_key_re.findall(rprops))
        else:
            raise AssertionError(f"Unexpected exported Cypher statement: {line[:160]}")

    return {
        "key_to_labels": key_to_labels,
        "key_to_props": key_to_props,
        "props_by_label": dict(props_by_label),
        "label_combos": label_combos,
        "edges": edges,
        "rel_props": dict(rel_props),
    }


def _parse_schema_prompt(schema_text: str) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Extract node bullet descriptions and relationship lines from UNIT5A_RELATE_SCHEMA."""
    import re

    node_section, sep, rel_section = schema_text.partition("Relationships:")
    assert sep, "UNIT5A_RELATE_SCHEMA must contain a 'Relationships:' section"

    node_lines: dict[str, str] = {}
    for line in node_section.splitlines():
        m = re.match(r"^\s*-\s*([A-Za-z][A-Za-z0-9_]*)\b(.*)$", line)
        if m:
            node_lines[m.group(1)] = line

    rel_lines: dict[str, list[str]] = {}
    for line in rel_section.splitlines():
        for rtype in re.findall(r"\[:([A-Z0-9_]+)\]", line):
            rel_lines.setdefault(rtype, []).append(line)

    return node_lines, rel_lines


def test_unit5a_relate_schema_parity_with_exported_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UNIT5A_RELATE_SCHEMA stays in parity with the live exported Unit 5A Relate graph."""
    import re

    twin = _make_stack(tmp_path, monkeypatch)
    export_script = twin.get("/api/v1/graph/export.cypher?exercise_id=EX-DEMO").text
    graph = _parse_exported_cypher_graph(export_script)
    props_by_label: dict[str, set[str]] = graph["props_by_label"]  # type: ignore[assignment]
    label_combos: set[tuple[str, ...]] = graph["label_combos"]  # type: ignore[assignment]
    edges: list[tuple[tuple[str, ...], str, tuple[str, ...], str, str]] = graph["edges"]  # type: ignore[assignment]
    key_to_props: dict[str, dict[str, object]] = graph["key_to_props"]  # type: ignore[assignment]

    node_lines, rel_lines = _parse_schema_prompt(UNIT5A_RELATE_SCHEMA)

    # 1. Low-value geometry labels stay omitted from the LLM schema prompt
    omitted_geometry_labels = {"PipeTee", "PlotPlanMeta"}
    for omitted in omitted_geometry_labels:
        assert omitted in props_by_label, f"Expected {omitted} in live export for test validity"
        assert omitted not in UNIT5A_RELATE_SCHEMA, f"Low-value label {omitted} must stay omitted"

    # 2. All core + 4.2 labels appear as documented bullets, and new labels list every exported property
    required_node_labels = {
        "Equipment",
        "Nozzle",
        "IsolationEnvelope",
        "Valve",
        "Instrument",
        "PipingSegment",
        "OffPageConnector",
        "Document",
        "ScopeItem",
        "PidSheet",
        "Area",
        "Activity",
        "LogisticsObject",
        "Permit",
        "PlotPosition",
    }
    for label in sorted(required_node_labels):
        assert label in props_by_label, f"Missing {label} from live export"
        assert label in node_lines, f"Label {label} missing from UNIT5A_RELATE_SCHEMA node bullets"

    for new_label in ("Activity", "LogisticsObject", "Permit", "PlotPosition"):
        expected_props = {p for p in props_by_label[new_label] if p != "key"}
        documented_tokens = set(re.findall(r"\b[a-z_][a-z0-9_]*\b", node_lines[new_label]))
        missing_props = sorted(expected_props - documented_tokens)
        assert not missing_props, (
            f"UNIT5A_RELATE_SCHEMA line for {new_label} is missing exported properties: {missing_props}"
        )

    # 3. Every emitted Equipment, Valve, and ScopeItem sub-label is documented
    sublabels_by_parent: dict[str, set[str]] = {"Equipment": set(), "Valve": set(), "ScopeItem": set()}
    for combo in label_combos:
        for parent in sublabels_by_parent:
            if parent in combo:
                sublabels_by_parent[parent].update(l for l in combo if l not in {parent, "Asset"})

    for parent, subs in sorted(sublabels_by_parent.items()):
        assert subs, f"Expected emitted sub-labels for {parent}"
        # Match tokens in the whole schema section so sub-labels may live on a sub-bullet under the parent
        node_section = UNIT5A_RELATE_SCHEMA.partition("Relationships:")[0]
        documented_labels = set(re.findall(r"\b[A-Z][A-Za-z0-9_]*\b", node_section))
        missing_subs = sorted(subs - documented_labels)
        assert not missing_subs, (
            f"UNIT5A_RELATE_SCHEMA is missing emitted {parent} sub-labels: {missing_subs}"
        )

    # Verify control valves really lack BlockValve/ReliefValve in the live export
    control_valves = [
        k for k, lbls in graph["key_to_labels"].items()  # type: ignore[union-attr]
        if "Valve" in lbls and key_to_props[k].get("role") == "control"
    ]
    assert len(control_valves) == 8
    for cv_key in control_valves:
        cv_labels = graph["key_to_labels"][cv_key]  # type: ignore[index]
        assert "BlockValve" not in cv_labels and "ReliefValve" not in cv_labels
    assert "control" in node_lines["Valve"] or "role='control'" in UNIT5A_RELATE_SCHEMA.partition("Relationships:")[0]

    # 4. Every exported relationship type is documented with accurate endpoints
    exported_rel_types = {rt for _, rt, _, _, _ in edges}
    missing_rels = sorted(exported_rel_types - set(rel_lines))
    assert not missing_rels, f"UNIT5A_RELATE_SCHEMA is missing exported relationship types: {missing_rels}"

    expected_shapes = {
        "SCHEDULED_FOR": ("Activity", "Equipment"),
        "PERMITTED_FOR": ("Permit", "Equipment"),
        "OCCUPIES_ZONE": ("LogisticsObject", "Area"),
        "POSITIONED_AT": ("Equipment", "PlotPosition"),
        "SUCTION_VALVE": ("Equipment", "BlockValve"),
        "DISCHARGE_VALVE": ("Equipment", "BlockValve"),
    }
    for rtype, (src, dst) in expected_shapes.items():
        # Confirm live export matches the shape
        assert any(src in fl and dst in tl for fl, rt, tl, _, _ in edges if rt == rtype), (
            f"Live export does not contain ({src})-[:{rtype}]->({dst})"
        )
        # Confirm schema line names both endpoints around the relationship
        matched = False
        for line in rel_lines[rtype]:
            m = re.search(rf"\(([^)]+)\)-\[:{rtype}\]->\(([^)]+)\)", line)
            if m and src in m.group(1) and dst in m.group(2):
                matched = True
                break
        assert matched, f"UNIT5A_RELATE_SCHEMA missing ({src})-[:{rtype}]->({dst}) shape"

    # 5. RESOLVES_TO must include Equipment, parent Valve (not just BlockValve/ReliefValve), Instrument, and PipingSegment
    control_wr_targets: dict[str, tuple[str, ...]] = {}
    for fl, rt, tl, fk, _tk in edges:
        if rt == "RESOLVES_TO":
            req_id = str(key_to_props[fk].get("request_id", ""))
            if req_id in {"WR-5A-0130", "WR-5A-0131", "WR-5A-0132"}:
                control_wr_targets[req_id] = tl
    assert set(control_wr_targets) == {"WR-5A-0130", "WR-5A-0131", "WR-5A-0132"}
    for req_id, tl in control_wr_targets.items():
        assert "Valve" in tl and "BlockValve" not in tl and "ReliefValve" not in tl, (
            f"Expected {req_id} to resolve to bare Valve:Asset, got {tl}"
        )

    resolves_targets: set[str] = set()
    for line in rel_lines["RESOLVES_TO"]:
        m = re.search(r"-\[:RESOLVES_TO\]->\(([^)]+)\)", line)
        assert m, f"Could not parse RESOLVES_TO target in line: {line!r}"
        # Extract label tokens after ':' (e.g. 't:Equipment|Valve|Instrument|PipingSegment')
        target_spec = m.group(1).split(":", 1)[1] if ":" in m.group(1) else m.group(1)
        resolves_targets.update(re.findall(r"\b[A-Z][A-Za-z0-9_]*\b", target_spec))
    required_resolves_targets = {"Equipment", "Valve", "Instrument", "PipingSegment"}
    assert required_resolves_targets.issubset(resolves_targets), (
        f"RESOLVES_TO targets must include {sorted(required_resolves_targets)}, got {sorted(resolves_targets)}"
    )


def test_local_text_to_cypher_translation_rules_and_negations() -> None:
    """Supported Unit 5A prompts translate cleanly and honor negations, comparators, and specific tags."""
    prompts: list[tuple[str, list[str]]] = [
        ("Show all boundary valves on ENV-510-02", ["BOUNDED_BY", "ENV-510-02"]),
        ("Which P&ID sheets connect to 510-PID-002 via off-page connectors?", ["CONNECTS_TO_SHEET", "510-PID-002"]),
        ("List PSVs protecting equipment on 510-PID-002", ["ReliefValve", "510-PID-002"]),
        ("List PSVs protecting equipment in ENV-510-02", ["ReliefValve", "ENV-510-02"]),
        ("Which supporting documents reference 510-PID-002?", ["DOCUMENTS_SHEET", "510-PID-002"]),
        ("Show work requests with RIPT >= 20 inside ENV-510-02", ["ENV-510-02", "s.ript >= 20"]),
        ("Show work requests with RIPT greater than or equal to 20", ["s.ript >= 20"]),
        ("Show work requests with RIPT less than or equal to 15", ["s.ript <= 15"]),
        ("Show work requests with RIPT greater than 20 inside ENV-510-02", ["ENV-510-02", "s.ript > 20"]),
        ("Show work requests with RIPT 20 in ENV-510-02", ["ENV-510-02", "s.ript = 20"]),
        ("Show work requests below RIPT 15 in ENV-510-02", ["ENV-510-02", "s.ript < 15"]),
        ("Show work requests below RIPT 15 that are not mandatory", ["s.mandatory = false", "s.ript < 15"]),
        ("Show work requests above RIPT 20 in ENV-510-02", ["ENV-510-02", "s.ript > 20"]),
        ("List work requests with RIPT 22 or fewer in area 510-C", ["510-C", "s.ript <= 22"]),
        (
            "Which Unit 5A equipment tags in isolation envelope ENV-510-02 have mandatory work requests with RIPT score 20 or higher?",
            ["ENV-510-02", "s.mandatory = true", "s.ript >= 20"],
        ),
        ("Show work requests that are not mandatory in ENV-510-02", ["ENV-510-02", "s.mandatory = false"]),
        ("Show work requests without the mandatory flag in ENV-510-02", ["ENV-510-02", "s.mandatory = false"]),
        ("List work requests on R-5101 with RIPT at least 18", ["R-5101", "s.ript >= 18"]),
        ("List instruments measuring E-5101B", ["MEASURES", "E-5101B"]),
        ("Show instrument PT-5110", ["Instrument", "PT-5110"]),
        ("Show valve HV-5101", ["Valve", "HV-5101"]),
        ("What equipment is in area 510-C?", ["510-C"]),
        ("Show exchangers in 510-A", [":Exchanger", "510-A"]),
        ("Show vessels in area 510-A", [":Vessel", "510-A"]),
        ("Show pumps", [":RotatingEquipment", 'e.equipment_class = "pump"']),
        ("Show compressors", [":RotatingEquipment", 'e.equipment_class = "compressor"']),
        ("Show turbines in area 510-F", [":RotatingEquipment", "510-F", 'e.equipment_class = "turbine"']),
        ("Which envelopes contain the pumps?", [":IsolationEnvelope", ":RotatingEquipment", 'e.equipment_class = "pump"']),
        ("Show boundary valves in area 510-A", ["BOUNDED_BY", 'v.area = "510-A"']),
        ("Show block valves on sheet 510-PID-002", [":BlockValve", "510-PID-002"]),
        ("Show all valves", ["MATCH (v:Valve) RETURN"]),
        ("Which isolation envelopes contain the reactors?", [":IsolationEnvelope", ":Reactor"]),
        ("Show all exchangers in Unit 5A", ["Exchanger"]),
        ("Which isolation envelopes span 510-PID-002?", ["SPANS_SHEET", "510-PID-002"]),
        ("Show equipment on 510-PID-002", ["ON_SHEET", "510-PID-002"]),
        ("What envelopes contain E-5101B?", ["E-5101B"]),
    ]

    for question, expected_tokens in prompts:
        cypher, err = translate_text_to_cypher_local(question)
        assert err is None, f"Unexpected local error for {question!r}: {err}"
        assert cypher is not None
        for tok in expected_tokens:
            assert tok in cypher, f"Expected {tok!r} in {cypher!r} for {question!r}"
        assert validate_readonly_cypher(cypher) == cypher
        assert "LIMIT 50" in cypher

    # Out-of-range RIPT threshold must NOT be silently clamped to 25
    c_over30, err_over30 = translate_text_to_cypher_local("Show scope in ENV-510-02 with RIPT >= 30")
    assert err_over30 is None and c_over30 is not None
    assert "s.ript >= 30" in c_over30
    assert "s.ript >= 25" not in c_over30

    # Ordinary maintenance wording ("remove") inside a question is not false-flagged as a mutation command
    assert _UNSAFE_ENGLISH_RE.search("Show work requests to remove blinds on ENV-510-02") is None


def test_local_text_to_cypher_executes_and_matches_scenario_ground_truth_in_relate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Execute translated Cypher in real Relate and verify results against independent Unit 5A ground truth."""
    relate_bin = shutil.which("relate")
    if not relate_bin:
        pytest.skip("relate binary not installed on this host")

    twin, _ = _make_stack(tmp_path, monkeypatch)
    export_script = twin.get("/api/v1/graph/export.cypher?exercise_id=EX-DEMO").text
    db_file = tmp_path / "unit5a_t2c.relate"
    load_res = subprocess.run(
        [relate_bin, "query", "--database", str(db_file)],
        input=export_script,
        text=True,
        capture_output=True,
        check=False,
    )
    assert load_res.returncode == 0, f"relate load failed: {load_res.stderr}"

    # Build independent ENV-510-02 accepted scope ground truth from Twin's synced scope items + envelopes
    env_tags = {
        e["id"]: set(e["equipment_tags"]) for e in twin.get("/api/v1/plant/envelopes").json()
    }
    scope_items = twin.get("/api/v1/scope-items?exercise_id=EX-DEMO").json()
    env02_accepted = [
        it for it in scope_items if it["match_status"] == "accepted" and it["resolved_tag"] in env_tags["ENV-510-02"]
    ]

    # 1. Sample 5 (mandatory + RIPT >= 20 in ENV-510-02) matches independent ground truth exactly
    c_s5, err = translate_text_to_cypher_local(
        "Which Unit 5A equipment tags in isolation envelope ENV-510-02 have mandatory work requests with RIPT score 20 or higher?"
    )
    assert err is None and c_s5 is not None
    expected_s5 = {it["request_id"] for it in env02_accepted if it["mandatory"] and it["ript_score"] >= 20}
    actual_s5 = {r["request_id"] for r in _run_relate(relate_bin, db_file, c_s5)}
    assert expected_s5 and actual_s5 == expected_s5

    # 2. Negation ("not mandatory" in ENV-510-02) returns discretionary rows, NOT mandatory rows
    c_not_mand, err = translate_text_to_cypher_local("Show work requests that are not mandatory in ENV-510-02")
    assert err is None and c_not_mand is not None
    expected_disc = {it["request_id"] for it in env02_accepted if not it["mandatory"]}
    actual_disc = {r["request_id"] for r in _run_relate(relate_bin, db_file, c_not_mand)}
    assert expected_disc and actual_disc == expected_disc

    # 3. Strict '>' ("RIPT greater than 20") excludes RIPT == 20
    c_gt20, err = translate_text_to_cypher_local("Show work requests with RIPT greater than 20 inside ENV-510-02")
    assert err is None and c_gt20 is not None
    expected_gt20 = {it["request_id"] for it in env02_accepted if it["ript_score"] > 20}
    actual_gt20 = {r["request_id"] for r in _run_relate(relate_bin, db_file, c_gt20)}
    assert expected_gt20 and actual_gt20 == expected_gt20

    # 4. Bare equality ("RIPT 20") returns only RIPT == 20 rows
    c_eq20, err = translate_text_to_cypher_local("Show work requests with RIPT 20 in ENV-510-02")
    assert err is None and c_eq20 is not None
    expected_eq20 = {it["request_id"] for it in env02_accepted if it["ript_score"] == 20}
    actual_eq20 = {r["request_id"] for r in _run_relate(relate_bin, db_file, c_eq20)}
    assert actual_eq20 == expected_eq20

    # 5. Prefix comparator ("below RIPT 15") matches independent ground truth
    c_lt15, err = translate_text_to_cypher_local("Show work requests below RIPT 15 in ENV-510-02")
    assert err is None and c_lt15 is not None
    expected_lt15 = {it["request_id"] for it in env02_accepted if it["ript_score"] < 15}
    actual_lt15 = {r["request_id"] for r in _run_relate(relate_bin, db_file, c_lt15)}
    assert actual_lt15 == expected_lt15

    # 6. Class + area filter ("Show vessels in area 510-A") and rotating subtypes match independent ground truth
    c_va, err = translate_text_to_cypher_local("Show vessels in area 510-A")
    assert err is None and c_va is not None
    eq_list = twin.get("/api/v1/plant/equipment").json()
    expected_va = {e["tag"] for e in eq_list if e["area"] == "510-A" and "Vessel" in e.get("labels", [])}
    actual_va = {r["tag"] for r in _run_relate(relate_bin, db_file, c_va)}
    assert expected_va and actual_va == expected_va

    c_pumps, err = translate_text_to_cypher_local("Show pumps")
    assert err is None and c_pumps is not None
    expected_pumps = {e["tag"] for e in eq_list if e["equipment_class"] == "pump"}
    actual_pumps = {r["tag"] for r in _run_relate(relate_bin, db_file, c_pumps)}
    assert len(expected_pumps) == 8 and actual_pumps == expected_pumps

    c_turb, err = translate_text_to_cypher_local("Show turbines in area 510-F")
    assert err is None and c_turb is not None
    actual_turb = {r["tag"] for r in _run_relate(relate_bin, db_file, c_turb)}
    assert actual_turb == {"KT-5101"}

    # 6b. Valve role precision: boundary valves in 510-A exclude control valve LV-5121; block valves on 510-PID-002 exclude FV-5111/5112/5115
    c_bv_a, err = translate_text_to_cypher_local("Show boundary valves in area 510-A")
    assert err is None and c_bv_a is not None
    rows_bv_a = _run_relate(relate_bin, db_file, c_bv_a)
    assert len(rows_bv_a) == 16 and "LV-5121" not in {r["tag"] for r in rows_bv_a}

    c_blk_02, err = translate_text_to_cypher_local("Show block valves on sheet 510-PID-002")
    assert err is None and c_blk_02 is not None
    tags_blk_02 = {r["tag"] for r in _run_relate(relate_bin, db_file, c_blk_02)}
    assert tags_blk_02 and not (tags_blk_02 & {"FV-5111", "FV-5112", "FV-5115"})

    c_ctrl, err = translate_text_to_cypher_local("Show control valves")
    assert err is None and c_ctrl is not None
    rows_ctrl = _run_relate(relate_bin, db_file, c_ctrl)
    assert len(rows_ctrl) == 8 and all(r["role"] == "control" for r in rows_ctrl)

    # 7. Out-of-range RIPT >= 30 truthfully returns 0 rows
    c_over30, _ = translate_text_to_cypher_local("Show scope in ENV-510-02 with RIPT >= 30")
    assert c_over30 and _run_relate(relate_bin, db_file, c_over30) == []

    # 6. Envelope-scoped PSVs, single instrument tag, single valve tag, and showcase prompts return exact non-empty rows
    for prompt in (
        "Show all boundary valves on ENV-510-02",
        "Which P&ID sheets connect to 510-PID-002 via off-page connectors?",
        "List PSVs protecting equipment on 510-PID-002",
        "List PSVs protecting equipment in ENV-510-02",
        "Which supporting documents reference 510-PID-002?",
        "Show instrument PT-5110",
        "Show valve HV-5101",
    ):
        cypher, err = translate_text_to_cypher_local(prompt)
        assert err is None and cypher is not None
        rows = _run_relate(relate_bin, db_file, cypher)
        assert len(rows) > 0, f"Expected non-empty Relate result for {prompt!r}"
        if "ENV-510-02" in prompt:
            assert all(r.get("envelope") == "ENV-510-02" for r in rows)
        if "PT-5110" in prompt:
            assert len(rows) == 1 and rows[0]["instrument_tag"] == "PT-5110"
        if "HV-5101" in prompt:
            assert all(r["tag"] == "HV-5101" for r in rows)


def test_local_text_to_cypher_fails_closed_on_mutations_and_unmappable_constraints() -> None:
    """Mutations, unparseable RIPT filters, and unsupported qualifiers fail closed instead of dropping filters."""
    mutation_prompts = [
        "Delete all equipment nodes",
        "Please delete all valves in Unit 5A",
        "DROP all valves",
        "CREATE a fake pump E-9999",
        "MERGE (n:Equipment {tag: 'X'})",
        "Can you detach delete every node?",
    ]
    for prompt in mutation_prompts:
        cypher, err = translate_text_to_cypher_local(prompt)
        assert cypher is None, f"Unsafe prompt should have been blocked: {prompt!r} -> {cypher!r}"
        assert err and "read-only" in err.lower()

    unmappable_prompts = [
        "Which equipment in ENV-510-02 needs a valve overhaul?",
        "Show work requests in ENV-510-02 involving valve repair",
        "Show work requests needing refractory in ENV-510-02",
        "Show work requests whose status is pending in ENV-510-02",
        "Show work requests taking over 40 hours in ENV-510-02",
        "Show scope in ENV-510-02 with RIPT greater than",
        "Show work requests that are not RIPT >= 20 in ENV-510-02",
        "Show work requests that are not high-RIPT in ENV-510-02",
        "Show work requests that are non-high-ript in ENV-510-02",
        "Show work requests that are non high-ript in ENV-510-02",
        "Show work that isn't high-ript in ENV-510-02",
        "Show work requests that are not below RIPT 15 in ENV-510-02",
        "Show work requests that are not over RIPT 20 in ENV-510-02",
        "Show work requests except for RIPT >= 20 in ENV-510-02",
        "Show work requests with no more than RIPT 18 in ENV-510-02",
        "Show work requests with not more than RIPT 18",
        "Show work requests with not less than RIPT 20",
        "Show work requests with RIPT >= 10 and RIPT < 15 in ENV-510-02",
        "Show work requests with RIPT >= 10 and < 15 in ENV-510-02",
        "Show work requests with RIPT between 10 and 20 in ENV-510-02",
        "Show valves on exchangers",
        "Which isolation envelopes span 510-PID-002 for exchangers",
        "Show equipment not in ENV-510-02",
        "Show none of the exchangers",
        "Show equipment other than E-5101",
        "Show equipment with the exception of E-5101",
        "Show all equipment apart from E-5101",
        "Show equipment aside from E-5101",
        "Show mandatory and discretionary work requests",
        "Show work requests that are mandatory or RIPT >= 20 in ENV-510-02",
        "Show scope in ENV-510-02 or on 510-PID-001",
        "Show scope on 510-PID-001 and 510-PID-002",
        "Show equipment E-5101 and E-5102",
        "Show scope in ENV-510-01 and ENV-510-02",
        "Show exchangers and vessels in 510-A",
        "Show scope items with cost over $500000 in ENV-510-02",
        "Which scope items in ENV-510-02 need a bundle pull?",
    ]
    for prompt in unmappable_prompts:
        cypher, err = translate_text_to_cypher_local(prompt)
        assert cypher is None, f"Unsupported constraint should fail closed, not misroute: {prompt!r} -> {cypher!r}"
        assert err


def test_adhoc_cypher_priority_external_ai_offline_fallback_and_no_model_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify live external AI priority, redacted model label, honest fallback_note, and fail-closed safety."""
    import twin.matcher as m

    m.clear_ai_cache()
    twin, auth_hdr = _make_stack(tmp_path, monkeypatch)

    # 1. Unconfigured external AI + allow_local_fallback=True runs local translator with 0 HTTP calls
    monkeypatch.delenv("DECIDER_API_KEY", raising=False)
    monkeypatch.delenv("DECIDER_CHAT_URL", raising=False)
    monkeypatch.delenv("REASON_MODEL", raising=False)

    http_calls = {"n": 0}

    def boom_post(*args, **kwargs):
        http_calls["n"] += 1
        raise AssertionError("No HTTP call should occur when external AI is unconfigured")

    monkeypatch.setattr(m.httpx, "post", boom_post)

    r_local = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={
            "exercise_id": "EX-DEMO",
            "question": "Show all boundary valves on ENV-510-02",
            "allow_external_ai": True,
            "allow_local_fallback": True,
        },
        headers=auth_hdr,
    )
    assert r_local.status_code == 200, r_local.text
    d_local = r_local.json()
    assert d_local["validated"] is True
    assert d_local["source"] == "local_deterministic"
    assert d_local["fallback_note"] is None
    assert d_local["model"] is None
    assert "BOUNDED_BY" in d_local["cypher"]
    assert http_calls["n"] == 0

    # 2. Live external AI configured -> prefers external AI, hides raw vendor/model string
    monkeypatch.setenv("DECIDER_API_KEY", "test-key-not-real")
    monkeypatch.setenv("DECIDER_CHAT_URL", "https://ai.example.invalid/chat/completions")
    monkeypatch.setenv("REASON_MODEL", "private-vendor/secret-chat-model-v9")

    ai_reply = {
        "status": 200,
        "content": "MATCH (env:IsolationEnvelope {id: 'ENV-510-02'})-[:BOUNDED_BY]->(v:Valve) RETURN v.tag AS tag, v.role AS role LIMIT 30",
    }

    seen_max_tokens: list[int] = []

    def fake_post(url, headers=None, json=None, timeout=None):
        http_calls["n"] += 1
        if isinstance(json, dict) and isinstance(json.get("max_tokens"), int):
            seen_max_tokens.append(json["max_tokens"])
        resp = MagicMock()
        resp.status_code = ai_reply["status"]
        resp.json.return_value = {"choices": [{"message": {"content": ai_reply["content"]}}]}
        return resp

    monkeypatch.setattr(m.httpx, "post", fake_post)

    r_ext = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={
            "exercise_id": "EX-DEMO",
            "question": "List boundary valves for ENV-510-02",
            "allow_external_ai": True,
            "allow_local_fallback": True,
        },
        headers=auth_hdr,
    )
    assert r_ext.status_code == 200
    d_ext = r_ext.json()
    assert d_ext["validated"] is True
    assert d_ext["source"] == "external_ai"
    assert d_ext["fallback_note"] is None
    assert d_ext["model"] == "external-chat-model"
    assert "private-vendor" not in json.dumps(d_ext)
    assert "secret-chat-model" not in json.dumps(d_ext)
    assert http_calls["n"] == 1
    # Ensure reasoning chat models receive sufficient completion budget (preventing finish_reason=length with empty content)
    assert seen_max_tokens and seen_max_tokens[0] >= 1024

    # 3. Transient external AI outage + allow_local_fallback=True -> falls back cleanly with honest fallback_note
    ai_reply["status"] = 503
    r_fb = twin.post(
        "/api/v1/explore/adhoc-cypher",
        json={
            "exercise_id": "EX-DEMO",
            "question": "List PSVs protecting equipment on 510-PID-002",
            "allow_external_ai": True,
            "allow_local_fallback": True,
        },
        headers=auth_hdr,
    )
    assert r_fb.status_code == 200
    d_fb = r_fb.json()
    assert d_fb["validated"] is True
    assert d_fb["source"] == "local_deterministic"
    assert d_fb["fallback_note"] and "temporarily unavailable" in d_fb["fallback_note"]
    assert "ReliefValve" in d_fb["cypher"]

    # 4. Unsafe write Cypher returned by external AI must STILL fail closed even with allow_local_fallback=True
    ai_reply["status"] = 200
    ai_reply["content"] = "MATCH (n:Equipment) DETACH DELETE n RETURN count(n)"
    res_unsafe = generate_adhoc_cypher(
        question="Show equipment on 510-PID-002",
        allow_external_ai=True,
        allow_local_fallback=True,
        ai_cfg=AiClientConfig(
            api_key="test-key-not-real",
            chat_url="https://ai.example.invalid/chat/completions",
            reason_model="private-vendor/secret-chat-model-v9",
        ),
    )
    assert res_unsafe["validated"] is False
    assert res_unsafe["cypher"] is None
    assert "private-vendor" not in json.dumps(res_unsafe)


def test_frontend_exposes_interactive_text_to_cypher_showcase() -> None:
    graph_src = (REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "GraphPanel.tsx").read_text(
        encoding="utf-8"
    )
    api_src = (REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "api.ts").read_text(encoding="utf-8")
    assert "Text-to-Cypher" in graph_src
    assert "Run Text-to-Cypher" in graph_src
    assert "External AI Text-to-Cypher" in graph_src
    assert "Local Text-to-Cypher (fallback)" in graph_src
    assert "Read-only syntax checked" in graph_src
    assert "allow_local_fallback" in api_src


def test_adhoc_cypher_passes_reason_effort_and_reports_live_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REASON_EFFORT enables reasoning-safe token/timeout caps; live failures do not claim AI is unconfigured."""
    import twin.matcher as m

    m.clear_ai_cache()
    cfg = AiClientConfig(
        api_key="test-key-not-real",
        chat_url="https://ai.example.invalid/chat/completions",
        reason_model="private-vendor/reasoning-model-v1",
    )
    captured: list[dict[str, object]] = []
    reply_state: dict[str, object] = {
        "status": 200,
        "finish_reason": "stop",
        "content": "MATCH (e:Equipment) RETURN e.tag AS tag LIMIT 10",
    }

    def fake_post(url, headers=None, json=None, timeout=None):
        captured.append({"json": json, "timeout": timeout})
        resp = MagicMock()
        resp.status_code = reply_state["status"]
        resp.json.return_value = {
            "choices": [
                {
                    "finish_reason": reply_state["finish_reason"],
                    "message": {"content": reply_state["content"]},
                }
            ]
        }
        return resp

    monkeypatch.setattr(m.httpx, "post", fake_post)

    # 1. REASON_EFFORT=low forwards reasoning effort and raises token/timeout caps
    monkeypatch.setenv("REASON_EFFORT", "low")
    res_low = generate_adhoc_cypher(
        question="Which equipment has the highest total man-hours and shares a scaffold?",
        allow_external_ai=True,
        allow_local_fallback=True,
        ai_cfg=cfg,
    )
    assert res_low["validated"] is True
    assert res_low["source"] == "external_ai"
    assert captured[-1]["json"]["reasoning"] == {"effort": "low", "exclude": True}
    assert captured[-1]["json"]["max_tokens"] == 6144
    assert captured[-1]["timeout"] == 75.0

    # 2. Unset/blank REASON_EFFORT preserves non-reasoning defaults
    m.clear_ai_cache()
    monkeypatch.setenv("REASON_EFFORT", "   ")
    res_default = generate_adhoc_cypher(
        question="Which equipment has the highest total man-hours and shares a scaffold?",
        allow_external_ai=True,
        allow_local_fallback=True,
        ai_cfg=cfg,
    )
    assert res_default["validated"] is True
    assert "reasoning" not in captured[-1]["json"]
    assert captured[-1]["json"]["max_tokens"] == 1024
    assert captured[-1]["timeout"] == 20.0

    # 3. Truncated reasoning reply (finish_reason=length) on a broad question must not blame missing config
    m.clear_ai_cache()
    monkeypatch.setenv("REASON_EFFORT", "low")
    reply_state.update({"status": 200, "finish_reason": "length", "content": None})
    res_len = generate_adhoc_cypher(
        question="Which equipment has the highest total man-hours and shares a scaffold?",
        allow_external_ai=True,
        allow_local_fallback=True,
        ai_cfg=cfg,
    )
    assert res_len["validated"] is False
    assert res_len["cypher"] is None
    assert "enable an external AI chat endpoint" not in (res_len["rejected_reason"] or "")
    assert "did not return a query" in (res_len["rejected_reason"] or "")
    assert res_len["fallback_note"] is None

    # 4. Outage (503) on a broad question must likewise report the live failure accurately
    reply_state.update({"status": 503, "finish_reason": "stop", "content": None})
    res_503 = generate_adhoc_cypher(
        question="Which equipment has the highest total man-hours and shares a scaffold?",
        allow_external_ai=True,
        allow_local_fallback=True,
        ai_cfg=cfg,
    )
    assert res_503["validated"] is False
    assert res_503["cypher"] is None
    assert "enable an external AI chat endpoint" not in (res_503["rejected_reason"] or "")
    assert "did not return a query" in (res_503["rejected_reason"] or "")

    # 5. Unconfigured AI on a broad question still advises enabling the external endpoint
    res_unconf = generate_adhoc_cypher(
        question="Which equipment has the highest total man-hours and shares a scaffold?",
        allow_external_ai=True,
        allow_local_fallback=True,
        ai_cfg=AiClientConfig(),
    )
    assert res_unconf["validated"] is False
    assert res_unconf["cypher"] is None
    assert "enable an external AI chat endpoint" in (res_unconf["rejected_reason"] or "")
