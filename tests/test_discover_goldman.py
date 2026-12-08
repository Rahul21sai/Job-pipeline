"""Goldman Sachs, Oracle Recruiting Cloud on the `hdpc` tenant.

The fixture below is a **trimmed real response**, captured 2026-09-29 from
`hdpc.fa.us2.oraclecloud.com` site CX_3002. Two of twenty requisitions kept, the
Facets block and ~30 always-null envelope scalars dropped, `ShortDescriptionStr`
cut to one clause. Every remaining key and value is verbatim.

Trimmed real responses rather than invented shapes, deliberately: two adapters in
this project passed their tests on invented fixtures and then returned nothing
from the live API, because the fixture encoded what the author assumed instead of
what the server sends.
"""
from __future__ import annotations

import json

import pytest

from jobfinder.discover import goldman


# One envelope item, `requisitionList` present, as the live tenant returns it.
LIVE = {"items": [{
    "TotalJobsCount": 828,
    "SiteNumber": "CX_3002",
    "Keyword": None,
    "requisitionList": [
        {"Id": "143223",
         "Title": "GBM - Private, CSG - Vice President, Lead Underwriter",
         "PrimaryLocation": "Dallas, TX, United States",
         "PrimaryLocationCountry": "US",
         "PostedDate": "2026-09-29",
         "ShortDescriptionStr": "The Commercial Real Estate Finance Group",
         "ExternalQualificationsStr": None,
         "ExternalResponsibilitiesStr": None},
        {"Id": "176851",
         "Title": "Controllers - Corporate Controllers - Senior Analyst",
         "PrimaryLocation": "Bengaluru, Karnataka, India",
         "PrimaryLocationCountry": "IN",
         "PostedDate": "2026-09-26",
         "ShortDescriptionStr": "Controllers",
         "ExternalQualificationsStr": None,
         "ExternalResponsibilitiesStr": None},
    ],
}]}

SITES = {"items": [
    {"SiteNumber": "CX_3002", "SiteURLName": "LateralHiring",
     "SiteName": "Experienced Professionals", "StatusCode": "ORA_ACTIVE"},
    {"SiteNumber": "CX_3001", "SiteURLName": "CampusHiring",
     "SiteName": "Campus", "StatusCode": "ORA_ACTIVE"},
    {"SiteNumber": "CX_2000", "SiteURLName": "Retired",
     "SiteName": "Old", "StatusCode": "ORA_INACTIVE"},
]}


class TestJobs:
    def test_maps_the_live_shape(self, monkeypatch):
        monkeypatch.setattr(goldman, "fetch", lambda url, **kw: json.dumps(LIVE))
        out = goldman.jobs(goldman.HOST, goldman.LATERAL_SITE, "Goldman Sachs")
        assert len(out) == 2
        first = out[0]
        assert first.company == "Goldman Sachs"
        assert first.title.startswith("GBM - Private")
        assert first.location == "Dallas, TX, United States"
        assert first.posted_at == "2026-09-29"
        assert first.req_id == "143223"
        assert first.source == "goldman:cx_3002"

    def test_url_is_the_candidate_facing_page(self, monkeypatch):
        """Not the raw Oracle path. `/roles/{id}` is the one prefix
        higher.gs.com's robots.txt allows, and it is the page a human wants."""
        monkeypatch.setattr(goldman, "fetch", lambda url, **kw: json.dumps(LIVE))
        out = goldman.jobs(goldman.HOST, goldman.LATERAL_SITE, "Goldman Sachs")
        assert out[0].url == "https://higher.gs.com/roles/143223"

    def test_description_is_left_empty_on_purpose(self, monkeypatch):
        """ShortDescriptionStr is recruiter free-text - on the newest 100 rows it
        was the literal placeholder 'x' 15 times and a bare division name 17
        more. Letting the gate parse a years requirement out of 'Controllers'
        would be worse than sending it to human review."""
        monkeypatch.setattr(goldman, "fetch", lambda url, **kw: json.dumps(LIVE))
        out = goldman.jobs(goldman.HOST, goldman.LATERAL_SITE, "Goldman Sachs")
        assert all(job.description == "" for job in out)

    def test_india_rows_survive_verbatim(self, monkeypatch):
        """Location strings are not normalised here. India spellings vary across
        boards and canonicalising early loses what the scorer needs."""
        monkeypatch.setattr(goldman, "fetch", lambda url, **kw: json.dumps(LIVE))
        out = goldman.jobs(goldman.HOST, goldman.LATERAL_SITE, "Goldman Sachs")
        assert out[1].location == "Bengaluru, Karnataka, India"


class TestTheDangerousFailure:
    """A request missing `expand=requisitionList` answers HTTP 200 with a live
    TotalJobsCount and no list at all. Reading that as an empty board would drop
    every Goldman requisition with no error anywhere to notice."""

    def test_missing_requisition_list_raises(self, monkeypatch):
        payload = {"items": [{"TotalJobsCount": 828, "SiteNumber": "CX_3002"}]}
        monkeypatch.setattr(goldman, "fetch",
                            lambda url, **kw: json.dumps(payload))
        with pytest.raises(goldman.BoardError) as excinfo:
            goldman.jobs(goldman.HOST, goldman.LATERAL_SITE, "Goldman Sachs")
        # The message has to name expand, or the next reader debugs the wrong end.
        assert "expand" in str(excinfo.value)
        assert "828" in str(excinfo.value)

    def test_expand_is_actually_in_the_url(self):
        url = goldman._url(goldman.HOST, goldman.LATERAL_SITE, "", 20)
        assert "expand=requisitionList" in url

    def test_missing_items_raises(self, monkeypatch):
        monkeypatch.setattr(goldman, "fetch", lambda url, **kw: json.dumps({}))
        with pytest.raises(goldman.BoardError):
            goldman.jobs(goldman.HOST, goldman.LATERAL_SITE, "Goldman Sachs")

    def test_non_json_raises(self, monkeypatch):
        monkeypatch.setattr(goldman, "fetch", lambda url, **kw: "<html>nope")
        with pytest.raises(goldman.BoardError):
            goldman.jobs(goldman.HOST, goldman.LATERAL_SITE, "Goldman Sachs")

    def test_present_but_empty_list_is_a_real_empty_answer(self, monkeypatch):
        """The key present and empty is genuine 'nothing matched' - that returns
        no postings rather than raising. Only a missing key is the bug."""
        payload = {"items": [{"TotalJobsCount": 0, "requisitionList": []}]}
        monkeypatch.setattr(goldman, "fetch",
                            lambda url, **kw: json.dumps(payload))
        assert goldman.jobs(goldman.HOST, goldman.LATERAL_SITE, "GS") == []


class TestFinderGrammar:
    def test_order_and_delimiters_are_literal(self):
        """The semicolon and commas are the finder's own grammar, not URL
        syntax. urlencode would escape them and Oracle answers 400."""
        assert goldman._finder("CX_3002", 20, "") == (
            "findReqs;siteNumber=CX_3002,limit=20,sortBy=POSTING_DATES_DESC")

    def test_a_multi_word_keyword_is_quoted_but_delimiters_are_not(self):
        got = goldman._finder("CX_3002", 5, "software engineer")
        assert got.startswith("findReqs;siteNumber=CX_3002,limit=5,")
        assert "keyword=software%20engineer" in got
        assert ";" in got and got.count(",") == 3

    def test_keyword_is_omitted_when_blank(self):
        assert "keyword" not in goldman._finder("CX_3002", 20, "")


class TestSites:
    def test_only_active_sites_are_returned(self, monkeypatch):
        monkeypatch.setattr(goldman, "fetch", lambda url, **kw: json.dumps(SITES))
        got = goldman.sites()
        assert [s[0] for s in got] == ["CX_3002", "CX_3001"]
        assert got[0][1] == "LateralHiring"

    def test_missing_items_raises_rather_than_reporting_no_sites(self,
                                                                monkeypatch):
        monkeypatch.setattr(goldman, "fetch", lambda url, **kw: json.dumps({}))
        with pytest.raises(goldman.BoardError):
            goldman.sites()


class TestSeeds:
    def test_lateral_site_only(self):
        """Campus is deliberately unseeded: every Goldman campus programme gates
        on a current graduating batch year, so those rows are noise for a lateral
        search. Reachable by passing CAMPUS_SITE if that changes."""
        assert goldman.SEEDS == [(goldman.HOST, goldman.LATERAL_SITE,
                                 "Goldman Sachs")]
        assert goldman.CAMPUS_SITE not in [s[1] for s in goldman.SEEDS]

    def test_site_number_is_a_constant_not_a_probe(self):
        """An unknown site number answers 200 with a populated list for every
        site unioned, and echoes the requested number back verbatim - so nothing
        in the payload reveals the substitution. It must never be discovered by
        probing."""
        assert goldman.LATERAL_SITE == "CX_3002"
