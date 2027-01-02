"""Validation checks for the consolidated operator runbook (Markdown and standalone HTML)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
IMPACTWEB_BACKEND = REPO_ROOT / "apps" / "impactweb" / "backend"
if str(IMPACTWEB_BACKEND) not in sys.path:
    sys.path.insert(0, str(IMPACTWEB_BACKEND))
RUNBOOK_MD = REPO_ROOT / "docs" / "runbook.md"
RUNBOOK_HTML = REPO_ROOT / "docs" / "runbook.html"
README_MD = REPO_ROOT / "README.md"
LANDING_HTML = REPO_ROOT / "deploy" / "caddy" / "index.html"
COMPOSE_YML = REPO_ROOT / "compose.yml"
COMPOSE_LOCAL_YML = REPO_ROOT / "compose.local.yml"

# Matches concrete repository paths cited inside runbook commands or links.
REPO_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_./-])("
    r"(?:scripts|jobs|deploy|docs)/[A-Za-z0-9_./-]+\.(?:py|sh|md|html|yml|yaml|laptop|conf)"
    r"|compose(?:\.local)?\.yml"
    r"|\.env(?:\.local)?\.example"
    r")(?![A-Za-z0-9_.-])"
)


def _read_lf_text(path: Path) -> str:
    raw = path.read_bytes()
    assert b"\r" not in raw, f"{path.relative_to(REPO_ROOT)} contains CR bytes; keep LF-only"
    return raw.decode("utf-8")


def test_runbook_files_exist_and_avoid_banned_dashes() -> None:
    assert RUNBOOK_MD.is_file(), "Missing docs/runbook.md"
    assert RUNBOOK_HTML.is_file(), "Missing docs/runbook.html"

    for path in (RUNBOOK_MD, RUNBOOK_HTML):
        text = _read_lf_text(path)
        assert "\u2014" not in text, f"{path.name} contains an em dash"
        assert "\u2013" not in text, f"{path.name} contains an en dash"


def test_runbook_referenced_repo_paths_exist() -> None:
    for path in (RUNBOOK_MD, RUNBOOK_HTML):
        text = _read_lf_text(path)
        found = set(REPO_PATH_RE.findall(text))
        assert found, f"No repository paths found in {path.name}"
        missing = sorted(p for p in found if not (REPO_ROOT / p).exists())
        assert not missing, f"{path.name} references missing repository paths: {missing}"


def test_runbook_covers_all_three_platforms_and_five_areas() -> None:
    required_snippets = [
        # Three platforms
        "macOS",
        "Windows",
        "PowerShell",
        "WSL2",
        "exe.dev",
        # Area 1 & 2: prerequisites and startup modes
        ".env.local.example",
        "compose.local.yml",
        "docker compose -f compose.yml -f compose.local.yml --env-file .env.local up -d --build",
        "Copy-Item .env.local.example .env.local",
        "scripts/deploy.sh",
        "share port tar-frozen-work-list 8000",
        "share add tar-frozen-work-list",
        # Area 3: access control & sharing
        "DEMO_OPEN_ACCESS=true",
        "DEMO_OPEN_ACCESS=false",
        "DISABLE_DEMO_LOGINS=true",
        "/api/v1/admin/local-users",
        "/revoke",
        "/unlock",
        "/api/v1/admin/activity",
        "cloudflared tunnel --url",
        "--allowed-mail",
        "devtunnel host -p 8000",
        "AUTH_MODE=exe",
        "FACILITATOR_EMAILS",
        # Area 4: pre-demo checklist & live operations
        "scripts/warmup_ai_cache.py",
        "jobs/simulate_late_scope.py",
        "/api/v1/exercises/EX-DEMO/reset",
        "http://127.0.0.1:7474",
        "neo4j-mcp --read-only",
        # Area 5: backup, restore, troubleshooting
        "scripts/backup.sh",
        "scripts/restore.sh",
        "scripts/pull-backup.sh",
        "127.0.0.1:8000",
        "429",
    ]
    for path in (RUNBOOK_MD, RUNBOOK_HTML):
        text = _read_lf_text(path)
        missing = [s for s in required_snippets if s not in text]
        assert not missing, f"{path.name} is missing required coverage: {missing}"


def test_runbook_html_is_offline_standalone_and_interactive() -> None:
    html = _read_lf_text(RUNBOOK_HTML)
    assert html.lower().startswith("<!doctype html>"), "docs/runbook.html must start with <!doctype html>"
    assert '<html lang="en">' in html
    # Works completely offline (double-clicked file://) with no remote scripts or stylesheets.
    assert not re.search(r'<script[^>]+src=["\']https?://', html, re.I), "No external script dependencies"
    assert not re.search(r'<link[^>]+href=["\']https?://', html, re.I), "No external stylesheet dependencies"
    # Design & accessibility hygiene
    assert "transition: all" not in html, "Use explicit CSS transition properties, never transition: all"
    assert "prefers-reduced-motion" in html, "Honor prefers-reduced-motion"
    assert "@media print" in html, "Provide print/PDF styling"
    # Interactive controls: platform tabs, copy buttons, pre-demo checklist
    assert 'role="tablist"' in html, "Provide segmented platform switcher tabs"
    assert 'data-platform="macos"' in html
    assert 'data-platform="windows"' in html
    assert 'data-platform="exedev"' in html
    assert 'type="checkbox"' in html, "Provide interactive pre-demo checklist checkboxes"
    assert 'data-check-id="clusters-kpi-d26"' in html, "Use fresh D26 checklist ID for updated Baseline & KPIs check"
    assert 'data-check-id="share-guard-d26"' in html, "Use fresh D26 checklist ID for updated private-bundle tunnel guard"
    assert 'data-check-id="clusters-kpi"' not in html, "Do not reuse pre-D26 checklist ID for changed operating-history check"
    assert 'data-check-id="share-guard"' not in html, "Do not reuse pre-D26 checklist ID for changed tunnel privacy guard"
    assert "copy-btn" in html, "Provide copy buttons on command blocks"


def _direct_guide_link(text: str) -> bool:
    # Standalone copies in the repository are separate from the server route.
    local = re.sub(r"(?<![\w./-])docs/runbook\.html\b", "", text)
    return "/runbook.html" in local


def test_operator_login_links_distinguish_site_from_repository_copies() -> None:
    assert not _direct_guide_link("[docs/runbook.html](runbook.html)")
    for link in ("http://127.0.0.1:8000/runbook.html", "127.0.0.1:8000/runbook.html",
                 'href="/runbook.html"', "`/runbook.html`", "https://docs/runbook.html"):
        assert _direct_guide_link(link)


def test_runbook_wired_into_readme_landing_and_compose() -> None:
    readme = _read_lf_text(README_MD)
    assert "docs/runbook.md" in readme, "README.md must link to docs/runbook.md"
    assert "docs/runbook.html" in readme, "README.md must link to docs/runbook.html"

    md = _read_lf_text(RUNBOOK_MD)
    web = _read_lf_text(RUNBOOK_HTML)
    mac = md.split("### macOS: local and offline laptop startup", 1)[1].split("### Windows PowerShell", 1)[0]
    section = web.split('<section id="startup">', 1)[1].split('</section>', 1)[0]
    mac_panel = section.split('data-env-panel="macos"', 1)[1].split('data-env-panel="windows"', 1)[0]
    for startup in (mac, mac_panel):
        assert "http://127.0.0.1:8000/operator" in startup
    for text in (md, web):
        assert not _direct_guide_link(text)
        assert "RUNBOOK_OWNER_EMAIL" in text
    landing = _read_lf_text(LANDING_HTML)
    assert 'href="/operator"' in landing
    assert "/runbook.html" not in landing and "Operator Runbook" not in landing
    for name in ("Caddyfile", "Caddyfile.laptop"):
        edge = _read_lf_text(REPO_ROOT / "deploy" / "caddy" / name)
        assert "path /operator /runbook.html /impactweb/*" in edge
        assert edge.index("handle @impact") < edge.index("file_server")
    assert "docs/runbook.html" not in _read_lf_text(REPO_ROOT / "apps" / "twin" / "Dockerfile")
    assert "docs/runbook.html" in _read_lf_text(REPO_ROOT / "apps" / "impactweb" / "Dockerfile")

    for compose_file in (COMPOSE_YML, COMPOSE_LOCAL_YML):
        txt = _read_lf_text(compose_file)
        assert "runbook.html" not in txt, f"{compose_file.name} must keep the runbook out of the public root"


def test_runbook_security_and_accuracy_guards() -> None:
    env_local_example = _read_lf_text(REPO_ROOT / ".env.local.example")
    assert "FACILITATOR_PASSWORD=" in env_local_example
    assert "FACILITATOR_PASSWORD:" in _read_lf_text(COMPOSE_YML)
    assert "FACILITATOR_PASSWORD:" in _read_lf_text(COMPOSE_LOCAL_YML)

    for path in (RUNBOOK_MD, RUNBOOK_HTML):
        text = _read_lf_text(path)
        assert "510-PID-001" in text and "510-PID-005" in text
        assert "PID-200-01" not in text
        assert "FACILITATOR_PASSWORD" in text
        assert '{"email":"facilitator@demo.local","password":"demo-pass-2028"}' not in text
        assert "cd /opt/tar-twin/repo" in text
        assert "Git Bash" in text

    md_text = _read_lf_text(RUNBOOK_MD)
    md_mac_prereq = md_text.split("### macOS laptop", 1)[1].split("### Windows laptop", 1)[0]
    md_win_prereq = md_text.split("### Windows laptop", 1)[1].split("### exe.dev VM host", 1)[0]
    assert "brew install cloudflared python uv" in md_mac_prereq
    assert "winget install --id Python.Python.3.12" in md_win_prereq
    assert "winget install --id astral-sh.uv" in md_win_prereq

    html = _read_lf_text(RUNBOOK_HTML)
    html_prereq = html.split('<section id="prerequisites">', 1)[1].split("</section>", 1)[0]
    html_mac_prereq = html_prereq.split('data-env-panel="macos"', 1)[1].split('data-env-panel="windows"', 1)[0]
    html_win_prereq = html_prereq.split('data-env-panel="windows"', 1)[1].split('data-env-panel="exedev"', 1)[0]
    assert "brew install cloudflared python uv" in html_mac_prereq
    assert "winget install --id Python.Python.3.12" in html_win_prereq
    assert "winget install --id astral-sh.uv" in html_win_prereq

    # Section 4 exe.dev panel must not tell operators to run local-only password/bearer scripts against AUTH_MODE=exe
    html_predemo = html.split('<section id="predemo">', 1)[1].split("</section>", 1)[0]
    assert 'data-env-panel="macos,exedev"' not in html_predemo
    html_exedev_predemo = html_predemo.split('data-env-panel="exedev"', 1)[1].split('<div class="env-block"', 1)[0]
    assert "TWIN_SYNC_TOKEN" in html_exedev_predemo
    assert "ADMIN_TOKEN" not in html_exedev_predemo
    assert "simulate_late_scope.py" not in html_exedev_predemo

    # Troubleshooting table must scope warmup_ai_cache.py to AUTH_MODE=local and document TWIN_SYNC_TOKEN for exe.dev
    md_trouble = md_text.split("### Troubleshooting", 1)[1]
    assert "AUTH_MODE=local" in md_trouble and "TWIN_SYNC_TOKEN" in md_trouble
    html_trouble = html.split("<h3>Troubleshooting common issues</h3>", 1)[1]
    assert "AUTH_MODE=local" in html_trouble and "TWIN_SYNC_TOKEN" in html_trouble

    readme = _read_lf_text(README_MD)
    assert "FACILITATOR_PASSWORD" in readme
    assert "All local demo accounts share password" not in readme

    assert "Copy failed" in html and "fallbackCopy" in html

    for script_name in ("backup.sh", "restore.sh"):
        script_txt = _read_lf_text(REPO_ROOT / "scripts" / script_name)
        assert 'REPO_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)' in script_txt
        assert 'COMPOSE_ARGS=(-f "${REPO_ROOT}/compose.yml")' in script_txt


def test_facilitator_password_env_rotates_admin_login(tmp_path: Path, monkeypatch) -> None:
    from impactweb.app import create_app

    db_url = f"sqlite:///{(tmp_path / 'fac_pw.db').as_posix()}"
    scenario_dir = REPO_ROOT / "data" / "scenario"

    # First startup with custom FACILITATOR_PASSWORD rejects default demo-pass-2028
    monkeypatch.setenv("DISABLE_DEMO_LOGINS", "true")
    monkeypatch.setenv("FACILITATOR_PASSWORD", "rotated-admin-pass-1")
    app1 = create_app(database_url=db_url, scenario_dir=scenario_dir, auth_mode="local")
    with TestClient(app1) as client:
        r_bad = client.post(
            "/api/v1/auth/login",
            json={"email": "facilitator@demo.local", "password": "demo-pass-2028"},
        )
        assert r_bad.status_code == 401
        r_ok = client.post(
            "/api/v1/auth/login",
            json={"email": "facilitator@demo.local", "password": "rotated-admin-pass-1"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json().get("access_token")

    # Second startup with a new FACILITATOR_PASSWORD rotates the existing DB row cleanly
    monkeypatch.setenv("FACILITATOR_PASSWORD", "rotated-admin-pass-2")
    app2 = create_app(database_url=db_url, scenario_dir=scenario_dir, auth_mode="local")
    with TestClient(app2) as client:
        r_old = client.post(
            "/api/v1/auth/login",
            json={"email": "facilitator@demo.local", "password": "rotated-admin-pass-1"},
        )
        assert r_old.status_code == 401
        r_new = client.post(
            "/api/v1/auth/login",
            json={"email": "facilitator@demo.local", "password": "rotated-admin-pass-2"},
        )
        assert r_new.status_code == 200
