"""Offline checks of the public Zoho Recruit careers page format."""
from html import escape
import json

import pytest

from jobfinder.discover import base, extra_boards, india_boards
from jobfinder.discover.ats_boards import BoardError


def html(rows):
    return ('<meta property="og:url" content="https://example.zohorecruit.com/jobs/Careers">'
            f'<input type="hidden" id="jobs" value="{escape(json.dumps(rows))}">')


def listing(**change):
    return {"id": "123456", "Posting_Title": "Software Developer - II",
            "Country": "IN", "City": "Bangalore", "Job_Type": "Full time",
            "Work_Experience": "3-5 years", "Publish": True, "Is_Locked": False} | change


def test_published_records_only_and_strong_job_identity():
    doc = html([listing(), listing(), listing(id="2", Is_Locked=True),
                listing(id="3", Publish=False, Keep_on_Career_Site=True)])
    item, = india_boards.extract(doc, "example", "Example")
    assert item.company == "Example" and item.source == "zoho:example"
    assert item.description_is_summary and "3-5 years" in item.description
    assert item.location == "Bangalore, India"
    assert item.url == "https://example.zohorecruit.com/jobs/Careers/123456/Software-Developer-II?source=CareerSite"
    assert item.fingerprint == base.employer_identity("", item.url)
    assert not base.employer_identity("", item.url.replace("example.", "example.evil."))


def test_invalid_and_partial_results_do_not_masquerade_as_empty():
    assert india_boards.extract(html([]), "example", "Example") == []
    for doc in ("", html({}), html([]).replace("example.", "other.")):
        with pytest.raises(BoardError):
            india_boards.extract(doc, "example", "Example")
    with pytest.raises(extra_boards.SearchError) as error:
        india_boards.extract(html([listing(), listing(id="bad")]), "example", "Example")
    assert len(error.value.postings) == 1
    with pytest.raises(BoardError):
        india_boards.zoho("not.a.valid.tenant", "Example")


def test_india_board_keeps_region_specific_identity_and_publish_checks():
    doc = html([listing(), listing(id="2", Publish=False),
                listing(id="3", Is_Locked=True)]).replace("zohorecruit.com", "zohorecruit.in")
    role, = india_boards.extract(doc, "example", "Example", provider="zoho-in")
    assert role.source == "zoho-in:example"
    assert role.url == "https://example.zohorecruit.in/jobs/Careers/123456/Software-Developer-II?source=CareerSite"
    assert role.fingerprint == base.employer_identity("", role.url)
    assert role.fingerprint != base.employer_identity("", role.url.replace(".in/", ".com/"))
    with pytest.raises(BoardError):
        india_boards.extract(doc, "example", "Example")
    for invalid in (html([listing()]), doc.replace(".in/", ".in.bad.org/"),
                    doc.replace("example.", "other."), doc.replace("Careers", "careers")):
        with pytest.raises(BoardError):
            india_boards.extract(invalid, "example", "Example", provider="zoho-in")
    with pytest.raises(BoardError):
        india_boards.extract(doc, "example", "Example", provider="unregistered")


def test_region_is_explicit_and_never_falls_back_to_another_host(monkeypatch):
    from jobfinder.discover import crawl_pages

    calls = []

    async def fetch(page, address):
        calls.append((page.url, address))
        return html([listing()]).replace("example.zohorecruit.com/jobs/Careers",
                                          "go-yubi.zohorecruit.in/jobs/careers")

    monkeypatch.setattr(india_boards.config, "hosted", lambda: False)
    monkeypatch.setattr(crawl_pages, "_resolve", lambda host: "pinned")
    monkeypatch.setattr(crawl_pages, "_fetch", fetch)
    role, = india_boards.zoho_in("go-yubi", "Yubi")
    assert role.url.startswith("https://go-yubi.zohorecruit.in/jobs/careers/123456/")
    assert role.fingerprint == base.employer_identity("", role.url)
    assert calls == [("https://go-yubi.zohorecruit.in/jobs/careers", "pinned")]
    with pytest.raises(BoardError):
        india_boards.zoho_in("another.host", "Unknown")
    monkeypatch.setattr(india_boards.config, "hosted", lambda: True)
    with pytest.raises(BoardError):
        india_boards.zoho_in("go-yubi", "Yubi")
    assert len(calls) == 1
