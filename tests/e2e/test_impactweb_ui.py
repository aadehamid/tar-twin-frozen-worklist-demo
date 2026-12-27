"""End-to-end Playwright interaction & visual layout tests for IMPACT Web UI."""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "apps" / "impactweb" / "backend"
FRONTEND_DIST = BACKEND_DIR / "impactweb" / "frontend"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_server(tmp_path: Path):
    import uvicorn

    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    from impactweb.app import create_app

    port = _free_port()
    app = create_app(
        database_url=f"sqlite:///{tmp_path / 'impactweb-e2e.db'}",
        scenario_dir=REPO_ROOT / "data" / "scenario",
        auth_mode="local",
        frontend_dist_dir=FRONTEND_DIST,
    )
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.time() + 15.0
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started, "IMPACT Web server failed to start"
    return server, thread, f"http://127.0.0.1:{port}"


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


@pytest.mark.skipif(not (FRONTEND_DIST / "index.html").exists(), reason="Built IMPACT Web frontend not present")
def test_request_shows_only_recorded_twin_references(tmp_path, monkeypatch):
    from playwright.sync_api import expect, sync_playwright

    monkeypatch.setenv("TWIN_RAISE_TOKEN", "test-reference-writer")
    server, thread, base = _start_server(tmp_path)
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": 320, "height": 640})
            login = page.request.post(f"{base}/api/v1/auth/login", data={
                "email": "j.planner@demo.local", "password": "demo-pass-2028",
            })
            assert login.ok
            # Use the issued E-5101B revision and a scheduled activity on the same equipment.
            pack, activity = "WP-5A-E5101B-REV1", "ACT-5A-140"
            for version, (wp, task) in enumerate([("", ""), (pack, ""), (pack, activity), ("", activity)]):
                if version:
                    write = page.request.post(
                        f"{base}/api/v1/twin/writeback", headers={"Authorization": "Bearer test-reference-writer"},
                        data={
                            "request_id": "WR-5A-0147", "expected_version": 1, "expected_epoch": 1,
                            "expected_metadata_version": version - 1, "verified_tag": "E-5101B",
                            "disposition": "needs_review", "on_behalf_of": login.json()["user"]["id"],
                            "work_package_id": wp, "schedule_activity_id": task,
                            "rationale": "Record the available references for inspection review",
                        },
                    )
                    assert write.ok, write.text()
                page.goto(base)
                page.get_by_role("button", name="Work requests (200)").click()
                page.get_by_label("Search work requests").fill("WR-5A-0147")
                page.get_by_role("button", name="WR-5A-0147", exact=True).click()
                drawer = page.get_by_role("dialog", name="Work request WR-5A-0147")
                expect(drawer).to_be_visible()
                text = drawer.inner_text()
                assert "null" not in text and "schema slots" not in text
                assert "Saving creates a new version." in text
                for label, value, present in [("Work package", pack, bool(wp)), ("Schedule activity", activity, bool(task))]:
                    assert (label in text) == present
                    assert (value in text) == present
                assert drawer.locator(".drawer-body").evaluate("el => el.scrollWidth <= el.clientWidth")
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)


@pytest.mark.skipif(not (FRONTEND_DIST / "index.html").exists(), reason="Built IMPACT Web frontend not present")
def test_open_request_and_return_by_keyboard(tmp_path):
    from playwright.sync_api import expect, sync_playwright

    server, thread, base_url = _start_server(tmp_path)
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.goto(base_url)
            rows = page.get_by_role("table")
            area = rows.get_by_role("button", name="510-C", exact=True)
            expect(area).to_be_visible()
            area.press("Enter")
            expect(page.get_by_label("Filter by area")).to_have_value("510-C")
            page.get_by_role("button", name="Dashboard").press("Enter")
            rows.get_by_role("button", name="Fixed equipment", exact=True).press("Space")
            expect(page.get_by_label("Filter by discipline team")).to_have_value("fixed_equipment")
            page.get_by_role("button", name="Clear filters").press("Enter")
            page.get_by_label("Search work requests").fill("WR-5A-0147")
            work = rows.get_by_role("button", name="WR-5A-0147", exact=True)
            work.press("Enter")
            drawer = page.get_by_role("dialog", name="Work request WR-5A-0147")
            expect(drawer.locator(":focus")).to_have_count(1)
            docs = drawer.get_by_role("button", name="Documents")
            expect(docs).to_be_in_viewport()
            docs.press("Enter")
            viewer = page.get_by_role("dialog", name="Supporting documents viewer")
            expect(viewer.get_by_role("button", name="Close", exact=True)).to_be_focused()
            page.keyboard.press("Escape")
            expect(docs).to_be_focused()
            page.keyboard.press("Escape")
            expect(work).to_be_focused()

            guide = page.get_by_role("button", name="? Guide", exact=True)
            guide.press("Enter")
            close = page.get_by_role("dialog").get_by_role("button", name="Close", exact=True)
            expect(close).to_be_in_viewport()
            close.press("Enter")
            expect(guide).to_be_focused()

            # An accidental Escape (including a second one) must not discard typed work.
            def keep_draft(prompt):
                assert prompt.type == "confirm" and "Discard" in prompt.message
                prompt.dismiss()

            work.press("Enter")
            title = drawer.get_by_label("Title", exact=True)
            title.fill("Inspect E-5101B")
            for _ in range(3):
                page.once("dialog", keep_draft)
                page.keyboard.press("Escape")
                expect(title).to_have_value("Inspect E-5101B")
                expect(title).to_be_focused()
            page.once("dialog", lambda prompt: prompt.accept())
            drawer.get_by_role("button", name="Close", exact=True).click()
            expect(work).to_be_focused()

            create = page.get_by_role("button", name="New work request")
            create.press("Enter")
            new = page.get_by_role("dialog", name="New work request")
            expect(new.get_by_role("button", name="Close", exact=True)).to_be_in_viewport()
            submit = new.get_by_role("button", name="Create work request")
            submit.scroll_into_view_if_needed()
            expect(submit).to_be_in_viewport(ratio=1)
            description = new.get_by_label("Scope description")
            description.fill("Inspect E-5101B")
            for _ in range(3):
                page.once("dialog", keep_draft)
                page.keyboard.press("Escape")
                expect(description).to_have_value("Inspect E-5101B")
                expect(description).to_be_focused()
            page.once("dialog", lambda prompt: prompt.accept())
            new.get_by_role("button", name="Cancel").press("Enter")
            expect(create).to_be_focused()
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)


@pytest.mark.skipif(not (FRONTEND_DIST / "index.html").exists(), reason="Built IMPACT Web frontend not present")
def test_impactweb_all_frontend_interactions(tmp_path: Path):
    from playwright.sync_api import expect, sync_playwright

    screenshot_dir_env = os.environ.get("SCREENSHOT_DIR", "")
    screenshot_dir = Path(screenshot_dir_env) if screenshot_dir_env else tmp_path / "shots"
    screenshot_dir.mkdir(parents=True, exist_ok=True)

    server, thread, base_url = _start_server(tmp_path)
    console_errors: list[str] = []
    page_errors: list[str] = []

    try:
        with sync_playwright() as p:
            browser = _launch_chromium(p)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            # 1. Open directly into Dashboard
            page.goto(base_url, wait_until="networkidle")
            page.get_by_text("Work requests (200)").wait_for(timeout=10_000)
            assert page.get_by_text("System of record for TAR-5A-2028").is_visible()
            assert page.get_by_text("Open for review").is_visible()
            target = page.get_by_text("Freeze target", exact=False).first
            assert target.inner_text() == "Freeze target 2028-03-15 · Planned start 2028-05-01"
            page.screenshot(path=str(screenshot_dir / "impactweb-desktop-open.png"))

            # Scroll and capture scrolled view
            page.evaluate("window.scrollTo(0, 420)")
            page.wait_for_timeout(150)
            page.screenshot(path=str(screenshot_dir / "impactweb-desktop-scrolled.png"))
            page.evaluate("window.scrollTo(0, 0)")

            # 2. Click Area 510-C on Dashboard -> jumps to filtered Work requests
            page.locator("table.data-table tbody tr").filter(has_text="510-C").first.click()
            page.get_by_role("heading", name="Work requests").wait_for()
            assert page.get_by_label("Filter by area").input_value() == "510-C"
            page.get_by_role("button", name="Clear filters").click()
            assert page.get_by_text("Showing 200 of 200").is_visible()

            # 3. Search WR-5A-0147, open drawer, inspect "View in twin", edit free-text equipment + craft hours
            page.get_by_label("Search work requests").fill("WR-5A-0147")
            page.locator("table.data-table tbody tr").filter(has_text="WR-5A-0147").first.click()
            drawer = page.get_by_role("dialog", name="Work request WR-5A-0147")
            drawer.wait_for()
            twin_href = drawer.get_by_role("link", name="View in twin").get_attribute("href")
            assert twin_href == "/twin/?exercise=EX-DEMO&request=WR-5A-0147"
            page.screenshot(path=str(screenshot_dir / "impactweb-drawer.png"))

            drawer.get_by_label("Equipment text (free text, no catalog lookup)").fill(
                "feed effluent exchanger middle shell revised"
            )
            page.once("dialog", lambda prompt: prompt.dismiss())
            page.mouse.click(20, 180)  # Outside the drawer.
            page.once("dialog", lambda prompt: prompt.dismiss())
            drawer.get_by_role("button", name="Close", exact=True).click()
            expect(drawer.get_by_label("Equipment text (free text, no catalog lookup)")).to_have_value(
                "feed effluent exchanger middle shell revised"
            )
            drawer.get_by_role("button", name="Save changes").click()
            expect(drawer.get_by_role("status")).to_contain_text("Saved WR-5A-0147 (now v2).")
            drawer.get_by_role("button", name="Dismiss").press("Enter")
            expect(drawer.get_by_role("status")).to_be_empty()
            drawer.get_by_role("button", name="Close").click()

            # 4. New work request -> test synthetic-data filter block, then create valid synthetic request
            page.get_by_role("button", name="New work request").click()
            new_dlg = page.get_by_role("dialog", name="New work request")
            new_dlg.wait_for()
            new_dlg.get_by_label("Title").fill("ExxonMobil Baytown valve tie-in")
            new_dlg.get_by_label("Equipment text (free text)").fill("HV-5101")
            new_dlg.get_by_label("Scope description").fill("Blocked real company test")
            page.once("dialog", lambda prompt: prompt.dismiss())
            page.mouse.click(20, 180)
            expect(new_dlg.get_by_label("Scope description")).to_have_value("Blocked real company test")
            new_dlg.get_by_role("button", name="Create work request").click()
            expect(new_dlg.get_by_role("status")).to_contain_text("Synthetic-data filter blocked")
            expect(new_dlg.get_by_role("status")).to_be_in_viewport()

            new_dlg.get_by_label("Title").fill("Inspect E-5101B channel head stud bolts")
            new_dlg.get_by_label("Equipment text (free text)").fill("E-5101B channel head")
            new_dlg.get_by_label("Scope description").fill("Ultrasonic check on channel stud bolts during turnaround")
            new_dlg.get_by_role("button", name="Create work request").click()
            created = page.get_by_role("dialog", name="Work request WR-5A-0201")
            expect(created.get_by_role("status")).to_contain_text("Created work request WR-5A-0201.")
            expect(created).to_have_accessible_description("Created work request WR-5A-0201.")
            created.get_by_role("button", name="Close").click()
            page.get_by_label("Search work requests").fill("")

            # 5. Switch persona to DRB Member -> recommend accept on WR-5A-0147
            page.get_by_label("Active persona").select_option("drb.member@demo.local")
            page.get_by_text("Signed in as drb.member@demo.local.").wait_for()
            page.get_by_role("button", name="Review queue").click()
            page.get_by_label("Search review queue").fill("WR-5A-0147")
            row_147 = page.locator("table.data-table tbody tr").filter(has_text="WR-5A-0147").first
            row_147.get_by_role("button", name="Recommend accept").click()
            page.get_by_text("Recommendation: Accept (v2)").wait_for()

            # 6. Switch back to TA Manager -> final accept -> edit -> verify Needs re-review
            page.get_by_label("Active persona").select_option("ta.manager@demo.local")
            page.get_by_text("Signed in as ta.manager@demo.local.").wait_for()
            row_147.get_by_role("button", name="Final accept").click()
            page.get_by_text("Final: Accept (v2)").wait_for()

            page.get_by_role("button", name="Work requests (201)").click()
            page.get_by_label("Search work requests").fill("WR-5A-0147")
            page.locator("table.data-table tbody tr").filter(has_text="WR-5A-0147").first.click()
            d2 = page.get_by_role("dialog", name="Work request WR-5A-0147")
            d2.get_by_label("Title").fill("Pull E-5101B middle bundle and hydrotest revised")
            d2.get_by_role("button", name="Save changes").click()
            expect(d2.get_by_role("status")).to_contain_text("Saved WR-5A-0147 (now v3).")
            assert d2.get_by_text("Prior review decision is stale").is_visible()
            d2.get_by_role("button", name="Close").click()

            # 7. Dashboard -> bulk DRB accept & Freeze work list
            page.get_by_role("button", name="Dashboard").click()
            page.get_by_role("button", name="Simulate DRB accept all").click()
            page.get_by_text("Recorded final DRB accept").wait_for()
            page.get_by_role("button", name="Freeze work list").click()
            page.get_by_text("Work list frozen as FRZ-EX-DEMO-V1").wait_for()

            # 8. Change requests -> raise post-freeze CR -> approve it
            page.get_by_role("button", name="Change requests (0)").click()
            page.get_by_role("button", name="Raise change request").click()
            page.get_by_label("Target work request").select_option("WR-5A-0152")
            hours = page.get_by_label("Hours delta")
            cost = page.get_by_label("Cost delta (USD)")
            assert hours.input_value() == cost.input_value() == ""
            duration = page.get_by_label("Schedule impact in days")
            assert duration.input_value() == ""
            hours.fill("40")
            cost.fill("9000")
            duration.fill("0.5")
            page.get_by_label("Target work request").select_option("WR-5A-0053")
            assert hours.input_value() == cost.input_value() == duration.input_value() == ""
            hours.fill("-1")
            assert hours.evaluate("(e) => e.checkValidity()")
            page.get_by_label("Change type").select_option("add")
            assert hours.input_value() == cost.input_value() == duration.input_value() == ""
            hours.fill("140")
            cost.fill("32900")
            page.locator("#cr-area").select_option("510-G")
            page.locator("#cr-source-group").select_option("operations")
            page.get_by_label("Title").fill("Add nozzle N3 inspection on C-5101")
            page.get_by_label("Equipment text (free text)").fill("C-5101 nozzle N3")
            page.get_by_label("Justification").fill("Shares entry, scaffold, and isolation envelope ENV-510-06")
            assert not duration.evaluate("(e) => e.checkValidity()")
            duration.fill("0")
            page.get_by_role("button", name="Submit change request").click()
            page.get_by_text("Raised pending change request CR-5A-").wait_for()
            assert page.locator("table.data-table tbody tr").filter(has_text="IMPACT Web").first.is_visible()
            assert page.get_by_text("Estimate · $32,900 · 0 days").is_visible()

            page.locator("table.data-table tbody tr").first.get_by_role("button", name="Approve").click()
            page.get_by_text("marked approved.").wait_for()
            page.screenshot(path=str(screenshot_dir / "impactweb-changes.png"))

            # 9. Toggle twin write-through off and back on (defaults on per D9)
            page.get_by_role("button", name="Turn off").click()
            page.get_by_text("Twin write-through switch is now off.").wait_for()
            page.get_by_role("button", name="Turn on").click()
            page.get_by_text("Twin write-through switch is now on.").wait_for()

            # 9b. Supporting documents viewer drawer
            page.get_by_role("button", name="Documents", exact=True).click()
            docs_dlg = page.get_by_role("dialog", name="Supporting documents viewer")
            docs_dlg.wait_for(timeout=10_000)
            docs_dlg.get_by_text("C-5101 Nozzle N3", exact=False).first.wait_for(timeout=10_000)
            page.screenshot(path=str(screenshot_dir / "impactweb-documents-drawer.png"))
            docs_dlg.get_by_role("button", name="Close", exact=True).click()

            # 10. Mobile viewport check (390x844) -> zero horizontal overflow
            page.set_viewport_size({"width": 390, "height": 844})
            page.get_by_role("button", name="Dashboard").click()
            page.wait_for_timeout(150)
            overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            assert overflow <= 1, f"Mobile horizontal overflow detected: {overflow}px"
            page.screenshot(path=str(screenshot_dir / "impactweb-mobile.png"))

            # 11. Prefixed /impactweb/ mount loads and communicates with /impactweb/api/v1/...
            page.set_viewport_size({"width": 1440, "height": 900})
            page.goto(f"{base_url}/impactweb/", wait_until="networkidle")
            # One pre-freeze addition and the new scope just approved.
            page.get_by_text("Work requests (202)").wait_for(timeout=10_000)

            browser.close()

        unexpected_console = [e for e in console_errors if "422 (Unprocessable Entity)" not in e]
        assert unexpected_console == [], f"Unexpected browser console errors: {unexpected_console}"
        assert page_errors == [], f"Uncaught page errors: {page_errors}"
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_operator_guide_grant_and_revoke_in_separate_browsers(tmp_path: Path, monkeypatch):
    from secrets import token_urlsafe
    import httpx
    from playwright.sync_api import sync_playwright

    password = token_urlsafe(24)
    owner, reader = "facilitator@demo.local", "visitor@example.test"
    monkeypatch.setenv("JWT_SECRET", token_urlsafe(48))
    monkeypatch.setenv("FACILITATOR_PASSWORD", password)
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    monkeypatch.setenv("RUNBOOK_OWNER_EMAIL", owner)
    server, thread, url = _start_server(tmp_path)
    try:
        token = httpx.post(url + "/api/v1/auth/login", json={"email": owner, "password": password}).json()
        individual = httpx.post(url + "/api/v1/admin/local-users", headers={
            "Authorization": "Bearer " + token["access_token"]
        }, json={"email": reader, "full_name": "Guest Reader", "role": "viewer",
                 "exercise_id": "EX-DEMO", "expires_in_hours": 24}).json()
        with sync_playwright() as p:
            browser = _launch_chromium(p)
            admin = browser.new_page(viewport={"width": 1440, "height": 900})
            guest = browser.new_page(viewport={"width": 390, "height": 844})
            for page in (guest, admin):
                page.set_default_timeout(7000)
                page.goto(url + "/operator")
                page.locator("#login").wait_for()
                assert not page.locator("iframe").get_attribute("srcdoc")

            def sign_in(page, email, secret):
                page.get_by_label("Email", exact=True).fill(email)
                page.get_by_label("Password").fill(secret)
                page.get_by_role("button", name="Sign in").click()

            sign_in(guest, reader, individual["generated_password"])
            guest.get_by_role("alert").wait_for()
            assert not guest.locator("#book").is_visible()
            sign_in(admin, owner, password)
            admin.frame_locator("#book").get_by_role("heading", name="Operator runbook", level=1).wait_for()
            guide = admin.frame_locator("#book")
            guide.get_by_role("link", name="3. Access and sharing", exact=True).click()
            guide.locator("#access:focus").wait_for()
            assert guide.locator("#access").evaluate("(node) => node.getBoundingClientRect().top < innerHeight")
            guide.get_by_role("link", name="Operator Runbook", exact=True).click()
            guide.locator("#top:focus").wait_for()
            assert guide.locator("#top").evaluate("(node) => node.getBoundingClientRect().top >= 0")
            admin.get_by_text("Manage access").click()
            admin.get_by_label("Account email").fill(reader)
            admin.get_by_text("Grant access", exact=True).click()
            revoke = admin.get_by_role("button", name=f"Revoke access for {reader}")
            revoke.wait_for()
            sign_in(guest, reader, individual["generated_password"])
            guest.frame_locator("#book").get_by_role("heading", name="Operator runbook", level=1).wait_for()
            assert not guest.locator("#manage").is_visible()
            assert guest.evaluate("document.body.scrollWidth <= innerWidth")
            revoke.click()
            revoke.wait_for(state="detached")
            guest.evaluate("window.dispatchEvent(new Event('focus'))")
            guest.locator("#book").wait_for(state="hidden")
            assert guest.locator("#book").get_attribute("srcdoc") is None
            assert guest.request.get(url + "/runbook.html").status in (401, 403)
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
