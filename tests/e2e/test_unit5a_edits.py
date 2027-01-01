"""Keep edits and their evidence with the same exercise, package or handback revision."""

import pytest

from .unit5a_session import guest, live_twin, login, pytestmark  # noqa: F401


def handback_refs(page):
    return [page.get_by_label(label) for label in (
        "Mechanical completion reference", "Punchlist reference", "Blind log reference", "MOC closure reference"
    )]


def test_failed_handback_reload_cannot_keep_editing_the_old_schedule(guest):
    from playwright.sync_api import expect

    login(guest)
    guest.get_by_role("tab", name="Execution & Ledgers").click()
    edit = guest.get_by_role("button", name="Verify all 4 PSSR evidence items")
    expect(edit).to_be_disabled()
    for index, ref in enumerate(handback_refs(guest)):
        ref.fill(f"Example evidence {index}")
    expect(edit).to_be_enabled()
    guest.route("**/execution/handback/*/evidence?*", lambda route: route.fulfill(
        status=409, json={"detail": "Example revision changed"}))
    guest.route("**/execution/handback?*", lambda route: route.fulfill(
        status=503, json={"detail": "Example handback unavailable"}))
    edit.click()
    expect(guest.get_by_text("Example handback unavailable", exact=False)).to_be_visible()
    expect(edit).to_have_count(0)
    expect(guest.get_by_label("Selected shift", exact=True)).to_have_count(0)


def open_job_pack(guest, live_twin):
    from playwright.sync_api import expect

    login(guest)
    guest.goto(live_twin[1] + "/twin/?view=jobpacks&tag=E-5101B", wait_until="networkidle")
    edit = guest.get_by_role("button", name="Record scope edit")
    expect(edit).to_be_enabled()
    return edit


@pytest.mark.parametrize("reload", ["failed", "different_epoch"])
def test_pack_conflict_remains_visible_when_the_next_read_changes(guest, live_twin, reload):
    from playwright.sync_api import expect

    edit = open_job_pack(guest, live_twin)
    note = guest.get_by_label("Contractor field note")
    note.fill("Inspect this revision only")

    def next_read(route):
        if reload == "failed":
            route.fulfill(status=503, json={"detail": "Packages unavailable"})
        else:
            data = route.fetch().json()
            data["exercise_epoch"] += 1
            route.fulfill(json=data)

    guest.route("**/job-packs/*/scope-edit?*", lambda route: route.fulfill(
        status=409, json={"detail": "Example package changed"}))
    guest.route("**/job-packs?*", next_read)
    with guest.expect_response(lambda resp: "/job-packs?" in resp.url):
        edit.click()
    if reload == "failed":
        expect(guest.get_by_text("Packages unavailable", exact=False)).to_be_visible()
        expect(edit).to_have_count(0)
    else:
        expect(note).to_have_value("")
    expect(guest.get_by_text("Example package changed", exact=False)).to_be_visible()


def test_pack_writes_wait_for_the_first_receipt(guest, live_twin):
    from playwright.sync_api import expect

    edit = open_job_pack(guest, live_twin)
    guest.get_by_label("Discovery added hours").fill("15")
    guest.get_by_label("Discovery added cost").fill("0")
    guest.get_by_label("Discovery finding summary").fill("Example tube inspection")
    guest.get_by_label("API 579 part").select_option(index=1)
    submit = guest.get_by_role("button", name="Log discovery case")
    expect(submit).to_be_enabled()
    # Keep the write inside the browser. A read failure after confirmation must not undo it.
    guest.evaluate("""() => {
        const read = window.fetch.bind(window);
        window.sent = 0;
        window.fetch = (url, options) => {
            if (new URL(url, location.href).pathname.endsWith("/discovery/cases")) {
                if (options?.method === "POST") {
                    window.sent++;
                    return new Promise(resolve => {
                        window.finish = () => resolve(Response.json({
                            case_id: "DC-EXAMPLE", equipment_tag: "E-5101B", shift_number: 24
                        }));
                    });
                }
                return Promise.resolve(Response.json({detail: "Cases unavailable"}, {status: 503}));
            }
            return read(url, options);
        };
    }""")
    submit.click()
    guest.wait_for_function("window.sent === 1")
    expect(submit).to_be_disabled()
    expect(edit).to_be_disabled()
    submit.evaluate("button => button.click()")
    assert guest.evaluate("window.sent") == 1
    guest.evaluate("window.finish()")
    expect(guest.get_by_text("DC-EXAMPLE", exact=False)).to_be_visible()
    expect(guest.get_by_text("Cases unavailable", exact=False).first).to_be_visible()
    expect(guest.get_by_text("Failed to log discovery case", exact=False)).to_have_count(0)


def test_handback_drafts_follow_only_their_envelope_and_revision(guest):
    from playwright.sync_api import expect

    login(guest)
    with guest.expect_response(lambda res: "/execution/handback?" in res.url) as response:
        guest.get_by_role("tab", name="Execution & Ledgers").click()
    record = next(r for r in response.value.json()["records"] if r["envelope_id"] == "ENV-510-02")
    note = guest.get_by_label("Handback audit note")
    refs = handback_refs(guest)
    cert = refs[0]
    cert.fill("Example for the second envelope")
    note.fill("Verify envelope two")
    guest.get_by_role("row").filter(has_text="ENV-510-01").filter(has=guest.locator("td strong")).last.click()
    expect(note).to_have_value("")
    for field in refs:
        expect(field).to_have_value("")
    guest.get_by_role("row").filter(has_text="ENV-510-02").filter(has=guest.locator("td strong")).last.click()
    expect(note).to_have_value("Verify envelope two")
    expect(cert).to_have_value("Example for the second envelope")

    def saved(route):
        payload = route.request.post_data_json
        assert payload["mechanical_completion_ref"] == "Example for the second envelope"
        assert payload["notes"] == "Verify envelope two"
        route.fulfill(json={**record, "revision": record["revision"] + 1, "pssr_status": "pssr_evidence_assembled"})

    guest.route("**/execution/handback/ENV-510-02/evidence?*", saved)
    verify = guest.get_by_role("button", name="Verify all 4 PSSR evidence items")
    expect(verify).to_be_disabled()
    for index, ref in enumerate(refs[1:]):
        ref.fill(f"Example evidence {index}")
    verify.click()
    expect(note).to_have_value("")
    for field in refs:
        expect(field).to_have_value("")
    expect(verify).to_be_disabled()
