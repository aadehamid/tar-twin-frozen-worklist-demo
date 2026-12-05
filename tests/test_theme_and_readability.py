"""Tests for unified Dark/Light theme persistence, readability tokens, lazy graph loading, UI helpers, and dash hygiene."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

HTML_ENTRYPOINTS = [
    REPO_ROOT / "deploy" / "caddy" / "index.html",
    REPO_ROOT / "apps" / "twin" / "frontend" / "index.html",
    REPO_ROOT / "apps" / "impactweb" / "frontend" / "index.html",
    REPO_ROOT / "docs" / "walkthrough.html",
    REPO_ROOT / "docs" / "workbook.html",
    REPO_ROOT / "docs" / "runbook.html",
]

GUIDE_FILES = [
    REPO_ROOT / "docs" / "walkthrough.html",
    REPO_ROOT / "docs" / "workbook.html",
    REPO_ROOT / "docs" / "runbook.html",
]

UI_SOURCE_DIRS = [
    REPO_ROOT / "apps" / "twin" / "frontend" / "src",
    REPO_ROOT / "apps" / "impactweb" / "frontend" / "src",
    REPO_ROOT / "deploy" / "caddy",
    REPO_ROOT / "docs",
]
UI_EXTRA_FILES = [
    REPO_ROOT / "apps" / "twin" / "frontend" / "index.html",
    REPO_ROOT / "apps" / "impactweb" / "frontend" / "index.html",
]
UI_SUFFIXES = {".ts", ".tsx", ".css", ".js", ".html"}


def test_all_six_pages_share_zero_flash_dark_default_theme_script() -> None:
    for path in HTML_ENTRYPOINTS:
        text = path.read_text(encoding="utf-8")
        assert 'localStorage.getItem("tar5a_theme")' in text, f"{path} missing shared tar5a_theme key"
        assert "dataset.theme" in text, f"{path} missing pre-paint data-theme initialization"
        assert re.search(r'\?\s*t\s*:\s*"dark"', text), f"{path} must fall back to dark theme by default"
        assert 'dataset.theme = "dark"' in text, f"{path} catch fallback must default to dark theme"
        # Pre-paint script must run in <head> before any <style> or stylesheet <link> so first paint never flashes
        script_pos = text.index('localStorage.getItem("tar5a_theme")')
        head_end = text.index("</head>")
        assert script_pos < head_end, f"{path} theme init script must live inside <head>"
        if "<style" in text:
            assert script_pos < text.index("<style"), f"{path} theme init script must precede <style>"
        assert "fonts.googleapis.com" not in text, f"{path} must not depend on external Google Fonts"


def test_all_pages_expose_both_theme_palettes_and_rendered_toggle_controls() -> None:
    landing = (REPO_ROOT / "deploy" / "caddy" / "index.html").read_text(encoding="utf-8")
    assert ':root[data-theme="light"]' in landing
    assert 'id="suite-theme-toggle"' in landing
    assert 'getElementById("suite-theme-toggle")' in landing
    assert 'addEventListener("click"' in landing

    twin_css = (REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "styles.css").read_text(encoding="utf-8")
    twin_app = (REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert ':root[data-theme="dark"]' in twin_css and ':root[data-theme="light"]' in twin_css
    assert re.search(r"const\s+\[theme,\s*toggleTheme\]\s*=\s*useSuiteTheme\(\)", twin_app), (
        "Twin App must invoke useSuiteTheme()"
    )
    assert re.search(r'className="[^"]*theme-toggle-btn[^"]*"[\s\S]{0,160}onClick=\{toggleTheme\}', twin_app), (
        "Twin App must render a theme-toggle-btn wired to toggleTheme"
    )
    # Prevent high-specificity generic light button hover from overriding dark NVL zoom controls
    assert ':root[data-theme="light"] button:not(' not in twin_css
    assert "--bg-hover:" in twin_css and "--bg-row-hover:" in twin_css
    assert "a.btn-subtle" in twin_css

    iw_css = (REPO_ROOT / "apps" / "impactweb" / "frontend" / "src" / "styles.css").read_text(encoding="utf-8")
    iw_app = (REPO_ROOT / "apps" / "impactweb" / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert ':root[data-theme="dark"]' in iw_css and ':root[data-theme="light"]' in iw_css
    assert re.search(r"\.twin-link\s*\{[^}]*color:\s*#18191b;", iw_css), (
        "IMPACT Web .twin-link must use dark ink (#18191b) on safety-orange (#ff4a1f) for WCAG AA contrast"
    )
    assert re.search(r"const\s+\[theme,\s*toggleTheme\]\s*=\s*useSuiteTheme\(\)", iw_app), (
        "IMPACT Web App must invoke useSuiteTheme()"
    )
    assert re.search(r'className="[^"]*theme-toggle-btn[^"]*"[\s\S]{0,160}onClick=\{toggleTheme\}', iw_app), (
        "IMPACT Web App must render a theme-toggle-btn wired to toggleTheme"
    )

    graph_panel = (REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "GraphPanel.tsx").read_text(encoding="utf-8")
    assert 'id="graph-node-picker"' in graph_panel, "GraphPanel must expose keyboard-accessible node-in-view picker"
    assert '<details className="tech-details" open>' in graph_panel, (
        "GraphPanel Cypher details must open by default for E2E and immediate query visibility"
    )

    for guide in GUIDE_FILES:
        text = guide.read_text(encoding="utf-8")
        assert re.search(r'@media\s+screen\s*\{\s*:root\[data-theme="dark"\]', text), (
            f"{guide} must scope dark theme tokens inside @media screen so print uses all light tokens"
        )
        assert 'id="suite-theme-toggle"' in text, f"{guide} missing theme toggle button"
        assert 'getElementById("suite-theme-toggle")' in text, f"{guide} toggle button missing JS lookup"
        assert re.search(r'getElementById\("suite-theme-toggle"\)[\s\S]{0,600}addEventListener\("click"', text), (
            f"{guide} toggle button missing click listener"
        )
        assert "background: #e6e8eb" not in text, f"{guide} has hardcoded light table header background"
        assert not re.search(r"background:\s*var\(--ink\);\s*color:\s*#eff0f1", text), (
            f"{guide} pairs background: var(--ink) with hardcoded light ink #eff0f1 (unreadable in dark mode)"
        )


def test_readability_body_type_scale_and_line_height() -> None:
    twin_css = (REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "styles.css").read_text(encoding="utf-8")
    iw_css = (REPO_ROOT / "apps" / "impactweb" / "frontend" / "src" / "styles.css").read_text(encoding="utf-8")

    twin_font = re.search(r"html,\s*body\s*\{[^}]*font-size:\s*(\d+)px;[^}]*line-height:\s*([0-9.]+);", twin_css)
    assert twin_font and int(twin_font.group(1)) >= 15 and float(twin_font.group(2)) >= 1.5, (
        "Twin body font-size must be >= 15px and line-height >= 1.5"
    )
    iw_font = re.search(r"body\s*\{[^}]*font-size:\s*(\d+)px;[^}]*line-height:\s*([0-9.]+);", iw_css)
    assert iw_font and int(iw_font.group(1)) >= 15 and float(iw_font.group(2)) >= 1.5, (
        "IMPACT Web body font-size must be >= 15px and line-height >= 1.5"
    )


def test_twin_lazy_loads_plant_graph_panel() -> None:
    twin_src = REPO_ROOT / "apps" / "twin" / "frontend" / "src"
    twin_app = (twin_src / "App.tsx").read_text(encoding="utf-8")
    assert re.search(r'React\.lazy\(\(\)\s*=>\s*import\("./components/GraphPanel"\)', twin_app), (
        "GraphPanel must be loaded through React.lazy"
    )
    assert "<React.Suspense" in twin_app and "<GraphPanel" in twin_app

    # Ensure NO file in Twin src statically imports/re-exports GraphPanel or imports @neo4j-nvl outside GraphPanel.tsx
    for path in sorted(twin_src.rglob("*")):
        if not path.is_file() or path.suffix not in {".ts", ".tsx"} or path.name == "GraphPanel.tsx":
            continue
        text = path.read_text(encoding="utf-8")
        assert not re.search(r'^\s*(?:import(?!\()|export)\s*[^;]*GraphPanel', text, re.MULTILINE), (
            f"{path} must not statically import or re-export GraphPanel"
        )
        for match in re.finditer(r'components/GraphPanel', text):
            prefix = text[max(0, match.start() - 16) : match.start()]
            assert "import(" in prefix, f"{path} references components/GraphPanel outside dynamic import()"
        assert "@neo4j-nvl" not in text, f"{path} must not import @neo4j-nvl outside GraphPanel.tsx"


def test_ui_classification_and_delta_helpers_runtime() -> None:
    """Exercise pure TS helpers directly in Node 22 for rejected targets, metric deltas, and lab shortcuts."""
    script = """
import * as m from "./apps/twin/frontend/src/classification.ts";
const out = {
  rejectedTarget: m.formatScopeTargetLabel({ match_status: "rejected", resolved_tag: null, proposal: { tag: "E-5101B" } }),
  resolvedTarget: m.formatScopeTargetLabel({ match_status: "accepted", resolved_tag: "C-5101", proposal: null }),
  proposedTarget: m.formatScopeTargetLabel({ match_status: "needs_review", resolved_tag: null, proposal: { tag: "E-5101B" } }),
  unmatchedTarget: m.formatScopeTargetLabel({ match_status: "needs_review", resolved_tag: null, proposal: null }),
  accPos: m.formatAccuracyDelta(0.95, 0.90),
  accNeg: m.formatAccuracyDelta(0.85, 0.90),
  accZero: m.formatAccuracyDelta(0.9001, 0.9002),
  brierTighterRounded: m.formatBrierDelta(0.1236, 0.1232),
  brierWider: m.formatBrierDelta(0.100, 0.120),
  brierCalibrated: m.formatBrierDelta(0.1001, 0.1002),
  examples: m.pickMatchingLabExamples([
    { request_id: "WR-REJ", match_method: "exact", classification_origin: "human_override", match_status: "rejected" },
    { request_id: "WR-EXACT", match_method: "exact", classification_origin: "deterministic_code", match_status: "accepted" },
    { request_id: "WR-ALIAS", match_method: "alias", classification_origin: "deterministic_code", match_status: "accepted" },
    { request_id: "WR-AI", match_method: "llm_decider", classification_origin: "ai_proposed", match_status: "needs_review" },
    { request_id: "WR-ABS", match_method: "none", classification_origin: "ai_abstained", match_status: "needs_review" },
  ]).map(e => ({ label: e.label, id: e.item.request_id })),
};
console.log(JSON.stringify(out));
"""
    proc = subprocess.run(
        ["node", "--experimental-strip-types", "--input-type=module", "-e", script],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    res = json.loads(proc.stdout)
    assert res["rejectedTarget"] == "Rejected"
    assert res["resolvedTarget"] == "C-5101"
    assert res["proposedTarget"] == "E-5101B"
    assert res["unmatchedTarget"] == "Unmatched"
    assert res["accPos"] == "+5.0 pp"
    assert res["accNeg"] == "-5.0 pp"
    assert res["accZero"] == "Parity"
    assert res["brierTighterRounded"] == "0.001 tighter"
    assert res["brierWider"] == "0.020 wider"
    assert res["brierCalibrated"] == "already calibrated"
    assert res["examples"] == [
        {"label": "Exact code", "id": "WR-EXACT"},
        {"label": "Alias rule", "id": "WR-ALIAS"},
        {"label": "AI proposal", "id": "WR-AI"},
        {"label": "AI abstained (no safe match)", "id": "WR-ABS"},
    ]


def test_all_ui_and_html_files_have_zero_em_or_en_dashes() -> None:
    checked = 0
    paths: list[Path] = list(UI_EXTRA_FILES)
    for root in UI_SOURCE_DIRS:
        for path in sorted(root.rglob("*")):
            if path.is_file() and path.suffix in UI_SUFFIXES:
                paths.append(path)
    for path in paths:
        checked += 1
        text = path.read_text(encoding="utf-8")
        assert "\u2014" not in text, f"{path} contains an em dash (U+2014)"
        assert "\u2013" not in text, f"{path} contains an en dash (U+2013)"
    assert checked >= 22, f"Expected to scan >= 22 UI/HTML files, only scanned {checked}"
