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


def _make_stack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[TestClient, TestClient, dict[str, str]]:
    from impactweb.auth import issue_jwt

    for var in (
        "PPC_OBSERVABLE_API_URL",
        "PPC_ROLE",
        "NEO4J_URI",
        "DISABLE_DEMO_LOGINS",
        "TWIN_PLANNING_AI_ONLY",
        "TWIN_WAVE_B_DB",
    ):
        monkeypatch.delenv(var, raising=False)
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
        wave_b_db_path=tmp_path / "wave_b.db",
    )
    twin = TestClient(twin_app)
    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=true").status_code == 200
    auth_hdr = {"Authorization": f"Bearer {issue_jwt('usr-planner', 'j.planner@demo.local', 'jwt-t2c-test')}"}
    return iw, twin, auth_hdr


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

    _iw, twin, _ = _make_stack(tmp_path, monkeypatch)
    export_script = twin.get("/api/v1/graph/export.cypher?exercise_id=EX-DEMO").text
    assert "mandatory: true" in export_script and "mandatory: false" in export_script
    for rel_type in ("CONNECTS_TO_SHEET", "DOCUMENTS_SHEET", "SPANS_SHEET", "BOUNDED_BY", "PROTECTS", "MEASURES"):
        assert f":{rel_type}" in export_script
        assert rel_type in UNIT5A_RELATE_SCHEMA


def _parse_cypher_prop_map(props_str: str) -> dict[str, object]:
    """Sequentially tokenize a flat JSON-valued Cypher property map and assert full consumption."""
    import re

    props: dict[str, object] = {}
    decoder = json.JSONDecoder()
    key_re = re.compile(r"([A-Za-z_][A-Za-z0-9_]*):\s*")
    scalar_re = re.compile(r"(?:-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null)(?=$|,|\s)")
    pos = 0
    length = len(props_str)

    while pos < length:
        while pos < length and props_str[pos].isspace():
            pos += 1
        if pos >= length:
            break
        m_key = key_re.match(props_str, pos)
        assert m_key, f"Expected property key at offset {pos} in {props_str!r}"
        key = m_key.group(1)
        assert key not in props, f"Duplicate property key {key!r} in {props_str!r}"
        pos = m_key.end()
        assert pos < length, f"Missing value for property {key!r} in {props_str!r}"
        if props_str[pos] == '"':
            try:
                value, pos = decoder.raw_decode(props_str, pos)
            except json.JSONDecodeError as exc:
                raise AssertionError(f"Invalid string literal for {key!r}: {exc}") from exc
        else:
            m_val = scalar_re.match(props_str, pos)
            assert m_val, f"Invalid literal value for {key!r} at offset {pos} in {props_str!r}"
            value = json.loads(m_val.group(0))
            pos = m_val.end()
        props[key] = value
        while pos < length and props_str[pos].isspace():
            pos += 1
        if pos < length:
            assert props_str[pos] == ",", f"Expected ',' after {key!r} at offset {pos} in {props_str!r}"
            pos += 1
            while pos < length and props_str[pos].isspace():
                pos += 1
            assert pos < length, f"Trailing comma after {key!r} in {props_str!r}"

    return props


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

    for raw_line in export_script.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("CREATE (:"):
            m = node_re.match(line)
            assert m, f"Could not parse exported node line: {line[:160]}"
            labels = tuple(m.group(1).split(":"))
            parsed_props = _parse_cypher_prop_map(m.group(2))
            key = str(parsed_props["key"])
            key_to_labels[key] = labels
            key_to_props[key] = parsed_props
            label_combos.add(labels)
            for lbl in labels:
                props_by_label[lbl].update(parsed_props.keys())
        elif line.startswith("MATCH (a {key: "):
            m = rel_re.match(line)
            assert m, f"Could not parse exported rel line: {line[:180]}"
            fk = str(json.loads(m.group(1)))
            tk = str(json.loads(m.group(2)))
            rtype = m.group(3)
            rprops = m.group(4) or ""
            edges.append((key_to_labels[fk], rtype, key_to_labels[tk], fk, tk))
            if rprops:
                rel_props[rtype].update(_parse_cypher_prop_map(rprops).keys())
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


def _split_top_level_commas(text: str) -> list[str]:
    """Split text on commas outside balanced parentheses."""
    parts: list[str] = []
    depth = 0
    start = 0
    for idx, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            assert depth >= 0, f"Unbalanced ')' in {text!r}"
        elif ch == "," and depth == 0:
            parts.append(text[start:idx].strip())
            start = idx + 1
    assert depth == 0, f"Unbalanced '(' in {text!r}"
    parts.append(text[start:].strip())
    return parts


def _parse_endpoint_labels(pattern: str, *, allow_unlabeled: bool) -> set[str] | None:
    """Parse strict Cypher ':Label' or ':LabelA|LabelB' endpoint tokens, rejecting prose or compound labels."""
    import re

    tok = pattern.strip()
    if re.fullmatch(r"[a-z][a-z0-9_]*", tok):
        assert allow_unlabeled, f"Unlabeled endpoint {tok!r} is not allowed"
        return None
    m = re.fullmatch(r"(?:[a-z][a-z0-9_]*)?:([A-Z][A-Za-z0-9_]*(?:\|[A-Z][A-Za-z0-9_]*)*)", tok)
    assert m, f"Invalid relationship endpoint syntax: {pattern!r}"
    return set(m.group(1).split("|"))


def _parse_schema_prompt(schema_text: str) -> dict[str, object]:
    """Strictly parse node bullets, attached Sub-labels lines, and typed relationship lines from schema text."""
    import re

    header = "Node labels and key properties:"
    assert schema_text.count("Relationships:") == 1, "Schema must contain exactly one 'Relationships:' section"
    node_section, _, rel_section = schema_text.partition("Relationships:")
    assert header in node_section, f"Schema must contain {header!r}"
    _, _, node_body = node_section.partition(header)

    node_props: dict[str, set[str]] = {}
    sublabels: dict[str, set[str]] = {}
    sublabel_notes: dict[str, str] = {}
    current_parent: str | None = None

    bullet_re = re.compile(r"^- ([A-Z][A-Za-z0-9_]*):\s*(.+)$")
    sublabel_re = re.compile(r"^\s+Sub-labels:\s*(.+)$")
    prop_item_re = re.compile(r"^([a-z_][a-z0-9_]*)(?:\s+\([^()]*\))?$")
    sub_item_re = re.compile(r"^([A-Z][A-Za-z0-9_]*)(?:\s+\([^()]*\))?$")

    for raw_line in node_body.splitlines():
        if not raw_line.strip():
            continue
        m_bullet = bullet_re.match(raw_line)
        if m_bullet:
            label, rhs = m_bullet.group(1), m_bullet.group(2).strip()
            assert label not in node_props, f"Duplicate node bullet for {label!r}"
            parsed_props: set[str] = set()
            for item in _split_top_level_commas(rhs):
                m_prop = prop_item_re.match(item)
                assert m_prop, f"Invalid property entry {item!r} on node {label!r}"
                prop_name = m_prop.group(1)
                assert prop_name not in parsed_props, f"Duplicate property {prop_name!r} on node {label!r}"
                parsed_props.add(prop_name)
            node_props[label] = parsed_props
            current_parent = label
            continue
        m_sub = sublabel_re.match(raw_line)
        if m_sub:
            assert current_parent is not None, f"Orphan Sub-labels line: {raw_line!r}"
            assert current_parent not in sublabels, f"Duplicate Sub-labels line under {current_parent!r}"
            list_part, sep, note_part = m_sub.group(1).partition(";")
            parsed_subs: set[str] = set()
            for item in _split_top_level_commas(list_part.strip()):
                m_sub_item = sub_item_re.match(item)
                assert m_sub_item, f"Invalid sub-label entry {item!r} under {current_parent!r}"
                sub_name = m_sub_item.group(1)
                assert sub_name not in parsed_subs, f"Duplicate sub-label {sub_name!r} under {current_parent!r}"
                parsed_subs.add(sub_name)
            sublabels[current_parent] = parsed_subs
            if sep:
                sublabel_notes[current_parent] = note_part.strip()
            continue
        raise AssertionError(f"Unrecognized line in Node labels section: {raw_line!r}")

    rel_line_re = re.compile(
        r"^- \(([^()]+)\)-\[:([A-Z0-9_]+)\]->\(([^()]+)\)(?:\s+\(([^)]*)\))?\s*$"
    )
    rel_specs: dict[str, dict[str, object]] = {}
    for raw_line in rel_section.splitlines():
        if not raw_line.strip():
            continue
        m_rel = rel_line_re.match(raw_line)
        assert m_rel, f"Unrecognized relationship line: {raw_line!r}"
        src_raw, rtype, dst_raw, note_raw = m_rel.groups()
        assert rtype not in rel_specs, f"Duplicate relationship line for {rtype!r}"
        allow_unlabeled = rtype == "CONNECTED_TO"
        src_labels = _parse_endpoint_labels(src_raw, allow_unlabeled=allow_unlabeled)
        dst_labels = _parse_endpoint_labels(dst_raw, allow_unlabeled=allow_unlabeled)
        if not allow_unlabeled:
            assert src_labels is not None and dst_labels is not None
        documented_props: set[str] = set()
        if note_raw:
            saw_props_clause = False
            for raw_clause in note_raw.split(";"):
                clause = raw_clause.strip()
                m_props = re.match(r"^(props|properties)(\s*:)(.*)$", clause, re.IGNORECASE)
                if not m_props:
                    continue
                keyword, colon, props_part = m_props.groups()
                assert not saw_props_clause, f"Duplicate relationship props clause on {rtype!r}: {note_raw!r}"
                assert keyword == "props" and colon == ":", (
                    f"Non-canonical relationship props clause on {rtype!r}: {clause!r}"
                )
                saw_props_clause = True
                for item in _split_top_level_commas(props_part.strip()):
                    assert re.fullmatch(r"[a-z_][a-z0-9_]*", item), (
                        f"Invalid relationship property {item!r} on {rtype!r}"
                    )
                    assert item not in documented_props, f"Duplicate relationship property {item!r} on {rtype!r}"
                    documented_props.add(item)
        rel_specs[rtype] = {
            "src_labels": src_labels,
            "dst_labels": dst_labels,
            "props": documented_props,
            "line": raw_line,
        }

    return {
        "node_props": node_props,
        "sublabels": sublabels,
        "sublabel_notes": sublabel_notes,
        "rel_specs": rel_specs,
    }


def _assert_schema_parity(schema_text: str, graph: dict[str, object]) -> None:
    """Assert bidirectional parity between a schema prompt and a parsed exported Relate graph."""
    props_by_label: dict[str, set[str]] = graph["props_by_label"]  # type: ignore[assignment]
    label_combos: set[tuple[str, ...]] = graph["label_combos"]  # type: ignore[assignment]
    edges: list[tuple[tuple[str, ...], str, tuple[str, ...], str, str]] = graph["edges"]  # type: ignore[assignment]
    key_to_labels: dict[str, tuple[str, ...]] = graph["key_to_labels"]  # type: ignore[assignment]
    key_to_props: dict[str, dict[str, object]] = graph["key_to_props"]  # type: ignore[assignment]
    live_rel_props: dict[str, set[str]] = graph["rel_props"]  # type: ignore[assignment]

    parsed = _parse_schema_prompt(schema_text)
    node_props: dict[str, set[str]] = parsed["node_props"]  # type: ignore[assignment]
    doc_sublabels: dict[str, set[str]] = parsed["sublabels"]  # type: ignore[assignment]
    sublabel_notes: dict[str, str] = parsed["sublabel_notes"]  # type: ignore[assignment]
    rel_specs: dict[str, dict[str, object]] = parsed["rel_specs"]  # type: ignore[assignment]

    omitted_labels = {"PipeTee", "PlotPlanMeta", "Asset"}
    for omitted in ("PipeTee", "PlotPlanMeta"):
        assert omitted in props_by_label, f"Expected {omitted} in live export for test validity"
        assert omitted not in schema_text, f"Low-value label {omitted} must stay omitted"

    # 1. Bidirectional top-level node labels (no missing exported labels, no phantom schema labels)
    live_top_level = {combo[0] for combo in label_combos}
    expected_top_level = live_top_level - omitted_labels
    documented_top_level = set(node_props)
    assert documented_top_level == expected_top_level, (
        f"Top-level label mismatch: missing={sorted(expected_top_level - documented_top_level)}, "
        f"phantom={sorted(documented_top_level - expected_top_level)}"
    )

    # 2. Bidirectional documented properties (no phantom props on any label; exact set on the 4 new labels)
    full_prop_labels = {"Activity", "LogisticsObject", "Permit", "PlotPosition"}
    for label, doc_props in sorted(node_props.items()):
        live_props = props_by_label[label] - {"key"}
        phantom_props = sorted(doc_props - live_props)
        assert not phantom_props, f"Schema label {label} documents phantom properties: {phantom_props}"
        if label in full_prop_labels:
            missing_props = sorted(live_props - doc_props)
            assert not missing_props, f"Schema label {label} is missing exported properties: {missing_props}"

    # 3. Bidirectional sub-labels bound strictly to their immediate parent label
    live_sublabels: dict[str, set[str]] = {}
    for combo in label_combos:
        parent = combo[0]
        subs = {lbl for lbl in combo[1:] if lbl not in {parent, "Asset"}}
        if subs:
            live_sublabels.setdefault(parent, set()).update(subs)

    assert set(doc_sublabels) == set(live_sublabels), (
        f"Sub-label parent mismatch: missing={sorted(set(live_sublabels) - set(doc_sublabels))}, "
        f"phantom={sorted(set(doc_sublabels) - set(live_sublabels))}"
    )
    for parent in sorted(live_sublabels):
        missing_subs = sorted(live_sublabels[parent] - doc_sublabels[parent])
        phantom_subs = sorted(doc_sublabels[parent] - live_sublabels[parent])
        assert not missing_subs and not phantom_subs, (
            f"Sub-label mismatch under {parent}: missing={missing_subs}, phantom={phantom_subs}"
        )

    # Verify every control valve carries exactly {"Valve", "Asset"} and Valve Sub-labels line notes no sub-label
    control_valves = [
        k for k, lbls in key_to_labels.items() if "Valve" in lbls and key_to_props[k].get("role") == "control"
    ]
    assert len(control_valves) == 8, f"Expected 8 control valves, got {len(control_valves)}"
    for cv_key in control_valves:
        assert set(key_to_labels[cv_key]) == {"Valve", "Asset"}, (
            f"Control valve {cv_key} must carry exact labels {{'Valve', 'Asset'}}, got {key_to_labels[cv_key]}"
        )
    valve_note = sublabel_notes.get("Valve", "")
    assert "role='control'" in valve_note and "no sub-label" in valve_note, (
        f"Valve Sub-labels line must explicitly note control valves (role='control') carry no sub-label, got {valve_note!r}"
    )

    # 4. Bidirectional relationship types, strict endpoints, and relationship properties
    edges_by_type: dict[str, list[tuple[tuple[str, ...], tuple[str, ...]]]] = {}
    for fl, rt, tl, _, _ in edges:
        edges_by_type.setdefault(rt, []).append((fl, tl))

    exported_rel_types = set(edges_by_type)
    documented_rel_types = set(rel_specs)
    assert documented_rel_types == exported_rel_types, (
        f"Relationship type mismatch: missing={sorted(exported_rel_types - documented_rel_types)}, "
        f"phantom={sorted(documented_rel_types - exported_rel_types)}"
    )

    for rtype, spec in sorted(rel_specs.items()):
        rel_edges = edges_by_type[rtype]
        src_labels: set[str] | None = spec["src_labels"]  # type: ignore[assignment]
        dst_labels: set[str] | None = spec["dst_labels"]  # type: ignore[assignment]
        if src_labels is not None:
            for fl, _tl in rel_edges:
                assert set(fl) & src_labels, f"{rtype} schema src {sorted(src_labels)} does not cover live {fl}"
            live_src_union = {lbl for fl, _ in rel_edges for lbl in fl}
            phantom_src = sorted(src_labels - live_src_union)
            assert not phantom_src, f"{rtype} documents phantom src labels: {phantom_src}"
        if dst_labels is not None:
            for _fl, tl in rel_edges:
                assert set(tl) & dst_labels, f"{rtype} schema dst {sorted(dst_labels)} does not cover live {tl}"
            live_dst_union = {lbl for _, tl in rel_edges for lbl in tl}
            phantom_dst = sorted(dst_labels - live_dst_union)
            assert not phantom_dst, f"{rtype} documents phantom dst labels: {phantom_dst}"

        expected_rprops = live_rel_props.get(rtype, set())
        documented_rprops: set[str] = spec["props"]  # type: ignore[assignment]
        assert documented_rprops == expected_rprops, (
            f"Relationship property mismatch on {rtype}: missing={sorted(expected_rprops - documented_rprops)}, "
            f"phantom={sorted(documented_rprops - expected_rprops)}"
        )

    # 5. Derive RESOLVES_TO source and target sets strictly from live edges (catches missing Valve for control valves)
    live_resolves_src = {fl[0] for fl, _ in edges_by_type["RESOLVES_TO"]}
    live_resolves_dst = {tl[0] for _fl, tl in edges_by_type["RESOLVES_TO"]}
    assert rel_specs["RESOLVES_TO"]["src_labels"] == live_resolves_src, (
        f"RESOLVES_TO src mismatch: expected {sorted(live_resolves_src)}, got {rel_specs['RESOLVES_TO']['src_labels']}"
    )
    assert rel_specs["RESOLVES_TO"]["dst_labels"] == live_resolves_dst, (
        f"RESOLVES_TO dst mismatch: expected {sorted(live_resolves_dst)}, got {rel_specs['RESOLVES_TO']['dst_labels']}"
    )
    assert "Valve" in live_resolves_dst and any(
        set(tl) == {"Valve", "Asset"} for _fl, tl in edges_by_type["RESOLVES_TO"]
    ), "Expected live RESOLVES_TO edge targeting bare Valve:Asset control valve"


def _build_post_freeze_graph(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """Export EX-DEMO after approving one post-freeze add change request so LateScopeAdd is live."""
    iw, twin, _ = _make_stack(tmp_path, monkeypatch)
    tok = iw.post(
        "/api/v1/auth/login",
        json={"email": "ta.manager@demo.local", "password": "demo-pass-2028"},
    ).json()["access_token"]
    ta_hdr = {"Authorization": f"Bearer {tok}"}

    r_frz = iw.post(
        "/api/v1/freezes",
        json={"exercise_id": "EX-DEMO", "event_id": "TAR-5A-2028"},
        headers=ta_hdr,
    )
    assert r_frz.status_code == 201, r_frz.text

    r_cr = iw.post(
        "/api/v1/change-requests",
        json={
            "exercise_id": "EX-DEMO",
            "request_id": None,
            "change_type": "add",
            "schedule_impact_days": 0,
            "mandatory": True,
            "hours_delta": 24,
            "cost_delta_usd": 6000,
            "title": "Post-freeze weld repair on E-5101A",
            "equipment_text": "E-5101A",
            "area": "510-A",
            "reason": "Post-freeze inspection discovery",
        },
        headers=ta_hdr,
    )
    assert r_cr.status_code == 201, r_cr.text
    cr_id = r_cr.json()["id"]
    r_app = iw.post(
        f"/api/v1/change-requests/{cr_id}/decide?exercise_id=EX-DEMO",
        json={"decision": "approved", "reason": "Approved for parity test"},
        headers=ta_hdr,
    )
    assert r_app.status_code == 200, r_app.text
    assert twin.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=true").status_code == 200

    export_script = twin.get("/api/v1/graph/export.cypher?exercise_id=EX-DEMO").text
    return _parse_exported_cypher_graph(export_script)


def test_unit5a_relate_schema_parity_with_exported_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UNIT5A_RELATE_SCHEMA stays in bidirectional parity with live exported Unit 5A graph including LateScopeAdd."""
    graph = _build_post_freeze_graph(tmp_path, monkeypatch)
    label_combos: set[tuple[str, ...]] = graph["label_combos"]  # type: ignore[assignment]
    assert ("ScopeItem", "LateScopeAdd") in label_combos
    _assert_schema_parity(UNIT5A_RELATE_SCHEMA, graph)


def test_schema_parity_validator_rejects_drift_and_bypasses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Adversarial self-tests proving _assert_schema_parity and the Cypher tokenizer reject drift and bypasses."""
    import copy

    graph = _build_post_freeze_graph(tmp_path, monkeypatch)

    # 1. Missing exported top-level label
    missing_label = UNIT5A_RELATE_SCHEMA.replace("- Permit: permit_id, permit_type, area, start_shift, end_shift, status\n", "")
    with pytest.raises(AssertionError, match="Top-level label mismatch: missing=\\['Permit'\\]"):
        _assert_schema_parity(missing_label, graph)

    # 2. Live-exported new label absent from schema
    extra_live = copy.deepcopy(graph)
    extra_live["label_combos"] = set(graph["label_combos"]) | {("WorkPackage",)}  # type: ignore[arg-type]
    extra_live["props_by_label"] = {**graph["props_by_label"], "WorkPackage": {"key", "id"}}  # type: ignore[dict-item]
    with pytest.raises(AssertionError, match="missing=\\['WorkPackage'\\]"):
        _assert_schema_parity(UNIT5A_RELATE_SCHEMA, extra_live)

    # 3. Phantom schema label
    phantom_label = UNIT5A_RELATE_SCHEMA.replace(
        "- Area: code, name\n", "- Area: code, name\n- WorkPackage: id\n"
    )
    with pytest.raises(AssertionError, match="phantom=\\['WorkPackage'\\]"):
        _assert_schema_parity(phantom_label, graph)

    # 4. Phantom property on an existing (non-4.2) label and on a 4.2 label
    phantom_prop_old = UNIT5A_RELATE_SCHEMA.replace("- Area: code, name", "- Area: code, name, fake_prop")
    with pytest.raises(AssertionError, match="Area documents phantom properties: \\['fake_prop'\\]"):
        _assert_schema_parity(phantom_prop_old, graph)

    phantom_prop_new = UNIT5A_RELATE_SCHEMA.replace(
        "- Permit: permit_id, permit_type, area, start_shift, end_shift, status",
        "- Permit: permit_id, permit_type, area, start_shift, end_shift, status, issuer_role",
    )
    with pytest.raises(AssertionError, match="Permit documents phantom properties: \\['issuer_role'\\]"):
        _assert_schema_parity(phantom_prop_new, graph)

    # 5. Phantom relationship type and missing relationship type
    phantom_rel = UNIT5A_RELATE_SCHEMA + "- (a:Area)-[:FAKE_REL]->(b:Area)\n"
    with pytest.raises(AssertionError, match="phantom=\\['FAKE_REL'\\]"):
        _assert_schema_parity(phantom_rel, graph)

    missing_rel = UNIT5A_RELATE_SCHEMA.replace("- (lo:LogisticsObject)-[:OCCUPIES_ZONE]->(a:Area)\n", "")
    with pytest.raises(AssertionError, match="missing=\\['OCCUPIES_ZONE'\\]"):
        _assert_schema_parity(missing_rel, graph)

    # 6. Sub-label placed under wrong parent
    wrong_parent = UNIT5A_RELATE_SCHEMA.replace(
        "Sub-labels: AirCooler, Column, Exchanger, Filter, FiredHeater, Reactor, RotatingEquipment, PumpingOrCompression, Vessel",
        "Sub-labels: AirCooler, BlockValve, Column, Exchanger, Filter, FiredHeater, Reactor, RotatingEquipment, PumpingOrCompression, Vessel",
    ).replace(
        "Sub-labels: BlockValve (role='block'), ReliefValve (role='relief')",
        "Sub-labels: ReliefValve (role='relief')",
    )
    with pytest.raises(AssertionError, match="Sub-label mismatch under Equipment"):
        _assert_schema_parity(wrong_parent, graph)

    # 7. Loose bullet without ':' and orphan/duplicate Sub-labels line
    no_colon_bullet = UNIT5A_RELATE_SCHEMA.replace("- Valve: tag,", "- Valve / ReliefValve: tag,")
    with pytest.raises(AssertionError, match="Unrecognized line in Node labels section"):
        _assert_schema_parity(no_colon_bullet, graph)

    dup_sublabels = UNIT5A_RELATE_SCHEMA.replace(
        "  Sub-labels: BlockValve (role='block'), ReliefValve (role='relief'); control valves (role='control') carry Valve only (no sub-label)\n",
        "  Sub-labels: BlockValve (role='block'), ReliefValve (role='relief'); control valves (role='control') carry Valve only (no sub-label)\n  Sub-labels: BlockValve\n",
    )
    with pytest.raises(AssertionError, match="Duplicate Sub-labels line"):
        _assert_schema_parity(dup_sublabels, graph)

    # 8. Control valve missing no-sub-label note, orphan Sub-labels line, and control valve with extra label in live export
    missing_cv_note = UNIT5A_RELATE_SCHEMA.replace(
        "; control valves (role='control') carry Valve only (no sub-label)",
        "",
    )
    with pytest.raises(AssertionError, match="explicitly note control valves"):
        _assert_schema_parity(missing_cv_note, graph)

    orphan_sublabels = UNIT5A_RELATE_SCHEMA.replace(
        "Node labels and key properties:\n",
        "Node labels and key properties:\n  Sub-labels: OrphanLabel\n",
    )
    with pytest.raises(AssertionError, match="Orphan Sub-labels line"):
        _assert_schema_parity(orphan_sublabels, graph)

    extra_cv_graph = copy.deepcopy(graph)
    cv_key = next(
        k for k, lbls in extra_cv_graph["key_to_labels"].items()  # type: ignore[union-attr]
        if "Valve" in lbls and extra_cv_graph["key_to_props"][k].get("role") == "control"  # type: ignore[index]
    )
    extra_cv_graph["key_to_labels"][cv_key] = ("Valve", "Asset", "ControlValve")  # type: ignore[index]
    with pytest.raises(AssertionError, match="must carry exact labels"):
        _assert_schema_parity(UNIT5A_RELATE_SCHEMA, extra_cv_graph)

    # 9. RESOLVES_TO missing Valve via BlockValve|ReliefValve and via compound :Valve:BlockValve
    resolves_no_valve = UNIT5A_RELATE_SCHEMA.replace(
        "(t:Equipment|Valve|Instrument|PipingSegment)",
        "(t:Equipment|BlockValve|ReliefValve|Instrument|PipingSegment)",
    )
    with pytest.raises(AssertionError, match="RESOLVES_TO schema dst"):
        _assert_schema_parity(resolves_no_valve, graph)

    resolves_compound = UNIT5A_RELATE_SCHEMA.replace(
        "(t:Equipment|Valve|Instrument|PipingSegment)",
        "(t:Equipment|Valve:BlockValve|Instrument|PipingSegment)",
    )
    with pytest.raises(AssertionError, match="Invalid relationship endpoint syntax"):
        _assert_schema_parity(resolves_compound, graph)

    # 10. RESOLVES_TO phantom target (|Permit)
    resolves_phantom = UNIT5A_RELATE_SCHEMA.replace(
        "(t:Equipment|Valve|Instrument|PipingSegment)",
        "(t:Equipment|Valve|Instrument|PipingSegment|Permit)",
    )
    with pytest.raises(AssertionError, match="RESOLVES_TO documents phantom dst labels: \\['Permit'\\]"):
        _assert_schema_parity(resolves_phantom, graph)

    # 11. Colonless (uppercase and lowercase) and narrowed relationship endpoints
    colonless_rel = UNIT5A_RELATE_SCHEMA.replace(
        "(act:Activity)-[:SCHEDULED_FOR]->(e:Equipment)",
        "(Activity)-[:SCHEDULED_FOR]->(Equipment)",
    )
    with pytest.raises(AssertionError, match="Invalid relationship endpoint syntax: 'Activity'"):
        _assert_schema_parity(colonless_rel, graph)

    unlabeled_var_rel = UNIT5A_RELATE_SCHEMA.replace(
        "(act:Activity)-[:SCHEDULED_FOR]->(e:Equipment)",
        "(act)-[:SCHEDULED_FOR]->(e)",
    )
    with pytest.raises(AssertionError, match="Unlabeled endpoint 'act' is not allowed"):
        _assert_schema_parity(unlabeled_var_rel, graph)

    narrowed_rel = UNIT5A_RELATE_SCHEMA.replace(
        "(e:Equipment)-[:POSITIONED_AT]->(pp:PlotPosition)",
        "(e:RotatingEquipment)-[:POSITIONED_AT]->(pp:PlotPosition)",
    )
    with pytest.raises(AssertionError, match="POSITIONED_AT schema src"):
        _assert_schema_parity(narrowed_rel, graph)

    # 12. Missing and phantom relationship properties (including semicolon-smuggled and variant clauses)
    missing_rel_prop = UNIT5A_RELATE_SCHEMA.replace(" (props: direction, via_opc)", "")
    with pytest.raises(AssertionError, match="Relationship property mismatch on CONNECTS_TO_SHEET"):
        _assert_schema_parity(missing_rel_prop, graph)

    phantom_rel_prop = UNIT5A_RELATE_SCHEMA.replace(
        "(act:Activity)-[:SCHEDULED_FOR]->(e:Equipment)",
        "(act:Activity)-[:SCHEDULED_FOR]->(e:Equipment) (props: bogus_prop)",
    )
    with pytest.raises(AssertionError, match="Relationship property mismatch on SCHEDULED_FOR"):
        _assert_schema_parity(phantom_rel_prop, graph)

    smuggled_rel_prop = UNIT5A_RELATE_SCHEMA.replace(
        "(e:Equipment)-[:SUCTION_VALVE]->(v:BlockValve) (on PumpingOrCompression)",
        "(e:Equipment)-[:SUCTION_VALVE]->(v:BlockValve) (on PumpingOrCompression; props: bogus_prop)",
    )
    with pytest.raises(AssertionError, match="Relationship property mismatch on SUCTION_VALVE"):
        _assert_schema_parity(smuggled_rel_prop, graph)

    second_props_clause = UNIT5A_RELATE_SCHEMA.replace(
        "(props: direction, via_opc)",
        "(props: direction, via_opc; props: bogus_prop)",
    )
    with pytest.raises(AssertionError, match="Duplicate relationship props clause on 'CONNECTS_TO_SHEET'"):
        _assert_schema_parity(second_props_clause, graph)

    for variant in ("Props: bogus_prop", "props : bogus_prop", "properties: bogus_prop"):
        variant_schema = UNIT5A_RELATE_SCHEMA.replace(
            "(act:Activity)-[:SCHEDULED_FOR]->(e:Equipment)",
            f"(act:Activity)-[:SCHEDULED_FOR]->(e:Equipment) ({variant})",
        )
        with pytest.raises(AssertionError, match="Non-canonical relationship props clause on 'SCHEDULED_FOR'"):
            _assert_schema_parity(variant_schema, graph)

    # 13. String-literal property decoy must not pollute props_by_label
    decoy_script = 'CREATE (:Equipment {key: "eq:D-1", name: "Inspect flange, step: 1", flag: true});\n'
    decoy_graph = _parse_exported_cypher_graph(decoy_script)
    assert decoy_graph["props_by_label"] == {"Equipment": {"key", "name", "flag"}}  # type: ignore[comparison-overlap]
    assert decoy_graph["key_to_props"]["eq:D-1"]["name"] == "Inspect flange, step: 1"  # type: ignore[index]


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

    _iw, twin, _ = _make_stack(tmp_path, monkeypatch)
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
    _iw, twin, auth_hdr = _make_stack(tmp_path, monkeypatch)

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
