"""Exercise the Agent screen with a real browser and an isolated workspace."""
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from jobfinder import config, store
from jobfinder.discover.base import JobPosting
from jobfinder.web import app
from tests.test_home_dashboard import chromium as chromium


@pytest.fixture
def agent_workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "agent.db")
    posting = JobPosting("lever:fixture", "Example Dynamics", "Backend Engineer <em>", "India",
                         "https://jobs.lever.co/fixture/backend",
                         "Build and maintain Python services and review production incidents.")
    with store.session() as conn:
        store.upsert_job(conn, posting)

    class Handler(BaseHTTPRequestHandler):
        def respond(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            response = client.request(self.command, self.path, headers=dict(self.headers), content=body)
            self.send_response(response.status_code)
            self.send_header("Content-Type", response.headers["content-type"])
            self.send_header("Content-Length", str(len(response.content)))
            self.end_headers()
            self.wfile.write(response.content)

        do_GET = do_POST = respond

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        client = TestClient(app, base_url=origin, client=("127.0.0.1", 50000))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield origin, posting
        finally:
            server.shutdown()
            thread.join()
            client.close()


@pytest.mark.parametrize("width", [375, 1366])
def test_agent_in_chromium(chromium, agent_workspace, width):
    playwright = pytest.importorskip("playwright.sync_api")
    expect = playwright.expect
    origin, posting = agent_workspace
    job_param = {"job": [posting.fingerprint]}

    with playwright.sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=chromium, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": width, "height": 844})
            page.set_default_timeout(5000)
            page.goto(origin + "/agent")
            expect(page.locator("#next-panel")).to_be_visible()
            expect(page.locator("#current-empty")).to_be_visible()
            assert page.evaluate("document.documentElement.clientWidth") == width
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            assert page.evaluate("matchMedia('(max-width: 700px)').matches") is (width == 375)

            page.get_by_role("searchbox", name="Find a job in the catalog").fill(posting.company)
            page.get_by_role("button", name="Search", exact=True).click()
            result = page.locator("#search-results").get_by_role("link", name=re.compile(re.escape(posting.title)))
            expect(result).to_be_visible()
            assert result.locator("em").count() == 0
            result.click()
            page.wait_for_url("**/agent?job=*")
            assert parse_qs(urlsplit(page.url).query) == job_param

            autofill = page.get_by_role("link", name="Open autofill", exact=True)
            expect(autofill).to_be_visible()
            handoff = urlsplit(autofill.get_attribute("href"))
            assert handoff.path == "/autofill" and parse_qs(handoff.query) == job_param

            start = page.locator("#next-panel").get_by_role("button", name="Start working on this job")
            confirm = page.get_by_role("button", name="Confirm and start")
            start.click()
            expect(confirm).to_be_visible()
            expect(page.locator("#job-facts").get_by_text("Unsaved", exact=True)).to_be_visible()
            page.get_by_role("button", name="Cancel", exact=True).click()
            expect(confirm).to_be_hidden()
            start.click()
            expect(confirm).to_be_visible()
            confirm.click()

            expect(page.locator("#job-facts").get_by_text("Saved", exact=True)).to_be_visible()
            expect(page.locator("#next-title")).to_contain_text(re.compile("draft", re.IGNORECASE))
            shortlist = page.locator("#queues li").filter(has=page.get_by_text("Shortlist", exact=True))
            expect(shortlist.locator(".queue-count")).to_have_text("1")
            recent = page.locator("#recent-jobs").get_by_role("link", name=re.compile(re.escape(posting.title)))
            expect(recent).to_be_visible()
            assert parse_qs(urlsplit(recent.get_attribute("href")).query) == job_param

            example = "What should I do next?"
            page.get_by_role("button", name=example, exact=True).click()
            expect(page.get_by_role("textbox", name="Workflow command")).to_have_value(example)
            page.get_by_role("button", name="Run command").click()
            expect(page.locator("#command-result")).to_contain_text(re.compile("saved master|captured posting"))
        finally:
            browser.close()

    with store.session() as conn:
        assert conn.execute("SELECT count(*) FROM applications").fetchone()[0] == 0
