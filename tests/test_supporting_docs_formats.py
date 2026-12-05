"""Tests for Step 5b: Supporting Documents drawer offline Stage 2 PPC-018 formats."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
TWIN_DRAWER = REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "SupportingDocsDrawer.tsx"
IW_DRAWER = REPO_ROOT / "apps" / "impactweb" / "frontend" / "src" / "SupportingDocsDrawer.tsx"
TWIN_HELPER = REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "utils" / "supportingDocFormat.ts"
IW_HELPER = REPO_ROOT / "apps" / "impactweb" / "frontend" / "src" / "supportingDocFormat.ts"


def _run_node_ts_check(helper_path: Path) -> None:
    assert helper_path.is_file(), f"Missing helper module {helper_path}"
    script = f"""
import assert from "node:assert/strict";
import {{
  resolveDocumentFormat,
  formatPlainTextPreview,
  buildTypeFilterOptions,
}} from {json.dumps(helper_path.as_uri())};

const cases = [
  [{{ filename: "ART-U5A-07-PDF.pdf", doc_type: "pdf" }}, "pdf", false, false],
  [{{ filename: "ART-U5A-06-EML.eml", doc_type: "email" }}, "text", true, false],
  [{{ filename: "master-blinds.csv", doc_type: "blinds_list" }}, "text", true, false],
  [{{ filename: "ART-U5A-05-VTT.vtt", doc_type: "vtt" }}, "text", true, false],
  [{{ filename: "ART-U5A-08-OTJSON.JSON", doc_type: "json" }}, "text", true, false],
  [{{ filename: "ART-U5A-02-PLOTLY.html", doc_type: "plotly_html" }}, "sandbox_html", true, false],
  [{{ filename: "snapshot.HTM", doc_type: "html" }}, "sandbox_html", true, false],
  [{{ filename: "ART-U5A-01-REL.docx", doc_type: "docx" }}, "office_summary", false, true],
  [{{ filename: "ART-U5A-04-DECK.pptx", doc_type: "pptx" }}, "office_summary", false, true],
  [{{ filename: "ART-U5A-03-XLSX.XLSX", doc_type: "xlsx" }}, "office_summary", false, true],
  [{{ filename: "archive.bin", doc_type: "binary" }}, "office_summary", false, true],
];

for (const [doc, mode, fetchText, isDownloadOnly] of cases) {{
  const resolved = resolveDocumentFormat(doc);
  assert.equal(resolved.renderMode, mode, `renderMode mismatch for ${{doc.filename}}`);
  assert.equal(resolved.fetchText, fetchText, `fetchText mismatch for ${{doc.filename}}`);
  assert.equal(resolved.isDownloadOnly, isDownloadOnly, `isDownloadOnly mismatch for ${{doc.filename}}`);
  assert.ok(resolved.label.length > 0, `empty label for ${{doc.filename}}`);
}}

const pretty = formatPlainTextPreview('{{"tag":"FI-5101","val":42}}', "ART-U5A-08-OTJSON.json");
assert.ok(pretty.includes("\\n  \\"tag\\": \\"FI-5101\\""), "JSON preview should pretty-print");
assert.equal(formatPlainTextPreview("not json {{", "bad.json"), "not json {{");
assert.equal(formatPlainTextPreview("WEBVTT\\n\\n00:00.000 --> 00:05.000", "call.vtt"), "WEBVTT\\n\\n00:00.000 --> 00:05.000");

const opts = buildTypeFilterOptions([
  {{ doc_type: "email", filename: "a.eml" }},
  {{ doc_type: "plotly_html", filename: "b.html" }},
  {{ doc_type: "docx", filename: "c.docx" }},
]);
assert.deepEqual(opts.map((o) => o.value), ["email", "plotly_html", "docx"]);
"""
    res = subprocess.run(
        ["node", "--experimental-strip-types", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Node check failed for {helper_path}:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"


def test_supporting_doc_format_helpers_cover_all_stage2_and_stage3_formats() -> None:
    _run_node_ts_check(TWIN_HELPER)
    _run_node_ts_check(IW_HELPER)


def test_both_drawers_render_html_only_in_empty_sandbox_iframe_and_never_use_unsafe_html() -> None:
    for drawer_path in (TWIN_DRAWER, IW_DRAWER):
        text = drawer_path.read_text(encoding="utf-8")
        for forbidden in (
            "dangerouslySetInnerHTML",
            "innerHTML",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "DOMParser",
            "allow-scripts",
            "allow-same-origin",
        ):
            assert forbidden not in text, f"{drawer_path} must not use {forbidden}"
        srcdoc_matches = re.findall(r"\bsrc[Dd]oc\s*=", text)
        assert len(srcdoc_matches) >= 1, f"{drawer_path} must render HTML via <iframe sandbox=\"\" srcDoc=...>"
        assert all(m == "srcDoc=" for m in srcdoc_matches), (
            f"{drawer_path} uses non-canonical srcDoc spacing/casing: {srcdoc_matches}"
        )
        iframe_tags = re.findall(r"<iframe\b[^>]*>", text, re.DOTALL)
        srcdoc_iframes = [tag for tag in iframe_tags if re.search(r"\bsrc[Dd]oc\s*=", tag)]
        assert len(srcdoc_iframes) == len(srcdoc_matches), (
            f"{drawer_path} has srcDoc outside <iframe ...> tags"
        )
        for tag in srcdoc_iframes:
            assert re.search(r'\bsandbox=""', tag), f"{drawer_path} has srcDoc iframe missing sandbox=\"\": {tag}"
        assert "office_summary" in text, f"{drawer_path} must handle office_summary format"
        assert "download={selected.filename}" in text, f"{drawer_path} must expose download link for office files"
        assert "\u2014" not in text and "\u2013" not in text


def _build_temp_scenario(tmp_path: Path) -> Path:
    scen = tmp_path / "scenario"
    shutil.copytree(REPO_ROOT / "data" / "scenario", scen)
    upstream_plant = REPO_ROOT / "data" / "upstream" / "unit5a-v1" / "plant"
    shutil.copy2(upstream_plant / "equipment-master.json", scen / "equipment-master.json")
    shutil.copy2(upstream_plant / "process-basis.json", scen / "process-basis.json")
    for xml_file in sorted((upstream_plant / "dexpi").glob("*.xml")):
        shutil.copy2(xml_file, scen / "dexpi" / xml_file.name)
    docs_dir = scen / "documents"
    shutil.rmtree(docs_dir, ignore_errors=True)
    docs_dir.mkdir(parents=True)
    fixtures = [
        ("sample.pdf", "pdf", b"%PDF-1.4\n% synthetic\n"),
        ("sample.eml", "email", b"From: planner@ppc.example\nSubject: Unit 5A\n\nBody"),
        ("sample.csv", "blinds_list", b"tag,size\n510-BL-01,6in\n"),
        ("sample.vtt", "vtt", b"WEBVTT\n\n00:00:00.000 --> 00:00:03.000\nUnit 5A review.\n"),
        ("sample.json", "json", b'{"tag":"REFA.DHT.FI_5101.PV","value":62.4}\n'),
        ("sample.html", "plotly_html", b"<!doctype html><html><body><div>Offline Plotly snapshot</div></body></html>"),
        ("UPPER_SAMPLE.HTML", "plotly_html", b"<!doctype html><html><body><div>Uppercase HTML snapshot</div></body></html>"),
        ("sample.htm", "html", b"<!doctype html><html><body><div>HTM snapshot</div></body></html>"),
        ("sample.txt", "txt", b"Plain notes for Unit 5A\n"),
        ("sample.md", "md", b"# Unit 5A notes\n"),
        ("sample.docx", "docx", b"PK\x03\x04synthetic-docx"),
        ("sample.pptx", "pptx", b"PK\x03\x04synthetic-pptx"),
        ("sample.xlsx", "xlsx", b"PK\x03\x04synthetic-xlsx"),
        ("archive.bin", "binary", b"\x00\x01\x02synthetic-binary"),
    ]
    entries = []
    for fname, dtype, payload in fixtures:
        (docs_dir / fname).write_bytes(payload)
        entries.append(
            {
                "id": f"DOC-{dtype.upper()}",
                "filename": fname,
                "title": f"Synthetic {dtype}",
                "doc_type": dtype,
                "category": "turnaround",
                "authored_by": "Unit 5A Reliability",
                "summary": f"Summary for {fname}",
                "equipment_tags": ["R-5101"],
                "work_request_ids": ["WR-5A-0001"],
                "preview_text": f"Preview of {fname}",
            }
        )
    (docs_dir / "index.json").write_text(json.dumps({"documents": entries}), encoding="utf-8")
    return scen


def test_backend_document_endpoints_serve_all_ppc018_formats_with_safe_headers(tmp_path: Path) -> None:
    scen = _build_temp_scenario(tmp_path)

    twin_backend = REPO_ROOT / "apps" / "twin" / "backend"
    iw_backend = REPO_ROOT / "apps" / "impactweb" / "backend"
    for p in (twin_backend, iw_backend):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))

    from impactweb.app import create_app as create_iw_app
    from twin.app import create_app as create_twin_app

    iw_app = create_iw_app(
        database_url=f"sqlite:///{(tmp_path / 'iw_fmt.db').as_posix()}",
        scenario_dir=scen,
        auth_mode="local",
        jwt_secret="test-secret-fmt",
        twin_sync_token="test-sync-fmt",
    )
    twin_app = create_twin_app(
        scenario_dir=scen,
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        auth_mode="local",
        jwt_secret="test-secret-fmt",
    )

    expected = {
        "sample.pdf": ("application/pdf", "inline", False),
        "sample.eml": ("text/plain", "inline", False),
        "sample.txt": ("text/plain", "inline", False),
        "sample.md": ("text/markdown", "inline", False),
        "sample.csv": ("text/csv", "inline", False),
        "sample.vtt": ("text/vtt", "inline", False),
        "sample.json": ("application/json", "inline", False),
        "sample.html": ("text/html", "inline", True),
        "UPPER_SAMPLE.HTML": ("text/html", "inline", True),
        "sample.htm": ("text/html", "inline", True),
        "sample.docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "attachment", False),
        "sample.pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", "attachment", False),
        "sample.xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "attachment", False),
        "archive.bin": ("application/octet-stream", "attachment", False),
    }

    for label, app in (("impactweb", iw_app), ("twin", twin_app)):
        with TestClient(app) as client:
            listing = client.get("/api/v1/documents")
            assert listing.status_code == 200, f"{label} list failed"
            assert len(listing.json()) == len(expected)

            for fname, (mime_prefix, disp_prefix, require_csp_sandbox) in expected.items():
                resp = client.get(f"/api/v1/documents/{fname}")
                assert resp.status_code == 200, f"{label} failed for {fname}: {resp.status_code}"
                ctype = resp.headers.get("content-type", "")
                assert ctype.startswith(mime_prefix), f"{label} {fname} content-type={ctype!r}, expected {mime_prefix!r}"
                assert resp.headers.get("x-content-type-options") == "nosniff", (
                    f"{label} {fname} missing X-Content-Type-Options: nosniff"
                )
                cdisp = resp.headers.get("content-disposition", "")
                assert cdisp == f'{disp_prefix}; filename="{fname}"', (
                    f"{label} {fname} content-disposition={cdisp!r}, expected {disp_prefix!r}"
                )
                csp = resp.headers.get("content-security-policy", "")
                if require_csp_sandbox:
                    assert "sandbox" in csp, f"{label} {fname} missing Content-Security-Policy: sandbox"
                else:
                    assert "sandbox" not in csp, f"{label} {fname} should not set sandbox CSP"

            bad = client.get("/api/v1/documents/..%2Fsecret.txt")
            assert bad.status_code in (400, 404), f"{label} traversal not rejected: {bad.status_code}"
