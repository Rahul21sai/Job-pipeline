from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import json
from threading import Event

import pytest

from jobfinder import config, employer_jobs as jobs, source_watch
from jobfinder.discover.page_feed import read_verified


def test_general_interest_forms_are_separate_from_specific_roles():
    assert jobs._POOL.search("Spontaneous Application")
    assert jobs._POOL.search("Join our Talent Pool – Data Engineering")
    assert not jobs._POOL.search("Application Engineer - Open Source")


def test_date_filter_uses_publisher_date_and_early_filter_uses_title():
    today = datetime(2026, 12, 15).date()
    assert jobs._recent_date("2026-12-15", today, 1)
    assert jobs._recent_date("2026-12-09T17:00:00", today, 7)
    for value in (None, "", "yesterday", "2026-12-08", "2026-12-16"):
        assert not jobs._recent_date(value, today, 7)
    assert jobs._EARLY.search("Software Engineer I")
    assert jobs._EARLY.search("SDE-1")
    assert not jobs._EARLY.search("Software Engineer II")


def test_verified_aliases_must_come_from_a_current_employer_receipt():
    now = datetime.now(timezone.utc)
    row = {"employer_labels": ["Acme", "Acme India", "Other"], "checked_at": now.isoformat()}
    registry = {"Acme", "Acme India"}
    assert jobs._owners(row, registry, now.timestamp()) == registry
    assert not jobs._owners(row, registry, now.timestamp() + jobs.DAY)
    assert not jobs._owners(dict(row, employer_labels=[]), registry, now.timestamp())


def test_filters_distinguish_employer_labels_from_source_types(monkeypatch):
    def posting(source, location, employer="Example"):
        return dict(company=employer, title="Software Engineer", fingerprint="private",
                    location=location, source=source, url="https://example.org/job/1")

    entries = [(posting("page:verified", "Bangalore, India"), {"Example"}),
               (posting("lever:xyz", "US"), {"Example", "Example Inc"}),
               (posting("clanx", "Bengaluru, India", "Example Two"), set())]
    monkeypatch.setattr(jobs, "snapshot", lambda: ({"Example", "Example Inc", "No roles"},
                                                  entries, Counter({"Example":2, "Example Inc":1})))
    found = jobs.search(scope="companies", offset=-12)
    assert found["count"] == found["with_jobs"] == 2
    assert found["employers"] == 3
    assert found["groups"] == dict(all=3, companies=2, details=1, boards=1, feeds=1)
    assert all("fingerprint" not in row for row in found["items"])
    assert jobs.search(employer="Example Inc")["count"] == 1
    assert jobs.search(employer="Exam")["count"] == 0
    assert jobs.search(q="bengaluru engineer", india=True)["count"] == 2
    assert jobs.search(scope="boards", india=True)["count"] == 0
    with pytest.raises(ValueError):
        jobs.search(scope="text")


def test_feed_requires_recent_public_evidence(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data/jobfinder.db")
    monkeypatch.setattr(config, "hosted", lambda: False)
    base = tmp_path / "private/company-review"
    base.mkdir(parents=True)
    now = datetime.now(timezone.utc)
    row = dict(company="Acme", title="Data Engineer", source_url="https://example.org/careers",
               evidence="JobPosting", checked_at=now.isoformat())
    changes = [{}, {"checked_at": (now-timedelta(days=2)).isoformat()}, {"evidence":""},
               {"valid_through":"2001-01-01"}, {"checked_at":(now+timedelta(days=1)).isoformat()},
               {"source_url":"file:///private"}]
    (base / "verified-jobs.jsonl").write_text("\n".join(
        json.dumps(dict(row, url=f"https://example.org/careers/{i}", **delta))
        for i, delta in enumerate(changes)), encoding="utf8")
    records = read_verified()
    assert len(records) == 1
    assert records[0].url.endswith("/0")
    assert records[0].source_expires_at == int(now.timestamp()) + 86400
    monkeypatch.setattr(config, "hosted", lambda: True)
    assert read_verified() == []


def test_receipt_deadline_origin_and_recycled_roles(tmp_path):
    from jobfinder.discover.page_feed import current_receipts
    now = datetime.now(timezone.utc)
    expiry = now + timedelta(minutes=15)
    row = dict(company="Acme", title="AI Engineer", source_url="https://example.org/careers",
               url="https://example.org/jobs/123", checked_at=now.isoformat(),
               evidence="JobPosting", valid_through=expiry.isoformat(), location="Delhi",
               posted_at="2025-05-20")
    previous = dict(row, title="Different opening", checked_at=(now-timedelta(hours=1)).isoformat())
    invalid = [
        dict(url="https://example.org/jobs/43", valid_through=(now-timedelta(minutes=1)).isoformat()),
        dict(url="https://example.org/jobs/44", valid_through="2035-11-21T11:22:33"),
        dict(url="https://127.0.0.1/jobs/45", source_url="https://127.0.0.1/careers"),
        dict(url="https://example.org/jobs/46", evidence="unverified"),
        dict(url="https://example.org/jobs/47", posted_at="2999-01-01"),
    ]
    items = [row, previous, *(dict(row, **fields) for fields in invalid)]
    (tmp_path / "verified-jobs.jsonl").write_text("\n".join(map(json.dumps, items)), encoding="utf8")
    assert current_receipts(tmp_path) == {row["url"]: (row, expiry)}
    assert jobs._same_posting(row, row)
    for changes in ({"title":"Different opening"}, {"company":"Acme Home"},
                    {"location":"Mumbai"}, {"posted_at":"2025-06-10"}):
        assert not jobs._same_posting(dict(row, **changes), row)


@pytest.mark.parametrize("finished", [True, False])
def test_hourly_page_watch_promotes_only_complete_runs(monkeypatch, finished):
    actions = []

    async def scan(stop):
        actions.append("collect")
        return finished

    monkeypatch.setattr(source_watch, "reservation", lambda: nullcontext(True))
    monkeypatch.setattr(source_watch, "scan", scan)
    monkeypatch.setattr(source_watch, "_publish", lambda stop: actions.append("index") or True)
    monkeypatch.setattr(source_watch, "verify_and_ingest", lambda stop: actions.append("ingest"))
    source_watch._run(Event())
    assert actions == (["collect", "index", "ingest"] if finished else ["collect"])
