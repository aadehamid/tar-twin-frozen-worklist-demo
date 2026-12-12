r"""Full 11-minute demo walkthrough E2E test against a live URL (Docker Compose at http://127.0.0.1:8000).

This test resets EX-DEMO and approves test changes. Use only a disposable exercise.
Set LIVE_FACILITATOR_PASSWORD to the password for that stack before running.
    LIVE_FACILITATOR_PASSWORD="${LIVE_FACILITATOR_PASSWORD:?Use the disposable stack password}" \
      LIVE_BASE_URL=http://127.0.0.1:8000 uv run --no-project --with httpx --with playwright --with pytest \
      python -m pytest tests/e2e/test_full_walkthrough_e2e.py -v
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import httpx
import pytest

from .column_change import verify_column_change

REPO_ROOT = Path(__file__).resolve().parents[2]
LIVE_BASE_URL = os.environ.get("LIVE_BASE_URL", "").rstrip("/")


def _launch_chromium(p):
    try:
        return p.chromium.launch(headless=True)
    except Exception:
        cache = Path.home() / "Library" / "Caches" / "ms-playwright"
        for pattern in (
            "chromium_headless_shell-*/chrome-headless-shell-*/chrome-headless-shell",
            "chromium-*/chrome-mac*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
        ):
            matches = sorted(cache.glob(pattern))
            if matches:
                return p.chromium.launch(headless=True, executable_path=str(matches[-1]))
        raise


@pytest.mark.skipif(not LIVE_BASE_URL, reason="Set LIVE_BASE_URL (e.g. http://127.0.0.1:8000) to run full Compose walkthrough")
def test_full_11_minute_demo_walkthrough_against_compose(tmp_path: Path):
    """Walks all 8 steps of docs/scenario-spec.md section 7 through Caddy edge -> IMPACT Web + Twin + Neo4j + Postgres."""
    from playwright.sync_api import sync_playwright

    jobs_dir = str(REPO_ROOT / "jobs")
    if jobs_dir not in sys.path:
        sys.path.insert(0, jobs_dir)
    from simulate_late_scope import run_late_scope_simulation

    shot_dir = Path(os.environ.get("SCREENSHOT_DIR", str(tmp_path / "compose-shots")))
    shot_dir.mkdir(parents=True, exist_ok=True)
    console_errors: list[str] = []
    page_errors: list[str] = []

    # Ensure EX-DEMO starts fresh (idempotent across repeated runs against a live stack)
    fac_pw = (
        os.environ.get("LIVE_FACILITATOR_PASSWORD")
        or os.environ.get("FACILITATOR_PASSWORD")
        or os.environ.get("DEMO_USER_PASSWORD")
        or "demo-pass-2028"
    )
    with httpx.Client(base_url=LIVE_BASE_URL, timeout=30.0) as client:
        login_res = client.post(
            "/impactweb/api/v1/auth/login",
            json={"email": "facilitator@demo.local", "password": fac_pw},
        )
        login_res.raise_for_status()
        facilitator = {"Authorization": f"Bearer {login_res.json()['access_token']}"}
        client.post("/impactweb/api/v1/exercises/EX-DEMO/reset", headers=facilitator).raise_for_status()
        client.post("/twin/api/v1/sync?exercise_id=EX-DEMO", headers=facilitator).raise_for_status()
        rules_only = client.get("/twin/api/v1/clusters").raise_for_status().json()
        assert len(rules_only["duplicate_pairs"]) == 12

    with sync_playwright() as p:
        browser = _launch_chromium(p)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # Step 0: Landing page at / plus Walkthrough Guide & Interactive Workbook
        page.goto(f"{LIVE_BASE_URL}/", wait_until="networkidle")
        page.get_by_role("heading", name="Unit 5A frozen work list", exact=True).wait_for(timeout=10_000)
        page.screenshot(path=str(shot_dir / "compose-landing.png"))

        budget = page.locator("#budget-slider")
        budget.press("Home")
        assert "$5,932,660 short" in page.locator("#cutline-status").inner_text()
        assert page.locator("#cutline-jobs").inner_text() == "87"
        budget.press("End")
        assert page.locator("#cutline-jobs").inner_text() == "137"
        assert "6 crafts over capacity" in page.locator("#cutline-status").inner_text()
        page.get_by_role("button", name="Reset to $22M").click()
        assert page.locator("#cutline-jobs").inner_text() == "120"
        assert "93,284 h" in page.locator("#cutline").inner_text()
        page.get_by_role("button", name="Plant graph", exact=True).click()
        assert page.get_by_role("link", name="Open plant graph", exact=True).is_visible()
        primary = page.get_by_role("navigation", name="Primary links")
        primary.get_by_role("link", name="Walkthrough", exact=True).click()
        page.get_by_role("heading", name="System Walkthrough Guide").wait_for(timeout=10_000)
        page.locator('button.pill[data-filter="preview"]').click()
        assert page.locator("tr[data-status='preview']:not(.is-hidden)").count() >= 1
        page.locator('button.pill[data-filter="all"]').click()
        page.fill("#wt-search", "WR-5A-0157")
        assert "Showing" in page.locator("#wt-status").inner_text()
        page.fill("#wt-search", "")
        page.screenshot(path=str(shot_dir / "compose-walkthrough.png"))

        page.get_by_role("link", name="Workbook", exact=True).click()
        page.get_by_role("heading", name="Day-in-the-Life Interactive Workbook").wait_for(timeout=10_000)
        page.locator("#c-1-1").check()
        assert page.locator("#wb-progress-text").inner_text().startswith("1 /")
        page.reload(wait_until="networkidle")
        assert page.locator("#c-1-1").is_checked()
        assert page.locator("#wb-progress-text").inner_text().startswith("1 /")
        page.locator("#wb-reset").click()
        assert page.locator("#wb-progress-text").inner_text().startswith("0 /")
        page.locator(".copy-btn").first.click()
        page.wait_for_function("() => ['Copied', 'Copy failed'].includes(document.querySelector('.copy-btn').textContent)", timeout=3000)
        page.screenshot(path=str(shot_dir / "compose-workbook.png"))

        page.goto(f"{LIVE_BASE_URL}/", wait_until="networkidle")

        # Step 1: IMPACT Web at /impactweb/
        primary.get_by_role("link", name="IMPACT Web", exact=True).click()
        page.get_by_text("Work requests (200)").wait_for(timeout=15_000)
        assert page.get_by_text("system of record for TAR-5A-2028", exact=False).is_visible()

        # Verify Supporting Documents viewer in IMPACT Web
        page.get_by_role("button", name="Documents", exact=True).click()
        page.get_by_role("dialog", name="Supporting documents viewer").wait_for(timeout=10_000)
        page.get_by_text("C-5101 Nozzle N3", exact=False).first.wait_for(timeout=10_000)
        page.get_by_role("button", name="Close", exact=True).click()

        # Step 2: Digital Twin at /twin/ -> Sync, Match review, Trace, Matching lab
        page.goto(f"{LIVE_BASE_URL}/twin/", wait_until="networkidle")
        page.get_by_role("heading", name="Unit 5A plot plan").wait_for(timeout=15_000)

        # Verify Supporting Documents viewer in Digital Twin
        page.get_by_role("button", name="Documents", exact=True).click()
        page.get_by_role("dialog", name="Unit 5A supporting documents").wait_for(timeout=10_000)
        page.get_by_text("Master Blinds", exact=False).first.wait_for(timeout=10_000)
        page.get_by_role("button", name="Close", exact=True).click()

        # Step 3: Native Explore bar -> ENV-510-02 -> P&ID -> Relate WASM Graph
        page.get_by_label("Explore Unit 5A in plain English").fill("What shares isolation envelope ENV-510-02 with E-5101B?")
        page.get_by_role("button", name="Explore", exact=True).click()
        page.locator(".explore-followups button", has_text="510-PID-002").first.click()
        page.locator(".pid-svg-host svg g#E_5101B.pid-hl-equipment").wait_for(timeout=10_000)
        assert page.locator(".pid-svg-host svg g.pid-hl-valve").count() >= 1

        page.get_by_role("tab", name="Graph").click()
        page.get_by_text("Relate WASM ready", exact=False).wait_for(timeout=20_000)
        assert page.locator(".cytoscape-canvas canvas").count() >= 1

        # Step 4 & 5: Clusters, Duplicates, Cut Line
        page.get_by_role("tab", name="Clusters & cut line").click()
        proposals = page.get_by_role("tab", name="Duplicate pairs (13)", exact=True)
        proposals.wait_for(timeout=15_000)
        pairs = httpx.get(LIVE_BASE_URL + "/twin/api/v1/clusters", timeout=15).raise_for_status().json()["duplicate_pairs"]
        assert len(pairs) == 13  # Opening the Twin applies recorded proposals to the rules-only sync.
        proposals.click()
        page.get_by_text("DUP-01", exact=False).wait_for(timeout=10_000)

        # Step 6: Freeze in IMPACT Web + scripted late-scope simulation + Sync
        with httpx.Client(base_url=f"{LIVE_BASE_URL}/impactweb", timeout=20.0) as iw_cli, httpx.Client(
            base_url=f"{LIVE_BASE_URL}/twin", timeout=20.0
        ) as twin_cli:
            ta_tok = iw_cli.post(
                "/api/v1/auth/login", json={"email": "ta.manager@demo.local", "password": "demo-pass-2028"}
            ).json()["access_token"]
            ta_hdr = {"Authorization": f"Bearer {ta_tok}"}
            ex = iw_cli.get("/api/v1/exercises/EX-DEMO", headers=ta_hdr).json()
            assert ex["frozen"] is False, "The walkthrough needs a reset exercise"
            wrs = iw_cli.get("/api/v1/work-requests?exercise_id=EX-DEMO", headers=ta_hdr).json()
            assert (
                iw_cli.post(
                    "/api/v1/work-requests/bulk-decisions",
                    json={
                        "exercise_id": "EX-DEMO",
                        "request_ids": [w["id"] for w in wrs],
                        "stage": "drb",
                        "decision": "accept",
                        "reason": "Compose E2E freeze batch",
                    },
                    headers=ta_hdr,
                ).status_code
                == 201
            )
            assert (
                iw_cli.post(
                    "/api/v1/freezes",
                    json={"exercise_id": "EX-DEMO", "event_id": "TAR-5A-2028"},
                    headers=ta_hdr,
                ).status_code
                == 201
            )
            assert twin_cli.post("/api/v1/sync?exercise_id=EX-DEMO&use_ai=true").status_code == 200

            sim = run_late_scope_simulation(
                impactweb_client=iw_cli,
                twin_client=twin_cli,
                scenario_dir=REPO_ROOT / "data" / "scenario",
                exercise_id="EX-DEMO",
            )

            assert sim["adds_approved"] == 18 and sim["deletes_approved"] == 6 and sim["rejected"] == 5

        # Step 7 & 8: Baseline & KPIs, Value Panel, C-5101 N3 Write-Through
        page.get_by_role("tab", name="Baseline & KPIs").click()
        page.get_by_role("button", name="Sync now").click()
        page.locator("[data-testid='growth-hours-value']", has_text="+4,020 hrs").wait_for(timeout=15_000)
        page.get_by_text("Unvalidated assumption", exact=False).first.wait_for(timeout=10_000)
        assert page.get_by_text("$1.13M").is_visible()
        page.screenshot(path=str(shot_dir / "compose-twin-kpis.png"))

        mode = httpx.get(LIVE_BASE_URL + "/twin/api/v1/auth/mode").raise_for_status().json()
        verify_column_change(page, f"{LIVE_BASE_URL}/impactweb", shot_dir, open_demo=mode["demo_open_access"])
        page.screenshot(path=str(shot_dir / "compose-column-approved.png"))
        browser.close()

    assert not console_errors, f"Console errors: {console_errors}"
    assert not page_errors, f"Page errors: {page_errors}"
