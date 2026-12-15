"""Rendered listings are leads. Only verified job details reach the local page feed."""
import csv
from datetime import datetime, timedelta, timezone
import json

import pytest

from jobfinder import config, coverage
from jobfinder.discover import page_feed, verified_pages as pages

HOME = "https://example.org/"
SOURCE = "https://careers.example.org/openings"
JOB = "https://careers.example.org/jobs/7501"
TITLE = "Software Engineer"


def write(base, name, *rows):
    (base / (name + ".jsonl")).write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf8")


def lead(**changes):
    return {**dict(company="Example", title=TITLE, location="Bengaluru", source_url=SOURCE,
                   url=JOB, kind="link", checked_at=pages.source_watch._stamp()), **changes}


def detail(url, **changes):
    data = {**{"@type": "JobPosting", "title": TITLE, "url": url,
               "hiringOrganization": {"name": "Example Inc."},
               "description": "Build and maintain backend services for the search team. " * 8}, **changes}
    return '<script type="application/ld+json">' + json.dumps(data) + '</script>'


def test_verified_location_only_uses_the_posting_fields():
    from jobfinder.employer_jobs import _in_india
    place = pages._visible_place
    assert place("Mahindra & Mahindra", "Location: Chakan, MH_Facility, IN Company: Acme") == "Chakan, MH_Facility, India"
    assert _in_india(place("Vodafone Idea", "Location: Kota, Rajasthan, IN Function: Retail"))
    assert _in_india("Guwahati")
    assert not place("Other", "Location: Marion, Grant, IN Company: Acme")
    assert not place("Vodafone Idea", "Offices in India. Search by Location: Tampa, FL")
    body = "Home · " + TITLE + " Tempe, AZ · Seattle, WA · Salaried, full-time · Posted today"
    assert place("Opendoor", body, TITLE) == "Tempe, AZ · Seattle, WA"
    assert not place("Opendoor", body, "Unrelated role")
    assert place("Incedo Inc", "Requisition ID 12/11/2026 Florham Park, NJ Company Overview") == "Florham Park, NJ"


def test_employee_only_vacancy_is_not_a_public_opportunity():
    item = lead(company="Vantage Circle", safe=True, portal=False)
    body = detail(JOB, hiringOrganization={"name": "Vantage Circle"})
    assert pages._job(item, body, item["checked_at"])
    assert not pages._job(item, "Open to current Vantage Circle employees only. " + body, item["checked_at"])


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data/jobfinder.db")
    monkeypatch.setattr(config, "hosted", lambda: False)
    path = tmp_path / "private/company-review"
    path.mkdir(parents=True)
    (path.parent / "company-search-coverage.csv").write_text(
        "company,coverage,primary_link,alternate_links\nExample,Needs review," + HOME + ",\n",
        encoding="utf8")
    write(path, "live")
    write(path, "search-pages")
    write(path, "search-leads")
    monkeypatch.setattr(pages.source_watch, "inventory", lambda: {
        HOME: [("Example", "organization_link", "")], SOURCE: [("Example", "careers_link", "")]})
    return path


def test_extra_careers_page_survives_absent_static_text_and_one_denied_detail(base, monkeypatch):
    denied = JOB + "1"
    write(base, "rendered-leads", lead(), lead(url=denied))
    calls = []

    async def read(self, url):
        calls.append(url)
        if url == denied:
            raise ValueError("Robots disallow this page.")
        self.on_read({"url": url}, detail(url))
        return {"url": url, "state": "Read"}

    monkeypatch.setattr(pages.Review, "_one", read)
    assert not page_feed.current_receipts(base)
    report = pages.refresh()
    assert calls == [JOB, denied]
    assert report["rendered_leads"] == 2 and report["rendered_verified"] == 1
    saved, = pages._rows(base / "verified-jobs.jsonl")
    assert saved["rendered"] and saved["source_url"] == SOURCE
    assert saved["employer_labels"] == ["Example"]
    job, = page_feed.read_verified()
    assert (job.company, job.url, job.source) == ("Example", JOB, "page:verified")
    with (base.parent / "page-verification.csv").open(encoding="utf-8-sig") as f:
        record, = csv.DictReader(f)
    assert (record["pages"], record["restricted"], record["state"]) == ("1", "1", "Verified")


def test_rejects_unapproved_stale_or_nonindividual_rendered_entries(base):
    now = datetime.now(timezone.utc)
    write(base, "rendered-leads", {}, lead(company="Other"), lead(company=["Example"]),
          lead(title="View all jobs"), lead(source_url=SOURCE + "/other"),
          lead(checked_at=(now - timedelta(days=2)).isoformat()),
          lead(checked_at=(now + timedelta(hours=2)).isoformat()), lead(checked_at="no date"),
          lead(url="https://foreign.example.net/jobs/7501", safe=True),
          lead(url="https://careers.example.org/jobs"), lead(url=JOB + "?token=unsafe"),
          lead(url=JOB + "?redirect=https://example.com"), lead(url="http://127.0.0.1/jobs/123"),
          lead(url=["bad"]), lead(url=SOURCE), lead(title=None))
    assert not pages._inventory(base)[2]


def test_source_cooldown_keeps_independent_detail_until_expiry_without_new_fetches(base, monkeypatch):
    write(base, "rendered-leads", lead())
    calls = []

    async def read(self, url):
        calls.append(url)
        self.on_read({"url": url}, detail(url))
        return {"url": url, "state": "Read"}

    monkeypatch.setattr(pages.Review, "_one", read)
    assert pages.refresh()["rendered_verified"] == 1
    write(base, "live", dict(seed=SOURCE, checked_at=pages.source_watch._stamp(),
                             trail=[dict(url=SOURCE, state="HTTP 403")]))
    write(base, "rendered-leads", lead(), lead(url="https://jobs.lever.co/example/1234"))
    assert pages.refresh()["rendered_verified"] == 1
    assert [job.url for job in page_feed.read_verified()] == [JOB]
    stale = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    write(base, "detail-log", dict(url=JOB, state="Read", checked_at=stale))
    assert pages.refresh()["rendered_verified"] == 0
    assert not page_feed.read_verified() and calls == [JOB]


def test_rendered_child_requires_matching_read_capture(base):
    child = SOURCE + "/en"
    write(base, "rendered-leads", lead(source_url=child))
    assert not pages._inventory(base)[2]
    write(base, "live", dict(seed=SOURCE, checked_at=pages.source_watch._stamp(),
                             trail=[dict(url=child, file="capture", state="Read")]))
    matched = pages._inventory(base)[2][JOB]
    assert matched["rendered"] and matched["names"] == ["Example"]
    write(base, "live", dict(seed=SOURCE, checked_at=pages.source_watch._stamp(),
                             trail=[dict(url=child, state="HTTP 403")]))
    assert not pages._inventory(base)[2]


def test_current_static_detail_wins_and_new_rendered_detail_is_checked_first(base, monkeypatch):
    write(base, "live", dict(seed=SOURCE, checked_at=pages.source_watch._stamp(),
                             trail=[dict(url=SOURCE, file="capture", state="Read")]))
    write(base, "search-pages", dict(url=SOURCE, company="Example", checked_at=pages.source_watch._stamp()))
    write(base, "search-leads", lead())
    write(base, "rendered-leads", lead(title="Wrong Engineer"), lead(url=JOB + "2"))
    calls = []

    async def read(self, url):
        calls.append(url)
        self.on_read({"url": url}, detail(url) if url == JOB else "<h1>Software Engineer</h1>")
        return {"url": url, "state": "Read"}

    monkeypatch.setattr(pages.Review, "_one", read)
    report = pages.refresh()
    assert calls == [JOB + "2", JOB]
    assert report["verified"] == 1 and report["rendered_verified"] == 0
    assert [job.url for job in page_feed.read_verified()] == [JOB]


def test_rendering_respects_existing_board_fallback_and_identity_policy(base, monkeypatch):
    write(base, "rendered-leads", lead(names=["Impostor"], portal=True, safe=True))
    write(base, "companies", dict(company="Example", state="Connected", targets=["board"]))
    status = dict(id="board", state="jobs", jobs=1, checked_at=pages.source_watch._stamp())
    monkeypatch.setattr(coverage, "status", lambda: {"targets": [status]})
    assert not pages._inventory(base)[2]
    status.update(state="empty", jobs=0)
    item = pages._inventory(base)[2][JOB]
    assert item["board_fallback"] and not item["portal"] and item["names"] == ["Example"]
    assert not pages._job(item, detail(JOB, hiringOrganization={"name": "Wrong employer"}), item["checked_at"])
    monkeypatch.setattr(pages.source_watch, "inventory", lambda: {
        SOURCE: [("Example", "careers_link", "shared_link")]})
    assert not pages._inventory(base)[2]
