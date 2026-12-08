from datetime import datetime, timezone
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from jobfinder import config, leads, store


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    with store.session() as conn:
        yield conn


def test_import_repeats_and_unions_sources(db):
    data = b"company,source_ids,lead_url,source_categories,aliases\nExample,IMG01,https://example.org/?fbclid=test,Startup list,Ex\nEXAMPLE,PDF02,javascript:invalid,City list,EX\n=malformed,x,,,\n"
    assert leads.import_companies(db, data) == {"added": 1, "existing": 1, "skipped": 1}
    assert leads.import_companies(db, data)["added"] == 0
    row = db.execute("SELECT * FROM research_employers").fetchone()
    assert (row["provenance"], row["link"], row["categories"]) == (
        "IMG01|PDF02",
        "https://example.org/",
        "Startup list|City list",
    )
    assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0


@pytest.mark.parametrize(
    "url",
    [
        "data:text/plain,hi",
        "javascript:foo",
        "https://user:pwd@example.org",
        "https://[invalid",
        "file:///tmp",
        "/relative",
    ],
)
def test_no_unsafe_link(url):
    assert leads.clean_url(url) == ""


def test_signals_and_partial_feeds(db):
    now = datetime(2026, 12, 9, tzinfo=timezone.utc)

    def fetch(url):
        if "inc42" in url:
            raise TimeoutError()
        return b"""<rss><channel><item><title>Example raises seed round</title><pubDate>Tue, 08 Dec 2026 12:00:00 GMT</pubDate><link>https://example.org/news</link></item><item><title>Funding at Example</title><pubDate>Sun, 01 Nov 2026 12:00:00 GMT</pubDate><link>https://example.org/old</link></item><item><title>Example funding</title><link>https://example.org/unknown</link></item></channel></rss>"""

    result = leads.sync_funding(db, fetch=fetch, now=now)
    assert result["Entrackr"] == {"status": "ok", "added": 1, "matched": 1, "undated": 1}
    assert result["Inc42"]["status"] == "error"
    assert leads.sync_funding(db, fetch=fetch, now=now)["Entrackr"]["added"] == 0
    assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0


def test_local_inbox_routes(db):
    app = FastAPI()
    app.include_router(leads.router)
    c = TestClient(app)
    h = {"x-req-radar": "local"}
    assert c.post("/api/research/import", content="company\nAcme").status_code == 403
    assert c.post("/api/research/import", content="company\nAcme", headers=h).json()["added"] == 1
    assert c.post("/api/research/import", content="name\nAcme", headers=h).status_code == 422
    assert c.get("/api/research?q=Acme").json()["count"] == 1
    assert c.get("/api/research?q=%25").json()["count"] == 0
    note = {"url": "https://example.org/?utm_source=x", "title": "Hiring note", "kind": "company"}
    assert c.post("/api/research/signals", json=note, headers=h).json()["added"]
    assert not c.post("/api/research/signals", json=note, headers=h).json()["added"]
    item = c.get("/api/research").json()["signals"][0]
    assert c.post(f"/api/research/review/{item['id']}", headers=h).json()["reviewed"]
    assert c.get("/api/research").json()["signals"][0]["reviewed"] == 1


def test_import_scan_preserves_two_distinct_ids_and_stays_unverified(db):
    f = b"company,title,official_url,source_seen_at,employer_posted_at\nAcme,SDE,https://example.org/jobs/1,2026-01-03,2026-01-01\nAcme,SDE,https://example.org/jobs/2,2026-01-03,\n"
    assert leads.import_batch(db, f)["added"] == 2
    assert leads.import_batch(db, f)["existing"] == 2
    assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0
    assert db.execute("SELECT count(published) FROM research_signals").fetchone()[0] == 1
