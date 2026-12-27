"""Check the issued PPC model through the built Twin, including the no-graphics path."""

from __future__ import annotations

from urllib.parse import urlparse

import pytest

from .test_twin_ui import TWIN_FRONTEND_DIST, _launch_chromium, _start_servers

pytestmark = pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Build the Twin first")


@pytest.fixture()
def twin(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    servers, threads, _, url = _start_servers(tmp_path, with_history=True)
    try:
        yield url
    finally:
        for server in servers:
            server.should_exit = True
        for thread in threads:
            thread.join(timeout=5)


def test_inspect_shift_in_3d_and_return(twin):
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as pw:
        browser = _launch_chromium(pw)
        page = browser.new_page(viewport={"width": 1366, "height": 830})
        paths, errors = [], []
        page.on("request", lambda req: paths.append(urlparse(req.url).path))
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(twin, wait_until="networkidle")
        assert not any("/schedule/bay/" in path or "BayScene-" in path for path in paths)
        page.get_by_role("tab", name="Shift", exact=True).click()
        expect(page.get_by_role("region", name="Shift timeline")).to_contain_text("Shift 24")
        page.get_by_role("button", name="3D bay", exact=True).click(timeout=5000)
        bay = page.get_by_role("region", name="Exchanger bay")
        canvas = bay.locator("canvas")
        expect(canvas).to_be_visible(timeout=15_000)
        expect(bay).to_contain_text("Clearance unknown")
        expect(canvas).to_have_attribute("tabindex", "0", timeout=1200)
        still = canvas.screenshot()
        canvas.press("ArrowLeft")
        assert canvas.screenshot() != still
        canvas.press("Home")
        expect(bay.get_by_role("button", name="E-5101C", exact=False)).to_have_attribute("aria-pressed", "true")
        # The middle shell lies on the optical axis of the default camera.
        canvas.click()
        expect(bay.get_by_role("button", name="E-5101B", exact=False)).to_have_attribute("aria-pressed", "true")
        bay.get_by_role("button", name="E-5101C", exact=False).click()
        expect(bay.get_by_role("button", name="E-5101C", exact=False)).to_have_attribute("aria-pressed", "true")
        expect(bay).to_contain_text("ACT-5A-150")
        expect(bay).to_contain_text("ACT-5A-140")
        expect(bay).to_contain_text("ACT-5A-210")
        page.get_by_role("button", name="Next shift").click()
        expect(bay).not_to_contain_text("ACT-5A-210")
        expect(page.get_by_role("button", name="Shift 25,", exact=False)).to_contain_text("90")
        expect(bay).not_to_contain_text("ACT-5A-150")
        expect(bay).to_contain_text("ACT-5A-140")
        bay.get_by_role("button", name="E-5101B", exact=False).click()
        panel = page.get_by_role("region", name="Equipment decision")
        expect(panel.get_by_role("heading", name="E-5101B")).to_be_visible()
        page.get_by_role("tab", name="Work pack").click()
        expect(panel).to_contain_text("May 17")
        assert "bay=1" in page.url and "shift=25" in page.url and "request=WR-5A-0147" in page.url
        expect(canvas).to_be_visible()
        bay.get_by_role("button", name="Zoom in").click()
        bay.get_by_role("button", name="Reset view").click()
        bay.get_by_role("button", name="Elevation", exact=True).click()
        expect(bay.get_by_role("img", name="PPC bay elevation")).to_be_visible()
        bay.get_by_role("button", name="3D", exact=True).click()
        expect(canvas).to_be_visible()
        assert paths.count("/api/v1/schedule/bay/model") == 1
        page.reload(wait_until="networkidle")
        expect(canvas).to_be_visible()
        expect(bay.get_by_role("button", name="E-5101B", exact=False)).to_have_attribute("aria-pressed", "true")
        bay.get_by_role("button", name="Plot plan", exact=True).click()
        expect(page.locator(".plot-svg [data-tag='E-5101B']")).to_have_attribute("aria-pressed", "true")
        assert "bay=" not in page.url and "shift=25" in page.url and "request=WR-5A-0147" in page.url
        page.go_back()
        expect(canvas).to_be_visible()
        page.get_by_label("Evidence date").select_option("T-3")
        expect(canvas).to_have_count(0)
        expect(page.get_by_role("button", name="3D bay", exact=True)).to_have_count(0)
        expect(panel).to_contain_text("No issued work pack")
        assert "bay=" not in page.url
        assert not errors
        browser.close()


def test_no_webgl_uses_only_authorized_elevation(twin):
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as pw:
        browser = _launch_chromium(pw)
        page = browser.new_page(viewport={"width": 360, "height": 800}, has_touch=True)
        paths = []
        page.on("request", lambda req: paths.append(urlparse(req.url).path))
        page.add_init_script("""const create = HTMLCanvasElement.prototype.getContext;
        HTMLCanvasElement.prototype.getContext = function(kind, ...args) {
            return kind.startsWith('webgl') ? null : create.call(this, kind, ...args);
        };""")
        page.goto(twin + "/?panel=shift&bay=1&tag=E-5101A", wait_until="networkidle")
        bay = page.get_by_role("region", name="Exchanger bay")
        picture = bay.get_by_role("img", name="PPC bay elevation")
        expect(picture).to_be_visible()
        assert picture.evaluate("node => node.naturalWidth > 0")
        expect(bay).to_contain_text("3D unavailable")
        assert not any(path.endswith("/model") or "BayScene-" in path for path in paths)
        bay.get_by_role("button", name="E-5101B").tap()
        expect(bay.get_by_role("button", name="E-5101B")).to_have_attribute("aria-pressed", "true")
        assert page.evaluate("document.body.scrollWidth <= window.innerWidth")
        page.get_by_label("Equipment", exact=True).select_option("C-5101")
        expect(bay).to_have_count(0)
        assert "bay=" not in page.url
        browser.close()


def test_open_schedule_shows_same_shift_and_budget_basis(twin):
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as pw:
        browser = _launch_chromium(pw)
        page = browser.new_page(viewport={"width": 1280, "height": 840})
        page.goto(twin + "/?panel=shift&shift=25&tag=E-5101B", wait_until="networkidle")
        page.get_by_role("button", name="Full schedule", exact=False).click()
        crew = page.get_by_role("region", name="Selected shift")
        expect(crew).to_contain_text("Shift 25", timeout=10_000)
        expect(crew).to_contain_text("90 planned")
        expect(crew).to_contain_text("14 inspectors")
        expect(crew).to_contain_text("Area review stays open")
        expect(page.get_by_text("$145/h", exact=False)).to_be_visible()
        crew.get_by_role("button", name="Back to shift").click()
        expect(page.get_by_role("region", name="Equipment decision")).to_contain_text("Shift 25")
        assert "tag=E-5101B" in page.url
        browser.close()


def test_study_retry_and_canceled_download_after_cutoff(twin):
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as pw:
        browser = _launch_chromium(pw)
        page = browser.new_page(viewport={"width": 1280, "height": 840})
        errors, models = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/schedule/bay/study?*", lambda route: route.fulfill(status=404), times=1)
        page.route("**/schedule/bay/model?*", lambda route: models.append(route))
        page.goto(twin + "/?panel=shift&bay=1&tag=E-5101C", wait_until="networkidle")
        bay = page.get_by_role("region", name="Exchanger bay")
        expect(bay.get_by_role("alert")).to_contain_text("Could not load")
        assert not models
        with page.expect_request("**/schedule/bay/model?*"):
            bay.get_by_role("button", name="Retry").click()
        expect(bay.get_by_role("img")).to_be_visible()
        with page.expect_event("requestfailed", predicate=lambda r: "/schedule/bay/model" in r.url):
            page.get_by_label("Evidence date").select_option("T-3")
        expect(bay).to_have_count(0)
        assert "bay=" not in page.url and not errors
        browser.close()
