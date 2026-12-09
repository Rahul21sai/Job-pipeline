"""Contract between the offline source catalog and its dashboard consumers."""

from html import escape
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from jobfinder import config, leads, store
from jobfinder.source_catalog import discovery_sources
from jobfinder.web import app


def test_display_rows_are_complete_stable_and_have_public_links():
    rows = discovery_sources()
    assert rows and len({row["id"] for row in rows}) == len(rows)
    for row in rows:
        assert set(row) == {"id", "name", "kind", "url", "how_to_use", "mode"}
        assert all(isinstance(value, str) and value.strip() for value in row.values())
        parsed = urlsplit(row["url"])
        assert parsed.scheme == "https" and parsed.hostname
        assert not any((parsed.username, parsed.password, parsed.query, parsed.fragment))
        assert row["mode"] == "Manual"


def test_job_boards_and_directories_are_distinguishable():
    by_id = {row["id"]: row for row in discovery_sources()}
    assert by_id["yc-jobs"]["url"] == "https://www.ycombinator.com/jobs"
    assert by_id["yc-bengaluru"]["url"].endswith("/role/all/bengaluru")
    assert by_id["yc-bengaluru"]["url"] != by_id["yc-jobs"]["url"]
    assert {row["id"] for row in by_id.values() if row["kind"] == "Job board"} >= {
        "yc-jobs", "yc-bengaluru", "antler", "entrepreneurs-first",
    }
    for source in ("entrepreneurs-roundtable", "forum-ventures", "sosv-indiebio", "sosv-hax",
                   "gutter-capital", "launch", "muckerlab", "ai2-incubator"):
        assert by_id[source]["kind"] == "Investor directory"
    # These are named filters over one directory, not two different job feeds.
    assert by_id["sosv-hax"]["url"] == by_id["sosv-indiebio"]["url"]
    assert "HAX" in by_id["sosv-hax"]["how_to_use"]
    assert "IndieBio" in by_id["sosv-indiebio"]["how_to_use"]


def test_public_social_links_are_manual_intake_only():
    social = {r["id"]: r for r in discovery_sources() if r["kind"] == "Public social lead"}
    assert {"instagram", "x", "linkedin", "substack"} <= social.keys()
    assert all(r["mode"] == "Manual" and "save" in r["how_to_use"].lower() for r in social.values())


def test_caller_edits_do_not_modify_the_catalog():
    before = discovery_sources()
    edited = discovery_sources()
    edited[0]["name"] = "changed"
    edited.pop()
    assert discovery_sources() == before


def test_catalog_is_read_only_and_available_in_research_inbox(monkeypatch):
    def no_db():
        raise AssertionError("The catalog does not need a database session")

    monkeypatch.setattr(store, "session", no_db)
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    response = client.get("/api/research/sources")
    assert response.status_code == 200
    assert response.json() == {"sources": discovery_sources()}
    assert client.post("/api/research/sources", json={}).status_code == 405

    page = client.get("/leads")
    assert page.status_code == 200
    assert "Discovery sources" in page.text
    assert 'href="#save-lead"' in page.text
    for kind in {source["kind"] for source in discovery_sources()}:
        assert f"<summary>{escape(kind)}</summary>" in page.text
    for source in discovery_sources():
        assert (
            f'href="{escape(source["url"])}" target="_blank" rel="noopener noreferrer">'
            f'{escape(source["name"])}</a>'
        ) in page.text
        assert f'<small>{escape(source["how_to_use"])}</small>' in page.text


def test_catalog_escapes_display_text_and_ignores_unsafe_links(monkeypatch):
    source = discovery_sources()[0]
    source.update(name="<Test source>", kind="Research & discovery", how_to_use="<b>Check</b>")
    unsafe = dict(source, name="Unsafe destination", url="javascript:alert(1)")
    monkeypatch.setattr(leads, "discovery_sources", lambda: [source, unsafe])

    page = TestClient(app, base_url="http://127.0.0.1:8765").get("/leads").text
    assert "&lt;Test source&gt;" in page
    assert "Research &amp; discovery" in page
    assert "&lt;b&gt;Check&lt;/b&gt;" in page
    assert "Unsafe destination" not in page
    assert "javascript:alert(1)" not in page


def test_saved_public_post_stays_a_research_lead_after_review(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "catalog.db")
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    headers = {"x-req-radar": "local"}
    post = {"title": "Hiring software engineers", "url": "https://x.com/example/status/123"}
    assert client.post("/api/research/signals", json=post, headers=headers).json()["added"]
    signal = client.get("/api/research").json()["signals"][0]
    assert signal["kind"] == "social"
    assert client.post(f"/api/research/review/{signal['id']}", headers=headers).json()["reviewed"]
    with store.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
