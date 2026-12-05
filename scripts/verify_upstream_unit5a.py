#!/usr/bin/env python3
"""Fail-closed verifier for the vendored read-only PPC `data/upstream/unit5a-v1/` snapshot (D21 / ADR-0081).

Checks:
  1. `bundle_manifest.json` SHA-256 and byte-size parity for all 30 vendored files (and zero unlisted files).
  2. Zero duplicated upstream assets left anywhere under `data/scenario/`.
  3. Cross-layer referential integrity across `plant/`, `ot/` (144 bindings, two-way `plc_tag` parity),
     `context/` (all 8 `pid_bindings` fields, `work_request_ids`, `change_request_ids`, `decision_ids`,
     6 monotonic timestamps, `evidence-items.json` `entity_refs`/`locator`/`claim_text`, and
     `artifact-manifest.json`), and `data/scenario/` (`isolation-envelopes.json`, `work-requests.json`,
     `late-scope.json`, `answer-key.json`).
  4. D18 interactive SVG parity (`data/scenario/dexpi/510-PID-001.svg..005.svg`: 32/32 equipment
     and 112/112 boundary-valve `<g id="...">` tags).
  5. Strict offline safety for `art-u5a-02-plotly.html` (pinned SHA-256 for the vendored inline
     Plotly.js v4.1.1 bundle, HTMLParser URL/attribute inspection including `srcdoc`/`ping`/`manifest`,
     CSS `@import`/`url(...)`, and strict script network/protocol-relative URL rejection).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path

EXPECTED_SHEETS = tuple(f"510-PID-00{i}" for i in range(1, 6))
EXPECTED_BUNDLE_FILE_COUNT = 30
EXPECTED_OT_BINDING_COUNT = 144
KNOWN_DECISION_IDS = frozenset(
    {"TAR-5A-2025-LOOKBACK", "DEC-PPC-M11", "TAR-5A-2028-FREEZE", "TAR-5A-2028-POST-FREEZE-CR"}
)
KNOWN_BOUNDARY_ENTITY_REFS = frozenset({"SITE-REF-A", "5A", "TAR-5A-2028", "TK-301", "TK-302"})

# Exact SHA-256 of the verified offline inline Plotly.js v4.1.1 script block in art-u5a-02-plotly.html
KNOWN_INLINE_PLOTLY_JS_SHA256 = "3b6e15d45dbb7fca5bd2094291e961ddc5472cd887009e6009a56dab668d721f"

URL_ATTRS = frozenset(
    {
        "src",
        "href",
        "srcset",
        "imagesrcset",
        "action",
        "data",
        "poster",
        "formaction",
        "xlink:href",
        "cite",
        "background",
        "ping",
        "manifest",
        "attributionsrc",
    }
)
EXTERNAL_URL_RE = re.compile(r"(?:https?:|wss?:)?//[^\s\"'<>()]+", re.IGNORECASE)
CSS_EXTERNAL_RE = re.compile(
    r"@import\s+(?:url\s*\()?\s*[\"']?(?:https?:)?//|url\s*\(\s*[\"']?(?:https?:)?//",
    re.IGNORECASE,
)
SCRIPT_NET_RE = re.compile(
    r"\b(?:fetch|XMLHttpRequest|WebSocket|EventSource|sendBeacon|importScripts|Worker|SharedWorker)\s*\("
    r"|\bimport\s*\("
    r"|\bimport\b[^;\n]*[\"']\s*(?:https?:|wss?:)?//"
    r"|\b(?:window|document)\.location\b|\blocation\.(?:href|assign|replace)\b"
    r"|(?:https?:|wss?:)//"
    r"|[\"']\s*//[^\s\"']+",
    re.IGNORECASE,
)


def _parse_iso_utc(raw: str) -> datetime:
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


class _OfflineHtmlScanner(HTMLParser):
    """Inspect all HTML attributes, <style> blocks, and <script> blocks for external network calls."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.findings: list[str] = []
        self._in_style = False
        self._in_script = False
        self._buf: list[str] = []
        self._plotly_bundle_count = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        for name, val in attrs:
            attr_l = name.lower()
            if attr_l == "srcdoc":
                self.findings.append(f"<{tag_l} srcdoc=... disallowed in offline snapshot>")
                continue
            if val is None:
                continue
            if attr_l in URL_ATTRS and EXTERNAL_URL_RE.search(val):
                self.findings.append(f"<{tag_l} {attr_l}={val[:80]!r}>")
            elif attr_l == "style" and CSS_EXTERNAL_RE.search(val):
                self.findings.append(f"<{tag_l} style={val[:80]!r}>")
            elif attr_l == "http-equiv" and val.lower() == "refresh":
                self.findings.append(f"<{tag_l} http-equiv='refresh'>")
        if tag_l == "style":
            self._in_style = True
            self._buf = []
        elif tag_l == "script":
            self._in_script = True
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self._in_style or self._in_script:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l == "style" and self._in_style:
            css = "".join(self._buf)
            m = CSS_EXTERNAL_RE.search(css)
            if m:
                self.findings.append(f"<style> external CSS: {m.group(0)[:80]!r}")
            self._in_style = False
            self._buf = []
        elif tag_l == "script" and self._in_script:
            js = "".join(self._buf)
            js_sha = hashlib.sha256(js.encode("utf-8")).hexdigest()
            # Exempt ONLY the exact pinned SHA-256 of the verified offline Plotly.js v4.1.1 bundle
            if js_sha == KNOWN_INLINE_PLOTLY_JS_SHA256 and self._plotly_bundle_count == 0:
                self._plotly_bundle_count += 1
            else:
                m = SCRIPT_NET_RE.search(js)
                if m:
                    self.findings.append(f"<script> network/URL reference: {m.group(0)[:80]!r}")
            self._in_script = False
            self._buf = []


def _parse_ot_mapping_metrics(ot_text: str) -> list[dict[str, str]]:
    """Stdlib parser for the regular metric records in `ot/unit5a-ice-mapping.yaml`."""
    metrics: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in ot_text.splitlines():
        m_start = re.match(r"^- friendly_name:\s*(\S+)\s*$", line)
        if m_start:
            if current is not None:
                metrics.append(current)
            current = {"friendly_name": m_start.group(1)}
            continue
        if current is None:
            continue
        for key in ("drawing_tag", "sparkplug_metric_path", "plc_tag"):
            m_val = re.match(rf"^\s+{key}:\s*(\S+)\s*$", line)
            if m_val:
                current[key] = m_val.group(1).strip("'\"")
    if current is not None:
        metrics.append(current)
    return metrics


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
    root_manifest_resolved = manifest_path.resolve()
    actual_relpaths = {
        str(p.relative_to(bundle_dir).as_posix())
        for p in bundle_dir.rglob("*")
        if p.is_file() and p.resolve() != root_manifest_resolved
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

    # 2. Zero duplicated upstream assets anywhere under data/scenario/
    forbidden_basenames = {
        "equipment-master.json",
        "process-basis.json",
        "battery-limit-stream-map.json",
        "unit5a-ice-mapping.yaml",
        "evidence-items.json",
        "artifact-manifest.json",
        "timeline-crosswalk.json",
        *{f"{sh}.xml" for sh in EXPECTED_SHEETS},
    }
    if scen_dir.is_dir():
        for p in sorted(scen_dir.rglob("*")):
            if not p.is_file():
                continue
            if p.name in forbidden_basenames:
                errors.append(f"duplicate upstream asset must not exist in data/scenario/: {p.relative_to(repo)}")
        docs_dir = scen_dir / "documents"
        if docs_dir.is_dir():
            index_resolved = (docs_dir / "index.json").resolve()
            for p in sorted(docs_dir.rglob("*")):
                if p.is_file() and p.resolve() != index_resolved:
                    errors.append(f"duplicate upstream asset must not exist in data/scenario/: {p.relative_to(repo)}")

    # 3. Cross-layer referential integrity across plant/, ot/, context/, and data/scenario/
    master_path = bundle_dir / "plant" / "equipment-master.json"
    if master_path.is_file():
        master = json.loads(master_path.read_text(encoding="utf-8"))
        eq_tags = {e["tag"] for e in master.get("major_equipment", [])}
        psv_tags = {p["tag"] for p in master.get("psvs", [])}
        valve_tags = {v["tag"] for v in master.get("valves", [])}
        inst_rows = list(master.get("instruments", []))
        inst_tags = {i["tag"] for i in inst_rows}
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
        if len(pipe_lines) != 70:
            errors.append(f"expected 70 piping_segments, got {len(pipe_lines)}")
        for req_ot_inst in ("FI-5101", "AI-5102", "AIC-5102"):
            if req_ot_inst not in inst_tags:
                errors.append(f"required OT-backed instrument missing from plant/equipment-master.json: {req_ot_inst}")

        # Load TAR scenario IDs for cross-checking crosswalk work_request_ids, change_request_ids, and envelopes
        env_path = scen_dir / "isolation-envelopes.json"
        env_ids: set[str] = set()
        env_bvs: set[str] = set()
        if env_path.is_file():
            env_doc = json.loads(env_path.read_text(encoding="utf-8"))
            for env in env_doc.get("envelopes", []):
                eid = str(env.get("id") or "")
                if eid:
                    env_ids.add(eid)
                bad_eq = sorted(set(env.get("equipment_tags", [])) - eq_tags)
                bad_bv = sorted(set(env.get("boundary_valves", [])) - valve_tags)
                if bad_eq:
                    errors.append(f"isolation envelope {eid} unknown equipment: {bad_eq}")
                if bad_bv:
                    errors.append(f"isolation envelope {eid} unknown boundary valves: {bad_bv}")
                env_bvs.update(env.get("boundary_valves", []))

        wr_ids: set[str] = set()
        wr_path = scen_dir / "work-requests.json"
        if wr_path.is_file():
            wr_doc = json.loads(wr_path.read_text(encoding="utf-8"))
            wr_rows = wr_doc.get("work_requests", wr_doc) if isinstance(wr_doc, dict) else wr_doc
            if isinstance(wr_rows, list):
                wr_ids = {str(r.get("id") or r.get("request_id") or "") for r in wr_rows if isinstance(r, dict)}
                wr_ids.discard("")

        cr_ids: set[str] = set()
        ls_path = scen_dir / "late-scope.json"
        if ls_path.is_file():
            ls_doc = json.loads(ls_path.read_text(encoding="utf-8"))
            for ch in ls_doc.get("scripted_changes", []):
                cid = str(ch.get("change_id") or "")
                if cid:
                    cr_ids.add(cid)

        # Verify ot/unit5a-ice-mapping.yaml count, UNS uniqueness, and two-way (drawing_tag, plc_tag) parity
        ot_yaml_path = bundle_dir / "ot" / "unit5a-ice-mapping.yaml"
        ot_plc_tags: set[str] = set()
        if ot_yaml_path.is_file():
            ot_metrics = _parse_ot_mapping_metrics(ot_yaml_path.read_text(encoding="utf-8"))
            if len(ot_metrics) != EXPECTED_OT_BINDING_COUNT:
                errors.append(
                    f"ot/unit5a-ice-mapping.yaml has {len(ot_metrics)} metrics, expected {EXPECTED_OT_BINDING_COUNT}"
                )
            uns_paths = [m.get("sparkplug_metric_path", "") for m in ot_metrics if m.get("sparkplug_metric_path")]
            if len(set(uns_paths)) != EXPECTED_OT_BINDING_COUNT:
                errors.append(
                    f"ot/unit5a-ice-mapping.yaml has {len(set(uns_paths))} unique sparkplug_metric_path values, expected {EXPECTED_OT_BINDING_COUNT}"
                )
            ot_pairs: set[tuple[str, str]] = set()
            ot_drawing_tags: set[str] = set()
            for m in ot_metrics:
                dtag = m.get("drawing_tag", "")
                ptag = m.get("plc_tag", "")
                if not dtag or not ptag:
                    errors.append(f"ot/unit5a-ice-mapping.yaml metric {m.get('friendly_name')} missing drawing_tag or plc_tag")
                    continue
                ot_drawing_tags.add(dtag)
                ot_plc_tags.add(ptag)
                ot_pairs.add((dtag, ptag))

            missing_ot = sorted(ot_drawing_tags - inst_tags)
            unmapped_inst = sorted(inst_tags - ot_drawing_tags)
            if missing_ot:
                errors.append(f"ot/unit5a-ice-mapping.yaml references unknown instrument tags: {missing_ot}")
            if unmapped_inst:
                errors.append(f"plant/equipment-master.json instruments missing from ot/unit5a-ice-mapping.yaml: {unmapped_inst}")

            expected_pairs: set[tuple[str, str]] = set()
            for inst in inst_rows:
                tag = inst["tag"]
                explicit_ot = inst.get("ot_tags") or []
                if explicit_ot:
                    for ot_tag in explicit_ot:
                        expected_pairs.add((tag, str(ot_tag)))
                else:
                    expected_pairs.add((tag, f"REFA.DHT.{tag.replace('-', '_')}.PV"))
            if ot_pairs != expected_pairs:
                only_ot = sorted(ot_pairs - expected_pairs)[:5]
                only_expected = sorted(expected_pairs - ot_pairs)[:5]
                errors.append(
                    f"ot/unit5a-ice-mapping.yaml plc_tag mismatch vs plant/equipment-master.json / ADR-0081 rule: only_ot={only_ot}, only_expected={only_expected}"
                )

        # Verify context/timeline-crosswalk.json (all 8 pid_bindings, WRs, CRs, decisions, and 6 timestamps)
        cw_path = bundle_dir / "context" / "timeline-crosswalk.json"
        cw_artifact_ids: set[str] = set()
        cw_filename_by_id: dict[str, str] = {}
        sheet_set = set(EXPECTED_SHEETS)
        if cw_path.is_file():
            cw = json.loads(cw_path.read_text(encoding="utf-8"))
            docs = cw.get("documents", [])
            if len(docs) != 18:
                errors.append(f"context/timeline-crosswalk.json has {len(docs)} documents, expected 18")
            for doc in docs:
                aid = str(doc.get("artifact_id") or "")
                fname = str(doc.get("filename") or "")
                if aid:
                    cw_artifact_ids.add(aid)
                    cw_filename_by_id[aid] = fname
                pb = doc.get("pid_bindings") or {}
                for field, valid_set in (
                    ("equipment_tags", eq_tags),
                    ("instrument_tags", inst_tags),
                    ("psv_tags", psv_tags),
                    ("valve_tags", valve_tags),
                    ("piping_line_numbers", pipe_lines),
                    ("isolation_envelopes", env_ids),
                    ("ot_tags", ot_plc_tags),
                    ("pid_sheets", sheet_set),
                ):
                    bad = sorted(set(pb.get(field) or []) - valid_set)
                    if bad:
                        errors.append(f"context doc {aid} {field} unknown: {bad}")
                if wr_ids:
                    bad_wrs = sorted(set(doc.get("work_request_ids") or []) - wr_ids)
                    if bad_wrs:
                        errors.append(f"context doc {aid} work_request_ids unknown in data/scenario/work-requests.json: {bad_wrs}")
                if cr_ids:
                    bad_crs = sorted(set(doc.get("change_request_ids") or []) - cr_ids)
                    if bad_crs:
                        errors.append(f"context doc {aid} change_request_ids unknown in data/scenario/late-scope.json: {bad_crs}")
                bad_decs = sorted(set(doc.get("decision_ids") or []) - KNOWN_DECISION_IDS)
                if bad_decs:
                    errors.append(f"context doc {aid} decision_ids unknown: {bad_decs}")
                ts = doc.get("timestamps") or {}
                req_ts = ("authored_at", "effective_from", "published_at", "recorded_at", "delivered_at", "ingested_at")
                if not all(isinstance(ts.get(k), str) and ts[k] for k in req_ts):
                    errors.append(f"context doc {aid} missing required timestamps: {req_ts}")
                else:
                    try:
                        t_auth = _parse_iso_utc(ts["authored_at"])
                        t_eff = _parse_iso_utc(ts["effective_from"])
                        t_pub = _parse_iso_utc(ts["published_at"])
                        t_rec = _parse_iso_utc(ts["recorded_at"])
                        t_del = _parse_iso_utc(ts["delivered_at"])
                        t_ing = _parse_iso_utc(ts["ingested_at"])
                        if not (t_auth <= t_pub <= t_del and t_eff <= t_del and t_rec <= t_ing):
                            errors.append(f"context doc {aid} non-monotonic timestamps: {ts}")
                        if t_ing < t_del + timedelta(seconds=60):
                            errors.append(
                                f"context doc {aid} ingested_at ({ts['ingested_at']}) must be >= delivered_at ({ts['delivered_at']}) + 60s"
                            )
                    except ValueError as exc:
                        errors.append(f"context doc {aid} invalid ISO timestamp: {exc}")

        # Verify context/evidence-items.json (count, artifact_ids, entity_refs, locator safety, claim_text)
        ev_path = bundle_dir / "context" / "evidence-items.json"
        if ev_path.is_file():
            ev_items = json.loads(ev_path.read_text(encoding="utf-8"))
            if not isinstance(ev_items, list) or len(ev_items) != 18:
                errors.append(
                    f"context/evidence-items.json must contain 18 items, got {len(ev_items) if isinstance(ev_items, list) else type(ev_items).__name__}"
                )
            else:
                valid_entity_refs = (
                    all_active | ot_plc_tags | sheet_set | env_ids | KNOWN_DECISION_IDS | KNOWN_BOUNDARY_ENTITY_REFS
                )
                ev_aids: set[str] = set()
                for it in ev_items:
                    aid = str(it.get("artifact_id") or "")
                    ev_aids.add(aid)
                    if not str(it.get("claim_text") or "").strip():
                        errors.append(f"context/evidence-items.json {aid} has empty claim_text")
                    bad_refs = sorted(set(it.get("entity_refs") or []) - valid_entity_refs)
                    if bad_refs:
                        errors.append(f"context/evidence-items.json {aid} entity_refs unknown: {bad_refs}")
                    loc = it.get("locator")
                    if not isinstance(loc, dict) or not str(loc.get("locator_kind") or "").strip():
                        errors.append(f"context/evidence-items.json {aid} invalid locator object: {loc!r}")
                    else:
                        ref = str(loc.get("reference") or "")
                        if not ref.strip() or ".." in ref or "/" in ref or "\\" in ref:
                            errors.append(f"context/evidence-items.json {aid} unsafe locator reference: {ref!r}")
                if cw_artifact_ids and ev_aids != cw_artifact_ids:
                    errors.append(
                        f"context/evidence-items.json artifact_ids mismatch timeline-crosswalk.json: diff={sorted(ev_aids ^ cw_artifact_ids)}"
                    )

        am_path = bundle_dir / "context" / "artifact-manifest.json"
        if am_path.is_file():
            am_items = json.loads(am_path.read_text(encoding="utf-8"))
            if not isinstance(am_items, list) or len(am_items) != 18:
                errors.append(
                    f"context/artifact-manifest.json must contain 18 items, got {len(am_items) if isinstance(am_items, list) else type(am_items).__name__}"
                )
            else:
                am_aids = {str(it.get("artifact_id") or "") for it in am_items}
                if cw_artifact_ids and am_aids != cw_artifact_ids:
                    errors.append(
                        f"context/artifact-manifest.json artifact_ids mismatch timeline-crosswalk.json: diff={sorted(am_aids ^ cw_artifact_ids)}"
                    )
                for it in am_items:
                    aid = str(it.get("artifact_id") or "")
                    fname = cw_filename_by_id.get(aid) or Path(str(it.get("uri") or "")).name
                    rel = f"context/documents/{fname}"
                    mf_entry = files_map.get(rel)
                    if not mf_entry:
                        errors.append(f"context/artifact-manifest.json {aid} ({rel}) missing from bundle_manifest.json")
                    elif str(it.get("sha256") or "") != str(mf_entry.get("sha256") or ""):
                        errors.append(
                            f"context/artifact-manifest.json {aid} sha256 mismatch vs bundle_manifest.json"
                        )

        ak_path = scen_dir / "answer-key.json"
        if ak_path.is_file():
            ak = json.loads(ak_path.read_text(encoding="utf-8"))
            for row in ak.get("rows", []):
                tt = str(row.get("true_tag") or "").strip()
                if tt and tt != "none" and not row.get("is_negative_trap") and tt not in all_active:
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

    # 5. Hardened offline purity for Plotly HTML snapshot
    plotly_path = bundle_dir / "context" / "documents" / "art-u5a-02-plotly.html"
    if plotly_path.is_file():
        html_txt = plotly_path.read_text(encoding="utf-8", errors="replace")
        scanner = _OfflineHtmlScanner()
        scanner.feed(html_txt)
        scanner.close()
        if scanner.findings:
            errors.append(
                f"art-u5a-02-plotly.html contains external network references: {scanner.findings[:5]}"
            )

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
    print(
        "verify_upstream_unit5a: 30/30 manifest SHA-256 digests, 144 OT bindings, 8-field crosswalk, D18 SVG parity, and offline checks passed"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
