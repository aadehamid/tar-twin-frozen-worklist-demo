"""End-to-end Playwright interaction and visual audit tests for the Unit 5A Digital Twin UI."""

from __future__ import annotations

import os
import re
import socket
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

from .column_change import verify_column_change

REPO_ROOT = Path(__file__).resolve().parents[2]
IW_BACKEND_DIR = REPO_ROOT / "apps" / "impactweb" / "backend"
TWIN_BACKEND_DIR = REPO_ROOT / "apps" / "twin" / "backend"
TWIN_FRONTEND_DIST = TWIN_BACKEND_DIR / "twin" / "frontend"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_servers(tmp_path: Path, *, with_history: bool = False, live_history: bool = False):
    import uvicorn

    for d in (str(IW_BACKEND_DIR), str(TWIN_BACKEND_DIR)):
        if d not in sys.path:
            sys.path.insert(0, d)
    from impactweb.app import create_app as create_iw_app
    from twin.app import create_app as create_twin_app

    iw_port = _free_port()
    twin_port = _free_port()
    iw_url = f"http://127.0.0.1:{iw_port}"
    twin_url = f"http://127.0.0.1:{twin_port}"

    iw_app = create_iw_app(
        database_url=f"sqlite:///{tmp_path / 'impactweb-twin-e2e.db'}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="local",
        twin_sync_token="e2e-sync-tok",
        twin_raise_token="e2e-raise-tok",
    )
    if with_history or live_history:
        sys.path.insert(0, str(REPO_ROOT / "tests"))
        from world_bundle_example import planning_app

        from functools import partial
        create_twin_app = partial(planning_app, role=os.environ.get("PPC_ROLE", "Planner"), live=live_history)
    twin_app = create_twin_app(
        scenario_dir=REPO_ROOT / "data" / "scenario",
        shapes_path=REPO_ROOT / "specs" / "shapes.ttl",
        impactweb_url=iw_url,
        twin_sync_token="e2e-sync-tok",
        twin_raise_token="e2e-raise-tok",
        auth_mode="local",
        frontend_dist_dir=TWIN_FRONTEND_DIST,
    )

    iw_srv = uvicorn.Server(uvicorn.Config(iw_app, host="127.0.0.1", port=iw_port, log_level="warning"))
    twin_srv = uvicorn.Server(uvicorn.Config(twin_app, host="127.0.0.1", port=twin_port, log_level="warning"))
    t_iw = threading.Thread(target=iw_srv.run, daemon=True)
    t_tw = threading.Thread(target=twin_srv.run, daemon=True)
    t_iw.start()
    t_tw.start()

    deadline = time.time() + 15.0
    while (not iw_srv.started or not twin_srv.started) and time.time() < deadline:
        time.sleep(0.05)
    assert iw_srv.started and twin_srv.started, "Servers failed to start"

    # Initial sync with AI proposals enabled (using recorded fixtures, zero network calls)
    r = httpx.post(f"{twin_url}/api/v1/sync", params={"exercise_id": "EX-DEMO", "use_ai": "true"},
                   headers={"Authorization": "Bearer e2e-sync-tok"} if live_history else {}, timeout=20.0)
    assert r.status_code == 200, f"Initial sync failed: {r.text}"

    return (iw_srv, twin_srv), (t_iw, t_tw), iw_url, twin_url


def _stop_servers(servers, threads):
    for server in servers:
        server.should_exit = True
    for thread in threads:
        thread.join(timeout=5)


def _launch_chromium(p):
    if executable := os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH"):
        return p.chromium.launch(headless=True, executable_path=executable)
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


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Built Twin frontend not present")
def test_twin_all_frontend_interactions(tmp_path: Path):
    from playwright.sync_api import sync_playwright

    screenshot_dir_env = os.environ.get("SCREENSHOT_DIR", "")
    screenshot_dir = Path(screenshot_dir_env) if screenshot_dir_env else tmp_path / "shots"
    screenshot_dir.mkdir(parents=True, exist_ok=True)

    servers, threads, _iw_url, twin_url = _start_servers(tmp_path, with_history=True)
    console_errors: list[str] = []
    page_errors: list[str] = []

    try:
        with sync_playwright() as p:
            browser = _launch_chromium(p)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            page.on("console", lambda msg: console_errors.append(f"{msg.location.get('url')} {msg.text}") if msg.type == "error" else None)
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            # 1. Open directly into live Plot Plan workspace (no marketing hero!)
            page.goto(twin_url, wait_until="networkidle")
            page.get_by_role("heading", name="Unit 5A plot plan").wait_for(timeout=12_000)
            assert page.get_by_label("Explore Unit 5A in plain English").is_visible()
            assert page.locator("svg[aria-label='Unit 5A 2D plot plan'] g[data-tag='E-5101B']").is_visible()
            page.screenshot(path=str(screenshot_dir / "twin-desktop-open.png"))
            page.get_by_role("button", name="Guide", exact=True).click()
            help_panel = page.get_by_role("dialog", name="Digital Twin 3.1 workflow guide")
            assert "Scope, Shift and Work pack" in help_panel.inner_text()
            assert "all 200 IMPACT Web work requests placed" not in help_panel.inner_text()
            help_panel.get_by_role("button", name="Open Plot plan").click()
            help_panel.wait_for(state="hidden")

            # Switch plot plan layers and click equipment E-5101B
            page.get_by_role("radio", name="Clusters").click()
            page.get_by_role("radio", name="Cut line").click()
            page.get_by_role("radio", name="Match status").click()
            page.locator("svg[aria-label='Unit 5A 2D plot plan'] g[data-tag='E-5101B']").click()
            page.get_by_role("heading", name="E-5101B").wait_for()
            page.screenshot(path=str(screenshot_dir / "twin-desktop-scrolled.png"))

            # 2. Native Natural-Language Explore bar (NOT a chatbot: drives live workspace!)
            explore_input = page.get_by_label("Explore Unit 5A in plain English")
            explore_input.fill("What shares isolation envelope ENV-510-02 with E-5101B?")
            page.get_by_role("button", name="Explore", exact=True).click()
            page.locator(".explore-cypher, .explore-drawer-slot [role=alert]").first.wait_for(timeout=10_000)
            assert page.locator(".explore-cypher").is_visible(), page.locator(".explore-drawer-slot").inner_text()
            assert page.get_by_text("ENV-510-02", exact=False).first.is_visible()
            page.screenshot(path=str(screenshot_dir / "twin-explore-active.png"))

            # Click follow-up pivot to open P&ID sheet 510-PID-002
            page.locator(".explore-followups button", has_text="510-PID-002").first.click()
            page.get_by_role("heading", name="P&ID sheet viewer").wait_for(timeout=10_000)
            page.locator(".pid-svg-host svg g#E_5101B").wait_for(timeout=10_000)
            page.locator(".pid-svg-host svg g#E_5101B.pid-hl-equipment").wait_for(timeout=10_000)
            assert page.locator(".pid-svg-host svg g.pid-hl-valve").count() >= 1
            page.screenshot(path=str(screenshot_dir / "twin-pid-viewer.png"))

            # Switch to another P&ID sheet
            page.get_by_role("tab", name="510-PID-005").click()
            page.locator(".pid-svg-host svg g#C_5101").wait_for(timeout=10_000)

            # 3. Graph panel (real Relate WASM worker + Cytoscape.js + Cypher text!)
            page.get_by_role("tab", name="Graph").click()
            page.get_by_role("heading", name="In-browser plant graph").wait_for(timeout=10_000)
            # Wait for Relate WASM worker to seed and render
            page.get_by_text("Relate WASM ready", exact=False).wait_for(timeout=20_000)
            assert page.locator(".cypher-code").is_visible()
            assert "MATCH" in (page.locator(".cypher-code").text_content() or "")
            assert page.locator(".cytoscape-canvas canvas").count() >= 1
            page.screenshot(path=str(screenshot_dir / "twin-graph-relate.png"))

            # Switch graph query mode to Work request chain
            page.get_by_label("Graph query mode").select_option("work_request_chain")
            page.get_by_text("RESOLVES_TO", exact=False).first.wait_for(timeout=10_000)

            # 4. Mapping trace + deep link + Side-by-side IMPACT Web vs Twin view
            page.goto(f"{twin_url}/twin/?request=WR-5A-0147", wait_until="networkidle")
            page.get_by_role("heading", name="Mapping trace").wait_for(timeout=10_000)
            page.get_by_role("heading", name="WR-5A-0147", exact=False).wait_for(timeout=10_000)
            page.get_by_role("checkbox", name="Side-by-side IMPACT Web vs Twin").check()
            assert page.get_by_text("IMPACT Web record", exact=False).is_visible()
            assert page.get_by_text("Twin equipment context", exact=False).is_visible()

            # 5. Match review queue: sign in as planner, accept a proposal, verify match rate rises
            page.get_by_role("tab", name="Review").click()
            page.get_by_role("heading", name="Match review queue").wait_for(timeout=10_000)
            before_rate = page.locator("[data-testid='match-rate-value']").text_content()
            page.get_by_role("button", name="Sign in as J. Planner").click()
            page.get_by_text("Signed in as J. Planner", exact=False).wait_for(timeout=10_000)
            page.get_by_role("button", name="Accept proposed tag").first.click()
            page.get_by_text("Accepted match for ", exact=False).wait_for(timeout=10_000)
            after_rate = page.locator("[data-testid='match-rate-value']").text_content()
            assert after_rate != before_rate, f"Expected match rate to change after accept: {before_rate} -> {after_rate}"
            # A planner who just confirmed 0147 must see the affected revision,
            # without an unrelated request silently taking its place.
            page.get_by_role("button", name="Return to WR-5A-0147 on the map").click()
            panel = page.get_by_role("region", name="Equipment decision")
            page.get_by_role("tab", name="Work pack", exact=True).click()
            panel.get_by_text("The scope changed after issue.", exact=False).wait_for(timeout=10_000)
            assert panel.get_by_label("Work request", exact=True).input_value() == "WR-5A-0147"
            assert "The planning approval covers WP-5A-E5101B-REV1 only" in panel.inner_text()
            page.get_by_role("tab", name="Review", exact=False).click()
            assert not page.get_by_role("button", name="Accept proposed tag").count()
            page.get_by_role("button", name="Review next request").click()
            page.get_by_role("heading", name="WR-5A-", exact=False).wait_for(timeout=10_000)

            # 6. Matching lab: step-through (Code vs AI colors) + 3-mode comparison table
            page.get_by_role("tab", name="Matching lab").click()
            page.get_by_role("heading", name="Matching lab").wait_for(timeout=10_000)
            page.get_by_text("Code then AI").first.wait_for(timeout=15_000)
            assert page.get_by_text("Code only").first.is_visible()
            assert page.get_by_text("AI on everything").first.is_visible()
            page.get_by_text("100.0%").first.wait_for(timeout=15_000)

            # 7. Clusters & cut line: test natural-language $20M cut line + slider + duplicate pairs
            page.get_by_label("Explore Unit 5A in plain English").fill("What drops below a $20M cut line?")
            page.get_by_role("button", name="Explore", exact=True).click()
            page.get_by_role("heading", name="Clusters and cut line").wait_for(timeout=10_000)
            page.get_by_text("Shared setup estimate", exact=False).wait_for(timeout=10_000)
            # Test infeasible budget preset ($10M)
            page.get_by_role("button", name="$10M", exact=True).click()
            page.get_by_text("Shortfall", exact=False).wait_for(timeout=10_000)
            # Test feasible budget preset ($22M)
            page.get_by_role("button", name="$22M", exact=True).click()
            page.get_by_text("Within budget", exact=True).wait_for(timeout=10_000)
            page.screenshot(path=str(screenshot_dir / "twin-clusters-cutline.png"))

            # Switch to Duplicate pairs tab inside Clusters view
            pairs = httpx.get(twin_url + "/api/v1/clusters", timeout=15).json()["duplicate_pairs"]
            assert len(pairs) == 13  # Recorded matching, including proposals.
            page.get_by_role("tab", name=f"Duplicate pairs ({len(pairs)})").click()
            page.get_by_text("DUP-01", exact=False).wait_for(timeout=10_000)

            # 7b. Supporting Documents drawer + Baseline & KPIs governance panels (Cold Eyes, AP-Networks, PPC LP LPO)
            page.get_by_role("button", name="Documents", exact=True).click()
            docs_dlg = page.get_by_role("dialog", name="Unit 5A supporting documents")
            docs_dlg.wait_for(timeout=10_000)
            docs_dlg.get_by_text("C-5101 Nozzle N3", exact=False).first.wait_for(timeout=10_000)
            page.screenshot(path=str(screenshot_dir / "twin-documents-drawer.png"))
            docs_dlg.get_by_role("button", name="Close", exact=True).click()

            page.get_by_role("tab", name="Baseline & KPIs").click()
            page.get_by_text("Cold Eyes readiness", exact=False).first.wait_for(timeout=10_000)
            page.get_by_text("1,979,059.40", exact=False).first.wait_for(timeout=10_000)
            page.screenshot(path=str(screenshot_dir / "twin-kpis-full.png"), full_page=True)

            assert page.get_by_text("Awaiting baseline", exact=True).count() == 2
            assert page.get_by_text("Possible duplicates", exact=True).is_visible()
            page.get_by_role("button", name="Raise change request (C-5101 N3)").click()
            dlg = page.get_by_role("dialog", name="Raise change request for C-5101")
            assert dlg.get_by_role("button", name="Submit to IMPACT Web").is_disabled()
            dlg.get_by_role("button", name="Close").click()
            assert page.get_by_text("schema_slot_only", exact=False).count() == 0
            page.get_by_role("button", name="4.1 Work packages").click(timeout=4500)
            page.get_by_label("Wave B cutoff month").wait_for()
            page.get_by_role("tab", name="Baseline & KPIs").click()
            page.get_by_role("button", name="4.2 Execution plan and logistics").click()
            page.get_by_label("Wave C cutoff month").wait_for()
            page.get_by_role("tab", name="Freeze audit").click()
            page.get_by_text("Awaiting baseline", exact=True).wait_for()
            assert page.get_by_text("Cost of bundled setups", exact=False).is_visible()

            # 8. Mobile viewport check (390x844, zero horizontal overflow)
            mobile_ctx = browser.new_context(viewport={"width": 390, "height": 844})
            m_page = mobile_ctx.new_page()
            m_page.on("console", lambda msg: console_errors.append(f"{msg.location.get('url')} {msg.text}") if msg.type == "error" else None)
            m_page.on("pageerror", lambda err: page_errors.append(str(err)))
            m_page.goto(twin_url, wait_until="networkidle")
            m_page.get_by_role("heading", name="Unit 5A plot plan").wait_for(timeout=12_000)
            overflow = m_page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            assert overflow <= 1, f"Mobile horizontal overflow detected: {overflow}px"
            m_page.screenshot(path=str(screenshot_dir / "twin-mobile-390.png"))
            mobile_ctx.close()

            browser.close()

        assert not console_errors, f"Browser console errors: {console_errors}"
        assert not page_errors, f"Browser page errors: {page_errors}"
    finally:
        _stop_servers(servers, threads)


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Built Twin frontend not present")
def test_twin_phase6_baseline_kpis_and_writethrough_step7(tmp_path: Path):
    """End-to-end walkthrough steps 6-8: freeze, late-scope sim, C-5101 N3 write-through, and switch-off fallback."""
    from playwright.sync_api import sync_playwright

    jobs_dir = str(REPO_ROOT / "jobs")
    if jobs_dir not in sys.path:
        sys.path.insert(0, jobs_dir)
    from simulate_late_scope import run_late_scope_simulation

    screenshot_dir_env = os.environ.get("SCREENSHOT_DIR", "")
    screenshot_dir = Path(screenshot_dir_env) if screenshot_dir_env else tmp_path / "shots"
    screenshot_dir.mkdir(parents=True, exist_ok=True)

    servers, threads, iw_url, twin_url = _start_servers(tmp_path, with_history=True)
    console_errors: list[str] = []
    page_errors: list[str] = []

    try:
        # Freeze in IMPACT Web and run scripted late-scope simulation (step 6)
        with httpx.Client(base_url=iw_url, timeout=20.0) as iw_cli, httpx.Client(
            base_url=twin_url, timeout=20.0
        ) as twin_cli:
            ta_tok = iw_cli.post(
                "/api/v1/auth/login", json={"email": "ta.manager@demo.local", "password": "demo-pass-2028"}
            ).json()["access_token"]
            ta_hdr = {"Authorization": f"Bearer {ta_tok}"}
            wrs = iw_cli.get("/api/v1/work-requests?exercise_id=EX-DEMO", headers=ta_hdr).json()
            assert (
                iw_cli.post(
                    "/api/v1/work-requests/bulk-decisions",
                    json={
                        "exercise_id": "EX-DEMO",
                        "request_ids": [w["id"] for w in wrs],
                        "stage": "drb",
                        "decision": "accept",
                        "reason": "DRB freeze batch",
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
            # Verify demo write-through switch defaults to ON (D9)
            assert iw_cli.get("/api/v1/exercises/EX-DEMO", headers=ta_hdr).json()["twin_write_through"] is True

        with sync_playwright() as p:
            browser = _launch_chromium(p)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            page.on("console", lambda msg: console_errors.append(f"{msg.location.get('url')} {msg.text}") if msg.type == "error" else None)
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            page.goto(twin_url, wait_until="networkidle")
            page.get_by_role("tab", name="Baseline & KPIs").click()
            page.get_by_role("heading", name="Baseline, KPIs, and value").wait_for(timeout=10_000)
            growth_before = page.locator("[data-testid='growth-hours-value']").text_content()
            assert growth_before == "+4,020 hrs"
            assert page.get_by_text("Awaiting baseline", exact=True).count() == 0
            assert page.get_by_text("+4,020 hrs", exact=True).count() >= 2
            assert page.get_by_text("Unvalidated assumption", exact=False).first.is_visible()
            assert page.get_by_text("$1.13M").is_visible()
            assert page.get_by_text("4.1 Work packages").is_visible()
            assert page.get_by_text("4.2 Execution plan and logistics").is_visible()
            page.screenshot(path=str(screenshot_dir / "twin-baseline-kpis.png"))

            # A different job must not borrow the N3 estimate or receive default setup savings.
            page.get_by_role("tab", name="Plot plan").click()
            page.locator(".plot-svg [data-tag='E-5101B']").click()
            page.get_by_role("button", name="Raise change request", exact=True).click()
            generic = page.get_by_role("dialog", name="Raise change request for E-5101B")
            hours = generic.get_by_label("Incremental hours")
            cost = generic.get_by_label("Incremental cost")
            assert hours.input_value() == "" and cost.input_value() == ""
            assert "duplicate setup hours" not in generic.inner_text()
            assert generic.get_by_label("Schedule impact in days").input_value() == ""
            assert generic.get_by_label("Reason and twin evidence", exact=False).input_value() == ""
            assert generic.get_by_role("button", name="Submit to IMPACT Web").is_disabled()
            generic.get_by_role("button", name="Close").click()
            page.get_by_role("tab", name="Baseline & KPIs").click()
            verify_column_change(page, iw_url, screenshot_dir)

            # Signed-in planner after freeze. Explicit estimates enable submission, including zero cost.
            page.get_by_role("tab", name="Plot plan").click()
            page.locator(".plot-svg [data-tag='E-5101B']").click()
            page.get_by_role("button", name="Raise change request", exact=True).click()
            hours.fill("14")
            cost.fill("0")
            generic.get_by_label("Reason and twin evidence", exact=False).fill("Check shared access before approval")
            submit = generic.get_by_role("button", name="Submit to IMPACT Web")
            assert submit.is_disabled()
            generic.get_by_label("Schedule impact in days").fill("0.5")
            assert submit.is_enabled()
            hours.fill("2.3")
            assert submit.is_disabled()
            generic.get_by_role("button", name="Close").click()
            page.get_by_role("tab", name="Baseline & KPIs").click()

            # Turn write-through OFF and verify read-only copyable fallback in Twin modal
            with httpx.Client(base_url=iw_url, timeout=20.0) as iw_cli:
                ta_tok = iw_cli.post(
                    "/api/v1/auth/login", json={"email": "ta.manager@demo.local", "password": "demo-pass-2028"}
                ).json()["access_token"]
                assert (
                    iw_cli.patch(
                        "/api/v1/exercises/EX-DEMO/write-through",
                        json={"twin_write_through": False},
                        headers={"Authorization": f"Bearer {ta_tok}"},
                    ).status_code
                    == 200
                )

            page.get_by_role("button", name="Raise change request (C-5101 N3)").click()
            dlg_off = page.get_by_role("dialog", name="Raise change request for C-5101")
            dlg_off.get_by_text("Write-through is off for this exercise", exact=False).wait_for(timeout=10_000)
            assert dlg_off.get_by_role("button", name="Copy prefilled text").is_visible()
            page.evaluate("Object.defineProperty(navigator, 'clipboard', {value: null})")
            dlg_off.get_by_role("button", name="Copy prefilled text").click()
            assert "Select and copy" in dlg_off.get_by_role("alert").inner_text()
            assert "Copied text" not in dlg_off.inner_text()
            assert dlg_off.get_by_role("link", name="Open IMPACT Web").get_attribute("href") == "/impactweb/?exercise=EX-DEMO"
            dlg_off.get_by_role("button", name="Close").click()

            browser.close()

        assert not console_errors, f"Browser console errors: {console_errors}"
        assert not page_errors, f"Browser page errors: {page_errors}"
    finally:
        _stop_servers(servers, threads)


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Built Twin frontend not present")
def test_hidden_repair_register_has_no_count(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright

    monkeypatch.setenv("PPC_ROLE", "TAR Manager")
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    servers, threads, _, twin_url = _start_servers(tmp_path, with_history=True)
    try:
        with sync_playwright() as p:
            browser = _launch_chromium(p)
            page = browser.new_page()
            page.goto(twin_url, wait_until="networkidle")
            heading = page.locator(".lookback-heading")
            assert "Register unavailable" in heading.text_content(timeout=5000)
            assert "(0)" not in heading.text_content()
            assert not page.get_by_text("No temporary repairs match", exact=False).count()
            assert page.locator("svg[aria-label='Unit 5A 2D plot plan']").is_visible()
            browser.close()
    finally:
        _stop_servers(servers, threads)


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Built Twin frontend not present")
def test_map_decisions_and_url_restore_the_same_work(tmp_path, monkeypatch):
    from playwright.sync_api import expect, sync_playwright
    from urllib.parse import parse_qs, urlsplit

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    servers, threads, _, twin = _start_servers(tmp_path, with_history=True)
    errors = []
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda err: errors.append(str(err)))
            reads = []
            page.on("request", lambda req: reads.append(urlsplit(req.url).path))
            page.goto(twin, wait_until="networkidle")
            assert "/api/v1/plant/temporary-repairs" not in reads
            assert reads.count("/api/v1/plant/plot-plan") == 1
            assert reads.count("/api/v1/cut-line/compare") == 1
            assert reads.count("/api/v1/sync") <= 1

            def tab(name):
                page.get_by_role("tab", name=name, exact=True).click()

            def query():
                return {k: v[0] for k, v in parse_qs(urlsplit(page.url).query).items()}

            panel = page.get_by_role("region", name="Equipment decision")
            comparison = page.get_by_role("region", name="Scope comparison")
            expect(panel).to_contain_text("WR-5A-0171")
            expect(panel).to_contain_text("Explicit decision")
            expect(comparison).to_contain_text("$1,222,480 under budget")
            expect(page.locator(".copy-link")).to_have_accessible_name("Copy link")
            marks = page.locator(".asset-mark")
            expect(marks).to_have_count(32)
            expect(marks.locator("circle + text").first).to_be_visible()
            for tag, label, text, count in marks.evaluate_all("""els => els.map(el => [
                el.dataset.tag, el.getAttribute('aria-label'), el.textContent.trim(),
                el.querySelector('circle + text')?.textContent
            ])"""):
                assert label.startswith(f"Equipment {tag}")
                if count:
                    assert text.endswith(f"{tag} {count}")
                    assert f"{tag}, {count} linked" in label
            repairs = panel.locator("details.repair-register")
            repairs.locator("summary").click()
            search = repairs.get_by_role("searchbox", name="Search temporary repairs")
            search.fill("TR-510-03")
            expect(repairs.locator(".entry")).to_have_count(1)
            expect(repairs).to_contain_text("Outside preview")
            repairs.get_by_role("button", name="WR-5A-0016").click()
            expect(panel.get_by_role("heading", name="E-5104", exact=True)).to_be_visible()
            expect(panel).to_contain_text("16 temporary tube plugs")
            page.go_back()
            expect(panel).to_contain_text("Explicit decision")
            report = panel.get_by_role("link", name="Exchanger report, page 3")
            href = report.evaluate("(link) => link.href")
            expect(report).to_contain_text("Download archive")
            assert href.endswith("report-e5101-exchanger-fouling-ep.pdf?archive=true")
            with page.expect_download() as download:
                report.click()
            assert download.value.suggested_filename.startswith("archive-unit5a-v1-")
            assert download.value.path().read_bytes().startswith(b"%PDF")
            expect(comparison).to_contain_text("4,932")
            expect(comparison).to_contain_text("+180")
            panel.get_by_text("What counts as value?", exact=True).click()
            expect(panel).to_contain_text("No finance approval")
            expect(panel).to_contain_text("No comparable actuals")
            panel.get_by_text("Why this outage?", exact=True).click()
            for name in ("Readiness brief", "Catalyst memo"):
                source = panel.get_by_role("link", name=f"{name}, page 1")
                expect(source).to_contain_text("Download archive")
                expect(source).to_have_attribute("href", re.compile(r"\?archive=true$"))
            expect(panel).to_contain_text("Use World Model v2 for operating history")
            expect(panel).not_to_contain_text("372.44 C")
            expect(panel).not_to_contain_text("Refinery leadership used")
            expect(panel).to_contain_text("unvalidated")
            expect(panel.get_by_role("button", name="Inspect R-5102", exact=False)).to_be_visible()
            panel.get_by_text("Shared setups", exact=False).first.click()
            expect(panel).to_contain_text("1,270 h")
            expect(panel).to_contain_text("1,260 h")
            expect(panel).to_contain_text("$70,200")
            panel.get_by_text("Practice with separate examples", exact=True).click()
            panel.get_by_label("Remove E-5101A", exact=False).check()
            expect(panel).to_contain_text("$4,680 still needed")
            panel.get_by_label("Remove E-5101C", exact=False).check()
            expect(panel).to_contain_text("$4,680 released")
            expect(comparison).to_contain_text("4,932")
            expect(comparison).to_contain_text("6 crafts")
            comparison.get_by_role("button", name="Refill to budget", exact=False).click()
            expect(comparison).to_contain_text("5,112")
            comparison.get_by_text("Choose cuts", exact=False).first.click()
            comparison.get_by_role("checkbox", name="WR-5A-0171", exact=False).uncheck()
            expect(comparison).to_contain_text("3,744")
            comparison.get_by_role("button", name="All five").click()
            expect(comparison).to_contain_text("4,932")

            tab("Shift")
            expect(panel).to_contain_text("ACT-5A-150")
            expect(panel).to_contain_text("ACT-5A-140")
            expect(panel).to_contain_text("Process Safety Lead")
            active_shift = page.get_by_role("button", name="Shift 24, 112 planned")
            expect(active_shift).to_have_text("24 112")
            expect(active_shift).to_have_attribute("aria-pressed", "true")
            panel.get_by_role("button", name="Next shift").click()
            expect(panel).to_contain_text("Shift 25")
            panel.get_by_text("Handover to shift 26", exact=True).click()
            expect(panel).to_contain_text("19 to 30")
            expect(panel).to_contain_text("20 to 32")
            expect(panel).to_contain_text("No field report")
            expect(panel.locator("[data-active-overlaps]")).not_to_contain_text("ACT-5A-150")
            expect(panel.locator("[data-active-overlaps]")).to_contain_text("ACT-5A-140")
            panel.get_by_label("Review shift").select_option("29")
            expect(panel).to_contain_text("Review window ended")
            panel.get_by_label("Review shift").select_option("25")
            page.locator(".plot-svg [data-tag='E-5101B']").click()
            tab("Work pack")
            expect(panel).to_contain_text("WR-5A-0147")
            expect(panel).to_contain_text("May 17")
            expect(panel).to_contain_text("May 14")
            panel.get_by_text("Hold points and sources", exact=True).click()
            expect(panel).to_contain_text("510-PID-002 rev 1")
            expect(panel).to_contain_text("PPC-5A-EX-014 rev 2")
            expect(panel).to_contain_text("TR-510-02")
            expect(panel).to_contain_text("ACT-5A-140")
            expect(panel).to_contain_text("PTW-5A-001")
            expect(panel).to_contain_text("ACT-2025-04")
            expect(panel).to_contain_text("IRIS")
            expect(panel).to_contain_text("S20")
            expect(panel).to_contain_text("Lead Inspection Engineer")
            assert query().items() >= dict(exercise="EX-DEMO", tag="E-5101B", request="WR-5A-0147",
                                           month="T-0", shift="25", panel="pack").items()
            page.reload()
            expect(panel).to_contain_text("May 17")
            date = page.get_by_label("Evidence date", exact=True)
            date.select_option("T-3")
            expect(panel).to_contain_text("No issued work pack")
            expect(panel).not_to_contain_text("May 17")
            tab("Shift")
            expect(panel).to_contain_text("No schedule published")
            expect(panel).not_to_contain_text("ACT-5A-140")
            page.go_back()
            expect(panel).to_contain_text("No issued work pack")
            page.go_back()
            expect(panel).to_contain_text("May 17")
            assert query()["shift"] == "25"
            page.go_forward()
            expect(date).to_have_value("T-3")
            page.locator(".plot-svg [data-tag='C-5101']").click()
            tab("Job Packs & Risk")
            expect(page.get_by_label("Wave B cutoff month")).to_have_value("T-3")
            assert query()["tag"] == "C-5101"
            tab("Plot plan")
            expect(date).to_have_value("T-3")
            expect(panel.get_by_role("heading", name="C-5101", exact=True)).to_be_visible()
            page.goto(twin + "/?request=WR-5A-0147", wait_until="networkidle")
            expect(page.get_by_role("heading", name="Mapping trace")).to_be_visible()
            page.get_by_role("tab", name="Review").click()
            expect(page.get_by_role("heading", name="WR-5A-0147", exact=False)).to_be_visible()
            page.goto(twin + "/?request=WR-5A-0999", wait_until="networkidle")
            expect(page.get_by_text("WR-5A-0999 is not in this exercise.", exact=False)).to_be_visible()
            expect(page.get_by_label("Select work request", exact=True)).to_have_value("")
            assert query()["request"] == "WR-5A-0999"
            page.goto(twin + "/?month=T-9", wait_until="networkidle")
            premise = panel.locator("details").filter(has_text="Why this outage?").last
            premise.locator("summary").click()
            source = premise.get_by_role("link", name="Readiness brief, page 1")
            expect(source).to_contain_text("Download archive")
            expect(source).to_have_attribute("href", re.compile(r"\?archive=true$"))
            expect(premise).not_to_contain_text("372.44 C")
            expect(premise).to_contain_text("unvalidated", timeout=1000)
            expect(premise).not_to_contain_text("Catalyst memo")
            assert not errors
            browser.close()
    finally:
        _stop_servers(servers, threads)


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Built Twin frontend not present")
def test_phone_and_keyboard_review(tmp_path, monkeypatch):
    from playwright.sync_api import expect, sync_playwright

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    servers, threads, _, twin = _start_servers(tmp_path, with_history=True)
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": 360, "height": 800}, has_touch=True)
            page.goto(twin, wait_until="networkidle")
            tabs = page.get_by_role("tablist", name="Equipment views")
            expect(tabs).to_be_in_viewport()
            expect(page.locator(".copy-link")).to_have_accessible_name("Copy link")
            expect(page.get_by_role("button", name="Whole unit", exact=True)).to_be_visible()
            page.get_by_role("button", name="Review E-5101C", exact=True).tap()
            panel = page.get_by_role("region", name="Equipment decision")
            expect(panel.get_by_text("Should this inspection stay in scope?")).to_be_in_viewport()
            tabs.get_by_role("tab", name="Scope").press("ArrowRight")
            expect(tabs.get_by_role("tab", name="Shift")).to_be_focused()
            expect(page.get_by_role("region", name="Shift timeline")).to_be_in_viewport()
            page.keyboard.press("End")
            expect(tabs.get_by_role("tab", name="Work pack")).to_be_focused()
            page.get_by_role("button", name="Tools", exact=False).first.tap()
            page.get_by_role("button", name="Switch to light mode").tap()
            page.get_by_label("Equipment", exact=True).select_option("E-5101B")
            expect(panel).to_contain_text("May 17")
            for width in [320, 390, 700, 620, 768, 820, 1024, 1366]:
                page.set_viewport_size({"width": width, "height": 850})
                expect(tabs).to_be_visible()
                target = "Whole unit" if width <= 620 else "Focus 510-C"
                expect(page.get_by_role("button", name=target, exact=True)).to_be_visible(timeout=1800)
                assert page.evaluate("document.body.scrollWidth <= window.innerWidth"), width
            expect(panel.get_by_role("heading", name="E-5101B", exact=True)).to_be_visible()
            assert "shift=24" in page.url and "panel=pack" in page.url
            browser.close()
    finally:
        _stop_servers(servers, threads)


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Build the Twin before this test")
def test_job_pack_drafts_follow_the_revision_and_equipment(tmp_path, monkeypatch):
    from playwright.sync_api import expect, sync_playwright
    from urllib.parse import urlsplit

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    servers, threads, _, twin = _start_servers(tmp_path, with_history=True)
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": 1366, "height": 800})
            reads = []
            page.on("request", lambda req: reads.append(urlsplit(req.url).path))
            page.goto(twin + "/?view=jobpacks&tag=E-5101B&shift=25", wait_until="networkidle")
            note = page.get_by_label("Contractor field note")
            case = page.get_by_label("Discovery finding summary")
            hours = page.get_by_label("Discovery added hours")
            tag = page.get_by_label("Discovery equipment tag")
            shift = page.get_by_label("Discovery shift number")
            expect(tag).to_have_value("E-5101B")
            expect(shift).to_have_value("25")
            note.fill("Check the original record")
            case.fill("Finding on B")
            expect(hours).to_have_value("", timeout=1000)
            expect(page.get_by_label("Discovery added cost")).to_have_value("")
            expect(page.get_by_label("If-found kit code")).to_have_value("")
            post = page.get_by_role("button", name="Log discovery case")
            expect(post).to_be_disabled()
            hours.fill("18")
            expect(post).to_be_disabled()
            page.get_by_label("Discovery added cost").fill("0")
            expect(post).to_be_disabled()
            page.get_by_label("API 579 part").select_option(index=1)
            expect(post).to_be_enabled()
            selected = page.locator("tr.is-selected-row").filter(has_text="E-5101B").first
            other = page.locator("tr:not(.is-selected-row)").filter(
                has=page.locator("button.link")
            ).first
            new_tag = other.locator("td").nth(1).inner_text()
            assert new_tag and new_tag != "E-5101B"
            other.get_by_role("button").first.click()
            expect(tag).to_have_value(new_tag)
            expect(note).to_have_value("")
            expect(case).to_have_value("")
            note.fill("Check the other record")
            page.go_back()
            expect(selected).to_be_visible()
            expect(tag).to_have_value("E-5101B")
            expect(note).to_have_value("Check the original record")
            expect(case).to_have_value("Finding on B")
            expect(hours).to_have_value("18")
            assert reads.count("/api/v1/job-packs") == 1
            page.get_by_role("button", name="Issue new revision").click()
            expect(note).to_have_value("")
            expect(case).to_have_value("")
            issued = page.get_by_text("Issued immutable", exact=False)
            expect(issued).to_be_visible()
            other.get_by_role("button").first.click()
            expect(tag).to_have_value(new_tag)
            expect(issued).to_have_count(0, timeout=1000)
            page.go_back()
            expect(tag).to_have_value("E-5101B")
            page.route("**/job-packs/*/revisions?*", lambda route: route.fulfill(
                status=409, json={"detail": "Stale revision for B"}
            ))
            page.get_by_role("button", name="Issue new revision").click()
            stale = page.get_by_text("Stale revision for B", exact=False)
            expect(stale).to_be_visible()
            other.get_by_role("button").first.click()
            expect(tag).to_have_value(new_tag)
            expect(stale).to_have_count(0, timeout=1000)
            browser.close()
    finally:
        _stop_servers(servers, threads)


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Built Twin frontend not present")
def test_deferred_work_on_the_map_retains_its_obligation(tmp_path, monkeypatch):
    from playwright.sync_api import expect, sync_playwright

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    servers, threads, iw, twin = _start_servers(tmp_path, with_history=True)
    try:
        with httpx.Client(base_url=iw, timeout=30) as source:
            token = source.post("/api/v1/auth/login", json={
                "email": "ta.manager@demo.local", "password": "demo-pass-2028",
            }).raise_for_status().json()["access_token"]
            source.post("/api/v1/work-requests/bulk-decisions", headers={"Authorization": f"Bearer {token}"},
                        json={"exercise_id": "EX-DEMO", "request_ids": ["WR-5A-0147", "WR-5A-0171", "WR-5A-0199"],
                              "stage": "drb", "decision": "defer", "reason": "Review the open inspection decisions"}
                        ).raise_for_status()
        httpx.post(twin + "/api/v1/sync?exercise_id=EX-DEMO&use_ai=true", timeout=30).raise_for_status()
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.goto(twin, wait_until="networkidle")
            current = page.get_by_role("region", name="Equipment decision")
            expect(current).to_contain_text("Explicit decision")
            expect(current).to_contain_text("Deferred in IMPACT Web")
            expect(current.get_by_text("Review proposed tag", exact=True)).to_have_count(0)
            expect(current.get_by_role("button", name="Trace 0171")).to_be_visible()
            expect(current.get_by_text("Planner to confirm proposed tag", exact=False)).to_have_count(0)
            notice = page.get_by_role("region", name="Scope comparison")
            expect(notice).to_contain_text("Mandatory work outside active scope")
            retired = notice.get_by_role("button", name="WR-5A-0147", exact=False)
            expect(retired).not_to_be_visible()
            notice.get_by_text("Mandatory work outside active scope", exact=False).click()
            retired.click()
            expect(current).to_contain_text("E-5101B")
            expect(current).to_contain_text("Deferred in IMPACT Web")
            page.get_by_role("tab", name="Work pack", exact=True).click()
            expect(current).to_contain_text("Request link · Outside active scope")
            expect(current).not_to_contain_text("Reconcile this revision")
            expect(current).not_to_contain_text("issue a new immutable revision")
            expect(current).not_to_contain_text("Confirm the inspection method")
            expect(page.get_by_role("region", name="Work pack revision")).not_to_contain_text("Review changes")
            current.get_by_role("button", name="Open Job Packs & Risk").click()
            expect(page.get_by_role("button", name="Issue new revision")).to_be_disabled()
            expect(page.get_by_role("button", name="Record scope edit")).to_be_disabled()
            expect(page.get_by_label("Contractor review action").locator('option[value="acknowledge_revision"]')).to_be_disabled()
            expect(page.locator("body")).not_to_contain_text("Issue a fresh immutable revision")
            page.go_back(wait_until="networkidle")
            expect(current.get_by_text("Planner to confirm proposed tag", exact=False)).to_have_count(0)
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

            def unavailable(route):
                response = route.fetch()
                payload = response.json()
                payload.update(snapshot_status="no_active_scope", cases={})
                route.fulfill(response=response, json=payload)

            page.route("**/api/v1/cut-line/compare", unavailable)
            page.get_by_role("tab", name="Scope", exact=True).click()
            page.reload(wait_until="networkidle")
            expect(notice).to_contain_text("No active requests")
            notice.get_by_text("Mandatory work outside active scope · 2").click()
            notice.get_by_role("button", name="WR-5A-0199").click()
            expect(page.get_by_label("Select work request", exact=True)).to_have_value("WR-5A-0199")
            browser.close()
    finally:
        _stop_servers(servers, threads)


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Built Twin frontend not present")
@pytest.mark.parametrize("with_history", [True, False])
def test_unit5a_operating_panel(tmp_path, monkeypatch, with_history):
    from playwright.sync_api import expect, sync_playwright

    for key in ("WORLD_BUNDLE_DIR", "WORLD_BUNDLE_URL", "PPC_OBSERVABLE_API_URL"):
        monkeypatch.delenv(key, raising=False)
    servers, threads, _, url = _start_servers(tmp_path, with_history=with_history)
    errors = []
    shots = Path(os.environ.get("SCREENSHOT_DIR", tmp_path))
    shots.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as playwright:
            browser = _launch_chromium(playwright)
            page = browser.new_page(viewport={"width": 1380, "height": 920})
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(url + "/?view=kpis&month=T-7", wait_until="networkidle")
            panel = page.get_by_role("region", name="Unit 5A operating history")
            expect(panel).to_be_visible()
            if with_history:
                for text in ("World Model v2", "2027-09-01", "306.25 °C", "299.25 °C", "6.25 ppmw", "600 h"):
                    expect(panel).to_contain_text(text)
                expect(panel).not_to_contain_text("313.25")
            else:
                expect(panel).to_contain_text("Not established")
                expect(panel).not_to_contain_text("°C")
            screening = page.locator("section").filter(has=page.get_by_role("heading", name="API 580/581 RBSR", exact=False)).last
            if with_history:
                expect(screening).to_contain_text("D-5105")
                expect(screening).to_contain_text("Inherited assumption")
            else:
                expect(screening).to_contain_text("Not established")
            page.screenshot(path=str(shots / f"unit5a-panel-{with_history}.png"))
            if with_history:
                # Two delayed replies, then a retry of the original key. Neither the old
                # response nor an earlier success for that key can fill a pending read.
                # Hold real replies after transport completes. A cancelled read
                # can still finish decoding, even when the browser aborts fetch.
                page.evaluate("""() => {
                    const read = window.fetch.bind(window);
                    const pending = new Set(["T-5", "T-4", "T-7"]);
                    window.releaseHistory = {};
                    window.fetch = async (url, options) => {
                        const response = await read(url, options);
                        const { pathname, searchParams } = new URL(url, location.href);
                        const month = searchParams.get("as_of_month");
                        if (pathname !== "/api/v1/value" || !pending.delete(month)) return response;
                        const data = await response.json();
                        if (!response.ok || data.as_of_month !== month) throw Error("Unexpected history");
                        return new Promise(resolve => {
                            window.releaseHistory[month] = () => resolve(month === "T-7"
                                ? Response.json({detail: "Example cutoff unavailable"}, {status: 503})
                                : Response.json(data));
                        });
                    };
                }""")
                for month in ("T-5", "T-4", "T-7"):
                    page.get_by_label("Operating month").select_option(month)
                    page.wait_for_function("month => !!window.releaseHistory[month]", arg=month)
                    expect(panel.get_by_role("status")).to_contain_text(month)
                    expect(panel).not_to_contain_text("600 h")
                page.evaluate("window.releaseHistory['T-7']()")
                expect(panel.get_by_role("alert")).to_contain_text("Example cutoff unavailable")
                page.evaluate("window.releaseHistory['T-4']()")
                expect(panel.get_by_role("alert")).to_contain_text("Example cutoff unavailable")
                panel.get_by_role("button", name="Try again").click()
                expect(panel).to_contain_text("600 h")
            page.get_by_label("Operating month").select_option("T-0")
            if with_history:
                expect(panel).to_contain_text("313.25 °C")
                page.evaluate("window.releaseHistory['T-5']()")
                page.wait_for_load_state("networkidle")
                expect(panel).to_contain_text("180 h")
                main = panel.locator("dl > div").filter(has_text="Main reactor WABT")
                expect(main).to_contain_text("313.25 °C")
                expect(main).not_to_contain_text("306.25 °C")
                expect(panel.locator("dl > div").filter(has_text="Guard reactor WABT")).to_contain_text("306.25 °C")
                from world_bundle_example import planning_files, SCHEDULE

                plan = planning_files()[SCHEDULE]["economics"]
                margin = page.get_by_text("Planned outage exposure", exact=True).locator("+ dd")
                expect(margin).to_contain_text(f"{plan['planned_duration_days']} planned days")
                expect(margin).to_contain_text(f"${plan['planned_total_lpo_usd']:,.2f}")
                expect(margin).to_contain_text("Actual duration is not established")
            page.set_viewport_size({"width": 390, "height": 844})
            assert panel.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
            panel.screenshot(path=str(shots / f"unit5a-panel-phone-{with_history}.png"))
            page.set_viewport_size({"width": 1380, "height": 920})
            with page.expect_request("**/api/v1/engineering/assess*") as assessment, \
                    page.expect_request("**/api/v1/telemetry/iow*") as telemetry:
                panel.get_by_role("button", name="View operating trends").click()
            for request in (assessment, telemetry):
                assert "exercise_id=EX-DEMO" in request.value.url
            expect(page.get_by_label("Cutoff month")).to_have_value("T-0")
            if with_history:
                expect(page.get_by_label("Monitored asset")).to_have_value("R-5102")
                expect(page.get_by_text("Inherited assumption", exact=False).first).to_be_visible()
                expect(page.get_by_text("Operating limits are inherited assumptions.", exact=False)).to_be_visible()
                expect(page.get_by_text("Time above the standard limit", exact=False)).to_be_visible()
                expect(page.get_by_text("Hours on different instruments can overlap.", exact=False)).to_be_visible()
            else:
                expect(page.get_by_text("Not established", exact=False).first).to_be_visible()
            assert not errors
            browser.close()
    finally:
        _stop_servers(servers, threads)
