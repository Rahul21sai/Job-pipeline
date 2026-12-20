"""Offline fixtures for public employer widgets."""
import json

import pytest
import requests

from jobfinder import config, store
from jobfinder.discover import extra_boards as boards


@pytest.fixture(autouse=True)
def isolated_store(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "private-job-test.db")


@pytest.mark.parametrize("provider", boards.PLATFORMS)
def test_unsafe_tenant_cannot_change_host_or_path(provider, monkeypatch):
    monkeypatch.setattr(boards, "_read", lambda *_: pytest.fail("sent a request"))
    for slug in ("", "//arbitrary.example", "foo/bar", "user@host", "a?key=value", ".."):
        with pytest.raises(boards.BoardError):
            boards.adapter(provider)(slug, "Example")


@pytest.mark.parametrize("provider,empty", [
    ("keka", "[]"), ("breezy", "[]"),
    ("bamboohr", '{"departments": [], "success": true}'),
    ("workable", '{"name":"Example","jobs":[]}'),
    ("smartrecruiters", '{"content":[], "totalFound":0}'),
    ("recruitee", "<offers />"),
])
def test_empty_vs_invalid_widget(provider, empty, monkeypatch):
    feed = iter([empty, "<html />" if provider == "recruitee" else "{}"])
    monkeypatch.setattr(boards, "_read", lambda *_: next(feed))
    adapter = boards.adapter(provider)
    assert adapter("example", "Example") == []
    with pytest.raises(boards.BoardError):
        adapter("example", "Example")


def test_workable_coalesces_locations_and_checks_identity(monkeypatch):
    job = {"title": "Developer", "shortcode": "ABC123", "city": "Bengaluru", "country": "India",
           "url": "https://apply.workable.com/j/ABC123", "description": "<p>Use Python</p>"}
    data = {"name": "Example", "jobs": [job, dict(job, city="Mumbai")]}
    monkeypatch.setattr(boards, "_json", lambda *_: data)
    [role] = boards.workable("example", "Example")
    assert role.location == "Bengaluru, India; Mumbai, India"
    assert role.description == "Use Python" and role.board_posting_id == "ABC123"
    assert role.url == job["url"] and role.source == "workable:example"
    with pytest.raises(boards.BoardError, match="employer name"):
        boards.workable("example", "Other")
    data["jobs"].append(dict(job, url="https://apply.workable.com/other/j/ABC123"))
    with pytest.raises(boards.SearchError) as error:
        boards.workable("example", "Example")
    assert len(error.value.postings) == 1


def test_keka_uses_only_numeric_posting_ids_from_published_portal(monkeypatch):
    row = {"id": 14, "title": "Developer", "description": "<div>Build</div>",
           "jobLocations": [{"city": "Pune", "countryCode": "IN"}],
           "publishedOn": "2026-12-09T05:00:00Z"}
    monkeypatch.setattr(boards, "_read", lambda *_: json.dumps([row, dict(row, id="../bad")]))
    with pytest.raises(boards.SearchError) as error:
        boards.keka("example", "Example")
    [role] = error.value.postings
    assert role.url == "https://example.keka.com/careers/jobdetails/14"
    assert role.location == "Pune, India" and role.posted_at == "2026-12-09"
    assert role.board_posting_id == "14" and role.description == "Build"


def test_breezy_and_bamboohr_return_validated_public_links(monkeypatch):
    breezy = {"id": "ab123", "name": "Developer", "url": "https://example.breezy.hr/p/ab123-role",
              "location": {"name": "India", "is_remote": True}, "company": {"friendly_id": "example"}}
    monkeypatch.setattr(boards, "_read", lambda *_: json.dumps([breezy]))
    [role] = boards.breezy("example", "Example")
    assert role.workplace_type == "Remote" and role.url == breezy["url"]
    breezy["company"]["friendly_id"] = "other"
    with pytest.raises(boards.SearchError):
        boards.breezy("example", "Example")
    position = {"id": 8, "name": "Engineer", "url": "https://example.bamboohr.com/careers/8"}
    data = {"success": True, "departments": [{"positions": [position]}]}
    monkeypatch.setattr(boards, "_json", lambda *_: data)
    [role] = boards.bamboohr("example", "Example")
    assert role.url == position["url"] and role.description_is_summary
    position["url"] += "9"
    with pytest.raises(boards.SearchError):
        boards.bamboohr("example", "Example")


def test_reviewed_smartrecruiters_global_fallback_requires_genuine_empty_india(monkeypatch):
    from jobfinder.discover import extra_registry
    board = extra_registry._board(dict(provider="smartrecruiters", slug="Example", company="Example",
                                       evidence="https://example.org/jobs", include_global=True))
    opening = dict(id="124", name="Developer", company={"identifier": "Example"},
                   postingUrl="https://jobs.smartrecruiters.com/Example/124-developer",
                   location={"city": "London", "country": "gb"})
    local = dict(content=[], totalFound=0)
    calls = []

    def fetch(url, deadline):
        calls.append(url)
        if "country=in" in url:
            return local
        return dict(content=[opening], totalFound=1)

    monkeypatch.setattr(boards, "_json", fetch)
    monkeypatch.setattr(boards, "_smart_prior", lambda *_: {})
    monkeypatch.setattr(boards.time, "sleep", lambda _: None)
    assert boards.smartrecruiters("Example", "Example") == []
    assert len(calls) == 1
    [job] = board.fetch()
    assert job.url == opening["postingUrl"] and "London" in job.location
    assert len(calls) == 3 and "country=" not in calls[-1]
    local["totalFound"] = 1
    with pytest.raises(boards.BoardError):
        board.fetch()
    assert len(calls) == 4


def test_smartrecruiters_detail_budget_and_untrusted_refs(monkeypatch):
    listing = {"id": "123", "name": "Engineer", "company": {"identifier": "Example"},
               "releasedDate": "2026-12-15T10:30:00Z",
               "ref": "https://invalid.example/private", "location": {"country": "in"}}
    detail = dict(listing, postingUrl="https://jobs.smartrecruiters.com/Example/123-engineer")
    requested = []

    def get(url, deadline):
        requested.append(url)
        if len(requested) == 1:
            older = dict(listing, id="124", releasedDate="2026-11-20T10:30:00Z")
            return {"totalFound": 2, "content": [older, listing]}
        return detail

    monkeypatch.setattr(boards, "_json", get)
    monkeypatch.setattr(boards.time, "sleep", lambda *_: None)
    monkeypatch.setattr(boards, "MAX_DETAILS", 1)
    with pytest.raises(boards.SearchError) as error:
        boards.smartrecruiters("Example", "Example")
    [role] = error.value.postings
    assert role.location == "India" and role.url == detail["postingUrl"]
    assert len(requested) == 2 and "country=in" in requested[0]
    assert requested[1] == "https://api.smartrecruiters.com/v1/companies/Example/postings/123"


def test_smartrecruiters_adds_twelve_new_links_per_scan_without_losing_descriptions(monkeypatch):
    rows = {str(n): {"id": str(n), "name": f"Engineer {n}", "company": {"identifier": "Example"},
                     "releasedDate": f"2026-11-{n:02d}T12:00:00Z", "location": {"country": "in"}}
            for n in range(1, 26)}
    calls = []

    def get(url, deadline):
        if "?" in url:
            return {"totalFound": len(rows), "content": list(rows.values())}
        key = url.rsplit("/", 1)[-1]
        calls.append(key)
        return dict(rows[key], postingUrl=f"https://jobs.smartrecruiters.com/Example/{key}-engineer",
                    jobAd={"sections": {"jobDescription": {"text": f"<p>Details {key}</p>"}}})

    monkeypatch.setattr(boards, "_json", get)
    monkeypatch.setattr(boards.time, "sleep", lambda *_: None)
    for size in (12, 24, 25):
        if size < 25:
            with pytest.raises(boards.SearchError) as exc:
                boards.smartrecruiters("Example", "Example")
            batch = exc.value.postings
        else:
            batch = boards.smartrecruiters("Example", "Example")
        assert len(batch) == size == len(calls)
        with store.session() as conn:
            for job in batch:
                assert job.description == f"Details {job.board_posting_id}"
                assert not job.description_is_summary
                store.save_discovered_job(conn, job)
    assert calls == [str(n) for n in range(25, 0, -1)]
    # Current results remain authoritative. A vanished item must not be
    # resurrected, and a changed posting or corrupt link needs fresh evidence.
    del rows["25"]
    rows["24"]["location"]["city"] = "Bengaluru"
    rows["23"]["releasedDate"] = "2026-12-09T12:00:00Z"
    with store.session() as conn:
        conn.execute("UPDATE jobs SET url='https://other.example/bad' WHERE title='Engineer 22'")
    jobs = {j.board_posting_id: j for j in boards.smartrecruiters("Example", "Example")}
    assert "25" not in jobs and jobs["24"].location == "Bengaluru, India"
    assert len(calls) == 27 and calls[-2:] == ["23", "22"]
    assert jobs["22"].url.endswith("/Example/22-engineer")


def test_recruitee_offers_xml_and_entity_rejection(monkeypatch):
    feed = iter(["<offers><offer><id>4</id><title>Engineer</title>"
                 "<careers-url>https://example.recruitee.com/o/engineer</careers-url>"
                 "</offer></offers>", '<!DOCTYPE offers><offers />'])
    monkeypatch.setattr(boards, "_read", lambda *_: next(feed))
    [role] = boards.recruitee("example", "Example")
    assert role.board_posting_id == "4"
    with pytest.raises(boards.BoardError):
        boards.recruitee("example", "Example")


def test_transport_rejects_redirects_and_oversized_responses(monkeypatch):
    class Widget:
        status_code = 302

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def iter_content(self, _):
            return [b"12", b"34"]

        def get(self, url, **kwargs):
            assert not self.trust_env and not kwargs["allow_redirects"] and kwargs["stream"]
            return self

    monkeypatch.setattr(boards.requests, "Session", Widget)
    monkeypatch.setattr(boards, "MAX_BYTES", 3)
    with pytest.raises(requests.HTTPError):
        boards.workable("example", "Example")
    Widget.status_code = 200
    with pytest.raises(boards.BoardError, match="limit"):
        boards.workable("example", "Example")
