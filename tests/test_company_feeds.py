"""Employer filters share listing identities with the general Himalayas search."""
from dataclasses import replace
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from jobfinder.discover import extra_registry, himalayas


@pytest.fixture(autouse=True)
def reset_budget(monkeypatch):
    monkeypatch.setattr(himalayas, "_next_request", 0.0)
    monkeypatch.setattr(himalayas, "_cooldown_until", 0.0)
    monkeypatch.setattr(himalayas, "_reviewed_pages", {})


def test_company_and_general_requests_share_a_budget(monkeypatch):
    waits = []
    monkeypatch.setattr(himalayas, "QUERIES", ("engineer",))
    monkeypatch.setattr(himalayas.time, "monotonic", lambda: 100.0)
    monkeypatch.setattr(himalayas.time, "sleep", waits.append)
    monkeypatch.setattr(himalayas, "fetch", lambda *a, **kw: '{"jobs":[]}')
    himalayas.company_jobs("sample", "Sample")
    himalayas.search()
    assert waits == [himalayas.REQUEST_DELAY]


def _item(**kw):
    guid = "https://himalayas.app/companies/sample/jobs/developer"
    return dict(dict(guid=guid, applicationLink=guid + "?utm_source=api", title="Developer",
                     companyName="Sample", companySlug="sample", locationRestrictions=["India"],
                     timezoneRestrictions=[], expiryDate=2_100_000_000, pubDate=1_720_000_000), **kw)


def test_reviewed_feed_follows_opt_in(tmp_path, monkeypatch):
    target = tmp_path / "targets"
    target.mkdir()
    raw = dict(company="Sample", provider="himalayas", slug="sample",
               evidence=["https://himalayas.app/companies/sample"])
    (target / "extra_boards.json").write_text(json.dumps([raw]), encoding="utf8")
    opts = SimpleNamespace(DATA_DIR=tmp_path, HIMALAYAS_ENABLED=False)
    monkeypatch.setattr(extra_registry.config, "hosted", lambda: False)
    monkeypatch.setattr(extra_registry, "_add_local", lambda entries: None)
    assert extra_registry.load(opts) == []
    opts.HIMALAYAS_ENABLED = True
    assert [b.key for b in extra_registry.load(opts)] == ["himalayas:sample"]
    assert not extra_registry._board(dict(raw, slug="sample.other"))
    assert not extra_registry.reviewed_board(raw)


def test_global_requires_review_and_keeps_the_actual_country(monkeypatch):
    def get(url, *, allow_redirects):
        assert not allow_redirects
        assert "country" not in parse_qs(urlsplit(url).query)
        return json.dumps(dict(jobs=[_item(locationRestrictions=["Romania"], timezoneRestrictions=[2])]))

    monkeypatch.setattr(himalayas, "fetch", get)
    raw = dict(company="Sample", provider="himalayas", slug="sample",
               evidence=["https://himalayas.app/companies/sample"])
    assert not extra_registry._board(dict(raw, include_global="false")).include_global
    board = extra_registry._board(dict(raw, include_global=True))
    job, = board.fetch()
    assert job.location == "Remote - Romania"
    assert job.source == board.key


@pytest.mark.parametrize("places", [None, "US", [{}], [False]])
def test_global_does_not_imply_india_or_worldwide(places):
    assert not himalayas._location(_item(locationRestrictions=places), include_global=True)


def test_global_handles_restricted_or_long_lists():
    item = _item(locationRestrictions=[], timezoneRestrictions=[-5])
    assert himalayas._location(item, include_global=True) == "Remote - Time zone restrictions apply"
    item = _item(locationRestrictions=["France"] + [f"Other {i}" for i in range(9)])
    assert himalayas._location(item, include_global=True) == "Remote - France and 9 other locations"


def test_reviewed_global_feed_can_reach_past_two_pages(monkeypatch):
    def read(query):
        page = int(parse_qs(query)["page"][0])
        guid = "https://himalayas.app/companies/sample/jobs/engineer-" + str(page)
        return dict(totalCount=44, jobs=[_item(guid=guid, applicationLink=guid)])

    monkeypatch.setattr(himalayas, "_read", read)
    assert len(himalayas.company_jobs("sample", "Sample", include_global=True)) == 3


def test_reviewed_page_is_recent_scoped_and_consumed_once(monkeypatch):
    from jobfinder import coverage
    now = himalayas.time.time()
    monkeypatch.setattr(himalayas, "fetch", lambda *a, **kw: pytest.fail("request during cooldown"))
    himalayas.pause_requests()
    payload = dict(jobs=[_item()], totalCount=1)
    with pytest.raises(ValueError):
        himalayas.reuse_review("sample", payload, now - 3601)
    himalayas.reuse_review("sample", payload, now, include_global=True)
    with pytest.raises(himalayas.SearchError):
        himalayas.company_jobs("sample", "Sample")
    assert len(himalayas.company_jobs("sample", "Sample", include_global=True)) == 1
    with pytest.raises(himalayas.SearchError) as error:
        himalayas.company_jobs("sample", "Sample", include_global=True)
    assert coverage._problem(error.value) == "Rate limited (HTTP 429)."


def test_real_rate_limit_stops_other_tenants(monkeypatch):
    import requests
    calls = []

    def limited(url, **kwargs):
        calls.append(url)
        response = requests.Response()
        response.status_code = 429
        response.headers["Retry-After"] = "600"
        raise requests.HTTPError(response=response)

    monkeypatch.setattr(himalayas, "fetch", limited)
    for slug in ("sample", "another"):
        with pytest.raises(himalayas.SearchError):
            himalayas.company_jobs(slug, "Sample")
    assert len(calls) == 1
    assert himalayas._cooldown_until > himalayas.time.monotonic() + 590


def test_board_reuses_feed_identity_and_expiry(monkeypatch):
    def get(url, *, allow_redirects):
        assert not allow_redirects
        assert parse_qs(urlsplit(url).query) == dict(company=["sample"], page=["1"], sort=["recent"],
                                                     country=["IN"], ai_training=["hide"])
        return json.dumps(dict(jobs=[_item(), _item(), _item(expiryDate=1),
                                     _item(locationRestrictions=["US"])], totalCount=4))

    monkeypatch.setattr(himalayas, "fetch", get)
    board = extra_registry.Board("himalayas", "sample", "Sample")
    job, = board.fetch()
    assert job.source == board.key
    assert job.source_expires_at == 2_100_000_000
    assert job.location == "Remote - India"
    assert job.fingerprint == replace(job, source="himalayas").fingerprint


@pytest.mark.parametrize("changes", [
    {"companyName": "Different"}, {"companySlug": "elsewhere"},
    {"guid": "https://himalayas.app/companies/someone/jobs/developer"},
    {"applicationLink": "https://example.com/wrong"},
])
def test_mixed_employer_or_url_cannot_enter_a_reviewed_board(monkeypatch, changes):
    monkeypatch.setattr(himalayas, "fetch", lambda *a, **kw: json.dumps(dict(jobs=[_item(**changes)])))
    with pytest.raises(himalayas.SearchError) as error:
        himalayas.company_jobs("sample", "Sample")
    assert not error.value.postings


def test_page_limit_returns_partial_results(monkeypatch):
    monkeypatch.setattr(himalayas, "MAX_PAGES", 1)
    monkeypatch.setattr(himalayas, "fetch", lambda *a, **kw: json.dumps(dict(jobs=[_item()], totalCount=30)))
    with pytest.raises(himalayas.SearchError) as error:
        himalayas.company_jobs("sample", "Sample")
    assert len(error.value.postings) == 1


def test_long_location_list_remains_searchable_without_claiming_worldwide():
    places = ["Canada", "US", "UAE", "UK", "China", "Australia", "Japan", "Singapore", "Germany"]
    assert not himalayas._location(_item(locationRestrictions=places))
    places.append("India")
    assert himalayas._location(_item(locationRestrictions=places)) == "Remote - India and 9 other locations"
