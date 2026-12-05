"""Tests for unified Dark/Light theme persistence, readability tokens, lazy graph loading, and dash hygiene."""

from __future__ import annotations

import re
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
UI_SUFFIXES = {".ts", ".tsx", ".css", ".js", ".html"}


def test_all_six_pages_share_zero_flash_dark_default_theme_script() -> None:
    for path in HTML_ENTRYPOINTS:
        text = path.read_text(encoding="utf-8")
        assert 'localStorage.getItem("tar5a_theme")' in text, f"{path} missing shared tar5a_theme key"
        assert "dataset.theme" in text, f"{path} missing pre-paint data-theme initialization"
        assert '"dark"' in text and '"light"' in text, f"{path} missing dark/light theme values"
        assert "fonts.googleapis.com" not in text, f"{path} must not depend on external Google Fonts"


def test_all_pages_expose_both_theme_palettes_and_rendered_toggle_controls() -> None:
    landing = (REPO_ROOT / "deploy" / "caddy" / "index.html").read_text(encoding="utf-8")
    assert ':root[data-theme="light"]' in landing
    assert 'id="suite-theme-toggle"' in landing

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
    assert re.search(r"const\s+\[theme,\s*toggleTheme\]\s*=\s*useSuiteTheme\(\)", iw_app), (
        "IMPACT Web App must invoke useSuiteTheme()"
    )
    assert re.search(r'className="[^"]*theme-toggle-btn[^"]*"[\s\S]{0,160}onClick=\{toggleTheme\}', iw_app), (
        "IMPACT Web App must render a theme-toggle-btn wired to toggleTheme"
    )

    for guide in GUIDE_FILES:
        text = guide.read_text(encoding="utf-8")
        assert re.search(r'@media\s+screen\s*\{\s*:root\[data-theme="dark"\]', text), (
            f"{guide} must scope dark theme tokens inside @media screen so print uses all light tokens"
        )
        assert 'id="suite-theme-toggle"' in text, f"{guide} missing theme toggle button"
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
    twin_app = (REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert 'import { GraphPanel } from "./components/GraphPanel"' not in twin_app, (
        "GraphPanel must not be eagerly imported into the initial Twin bundle"
    )
    assert re.search(r'React\.lazy\(\(\)\s*=>\s*import\("./components/GraphPanel"\)', twin_app), (
        "GraphPanel must be loaded through React.lazy"
    )
    assert "<React.Suspense" in twin_app and "<GraphPanel" in twin_app


def test_all_ui_and_html_files_have_zero_em_or_en_dashes() -> None:
    checked = 0
    for root in UI_SOURCE_DIRS:
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix not in UI_SUFFIXES:
                continue
            checked += 1
            text = path.read_text(encoding="utf-8")
            assert "\u2014" not in text, f"{path} contains an em dash (U+2014)"
            assert "\u2013" not in text, f"{path} contains an en dash (U+2013)"
    assert checked >= 20, f"Expected to scan >= 20 UI/HTML files, only scanned {checked}"
