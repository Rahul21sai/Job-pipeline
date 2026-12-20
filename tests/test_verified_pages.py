"""Offline detail-verification contracts. Network transport is always stubbed."""
import asyncio
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import csv
import json
import threading
import time

import pytest

from jobfinder.discover import verified_pages as pages

SOURCE = "https://careers.example.com/jobs"
URL = SOURCE + "/1234"
TITLE = "Software Engineer"
BODY = "Responsibilities include implementing and testing Java services. " * 10
STAMP = pages.source_watch._stamp()


def lead(**kw):
    return dict({"url": URL, "source_url": SOURCE, "title": TITLE, "location": "Pune",
                 "company": "Example", "safe": True, "portal": False, "names": ["Example"],
                 "checked_at": STAMP}, **kw)


def schema(**kw):
    data = {"@type": "JobPosting", "url": URL, "title": TITLE, "description": BODY,
            "hiringOrganization": {"name": "Example Inc."}, "jobLocation": {
                "address": {"addressLocality": "Bengaluru", "addressCountry": "IN"}}, **kw}
    return '<script type="application/ld+json">' + json.dumps({"@graph": [data]}) + "</script>"


def test_verified_detail_has_its_own_provenance():
    row = pages._job(lead(), schema(), STAMP)
    assert row["source_url"] == SOURCE and row["url"] == URL
    assert row["title"] == TITLE and row["evidence"] == "JobPosting"
    assert row["location"] == "Bengaluru, IN" and row["company"] == "Example"


@pytest.mark.parametrize("changes", [
    dict(validThrough="2020-01-01"), dict(validThrough="invalid"), dict(datePosted="2999-01-01"),
    dict(url=SOURCE + "/5678"), dict(title="Senior Software Engineer"), dict(description="Apply"),
    dict(hiringOrganization={"name": "Example Partner Co."}), dict(hiringOrganization={"name": "Other Firm"}),
])
def test_reject_expired_competing_or_ambiguous_details(changes):
    assert not pages._job(lead(), schema(**changes), STAMP)


def test_teamviewer_legal_name_requires_official_source_host_and_matching_identifier():
    url = "https://careers.teamviewer.com/jobs/8774913-software-engineer"
    source = "https://www.teamviewer.com/apac/global/company/careers/"
    name = "TeamViewer Germany GmbH"
    org = {"@type": "Organization", "name": name, "sameAs": "https://careers.teamviewer.com"}
    ident = {"@type": "PropertyValue", "name": name, "value": "8774913"}
    item = lead(company="TeamViewer", source_url=source, url=url)

    def detail(**changes):
        return schema(**{"url": None, "hiringOrganization": org, "identifier": ident, **changes})

    row = pages._job(item, detail(), STAMP)
    assert row["company"] == "TeamViewer" and row["evidence"] == "JobPosting"
    assert not pages._same_employer("TeamViewer", name)
    for changes in [dict(source_url=SOURCE), dict(company="Example"),
                    dict(url=url.replace(".com/", ".com.example.com/")),
                    dict(url=url.replace("8774913", "8774914"))]:
        assert not pages._job({**item, **changes}, detail(), STAMP)
    for changes in [dict(identifier=None), dict(identifier={**ident, "name": "Other"}),
                    dict(hiringOrganization={**org, "sameAs": SOURCE}),
                    dict(hiringOrganization={**org, "name": name + " Partners"}),
                    dict(title="Different role"), dict(validThrough="2020-01-01")]:
        assert not pages._job(item, detail(**changes), STAMP)


def test_exact_deadlines_and_ambiguous_ats_details():
    now = datetime.now(timezone.utc)
    end = (now + timedelta(hours=2)).isoformat()
    assert pages._job(lead(), schema(validThrough=end), STAMP)["valid_through"] == end
    assert not pages._current((now + timedelta(days=1)).isoformat(), now.timestamp())
    assert not pages._current((now - timedelta(days=1)).isoformat(), now.timestamp())
    assert not pages._job(lead(), schema(title="Software Engineer Manager"), STAMP)
    other = "https://job-boards.greenhouse.io/other/jobs/1234"
    assert not pages._job(lead(url=other), schema(url=other, hiringOrganization=None), STAMP)
    assert pages._job(lead(url=other), schema(url=other), STAMP)


def test_recheck_board_that_lost_connection(tmp_path, monkeypatch):
    base = tmp_path / "company-review"
    base.mkdir()
    (tmp_path / "company-search-coverage.csv").write_text(
        "company,coverage,primary_link,alternate_links\nExample,Connected," + SOURCE + ",\n", encoding="utf8")
    for path, record in (
        ("companies", {"company":"Example", "state":"Unavailable"}),
        ("live", {"seed":SOURCE, "trail":[{"url":SOURCE, "file":"capture"}]}),
        ("search-pages", {"url":SOURCE, "company":"Example", "checked_at":STAMP}),
        ("search-leads", lead()),
    ):
        (base / (path + ".jsonl")).write_text(json.dumps(record), encoding="utf8")
    monkeypatch.setattr(pages.source_watch, "inventory", lambda: {})
    companies, _, links, _ = pages._inventory(base)
    assert "Example" in companies and links[URL]["safe"]


def test_fallback_requires_every_reviewed_target_to_be_recent_and_negative(monkeypatch):
    from jobfinder import coverage
    stale = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    states = [("a", "failed", STAMP), ("b", "empty", STAMP), ("c", "jobs", STAMP),
              ("d", "empty", stale), ("e", "unchecked", STAMP)]
    monkeypatch.setattr(coverage, "status", lambda: {
        "targets": [dict(id=k, state=s, checked_at=t, jobs=int(s == "jobs")) for k, s, t in states]})
    records = {name: {"targets": list(name)} for name in ("a", "ab", "bc", "d", "e", "z", "")}
    records["unclear"] = {"targets": ["a"], "review_flags": "shared_link"}
    assert pages._fallback_names(records) == {"a", "ab"}
    monkeypatch.setattr(coverage, "status", lambda: None)
    assert not pages._fallback_names(records)


def test_partial_boards_preserve_independent_employer_pages(tmp_path, monkeypatch):
    from jobfinder.discover import extra_registry
    boards = [
        extra_registry.Board("smartrecruiters", "global", "Example", include_global=True),
        extra_registry.Board("smartrecruiters", "second", "Second"),
        extra_registry.Board("smartrecruiters", "third", "Third", include_global=True),
    ]
    monkeypatch.setattr(extra_registry, "load", lambda: boards)
    reviewed = {board.company: {"targets": [board.key]} for board in boards}
    reviewed["Third"]["review_flags"] = "shared_link"
    pages.source_watch._write(tmp_path / "improved-sites.json", {
        "Second": [SOURCE], "Third": [SOURCE], "Other": [SOURCE]})
    assert pages._supplementary_sources(tmp_path, reviewed) == ({"Example"}, {("Second", SOURCE)})
    reviewed["Example"]["targets"] = ["smartrecruiters:wrong"]
    assert not pages._supplementary_sources(tmp_path, reviewed)[0]


def test_non_schema_needs_matching_title_and_application_control():
    html = f'<h1>{TITLE}</h1><p>{BODY}</p>'
    assert not pages._job(lead(), html + "<p>Apply now</p>", STAMP)
    assert not pages._job(lead(), html + "<button disabled>Apply</button>", STAMP)
    assert not pages._job(lead(), html + "<footer><button>Apply</button></footer>", STAMP)
    assert not pages._job(lead(), html + "<button>Apply</button>Job has been filled", STAMP)
    assert not pages._job(lead(), schema() * 2, STAMP)
    assert pages._job(lead(), html + '<a href="#apply">Apply for this job</a>', STAMP)


def microdata(posted="Mon Jan 01 02:00:00 UTC 2024", end="2099-01-01"):
    return f"""
        <div itemscope itemtype="http://schema.org/JobPosting">
          <span itemprop="jobLocation" itemscope itemtype="http://schema.org/Place">
            <span itemprop="address" itemscope>
              <meta itemprop="addressLocality" content="Mumbai">
              <meta itemprop="addressRegion" content="MH">
              <meta itemprop="addressCountry" content="IN">
            </span>
            <span itemprop="address" itemscope>
              <meta itemprop="streetAddress" content="Hyderabad, IN">
            </span>
          </span>
          <meta itemprop="datePosted" content="{posted}">
          <meta itemprop="validThrough" content="{end}">
          <h1>{TITLE}</h1><p>{BODY}</p><button>Apply</button>
        </div>
        <meta itemprop="validThrough" content="2018-01-01">
        <span itemprop="address"><meta itemprop="addressLocality" content="HQ"></span>
    """


def test_job_microdata_supplements_only_a_verified_detail():
    html = microdata(end="Thu Jan 01 18:30:00 UTC 2099")
    row = pages._job(lead(), html, STAMP)
    assert row["posted_at"] == "2024-01-01"
    assert row["valid_through"] == "2099-01-01T18:30:00+00:00"
    assert row["location"] == "Mumbai, MH, India; Hyderabad, IN"
    assert not pages._job(lead(), html * 2, STAMP)
    assert not pages._job(lead(), html.replace("<button>Apply</button>", ""), STAMP)
    assert not pages._job(lead(title="Unrelated role"), html, STAMP)
    assert not pages._job(lead(portal=True), html, STAMP)
    combined = pages._job(lead(), schema(validThrough="2100-01-01") + html, STAMP)
    assert combined["valid_through"] == row["valid_through"]
    assert combined["location"] == "Bengaluru, IN"
    conflicting = html.replace("<h1>", '<meta itemprop="validThrough" content="2100-01-01"><h1>')
    assert not pages._job(lead(), conflicting, STAMP)


@pytest.mark.parametrize("changes", [
    dict(end="Wed Jan 01 18:30:00 UTC 2020"), dict(end="invalid"),
    dict(end="2099-01-01T12:00:00"), dict(posted="2999-01-01"),
])
def test_invalid_or_expired_microdata_is_not_a_current_job(changes):
    html = microdata(**changes)
    assert not pages._job(lead(), html, STAMP)
    assert not pages._job(lead(), schema() + html, STAMP)


def test_portal_does_not_invent_employer():
    item = lead(portal=True, company="FindJobs")
    assert pages._job(item, schema(), STAMP)["company"] == "Example Inc."
    for org in ["Confidential", "FindJobs", "", "Anonymous Employer"]:
        assert not pages._job(item, schema(hiringOrganization={"name": org}), STAMP)
    assert not pages._job(item, f"<h1>{TITLE}</h1><p>{BODY}</p><button>Apply</button>", STAMP)


def test_exclusive_lock_released_when_worker_exits(tmp_path):
    with pages._reservation(tmp_path) as locked:
        assert locked
        with pages._reservation(tmp_path) as duplicate:
            assert not duplicate
    with pages._reservation(tmp_path) as released:
        assert released


def inventory():
    return ({"Example": {}, "Empty": {}}, defaultdict(list, {"Example": [(SOURCE, STAMP)],
            "Empty": [(SOURCE + "-other", STAMP)]}), {URL: lead()}, {})


def test_publish_reports_empty_without_pretending_zero_openings(tmp_path, monkeypatch):
    base = tmp_path / "company-review"
    base.mkdir()
    calls = []

    async def read(self, url):
        calls.append(url)
        self.on_read({"url": url}, schema())
        return {"url": url, "state": "Read"}

    monkeypatch.setattr(pages.Review, "_one", read)
    inv = inventory()
    cache = asyncio.run(pages._fetch(base, inv))
    assert pages._publish(base, inv, cache)["verified"] == 1
    assert json.loads((base / "verified-jobs.jsonl").read_text("utf8"))["url"] == URL
    with (tmp_path / "page-verification.csv").open(encoding="utf-8-sig") as stream:
        rows = {r["company"]: r["state"] for r in csv.DictReader(stream)}
    assert rows == {"Example": "Verified", "Empty": "No direct links"}
    asyncio.run(pages._fetch(base, inv))
    assert calls == [URL]
    inv[2].clear()
    pages._publish(base, inv, cache)
    assert (base / "verified-jobs.jsonl").read_text("utf8") == ""


def test_static_rechecks_require_a_reviewed_source_and_matching_company(monkeypatch):
    from jobfinder.discover import extra_registry
    board = extra_registry.Board("static", "bolt", "Bolt", url="https://bolt.eu/en/careers/positions/")
    monkeypatch.setattr(extra_registry, "load", lambda: [board])
    assert pages._static_detail_names({"Bolt": {"targets": ["static:bolt"]}}) == {"Bolt"}
    assert not pages._static_detail_names({"Bolt": {"targets": ["static:other"]}})
    assert not pages._static_detail_names({"Bolt": {"targets": ["static:bolt"], "review_flags": "shared"}})


def test_timeout_preserves_only_unexpired_unchanged_detail_with_approved_owner(tmp_path, monkeypatch):
    record = dict(url=URL, source_url=SOURCE, company="Example", title=TITLE, evidence="JobPosting",
                  checked_at=STAMP, employer_labels=["Example"])
    cache = {URL: dict(state="Read", checked_at=STAMP)}
    approved = {SOURCE: [("Example", "careers_link", "")]}
    monkeypatch.setattr(pages.source_watch, "inventory", lambda: approved)
    path = tmp_path / "verified-jobs.jsonl"
    path.write_text(json.dumps(record))

    def carry(state="ConnectTimeout", leads=()):
        trail = [dict(url=SOURCE, state=state)]
        (tmp_path / "live.jsonl").write_text(json.dumps(dict(seed=SOURCE, checked_at=STAMP, trail=trail)))
        return pages._timeout_receipts(tmp_path, leads, cache, time.time())

    assert list(carry().values()) == [record]
    assert not carry("Read") and not carry("HTTP 403") and not carry(leads=[URL])
    cache[URL]["state"] = "Gone"
    assert not carry()
    cache[URL]["state"] = "Read"
    approved[SOURCE] = [("Other", "careers_link", "")]
    assert not carry()
    approved[SOURCE] = [("Example", "careers_link", "")]
    path.write_text(json.dumps(dict(record, valid_through="2001-01-01")))
    assert not carry()


def test_robots_and_cancellation_survive_resume(tmp_path, monkeypatch):
    inv = inventory()
    inv[2][SOURCE + "/5678"] = lead(url=SOURCE + "/5678")
    calls = []

    async def deny(self, url):
        calls.append(url)
        raise ValueError("Robots disallow this page.")

    monkeypatch.setattr(pages.Review, "_one", deny)
    event = threading.Event()
    event.set()
    asyncio.run(pages._fetch(tmp_path, inv, stop=event))
    assert not calls
    first = asyncio.run(pages._fetch(tmp_path, inv))
    assert first[URL]["retry_at"] >= time.time() + 86390
    inv[3].clear()
    asyncio.run(pages._fetch(tmp_path, inv))
    assert calls == [URL]
