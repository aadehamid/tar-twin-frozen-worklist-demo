"""A delayed response must still belong to the selection on the live Unit 5A page."""

import pytest

from .unit5a_session import guest, live_twin, login, pytestmark  # noqa: F401


def delay_first(page, endpoint, *, ai_only=False):
    """Hold one response in the browser even if the caller cancels the request."""
    page.evaluate("""([suffix, aiOnly]) => {
        const read = window.fetch.bind(window);
        window.fetch = (url, options) => {
            if (new URL(url, location.href).pathname.endsWith(suffix) &&
                (!aiOnly || JSON.parse(options.body).use_ai) && !window.releaseExample) {
                return new Promise(resolve => {
                    window.releaseExample = body => resolve(Response.json(body));
                });
            }
            return read(url, options);
        };
    }""", [endpoint, ai_only])


def release(page, body):
    page.evaluate("""async body => {
        window.releaseExample(body);
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    }""", body)


def test_failed_drawing_does_not_show_the_previous_sheet(guest):
    from playwright.sync_api import expect

    login(guest)
    guest.get_by_role("tab", name="P&ID", exact=True).click()
    drawing = guest.locator(".pid-svg-host svg")
    expect(drawing).to_be_visible()
    guest.route("**/plant/sheets/510-PID-005.svg", lambda route: route.fulfill(status=503))
    guest.get_by_role("tab", name="510-PID-005").click()
    expect(guest.get_by_text("Unable to load P&ID sheet 510-PID-005")).to_be_visible()
    expect(drawing).to_have_count(0)


def test_graph_explanation_follows_the_selected_equipment(guest):
    from playwright.sync_api import expect

    login(guest)
    delay_first(guest, "/graph/explain", ai_only=True)

    def explanation(route):
        target = route.request.post_data_json["target_id"]
        route.fulfill(json={"origin_label": "Example", "deterministic_summary": f"Explanation for {target}"})

    guest.route("**/graph/explain", explanation)
    guest.get_by_role("tab", name="Graph", exact=True).click()
    selector = guest.get_by_label("Select equipment for graph")
    initial = selector.input_value()
    previous = guest.get_by_text("Explanation for " + initial, exact=True)
    expect(previous).to_be_visible(timeout=10000)
    guest.get_by_role("button", name="Explain with AI").click()
    guest.wait_for_function("!!window.releaseExample")
    target = "R-5102" if initial != "R-5102" else "E-5101B"
    selector.select_option(target)
    current = guest.get_by_text("Explanation for " + target, exact=True)
    expect(current).to_be_visible()
    release(guest, {"origin_label": "Earlier", "deterministic_summary": "Explanation for " + initial})
    expect(previous).to_have_count(0)
    expect(current).to_be_visible()
    guest.route("**/graph/explain", lambda route: route.fulfill(status=503))
    with guest.expect_response(lambda r: r.status == 503 and r.url.endswith("/graph/explain")):
        selector.select_option(initial)
    expect(current).to_have_count(0)


@pytest.mark.parametrize("action", ["later_prompt", "new_role", "query_graph"])
def test_old_exploration_cannot_redirect_the_next_selection(guest, action):
    from playwright.sync_api import expect

    login(guest)
    graph = action == "query_graph"
    delay_first(guest, "/explore/adhoc-cypher" if graph else "/explore/query")
    guest.get_by_label("Explore Unit 5A in plain English").fill("First equipment lookup")
    guest.get_by_role("button", name="Query graph" if graph else "Explore", exact=True).click()
    guest.wait_for_function("!!window.releaseExample")

    def answer(name, view):
        return {"headline": name, "rows": [], "follow_ups": [], "highlight": {"view": view}}

    if action != "new_role":
        guest.route("**/explore/query", lambda route: route.fulfill(json=answer("Second lookup", "kpis")))
        guest.get_by_role("button", name="Prompts").click()
        guest.locator(".explore-starter-btn").first.click()
        expect(guest.get_by_text("Second lookup", exact=True)).to_be_visible()
    else:
        guest.get_by_label("Acting as role").select_option("viewer")
        expect(guest.get_by_label("Acting as role")).to_have_value("viewer")
    expect(guest.get_by_role("region", name="Unit 5A operating history")).to_be_visible()
    release(guest, {"validated": True, "cypher": "RETURN 1 AS example LIMIT 1"} if graph
            else answer("Obsolete lookup", "pid"))
    expect(guest.get_by_text("Obsolete lookup", exact=True)).to_have_count(0)
    expect(guest.get_by_role("tab", name="Baseline & KPIs")).to_have_attribute("aria-selected", "true")


def test_failed_lookup_cannot_keep_the_previous_request(guest):
    from playwright.sync_api import expect

    login(guest)
    guest.route("**/matching/lab/step/*?*", lambda route: route.fulfill(json={"item": {
        "request_id": "WR-5A-0171", "equipment_text": "Earlier example",
        "mapping_trace": {"candidates": [], "findings": []},
    }}))
    guest.route("**/matching/side-questions?*", lambda route: route.fulfill(json={"available": False}))
    guest.get_by_role("tab", name="Matching lab").click()
    previous = guest.get_by_text("Earlier example", exact=True)
    expect(previous).to_be_visible()
    field = guest.get_by_label("Step through work request in matching lab")
    guest.route("**/matching/lab/step/*?*", lambda route: route.fulfill(
        status=503, json={"detail": "Example lookup failed"}))
    with guest.expect_response(lambda r: r.status == 503 and "/lab/step/" in r.url):
        field.select_option("WR-5A-0001" if field.input_value() != "WR-5A-0001" else "WR-5A-0147")
    expect(previous).to_have_count(0)
    expect(guest.get_by_text("Example lookup failed", exact=False)).to_be_visible()


def test_changed_triage_task_drops_the_pending_answer(guest):
    from playwright.sync_api import expect

    login(guest)
    # Supply only invented display fields. No model or benchmark is needed.
    metrics = dict(accuracy=0, brier_score=0, precision=0, recall=0, f1=0, count=0)
    task = dict(test_metrics=dict(direct=metrics, side_questions=metrics),
                combiner=dict(threshold=0.5, bias=0, feature_ids=[]), test_examples=[])
    guest.route("**/matching/lab/step/*?*", lambda route: route.fulfill(body="null"))
    guest.route("**/matching/side-questions?*", lambda route: route.fulfill(
        json=dict(available=True, tasks=dict(match_gate=task, duplicate_pair=task))))
    delay_first(guest, "/side-questions/evaluate")
    guest.get_by_role("tab", name="Matching lab").click()
    guest.get_by_label("SideQuestions test input").fill("An example request")
    guest.get_by_role("button", name="Evaluate with SideQuestions").click()
    guest.wait_for_function("!!window.releaseExample")
    guest.get_by_role("radio", name="Duplicate screening").click()
    release(guest, dict(access_note="Previous triage result", breakdown=[], direct_prob=0, side_questions_prob=0))
    expect(guest.get_by_text("Previous triage result")).to_have_count(0)
    expect(guest.get_by_label("SideQuestions test input")).to_have_value("")
