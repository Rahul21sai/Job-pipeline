"""Careerjet v4 and Unstop adapters, tested against recorded response shapes.

No network: `tests/conftest.py` installs an autouse socket guard, so every test
here stubs the fetch layer.
"""
import json

import pytest

from jobfinder.discover import careerjet, unstop
from jobfinder.discover.base import ProfileSearchError

CJ = {"hits": 2, "jobs": [
    {"title": "Software Engineer", "company": "UiPath",
     "locations": "Bangalore, Karnataka", "url": "https://x/1",
     "date": "2026-09-26", "description": "Build."},
    {"title": "SDET", "company": "Varite", "locations": "Bangalore",
     "url": "https://x/2", "date": "2026-09-26", "description": "Test."}]}

US = {"data": {"data": [{
    "title": "Software Development Engineer", "seo_url": "https://unstop.com/j/1",
    "organisation": {"name": "Zomato"},
    "jobDetail": {"location": "Bengaluru", "min_experience": 1}}]}}


def test_careerjet_unconfigured_is_skipped_not_an_error(monkeypatch):
    monkeypatch.delenv("CAREERJET_API_KEY", raising=False)
    assert careerjet.configured() is False


def test_careerjet_maps_jobs(monkeypatch):
    monkeypatch.setenv("CAREERJET_API_KEY", "k")
    monkeypatch.setattr(careerjet, "_get", lambda url, key: json.dumps(CJ))
    out = careerjet.search("software engineer")
    assert [j.company for j in out] == ["UiPath", "Varite"]
    assert out[0].source == "careerjet"


def test_careerjet_empty_body_raises(monkeypatch):
    monkeypatch.setenv("CAREERJET_API_KEY", "k")
    monkeypatch.setattr(careerjet, "_get", lambda url, key: json.dumps({}))
    with pytest.raises(careerjet.BoardError):
        careerjet.search("x")


def test_unstop_unwraps_double_nested_data(monkeypatch):
    monkeypatch.setattr(unstop, "fetch", lambda url, **kw: json.dumps(US))
    out = unstop.search("software engineer")
    assert out[0].company == "Zomato"
    assert out[0].title == "Software Development Engineer"
    assert out[0].source == "unstop"


def test_unstop_missing_data_raises(monkeypatch):
    monkeypatch.setattr(unstop, "fetch", lambda url, **kw: json.dumps({}))
    with pytest.raises(unstop.BoardError):
        unstop.search("x")


# --- Additions beyond the plan's Step 1 -------------------------------------
# The plan's five tests leave three behaviours the plan's own prose calls
# non-negotiable unasserted. Each is cheap to pin down and expensive to
# rediscover from a live 403.


def test_careerjet_authenticates_with_key_as_username_and_empty_password(
        monkeypatch):
    """v4 is HTTP Basic with the API key as the USERNAME and an EMPTY password.

    Getting this wrong is a 401 that reads like a bad key, so it is asserted at
    the requests boundary rather than trusted to a comment.
    """
    captured = {}

    class FakeResponse:
        text = json.dumps(CJ)
        status_code = 200

        def raise_for_status(self):
            return None

    def fake_get(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse()

    monkeypatch.setenv("CAREERJET_API_KEY", "secret-key")
    monkeypatch.setattr(careerjet.requests, "get", fake_get)
    out = careerjet.search("software engineer")

    assert len(out) == 2
    assert captured["auth"] == ("secret-key", "")
    assert captured["url"].startswith("https://search.api.careerjet.net/v4/query")
    # v1 is plaintext HTTP only and 403s without a Referer header; v4 is the
    # TLS endpoint and must not be downgraded.
    assert "https://" in captured["url"]


def test_unstop_missing_inner_data_level_raises(monkeypatch):
    """Unstop double-nests: jobs live at payload["data"]["data"].

    An outer "data" that carries no inner "data" is the shape a changed API
    would return, and it must not read as a healthy empty board.
    """
    monkeypatch.setattr(unstop, "fetch",
                        lambda url, **kw: json.dumps({"data": {"total": 0}}))
    with pytest.raises(unstop.BoardError):
        unstop.search("x")


def test_unconfigured_careerjet_search_raises_rather_than_returning_empty(
        monkeypatch):
    """`configured()` is the skip gate; calling search() anyway is a bug.

    Returning [] here would make a missing key indistinguishable from a day
    with no matching requisitions, which is the same coverage-shrinking failure
    as a 200 with an empty body.
    """
    monkeypatch.delenv("CAREERJET_API_KEY", raising=False)
    with pytest.raises(careerjet.BoardError):
        careerjet.search("software engineer")


def test_careerjet_search_profile_survives_one_failing_title(monkeypatch):
    """Mirrors `adzuna.search_profile`: a dead title is not a dead source."""
    class Profile:
        locations = ["Bengaluru"]
        target_titles = ["Software Engineer", "Backend Engineer"]

    calls = []

    def flaky(keywords, location="Bengaluru", page=1, pagesize=25):
        calls.append(keywords)
        if keywords == "Software Engineer":
            raise careerjet.BoardError("429")
        return [careerjet.JobPosting(source="careerjet", company="UiPath",
                                     title=keywords)]

    monkeypatch.setenv("CAREERJET_API_KEY", "k")
    monkeypatch.setattr(careerjet, "search", flaky)
    out = careerjet.search_profile(Profile())
    assert calls == ["Software Engineer", "Backend Engineer"]
    assert [j.title for j in out] == ["Backend Engineer"]
    with pytest.raises(ProfileSearchError) as exc:
        careerjet.search_profile(Profile(), report_failures=True)
    assert exc.value.successful == 1
    assert [j.title for j in exc.value.postings] == ["Backend Engineer"]


# The live payload is richer than the plan's fixture: `details` carries the full
# JD inline, locations arrive as a list (usually empty), and min/max experience
# are separate nullable integers. Recorded from
# unstop.com/api/public/opportunity/search-result on 2026-09-27.
US_LIVE = {"data": {"current_page": 1, "total": 10000, "per_page": 2, "data": [{
    "title": "Software Engineer",
    "seo_url": "https://unstop.com/jobs/software-engineer-mackys-tech-1758843",
    "public_url": "jobs/software-engineer-mackys-tech-1758843",
    "organisation": {"name": "Macky's Tech"},
    "locations": [],
    "start_date": None, "approved_date": None,
    "updated_at": "2026-09-23T11:04:47+05:30",
    "address_with_country_logo": {"address": "", "city": "", "state": "",
                                  "country": ""},
    "details": "<p><strong>About the Company:</strong></p>"
               "<p>2-4 years of relevant experience required.</p>",
    "jobDetail": {"locations": [], "type": "wfh",
                  "min_experience": 2, "max_experience": 4}}]}}


def test_unstop_keeps_the_inline_jd_and_experience_in_description(monkeypatch):
    """The eligibility gate reads `description`, so both signals must survive.

    Unstop returns the full JD inline in `details` - no second request - and the
    only machine-readable YOE signal is the min/max pair, which is transcribed
    rather than dropped.
    """
    monkeypatch.setattr(unstop, "fetch", lambda url, **kw: json.dumps(US_LIVE))
    out = unstop.search("software engineer")
    assert len(out) == 1
    assert "2-4 years" in out[0].description          # from jobDetail
    assert "About the Company" in out[0].description  # from details, de-HTMLed
    assert "<p>" not in out[0].description
    assert out[0].posted_at == "2026-09-23"


def test_unstop_falls_back_to_the_work_mode_when_no_location_is_given(
        monkeypatch):
    """Most listings are type "wfh" with every location field empty.

    "Remote" is Unstop's own answer for those, and the profile matches on it;
    an empty string would drop the row from location scoring entirely.
    """
    monkeypatch.setattr(unstop, "fetch", lambda url, **kw: json.dumps(US_LIVE))
    assert unstop.search("software engineer")[0].location == "Remote"


def test_unstop_makes_a_relative_url_absolute(monkeypatch):
    payload = json.loads(json.dumps(US_LIVE))
    del payload["data"]["data"][0]["seo_url"]
    monkeypatch.setattr(unstop, "fetch", lambda url, **kw: json.dumps(payload))
    assert unstop.search("x")[0].url == (
        "https://unstop.com/jobs/software-engineer-mackys-tech-1758843")
