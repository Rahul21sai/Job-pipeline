"""First catalog import against public-board fixtures only."""
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

import jf
from jobfinder import config, first_visit, monitor, store, watch, workbench
from jobfinder.web import app
from tests.test_home_dashboard import chromium as chromium

IMPORT = "/api/catalog/first-visit"
LOCAL = {"Origin": "http://localhost", "X-RoleTrail": "local"}


@pytest.fixture
def starter(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.db")
    monkeypatch.setattr(config, "DEFAULT_MASTER_TEX", str(tmp_path / "absent.tex"))
    monkeypatch.setattr(watch, "STATE", tmp_path / "priority.db")
    monkeypatch.setattr(first_visit, "time", SimpleNamespace(time=time.time, sleep=lambda _: None))
    calls, errors = [], {}

    def fetch(source, raw):
        calls.append(source.board)
        if source.board in errors:
            raise errors[source.board]
        platform, token = source.board.split(":")
        if platform == "greenhouse":
            live = {"id": 1, "title": "Software Engineer I", "location": {"name": "Bengaluru, India"},
                    "absolute_url": f"https://boards.greenhouse.io/{token}/jobs/1",
                    "content": "Requirements: 0-2 years of experience with Python."}
            payload = {"jobs": [live, dict(live, id=2, title="Expired job",
                                           application_deadline="2020-01-01T00:00:00Z")]}
        elif platform == "ashby":
            payload = {"jobs": [{"id": "a", "title": "Designer", "location": "London",
                                 "descriptionPlain": "Work with our lead engineer.",
                                 "jobUrl": f"https://jobs.ashbyhq.com/{token}/a"}]}
        else:
            payload = [{"id": "b", "text": "Account Manager", "categories": {"location": "Berlin"},
                        "hostedUrl": f"https://jobs.lever.co/{token}/b"}]
        return watch.snapshot(source.board, get=lambda _: payload, capture=raw)

    def forbidden(*args, **kwargs):
        pytest.fail("Starter imports must not run discovery, classification, drafting or delivery")

    monkeypatch.setattr(monitor, "_fetch", fetch)
    monkeypatch.setattr(jf, "run_sources", forbidden)
    monkeypatch.setattr(jf, "_build_classifier", forbidden)
    monkeypatch.setattr(first_visit.priority_prepare, "capture", forbidden)
    monkeypatch.setattr(workbench.mail_digest, "run", forbidden)
    # Use the real app without starting its independent background collector.
    return TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50010)), calls, errors


def test_silent_import_replay_and_coverage(starter):
    client, calls, _ = starter
    result = client.post(IMPORT, headers=LOCAL).json()
    assert result == {"state": "ok", "new": 5, "found": 5, "successful": 5, "unavailable": []}
    assert sorted(calls) == sorted(monitor.DEFAULT_BOARDS)
    assert client.post(IMPORT, headers=LOCAL).json()["new"] == 0
    assert client.get("/api/catalog/jobs?view=all").json()["total"] == 5
    personal = client.get("/api/catalog/jobs").json()
    assert personal["total"] == 3 and personal["catalog_total"] == 5
    assert not watch.STATE.exists()
    with store.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0] == 0
        assert [tuple(row) for row in conn.execute(
            "SELECT scan_state,new_count,mail,funding FROM workbench_runs ORDER BY id"
        )] == [("ok", 5, "not run", "not run"), ("ok", 0, "not run", "not run")]


def test_rate_limit_stops_provider_and_failure_keeps_existing_jobs(starter):
    client, calls, errors = starter
    errors["greenhouse:hackerrank"] = watch.Limited("30")
    result = client.post(IMPORT, headers=LOCAL).json()
    assert result["state"] == "partial" and result["new"] == 2
    assert len(result["unavailable"]) == 3
    assert sorted(calls) == ["ashby:g2", "greenhouse:hackerrank", "lever:paytm"]
    errors.update({b: watch.WatchError("private error") for b in monitor.DEFAULT_BOARDS})
    failed = client.post(IMPORT, headers=LOCAL)
    assert "private error" not in failed.text and failed.json()["state"] == "failed"
    assert client.get("/api/catalog/jobs?view=all").json()["total"] == 2
    errors.clear()
    assert client.post(IMPORT, headers=LOCAL).json()["new"] == 3


def test_search_prefers_titles_but_respects_explicit_sort(starter):
    client, _, _ = starter
    assert client.post(IMPORT, headers=LOCAL).json()["new"] == 5
    with store.session() as conn:
        for table in ("jobs", "market_catalog"):
            conn.execute(f"UPDATE {table} SET first_seen='2020-01-01T00:00:00Z' WHERE title LIKE 'Software%'")
    search = "/api/catalog/jobs?view=all&q=Engineer"
    assert [job["title"] for job in client.get(search).json()["jobs"]] == [
        "Software Engineer I", "Software Engineer I", "Software Engineer I", "Designer",
    ]
    assert client.get(search + "&sort=newest").json()["jobs"][0]["title"] == "Designer"


def test_profile_failure_releases_scan_slot_without_contacting_boards(starter, monkeypatch):
    client, calls, _ = starter

    def unreadable():
        raise ValueError("private error")

    with monkeypatch.context() as context:
        context.setattr(first_visit, "load_profile", unreadable)
        response = client.post(IMPORT, headers=LOCAL)
        assert response.status_code == 503 and "private error" not in response.text
        assert not calls
    assert client.post(IMPORT, headers=LOCAL).json()["state"] == "ok"


def test_requires_local_owner_and_shared_scan_slot(starter, monkeypatch):
    client, calls, _ = starter
    assert client.post(IMPORT, headers={"Origin": "http://localhost"}).status_code == 403
    assert client.post(IMPORT, headers={**LOCAL, "Origin": "https://elsewhere.test"}).status_code == 403
    workbench.reserve_scan()
    assert client.post(IMPORT, headers=LOCAL).status_code == 409
    monkeypatch.setattr(first_visit, "is_hosted", lambda: True)
    assert client.post(IMPORT, headers=LOCAL).status_code == 404
    assert not calls


def test_first_visit_in_browser(starter, chromium):
    client, calls, errors = starter
    pw = pytest.importorskip("playwright.sync_api")

    def serve(route):
        req = route.request
        if urlsplit(req.url).netloc != "localhost":
            return route.abort()
        result = client.request(req.method, req.url, headers=req.headers)
        route.fulfill(status=result.status_code, body=result.content,
                      content_type=result.headers.get("content-type", "application/octet-stream"))

    with pw.sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=chromium, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.route("**/*", serve)
            page.goto("http://localhost/jobs")
            button = page.get_by_role("button", name="Import existing jobs")
            pw.expect(button).to_be_visible()
            assert not calls
            assert not page.evaluate("document.documentElement.scrollWidth > innerWidth")
            errors.update({b: watch.WatchError("offline") for b in monitor.DEFAULT_BOARDS})
            button.click()
            pw.expect(page.locator("#scan-status")).to_contain_text("None of the five boards")
            errors.clear()
            errors["lever:paytm"] = watch.WatchError("offline")
            button.click()
            pw.expect(page.locator("#scan-status")).to_contain_text("Added 4 jobs from 4 of 5 boards")
            pw.expect(page.locator("#scan-status")).to_contain_text("Paytm")
            pw.expect(page.locator("#cards article")).to_have_count(3)
            page.goto("http://localhost/jobs?view=all")
            pw.expect(page.locator("#cards article")).to_have_count(4)
            pw.expect(button).to_have_count(0)
            page.locator("#query").fill("Engineer")
            pw.expect(page.locator("#sort")).to_have_value("relevance")
            pw.expect(page.locator("#cards h3 a").first).to_have_text("Software Engineer I")
            page.locator("#sort").select_option("title")
            pw.expect(page.locator("#cards h3 a").first).to_have_text("Designer")
        finally:
            browser.close()
