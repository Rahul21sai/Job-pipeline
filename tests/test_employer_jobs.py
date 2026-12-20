from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import json
from threading import Event

import pytest

from jobfinder import config, employer_jobs as jobs, source_watch
from jobfinder.discover.page_feed import read_verified


def test_readers_share_refresh_and_keep_current_results(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data/jobfinder.db")
    monkeypatch.setattr(config, "hosted", lambda: False)
    monkeypatch.setattr(jobs, "_cache", {})
    release, started = Event(), Event()
    fresh, previous = ({}, [], Counter()), ({}, [], Counter())

    def rebuild():
        started.set()
        assert release.wait(5)
        return fresh

    monkeypatch.setattr(jobs, "_index", rebuild)
    jobs._cache.update(identity=jobs._revision(), result=previous, expires=jobs.time.monotonic()+20)
    try:
        current, pending = jobs._request_snapshot()
        assert current is previous and started.wait(3)
        assert jobs.snapshot() is previous
        jobs._cache["expires"] = 0
        assert jobs._request_snapshot() == (None, pending)
        jobs._cache["expires"] = jobs.time.monotonic() - 5
        assert jobs._request_snapshot(preview=True) == (previous, pending)
        jobs._cache["expires"] -= 901
        assert jobs._request_snapshot(preview=True) == (None, pending)
    finally:
        release.set()
    assert pending.result(timeout=3) is fresh
    assert jobs.snapshot() is fresh


def test_cold_dashboard_uses_only_current_safe_cards_until_index_is_ready(tmp_path, monkeypatch):
    from concurrent.futures import Future
    import sqlite3

    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data/jobfinder.db")
    monkeypatch.setattr(config, "hosted", lambda: False)
    config.DB_PATH.parent.mkdir()
    with sqlite3.connect(config.DB_PATH) as db:
        db.executescript("""
            CREATE TABLE market_catalog(fingerprint TEXT PRIMARY KEY,delisted_at TEXT,source_expires_at INTEGER);
            CREATE TABLE jobs(fingerprint TEXT PRIMARY KEY,status TEXT,delisted_at TEXT);
            INSERT INTO market_catalog VALUES('one',NULL,NULL),('two',NULL,NULL);
            INSERT INTO jobs VALUES('two','withdrawn',NULL);
        """)
    base = tmp_path / "private/company-review"
    base.mkdir(parents=True)
    registry = base / "companies.jsonl"
    registry.write_text('{"company":"Acme","targets":["lever:acme"]}\n')
    now = datetime.now(timezone.utc)
    job = dict(company="Acme", title="Engineer", source="lever:acme", location="Mumbai",
               last_seen=now.isoformat(), first_seen=now.isoformat(), url="https://example.org/job/1")
    cards = [(dict(j, fingerprint="one"), {"Acme"}) for j in (job, dict(job, url="javascript:void(0)"),
                                                              dict(job, source_expires_at=now.timestamp() - 1))]
    cards.append((dict(job, fingerprint="two"), {"Acme"}))
    jobs._save_sample(jobs._revision(), ({"Acme": {}}, cards, Counter()))
    pending = Future()
    pending.set_exception(TimeoutError())
    monkeypatch.setattr(jobs, "_request_snapshot", lambda **kw: (None, pending))
    data = jobs.search(preview=True, employer="Acme")
    assert data["sample"] and data["refreshing"] and data["items"] == [job]
    assert jobs.search(preview=True, employer="Other")["count"] == 0
    with pytest.raises(TimeoutError):
        jobs.search()
    registry.write_text("{}\n")
    with pytest.raises(TimeoutError):
        jobs.search(preview=True)


def test_external_board_receipt_invalidates_a_warm_index(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data/jobfinder.db")
    monkeypatch.setattr(config, "hosted", lambda: False)
    monkeypatch.setattr(jobs, "_cache", {})
    monkeypatch.setattr(jobs, "_index", lambda: ({}, [], Counter()))
    old = jobs.snapshot()
    assert jobs.snapshot() is old
    (tmp_path / "private").mkdir()
    (tmp_path / "private/coverage.json").write_text("{}")
    assert jobs.snapshot() is not old


@pytest.mark.parametrize("preview", [True, False])
def test_cached_results_exclude_expired_postings(monkeypatch, preview):
    now = datetime.now(timezone.utc)
    job = dict(company="Example", title="Engineer", source="lever:sample", location="India",
               last_seen=now.isoformat(), url="https://example.org/job/1", source_expires_at=None)
    old = dict(job, last_seen=(now - timedelta(days=1)).isoformat())
    expired = dict(job, source_expires_at=now.timestamp() - 1)
    cached = ({}, [(old, {"One"}), (expired, {"Two"}), (job, {"Three"})], Counter())
    monkeypatch.setattr(jobs, "_request_snapshot", lambda *, preview=False: (cached, object()))
    data = jobs.search(preview=preview)
    assert bool(data.get("refreshing")) == preview and data["count"] == 1
    assert data["with_jobs"] == 1
    assert "source_expires_at" not in data["items"][0]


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


def test_explicit_seniority_overrides_a_level_one_suffix():
    for title in ("Principal Software Engineer 1", "Sr. Software Engineer I",
                  "C++ Media Lead Engineer I IRC310299", "Staff Engineer I"):
        assert not jobs._early_title(title)
    for title in ("Software Engineer I", "Software Engineer, New Grad", "Junior SDE", "SDE-1"):
        assert jobs._early_title(title)


def test_development_abbreviation_matches_without_overriding_qa_exclusions():
    from jobfinder import eligibility
    profile = {"target_titles": ["Software Development Engineer"]}
    assert eligibility.matches_target_title("Software Dev Engineer I, University Hiring", profile)
    assert not eligibility.matches_target_title("Software Dev Engineer in Test", profile)
    assert not eligibility.matches_target_title("Business Dev Engineer I", profile)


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


def test_board_only_inherits_missing_location_from_same_current_page(tmp_path, monkeypatch):
    from contextlib import closing
    from jobfinder import store

    db = tmp_path / "local.db"
    monkeypatch.setattr(config, "DB_PATH", db)
    monkeypatch.setattr(config, "ROOT", tmp_path)
    now = datetime.now(timezone.utc)
    url = "https://example.org/jobs/123"
    receipt = dict(company="Example", title="AI Engineer", location="Hyderabad")
    monkeypatch.setattr(jobs, "current_receipts", lambda _: {url: (receipt, now + timedelta(hours=1))})
    with closing(store.connect(db)) as conn:
        conn.execute("""INSERT INTO market_catalog
            (fingerprint, source, company, title, location, url, first_seen, last_seen)
            VALUES ('abc','static:example','Example','AI Engineer','',?,?,?)""",
                     (url, now.isoformat(), now.isoformat()))
        conn.commit()
        assert jobs._index()[1][0][0]["location"] == "Hyderabad"
        receipt["title"] = "Data Engineer"
        assert jobs._index()[1][0][0]["location"] == ""
        receipt["title"] = "AI Engineer"
        conn.execute("UPDATE market_catalog SET location='Mumbai'")
        conn.commit()
        assert jobs._index()[1][0][0]["location"] == "Mumbai"


def test_identical_board_and_page_keep_both_owners_once_without_relabeling(tmp_path, monkeypatch):
    from contextlib import closing
    from jobfinder import store

    db = tmp_path / "local.db"
    monkeypatch.setattr(config, "DB_PATH", db)
    monkeypatch.setattr(config, "ROOT", tmp_path)
    stamp = datetime.now(timezone.utc).isoformat()
    url = "https://www.rapidops.com/careers/software-engineer"
    registry = {
        "RapidOps": {"targets": ["static:rapidops"], "review_flags": "shared_link"},
        "Rapidops Solutions": {"targets": [], "review_flags": "shared_link"},
    }
    receipt = dict(company="RapidOps", title="Software Engineer", location="Ahmedabad",
                   posted_at="2026-12-14", checked_at=stamp, employer_labels=["Rapidops Solutions"])
    monkeypatch.setattr(jobs, "_review", lambda _: registry)
    monkeypatch.setattr(jobs, "current_receipts", lambda _: {url: (receipt, None)})
    with closing(store.connect(db)) as conn:
        for key, source, link in (("a", "static:rapidops", url + "/"), ("b", "static:rapidops", url),
                                  ("c", "page:verified", url)):
            conn.execute("""INSERT INTO market_catalog
                (fingerprint, source, company, title, location, posted_at, url, first_seen, last_seen)
                VALUES (?,?,'RapidOps','Software Engineer','Ahmedabad','2026-12-14',?,?,?)""",
                         (key, source, link, stamp, stamp))
        conn.commit()
        _, cards, counts = jobs._index()
        assert counts == {"RapidOps": 1, "Rapidops Solutions": 1}
        assert len(cards) == 1 and cards[0][1] == set(registry)
        assert cards[0][0]["source"] == "page:verified" and cards[0][0]["company"] == "RapidOps"
        for field, value in (("title", "Other role"), ("company", "Different employer"),
                             ("location", "Mumbai"), ("posted_at", "2026-12-15"), ("posted_at", "")):
            conn.execute(f"UPDATE market_catalog SET {field}=? WHERE source='static:rapidops'", (value,))
            conn.commit()
            assert jobs._index()[2] == {"Rapidops Solutions": 1}
            conn.execute(f"UPDATE market_catalog SET {field}=? WHERE source='static:rapidops'", (receipt[field],))


@pytest.mark.parametrize("source,region,location", [
    ("workday:browserstack", "BrowserStack India", "India Remote"),
    ("greenhouse:hackerrank", "HackerRank India", "Hybrid in Bangalore, India"),
    ("smartrecruiters:Nagarro1", "Nagarro India", "Remote, India"),
    ("workday:postman", "Postman India", "Hyderabad, India"),
    ("greenhouse:stripe", "Stripe India", "Bengaluru"),
    ("ashby:checkout.com", "Checkout UK", "London"),
])
def test_region_requires_native_source_reviewed_labels_and_explicit_geography(source, region, location):
    parent, _, url, _ = jobs._REGIONAL[source]
    registry = {parent: {"targets": [source]}, region: {"url": url, "targets": []}}
    job = dict(source=source, company=parent, location=location)
    assert jobs._regional_owner(job, registry) == region
    for place in ("Remote Globally", "", None, "London, Ontario", "Indiana", "Remote except India",
                  "US / Canada", "2 Locations", "London" if region.endswith("India") else "India"):
        assert not jobs._regional_owner(dict(job, location=place), registry)
    assert not jobs._regional_owner(dict(job, source="earlyapply"), registry)
    assert not jobs._regional_owner(dict(job, company=parent + " Services"), registry)
    assert not jobs._regional_owner(job, {parent: registry[parent]})
    assert not jobs._regional_owner(job, {**registry, parent: {"targets": []}})
    assert not jobs._regional_owner(job, {**registry, region: {"url": url + ".invalid"}})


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
def test_hourly_page_watch_promotes_only_complete_runs(monkeypatch, tmp_path, finished):
    monkeypatch.setattr(source_watch, "root", lambda: tmp_path)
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
