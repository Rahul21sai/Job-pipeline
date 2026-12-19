"""A clean checkout can activate the page watch without private exports."""
import csv
import json
from threading import Event

import pytest

from jobfinder import config, coverage, employer_jobs, source_setup, source_watch as watch


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data/jobfinder.db")
    monkeypatch.setattr(config, "hosted", lambda: False)
    base = watch.root()
    base.mkdir(parents=True)
    return base


def test_offline_activation_preserves_original_cohorts(local, monkeypatch):
    rows = [dict(company=name, lead_url=f"https://{name}.example.org",
                 alternate_urls="", source_categories="careers_link", review_flags="")
            for name in ("alpha", "beta", "gamma")]
    targets = [dict(id="lever:alpha", company="alpha", state="unchecked", jobs=0,
                    india=0, checked_at=None)]
    monkeypatch.setattr(source_setup, "sources", lambda: rows)
    monkeypatch.setattr(coverage, "status", lambda: {"targets": targets})
    watch.main(["--enable"])
    assert (local / "enabled").is_file()
    assert not config.DB_PATH.exists()
    assert len((local/"companies.jsonl").read_text().splitlines()) == 3
    with (local.parent / "all-source-checks.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["seed", "state", "pages", "posting_links", "detail", "checked_at"])
        writer.writerow([rows[1]["lead_url"], "read", 1, 1, "Read", "2026-10-01"])
        writer.writerow([rows[2]["lead_url"], "restricted", 0, 0, "Restricted", "2026-10-01"])
    source_setup.ensure_baseline(local)
    original = local.parent / "company-search-coverage.csv"
    with original.open(encoding="utf-8-sig") as stream:
        assert [r["coverage"] for r in csv.DictReader(stream)] == [
            "Connected", "Potential openings", "Access limited"]
    original.write_text("Original owner snapshot")
    source_setup.ensure_baseline(local)
    assert original.read_text() == "Original owner snapshot"


def test_public_seeds_and_local_supplements_do_not_duplicate(local):
    root = config.ROOT / "data/targets"
    root.mkdir(parents=True)
    public = {"Acme": ["https://www.example.org/careers"]}
    (root/"public_career_sites.json").write_text(json.dumps({"careers_link":public}))
    (local/"additional-sites.json").write_text(json.dumps(public))
    (local/"startup-sites.json").write_text(json.dumps({"Beta":["https://www.example.net/jobs"]}))
    assert list(watch.additional_sites()) == [
        ("Acme", "https://www.example.org/careers", "careers_link"),
        ("Beta", "https://www.example.net/jobs", "startup")]


def test_busy_import_retries_saved_snapshot_without_network(local, monkeypatch):
    events = []
    def collect(*, targets, page_import):
        assert targets == ["page:verified"] and page_import
        events.append("scan")
        if len(events) == 1:
            raise coverage.Busy()
        return {"new": 2, "feeds":[{"id":"page:verified", "jobs":3, "state":"jobs"}]}
    monkeypatch.setattr(coverage, "scan", collect)
    monkeypatch.setattr(employer_jobs, "invalidate", lambda: events.append("invalidate"))
    monkeypatch.setattr(employer_jobs, "export_status", lambda: events.append("export"))
    waiting = watch._ingest({"verified":3, "state":"ready"})
    assert waiting["state"] == "queued" and not watch._import_due()
    assert events == ["scan"]
    monkeypatch.setattr(watch.time, "time", lambda: waiting["retry_after"] + 1)
    watch._resume_import(Event())
    watch._resume_import(Event())
    assert events == ["scan", "scan", "invalidate", "export"]
    receipt = watch.status()["verification"]
    assert receipt["state"] == "imported" and receipt["imported"] == 3
    assert not watch._import_due()


def test_feed_only_cli_status_and_missing_verification(local, monkeypatch):
    monkeypatch.setattr(watch, "verify_and_ingest", lambda: None)
    with pytest.raises(SystemExit, match="Verification did not complete"):
        watch.main(["--verify"])
    report = {"targets":[], "feeds":[{"id":"jobsinblr", "state":"jobs"}], "unique":2, "new":1}
    monkeypatch.setattr(coverage, "scan", lambda **kwargs: report)
    assert coverage.main(["--target", "jobsinblr"]) == 0
    report["feeds"][0]["state"] = "failed"
    assert coverage.main(["--target", "jobsinblr"]) == 1


def test_fresh_checkout_can_publish_and_verify_an_opening(local, monkeypatch):
    """No private baseline or manual spreadsheet export is available on first run."""
    import gzip
    import time
    from jobfinder import page_index
    from jobfinder.discover import listing_leads, page_feed, verified_pages

    seed, link = "https://careers.example.com/jobs", "https://careers.example.com/jobs/1234"
    rows = [dict(company="Example", lead_url=seed, alternate_urls="", review_flags="",
                 source_categories="careers_link")]
    monkeypatch.setattr(source_setup, "sources", lambda: rows)
    monkeypatch.setattr(coverage, "status", lambda: {"targets": [
        dict(id="lever:other", state="unchecked", company="Other", jobs=0, india=0, checked_at=None)]})
    for module in (watch, page_index):
        monkeypatch.setattr(module, "inventory", lambda: {seed: [("Example", "careers_link", "")]})
    watch.main(["--enable"])
    (local / "live-pages").mkdir()
    trail = dict(url=seed, state="Read", boards={}, links=[])
    watch._save_html(trail, "<title>Careers</title><p>We are hiring software engineers</p>")
    stamp = watch._stamp()
    (local / "live.jsonl").write_text(json.dumps(dict(seed=seed, checked_at=stamp, trail=[trail])))
    monkeypatch.setattr(listing_leads, "extract", lambda *_: [dict(title="Software Engineer", url=link)])
    assert watch._publish()["leads"] == 1
    (local/"detail-pages").mkdir()
    schema = {"@type":"JobPosting", "title":"Software Engineer", "url":link,
              "hiringOrganization":{"name":"Example"},
              "description":"Responsibilities include building and testing Java services. " * 12}
    with gzip.open(verified_pages._path(local, link), "wt", encoding="utf8") as page:
        page.write('<script type="application/ld+json">' + json.dumps(schema) + '</script>')
    verified_pages._write_cache(local / "detail-log.jsonl", [
        dict(url=link, checked_at=stamp, state="Read", next_check=time.time()+3600)])
    assert verified_pages.refresh()["verified"] == 1
    actual, = page_feed.read_verified()
    assert (actual.company, actual.title, actual.url) == ("Example", "Software Engineer", link)
    assert not config.DB_PATH.exists()
