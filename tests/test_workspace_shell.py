"""Run the common navigation, owner-only search and status controls over local fixtures."""
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from jobfinder import store, workspace_ui
from jobfinder.web import app
from tests.test_agent_screen import agent_workspace as agent_workspace
from tests.test_home_dashboard import chromium as chromium


def test_workspace_font_routes_and_import_boundary():
    client = TestClient(app, base_url="http://localhost")
    for name in ("inter", "geist-mono"):
        response = client.get("/assets/fonts/" + name + ".woff2")
        assert response.status_code == 200
        assert response.content.startswith(b"wOF2")
        assert response.headers["content-type"] == "font/woff2"
    assert client.get("/assets/fonts/home.js").status_code == 404
    form = client.get("/jobs/import")
    policy = form.headers["content-security-policy"]
    assert "default-src 'none'" in policy
    assert f"script-src {workspace_ui.SHELL_HASHES};" in policy
    assert 'src="https:' not in form.text


def test_hosted_navigation_excludes_local_monitor(monkeypatch):
    monkeypatch.setattr(workspace_ui, "is_hosted", lambda: True)
    nav = workspace_ui.navigation("home")
    assert 'href="/monitor"' not in nav
    assert 'href="/coverage"' not in nav and 'href="/resources"' not in nav
    assert 'href="/inbox"' in nav and 'href="/approvals"' in nav


@pytest.mark.parametrize("width", [390, 1440])
def test_appearance_search_and_status_in_browser(chromium, agent_workspace, width):
    playwright = pytest.importorskip("playwright.sync_api")
    expect = playwright.expect
    origin, posting = agent_workspace
    with store.session() as conn:
        store.save_market_catalog(conn, [posting], personal_fingerprints={posting.fingerprint})
    with playwright.sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=chromium, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": width, "height": 900}, color_scheme="dark")
            page.set_default_timeout(4500)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(origin + "/agent")
            root = page.locator("html")
            expect(root).to_have_attribute("data-theme", "dark")
            if width < 850:
                page.locator("#rt-open").check()
            expect(page.locator('#site-nav [href="/inbox"]')).to_be_visible()
            page.locator('[data-mode="light"]').click()
            expect(root).to_have_attribute("data-theme", "light")
            page.reload()
            expect(root).to_have_attribute("data-theme", "light")
            if width < 850:
                page.locator("#rt-open").check()
            page.locator('[data-mode="system"]').click()
            expect(root).to_have_attribute("data-theme", "dark")
            page.emulate_media(color_scheme="light")
            expect(root).to_have_attribute("data-theme", "light")
            page.locator("#specialist-filter").select_option("running")
            expect(page.locator("#team-empty")).to_be_visible()
            page.locator("#specialist-filter").select_option("all")
            expect(page.locator("#agent-cards li:visible")).to_have_count(8)
            page.goto(origin + "/jobs/import")
            page.locator("#rt-search").click()
            field = page.locator("#rt-query")
            expect(field).to_be_focused()
            field.press("ArrowDown")
            expect(field).to_have_attribute("aria-activedescendant", "rt-option-1")
            field.press("Escape")
            expect(page.locator("#rt-search")).to_be_focused()
            page.keyboard.press("Control+k")
            field.fill(posting.company)
            results = page.locator("#rt-results")
            expect(results).to_contain_text(posting.title)
            assert results.locator("em").count() == 0
            field.press("Enter")
            expect(page.locator("#detail[open] h1")).to_contain_text(posting.title)
            assert urlsplit(page.url).path == "/jobs"
            assert not errors
        finally:
            browser.close()
