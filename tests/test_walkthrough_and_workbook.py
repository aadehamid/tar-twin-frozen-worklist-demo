"""Validation checks for the System Walkthrough Guide and Day-in-the-Life Workbook."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
IMPACTWEB_BACKEND = REPO_ROOT / "apps" / "impactweb" / "backend"
if str(IMPACTWEB_BACKEND) not in sys.path:
    sys.path.insert(0, str(IMPACTWEB_BACKEND))

from impactweb.filter import assert_synthetic_text  # noqa: E402

WALKTHROUGH_MD = REPO_ROOT / "docs" / "walkthrough.md"
WALKTHROUGH_HTML = REPO_ROOT / "docs" / "walkthrough.html"
WORKBOOK_MD = REPO_ROOT / "docs" / "workbook.md"
WORKBOOK_HTML = REPO_ROOT / "docs" / "workbook.html"
RUNBOOK_MD = REPO_ROOT / "docs" / "runbook.md"
RUNBOOK_HTML = REPO_ROOT / "docs" / "runbook.html"
README_MD = REPO_ROOT / "README.md"
LANDING_HTML = REPO_ROOT / "deploy" / "caddy" / "index.html"
COMPOSE_YML = REPO_ROOT / "compose.yml"
COMPOSE_LOCAL_YML = REPO_ROOT / "compose.local.yml"
IW_GUIDE_MODAL = REPO_ROOT / "apps" / "impactweb" / "frontend" / "src" / "WorkflowGuideModal.tsx"
TWIN_GUIDE_MODAL = REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "TwinGuideModal.tsx"

USER_GUIDE_FILES = (WALKTHROUGH_MD, WALKTHROUGH_HTML, WORKBOOK_MD, WORKBOOK_HTML)

DISALLOWED_USER_GUIDE_TERMS = (
    re.compile(r"\bkimi\b", re.IGNORECASE),
    re.compile(r"\bclaude\b", re.IGNORECASE),
    re.compile(r"\bgemini\b", re.IGNORECASE),
    re.compile(r"\bchatgpt\b", re.IGNORECASE),
    re.compile(r"\bexe\.dev\b", re.IGNORECASE),
    re.compile(r"\bexe\.xyz\b", re.IGNORECASE),
)


def _read_lf_text(path: Path) -> str:
    raw = path.read_bytes()
    assert b"\r" not in raw, f"{path.relative_to(REPO_ROOT)} contains CR bytes; keep LF-only"
    return raw.decode("utf-8")


def test_walkthrough_and_workbook_files_exist_lf_and_no_banned_dashes() -> None:
    for path in USER_GUIDE_FILES:
        assert path.is_file(), f"Missing {path.relative_to(REPO_ROOT)}"
        text = _read_lf_text(path)
        assert "\u2014" not in text, f"{path.name} contains an em dash"
        assert "\u2013" not in text, f"{path.name} contains an en dash"


def test_user_guides_and_landing_pass_synthetic_filter_and_neutrality_guards() -> None:
    for path in (*USER_GUIDE_FILES, LANDING_HTML):
        text = _read_lf_text(path)
        assert_synthetic_text(text)

    for path in USER_GUIDE_FILES:
        text = _read_lf_text(path)
        for pat in DISALLOWED_USER_GUIDE_TERMS:
            match = pat.search(text)
            assert match is None, f"{path.name} must stay vendor/host-neutral; found '{match.group(0)}'"


def test_walkthrough_covers_all_eight_chapters_and_key_concepts() -> None:
    required = [
        "3.1 Frozen Work List",
        "Release 1 built",
        "Beyond Release 1 preview",
        "Wave 2 deferred",
        "31-f1",
        "31-f2",
        "31-f3",
        "31-f4",
        "31-f5",
        "31-d1",
        "31-d8",
        "41-f1",
        "42-f1",
        "Active persona",
        "Acting as role",
        "Interactive 2D plant layout",
        "vertical clearances",
        "crane",
        "bundle-pull",
        "510-PID-001",
        "510-PID-005",
        "ENV-510-01",
        "ENV-510-06",
        "WR-5A-0147",
        "WR-5A-0001",
        "Decider",
        "Inkling",
        "Ask AI (Ad-Hoc Cypher)",
        "Explain with AI",
        "Above the line",
        "Below the line",
        "$1,979,059/day",
        "Cold Eyes",
        "FRZ-EX-DEMO-V1",
        "Create scenario",
        "Advance clock",
        "Apply inject",
        "work_request",
        "budget_cut",
        "comment",
        "change_request",
        "Reset / Clear scenario",
    ]
    for path in (WALKTHROUGH_MD, WALKTHROUGH_HTML):
        text = _read_lf_text(path)
        missing = [item for item in required if item not in text]
        assert not missing, f"{path.name} missing required walkthrough coverage: {missing}"


def test_workbook_covers_all_eight_labs_prompts_and_tar_controls_mechanics() -> None:
    required = [
        "Active persona",
        "Acting as role",
        "Unit 5A World-Model Context Card",
        "Lab 1",
        "Lab 2",
        "Lab 3",
        "Lab 4",
        "Lab 5",
        "Lab 6",
        "Lab 7",
        "Lab 8",
        "Prompt 1A",
        "Sample 1A",
        "Prompt 1B",
        "Sample 1B",
        "Prompt 2",
        "Sample 2",
        "Prompt 3",
        "Sample 3",
        "Prompt 4",
        "Sample 4",
        "Prompt 5",
        "Sample 5",
        "deterministic",
        "Decider",
        "Inkling",
        "Ask AI (Ad-Hoc Cypher)",
        "Relate WASM",
        "DUP-01",
        "E-5101B",
        "C-5101",
        "R-5101",
        "One-In, One-Out",
        "Create scenario",
        "partial",
        "blank",
        "Advance clock",
        "Apply inject",
        "INJ-RETIRED-TAG",
        "INJ-BUDGET-CUT-10",
        "INJ-HOTWORK-CLASH",
        "INJ-UT-THINNING",
        "work_request",
        "budget_cut",
        "comment",
        "change_request",
        "Reset / Clear scenario",
        "AI agent",
    ]
    for path in (WORKBOOK_MD, WORKBOOK_HTML):
        text = _read_lf_text(path)
        missing = [item for item in required if item not in text]
        assert not missing, f"{path.name} missing required workbook coverage: {missing}"


def test_html_companions_are_standalone_accessible_and_interactive() -> None:
    for path in (WALKTHROUGH_HTML, WORKBOOK_HTML):
        html = _read_lf_text(path)
        assert html.lower().startswith("<!doctype html>"), f"{path.name} must start with <!doctype html>"
        assert '<html lang="en">' in html
        assert not re.search(r'<script[^>]+src=["\']https?://', html, re.I), f"{path.name}: no remote scripts"
        assert not re.search(r'<link[^>]+href=["\']https?://', html, re.I), f"{path.name}: no remote stylesheets"
        assert "transition: all" not in html, f"{path.name}: avoid transition: all"
        assert "prefers-reduced-motion" in html, f"{path.name}: honor prefers-reduced-motion"
        assert "@media print" in html, f"{path.name}: provide print styles"
        for nav_href in ('href="/"', 'href="/impactweb/"', 'href="/twin/"', 'href="/walkthrough.html"', 'href="/workbook.html"', 'href="/runbook.html"'):
            assert nav_href in html, f"{path.name} top nav must link {nav_href}"

    wt = _read_lf_text(WALKTHROUGH_HTML)
    assert 'id="wt-search"' in wt, "walkthrough.html must include a search filter input"
    assert 'data-filter="all"' in wt
    assert 'data-filter="built"' in wt
    assert 'data-filter="preview"' in wt
    assert 'data-filter="deferred"' in wt
    assert "<details" in wt, "walkthrough.html must use collapsible technical gap callouts"

    wb = _read_lf_text(WORKBOOK_HTML)
    assert 'type="checkbox"' in wb, "workbook.html must include interactive lab checkboxes"
    assert "localStorage" in wb, "workbook.html must persist checklist progress in localStorage"
    assert "copy-btn" in wb, "workbook.html must include copy buttons on prompts and samples"
    assert "fallbackCopy" in wb and "Copy failed" in wb, "workbook.html must include clipboard fallback"
    # Verify every copyable block passes assert_synthetic_text cleanly
    copy_blocks = re.findall(r'<pre[^>]*class="[^"]*copy-source[^"]*"[^>]*>(.*?)</pre>', wb, re.S)
    assert len(copy_blocks) >= 13, f"Expected >= 13 copyable prompt/sample/context blocks, found {len(copy_blocks)}"
    for block in copy_blocks:
        assert_synthetic_text(block)


def test_referenced_unit5a_assets_and_documents_exist() -> None:
    scen = REPO_ROOT / "data" / "scenario"
    eq_data = json.loads((scen / "equipment-master.json").read_text(encoding="utf-8"))
    valid_tags = set()
    for section in ("major_equipment", "psvs", "valves", "instruments", "inactive_or_external_tags"):
        for item in eq_data.get(section, []):
            valid_tags.add(item["tag"])
    for seg in eq_data.get("piping_segments", []):
        valid_tags.add(seg["line_number"])

    env_data = json.loads((scen / "isolation-envelopes.json").read_text(encoding="utf-8"))
    valid_envs = {e["id"] for e in env_data.get("envelopes", [])}
    valid_sheets = {p.stem for p in (scen / "dexpi").glob("*.svg")}
    valid_docs = {p.name for p in (scen / "documents").iterdir() if p.is_file()}

    tag_re = re.compile(r"\b(?:FL|D|P|R|E|H|A|C|K|KT|PSV|HV|XV|FV|LV|PV|LT|PT|TT|FT|AT)-5[1-5]\d{2}[A-Z]?\b")
    env_re = re.compile(r"\bENV-510-\d{2}\b")
    sheet_re = re.compile(r"\b510-PID-\d{3}\b")
    doc_re = re.compile(r"\b(?:email-\d{2}-[a-z0-9-]+\.eml|(?:brief|lookback|memo|minutes|report)-[a-z0-9-]+\.pdf|unit-5a-master-blinds-list\.csv)\b")

    for path in USER_GUIDE_FILES:
        text = _read_lf_text(path)
        bad_tags = sorted(t for t in set(tag_re.findall(text)) if t not in valid_tags)
        bad_envs = sorted(e for e in set(env_re.findall(text)) if e not in valid_envs)
        bad_sheets = sorted(s for s in set(sheet_re.findall(text)) if s not in valid_sheets)
        bad_docs = sorted(d for d in set(doc_re.findall(text)) if d not in valid_docs)
        assert not bad_tags, f"{path.name} references unknown Unit 5A tags: {bad_tags}"
        assert not bad_envs, f"{path.name} references unknown envelopes: {bad_envs}"
        assert not bad_sheets, f"{path.name} references unknown P&ID sheets: {bad_sheets}"
        assert not bad_docs, f"{path.name} references unknown supporting documents: {bad_docs}"


def test_companions_wired_into_landing_compose_modals_readme_and_runbook() -> None:
    landing = _read_lf_text(LANDING_HTML)
    for href in ("/impactweb/", "/twin/", "/walkthrough.html", "/workbook.html", "/runbook.html"):
        assert href in landing, f"deploy/caddy/index.html must link to {href}"

    for compose_file in (COMPOSE_YML, COMPOSE_LOCAL_YML):
        txt = _read_lf_text(compose_file)
        assert "./docs/walkthrough.html:/srv/landing/walkthrough.html:ro" in txt, (
            f"{compose_file.name} must mount docs/walkthrough.html"
        )
        assert "./docs/workbook.html:/srv/landing/workbook.html:ro" in txt, (
            f"{compose_file.name} must mount docs/workbook.html"
        )

    for modal in (IW_GUIDE_MODAL, TWIN_GUIDE_MODAL):
        txt = _read_lf_text(modal)
        assert "/walkthrough.html" in txt and "/workbook.html" in txt, (
            f"{modal.name} must link to /walkthrough.html and /workbook.html"
        )

    readme = _read_lf_text(README_MD)
    assert "docs/walkthrough.md" in readme and "docs/workbook.md" in readme
    for rb in (RUNBOOK_MD, RUNBOOK_HTML):
        txt = _read_lf_text(rb)
        assert "walkthrough.html" in txt and "workbook.html" in txt
