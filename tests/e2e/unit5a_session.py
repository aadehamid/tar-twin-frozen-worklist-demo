"""One temporary server pair per test module and a new guest page per test."""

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
