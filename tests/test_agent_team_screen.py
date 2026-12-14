"""Exercise the manager, specialist handoffs and retry receipts in the local browser."""
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from jobfinder import store
from tests.test_agent_screen import agent_workspace as agent_workspace
from tests.test_home_dashboard import chromium as chromium


@pytest.mark.parametrize("width", [320, 1366])
def test_team_screen_routes_and_recovers_receipt(chromium, agent_workspace, width):
    playwright = pytest.importorskip("playwright.sync_api")
    expect = playwright.expect
    origin, posting = agent_workspace
    with playwright.sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=chromium, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": width, "height": 850})
            page.set_default_timeout(5000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(origin + "/agent")
            expect(page.locator("#agent-cards > li")).to_have_count(8)
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            expect(page.locator("#agent-cards [data-agent='resume'] a")).to_have_attribute("href", "/agent#job-query")
            page.get_by_role("button", name="Run review cycle").click()
            expect(page.locator("#team-result-message")).to_contain_text("No source check is due")
            expect(page.locator("#team-result-link")).to_have_attribute("href", "/collection")
            expect(page.locator("#team-steps")).to_be_hidden()

            page.goto(origin + "/agent?" + urlencode({"job": posting.fingerprint}))
            expect(page.locator("#manager-recommendation")).to_have_text("ATS résumé")
            observed_requests = []

            def lose_first_acknowledgement(route):
                observed_requests.append(route.request.post_data_json)
                if len(observed_requests) == 1:
                    assert route.fetch().ok
                    route.abort()
                else:
                    route.continue_()

            page.route("**/api/agent/team/run", lose_first_acknowledgement)
            page.get_by_role("button", name="Delegate next task").click()
            expect(page.locator("#team-result-message")).to_contain_text("Unable to confirm")
            page.get_by_role("button", name="Check this request again").click()
            expect(page.locator("#team-result-message")).to_contain_text("master résumé")
            expect(page.locator("#team-receipts li")).to_have_count(1)
            expect(page.locator("#team-receipts li")).to_contain_text("Via manager")
            assert len(observed_requests) == 2 and observed_requests[1] == observed_requests[0]
            result = urlsplit(page.locator("#team-result-link").get_attribute("href"))
            assert result.path == "/resume" and parse_qs(result.query) == {"job": [posting.fingerprint]}

            page.get_by_role("button", name="Run review cycle").click()
            expect(page.locator("#team-steps li")).to_have_count(1)
            expect(page.locator("#team-steps li")).to_contain_text("ATS résumé")
            page.locator('[data-agent="linkedin"] button').click()
            expect(page.locator("#team-result-link")).to_have_attribute(
                "href", "/outreach?" + urlencode({"channel": "linkedin", "job": posting.fingerprint})
            )
            page.reload()
            expect(page.locator("#team-receipts li")).to_have_count(3)
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            assert not errors
        finally:
            browser.close()
    with store.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM outreach_log").fetchone()[0] == 0


@pytest.mark.parametrize("width", [320, 1366])
def test_question_preview_and_submitted_handoff(chromium, agent_workspace, width, monkeypatch):
    from jobfinder import llm, resume_workspace as studio, tracker

    playwright = pytest.importorskip("playwright.sync_api")
    expect = playwright.expect
    origin, posting = agent_workspace
    model_requests = []
    monkeypatch.setattr(llm, "call_llm", lambda *a, **kw: model_requests.append(a) or '{"line": 4}')
    master = "Sample Applicant\nExperience\n- Built Python tools.\n- Tuned Python performance."
    version = studio._prepare(studio.Prepare(job=posting.fingerprint, jd=posting.description, master=master))
    studio._approve(version["id"], True)
    with playwright.sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=chromium, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": width, "height": 850})
            page.set_default_timeout(5000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(origin + "/agent?" + urlencode({"job": posting.fingerprint}))
            page.get_by_role("button", name="Find an example").click()
            question = page.get_by_label("Paste one technical question")
            expect(question).to_be_focused()
            question.fill("Describe your Python tools.")
            consent = page.locator("#screening-ai")
            expect(consent).not_to_be_checked()
            page.get_by_role("button", name="Draft answer").click()
            expect(page.locator("#screening-excerpt")).to_have_text("Built Python tools.")
            expect(page.locator("#screening-copy")).to_be_visible()
            assert not model_requests
            consent.check()
            page.get_by_role("button", name="Draft answer").click()
            expect(page.locator("#screening-excerpt")).to_have_text("Tuned Python performance.")
            expect(consent).not_to_be_checked()
            expect(page.locator("#team-receipts li")).to_have_count(2)
            assert len(model_requests) == 1
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            with tracker.session(write=True) as conn:
                app_id = tracker.add_discovered(conn, conn.execute("SELECT id FROM jobs").fetchone()[0])
                tracker.record_sent(conn, app_id, at="2025-02-01T10:30Z", channel="careers_page", source="none")
            page.reload()
            expect(page.locator("#manager-recommendation")).to_have_text("Follow-up planner")
            expect(page.get_by_role("button", name="Find an example")).to_have_count(0)
            page.get_by_role("button", name="Delegate next task").click()
            expect(page.locator("#team-result-link")).to_have_attribute("href", f"/tracker?id={app_id}#record")
            assert len(model_requests) == 1 and not errors
        finally:
            browser.close()
