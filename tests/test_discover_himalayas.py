"""Offline contract for the opt-in Himalayas search and its saved dates."""

import json
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import requests

import jf
from jobfinder import market, store
from jobfinder.discover import REFUSED_SOURCES, himalayas, run_sources
from jobfinder.discover import adzuna, board_registry, careerjet, goldman, internal_boards
from jobfinder.discover import oracle_hcm, unstop, workday
from jobfinder.discover.base import JobPosting, dedupe
from jobfinder.profile import Profile

NOW = 1_800_000_000
APPLY = "https://himalayas.app/companies/example/jobs/software-engineer/apply?ref=api%2Fboard"


def listing(guid, **changes):
    return {
        "guid": guid,
        "companyName": "Example",
        "title": "Software Engineer",
        "applicationLink": APPLY,
        "locationRestrictions": ["India"],
        "timezoneRestrictions": ["UTC+05:30"],
        "description": "<p>Build software.</p><p>Requires 1 year of experience.</p>",
        "pubDate": NOW - 200,
        "expiryDate": NOW + 400,
        **changes,
    }


def test_keyless_country_search_uses_short_pages_and_preserves_source(monkeypatch):
    calls = []
    waits = []
    monkeypatch.setattr(himalayas, "_next_request", 0.0)
    monkeypatch.setattr(himalayas.time, "monotonic", lambda: 100.0)
    first = listing("india")
    pages = [
        [first],
        [first, listing("world", locationRestrictions=[], timezoneRestrictions=[],
                        applicationLink="https://example.com/apply/123?ref=Himalayas"),
         listing("us-only", locationRestrictions=["US"]),
         listing("wrong-zone", timezoneRestrictions=[-5]),
         listing("expired", expiryDate=(NOW - 10) * 1000),
         listing("unsafe", applicationLink="javascript:alert(1)")],
    ]

    def get(url, **kwargs):
        calls.append((url, kwargs))
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps({"jobs": pages.pop(0), "totalCount": 1}).encode()
        return response

    monkeypatch.setattr(himalayas, "QUERIES", ("software engineer",))
    monkeypatch.setattr(himalayas.time, "sleep", waits.append)
    monkeypatch.setattr(himalayas.time, "time", lambda: NOW)
    monkeypatch.setattr(requests, "get", get)
    rows = dedupe(himalayas.search())

    assert [row.board_posting_id for row in rows] == ["india", "world"]
    assert [(row.location, row.workplace_type) for row in rows] == [
        ("Remote - India", "Remote"), ("Remote - Worldwide", "Remote")]
    assert rows[0].url == APPLY
    assert rows[1].url == "https://example.com/apply/123?ref=Himalayas"
    assert rows[0].description == "Build software.\n\nRequires 1 year of experience."
    assert rows[0].source_expires_at == NOW + 400
    assert rows[0].source == "himalayas"
    assert market.segment(rows[0])["source_label"] == "Himalayas"
    assert market.segment(rows[0])["source_url"] == "https://himalayas.app/"
    assert market.segment(rows[0])["date_kind"] == "updated"
    assert waits == [himalayas.REQUEST_DELAY]
    for page, (url, options) in enumerate(calls, start=1):
        parts = urlsplit(url)
        assert (parts.hostname, parts.path) == ("himalayas.app", "/jobs/api/search")
        assert parse_qs(parts.query) == {"country": ["IN"], "ai_training": ["hide"],
                                         "q": ["software engineer"], "sort": ["recent"],
                                         "page": [str(page)]}
        assert "Authorization" not in options["headers"]
        assert options["allow_redirects"] is False


def test_sweep_opt_in_replaces_old_refusal_and_keeps_partial_results(monkeypatch):
    assert "himalayas" not in REFUSED_SOURCES["remote_first_boards"].lower()
    cfg = SimpleNamespace(GREENHOUSE_BOARDS=[], LEVER_BOARDS=[], ASHBY_BOARDS=[], RSS_FEEDS=[])
    for adapter in (adzuna, careerjet):
        monkeypatch.setattr(adapter, "configured", lambda: False)
    for adapter in (workday, oracle_hcm, goldman):
        monkeypatch.setattr(adapter, "SEEDS", [])
    for name in ("atlassian", "amazon", "apple", "amd"):
        monkeypatch.setattr(internal_boards, name, lambda *args: [])
    monkeypatch.setattr(unstop, "search", lambda *args: [])
    monkeypatch.setattr(board_registry, "load", lambda: {})
    calls = []

    def fetch(url, **kwargs):
        calls.append(url)
        if len(calls) > 1:
            raise requests.HTTPError("429 Too Many Requests")
        return json.dumps({"jobs": [listing("india")]})

    monkeypatch.setattr(himalayas, "fetch", fetch)
    monkeypatch.setattr(himalayas.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(himalayas.time, "time", lambda: NOW)
    assert run_sources(SimpleNamespace(), cfg)[0] == []
    assert calls == []
    cfg.HIMALAYAS_ENABLED = True
    jobs, notes = run_sources(SimpleNamespace(), cfg)
    assert [job.board_posting_id for job in jobs] == ["india"]
    assert len(calls) == 2
    assert any("himalayas failed: 429" in note for note in notes)


def test_expiry_hides_active_listing_and_preserves_application_history(tmp_path):
    now = int(time.time())
    job = himalayas._posting(listing("id", expiryDate=now + 400), now)
    assert job is not None
    with store.session(tmp_path / "jobs.db") as conn:
        generic_id, _ = store.upsert_job(conn, JobPosting("manual", "Another", "Engineer"))
        job_id, created = store.upsert_job(conn, job)
        assert created and {row["id"] for row in store.list_jobs(conn)} == {job_id, generic_id}
        application_id = store.record_application(conn, job_id=job_id, company=job.company,
                                                  role=job.title)
        store.set_eligibility(conn, job_id, "eligible", [])
        assert [row["id"] for row in store.list_by_eligibility(conn, "eligible")] == [job_id]
        job.source_expires_at = now - 1
        assert store.upsert_job(conn, job) == (job_id, False)
        assert [row["id"] for row in store.list_jobs(conn)] == [generic_id]
        assert store.list_by_eligibility(conn, "eligible") == []
        assert store.newly_eligible(conn, "2000-01-01") == []
        assert store.get_job(conn, job_id)["url"] == APPLY
        assert store.list_applications(conn)[0]["id"] == application_id


def test_excerpt_without_full_description_needs_review():
    job = himalayas._posting(listing("preview", description="", excerpt="0-2 years of experience"), NOW)
    assert job is not None and job.description_is_summary
    result = jf._gate([job], Profile(locations=["India"]), verbose=False)
    assert [posting for posting, _ in result["needs_eyeball"]] == [job]
