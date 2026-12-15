"""Synthetic local snapshots only. No browser, database or public requests."""
import asyncio
from contextlib import contextmanager
import csv
from datetime import datetime, timedelta, timezone
import gzip
from hashlib import sha256
import json
import os

import pytest

from jobfinder import config
from tools import crawler_inventory as inventory, retry_career_pages as recovery


def _lines(path, *rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf8")


def _csv(path, *rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def _company(company, url, flags="", alternates=""):
    return dict(company=company, lead_url=url, alternate_urls=alternates,
                source_categories="careers_link", review_flags=flags)


def _read(base, seed, *urls, stamp=None):
    step = []
    for url in urls or (seed,):
        file = sha256(url.encode()).hexdigest() + ".html.gz"
        (base / "live-pages" / file).write_bytes(gzip.compress(b"public page"))
        step.append(dict(url=url, state="Read", file=file))
    return dict(seed=seed, checked_at=stamp or inventory.watch._stamp(), trail=step)


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "hosted", lambda: False)
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "no-db.db")
    (tmp_path / "resources").mkdir()
    folder = inventory.watch.root()
    (folder / "live-pages").mkdir(parents=True)
    _csv(config.ROOT / "resources/companies.csv", _company("Example", "https://example.org/jobs"))
    yield folder
    assert not config.DB_PATH.exists()


def test_original_cohort_unique_and_alternatives_preserved(base):
    pilot = "https://first.example/jobs"
    primary, extra = "https://second.example/", "https://second.example/careers"
    reviewed = "https://third.example/jobs"
    _csv(config.ROOT / "resources/companies.csv",
         _company("First", pilot), _company("Second", primary, alternates=extra), _company("Missing", ""))
    _csv(base.parent / inventory.PILOT_FILE,
         {"Company": "First", "Supplied URL": pilot, "Review step": "Compare page"},
         {"Company": "Second", "Supplied URL": primary, "Review step": "Find official URL"})
    (base / "additional-sites.json").write_text(json.dumps({"Second": [reviewed]}))
    _lines(base / "live.jsonl", _read(base, pilot), _read(base, primary, primary, extra),
           _read(base, extra), _read(base, reviewed))
    rows, queue = inventory.write_report()
    assert [r["disposition"] for r in rows] == ["Pilot", "Queued", "Held"]
    assert rows[-1]["reason"] == "No listed destination"
    assert rows[1]["reviewed_alternatives"] == reviewed
    assert rows[1]["queued_pages"] == len(queue) == 3
    assert {p["url"] for p in queue} == {primary, extra, reviewed}
    assert all(p["cohort"] == "remaining" and p["state"] == "Read" for p in queue)
    assert list(inventory._jsonl(base.parent / "crawler-remaining.jsonl")) == queue
    assert len(list(inventory._csv(base.parent / "crawler-inventory.csv"))) == 3


def test_no_pilot_or_previous_reports_in_new_checkout(base):
    url = "https://example.org/jobs"
    _lines(base / "live.jsonl", _read(base, url))
    [row], [item] = inventory.build()
    assert item["url"] == url
    assert row["cohort"] == "remaining" and not row["openings_file_utc"]
    assert row["verification"] == "Not in verification report"


def test_blocked_or_ambiguous_pages_stay_held(base):
    names = ["Shared", "Also shared", "Flagged", "Manual", "Bad URL", "Private", "No URL", "Blocked",
             "Redirected", "Cooldown sibling", "Settings", "Board", "Missing file", "Stale file", "Stale receipt"]
    urls = ["https://both.example/jobs"] * 2 + [
        "https://flagged.example/", "https://jobsinblr.in/", "http://127.0.0.1/",
        "https://secret.example/jobs?access_token=secret", "", "https://blocked.example/jobs",
        "https://original.example/jobs", "https://blocked.example/about", "https://prefs.example/cookiesettings",
        "https://jobs.ashbyhq.com/example", "https://missing.example/", "https://old.example/",
        "https://more.example/"]
    _csv(config.ROOT / "resources/companies.csv",
         *[_company(n, u, "multiple_hosts" if n == "Flagged" else "") for n, u in zip(names, urls)])
    receipts = [_read(base, url) for url in urls]
    receipts[7]["trail"] = [dict(url=urls[7], state="Robots disallow this page.")]
    receipts[8] = _read(base, urls[8], "https://unrelated.example/jobs")
    receipts[-3]["trail"][0]["file"] = "bogus.html.gz"
    os.utime(base / "live-pages" / receipts[-2]["trail"][0]["file"], (1, 1))
    receipts[-1]["checked_at"] = "2025-01-01T00:00:00+00:00"
    _lines(base / "live.jsonl", *receipts)
    rows, queue = inventory.build()
    assert not queue and len(rows) == len(names)
    assert all(r["reason"] and r["disposition"] == "Held" for r in rows)
    assert "access_token" not in json.dumps(rows)
    assert rows[9]["reason"] == "Access cooldown"


def test_report_reads_latest_exports_without_adding_snapshot_counts(base):
    url = "https://example.org/jobs"
    now = inventory.watch._stamp()
    _lines(base / "live.jsonl", _read(base, url))
    _lines(base / "companies.jsonl", dict(company="Example", targets=["greenhouse:example"]))
    health = dict(id="greenhouse:example", state="jobs", jobs=8, india=4, checked_at=now)
    (base.parent / "coverage.json").write_text(json.dumps({"targets": [health]}))
    _lines(base / "search-pages.jsonl", {"url": url, "text": "body not included"})
    _lines(base / "search-leads.jsonl", {"source_url": url})
    _csv(base.parent / "page-verification.csv", dict(company="Example", state="Verified", checked=5, verified=2))
    lead = dict(url=url + "/1", company="Example", source_url=url, checked_at=now, title="Engineer")
    yesterday = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    _lines(base / "rendered-leads.jsonl", lead, dict(lead, url=url + "/1?utm_source=example"),
           dict(lead, url=url + "/2", source_url="https://wrong.example/"),
           dict(lead, url=url + "/3", checked_at=yesterday))
    job = dict(lead, employer_labels=["Example"], rendered=True)
    _lines(base / "verified-jobs.jsonl", job, dict(job, rendered=False, url=url + "/4"))
    for count in ("3", "7"):
        _csv(base.parent / "employer-openings.csv", {"Company": "Example", "Jobs seen in 24h": count})
        [row], _ = inventory.build()
        assert row["openings_24h_snapshot"] == count
        assert row["board_jobs"] == 8 and row["board_india"] == 4
        assert row["verified_openings"] == "2" and row["details_checked"] == "5"
        assert row["rendered_leads_24h"] == row["rendered_verified_24h"] == 1
        assert row["indexed_pages"] == row["posting_links"] == 1
        assert "body not included" not in json.dumps(row)


def _failed(seed, state):
    return dict(seed=seed, trail=[dict(url=seed, state=state)], checked_at=inventory.watch._stamp())


def test_recovery_limits_retries_to_unread_transient_employer_pages(monkeypatch, base):
    inputs = {
        "https://dns.example/": "Employer DNS lookup failed.",
        "https://older.example/": "Employer must resolve exclusively to public addresses.",
        "https://timeout.example/": "ConnectTimeout",
        "https://mixed.example/": "ReadTimeout",
        "https://other.example/": "Unexpected HTTP status 503.",
        "https://blocked.example/jobs": "Unexpected HTTP status 403.",
        "https://blocked.example/": "ConnectError",
        "https://robot.example/": "Robots disallow this page.",
        "https://capped.example/": "Rate limited",
        "https://unauthorized.example/": "Unexpected HTTP status 401.",
        "https://jobsinblr.in/": "ConnectError",
        "https://portal.example/": "ConnectError",
    }
    records = {url: _failed(url, reason) for url, reason in inputs.items()}
    records["https://mixed.example/"]["trail"].insert(0, dict(state="Read", url="https://mixed.example/",
                                                              file="cached.html.gz"))
    owners = {url: [("A", "careers_link", "")] for url in inputs}
    owners["https://portal.example/"] = [("Portal", "portal", "")]

    class FakeReview:
        def __init__(self, on_read, concurrency):
            assert concurrency == 6 and on_read is inventory.watch._save_html
            self.cooldown = {}
            self.retry_at = {}

        async def inspect(self, url):
            return [dict(url=url, state="Employer DNS lookup failed.")]

    monkeypatch.setattr(recovery.review, "Review", FakeReview)
    result = asyncio.run(recovery.retry(records, owners))
    assert set(result) == {"https://dns.example/", "https://older.example/", "https://timeout.example/"}


def test_changed_receipt_file_is_preserved(base):
    path = base / "live.jsonl"
    path.write_text("old", encoding="utf8")
    stamp = sha256(path.read_bytes()).digest()
    path.write_text("newer", encoding="utf8")
    with pytest.raises(RuntimeError, match="changed"):
        recovery._replace(path, stamp, [{"seed": "stale"}])
    assert path.read_text() == "newer"
    recovery._replace(path, sha256(path.read_bytes()).digest(), [{"seed": "fresh"}])
    assert json.loads(path.read_text())["seed"] == "fresh"


def test_recovery_checks_lock_before_reading_or_publishing(monkeypatch, base):
    monkeypatch.setattr(config, "is_owner_database", lambda _: True)

    @contextmanager
    def busy():
        yield False

    monkeypatch.setattr(inventory.watch, "reservation", busy)
    recovery.main()
    assert not (base / "live.jsonl").exists()


def test_recovery_publishes_once_inside_lock_without_job_ingestion(monkeypatch, base):
    monkeypatch.setattr(config, "is_owner_database", lambda _: True)
    events = []
    seed = "https://example.org/jobs"

    @contextmanager
    def acquired():
        _lines(base / "live.jsonl", _failed(seed, "ConnectError"))
        events.append("lock")
        yield True
        events.append("unlock")

    async def retry(records, owners):
        assert records[seed]["trail"][0]["state"] == "ConnectError"
        return {seed: _read(base, seed)}

    monkeypatch.setattr(inventory.watch, "reservation", acquired)
    monkeypatch.setattr(inventory.watch, "_publish", lambda: events.append("publish"))
    monkeypatch.setattr(inventory.watch, "verify_and_ingest", lambda: pytest.fail("unexpected job ingestion"))
    monkeypatch.setattr(recovery, "retry", retry)
    recovery.main()
    assert events == ["lock", "publish", "unlock"]
    assert json.loads((base / "live.jsonl").read_text())["trail"][0]["state"] == "Read"
    assert json.loads((base.parent / "crawler-remaining.jsonl").read_text())["url"] == seed
