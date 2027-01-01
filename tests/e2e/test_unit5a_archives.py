"""Archive notices and explicit downloads through both local document drawers."""

import hashlib
from urllib.parse import unquote

import httpx
import pytest

from .test_twin_ui import IW_BACKEND_DIR, TWIN_FRONTEND_DIST, _launch_chromium, _start_servers, _stop_servers

IMPACT_DIST = IW_BACKEND_DIR / "impactweb" / "frontend"


@pytest.mark.skipif(not all((d / "index.html").is_file() for d in (TWIN_FRONTEND_DIST, IMPACT_DIST)),
                    reason="Build both frontends before this test")
def test_only_explicit_archive_downloads(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright

    for key in ("WORLD_BUNDLE_DIR", "WORLD_BUNDLE_URL", "PPC_OBSERVABLE_API_URL", "PPC_ROLE"):
        monkeypatch.delenv(key, raising=False)
    servers, threads, impact, twin = _start_servers(tmp_path, with_history=True)
    try:
        with sync_playwright() as pw:
            browser = _launch_chromium(pw)
            for origin, prefix, dialog in (
                (twin, "/twin/", "Unit 5A supporting documents"),
                (impact, "/impactweb/", "Supporting documents viewer"),
            ):
                docs = httpx.get(origin + "/api/v1/documents").raise_for_status().json()
                archived = [doc for doc in docs if doc.get("archive_only")]
                assert archived
                # Separate visits avoid the browser's limit on rapid downloads.
                for collection in ("ART-", "DOC-"):
                    records = [d for d in archived if d["id"].startswith(collection)]
                    assert records
                    _check_downloads(browser, origin, prefix, dialog, records)
                assert all(d["id"].startswith(("ART-", "DOC-")) for d in archived)
            browser.close()
    finally:
        _stop_servers(servers, threads)


def _check_downloads(browser, origin, prefix, dialog, records):
    from playwright.sync_api import expect

    requests = []
    page = browser.new_page(viewport={"width": 1440, "height": 900}, accept_downloads=True)
    page.on("request", lambda req: requests.append(unquote(req.url)))
    page.goto(origin + prefix, wait_until="networkidle")
    page.get_by_role("button", name="Documents", exact=True).click()
    panel = page.get_by_role("dialog", name=dialog)
    panel.get_by_label("Filter supporting documents").fill("")
    for doc in records:
        panel.get_by_role("button").filter(has_text=doc["title"]).click()
        expect(panel.locator(".notice.warn")).to_contain_text("World Model v2")
        expect(panel.locator("iframe")).to_have_count(0)
        link = panel.get_by_role("link", name="Download archive copy", exact=True)
        expect(link).to_have_attribute("download", "archive-unit5a-v1-" + doc["filename"])
        assert link.get_attribute("href").endswith("?archive=true")
        assert not any(doc["filename"] in url for url in requests)
        with page.expect_download(timeout=8000) as download:
            link.click()
        copy = download.value
        assert copy.suggested_filename.startswith("archive-unit5a-v1-")
        assert hashlib.sha256(copy.path().read_bytes()).hexdigest() == doc["sha256"]
        assert all("?archive=true" in url for url in requests if doc["filename"] in url)
    assert all(url.startswith(origin + "/") for url in requests if url.startswith("http"))
    page.close()
