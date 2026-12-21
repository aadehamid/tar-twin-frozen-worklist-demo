"""Shared collapsible Ask the Twin drawer works on Plot plan and Clusters and cut line."""
import re
from urllib.parse import urlparse

import pytest

from .test_twin_ui import TWIN_FRONTEND_DIST, _launch_chromium, _start_servers

CLUSTERS_STARTERS = [
    ("Show shared setups by kind", "Shared setups"),
    ("Compare the scope options", "Scope options"),
    ("Which trades exceed capacity?", "Trade hours"),
    ("What if the budget is $20M?", "Repriced scope"),
]


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Build the Twin first")
@pytest.mark.parametrize("width", [1366, 390])
def test_shared_ask_twin_drawer_on_plot_and_clusters(tmp_path, monkeypatch, width):
    from playwright.sync_api import expect, sync_playwright

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    servers, threads, _, url = _start_servers(tmp_path)
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": width, "height": 850})
            errors, requests = [], []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: requests.append(r.post_data_json)
                    if urlparse(r.url).path.endswith("/planning/answer") else None)

            # 1. Plot plan keeps existing Scope/Shift/Work pack drawer context.
            page.goto(url + "/?view=plot&panel=scope&tag=E-5101C&request=WR-5A-0171", wait_until="networkidle")
            launch = page.get_by_role("button", name="Ask the Twin", exact=True)
            panel = page.get_by_role("region", name="Planning answer")
            expect(launch).to_be_visible(timeout=4000)
            launch.click()
            expect(panel).to_contain_text("WR-5A-0171", timeout=5000)
            assert requests[-1]["view"] == "plot"
            assert requests[-1]["tag"] == "E-5101C"
            assert requests[-1]["panel"] == "scope"
            assert "budget_usd" not in requests[-1]
            # Collapse with Escape before switching to Clusters and cut line.
            panel.get_by_role("textbox", name="Planning question").press("Escape")
            expect(panel).to_have_count(0)
            expect(launch).to_be_focused()

            # 2. Switch to Clusters and cut line. No answer request fires while collapsed.
            before_switch = len(requests)
            page.get_by_role("tab", name="Clusters & cut line", exact=True).click()
            expect(page.get_by_role("heading", name="Clusters and cut line", exact=True)).to_be_visible(timeout=5000)
            slider = page.get_by_role("slider", name="Turnaround budget target in USD")
            expect(slider).to_have_value("22000000")
            assert len(requests) == before_switch

            # Open drawer and verify context payload + URL sync.
            clusters_launch = page.get_by_role("button", name="Ask the Twin", exact=True)
            clusters_launch.click()
            expect(page).to_have_url(re.compile(r"[?&]view=clusters(&|$)"))
            expect(page).to_have_url(re.compile(r"[?&]ask=1(&|$)"))
            expect(panel).to_contain_text("Unit-wide", timeout=5000)
            expect(panel).to_contain_text("$22.00M target")
            expect(panel).to_contain_text("No verified savings", timeout=5000)
            assert requests[-1]["view"] == "clusters"
            assert requests[-1]["tag"] is None
            assert requests[-1]["request_id"] is None
            assert requests[-1]["budget_usd"] == 22_000_000

            # Capture baseline read-only controls state.
            initial_slider = slider.input_value()
            status_panel = page.locator(".metrics-strip").first
            initial_status = status_panel.inner_text()

            # 3. Every tailored Clusters starter prompt returns a grounded table without mutating controls.
            starters = panel.locator(".answer-questions")
            for prompt, table_title in CLUSTERS_STARTERS:
                starters.get_by_role("button", name=prompt, exact=True).click()
                expect(panel.get_by_role("table", name=table_title)).to_be_visible(timeout=6000)
                assert requests[-1]["view"] == "clusters"
                assert requests[-1]["tag"] is None
                assert requests[-1]["budget_usd"] == 22_000_000
                assert slider.input_value() == initial_slider
                assert status_panel.inner_text() == initial_status
                expect(page.get_by_role("radio", name="Dollar budget ($)")).to_be_checked()

            # 3b. Read-only check with an active what-if toggle & hours mode target: replies never mutate them.
            keep_btn = page.get_by_role("button", name="Keep", exact=True).first
            keep_btn.click()
            expect(page.get_by_role("button", name="Reset set (1 kept, 0 cut)")).to_be_visible(timeout=5000)
            page.get_by_role("radio", name="Man-hours & craft caps (h)").click()
            hours_slider = page.get_by_role("slider", name="Turnaround man-hours target")
            expect(hours_slider).to_have_value("45000")
            starters.get_by_role("button", name="Show shared setups by kind", exact=True).click()
            expect(panel.get_by_role("table", name="Shared setups")).to_be_visible(timeout=6000)
            expect(page.get_by_role("radio", name="Man-hours & craft caps (h)")).to_be_checked()
            expect(hours_slider).to_have_value("45000")
            expect(page.get_by_role("button", name="Reset set (1 kept, 0 cut)")).to_be_visible()
            page.get_by_role("radio", name="Dollar budget ($)").click()
            page.get_by_role("button", name="Reset set (1 kept, 0 cut)").click()

            # 4. Changing the budget slider updates the context sent on the next question.
            page.get_by_role("button", name="$20M", exact=True).click()
            expect(slider).to_have_value("20000000")
            expect(panel).to_contain_text("$20.00M target", timeout=5000)
            expect(panel).to_contain_text("No verified savings", timeout=5000)
            assert requests[-1]["view"] == "clusters"
            assert requests[-1]["budget_usd"] == 20_000_000

            # Ensure no horizontal overflow at either viewport width.
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

            # Collapse with Escape and restore focus.
            panel.get_by_role("textbox", name="Planning question").press("Escape")
            expect(panel).to_have_count(0)
            expect(clusters_launch).to_be_focused()

            assert requests and all(r.get("use_live_ai") is False for r in requests)
            assert not errors
            browser.close()
    finally:
        for server in servers:
            server.should_exit = True
        for thread in threads:
            thread.join(5)
