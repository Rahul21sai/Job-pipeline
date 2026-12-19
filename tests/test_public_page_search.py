"""Offline checks for the local public-page schedule, indexing, and UI."""
from datetime import datetime, timezone
import csv
import json
from threading import Event

from fastapi.testclient import TestClient

from jobfinder import config, coverage, page_index, resource_feeds, source_watch
from jobfinder.web import app


def test_schedule_honors_employer_interval_and_failure_delay():
    start = "2026-12-15T10:20:30+00:00"
    receipt = dict(state="complete", started_at=start)
    ts = datetime.fromisoformat(start).timestamp()
    assert not source_watch.due(receipt, 60, ts + 3599)
    assert source_watch.due(receipt, 60, ts + 3600)
    assert not source_watch.due(dict(state="failed", updated_at=start), 60, ts + 60)
    assert source_watch.due({}, 60, ts)
    assert source_watch.due(dict(state="paused", started_at=start), 60, ts + 1)
    assert not source_watch._manual("https://example.com/jobs")
    for host in ("linkedin.com", "in.indeed.com", "www.naukri.com", "cutshort.io", "jobsinblr.in"):
        assert source_watch._manual("https://" + host + "/jobs")
    assert source_watch._cooldown(dict(trail=[{"state":"Unexpected HTTP status 403."}],
                                        checked_at=datetime.now(timezone.utc).isoformat()))


def test_disabled_or_hosted_watch_does_not_start(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "jobfinder.db")
    source_watch.root().mkdir(parents=True)
    (source_watch.root() / "enabled").touch()
    def no_thread(**kwargs):
        raise AssertionError("Should not launch a page worker")
    monkeypatch.setattr(source_watch, "Thread", no_thread)
    source_watch.schedule(Event(), {"enabled": False})
    monkeypatch.setattr(config, "hosted", lambda: True)
    source_watch.schedule(Event(), {"enabled": True})
    assert source_watch.status() == {}
    assert not resource_feeds.portal_feeds()


def test_resource_inventory_includes_original_startup_links_without_counting_them_as_companies(monkeypatch):
    from jobfinder import resource_library
    url = "https://example.org/careers"
    monkeypatch.setattr(source_watch.review, "sources", lambda: [])
    monkeypatch.setattr(source_watch, "additional_sites", lambda: [("Demo", url, "startup")])
    monkeypatch.setattr(resource_library, "register_sources", lambda: [
        dict(resource="Demo", category="Startup from X", url=url),
        dict(resource="Other", category="Startup from X", url=url + "/open"),
        dict(resource="Interview", category="Walkthrough", url=url + "/video"),
        dict(resource="Unresolved", category="Employer lead", url=""),
        dict(resource="Portal", category="Portal reference", url="https://inroad.work/"),
    ])
    seeds = source_watch.inventory()
    assert seeds[url] == [("Demo", "startup", "")]
    assert seeds[url + "/open"] == [("Other", "startup", "")]
    assert source_watch._manual("https://inroad.work/")
    assert len(seeds) == 3


def test_pages_remove_contact_details_without_treating_scripts_as_text():
    title, body = page_index.visible("""
    <title>Acme jobs</title><style>secret-style</style>
    <script>secret-script</script><noscript>Private</noscript>
    <p>Java engineer, Bengaluru</p> <p>test@example.org +91 91911 12222</p>""")
    assert title == "Acme jobs"
    assert "Java engineer" in body and "Bengaluru" in body
    assert not any(term in body for term in ("@", "91911", "secret", "Private"))


def test_offline_publish_handles_shared_pages_and_restrictions(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    base = source_watch.root()
    (base / "live-pages").mkdir(parents=True)
    seed = "https://example.org/careers"
    other = "https://example.org/"
    manual = "https://www.linkedin.com/jobs/"
    seeds = {seed:[("Example", "careers_link", "")], other:[("Acme", "organization_link", "")],
             manual:[("Social", "portal", "")]}
    monkeypatch.setattr(page_index, "inventory", lambda: seeds)
    row = dict(url=seed, state="Read", boards={}, links=[])
    source_watch._save_html(row, "<title>We hire</title><p>We are hiring Java engineers</p>")
    rows = [dict(seed=key, trail=[row], checked_at="2026-12-15T00:00:00Z") for key in seeds]
    rows[1]["deferred"] = True
    (base / "live.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows), encoding="utf8")
    from jobfinder.discover import listing_leads
    monkeypatch.setattr(listing_leads, "extract", lambda *_: [
        dict(title="Java engineer", url="https://example.org/jobs/1234"),
        dict(title="Duplicate", url="https://example.org/jobs/1234?utm_source=a"),
        dict(title="Bad URL", url="https://example.org/apply?token=abc")])
    with source_watch.reservation() as active:
        assert active
        with source_watch.reservation() as competing:
            assert not competing
    result = page_index.publish()
    assert result["results"] == {"manual":1, "read":2}
    assert result["attempts"] == {"manual":1, "checked":1, "deferred":1}
    assert result["companies"] == 2 and result["pages"] == 1 and result["leads"] == 1
    assert result["additional_searchable"] == 2
    link = json.loads((base / "search-leads.jsonl").read_text(encoding="utf8"))
    assert link["company"] == "Acme / Example" and link["title"] == "Java engineer"
    with (base.parent / "all-source-checks.csv").open(encoding="utf-8-sig") as f:
        assert len(list(csv.DictReader(f))) == 3


def test_public_search_routes_local_only_and_never_start_collection(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "empty.db")
    monkeypatch.setattr(coverage, "status", lambda: {"targets": [], "feeds": []})
    with TestClient(app, base_url="http://localhost") as client:
        page = client.get("/search")
        assert page.status_code == 200 and 'href="/search" aria-current="page"' in page.text
        assert "/* SCRIPT */" not in page.text and "/api/search?" in page.text
        assert client.get("/api/search?kind=unknown").status_code == 422
        assert client.get("/api/search", params={"q":"a"*201}).status_code == 422
        assert client.get("/api/search/status").json()["interval_minutes"] is None
        assert client.post("/api/search").status_code == 405
    assert not config.DB_PATH.exists()


def test_enabled_local_schedule_launches_once_and_honors_pause(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data" / "jobfinder.db")
    monkeypatch.setattr(config, "hosted", lambda: False)
    monkeypatch.setattr(source_watch, "_thread", None)
    launched = []
    class Worker:
        def __init__(self, *, target, args, **kwargs):
            assert target is source_watch._run
            self.args = args

        def start(self):
            launched.append(self.args)

        def is_alive(self):
            return True

    monkeypatch.setattr(source_watch, "Thread", Worker)
    stop = Event()
    schedule = dict(enabled=True, interval_minutes=60)
    source_watch.schedule(stop, schedule)
    assert not launched
    source_watch.root().mkdir(parents=True)
    (source_watch.root() / "enabled").touch()
    source_watch._write(source_watch.root()/"watch-progress.json", {"started_at":source_watch._stamp()})
    source_watch.schedule(stop, schedule)
    assert not launched
    source_watch._write(source_watch.root()/"watch-progress.json", {"started_at":"2000-01-01T00:00:00Z"})
    source_watch.schedule(stop, schedule)
    source_watch.schedule(stop, schedule)
    assert launched == [(stop,)]
    assert {r[0] for r in resource_feeds.portal_feeds()} == {
        "jobsinblr","remotive","remoteok","weworkremotely","clanx","earlyapply"}
