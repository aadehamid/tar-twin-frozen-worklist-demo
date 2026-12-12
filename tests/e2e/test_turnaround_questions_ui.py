"""Read questions as one conversation without saving a transcript or making implicit model calls."""
import re

import pytest

from .test_twin_ui import TWIN_FRONTEND_DIST, _launch_chromium, _start_servers


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Build the Twin first")
@pytest.mark.parametrize("width", [1280, 390])
def test_follow_up_and_clear_in_the_inspector(tmp_path, monkeypatch, width):
    from playwright.sync_api import expect, sync_playwright

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    servers, threads, _, url = _start_servers(tmp_path)
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": width, "height": 850})
            errors, calls = [], []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: calls.append(r.post_data_json)
                    if r.url.endswith("/planning/answer") else None)
            page.goto(url + "/?view=plot&ask=1", wait_until="networkidle")
            panel = page.get_by_role("region", name="Planning answer")
            question = panel.get_by_role("textbox", name="Planning question")
            question.fill("How many active work requests by area?")
            question.press("Enter")
            table = panel.get_by_role("table").first
            expect(table).to_contain_text("510-C")
            expect(table).to_contain_text("46")
            expect(panel).to_contain_text("200")
            question.fill("What about the total direct hours there?")
            question.press("Enter")
            expect(panel).to_contain_text("26,464")
            assert calls[-1]["turn"] and "work requests" not in str(calls[-1])
            panel.get_by_text(re.compile("Earlier question")).first.click()
            expect(panel.get_by_text("How many active work requests by area?", exact=True)).to_be_visible()
            assert "hours" not in page.url and "510-C" not in page.url
            assert not page.evaluate("JSON.stringify([localStorage,sessionStorage]).includes('work requests by area')")
            panel.get_by_role("button", name="Start over").click()
            expect(question).to_have_value("")
            expect(question).to_be_focused()
            expect(panel).not_to_contain_text("26,464")
            question.fill("What should management decide next?")
            question.press("Enter")
            expect(panel).to_contain_text("Obtain the board disposition", timeout=6000)
            panel.get_by_role("button", name="Show sources").click()
            report = panel.get_by_role("link", name="Exchanger report, page 3")
            expect(report).to_have_attribute("href", re.compile(r"report-e5101-exchanger-fouling-ep\.pdf#page=3$"))
            expect(panel.get_by_role("link", name="Repair register, page 3")).to_have_count(0)
            panel.get_by_role("button", name="Start over").click()
            expect(question).to_have_value("")
            question.fill("What if we lose two scaffolding crews?")
            question.press("Enter")
            expect(panel).to_contain_text("people per crew")
            question.fill("6 people per crew for 4 shifts")
            question.press("Enter")
            expect(panel).to_contain_text("576")
            expect(panel).to_contain_text("19,480")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            page.get_by_role("tab", name="Shift", exact=True).click()
            expect(panel).not_to_contain_text("19,480")
            expect(question).to_have_value("")
            panel.get_by_role("button", name="What if ACT-5A-140 slips by 2 shifts?").click(timeout=3500)
            expect(panel).to_contain_text("PTW-5A-001")
            expect(panel).to_contain_text("56")
            headline = panel.get_by_role("table", name="Affected activities")
            expect(headline).to_be_visible()
            caption = headline.locator("caption")
            assert caption.bounding_box()["height"] < 60
            reviews = panel.get_by_role("table", name="Reviews required")
            expect(reviews).not_to_be_visible()
            panel.get_by_text("Reviews required", exact=True).first.click()
            expect(reviews).to_be_visible()
            assert not panel.evaluate("""n => [...n.querySelectorAll('td, caption, summary')]
                .some(e => e.clientWidth && e.scrollWidth > e.clientWidth + 2)""")
            page.get_by_role("button", name="Ask the Twin", exact=True).click()
            select = page.get_by_role("combobox", name="Review shift")
            select.select_option("25")
            crew = page.locator("details").filter(has=page.get_by_text("Crews and dependencies", exact=True))
            crew.get_by_text("Crews and dependencies", exact=True).click(timeout=4000)
            expect(crew).not_to_contain_text("U5A-210-N")
            assert crew.get_by_text("Crews and dependencies", exact=True).evaluate(
                "n => getComputedStyle(n).float === 'none'")
            expect(crew).to_contain_text("ACT-5A-140")
            select.select_option("26")
            expect(crew).to_contain_text("U5A-210-N1")
            expect(crew).to_contain_text("ACT-5A-180")
            select.select_option("17")
            expect(crew).to_contain_text("108")
            expect(crew).to_contain_text("boilermaker", ignore_case=True)
            select.select_option("4")
            expect(crew).to_contain_text("Operations")
            expect(crew).to_contain_text("sweep")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            assert not errors and all(c["use_live_ai"] is False for c in calls)
            browser.close()
    finally:
        for server in servers:
            server.should_exit = True
        for thread in threads:
            thread.join(5)
