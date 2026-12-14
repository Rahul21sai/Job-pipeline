"""Employer comparison stays offline and distinguishes missing evidence from zero."""

from contextlib import closing
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from jobfinder import (catalog, company_compare, config, leads, market, monitor, monitor_state,
                       store, watch, work_inbox)
from jobfinder.discover.base import JobPosting
from jobfinder.profile import Profile


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("JF_HOSTED", raising=False)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(watch, "STATE", tmp_path / "watch.db")
    monkeypatch.setattr(watch, "boards", lambda: {"ashby:example": "Example Co"})
    monkeypatch.setattr(catalog, "load_profile", lambda: Profile(
        target_titles=["Backend Engineer", "Software Engineer"], skills=["Python"],
        locations=["India", "Remote"], custom_search=True, years_experience_start="2020-01-01"))
    with store.session() as conn:
        job = JobPosting("ashby:example", "Example Co", "Backend Engineer", "India",
                         "https://jobs.ashbyhq.com/example/1",
                         "2+ years of experience working with Python.",
                         board_posting_id="1", annual_base_min=2000000, annual_base_currency="INR")
        other = JobPosting("ashby:example", "Example Co", "Backend Engineer", "India",
                           "https://jobs.ashbyhq.com/example/2", board_posting_id="2",
                           source_expires_at=1)
        qa = JobPosting("greenhouse:example", "Another AI", "Test Automation Engineer", "India",
                        "https://job-boards.greenhouse.io/example/jobs/42")
        store.upsert_job(conn, job)
        store.save_market_catalog(conn, [job, other, qa], personal_fingerprints={job.fingerprint})
        leads.prepare(conn)
        leads.add_signal(conn, kind="funding", company="Another AI", title="Raised capital",
                         published="2026-04-12", url="https://example.org/news")
        leads.add_signal(conn, kind="funding", company="No vacancy", title="New round",
                         url="https://example.org/round")
        work_inbox._prepare(conn)
        conn.execute("""INSERT INTO relationship_contacts
            (name,company,title,profile,stage,due,updated,version)
            VALUES ('Private name','Example Co','Staff','','Saved','','',1)""")
    app = FastAPI()
    app.include_router(company_compare.router)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 5050)) as cli:
        yield cli


def test_compare_search_boundaries(client):
    assert 'data-screen="compare"' in client.get("/compare").text
    assert client.get("/api/compare/search?q=backend").json()["choices"] == [
        {"name": "Example Co", "board": True, "titles": 1, "example": "Backend Engineer"}]
    assert client.get("/api/compare/search?q=No+vacancy").json()["total"] == 1
    assert client.get("/api/compare", params={"company": list("ABCDE")}).status_code == 422
    assert client.get("/api/compare?company=%20").status_code == 422
    assert client.get("/api/compare", headers={"Host": "other.example"}).status_code == 403


def test_compared_postings_and_evidence(client, monkeypatch):
    monkeypatch.setattr(market, "load_evidence", lambda: {
        "companies": {"another ai": [{"kind": "startup", "as_of": "2026-01-12",
                                     "source_url": "https://example.org/proof"}]}})
    result = client.get("/api/compare", params={
        "company": ["Example Co", " Another AI ", "No vacancy", "example co"]})
    assert "Private name" not in result.text
    primary, unrelated, lead = result.json()["items"]
    assert primary["contacts"] == 1
    assert primary["counts"] == {"captured": 1, "matches": 1, "india": 1, "recent": 1, "confirmed": None}
    assert primary["pay"]["pay"] == "Annual base from INR 2,000,000"
    assert primary["boards"] == ["ashby:example"]
    assert unrelated["counts"]["matches"] == 0
    assert unrelated["proof"][0]["label"].startswith("Startup")
    assert unrelated["funding"][0]["date"] == "2026-04-12"
    assert lead["roles"] == [] and len(lead["funding"]) == 1
    assert not watch.STATE.exists()


def test_compare_failure_preserves_observation_without_claiming_active(client):
    now = int(time.time())
    with closing(monitor_state.connect()) as db:
        source = monitor.Source("ashby:example", "Example Co", 60)
        monitor_state.start(db, monitor.Settings((source,), "preview", False), now)
        with db:
            db.execute("INSERT INTO priority_boards VALUES('ashby:example',?,?)", (now, now + 60))
            db.execute("""INSERT INTO priority_posts(board,ident,url,live)
                       VALUES ('ashby:example','id:1','https://jobs.ashbyhq.com/example/1',1)""")

        def current():
            return client.get("/api/compare?company=Example+Co").json()["items"][0]

        assert current()["counts"]["confirmed"] == 1
        with db:
            db.execute("UPDATE priority_posts SET live=0")
        assert current()["counts"]["confirmed"] == 0
        with db:
            db.execute("UPDATE monitor_sources SET failures=1")
        item = current()
        assert item["last_ok"] == now and item["failed"]
        assert item["counts"]["confirmed"] is None
        with db:
            db.execute("UPDATE monitor_sources SET failures=0")
            db.execute("UPDATE priority_boards SET last_ok = ?", (now - 123,))
        assert current()["counts"]["confirmed"] is None
