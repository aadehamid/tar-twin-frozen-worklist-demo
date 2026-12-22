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

            # 4. Changing the budget slider updates the context sent and drives the answer rows & basis.
            starters.get_by_role("button", name="Compare the scope options", exact=True).click()
            expect(panel).to_contain_text("Budget $22,000,000.", timeout=6000)
            rows_22 = panel.get_by_role("table", name="Scope options").inner_text()

            page.get_by_role("button", name="$20M", exact=True).click()
            expect(slider).to_have_value("20000000")
            expect(panel).to_contain_text("$20.00M target", timeout=5000)
            expect(panel).to_contain_text("No verified savings", timeout=5000)
            assert requests[-1]["view"] == "clusters"
            assert requests[-1]["budget_usd"] == 20_000_000
            panel.locator(".answer-questions").get_by_role("button", name="Compare the scope options", exact=True).click()
            expect(panel).to_contain_text("Budget $20,000,000.", timeout=6000)
            expect(panel).not_to_contain_text("Budget $22,000,000.")
            assert panel.get_by_role("table", name="Scope options").inner_text() != rows_22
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


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Build the Twin first")
def test_clusters_resets_hidden_plot_plan_state(tmp_path, monkeypatch):
    from playwright.sync_api import expect, sync_playwright

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    servers, threads, _, url = _start_servers(tmp_path)
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": 1366, "height": 850})
            errors, answer_requests, compare_requests, simops_paths = [], [], [], []
            on_clusters = False

            def on_request(r):
                path = urlparse(r.url).path
                if path.endswith("/planning/answer"):
                    answer_requests.append(r.post_data_json)
                elif on_clusters and path.endswith("/cut-line/compare"):
                    compare_requests.append(r.post_data_json)
                elif on_clusters and path.endswith("/schedule/simops"):
                    simops_paths.append(path)

            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", on_request)

            page.goto(url + "/?view=plot&scenario=mandatory&preset=last_five&bay=1", wait_until="networkidle")
            on_clusters = True
            page.get_by_role("tab", name="Clusters & cut line", exact=True).click()
            expect(page.get_by_role("heading", name="Clusters and cut line", exact=True)).to_be_visible(timeout=5000)

            page.get_by_role("button", name="Ask the Twin", exact=True).click()
            panel = page.get_by_role("region", name="Planning answer")
            expect(panel).to_contain_text("No verified savings", timeout=5000)
            panel.locator(".answer-questions").get_by_role("button", name="Compare the scope options", exact=True).click()
            expect(panel.get_by_role("table", name="Scope options")).to_be_visible(timeout=6000)

            assert not simops_paths
            assert compare_requests and all(r["preset"] == "bay" for r in compare_requests)
            assert answer_requests and all(
                r["view"] == "clusters" and r["preset"] == "bay" and r["scenario"] == "hold"
                for r in answer_requests
            )
            assert not errors
            browser.close()
    finally:
        for server in servers:
            server.should_exit = True
        for thread in threads:
            thread.join(5)


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Build the Twin first")
def test_clusters_admin_sign_in_for_ai_without_409(tmp_path, monkeypatch):
    import json

    from playwright.sync_api import expect, sync_playwright

    from .test_twin_ui import TWIN_BACKEND_DIR

    monkeypatch.syspath_prepend(str(TWIN_BACKEND_DIR))
    from twin import planning_answers
    from twin.matcher import AiClientConfig

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    monkeypatch.setenv("FACILITATOR_PASSWORD", "example-for-test-only")
    monkeypatch.setenv("TWIN_PLANNING_AI_ONLY", "true")
    monkeypatch.setattr(AiClientConfig, "from_env", lambda: AiClientConfig(
        api_key="test", chat_url="https://example.invalid", reason_model="planner",
        decider_url="https://example.invalid", decider_model="bounded",
    ))

    def classify(cfg, payload, **kw):
        options = payload["questions"]["topic"]["criteria"]
        probs = {k: float(k == "analysis") for k in options}
        return {"answers": {"topic": {"choice": "analysis", "type": "choice", "confidence": 1.0,
                                       "probabilities": probs}}}, "bounded", 10

    def compose(cfg, **kw):
        return json.dumps({
            "action": "execute",
            "route": "table",
            "table_plan": {"reads": [{"source": "setups", "op": "count", "by": "kind"}]},
        }), False

    monkeypatch.setattr(planning_answers, "call_live_decider", classify)
    monkeypatch.setattr(planning_answers, "call_live_ai_chat", compose)
    servers, threads, _, url = _start_servers(tmp_path)
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": 1366, "height": 850})
            errors, statuses = [], []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("response", lambda r: statuses.append(r.status)
                    if urlparse(r.url).path.endswith("/planning/answer") else None)

            page.goto(url + "/?view=clusters&ask=1", wait_until="networkidle")
            panel = page.get_by_role("region", name="Planning answer")
            expect(panel).to_contain_text("No verified savings", timeout=5000)
            expect(panel).not_to_contain_text("Sync IMPACT Web")
            expect(panel.get_by_role("button", name="Ask external AI")).to_have_count(0)

            # Issue a real guest conversation turn token before signing in as admin.
            panel.locator(".answer-questions").get_by_role("button", name="Show shared setups by kind").click()
            expect(panel.get_by_role("table", name="Shared setups")).to_be_visible(timeout=5000)

            panel.get_by_role("button", name="Admin sign-in for AI").click()
            login = page.get_by_role("dialog", name="Sign in to Twin")
            login.get_by_role("combobox").select_option(value="facilitator@demo.local")
            login.get_by_label("Password").fill("example-for-test-only")
            login.get_by_role("button", name="Sign in").click()
            expect(login).to_have_count(0)

            live = panel.get_by_role("button", name="Ask external AI")
            expect(live).to_be_visible(timeout=5000)
            query = panel.get_by_role("textbox", name="Planning question")
            query.fill("Show shared setups by kind")
            live.click()
            expect(panel).to_contain_text("Question · Live AI", timeout=5000)
            expect(panel.get_by_role("table", name="Shared setups")).to_be_visible(timeout=5000)

            assert statuses and all(s == 200 for s in statuses)
            assert not errors
            browser.close()
    finally:
        for server in servers:
            server.should_exit = True
        for thread in threads:
            thread.join(5)


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Build the Twin first")
@pytest.mark.parametrize("width", [1366, 390])
def test_ask_twin_drawer_on_pid_and_graph_with_sheet_context(tmp_path, monkeypatch, width):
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

            # 1. P&ID shows active sheet/envelope/tag and sheet-specific starter prompts.
            page.goto(url + "/?view=pid&sheet=510-PID-002&tag=E-5101C", wait_until="networkidle")
            launch = page.get_by_role("button", name="Ask the Twin", exact=True)
            panel = page.get_by_role("region", name="Planning answer")
            expect(launch).to_be_visible(timeout=5000)
            launch.click()
            expect(panel).to_contain_text("510-PID-002", timeout=5000)
            expect(panel).to_contain_text("E-5101C", timeout=5000)
            expect(panel.get_by_role("button", name="Which equipment is on 510-PID-002?")).to_be_visible()

            panel.get_by_role("button", name="Which equipment is on 510-PID-002?").click()
            eq_table = panel.get_by_role("table", name="Equipment tags")
            expect(eq_table).to_be_visible(timeout=5000)
            s2_rows = set(eq_table.locator("tbody tr td:first-child").all_inner_texts())
            assert s2_rows
            assert requests[-1]["view"] == "pid"
            assert requests[-1]["sheet"] == "510-PID-002"
            assert requests[-1]["tag"] == "E-5101C"

            # Switching P&ID sheet updates starter prompt, bound sheet context, and rendered table rows.
            page.get_by_role("tab", name="510-PID-001").click()
            expect(panel.get_by_role("button", name="Which equipment is on 510-PID-001?")).to_be_visible(timeout=5000)
            panel.get_by_role("button", name="Which equipment is on 510-PID-001?").click()
            expect(eq_table).to_be_visible(timeout=5000)
            s1_rows = set(eq_table.locator("tbody tr td:first-child").all_inner_texts())
            assert s1_rows and s1_rows != s2_rows
            assert requests[-1]["sheet"] == "510-PID-001"

            # Highlight an isolation envelope and confirm it binds into the drawer payload and rows.
            env_card = page.get_by_text("ENV-510-01").locator("..")
            env_card.get_by_role("button", name="Highlight").click()
            expect(panel).to_contain_text("ENV-510-01", timeout=5000)
            expect(panel.get_by_role("button", name="Which equipment is in ENV-510-01?")).to_be_visible()
            panel.get_by_role("button", name="Which equipment is in ENV-510-01?").click()
            expect(eq_table).to_be_visible(timeout=5000)
            env_rows = set(eq_table.locator("tbody tr td:first-child").all_inner_texts())
            assert env_rows and env_rows != s2_rows
            assert requests[-1]["envelope"] == "ENV-510-01"

            # Switching to 510-PID-005 drops off-sheet envelopes (ENV-510-01/ENV-510-02) from the drawer and request.
            page.get_by_role("tab", name="510-PID-005").click()
            expect(panel).to_contain_text("510-PID-005", timeout=5000)
            expect(panel).not_to_contain_text("ENV-510-01")
            expect(panel).not_to_contain_text("ENV-510-02")
            panel.get_by_role("button", name="Which equipment is on 510-PID-005?").click()
            expect(eq_table).to_be_visible(timeout=5000)
            assert requests[-1]["sheet"] == "510-PID-005"
            assert "envelope" not in requests[-1]

            if width == 390:
                overflow = page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
                assert overflow, "P&ID Ask the Twin drawer overflows horizontally at 390px"

            # Escape collapses the drawer and restores focus.
            panel.get_by_role("textbox", name="Planning question").press("Escape")
            expect(launch).to_be_focused()
            expect(panel).to_have_count(0)

            # 2. Plant graph mounts Ask the Twin separately above Graph Query workbench.
            page.goto(url + "/?view=graph&sheet=510-PID-002&tag=E-5101C", wait_until="networkidle")
            g_launch = page.get_by_role("button", name="Ask the Twin", exact=True)
            expect(g_launch).to_be_visible(timeout=8000)
            expect(page.get_by_role("region", name="Text-to-Cypher showcase")).to_be_visible(timeout=8000)
            g_launch.click()
            expect(panel).to_contain_text("Graph context", timeout=5000)
            panel.get_by_role("button", name="Show relief links").click()
            expect(panel.get_by_role("table", name="Relief links")).to_be_visible(timeout=5000)
            assert requests[-1]["view"] == "graph"
            assert requests[-1]["sheet"] == "510-PID-002"

            # Loading Plant graph with a different sheet updates starter prompt and bound request payload.
            page.goto(url + "/?view=graph&sheet=510-PID-001&tag=E-5101C&ask=1", wait_until="networkidle")
            expect(panel).to_contain_text("510-PID-001", timeout=8000)
            panel.get_by_role("button", name="Which equipment is on 510-PID-001?").click()
            expect(panel.get_by_role("table", name="Equipment tags")).to_be_visible(timeout=5000)
            assert requests[-1]["view"] == "graph"
            assert requests[-1]["sheet"] == "510-PID-001"

            if width == 390:
                overflow = page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
                assert overflow, "Plant graph Ask the Twin drawer overflows horizontally at 390px"

            assert not errors
            browser.close()
    finally:
        for server in servers:
            server.should_exit = True
        for thread in threads:
            thread.join(5)


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Build the Twin first")
def test_explore_bar_ai_opens_ask_twin_in_place_across_four_views(tmp_path, monkeypatch):
    from playwright.sync_api import expect, sync_playwright

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    servers, threads, _, url = _start_servers(tmp_path)
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": 1366, "height": 850})
            errors, requests, adhoc_requests = [], [], []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: (
                requests.append(r.post_data_json)
                if urlparse(r.url).path.endswith("/planning/answer")
                else adhoc_requests.append(r.url)
                if urlparse(r.url).path.endswith("/explore/adhoc-cypher")
                else None
            ))

            for view, query_text, expected_marker in [
                ("plot", "What changes next shift?", "Next shift"),
                ("clusters", "Show shared setups by kind", "Shared setups"),
                ("pid", "Which equipment is on 510-PID-002?", "Equipment tags"),
                ("graph", "Show relief links", "Relief links"),
            ]:
                before = len(requests)
                page.goto(f"{url}/?view={view}&sheet=510-PID-002", wait_until="networkidle")
                explore_input = page.get_by_label("Explore Unit 5A in plain English")
                explore_input.fill(query_text)
                ask_btn = page.get_by_role("button", name="Ask this page")
                expect(ask_btn).to_have_text("Ask this page")
                ask_btn.click()

                panel = page.get_by_role("region", name="Planning answer")
                expect(panel).to_be_visible(timeout=5000)
                expect(panel).to_contain_text(expected_marker, timeout=5000)
                assert f"view={view}" in page.url
                assert len(requests) == before + 1
                assert requests[-1]["view"] == view
                assert requests[-1]["question"] == query_text
                assert requests[-1].get("use_live_ai") is False
                assert not adhoc_requests

            # Out-of-scope views keep no Ask the Twin drawer and keep Graph Query routing label.
            for out_view in ("trace", "review", "lab", "kpis", "debrief", "telemetry", "jobpacks", "execution"):
                page.goto(f"{url}/?view={out_view}", wait_until="networkidle")
                expect(page.get_by_role("button", name="Ask the Twin", exact=True)).to_have_count(0)
                qg_btn = page.get_by_role("button", name="Query graph")
                expect(qg_btn).to_be_visible()
                expect(qg_btn).to_have_text("Query graph")

            # Verify Query graph actually posts to adhoc-cypher and jumps to view=graph.
            page.goto(f"{url}/?view=review", wait_until="networkidle")
            page.get_by_label("Explore Unit 5A in plain English").fill("Show all boundary valves on ENV-510-02")
            page.get_by_role("button", name="Query graph").click()
            page.wait_for_function("() => window.location.search.includes('view=graph')", timeout=5000)
            assert len(adhoc_requests) == 1

            # Holding adhoc-cypher in flight on view=graph must not overwrite, clobber, or disable "Ask this page".
            held_routes = []
            page.route("**/api/v1/explore/adhoc-cypher", lambda route: held_routes.append(route))
            try:
                page.goto(f"{url}/?view=graph", wait_until="networkidle")
                explore_input = page.get_by_label("Explore Unit 5A in plain English")
                explore_input.fill("Show relief links")
                cypher_input = page.get_by_label("Ask Unit 5A graph in plain English")
                cypher_input.fill("Show all boundary valves on ENV-510-02")
                with page.expect_request("**/api/v1/explore/adhoc-cypher"):
                    page.get_by_role("button", name="Run Text-to-Cypher").click()
                expect(page.get_by_role("button", name="Translating...")).to_be_visible(timeout=5000)
                expect(explore_input).to_have_value("Show relief links")
                ask_btn = page.get_by_role("button", name="Ask this page")
                expect(ask_btn).to_have_text("Ask this page")
                expect(ask_btn).to_be_enabled()
                before_inflight = len(requests)
                ask_btn.click()
                panel = page.get_by_role("region", name="Planning answer")
                expect(panel).to_contain_text("Relief links", timeout=5000)
                assert len(requests) == before_inflight + 1
                assert requests[-1]["question"] == "Show relief links"
                assert requests[-1].get("use_live_ai") is False
                assert held_routes
            finally:
                while held_routes:
                    held_routes.pop().continue_()
                page.unroute("**/api/v1/explore/adhoc-cypher")
            expect(page.get_by_role("button", name="Run Text-to-Cypher")).to_be_visible(timeout=5000)

            assert not errors
            browser.close()
    finally:
        for server in servers:
            server.should_exit = True
        for thread in threads:
            thread.join(5)


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Build the Twin first")
def test_explore_bar_ai_does_not_leak_stale_question_after_signed_out_close(tmp_path, monkeypatch):
    from playwright.sync_api import expect, sync_playwright

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "false")
    monkeypatch.setenv("FACILITATOR_PASSWORD", "example-for-test-only")
    servers, threads, _, url = _start_servers(tmp_path)
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": 1366, "height": 850})
            requests = []
            page.on("request", lambda r: requests.append(r.post_data_json)
                    if urlparse(r.url).path.endswith("/planning/answer") else None)

            page.goto(url + "/?view=pid&sheet=510-PID-002", wait_until="networkidle")
            page.get_by_label("Explore Unit 5A in plain English").fill("Show relief links")
            page.get_by_role("button", name="Ask this page").click()

            panel = page.get_by_role("region", name="Planning answer")
            expect(panel).to_contain_text("Sign in", timeout=5000)
            # Collapse drawer before signing in; stale askLaunch must be cleared.
            page.get_by_role("button", name="Ask the Twin", exact=True).click()
            expect(panel).to_have_count(0)

            page.get_by_role("button", name="Sign in").click()
            login = page.get_by_role("dialog", name="Sign in to Twin")
            login.get_by_role("combobox").select_option(value="facilitator@demo.local")
            login.get_by_label("Password").fill("example-for-test-only")
            login.get_by_role("button", name="Sign in").click()
            expect(login).to_have_count(0)

            page.get_by_role("button", name="Ask the Twin", exact=True).click()
            expect(panel).to_contain_text("Local evidence", timeout=5000)
            # Default empty-question brief ran; stale "Show relief links" launch was cleared.
            assert requests and requests[-1]["question"] == ""
            assert all(r.get("question") != "Show relief links" for r in requests)
            browser.close()
    finally:
        for server in servers:
            server.should_exit = True
        for thread in threads:
            thread.join(5)


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Build the Twin first")
def test_clusters_out_of_range_budget_from_explore_does_not_422(tmp_path, monkeypatch):
    from playwright.sync_api import expect, sync_playwright

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    servers, threads, _, url = _start_servers(tmp_path)
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": 1366, "height": 850})
            errors, requests, statuses = [], [], []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: requests.append(r.post_data_json)
                    if urlparse(r.url).path.endswith("/planning/answer") else None)
            page.on("response", lambda r: statuses.append(r.status)
                    if urlparse(r.url).path.endswith("/planning/answer") else None)

            page.goto(url + "/?view=clusters&ask=1", wait_until="networkidle")
            panel = page.get_by_role("region", name="Planning answer")
            expect(panel).to_contain_text("$22.00M target", timeout=5000)

            explore_input = page.get_by_label("Explore Unit 5A in plain English")
            explore_btn = page.get_by_role("button", name="Explore", exact=True)

            explore_input.fill("What drops below a $0M cut line?")
            explore_btn.click()
            expect(panel).to_contain_text("$0.00M target (out of range)", timeout=5000)
            expect(panel).to_contain_text("No verified savings", timeout=5000)
            assert "budget_usd" not in requests[-1]

            count_before_600 = len(requests)
            explore_input.fill("Test $600M budget cut line")
            explore_btn.click()
            expect(panel).to_contain_text("$600.00M target (out of range)", timeout=5000)
            panel.locator(".answer-questions").get_by_role("button", name="Show shared setups by kind").click()
            expect(panel.get_by_role("table", name="Shared setups")).to_be_visible(timeout=5000)
            assert len(requests) > count_before_600
            assert "budget_usd" not in requests[-1]

            assert statuses and all(s == 200 for s in statuses)
            assert not errors
            browser.close()
    finally:
        for server in servers:
            server.should_exit = True
        for thread in threads:
            thread.join(5)


