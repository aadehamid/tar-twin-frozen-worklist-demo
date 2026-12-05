"""Tests for unified Dark/Light theme persistence, readability tokens, and clear-writing hygiene."""

from __future__ import annotations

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


def test_all_six_pages_share_zero_flash_dark_default_theme_script() -> None:
    for path in HTML_ENTRYPOINTS:
        text = path.read_text(encoding="utf-8")
        assert 'localStorage.getItem("tar5a_theme")' in text, f"{path} missing shared tar5a_theme key"
        assert 'dataset.theme' in text, f"{path} missing pre-paint data-theme initialization"
        assert '"dark"' in text and '"light"' in text, f"{path} missing dark/light theme values"
        assert "fonts.googleapis.com" not in text, f"{path} must not depend on external Google Fonts"


def test_all_pages_expose_both_theme_palettes_and_toggle_controls() -> None:
    landing = (REPO_ROOT / "deploy" / "caddy" / "index.html").read_text(encoding="utf-8")
    assert ':root[data-theme="light"]' in landing
    assert 'id="suite-theme-toggle"' in landing

    twin_css = (REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "styles.css").read_text(encoding="utf-8")
    twin_app = (REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert ':root[data-theme="dark"]' in twin_css and ':root[data-theme="light"]' in twin_css
    assert "useSuiteTheme" in twin_app and "theme-toggle-btn" in twin_app

    iw_css = (REPO_ROOT / "apps" / "impactweb" / "frontend" / "src" / "styles.css").read_text(encoding="utf-8")
    iw_app = (REPO_ROOT / "apps" / "impactweb" / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert ':root[data-theme="dark"]' in iw_css and ':root[data-theme="light"]' in iw_css
    assert "useSuiteTheme" in iw_app and "theme-toggle-btn" in iw_app

    for guide in GUIDE_FILES:
        text = guide.read_text(encoding="utf-8")
        assert ':root[data-theme="dark"]' in text, f"{guide} missing dark-mode tokens"
        assert "@media print" in text, f"{guide} missing print-light override"
        assert 'id="suite-theme-toggle"' in text, f"{guide} missing theme toggle button"
        assert "background: #e6e8eb" not in text, f"{guide} has hardcoded light table header background"


def test_updated_ui_copy_has_zero_em_or_en_dashes() -> None:
    ui_files = [
        REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "classification.ts",
        REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "theme.ts",
        REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "GraphNodeInspector.tsx",
        REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "SideQuestionsPanel.tsx",
        REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "MatchingLabView.tsx",
        REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "MappingTraceView.tsx",
        REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "MatchReviewView.tsx",
        REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "PlotPlanView.tsx",
        REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "PidViewer.tsx",
        REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "ClustersCutLineView.tsx",
        REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "BaselineKpisView.tsx",
        REPO_ROOT / "apps" / "impactweb" / "frontend" / "src" / "theme.ts",
    ]
    for path in ui_files:
        text = path.read_text(encoding="utf-8")
        assert "\u2014" not in text, f"{path} contains an em dash"
        assert "\u2013" not in text, f"{path} contains an en dash"
