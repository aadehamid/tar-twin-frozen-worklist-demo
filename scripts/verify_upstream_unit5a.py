#!/usr/bin/env python3
"""Fail-closed verifier for the vendored read-only PPC `data/upstream/unit5a-v1/` snapshot (D21 / ADR-0081).

Checks:
  1. `bundle_manifest.json` SHA-256 and byte-size parity for all 30 vendored files (and zero unlisted files).
  2. Zero duplicated upstream assets left in `data/scenario/`.
  3. Cross-layer referential integrity across `plant/`, `ot/`, `context/`, and `data/scenario/`
     (`isolation-envelopes.json`, `plot-plan.json`, `answer-key.json`).
  4. D18 interactive SVG parity (`data/scenario/dexpi/510-PID-001.svg..005.svg`: 32/32 equipment
     and 112/112 boundary-valve `<g id="...">` tags).
  5. Strict offline safety (zero external `<script>`/`<link>`/`<img>` URLs in `art-u5a-02-plotly.html`).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

EXPECTED_SHEETS = tuple(f"510-PID-00{i}" for i in range(1, 6))
EXPECTED_BUNDLE_FILE_COUNT = 30


def verify_upstream_unit5a(repo_root: Path) -> list[str]:
    errors: list[str] = []
    repo = repo_root.resolve()
    bundle_dir = repo / "data" / "upstream" / "unit5a-v1"
    scen_dir = repo / "data" / "scenario"
    manifest_path = bundle_dir / "bundle_manifest.json"

    if not manifest_path.is_file():
        return [f"missing vendored manifest: {manifest_path}"]

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("provenance") != "SYNTHETIC":
        errors.append(f"bundle_manifest provenance={manifest.get('provenance')!r}, expected 'SYNTHETIC'")
    if manifest.get("timestamp_basis") != "logical":
        errors.append(f"bundle_manifest timestamp_basis={manifest.get('timestamp_basis')!r}, expected 'logical'")
    ppc_commit = str(manifest.get("ppc_source_commit") or "")
    if not re.fullmatch(r"[0-9a-f]{40}", ppc_commit):
        errors.append(f"bundle_manifest ppc_source_commit must be a 40-char git SHA, got {ppc_commit!r}")
    leak_scan = manifest.get("zero_leak_scan") or {}
    if leak_scan.get("leaks") != 0 or leak_scan.get("scanned_files") != EXPECTED_BUNDLE_FILE_COUNT:
        errors.append(f"bundle_manifest invalid zero_leak_scan: {leak_scan}")

    files_map = dict(manifest.get("files") or {})
    if len(files_map) != EXPECTED_BUNDLE_FILE_COUNT:
        errors.append(f"bundle_manifest lists {len(files_map)} files, expected {EXPECTED_BUNDLE_FILE_COUNT}")

    # 1. Exact SHA-256 and byte-size parity + zero unlisted files inside data/upstream/unit5a-v1/
    actual_relpaths = {
        str(p.relative_to(bundle_dir).as_posix())
        for p in bundle_dir.rglob("*")
        if p.is_file() and p.name != "bundle_manifest.json"
    }
    expected_relpaths = set(files_map.keys())
    extra_files = sorted(actual_relpaths - expected_relpaths)
    missing_files = sorted(expected_relpaths - actual_relpaths)
    if extra_files:
        errors.append(f"unlisted files in data/upstream/unit5a-v1/: {extra_files}")
    if missing_files:
        errors.append(f"missing files listed in bundle_manifest.json: {missing_files}")

    for rel, meta in sorted(files_map.items()):
        fpath = bundle_dir / rel
        if not fpath.is_file():
            continue
        raw = fpath.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        expected_bytes = meta.get("bytes") if "bytes" in meta else meta.get("byte_size", -1)
        if len(raw) != int(expected_bytes) or sha != str(meta.get("sha256", "")):
            errors.append(
                f"digest mismatch on {rel}: disk=({len(raw)} bytes, {sha}) vs manifest=({expected_bytes}, {meta.get('sha256')})"
            )

    # 2. Zero duplicated upstream assets in data/scenario/
    forbidden_duplicates = [
        scen_dir / "equipment-master.json",
        scen_dir / "process-basis.json",
        *[scen_dir / "dexpi" / f"{sh}.xml" for sh in EXPECTED_SHEETS],
    ]
    docs_dir = scen_dir / "documents"
    if docs_dir.is_dir():
        for p in sorted(docs_dir.iterdir()):
            if p.is_file() and p.name != "index.json":
                forbidden_duplicates.append(p)
    for dup in forbidden_duplicates:
        if dup.exists():
            errors.append(f"duplicate upstream asset must not exist in data/scenario/: {dup.relative_to(repo)}")

    # 3. Cross-layer tag referential integrity across plant/, ot/, context/, and data/scenario/
    master_path = bundle_dir / "plant" / "equipment-master.json"
    if master_path.is_file():
        master = json.loads(master_path.read_text(encoding="utf-8"))
        eq_tags = {e["tag"] for e in master.get("major_equipment", [])}
        psv_tags = {p["tag"] for p in master.get("psvs", [])}
        valve_tags = {v["tag"] for v in master.get("valves", [])}
        inst_tags = {i["tag"] for i in master.get("instruments", [])}
        pipe_lines = {s["line_number"] for s in master.get("piping_segments", [])}
        all_active = eq_tags | psv_tags | valve_tags | inst_tags | pipe_lines

        if len(eq_tags) != 32:
            errors.append(f"expected 32 major_equipment, got {len(eq_tags)}")
        if len(psv_tags) != 30:
            errors.append(f"expected 30 psvs, got {len(psv_tags)}")
        if len(valve_tags) != 120:
            errors.append(f"expected 120 valves, got {len(valve_tags)}")
        if len(inst_tags) != 143:
            errors.append(f"expected 143 instruments, got {len(inst_tags)}")
        for req_ot_inst in ("FI-5101", "AI-5102", "AIC-5102"):
            if req_ot_inst not in inst_tags:
                errors.append(f"required OT-backed instrument missing from plant/equipment-master.json: {req_ot_inst}")

        # Verify every ot/unit5a-ice-mapping.yaml drawing_tag resolves to plant/equipment-master.json
        ot_yaml_path = bundle_dir / "ot" / "unit5a-ice-mapping.yaml"
        if ot_yaml_path.is_file():
            ot_text = ot_yaml_path.read_text(encoding="utf-8")
            ot_drawing_tags = set(re.findall(r"^\s+drawing_tag:\s*([A-Za-z0-9_-]+)\s*$", ot_text, re.MULTILINE))
            missing_ot = sorted(ot_drawing_tags - inst_tags)
            unmapped_inst = sorted(inst_tags - ot_drawing_tags)
            if missing_ot:
                errors.append(f"ot/unit5a-ice-mapping.yaml references unknown instrument tags: {missing_ot}")
            if unmapped_inst:
                errors.append(f"plant/equipment-master.json instruments missing from ot/unit5a-ice-mapping.yaml: {unmapped_inst}")

        # Verify context/timeline-crosswalk.json tags resolve to plant/equipment-master.json
        cw_path = bundle_dir / "context" / "timeline-crosswalk.json"
        if cw_path.is_file():
            cw = json.loads(cw_path.read_text(encoding="utf-8"))
            docs = cw.get("documents", [])
            if len(docs) != 18:
                errors.append(f"context/timeline-crosswalk.json has {len(docs)} documents, expected 18")
            for doc in docs:
                pb = doc.get("pid_bindings") or {}
                for field, valid_set in (
                    ("equipment_tags", eq_tags),
                    ("instrument_tags", inst_tags),
                    ("psv_tags", psv_tags),
                    ("valve_tags", valve_tags),
                    ("piping_line_numbers", pipe_lines),
                ):
                    bad = sorted(set(pb.get(field) or []) - valid_set)
                    if bad:
                        errors.append(f"context doc {doc.get('artifact_id')} {field} unknown in plant/: {bad}")

        # Verify TAR scenario files resolve cleanly against vendored plant/equipment-master.json
        env_path = scen_dir / "isolation-envelopes.json"
        if env_path.is_file():
            env_doc = json.loads(env_path.read_text(encoding="utf-8"))
            env_bvs: set[str] = set()
            for env in env_doc.get("envelopes", []):
                bad_eq = sorted(set(env.get("equipment_tags", [])) - eq_tags)
                bad_bv = sorted(set(env.get("boundary_valves", [])) - valve_tags)
                if bad_eq:
                    errors.append(f"isolation envelope {env.get('id')} unknown equipment: {bad_eq}")
                if bad_bv:
                    errors.append(f"isolation envelope {env.get('id')} unknown boundary valves: {bad_bv}")
                env_bvs.update(env.get("boundary_valves", []))
        else:
            env_bvs = set()

        ak_path = scen_dir / "answer-key.json"
        if ak_path.is_file():
            ak = json.loads(ak_path.read_text(encoding="utf-8"))
            for row in ak.get("rows", []):
                tt = str(row.get("true_tag") or "").strip()
                if tt and tt != "none" and not row.get("is_negative_trap") and tt not in all_active:
                    # Only flag active Unit 5A tags (not retired/other-unit traps)
                    inact_tags = {x["tag"] for x in master.get("inactive_or_external_tags", [])}
                    if tt not in inact_tags:
                        errors.append(f"answer-key.json row {row.get('request_id')} references unknown tag {tt!r}")

        # 4. D18 interactive SVG parity in data/scenario/dexpi/
        svg_ids: set[str] = set()
        for sh in EXPECTED_SHEETS:
            svg_path = scen_dir / "dexpi" / f"{sh}.svg"
            if not svg_path.is_file():
                errors.append(f"missing interactive SVG: {svg_path.relative_to(repo)}")
                continue
            svg_txt = svg_path.read_text(encoding="utf-8")
            svg_ids.update(re.findall(r'<g[^>]*\bid="([^"]+)"', svg_txt))
        missing_eq_svg = sorted(t for t in eq_tags if t.replace("-", "_") not in svg_ids and t not in svg_ids)
        missing_bv_svg = sorted(t for t in env_bvs if t.replace("-", "_") not in svg_ids and t not in svg_ids)
        if missing_eq_svg:
            errors.append(f"D18 SVG parity: missing equipment <g id> tags: {missing_eq_svg}")
        if missing_bv_svg:
            errors.append(f"D18 SVG parity: missing boundary-valve <g id> tags: {missing_bv_svg}")
        if len(env_bvs) != 112:
            errors.append(f"D18 SVG parity: expected 112 boundary valves across envelopes, found {len(env_bvs)}")

    # 5. Offline purity for Plotly HTML snapshot
    plotly_path = bundle_dir / "context" / "documents" / "art-u5a-02-plotly.html"
    if plotly_path.is_file():
        html_txt = plotly_path.read_text(encoding="utf-8", errors="replace")
        ext_refs = re.findall(r'<(?:script|link|img)[^>]*(?:src|href)=["\']https?://[^"\']+["\']', html_txt, re.IGNORECASE)
        if ext_refs:
            errors.append(f"art-u5a-02-plotly.html contains external network asset tags: {ext_refs[:3]}")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify vendored PPC unit5a-v1/ snapshot in TAR.")
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    errors = verify_upstream_unit5a(args.repo)
    if errors:
        for err in errors:
            print(f"FAIL: {err}", file=sys.stderr)
        return 1
    print("verify_upstream_unit5a: 30/30 manifest SHA-256 digests, tag integrity, D18 SVG parity, and offline checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
