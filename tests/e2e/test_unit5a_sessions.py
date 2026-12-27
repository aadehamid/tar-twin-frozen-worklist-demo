"""Browser flows use a real local, authenticated GET of an invented export."""

import pytest

from .test_twin_ui import TWIN_FRONTEND_DIST, _launch_chromium, _start_servers, _stop_servers

pytestmark = pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Build the Twin first")


@pytest.fixture(scope="module")
def live_twin(tmp_path_factory):
    from playwright.sync_api import sync_playwright

    with pytest.MonkeyPatch.context() as env:
        env.setenv("DEMO_OPEN_ACCESS", "true")
        env.setenv("PPC_ROLE", "Planner")
        servers, threads, _, twin = _start_servers(tmp_path_factory.mktemp("live"), live_history=True)
        try:
            with sync_playwright() as pw:
                browser = _launch_chromium(pw)
                yield browser, twin
                browser.close()
        finally:
            _stop_servers(servers, threads)


@pytest.fixture()
def guest(live_twin):
    browser, url = live_twin
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.set_default_timeout(8000)
    try:
        page.goto(url + "/twin/?view=kpis", wait_until="networkidle")
        yield page
    finally:
        page.close()


def login(page):
    from playwright.sync_api import expect

    page.get_by_role("button", name="Sign in", exact=True).first.click()
    form = page.get_by_role("dialog", name="Sign in to Twin")
    form.get_by_label("Account").select_option("facilitator@demo.local")
    form.get_by_role("button", name="Sign in", exact=True).click()
    expect(form).to_have_count(0)
    expect(page.get_by_label("Acting as role")).to_be_visible()


def test_graph_reloads_after_a_live_role_change(guest):
    from playwright.sync_api import expect

    page = guest
    loads = []

    def record(response):
        if "/api/v1/graph/export.cypher?" in response.url:
            headers = response.request.all_headers()
            loads.append((response.status, headers.get("x-act-as-role"),
                          headers.get("authorization", "").startswith("Bearer ")))

    page.context.on("response", record)
    login(page)
    page.get_by_role("tab", name="Graph", exact=True).click()
    ready = page.get_by_text("Relate WASM ready", exact=False)
    expect(ready).to_be_visible(timeout=10000)
    assert loads[-1] == (200, "admin_all", True)
    with page.context.expect_event("response", predicate=lambda r: "/graph/export.cypher?" in r.url):
        page.get_by_label("Acting as role").select_option("viewer")
    expect(ready).to_be_visible(timeout=10000)
    assert loads[-1] == (200, "viewer", True)


def test_live_change_request_can_sign_in_and_reload(guest):
    from playwright.sync_api import expect

    guest.get_by_role("button", name="Raise change request (C-5101 N3)").click()
    modal = guest.get_by_role("dialog", name="Raise change request for C-5101")
    modal.get_by_role("button", name="Sign in as J. Planner").click()
    expect(modal).to_contain_text("matched requests")
    expect(modal.get_by_role("alert")).to_have_count(0)
    expect(guest.get_by_role("button", name="J. Planner", exact=True)).to_be_visible()


def test_failed_role_refresh_cannot_keep_a_previous_baseline(guest):
    from playwright.sync_api import expect

    def baseline(route):
        if route.request.headers.get("x-act-as-role") == "viewer":
            route.fulfill(status=503, json={"detail": "Example baseline unavailable"})
        else:
            route.fulfill(json=dict(frozen=True, freeze_id="EXAMPLE-LOCKED", baseline_item_count=8, baseline_hours=11))

    guest.route("**/api/v1/baseline?*", baseline)
    login(guest)
    expect(guest.get_by_text("Freeze EXAMPLE-LOCKED", exact=False)).to_be_visible()
    guest.get_by_label("Acting as role").select_option("viewer")
    expect(guest.get_by_text("Example baseline unavailable", exact=False).first).to_be_visible()
    expect(guest.locator("main")).not_to_contain_text("EXAMPLE-LOCKED")
    expect(guest.locator("main")).not_to_contain_text("Not frozen yet")


def test_failed_budget_refresh_does_not_show_another_cap(guest):
    from playwright.sync_api import expect

    login(guest)
    guest.get_by_role("tab", name="Execution & Ledgers").click()
    expect(guest.get_by_label("Selected shift", exact=True)).to_be_visible()
    guest.route("**/schedule/cutline-optimize?*", lambda route: route.fulfill(
        status=503, json={"detail": "Example budget unavailable"}))
    guest.get_by_label("Schedule direct budget cap").select_option("2500000")
    expect(guest.get_by_text("Example budget unavailable", exact=False)).to_be_visible()
    expect(guest.get_by_label("Selected shift", exact=True)).to_have_count(0)
