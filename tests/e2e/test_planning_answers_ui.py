"""Ask a question without changing the work list or losing the selected record."""
import re
from urllib.parse import urlparse

import pytest

from .test_twin_ui import TWIN_FRONTEND_DIST, _launch_chromium, _start_servers


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Build the Twin first")
def test_planning_answers_follow_the_map(tmp_path, monkeypatch):
    from playwright.sync_api import expect, sync_playwright

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    servers, threads, _, url = _start_servers(tmp_path)
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": 1366, "height": 850})
            errors, requests = [], []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: requests.append(r.post_data_json)
                    if urlparse(r.url).path.endswith("/planning/answer") else None)
            page.goto(url, wait_until="networkidle")
            assert not requests
            launch = page.get_by_role("button", name="Ask the Twin", exact=True)
            panel = page.get_by_role("region", name="Planning answer")
            expect(launch).to_be_visible(timeout=3000)
            launch.press("Enter")
            expect(panel).to_contain_text("WR-5A-0171")
            expect(panel).to_contain_text("4,932")
            expect(page).to_have_url(re.compile(r"[?&]ask=1(&|$)"))
            panel.get_by_role("button", name="Show sources").click()
            expect(panel.get_by_role("link", name="Exchanger report, page 3")).to_have_attribute(
                "href", re.compile(r"\.pdf#page=3$")
            )
            query = panel.get_by_role("textbox", name="Planning question")
            query.fill("Which crews are over capacity?")
            local_btn = panel.get_by_role("button", name="Ask (no AI)", exact=True)
            expect(local_btn).to_have_text("Ask (no AI)")
            local_btn.click()
            expect(panel).to_contain_text("scaffolder")
            page.route("**/planning/answer", lambda route: route.fulfill(
                status=409, json={"detail": "The work list changed."}
            ), times=1)
            query.fill("What can Finance count?")
            query.press("Enter")
            expect(panel).to_contain_text("The work list changed.")
            panel.get_by_role("button", name="Refresh plan").click()
            expect(panel).to_contain_text("70,200")
            expect(query).to_have_value("What can Finance count?")
            panel.get_by_role("button", name="Show sources").click()
            for n in (2, 3):
                expect(panel.get_by_role("link", name=f"Board minutes, page {n}")).to_be_visible()
            saved = page.url
            assert "crews" not in saved and "Finance" not in saved
            page.reload(wait_until="networkidle")
            expect(panel).to_contain_text("Scope challenge")
            expect(query).to_have_value("")
            page.get_by_role("button", name="Refill to budget", exact=False).first.click()
            expect(panel).to_contain_text("180")
            expect(panel).not_to_contain_text("4,932")
            page.get_by_role("tab", name="Shift", exact=True).click()
            expect(panel).to_contain_text("6 people")
            page.get_by_role("button", name="Next shift", exact=True).click()
            expect(panel).to_contain_text("no crew")
            expect(panel).to_contain_text("clearance")
            page.set_viewport_size({"width": 375, "height": 812})
            page.goto(url + "/?view=plot&panel=pack&tag=E-5101B&request=WR-5A-0147", wait_until="networkidle")
            launch.click()
            expect(panel).to_contain_text("IRIS")
            query.fill("Is the spare ready?")
            query.press("Enter")
            expect(panel).to_contain_text("May 17")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            page.get_by_label("Evidence date", exact=True).select_option("T-3")
            expect(panel).to_contain_text("No issued")
            expect(panel).not_to_contain_text("IRIS")
            expect(panel).not_to_contain_text("May 17")
            query.press("Escape")
            expect(launch).to_be_focused()
            expect(panel).to_have_count(0)
            page.goto(url + "/?view=plot&panel=shift&tag=E-5101B&request=WR-5A-0147&ask=1&shift=25&cuts=WR-5A-0016",
                      wait_until="networkidle")
            expect(panel).to_contain_text("no crew")
            assert requests[-1]["panel"] == "shift" and not requests[-1].get("expected_snapshot")
            page.get_by_role("tab", name="Work pack", exact=True).click()
            expect(panel).to_contain_text("IRIS")
            panel.get_by_role("button", name="Brief the turnaround manager").click()
            expect(panel).to_contain_text("Manager brief")
            expect(panel).to_contain_text("IRIS")
            expect(panel).to_contain_text("no crew")
            expect(panel).not_to_contain_text("4,932")
            panel.get_by_role("button", name="Use preset cuts").click()
            expect(panel).to_contain_text("Work pack review")
            expect(panel).to_contain_text("IRIS")
            assert "cuts=" not in page.url
            assert requests and all(r.get("use_live_ai") is False for r in requests)
            assert not errors
            browser.close()
    finally:
        for server in servers:
            server.should_exit = True
        for thread in threads:
            thread.join(5)


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Build the Twin first")
@pytest.mark.parametrize("width", [1280, 390])
def test_live_planning_requires_an_explicit_signed_in_request(tmp_path, monkeypatch, width):
    from threading import Event

    from playwright.sync_api import expect, sync_playwright

    from .test_twin_ui import TWIN_BACKEND_DIR

    monkeypatch.syspath_prepend(str(TWIN_BACKEND_DIR))
    from twin import planning_answers
    from twin.matcher import AiClientConfig

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    monkeypatch.setenv("FACILITATOR_PASSWORD", "example-for-test-only")
    monkeypatch.setenv("TWIN_PLANNING_AI_ONLY", "true")
    monkeypatch.setattr(AiClientConfig, "from_env", lambda: AiClientConfig(
        api_key="test", chat_url="https://example.invalid", reason_model="brief",
        decider_url="https://example.invalid", decider_model="bounded",
    ))
    calls = []
    resume = Event()

    def classify(cfg, payload, **kw):
        calls.append("decision")
        assert resume.wait(10)
        probs = {k: float(k == "capacity") for k in planning_answers.TOPICS}
        return {"answers": {"topic": {"choice": "capacity", "type": "choice", "confidence": 1,
                                       "probabilities": probs}}}, "bounded", 10

    def compose(cfg, **kw):
        calls.append("explanation")
        return ('["capacity", "workload"]' if len(calls) == 2 else "invented"), False

    monkeypatch.setattr(planning_answers, "call_live_decider", classify)
    monkeypatch.setattr(planning_answers, "call_live_ai_chat", compose)
    servers, threads, _, url = _start_servers(tmp_path)
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": width, "height": 850})
            page.goto(url, wait_until="networkidle")
            page.get_by_role("button", name="Ask the Twin").click()
            panel = page.get_by_role("region", name="Planning answer")
            live = panel.get_by_role("button", name="Ask external AI")
            expect(live).to_have_count(0)
            panel.get_by_role("button", name="Admin sign-in for AI").click()
            login = page.get_by_role("dialog", name="Sign in to Twin")
            login.get_by_role("combobox").select_option(value="facilitator@demo.local")
            login.get_by_label("Password").fill("example-for-test-only")
            login.get_by_role("button", name="Sign in").click()
            expect(login).to_have_count(0)
            expect(live).to_be_in_viewport()
            expect(panel).to_contain_text("synthetic data")
            panel.get_by_role("button", name="Can we free a crew?").click()
            expect(panel).to_contain_text("scaffolder")
            assert not calls
            # A second tap at phone width used to hit a suggestion that moved
            # under the pointer, replacing the pending answer with a different one.
            live.scroll_into_view_if_needed()
            box = live.bounding_box()
            assert box
            try:
                page.mouse.dblclick(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                expect(live).to_be_disabled(timeout=3000)
                expect(panel.get_by_role("button", name="What can Finance count?")).to_be_disabled()
            finally:
                resume.set()
            expect(panel).to_contain_text("Question · Live AI")
            expect(live).to_be_enabled()
            expect(panel).to_contain_text("Brief · Live AI")
            expect(panel).to_contain_text("TR-510-03")
            expect(panel).to_contain_text("4,932")
            assert calls == ["decision", "explanation"]
            live.click()
            expect(panel).to_contain_text("Brief · Local fallback")
            expect(panel).not_to_contain_text("invented")
            expect(page).to_have_url(re.compile(r"[?&]ask=1(&|$)"))
            assert "live" not in page.url
            page.get_by_role("tab", name="Work pack").click()
            expect(panel).to_contain_text("Local evidence")
            assert calls == ["decision", "explanation"] * 2
            browser.close()
    finally:
        for server in servers:
            server.should_exit = True
        for thread in threads:
            thread.join(5)


@pytest.mark.skipif(not (TWIN_FRONTEND_DIST / "index.html").exists(), reason="Build the Twin first")
def test_clarification_choice_executes_without_llm_and_followups_preserve_live(tmp_path, monkeypatch):
    import json

    from playwright.sync_api import expect, sync_playwright

    from .test_twin_ui import TWIN_BACKEND_DIR

    monkeypatch.syspath_prepend(str(TWIN_BACKEND_DIR))
    from twin import planning_answers
    from twin.matcher import AiClientConfig

    monkeypatch.setenv("DEMO_OPEN_ACCESS", "true")
    monkeypatch.setenv("FACILITATOR_PASSWORD", "example-for-test-only")
    monkeypatch.setenv("TWIN_PLANNING_AI_ONLY", "true")
    monkeypatch.setattr(AiClientConfig, "from_env", staticmethod(lambda: AiClientConfig(
        api_key="test", chat_url="https://example.invalid", reason_model="planner",
    )))
    llm_calls = []
    replies = [
        json.dumps({
            "action": "clarify",
            "route": "none",
            "reason_code": "ambiguous",
            "options": [
                {
                    "route": "table",
                    "table_plan": {
                        "reads": [{"source": "work", "op": "count", "where": [{"field": "hours", "op": ">", "value": "500"}]}]
                    },
                },
                {
                    "route": "table",
                    "table_plan": {
                        "reads": [{"source": "work", "op": "count", "where": [{"field": "risk", "op": "=", "value": "High"}]}]
                    },
                },
            ],
        }),
        json.dumps({
            "action": "execute",
            "route": "table",
            "table_plan": {
                "reads": [{"source": "work", "op": "count", "by": "area"}]
            },
        }),
        json.dumps({
            "action": "execute",
            "route": "table",
            "table_plan": {
                "reads": [{
                    "source": "work", "op": "list", "measure": "hours",
                    "selection_mode": "top", "limit": 3, "from_prior": "leading_group",
                }]
            },
        }),
    ]

    def fake_chat(cfg, **kw):
        llm_calls.append(kw["user_prompt"])
        return replies.pop(0), False

    monkeypatch.setattr(planning_answers, "call_live_ai_chat", fake_chat)
    servers, threads, _, url = _start_servers(tmp_path)
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            page = browser.new_page(viewport={"width": 1280, "height": 850})
            answer_posts = []
            page.on("request", lambda r: answer_posts.append(r.post_data_json)
                    if urlparse(r.url).path.endswith("/planning/answer") else None)
            page.goto(url, wait_until="networkidle")
            page.get_by_role("button", name="Ask the Twin").click()
            panel = page.get_by_role("region", name="Planning answer")
            panel.get_by_role("button", name="Admin sign-in for AI").click()
            login = page.get_by_role("dialog", name="Sign in to Twin")
            login.get_by_role("combobox").select_option(value="facilitator@demo.local")
            login.get_by_label("Password").fill("example-for-test-only")
            login.get_by_role("button", name="Sign in").click()
            expect(login).to_have_count(0)

            query = panel.get_by_role("textbox", name="Planning question")
            query.fill("How many jobs are over 500 hours or high risk?")
            panel.get_by_role("button", name="Ask external AI").click()
            group = panel.get_by_role("group", name="Clarification options")
            expect(group).to_be_visible(timeout=5000)
            assert len(llm_calls) == 1

            # Click the first clarification option: must execute with 0 extra LLM calls.
            group.get_by_role("button").first.click()
            expect(panel.locator(".answer-reading")).to_contain_text("500", timeout=5000)
            assert len(llm_calls) == 1
            assert answer_posts[-1].get("choice_id") == "choice_1"

            # Changing selection after a clarification pick clears the old clarified answer with no 409 replay.
            page.get_by_role("button", name="Refill to budget", exact=False).first.click()
            expect(panel.locator(".answer-reading")).to_have_count(0, timeout=5000)
            expect(panel).not_to_contain_text("409")
            assert len(llm_calls) == 1

            # Ask a live area count that returns a follow-up button, then click the follow-up.
            query.fill("How many active work requests by area?")
            panel.get_by_role("button", name="Ask external AI").click()
            followup = panel.get_by_role("button", name="Show the top 3 jobs there by hours")
            expect(followup).to_be_visible(timeout=5000)
            assert len(llm_calls) == 2

            followup.click()
            expect(panel.locator(".answer-reading")).to_contain_text("top 3", timeout=5000)
            assert len(llm_calls) == 3
            assert answer_posts[-1].get("use_live_ai") is True
            browser.close()
    finally:
        for server in servers:
            server.should_exit = True
        for thread in threads:
            thread.join(5)
