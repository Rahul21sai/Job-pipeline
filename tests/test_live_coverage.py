"""Offline regression cases for the manual, hourly and careers-page workflows."""

import asyncio
import json
from threading import Event

from fastapi.testclient import TestClient

from jobfinder import collection, config, coverage, coverage_web
from jobfinder.discover import crawl_pages
from jobfinder.web import app
from tools.review_career_links import BoardLinks, inspect_page


def test_hourly_partial_result_does_not_rescan_all_healthy_boards_early(tmp_path):
    path = tmp_path / "jobs.db"
    collection.configure("boards", True, 60, path=path, now=100)

    def run(instant):
        return collection.run_due(path=path, clock=lambda: instant, collector=lambda *_:
                                  collection.Batch("partial", received=120, added=2))

    assert run(100) == {"boards": "partial"}
    assert run(400) == {}
    assert run(3699) == {}
    assert run(3700) == {"boards": "partial"}


def test_source_health_is_read_only_and_reports_actual_schedule(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data/jobfinder.db")
    monkeypatch.setattr(coverage, "scan", lambda: (_ for _ in ()).throw(AssertionError()))
    client = TestClient(app, base_url="http://localhost")
    before = client.get("/api/coverage").json()
    assert before["interval_minutes"] is None and not config.DB_PATH.exists()
    assert client.post("/api/coverage").status_code == 403
    assert client.post("/api/coverage", headers={"Origin": "https://other.example",
                                               "X-RoleTrail": "local"}).status_code == 403
    collection.configure("boards", True, 60, now=100)
    baseline = tmp_path / "private/coverage-baseline.json"
    baseline.parent.mkdir(exist_ok=True)
    baseline.write_text(json.dumps({"targets": [{"id": "amazon"}]}))
    after = client.get("/api/coverage").json()
    assert after["interval_minutes"] == 60 and after["next_run_at"].startswith("1970-01-01")
    assert [r["id"] for r in after["targets"] if r["original"]] == ["amazon"]
    assert not after["running"]


def test_manual_check_reserves_one_slot_and_is_nonblocking(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "unused.db")
    monkeypatch.setattr(coverage_web, "_error", "")
    stop = Event()
    started = Event()
    worker = []

    def fake_scan():
        from threading import current_thread
        worker.append(current_thread())
        started.set()
        stop.wait(10)

    monkeypatch.setattr(coverage, "scan", fake_scan)
    client = TestClient(app, base_url="http://localhost")
    headers = {"X-RoleTrail": "local"}
    try:
        assert client.post("/api/coverage", headers=headers).status_code == 202
        assert started.wait(3)
        assert client.get("/api/coverage").json()["running"]
        assert client.post("/api/coverage", headers=headers).status_code == 409
    finally:
        stop.set()
        for thread in worker:
            thread.join(5)
    assert not client.get("/api/coverage").json()["running"]


def test_board_discovery_keeps_only_explicit_supported_destinations():
    links = BoardLinks()
    links.feed("""
    <a href="https://jobs.lever.co/acme/4321">Apply</a>
    <iframe src="https://boards.greenhouse.io/embed/job_board?for=example"></iframe>
    <a href="https://jobs.ashbyhq.com.example.com/phish">Ignore</a>
    <a href="http://jobs.lever.co/insecure">Ignore</a>
    <a href="https://jobs.ashbyhq.com/user%2Fother">Ignore</a>
    """)
    assert links.boards == {"greenhouse:example", "lever:acme"}


def test_career_review_never_follows_external_redirect(monkeypatch):
    calls = []
    monkeypatch.setattr(crawl_pages, "_resolve", lambda host: "192.0.2.1")

    async def fetch(page, address):
        calls.append(page.url)
        raise crawl_pages.PageRedirect(301, "https://jobs.ashbyhq.com/example")

    monkeypatch.setattr(crawl_pages, "_fetch", fetch)
    assert asyncio.run(inspect_page("https://test.example/careers")) == ("Board link", ["ashby:example"])
    assert calls == ["https://test.example/careers"]
