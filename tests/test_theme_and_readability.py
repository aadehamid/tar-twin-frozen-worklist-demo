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


def _assert_html_theme_toggle_executes(path: Path) -> None:
    """Extract and execute the page's #suite-theme-toggle script in Node to prove real click + storage behavior."""
    text = path.read_text(encoding="utf-8")
    assert 'id="suite-theme-toggle"' in text, f"{path} missing #suite-theme-toggle element"
    m = re.search(
        r'(var\s+\w+\s*=\s*document\.getElementById\("suite-theme-toggle"\);[\s\S]*?syncThemeBtn\(\);)\s*\}\)\(\);',
        text,
    )
    assert m, f"{path} missing #suite-theme-toggle wiring block"
    snippet = m.group(1)
    harness = f"""
const listeners = {{}};
const winListeners = {{}};
const store = new Map();
const btnEl = {{
  textContent: "",
  attrs: {{}},
  setAttribute(k, v) {{ this.attrs[k] = v; }},
  addEventListener(ev, fn) {{ (listeners[ev] = listeners[ev] || []).push(fn); }},
}};
globalThis.document = {{
  documentElement: {{ dataset: {{ theme: "dark" }} }},
  getElementById(id) {{ return id === "suite-theme-toggle" ? btnEl : null; }},
}};
globalThis.window = {{
  addEventListener(ev, fn) {{ (winListeners[ev] = winListeners[ev] || []).push(fn); }},
}};
globalThis.localStorage = {{
  getItem(k) {{ return store.has(k) ? store.get(k) : null; }},
  setItem(k, v) {{ store.set(k, String(v)); }},
}};
{snippet}
if (btnEl.textContent !== "Light mode") throw new Error("Expected initial Light mode label, got " + btnEl.textContent);
if (!listeners.click || listeners.click.length === 0) throw new Error("No click listener bound to #suite-theme-toggle");
listeners.click.forEach(fn => fn());
if (document.documentElement.dataset.theme !== "light") throw new Error("Click did not toggle to light");
if (localStorage.getItem("tar5a_theme") !== "light") throw new Error("Click did not persist light");
if (btnEl.textContent !== "Dark mode") throw new Error("Label did not update to Dark mode");
listeners.click.forEach(fn => fn());
if (document.documentElement.dataset.theme !== "dark") throw new Error("Second click did not toggle back to dark");
if (localStorage.getItem("tar5a_theme") !== "dark") throw new Error("Second click did not persist dark");
if (!winListeners.storage || winListeners.storage.length === 0) throw new Error("No cross-tab storage listener");
winListeners.storage.forEach(fn => fn({{ key: "tar5a_theme", newValue: "light" }}));
if (document.documentElement.dataset.theme !== "light") throw new Error("Storage event did not sync theme");
"""
    proc = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
    assert proc.returncode == 0, f"{path} theme toggle execution failed: {proc.stderr or proc.stdout}"


def test_all_pages_expose_both_theme_palettes_and_rendered_toggle_controls() -> None:
    landing_path = REPO_ROOT / "deploy" / "caddy" / "index.html"
    landing = landing_path.read_text(encoding="utf-8")
    assert ':root[data-theme="light"]' in landing
    _assert_html_theme_toggle_executes(landing_path)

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
    assert "baseNvlData.metaById.get(preferredId) ?? null" in graph_panel, (
        "GraphPanel focal auto-select must wait for the exact target node rather than selecting stale previous nodes"
    )
    pid_viewer = (REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "PidViewer.tsx").read_text(encoding="utf-8")
    assert 'color: "#334155"' in pid_viewer, (
        "PidViewer loading text sits on light #f4f6f9 drawing paper in both themes and must keep dark #334155 ink"
    )

    for guide in GUIDE_FILES:
        text = guide.read_text(encoding="utf-8")
        assert re.search(r'@media\s+screen\s*\{\s*:root\[data-theme="dark"\]', text), (
            f"{guide} must scope dark theme tokens inside @media screen so print uses all light tokens"
        )
        _assert_html_theme_toggle_executes(guide)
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


def _parse_css_color(value: str) -> tuple[int, int, int, float]:
    value = value.strip()
    if value.startswith("#") and len(value) == 7:
        return (int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16), 1.0)
    m = re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([0-9.]+))?\s*\)", value)
    assert m, f"Unsupported color literal: {value}"
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), float(m.group(4)) if m.group(4) else 1.0)


def _blend_over(fg: tuple[int, int, int, float], bg: tuple[int, int, int]) -> tuple[int, int, int]:
    r, g, b, a = fg
    return (
        round(r * a + bg[0] * (1.0 - a)),
        round(g * a + bg[1] * (1.0 - a)),
        round(b * a + bg[2] * (1.0 - a)),
    )


def _wcag_ratio(c1: tuple[int, int, int], c2: tuple[int, int, int]) -> float:
    def lum(rgb: tuple[int, int, int]) -> float:
        ch = []
        for v in rgb:
            s = v / 255.0
            ch.append(s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4)
        return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]

    l1, l2 = lum(c1), lum(c2)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def _extract_vars(css: str, selector_pattern: str) -> dict[str, str]:
    m = re.search(selector_pattern + r"\s*\{([^}]*)\}", css, re.MULTILINE | re.DOTALL)
    assert m, f"Missing CSS block matching {selector_pattern}"
    return dict(re.findall(r"(--[a-zA-Z0-9-]+)\s*:\s*([^;]+);", m.group(1)))


def test_theme_token_contrast_meets_wcag_aa() -> None:
    """Compute real WCAG 2.1 contrast ratios (>= 4.5:1) for ink/badge pairs in both Dark and Light themes."""
    twin_css = (REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "styles.css").read_text(encoding="utf-8")
    twin_blocks = {
        "dark": _extract_vars(twin_css, r':root,\s*:root\[data-theme="dark"\]'),
        "light": _extract_vars(twin_css, r':root\[data-theme="light"\]'),
    }
    for mode, v in twin_blocks.items():
        canvas = _parse_css_color(v["--bg-canvas"])[:3]
        surface = _parse_css_color(v["--bg-surface"])[:3]
        for ink_var in ("--ink-primary", "--ink-secondary", "--ink-muted"):
            ink = _parse_css_color(v[ink_var])[:3]
            assert _wcag_ratio(ink, canvas) >= 4.5, f"Twin {mode} {ink_var} on --bg-canvas < 4.5"
            assert _wcag_ratio(ink, surface) >= 4.5, f"Twin {mode} {ink_var} on --bg-surface < 4.5"
        # Primary CTA button contrast
        cta_fg = _parse_css_color(v["--accent-brand-ink"])[:3]
        cta_bg = _parse_css_color(v["--accent-brand"])[:3]
        assert _wcag_ratio(cta_fg, cta_bg) >= 4.5, f"Twin {mode} primary CTA contrast < 4.5"
        # Semantic badge pairs over --bg-surface
        for fg_var, dim_var in (
            ("--accent-brand-text", "--accent-brand-dim"),
            ("--accent-code", "--accent-code-dim"),
            ("--accent-ai", "--accent-ai-dim"),
            ("--accent-ok", "--accent-ok-dim"),
            ("--accent-danger", "--accent-danger-dim"),
        ):
            fg = _parse_css_color(v[fg_var])[:3]
            bg = _blend_over(_parse_css_color(v[dim_var]), surface)
            cr = _wcag_ratio(fg, bg)
            assert cr >= 4.5, f"Twin {mode} {fg_var} on {dim_var} over surface = {cr:.2f} < 4.5"

    iw_css = (REPO_ROOT / "apps" / "impactweb" / "frontend" / "src" / "styles.css").read_text(encoding="utf-8")
    iw_blocks = {
        "dark": _extract_vars(iw_css, r':root,\s*:root\[data-theme="dark"\]'),
        "light": _extract_vars(iw_css, r':root\[data-theme="light"\]'),
    }
    for mode, v in iw_blocks.items():
        surface = _parse_css_color(v["--bg-surface"])[:3]
        for ink_var in ("--ink-primary", "--ink-secondary", "--ink-muted", "--ink-accent"):
            ink = _parse_css_color(v[ink_var])[:3]
            assert _wcag_ratio(ink, surface) >= 4.5, f"IMPACT Web {mode} {ink_var} on --bg-surface < 4.5"
        btn_bg = _parse_css_color(v["--ink-accent-btn"])[:3]
        assert _wcag_ratio((255, 255, 255), btn_bg) >= 4.5, f"IMPACT Web {mode} primary btn < 4.5"

    # Verify IMPACT Web topbar CTA (#18191b on #ff4a1f -> 5.23:1)
    m = re.search(r"\.twin-link\s*\{([^}]*)\}", iw_css)
    assert m
    tl_fg = _parse_css_color(re.search(r"color:\s*(#[0-9a-fA-F]{6})", m.group(1)).group(1))[:3]
    tl_bg = _parse_css_color(re.search(r"background:\s*(#[0-9a-fA-F]{6})", m.group(1)).group(1))[:3]
    assert _wcag_ratio(tl_fg, tl_bg) >= 4.5, "IMPACT Web .twin-link contrast < 4.5"

    # Landing page dark (:root) and light (:root[data-theme="light"]) tokens
    landing_html = (REPO_ROOT / "deploy" / "caddy" / "index.html").read_text(encoding="utf-8")
    for mode, pat in (("dark", r":root"), ("light", r':root\[data-theme="light"\]')):
        v = _extract_vars(landing_html, pat)
        bg = _parse_css_color(v["--bg"])[:3]
        surf = _parse_css_color(v["--surface"])[:3]
        for ink_var in ("--ink", "--muted"):
            ink = _parse_css_color(v[ink_var])[:3]
            assert _wcag_ratio(ink, bg) >= 4.5, f"Landing {mode} {ink_var} on --bg < 4.5"
            assert _wcag_ratio(ink, surf) >= 4.5, f"Landing {mode} {ink_var} on --surface < 4.5"
        cta_fg = _parse_css_color(v["--accent-ink"])[:3]
        cta_bg = _parse_css_color(v["--accent"])[:3]
        assert _wcag_ratio(cta_fg, cta_bg) >= 4.5, f"Landing {mode} CTA contrast < 4.5"

    # All three HTML guides: light (:root) and dark (:root[data-theme="dark"]) tokens
    for guide in GUIDE_FILES:
        ghtml = guide.read_text(encoding="utf-8")
        for mode, pat in (("light", r":root"), ("dark", r':root\[data-theme="dark"\]')):
            v = _extract_vars(ghtml, pat)
            bg = _parse_css_color(v["--bg"])[:3]
            surf = _parse_css_color(v["--surface"])[:3]
            for ink_var in ("--ink", "--muted"):
                ink = _parse_css_color(v[ink_var])[:3]
                assert _wcag_ratio(ink, bg) >= 4.5, f"{guide.name} {mode} {ink_var} on --bg < 4.5"
                assert _wcag_ratio(ink, surf) >= 4.5, f"{guide.name} {mode} {ink_var} on --surface < 4.5"
            warn_fg = _parse_css_color(v["--warn-ink"])[:3]
            warn_bg = _blend_over(_parse_css_color(v["--warn-bg"]), surf)
            assert _wcag_ratio(warn_fg, warn_bg) >= 4.5, f"{guide.name} {mode} warn callout < 4.5"


def test_side_questions_panel_pins_train_val_test_split_to_artifact() -> None:
    artifact = json.loads((REPO_ROOT / "data" / "scenario" / "side-questions-artifact.json").read_text(encoding="utf-8"))
    counts = artifact["benchmark_counts"]
    assert sum(c["train"] for c in counts.values()) == 120
    assert sum(c["val"] for c in counts.values()) == 120
    assert sum(c["test"] for c in counts.values()) == 120

    panel = (REPO_ROOT / "apps" / "twin" / "frontend" / "src" / "components" / "SideQuestionsPanel.tsx").read_text(
        encoding="utf-8"
    )
    assert "c.train" in panel and "c.val" in panel and "c.test" in panel
    assert "Fit on {totalTrain}, tuned on {totalVal}, and tested on {totalTest} held-out Unit 5A cases." in panel
    assert not re.search(r"tested on\s*\{[^}]*\+[^}]*\}", panel), (
        "SideQuestionsPanel must not sum splits under a 'tested on' label"
    )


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
