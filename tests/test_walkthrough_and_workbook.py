"""Validation and behavioral checks for the System Walkthrough Guide and Day-in-the-Life Workbook."""

from __future__ import annotations

import html as html_lib
import json
import re
import sys
from pathlib import Path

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


def test_homepage_and_walkthrough_cover_ppc_physics_and_formal_verification() -> None:
    """Homepage (story-first + collapsible equations) and Walkthrough match canonical scenario data and verification specs."""
    basis = json.loads((REPO_ROOT / "data" / "scenario" / "process-basis.json").read_text(encoding="utf-8"))
    scfg = json.loads((REPO_ROOT / "data" / "scenario" / "scenario-config.json").read_text(encoding="utf-8"))
    eq_master = json.loads((REPO_ROOT / "data" / "scenario" / "equipment-master.json").read_text(encoding="utf-8"))
    envelopes_data = json.loads((REPO_ROOT / "data" / "scenario" / "isolation-envelopes.json").read_text(encoding="utf-8"))
    work_reqs = json.loads((REPO_ROOT / "data" / "scenario" / "work-requests.json").read_text(encoding="utf-8"))[
        "work_requests"
    ]
    cat = basis["catalyst_aging"]
    lpo = basis["lpo_economics"]
    feed = basis["feed"]
    h2 = basis["hydrogen"]
    ulsd = basis["products"]["ulsd"]
    sru_unit = basis["products"]["sour_offgas"]["sru_unit"]
    budget_m = f"${scfg['budget_target_usd'] // 1_000_000}M"
    # Extract the numeric ULSD sulfur ceiling (15 ppmw) directly from scenario-config battery limits
    spec_m = re.search(r"(\d+\s*ppmw)", scfg["battery_limits"]["product_sink"])
    assert spec_m is not None
    ulsd_spec_ppmw = spec_m.group(1)

    landing = _read_lf_text(LANDING_HTML)
    assert "\u2014" not in landing and "\u2013" not in landing
    assert "<details" in landing and "Governing equations" in landing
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

    # Verify numbers directly against process-basis.json, scenario-config.json, and real files in specs/
    assert (REPO_ROOT / "specs" / "worklist.qnt").is_file()
    assert (REPO_ROOT / "specs" / "shapes.ttl").is_file()
    shared_tokens = (
        "Pearland Petroleum Corporation (PPC)",
        cat["model_id"],
        f"{cat['current_wabt_c']} C",
        f"{cat['eor_wabt_c']} C",
        f"{cat['sor_wabt_c']} C",
        f"{cat['current_run_hours']:,}",
        f"{int(feed['rate_bbl_day']):,} BPSD",
        f"{int(feed['capacity_bbl_day']):,} BPSD",
        f"{int(round(feed['sr_wt_fraction'] * 100))} wt%",
        f"{int(round(feed['lco_wt_fraction'] * 100))} wt%",
        f"{h2['c_h2_sr_wt_fraction']:.4f}",
        f"{h2['c_h2_lco_wt_fraction']:.4f}",
        f"{ulsd['sulfur_ppmw']} ppmw",
        ulsd_spec_ppmw,
        "Unit 6 SMR",
        sru_unit,
        f"${lpo['ppc_lp_lpo_usd_per_day']:,}/day",
        f"${lpo['ppc_lp_baseline_margin_usd_day']:,}/day",
        f"${lpo['ppc_lp_u5a_outage_margin_usd_day']:,}/day",
        "EQ-02",
        "EQ-07",
        "Pyomo + HiGHS",
        "Quint",
        "Apalache",
        "Model-checks workflow invariants",
        "SHACL",
        "pyshacl",
        "pyDEXPI",
        "On every twin load",
        "Python graph checks verify closed isolation envelopes",
        "reloads generated sheets on write",
        "round-trip checks in CI",
        "Hypothesis",
        "Bend 2 / Lean",
        "stays off the build path",
        "single shared-setup cluster cost rule",
        "Perry's Chemical Engineers' Handbook",
        "Petroleum Refining: Technology and Economics",
        "Ch. 16",
        "Petroleum Refinery Process Economics",
        "Synthetic PPC aging parameterization",
        "EPA 40 CFR Part 1090",
        "https://quint-lang.org/",
        "https://www.w3.org/TR/shacl/",
        "https://dexpi.org/",
    )
    wm3_patterns = (
        rf"base rate `?{re.escape(str(cat['base_aging_c_per_1000h']))} C`? per 1,000 hours",
        rf"reference sulfur `?{re.escape(str(cat['ref_sulfur_wt_pct']))} wt%`?",
        rf"sulfur sensitivity `?{re.escape(str(cat['sulfur_sensitivity']))}`?",
    )
    for path in (LANDING_HTML, WALKTHROUGH_MD, WALKTHROUGH_HTML):
        text = _read_lf_text(path)
        missing = [tok for tok in shared_tokens if tok not in text]
        assert not missing, f"{path.name} missing PPC physics/verification tokens: {missing}"
        for pat in wm3_patterns:
            assert re.search(pat, text), f"{path.name} missing stored WM-3 parameter pattern: {pat}"
        assert "Formally proves" not in text, f"{path.name} must describe Quint as bounded model checking, not a proof"
        assert "continuous formal verification" not in text, f"{path.name} must not overstate CI model-checker wiring"
        assert "schemas on every load" not in text, f"{path.name} must not claim DEXPI round-trip checks run on every load"
        assert "on build and in CI" not in text, f"{path.name} must not claim DEXPI XSD/byte round-trip runs during sheet build"
        assert "cluster cost proof):" not in text, f"{path.name} must separate off-path Bend 2 spike from CI Hypothesis checks"
        assert "Ch. 9" not in text, f"{path.name} must not attribute synthetic WM-3 catalyst aging to Gary Ch. 9"
        assert "1.0 to 5.0" not in text and "`1.0` to `5.0" not in text, (
            f"{path.name} must not state an unstored deactivation rate band not present in process-basis.json"
        )
        for url in ("https://www.ecfr.gov/", "https://www.pyomo.org/", "https://highs.dev/"):
            assert url not in text, f"{path.name} should keep equation sources as plain-text citations without link clutter: {url}"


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
        "Ask AI (Ad-Hoc Cypher)",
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
        "Ask AI (Ad-Hoc Cypher)",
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
    eq_data = json.loads((REPO_ROOT / "data" / "scenario" / "equipment-master.json").read_text(encoding="utf-8"))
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
        for nav_href in ('href="/"', 'href="/impactweb/"', 'href="/twin/"', 'href="/walkthrough.html"', 'href="/workbook.html"', 'href="/runbook.html"'):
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
            for route, marker in (
                ("/walkthrough.html", "System Walkthrough Guide"),
                ("/workbook.html", "Day-in-the-Life Interactive Workbook"),
                ("/runbook.html", "Operator runbook"),
            ):
                resp = client.get(route)
                assert resp.status_code == 200, f"{app_name} direct origin failed on {route}: {resp.status_code}"
                assert marker in resp.text, f"{app_name} {route} missing expected heading {marker!r}"

    landing = _read_lf_text(LANDING_HTML)
    for href in ("/impactweb/", "/twin/", "/walkthrough.html", "/workbook.html", "/runbook.html"):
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
