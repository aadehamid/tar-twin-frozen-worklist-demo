"""Browser flows use a real local, authenticated GET of an invented export."""

import pytest

from .unit5a_session import guest, live_twin, login, pytestmark  # noqa: F401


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
    # Switching back under the same failure used to restore the cached first schedule.
    with guest.expect_response(lambda r: "/schedule/cutline-optimize?" in r.url and r.status == 503):
        guest.get_by_label("Schedule direct budget cap").select_option("3500000")
    expect(guest.get_by_text("Example budget unavailable", exact=False)).to_be_visible()
    expect(guest.get_by_label("Selected shift", exact=True)).to_have_count(0)


def test_live_bundle_has_the_authorized_bay_illustration(guest):
    from playwright.sync_api import expect

    login(guest)
    guest.get_by_role("tab", name="Plot plan").click()
    guest.get_by_role("tab", name="Shift", exact=True).click()
    expect(guest.get_by_role("region", name="Shift timeline")).to_contain_text("Shift 24")
    guest.get_by_role("button", name="3D bay", exact=True).click()
    bay = guest.get_by_role("region", name="Exchanger bay")
    # Both the WebGL canvas and the accessible fallback require the checked study.
    expect(bay).to_contain_text("Clearance unknown")
    expect(bay.get_by_role("button", name="Elevation", exact=True)).to_be_visible()


def test_live_guest_waits_for_exercise_membership(guest, live_twin):
    from playwright.sync_api import expect

    calls = []
    guest.on("request", lambda req: calls.append(req.url.split("/api/v1/")[-1].split("?")[0]))
    for view in ("telemetry", "jobpacks", "execution", "debrief", "plot", "review", "lab"):
        guest.goto(live_twin[1] + "/twin/?view=" + view, wait_until="networkidle")
        expect(guest.get_by_role("button", name="Sign in to exercise")).to_be_visible()
        expect(guest.locator("main")).not_to_contain_text("Loading debrief metrics")
        expect(guest.locator("main").get_by_role("alert")).to_have_count(0)
    protected = ("isolation/", "telemetry/", "engineering/", "job-packs", "discovery/", "execution/",
                 "schedule/", "ledgers/", "matching/", "baseline", "debrief", "cut-line/", "plant/equipment/")
    assert not [url for url in calls if url.startswith(protected)]


@pytest.mark.parametrize("failure", ["clusters", "auth/me"])
def test_failed_role_switch_clears_the_previous_work_list(guest, live_twin, failure):
    from playwright.sync_api import expect

    login(guest)
    guest.goto(live_twin[1] + "/twin/?request=WR-5A-0147", wait_until="networkidle")
    title = guest.get_by_role("heading", name="WR-5A-0147", exact=False)
    expect(title).to_be_visible()
    guest.route(f"**/api/v1/{failure}?*", lambda route: route.fulfill(
        status=503, json={"detail": "Example session unavailable"}))
    guest.get_by_label("Acting as role").select_option("viewer")
    if failure == "clusters":
        expect(guest.locator("main").get_by_role("alert")).to_contain_text("Example session unavailable")
    else:
        expect(guest.get_by_role("button", name="Sign in to exercise")).to_be_visible()
    expect(title).to_have_count(0)
    expect(guest.locator("main")).not_to_contain_text("WR-5A-0147")
    guest.unroute(f"**/api/v1/{failure}?*")
    guest.get_by_role("button", name="Try again", exact=True).first.click()
    expect(title).to_be_visible()


@pytest.mark.parametrize("tab,control,other,endpoint,result", [
    ("Job Packs & Risk", "Wave B cutoff month", "T-1", "/job-packs", "ERP and Monte Carlo summary"),
    ("OT & Engineering", "Cutoff month", "T-1", "/telemetry/iow", "Operating context summary"),
    ("OT & Engineering", "Work type for child-scope cascade", "bundle_pull", "/isolation/verify/", "Boundary valves"),
    ("OT & Engineering", "Replacement-in-kind (RIK)", "yes", "/engineering/assess", "Deferral disposition"),
])
def test_reselecting_an_input_during_a_pending_read(guest, tab, control, other, endpoint, result):
    from playwright.sync_api import expect

    login(guest)
    guest.get_by_role("tab", name=tab).click()
    field = guest.get_by_label(control, exact=True)
    old = field.input_value()
    content = (guest.get_by_label(result, exact=True) if result.endswith("summary")
               else guest.get_by_text(result, exact=False).first)
    expect(content).to_be_visible()
    guest.evaluate("""endpoint => {
        const read = window.fetch.bind(window);
        window.pendingReads = [];
        window.fetch = async (url, options) => {
            const response = await read(url, options);
            if (!new URL(url, location.href).pathname.includes("/api/v1" + endpoint)) return response;
            const data = await response.json();
            if (!response.ok) throw Error("Expected a successful read");
            return new Promise(resolve => window.pendingReads.push(() => resolve(Response.json(data))));
        };
    }""", endpoint)
    for i, value in enumerate((other, old), 1):
        field.select_option(value)
        guest.wait_for_function("i => window.pendingReads.length === i", arg=i)
        expect(content).to_have_count(0)
    guest.evaluate("window.pendingReads[0]()")
    expect(content).to_have_count(0)
    guest.evaluate("window.pendingReads[1]()")
    expect(content).to_be_visible()


def test_deleted_exercise_recovers_without_loading_its_scope(guest, live_twin):
    from playwright.sync_api import expect

    login(guest)
    old_scope = []
    guest.on("request", lambda request: old_scope.append(request.url)
             if "scope-items?" in request.url and "EX-REMOVED" in request.url else None)
    guest.goto(live_twin[1] + "/twin/?view=kpis&exercise=EX-REMOVED", wait_until="networkidle")
    expect(guest.get_by_label("Active TAR event")).to_have_value("EX-DEMO")
    expect(guest.get_by_role("tab", name="Plot plan")).to_have_attribute("aria-selected", "true")
    guest.get_by_role("tab", name="Baseline & KPIs").click()
    expect(guest.get_by_role("region", name="Unit 5A operating history")).to_be_visible()
    assert not old_scope


def test_failed_identity_keeps_recovery_actions_without_a_queued_form(guest):
    from playwright.sync_api import expect

    login(guest)
    guest.route("**/auth/me?*", lambda route: route.fulfill(status=503, json={"detail": "Identity unavailable"}))
    guest.reload(wait_until="networkidle")
    expect(guest.locator("main").get_by_role("alert")).to_contain_text("Identity unavailable")
    expect(guest.get_by_label("Active TAR event")).to_have_value("EX-DEMO")
    expect(guest.get_by_role("button", name="Raise change request", exact=False)).to_have_count(0)
    expect(guest.get_by_role("button", name="Documents", exact=True)).to_be_disabled()
    expect(guest.get_by_role("button", name="Sign out", exact=True)).to_be_visible()
    guest.unroute("**/auth/me?*")
    guest.get_by_role("button", name="Try again").click()
    expect(guest.get_by_role("region", name="Unit 5A operating history")).to_be_visible()
    expect(guest.get_by_role("dialog")).to_have_count(0)


def test_ask_button_stays_clear_of_sticky_tabs_on_phone(guest, live_twin):
    from playwright.sync_api import expect

    login(guest)
    guest.set_viewport_size({"width": 390, "height": 844})
    guest.goto(live_twin[1] + "/twin/?view=plot&ask=1", wait_until="networkidle")
    launch = guest.locator(".ask-twin-drawer .answer-launch")
    expect(launch).to_have_attribute("aria-expanded", "true")
    # Check the center of the actual visible button without Playwright scrolling it into view.
    assert launch.evaluate("""button => {
        const r = button.getBoundingClientRect();
        const target = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        return target && button.contains(target);
    }""")
