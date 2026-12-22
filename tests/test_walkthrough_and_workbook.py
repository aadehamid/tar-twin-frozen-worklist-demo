"""Validation and behavioral checks for the System Walkthrough Guide and Day-in-the-Life Workbook."""

from __future__ import annotations

import html as html_lib
import json
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
IMPACTWEB_BACKEND = REPO_ROOT / "apps" / "impactweb" / "backend"
TWIN_BACKEND = REPO_ROOT / "apps" / "twin" / "backend"
for p in (IMPACTWEB_BACKEND, TWIN_BACKEND):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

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
    re.compile(r"\bap[\s_-]*networks\b", re.IGNORECASE),
)

ALLOWED_CATEGORIES = {
    "Exchanger bundle work",
    "Reactor internals and catalyst",
    "Rotating equipment",
    "Fired heater work",
    "Column and vessel internals",
    "PSV and relief devices",
    "General piping and valves",
    "Instrumentation and controls",
    "Corrosion and thickness inspection",
    "Electrical and heat tracing",
    "Capital tie-in",
    "Deferrable cleanup and painting",
}
ALLOWED_DRIVERS = {"Inspection", "Reliability", "Regulatory", "Capital", "Operations"}
ALLOWED_SOURCE_GROUPS = {"Fixed Equipment", "Rotating", "Inspection", "Operations", "Projects", "Instrumentation"}
ALLOWED_AREAS = {"510-A", "510-B", "510-C", "510-D", "510-E", "510-F", "510-G"}
ALLOWED_DOWNTIME = {"Requires TAR shutdown downtime", "Can execute online (no unit outage)"}


def _read_lf_text(path: Path) -> str:
    raw = path.read_bytes()
    assert b"\r" not in raw, f"{path.relative_to(REPO_ROOT)} contains CR bytes; keep LF-only"
    return raw.decode("utf-8")


def _parse_kv_block(block: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in html_lib.unescape(block).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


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
        for pat in DISALLOWED_USER_GUIDE_TERMS:
            match = pat.search(text)
            assert match is None, f"{path.name} must stay vendor/host/consultancy-neutral; found '{match.group(0)}'"


def test_homepage_and_walkthrough_cover_ppc_story_without_equations_block() -> None:
    """Homepage (story-first) and Walkthrough match canonical scenario data and keep equations off the landing/guide."""
    upstream_plant = REPO_ROOT / "data" / "upstream" / "unit5a-v1" / "plant"
    basis = json.loads((upstream_plant / "process-basis.json").read_text(encoding="utf-8"))
    scfg = json.loads((REPO_ROOT / "data" / "scenario" / "scenario-config.json").read_text(encoding="utf-8"))
    eq_master = json.loads((upstream_plant / "equipment-master.json").read_text(encoding="utf-8"))
    envelopes_data = json.loads((REPO_ROOT / "data" / "scenario" / "isolation-envelopes.json").read_text(encoding="utf-8"))
    work_reqs = json.loads((REPO_ROOT / "data" / "scenario" / "work-requests.json").read_text(encoding="utf-8"))[
        "work_requests"
    ]
    cat = basis["catalyst_aging"]
    lpo = basis["lpo_economics"]
    feed = basis["feed"]
    budget_m = f"${scfg['budget_target_usd'] // 1_000_000}M"

    landing = _read_lf_text(LANDING_HTML)
    assert "\u2014" not in landing and "\u2013" not in landing
    assert "<details" not in landing
    assert landing.index("Pearland Petroleum Corporation (PPC)") < landing.index("Launch Applications")
    assert landing.index("Unit 5A Diesel Hydrotreater Turnaround") < landing.index("Launch Applications")
    # Homepage KPI strip and story card match exact scenario counts with context (never bare digits)
    n_days = lpo["planned_duration_days"]
    n_wrs = len(work_reqs)
    n_groups = len(ALLOWED_SOURCE_GROUPS)
    assert f"{n_days}-day outage" in landing
    assert f"{budget_m} target" in landing
    assert f"{n_wrs} work requests" in landing
    assert f"{n_groups} discipline teams" in landing
    assert f"{len(eq_master['major_equipment'])} major assets" in landing
    assert f"{len(scfg['sheets'])} P&amp;IDs" in landing
    assert f"{len(envelopes_data['envelopes'])} envelopes" in landing

    wt_md = _read_lf_text(WALKTHROUGH_MD)
    wt_html = _read_lf_text(WALKTHROUGH_HTML)
    assert f"`{n_days}`-day, `{budget_m}` turnaround" in wt_md
    assert f"`{n_groups}` discipline teams" in wt_md
    assert f"`{n_wrs}` candidate work requests" in wt_md
    assert f"<code>{n_days}</code>-day, <code>{budget_m}</code> turnaround" in wt_html
    assert f"<code>{n_groups}</code> discipline teams" in wt_html
    assert f"<code>{n_wrs}</code> free-text candidate work requests" in wt_html
    assert f"${lpo['ppc_lp_lpo_usd_per_day']:,}/day" in wt_html

    shared_tokens = (
        "Pearland Petroleum Corporation (PPC)",
        "layered verification",
        f"{cat['eor_wabt_c']} C",
        f"{int(feed['rate_bbl_day']):,} BPSD",
        f"{int(feed['capacity_bbl_day']):,} BPSD",
    )
    removed_equation_tokens = (
        "Governing equations",
        "WABT(t) = WABT_SOR",
        "m_feed + m_H2",
        "LPO = Margin_base - Margin_U5A_offline",
    )
    for path in (LANDING_HTML, WALKTHROUGH_MD, WALKTHROUGH_HTML):
        text = _read_lf_text(path)
        missing = [tok for tok in shared_tokens if tok not in text]
        assert not missing, f"{path.name} missing PPC story tokens: {missing}"
        for tok in removed_equation_tokens:
            assert tok not in text, f"{path.name} should not display removed equations block token: {tok}"
        assert "Formally proves" not in text
        assert "continuous formal verification" not in text


def test_walkthrough_covers_all_eight_chapters_and_verified_facts() -> None:
    eval_report = json.loads((REPO_ROOT / "data" / "scenario" / "matcher-eval-report.json").read_text(encoding="utf-8"))
    modes = eval_report["comparison"]["modes"]
    code_only = modes["code_only"]["totals"]
    code_then_ai_ok = modes["code_then_ai"]["totals"]["correct"]
    ai_all_ok = modes["ai_on_everything"]["totals"]["correct"]
    assert code_only["correct"] == 191 and code_only["wrong"] == 2 and code_only["abstained"] == 14
    assert code_then_ai_ok == 200 and ai_all_ok == 200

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
        "WR-5A-0157",
        "191/200",
        "200/200",
        "decision model",
        "explanation model",
        "Ask this page",
        "Query graph",
        "Explain with AI",
        "Save cut-line option",
        "Color cut line on plot plan",
        "100",
        "Above the line",
        "Below the line",
        "$1,979,059/day",
        "$2.5M",
        "unvalidated assumptions",
        "Cold Eyes",
        "FRZ-EX-DEMO-V1",
        "first 40 chronological recorded events",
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
        assert "upload/review" not in text, f"{path.name} must not claim documents are uploadable"
        assert "7 abstentions" not in text, f"{path.name} must report 14 abstentions for Code only"
        assert "14` abstentions" in text or "<code>14</code> abstentions" in text, f"{path.name} must pin 14 abstentions"
        for bad_label in ("Explain with Inkling AI", "Save DRB option", "View on Plot plan", "Shared-setup clusters (16)"):
            assert bad_label not in text, f"{path.name} uses nonexistent Twin UI label: {bad_label}"


def test_workbook_covers_all_eight_labs_valid_samples_and_tar_controls() -> None:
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
        "decision model",
        "explanation model",
        "Ask this page",
        "Query graph",
        "Relate WASM",
        "DUP-01",
        "E-5101B",
        "C-5101",
        "R-5101",
        "One-In, One-Out",
        "read-only",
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
        assert "reboiler E-5103" not in text and "E-5103 (reboiler" not in text, "E-5103 is stripper overhead condenser"
        for bad_label in ("Explain with Inkling AI", "Save DRB option", "View on Plot plan", "Shared-setup clusters (16)"):
            assert bad_label not in text, f"{path.name} uses nonexistent Twin UI label: {bad_label}"
        for good_label in ("Explain with AI", "Save cut-line option", "Color cut line on plot plan", "Isolation (6)", "Scaffold (7)", "Access (3)"):
            assert good_label in text, f"{path.name} missing exact Twin UI label: {good_label}"

    # Validate Ready Samples directly against IMPACT Web form enums and equipment-master areas
    eq_data = json.loads(
        (REPO_ROOT / "data" / "upstream" / "unit5a-v1" / "plant" / "equipment-master.json").read_text(encoding="utf-8")
    )
    area_by_tag = {e["tag"]: e["area"] for e in eq_data["major_equipment"]}

    wb_html = _read_lf_text(WORKBOOK_HTML)
    by_id = dict(re.findall(r'<pre id="([^"]+)" class="copy-source">(.*?)</pre>', wb_html, re.S))
    for sample_id, expected_tag in (("s-1a", "E-5101B"), ("s-1b", "K-5101")):
        kv = _parse_kv_block(by_id[sample_id])
        assert kv["Category"] in ALLOWED_CATEGORIES, f"{sample_id} invalid Category: {kv['Category']!r}"
        assert kv["Driver"] in ALLOWED_DRIVERS, f"{sample_id} invalid Driver: {kv['Driver']!r}"
        assert kv["Source group"] in ALLOWED_SOURCE_GROUPS, f"{sample_id} invalid Source group: {kv['Source group']!r}"
        assert kv["Area"] in ALLOWED_AREAS, f"{sample_id} invalid Area: {kv['Area']!r}"
        assert kv["Area"] == area_by_tag[expected_tag], (
            f"{sample_id} Area {kv['Area']} != equipment-master area {area_by_tag[expected_tag]} for {expected_tag}"
        )
        assert kv["Downtime test"] in ALLOWED_DOWNTIME, f"{sample_id} invalid Downtime test: {kv['Downtime test']!r}"

    s3 = _parse_kv_block(by_id["s-3"])
    assert s3["Equipment text"] == "C-5101"
    assert s3["Incremental hours"] == "140"
    assert s3["Incremental cost (USD)"] == "32900"
    assert s3["Mandatory driver"] == "false"
    assert s3["Schedule impact in days"] == "0"

    s4 = _parse_kv_block(by_id["s-4"])
    assert s4["Effect"] == "Log note"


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
        assert "/runbook.html" not in html
        for nav_href in ('href="/"', 'href="/impactweb/"', 'href="/twin/"', 'href="/walkthrough.html"', 'href="/workbook.html"'):
            assert nav_href in html, f"{path.name} top nav must link {nav_href}"

    wt = _read_lf_text(WALKTHROUGH_HTML)
    assert 'id="wt-search"' in wt
    assert 'data-filter="all"' in wt
    assert 'data-filter="built"' in wt
    assert 'data-filter="preview"' in wt
    assert 'data-filter="deferred"' in wt
    assert "<details" in wt

    wb = _read_lf_text(WORKBOOK_HTML)
    assert 'type="checkbox"' in wb
    assert "localStorage" in wb
    assert "copy-btn" in wb
    assert "fallbackCopy" in wb and "Copy failed" in wb
    copy_blocks = re.findall(r'<pre[^>]*class="[^"]*copy-source[^"]*"[^>]*>(.*?)</pre>', wb, re.S)
    assert len(copy_blocks) >= 13, f"Expected >= 13 copyable prompt/sample/context blocks, found {len(copy_blocks)}"
    for block in copy_blocks:
        assert_synthetic_text(block)


def test_referenced_unit5a_assets_ranges_and_documents_exist() -> None:
    scen = REPO_ROOT / "data" / "scenario"
    upstream = REPO_ROOT / "data" / "upstream" / "unit5a-v1"
    eq_data = json.loads((upstream / "plant" / "equipment-master.json").read_text(encoding="utf-8"))
    valid_tags = set()
    for section in ("major_equipment", "psvs", "valves", "instruments", "inactive_or_external_tags"):
        for item in eq_data.get(section, []):
            valid_tags.add(item["tag"])
    for seg in eq_data.get("piping_segments", []):
        valid_tags.add(seg["line_number"])

    env_data = json.loads((scen / "isolation-envelopes.json").read_text(encoding="utf-8"))
    valid_envs = {e["id"] for e in env_data.get("envelopes", [])}
    valid_sheets = {p.stem for p in (scen / "dexpi").glob("*.svg")}
    valid_docs = {p.name for p in (upstream / "context" / "documents").iterdir() if p.is_file()}

    tag_re = re.compile(r"\b(?:FL|D|P|R|E|H|A|C|K|KT|PSV|AIC|HV|XV|FV|LV|PV|LT|PT|TT|FT|FI|AT|AI)-5[1-5]\d{2}[A-Z]?\b")
    range_re = re.compile(r"\b(PSV|HV|XV)-(\d{4})\.\.(PSV|HV|XV)-(\d{4})\b")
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

        # Expand every stated valve/PSV range and verify EVERY expanded ID exists in equipment-master.json
        for p1, n1, p2, n2 in range_re.findall(text):
            assert p1 == p2, f"{path.name} mismatched range prefix: {p1}-{n1}..{p2}-{n2}"
            start, end = int(n1), int(n2)
            assert start <= end
            missing_in_range = [f"{p1}-{n}" for n in range(start, end + 1) if f"{p1}-{n}" not in valid_tags]
            assert not missing_in_range, (
                f"{path.name} range {p1}-{n1}..{p2}-{n2} contains nonexistent IDs: {missing_in_range[:10]}"
            )


def test_companions_served_on_direct_fastapi_origins_and_wired_into_compose(tmp_path: Path) -> None:
    from impactweb.app import create_app as create_iw_app
    from twin.app import create_app as create_twin_app

    iw_app = create_iw_app(
        database_url=f"sqlite:///{(tmp_path / 'iw_guides.db').as_posix()}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="local",
    )
    tw_app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        auth_mode="local",
    )
    for app_name, app_obj in (("impactweb", iw_app), ("twin", tw_app)):
        with TestClient(app_obj) as client:
            denied = client.get("/runbook.html")
            assert denied.status_code in (401, 403, 404) and "Operator runbook" not in denied.text
            for route, marker in (
                ("/walkthrough.html", "System Walkthrough Guide"),
                ("/workbook.html", "Day-in-the-Life Interactive Workbook"),
            ):
                resp = client.get(route)
                assert resp.status_code == 200, f"{app_name} direct origin failed on {route}: {resp.status_code}"
                assert marker in resp.text, f"{app_name} {route} missing expected heading {marker!r}"

    landing = _read_lf_text(LANDING_HTML)
    for href in ("/impactweb/", "/twin/", "/walkthrough.html", "/workbook.html", "/operator"):
        assert href in landing, f"deploy/caddy/index.html must link to {href}"

    for compose_file in (COMPOSE_YML, COMPOSE_LOCAL_YML):
        txt = _read_lf_text(compose_file)
        assert "./docs/walkthrough.html:/srv/landing/walkthrough.html:ro" in txt
        assert "./docs/workbook.html:/srv/landing/workbook.html:ro" in txt

    for modal in (IW_GUIDE_MODAL, TWIN_GUIDE_MODAL):
        txt = _read_lf_text(modal)
        assert "/walkthrough.html" in txt and "/workbook.html" in txt

    readme = _read_lf_text(README_MD)
    assert "docs/walkthrough.md" in readme and "docs/workbook.md" in readme
    for rb in (RUNBOOK_MD, RUNBOOK_HTML):
        txt = _read_lf_text(rb)
        assert "walkthrough.html" in txt and "workbook.html" in txt


def test_user_guides_document_all_seeded_roles_and_personas() -> None:
    from impactweb.seed import DEMO_USERS

    seeded_by_email = {email: (full_name, role) for _uid, email, full_name, role, _sg in DEMO_USERS}
    expected_names = [full_name for _uid, _email, full_name, _role, _sg in DEMO_USERS]
    expected_roles = sorted({role for _uid, _email, _name, role, _sg in DEMO_USERS})
    assert len(seeded_by_email) == 11
    assert len(expected_roles) == 6

    api_ts = _read_lf_text(REPO_ROOT / "apps" / "impactweb" / "frontend" / "src" / "api.ts")
    m = re.search(r"export const DEMO_PERSONAS\s*=\s*\[(.*?)\];", api_ts, re.DOTALL)
    assert m is not None, "DEMO_PERSONAS array not found in api.ts"
    ui_entries = re.findall(r'\{\s*email:\s*"([^"]+)",\s*label:\s*"([^"]+)"\s*\}', m.group(1))
    ui_emails = [email for email, _label in ui_entries]
    assert len(ui_emails) == len(set(ui_emails)) == len(seeded_by_email), (
        f"DEMO_PERSONAS must match DEMO_USERS 1-for-1 without duplicates or extras: {ui_emails}"
    )
    assert set(ui_emails) == set(seeded_by_email.keys())
    for email, label in ui_entries:
        full_name, role = seeded_by_email[email]
        if role != "facilitator":
            assert full_name in label, f"DEMO_PERSONAS label for {email} should contain {full_name!r}, got {label!r}"

    readme = _read_lf_text(README_MD)
    for email in seeded_by_email:
        assert email in readme, f"README.md demo accounts table missing {email!r}"

    for path in USER_GUIDE_FILES:
        text = _read_lf_text(path)
        for full_name in expected_names:
            assert full_name in text, f"{path.name} missing seeded persona {full_name!r}"
        for role in expected_roles:
            assert role in text, f"{path.name} missing seeded role code {role!r}"
        assert "Wave 2" in text and "Turnaround Scheduler" in text, (
            f"{path.name} should clarify Wave 2 deferred execution roles"
        )


def test_offline_bundled_fonts_and_landing_assets() -> None:
    """Landing page, Twin workspace, and companion HTML guides must run 100% offline with wired local fonts and assets."""
    twin_index = REPO_ROOT / "apps" / "twin" / "frontend" / "index.html"
    twin_css = REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "styles.css"
    external_font_re = re.compile(r"(?:fonts\.googleapis\.com|fonts\.gstatic\.com|url\(\s*[\"']?https?://)", re.IGNORECASE)
    external_link_re = re.compile(r"<link[^>]+href=[\"']https?://", re.IGNORECASE)
    external_img_re = re.compile(r"<img[^>]+src=[\"']https?://", re.IGNORECASE)

    for html_path in (LANDING_HTML, twin_index, WALKTHROUGH_HTML, WORKBOOK_HTML, RUNBOOK_HTML):
        text = _read_lf_text(html_path)
        assert not external_font_re.search(text), f"{html_path.name} must not load external font URLs"
        assert not external_link_re.search(text), f"{html_path.name} must not depend on external <link> stylesheets"
        assert not external_img_re.search(text), f"{html_path.name} must not depend on external <img> URLs"

    landing_text = _read_lf_text(LANDING_HTML)
    assert "@font-face" in landing_text and 'url("/assets/fonts/hanken-grotesk-var.woff2")' in landing_text

    for guide_path in (WALKTHROUGH_HTML, WORKBOOK_HTML, RUNBOOK_HTML):
        guide_text = _read_lf_text(guide_path)
        assert "@font-face" in guide_text
        assert 'url("/assets/fonts/hanken-grotesk-var.woff2")' in guide_text, f"{guide_path.name} missing Hanken Grotesk @font-face"
        assert 'url("/assets/fonts/jetbrains-mono-var.woff2")' in guide_text, f"{guide_path.name} missing JetBrains Mono @font-face"

    twin_css_text = _read_lf_text(twin_css)
    assert not external_font_re.search(twin_css_text), "Twin styles.css must not load external font URLs"
    assert 'url("./fonts/hanken-grotesk-var.woff2")' in twin_css_text
    assert 'url("./fonts/jetbrains-mono-var.woff2")' in twin_css_text

    impactweb_index = REPO_ROOT / "apps" / "impactweb" / "frontend" / "index.html"
    impactweb_css = REPO_ROOT / "apps" / "impactweb" / "frontend" / "src" / "styles.css"
    iw_index_text = _read_lf_text(impactweb_index)
    assert not external_font_re.search(iw_index_text), "IMPACT Web index.html must not load external font URLs"
    iw_css_text = _read_lf_text(impactweb_css)
    assert not external_font_re.search(iw_css_text), "IMPACT Web styles.css must not load external font URLs"
    assert 'url("./fonts/hanken-grotesk-var.woff2")' in iw_css_text
    assert 'url("./fonts/jetbrains-mono-var.woff2")' in iw_css_text

    for font_name in ("hanken-grotesk-var.woff2", "jetbrains-mono-var.woff2"):
        caddy_font = REPO_ROOT / "deploy" / "caddy" / "assets" / "fonts" / font_name
        twin_font = REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "fonts" / font_name
        iw_font = REPO_ROOT / "apps" / "impactweb" / "frontend" / "src" / "fonts" / font_name
        assert caddy_font.is_file() and caddy_font.stat().st_size > 10_000, f"Missing Caddy font {caddy_font}"
        assert twin_font.is_file() and twin_font.stat().st_size > 10_000, f"Missing Twin font {twin_font}"
        assert iw_font.is_file() and iw_font.stat().st_size > 10_000, f"Missing IMPACT Web font {iw_font}"
        assert caddy_font.read_bytes() == twin_font.read_bytes(), f"Font mismatch between Caddy and Twin for {font_name}"
        assert caddy_font.read_bytes() == iw_font.read_bytes(), f"Font mismatch between Caddy and IMPACT Web for {font_name}"

    for shot_name in (
        "unit5a-map.png",
        "unit5a-map-bay.png",
        "unit5a-plot-plan.png",
        "unit5a-pid-envelope.png",
        "unit5a-relate-graph.png",
        "unit5a-clusters-cutline.png",
    ):
        shot_path = REPO_ROOT / "deploy" / "caddy" / "assets" / "shots" / shot_name
        assert shot_path.is_file() and shot_path.stat().st_size > 20_000, f"Missing landing capture {shot_path}"
        assert f"/assets/shots/{shot_name}" in landing_text

    for compose_file in (COMPOSE_YML, COMPOSE_LOCAL_YML):
        txt = _read_lf_text(compose_file)
        assert "./deploy/caddy/assets:/srv/landing/assets:ro" in txt, (
            f"{compose_file.name} must mount ./deploy/caddy/assets into Caddy /srv/landing/assets"
        )

    for caddy_path in (REPO_ROOT / "deploy" / "caddy" / "Caddyfile", REPO_ROOT / "deploy" / "caddy" / "Caddyfile.laptop"):
        caddy_txt = _read_lf_text(caddy_path)
        assert 'Cache-Control "no-cache, must-revalidate"' in caddy_txt, (
            f"{caddy_path.name} must set no-cache on HTML files so browsers never stay on stale builds"
        )

    for guide_path in (WALKTHROUGH_HTML, WORKBOOK_HTML, RUNBOOK_HTML):
        guide_txt = _read_lf_text(guide_path)
        assert 'class="home-btn" href="/"' in guide_txt, f"{guide_path.name} must show an always-visible Home button"

    twin_app_tsx = _read_lf_text(REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "App.tsx")
    iw_app_tsx = _read_lf_text(REPO_ROOT / "apps" / "impactweb" / "frontend" / "src" / "App.tsx")
    assert 'className="header-link home-nav-btn" href="/"' in twin_app_tsx, "Twin topbar must include a visible Home button"
    assert 'className="masthead-btn masthead-home-btn" href="/"' in iw_app_tsx, "IMPACT Web masthead must include a visible Home button"


def test_landing_page_examples_and_cutline_curve_match_backend(tmp_path: Path) -> None:
    """Every WR example and cut-line slider point on deploy/caddy/index.html must match the real Twin backend."""
    from impactweb.app import create_app as create_iw_app
    from twin.app import create_app as create_twin_app
    from twin.clients import CmmsClient, ImpactWebClient

    landing = _read_lf_text(LANDING_HTML)
    wrs = {
        w["request_id"]: w
        for w in json.loads((REPO_ROOT / "data" / "scenario" / "work-requests.json").read_text(encoding="utf-8"))[
            "work_requests"
        ]
    }
    wr147 = wrs["WR-5A-0147"]
    assert f'Estimate · {wr147["estimate_hours"]:,} h · ${wr147["estimate_cost_usd"]:,}' in landing
    for rid in ("WR-5A-0147", "WR-5A-0015", "WR-5A-0053"):
        eq_text = wrs[rid]["equipment_text"]
        sg_label = wrs[rid]["source_group"].replace("_", " ").title()
        assert f'<span class="frag-req">{rid} · {sg_label}</span>' in landing, (
            f"Landing hero preview must show exact source_group label {sg_label!r} for {rid}"
        )
        assert f'<span class="frag-raw">"{eq_text}"</span>' in landing, (
            f"Landing hero preview must quote exact seeded equipment_text {eq_text!r} for {rid}"
        )

    iw_app = create_iw_app(
        database_url=f"sqlite:///{(tmp_path / 'iw_landing_curve.db').as_posix()}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="local",
        twin_sync_token="sync-tok-landing",
    )
    iw_tc = TestClient(iw_app)
    iw_cli = ImpactWebClient(base_url="http://testserver", sync_token="sync-tok-landing", http_client=iw_tc)
    cmms_cli = CmmsClient(base_url="http://testserver", sync_token="sync-tok-landing", http_client=iw_tc)
    twin_app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        impactweb_client=iw_cli,
        cmms_client=cmms_cli,
        auth_mode="local",
    )
    tc = TestClient(twin_app)
    assert tc.post("/api/v1/sync?exercise_id=EX-DEMO").status_code == 200

    points = re.search(r'<script type="application/json" id="budget-points">(.*?)</script>', landing, re.S)
    assert points, "Missing the frozen example budget data"
    curve = json.loads(points.group(1))
    assert set(curve) == {str(i) for i in range(10, 25)}
    for millions in range(10, 25):
        budget = millions * 1_000_000
        res = tc.post("/api/v1/cut-line/evaluate", json={"exercise_id": "EX-DEMO", "budget_usd": budget})
        assert res.status_code == 200
        d = res.json()
        point = curve[str(millions)]
        assert point == {
            "jobs": d["above_count"], "below": d["below_count"],
            "cost": d["above_cost_usd"], "hours": d["above_total_hours"],
            "over": sum(b["severity"] == "over_capacity" for b in d["craft_bottlenecks"]),
        }
        assert curve["10"]["cost"] == d["mandatory_cost_usd"]
        assert (point["cost"] <= budget) == d["feasible"]
        assert 200 - point["jobs"] == d["below_count"]
        assert max(0, point["cost"] - budget) == d["shortfall_usd"]
    for text in ("$15,932,660", "$21,965,120", "93,284 h", "6 crafts over capacity", "80 below the cut",
                 'id="cutline-jobs">120<', 'id="cutline-status">', 'value="22"', 'min="10"', 'max="24"'):
        assert text in landing, text


def test_guides_keep_readiness_advisory_and_column_estimates_conditional():
    for name in ("walkthrough", "workbook"):
        for suffix in ("md", "html"):
            guide = _read_lf_text(REPO_ROOT / "docs" / f"{name}.{suffix}")
            for criterion in ("95% tag matching", "shutdown work", "designated repair requests",
                              "T-18 IFC drawings", "duplicate pairs and shared bundles"):
                assert criterion in guide, (name, suffix, criterion)
            assert "IMPACT Web can freeze a list while readiness checks remain open" in guide
            assert "confirmed tray work" in guide
            assert "enter hours, cost and schedule impact" in guide
            assert "and DRB sign-off before freeze" not in guide


def test_home_opens_the_same_equipment_and_decision_without_claiming_a_result():
    from html import unescape
    from urllib.parse import parse_qsl, urlsplit

    landing = _read_lf_text(LANDING_HTML)
    for claim in ("Live Twin resolution preview", "Feasible", "top quartile", "approved savings",
                  "bay.glb", "bay.svg", "runbook.html"):
        assert claim.casefold() not in landing.casefold()
    assert "Worked example" in landing
    map_link = re.search(r'<a href="([^"]+)" aria-label="Inspect E-5101C on the plot plan"', landing)
    assert map_link and dict(parse_qsl(urlsplit(unescape(map_link[1])).query)) == {
        "view": "plot", "tag": "E-5101C", "request": "WR-5A-0171", "panel": "scope",
        "shift": "24", "month": "T-0", "exercise": "EX-DEMO",
    }
    links = [dict(parse_qsl(urlsplit(unescape(url)).query)) for url in re.findall(r'href="(/twin/[^"]*)"', landing)]
    for panel, shell, wr, shift in (("scope", "C", "0171", "24"), ("shift", "C", "0171", "24"),
                                   ("pack", "B", "0147", "25")):
        assert {"tag": "E-5101" + shell, "request": "WR-5A-" + wr, "panel": panel,
                "shift": shift, "view": "plot", "exercise": "EX-DEMO", "month": "T-0"} in links
    for wr in ("0147", "0015", "0053"):
        assert {"exercise": "EX-DEMO", "request": "WR-5A-" + wr} in links


def test_presenter_guides_keep_the_three_planning_decisions_and_their_limits():
    for path in USER_GUIDE_FILES:
        text = _read_lf_text(path)
        for token in ("E-5101C", "WR-5A-0171", "TR-510-03", "WR-5A-0016", "April 1, 2028",
                      "Leave space open", "Refill to budget", "4,932", "93,284", "93,464", "$21,965,120",
                      "$1,187,600", "six crafts", "12 candidates", "13 candidates", "9 pairs", "6 plus 3",
                      "24, 26 and 28", "25 and 27", "3D bay", "510-D", "May 14", "May 17", "T-3",
                      "ACT-2025-04", "320", "590", "IRIS", "WR-5A-0147", "146", "147", "420",
                      "Identified", "Estimated", "Approved", "Realized",
                      "Ask the Twin", "Show sources", "Brief the turnaround manager", "Ask (no AI)", "Ask external AI",
                      "How many direct hours there?", "26,464", "Start over", "ACT-5A-140", "PTW-5A-001",
                      "shift 58", "both rotations", "Crews and dependencies"):
            assert token in text, f"{path.name} lacks {token!r}"
        for obsolete in ("top quartile", "top-quartile", "schema-slot-only",
                         "hours avoided", "credited savings", "Duplicate pairs (12)",
                         "confirmed_shared_hours_saved", "Infeasible", "Feasible", "Wave 2 slots"):
            assert obsolete.casefold() not in text.casefold(), (path.name, obsolete)
        if path.suffix == ".html":
            for panel in ("scope", "shift", "pack"):
                assert f"&amp;panel={panel}" in text
    readme = _read_lf_text(REPO_ROOT / "README.md")
    assert "reserved as null schema slots only" not in readme and "quartile bands" not in readme
    assert "93,284" in readme and "T-3" in readme and "3D bay" in readme
    assert "Ask the Twin" in readme and "TWIN_PLANNING_AI_ONLY" in readme


def _normalize_guide_text(body: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html_lib.unescape(body))
    text = re.sub(r"[`*_]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _find_stale_ask_labels(body: str) -> list[str]:
    text = _normalize_guide_text(body)
    folded = text.casefold()
    found = [s for s in ("ask ai (ad-hoc cypher)", "ask ai (in place)", "ask with ai") if s in folded]
    if re.search(r"\bask\s+ai\b", folded):
        found.append("ask ai")
    return found


def test_guide_names_the_visible_query_button_and_its_accessible_label():
    for file in (WALKTHROUGH_MD, WORKBOOK_MD, WALKTHROUGH_HTML, WORKBOOK_HTML, REPO_ROOT / "README.md", REPO_ROOT / "docs" / "question-reader.md"):
        body = _read_lf_text(file)
        stale = _find_stale_ask_labels(body)
        assert not stale, f"{file.name} still contains stale label(s): {stale}"
        if file in (WALKTHROUGH_MD, WORKBOOK_MD, WALKTHROUGH_HTML, WORKBOOK_HTML):
            norm = _normalize_guide_text(body)
            assert "Ask this page" in norm and "Query graph" in norm


@pytest.mark.parametrize(
    "sample",
    [
        "Click Ask\nAI now",
        "Try _Ask AI_ here",
        "Use __Ask AI__ here",
        "try ask with ai",
        "<span>Ask</span><span>AI</span>",
        "Old Ask AI (Ad-Hoc Cypher) label",
        "Old Ask AI (in place) label",
    ],
)
def test_stale_ask_label_detector_catches_obfuscated_forms(sample: str):
    assert _find_stale_ask_labels(sample), f"Detector missed stale label in {sample!r}"


def _is_shot_anchor(href: str) -> bool:
    import posixpath
    from urllib.parse import unquote, urlsplit

    norm = posixpath.normpath(unquote(urlsplit(href.strip()).path).lstrip("/"))
    return norm == "assets/shots" or norm.startswith("assets/shots/")


def _assert_gallery_links(html_text: str) -> None:
    """Validate <div class="gallery"> figures, image src, live /twin/ URLs, and aria-labels."""
    from html.parser import HTMLParser
    from urllib.parse import parse_qsl, urlsplit

    expected = {
        "plot": (
            "/assets/shots/unit5a-plot-plan.png",
            {"exercise": "EX-DEMO", "view": "plot"},
            "Open the live plot plan in the Digital Twin",
        ),
        "pid": (
            "/assets/shots/unit5a-pid-envelope.png",
            {"exercise": "EX-DEMO", "view": "pid", "tag": "E-5101B", "sheet": "510-PID-002"},
            "Open the live P&ID for E-5101B on sheet 510-PID-002 in the Digital Twin",
        ),
        "graph": (
            "/assets/shots/unit5a-relate-graph.png",
            {"exercise": "EX-DEMO", "view": "graph", "tag": "E-5101B"},
            "Open the live plant graph for E-5101B in the Digital Twin",
        ),
        "clusters": (
            "/assets/shots/unit5a-clusters-cutline.png",
            {"exercise": "EX-DEMO", "view": "clusters"},
            "Open the live clusters and cut line view in the Digital Twin",
        ),
    }

    class _GalleryParser(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.gallery_count = 0
            self.gallery_depth = 0
            self.current_figure: dict[str, object] | None = None
            self.current_anchor: dict[str, object] | None = None
            self.in_caption = False
            self.figures: list[dict[str, object]] = []
            self.shot_anchors: list[str] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            ad: dict[str, str] = {}
            for k, v in attrs:
                assert k not in ad, f"Duplicate attribute {k!r} on <{tag}>"
                ad[k] = v or ""
            classes = ad.get("class", "").split()
            if tag == "a" and _is_shot_anchor(ad.get("href", "")):
                self.shot_anchors.append(ad["href"])
            if self.gallery_depth > 0:
                if tag == "div":
                    self.gallery_depth += 1
                elif tag == "figure":
                    assert self.current_figure is None, "Nested <figure> inside gallery"
                    self.current_figure = {"id": ad.get("id", ""), "anchors": []}
                elif tag == "img":
                    assert self.current_figure is not None and self.current_anchor is not None, (
                        "Unwrapped <img> inside gallery"
                    )
                    assert not self.in_caption, f"<img> must not sit inside <figcaption> in #{self.current_figure['id']}"
                    self.current_anchor["img_src"] = ad.get("src", "")
                elif tag == "figcaption":
                    assert self.current_figure is not None, "<figcaption> outside <figure>"
                    assert self.current_anchor is None, f"Unclosed <a> before <figcaption> in #{self.current_figure['id']}"
                    assert not self.in_caption, f"Nested <figcaption> in #{self.current_figure['id']}"
                    self.in_caption = True
                elif tag == "a":
                    assert self.current_figure is not None, "Unexpected <a> inside gallery outside <figure>"
                    assert self.current_anchor is None, f"Nested <a> inside figure #{self.current_figure['id']}"
                    self.current_anchor = {
                        "href": ad.get("href", ""),
                        "aria_label": ad.get("aria-label"),
                        "classes": classes,
                        "in_caption": self.in_caption,
                        "img_src": None,
                    }
            elif tag == "div" and "gallery" in classes:
                self.gallery_count += 1
                self.gallery_depth = 1

        def handle_endtag(self, tag: str) -> None:
            if self.gallery_depth == 0:
                return
            if tag == "a" and self.current_anchor is not None and self.current_figure is not None:
                anchors = self.current_figure["anchors"]
                assert isinstance(anchors, list)
                anchors.append(self.current_anchor)
                self.current_anchor = None
            elif tag == "figcaption" and self.current_figure is not None:
                assert self.in_caption, f"Unexpected </figcaption> in #{self.current_figure['id']}"
                assert self.current_anchor is None, f"Unclosed <a> before </figcaption> in #{self.current_figure['id']}"
                self.in_caption = False
            elif tag == "figure" and self.current_figure is not None:
                assert self.current_anchor is None, f"Unclosed <a> before </figure> in #{self.current_figure['id']}"
                assert not self.in_caption, f"Unclosed <figcaption> before </figure> in #{self.current_figure['id']}"
                self.figures.append(self.current_figure)
                self.current_figure = None
            elif tag == "div":
                self.gallery_depth -= 1
                if self.gallery_depth == 0:
                    assert self.current_figure is None, "Unclosed <figure> before gallery </div>"

    parser = _GalleryParser()
    parser.feed(html_text)
    parser.close()
    assert parser.gallery_count == 1, f'Expected exactly one <div class="gallery">, got {parser.gallery_count}'
    assert parser.gallery_depth == 0, 'Unclosed <div class="gallery">'
    assert parser.shot_anchors == [], f"Unexpected static screenshot anchor(s): {parser.shot_anchors}"
    assert [fig["id"] for fig in parser.figures] == list(expected.keys())

    for fig in parser.figures:
        fig_id = str(fig["id"])
        exp_src, exp_query, exp_label = expected[fig_id]
        anchors = fig["anchors"]
        assert isinstance(anchors, list)
        img_anchors = [a for a in anchors if a["img_src"] is not None and not a["in_caption"]]
        cap_anchors = [a for a in anchors if a["in_caption"] and "text-link" in a["classes"] and a["img_src"] is None]
        assert len(img_anchors) == 1, f"Figure #{fig_id} must have exactly one image anchor"
        assert len(cap_anchors) == 1, f"Figure #{fig_id} must have exactly one caption .text-link anchor"
        assert len(anchors) == 2, f"Figure #{fig_id} must contain no extra anchors"

        img_a, cap_a = img_anchors[0], cap_anchors[0]
        assert img_a["img_src"] == exp_src, f"Figure #{fig_id} img src {img_a['img_src']!r} != {exp_src!r}"
        assert img_a["aria_label"] == exp_label, f"Figure #{fig_id} aria-label {img_a['aria_label']!r} != {exp_label!r}"
        for role_name, anchor in (("image", img_a), ("caption", cap_a)):
            parts = urlsplit(str(anchor["href"]))
            assert parts.scheme == "" and parts.netloc == "" and parts.path == "/twin/" and parts.fragment == "", (
                f"Figure #{fig_id} {role_name} link must point cleanly to /twin/, got {anchor['href']!r}"
            )
            pairs = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True)
            keys = [k for k, _ in pairs]
            assert len(keys) == len(set(keys)), f"Duplicate query key in #{fig_id} {role_name} link: {parts.query!r}"
            assert dict(pairs) == exp_query, f"Figure #{fig_id} {role_name} query {parts.query!r} != {exp_query!r}"


def test_landing_gallery_images_link_to_live_twin_views():
    """Every workspace gallery image on the home page must open the pinned live Twin view with a matching aria-label."""
    _assert_gallery_links(_read_lf_text(LANDING_HTML))


def test_gallery_validator_rejects_malformed_markup():
    """Negative cases proving _assert_gallery_links catches realistic markup and URL regressions."""
    import pytest

    base = _read_lf_text(LANDING_HTML)
    cases = [
        ("duplicate href", "Duplicate attribute 'href'", base.replace(
            'href="/twin/?exercise=EX-DEMO&amp;view=plot"',
            'href="/assets/shots/unit5a-plot-plan.png" href="/twin/?exercise=EX-DEMO&amp;view=plot"',
            1,
        )),
        ("relative shot anchor", "Unexpected static screenshot anchor", base.replace(
            'href="/twin/?exercise=EX-DEMO&amp;view=plot"',
            'href="./assets/shots/unit5a-plot-plan.png"',
            1,
        )),
        ("percent-encoded shot anchor", "Unexpected static screenshot anchor", base.replace(
            'href="/twin/?exercise=EX-DEMO&amp;view=plot"',
            'href="/%61ssets/shots/unit5a-plot-plan.png"',
            1,
        )),
        ("duplicate query key", "Duplicate query key", base.replace(
            'view=pid&amp;tag=E-5101B&amp;sheet=510-PID-002',
            'view=pid&amp;tag=E-5101A&amp;tag=E-5101B&amp;sheet=510-PID-002',
            1,
        )),
        ("url fragment", "must point cleanly to /twin/", base.replace(
            'href="/twin/?exercise=EX-DEMO&amp;view=plot"',
            'href="/twin/?exercise=EX-DEMO&amp;view=plot#top"',
            1,
        )),
        ("unclosed anchor into figcaption", "Unclosed <a> before <figcaption>", base.replace("</a>\n            <figcaption", "\n            <figcaption", 1)),
        ("swapped screenshot src", "img src", base.replace("unit5a-pid-envelope.png", "unit5a-relate-graph.png", 1)),
        ("stale aria-label", "aria-label", base.replace("Open the live plot plan in the Digital Twin", "Enlarge the plot plan screenshot")),
        ("unwrapped img", "Unwrapped <img>", base.replace(
            '<a href="/twin/?exercise=EX-DEMO&amp;view=plot" aria-label="Open the live plot plan in the Digital Twin">',
            "",
            1,
        ).replace("</a>\n            <figcaption", "\n            <figcaption", 1)),
    ]
    for name, expected_err, mutated in cases:
        with pytest.raises((AssertionError, ValueError), match=expected_err):
            _assert_gallery_links(mutated)
