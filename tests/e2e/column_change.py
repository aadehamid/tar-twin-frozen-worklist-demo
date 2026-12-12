"""The same C-5101 change through native services and the Compose edge."""

from pathlib import Path

import httpx


def verify_column_change(page, iw_url: str, screenshot_dir: Path, *, open_demo: bool = False) -> None:
    """Submit as planner and check the separate TA manager approval and resulting growth."""
    from playwright.sync_api import expect

    # Walkthrough step 7: Click C-5101 on Plot Plan -> Raise change request -> submit N3 from Twin
    page.get_by_role("tab", name="Plot plan").click()
    page.locator("svg[aria-label='Unit 5A 2D plot plan'] g[data-tag='C-5101']").click()
    page.get_by_role("button", name="Raise change request").click()
    dlg = page.get_by_role("dialog", name="Raise change request for C-5101")
    dlg.wait_for(timeout=10_000)
    dlg.get_by_text("ENV-510-06", exact=False).first.wait_for(timeout=10_000)
    assert "420 h" in dlg.inner_text() and "assumption" in dlg.inner_text().lower()
    assert not dlg.get_by_label("Equipment text").is_editable()
    assert dlg.get_by_label("Incremental hours").input_value() == "140"
    assert dlg.get_by_label("Incremental cost").input_value() == "32900"
    # The open laptop exercise already has J. Planner. The normal local stack requires sign-in.
    if not open_demo:
        dlg.get_by_role("button", name="Sign in as J. Planner").click()
    submit = dlg.get_by_role("button", name="Submit to IMPACT Web")
    duration = dlg.get_by_label("Schedule impact in days")
    expect(duration).to_have_value("", timeout=1000)
    expect(submit).to_be_disabled()
    duration.fill("0")
    expect(submit).to_be_enabled()
    estimates = dlg.get_by_label("Incremental hours")
    estimates.fill("")
    expect(submit).to_be_disabled()
    estimates.fill("140")
    expect(submit).to_be_enabled()
    page.screenshot(path=str(screenshot_dir / "twin-raise-cr-modal.png"))
    dlg.get_by_role("button", name="Submit to IMPACT Web").click()
    dlg.get_by_text("raised_via = twin", exact=False).wait_for(timeout=10_000)
    expect(dlg.get_by_role("link", name="Open IMPACT Web")).to_have_attribute("href", "/impactweb/?exercise=EX-DEMO")
    dlg.get_by_role("button", name="Done").click()

    # Approve the twin-raised CR in IMPACT Web as TA manager, then Sync now in Twin UI
    with httpx.Client(base_url=iw_url, timeout=20.0) as iw_cli:
        ta_tok = iw_cli.post(
            "/api/v1/auth/login", json={"email": "ta.manager@demo.local", "password": "demo-pass-2028"}
        ).json()["access_token"]
        ta_hdr = {"Authorization": f"Bearer {ta_tok}"}
        crs = iw_cli.get("/api/v1/change-requests?exercise_id=EX-DEMO", headers=ta_hdr).json()
        twin_crs = [c for c in crs if c["raised_via"] == "twin" and c["status"] == "pending"]
        assert len(twin_crs) == 1
        assert twin_crs[0]["raised_by_name"] == "J. Planner"
        assert (
            iw_cli.post(
                f"/api/v1/change-requests/{twin_crs[0]['id']}/decide?exercise_id=EX-DEMO",
                json={"decision": "approved", "reason": "Shared column window approved"},
                headers=ta_hdr,
            ).status_code
            == 200
        )

    page.get_by_role("tab", name="Baseline & KPIs").click()
    page.get_by_role("button", name="Sync now").click()
    page.locator("[data-testid='growth-hours-value']", has_text="+4,160 hrs").wait_for(timeout=10_000)
    assert page.get_by_text("Raised from twin", exact=False).first.is_visible()
