"""Verified listings from public employer search and detail pairs."""
import asyncio
import json

import pytest

from jobfinder import watch
from jobfinder.discover import extra_boards, extra_registry, phenom

SLUG = "bcg-technology"
COMPANY, BASE, PREFIX = phenom.TARGETS[SLUG]
URL = BASE + "/search-results"


def hit(number=111, **changes):
    return dict(dict(siteType="external", title="Delivery AI Software Engineer", jobId=str(number),
                     jobSeqNo=f"{PREFIX}{number}EXTERNALENGLOBAL", location="Bengaluru, India",
                     category="Technology and Engineering"), **changes)


def search(rows, total=None):
    block = dict(status=200, hits=len(rows), totalHits=len(rows) if total is None else total, data=dict(jobs=rows))
    return "var data = " + json.dumps({"eagerLoadRefineSearch": block}) + ";"


def page(number=111, **changes):
    row = dict(hit(number), description="<b>Develop and ship the production AI software platform.</b>",
               postedDate="2026-01-20T04:00:00.000+0000")
    row.update(changes)
    return json.dumps({"jobDetail": dict(status=200, hits=1, data=dict(job=row))})


def test_idfc_first_bank_search_and_detail_must_agree_on_india_tenant_and_public_id():
    slug = "idfc-first-bank"
    site = "https://careers.idfcfirst.bank.in/in/en"
    data = dict(jobId="P-235103", jobSeqNo="IFBAINP235103ENIN", country="India",
                title="Territory Manager-2 Wheeler Loan", category="Retail Assets",
                location="Pali, Rajasthan, India", jobVisibility=["external", "internal"])
    row = hit(**data)
    invalid = [dict(row, **change) for change in (
        {"jobSeqNo": "IFBAINP235109ENIN"}, {"jobSeqNo": "IFBAINP235103ENUS"},
        {"jobId": "P-235103/other"}, {"country": "Singapore"}, {"siteType": "internal"},
    )]
    found, _ = phenom.search_page(search([row, *invalid]), slug)
    assert found == [row]
    job = phenom.detail(page(**data), row, slug)
    assert (job.source, job.company, job.url) == ("static:" + slug, "IDFC FIRST Bank", site + "/job/P-235103")
    assert not phenom.detail(page(**(data | {"country": "Other"})), row, slug)
    assert not phenom.detail(page(**(data | {"jobSeqNo": "IFBAINP235109ENIN"})), row, slug)


def test_quest_global_requires_external_quest_sequence_and_matching_requisition():
    slug = "quest-global"
    data = dict(jobId="P-125472", jobSeqNo="QGRQGAGLOBALP125472EXTERNALENGLOBAL",
                title="Software Engineer", country="India", location="Bengaluru, Karnataka, India",
                category="Energy", jobVisibility=["external", "internal"])
    row = hit(**data)
    internal = dict(row, jobSeqNo="QGRQGAGLOBALP125472INTERNALENGLOBAL")
    mismatch = dict(row, jobId="P-125473")
    found, _ = phenom.search_page(search([row, internal, mismatch]), slug)
    assert found == [row]
    job = phenom.detail(page(**data), row, slug)
    assert job.company == "QUEST Global" and job.source == "static:quest-global"
    assert job.url == "https://careers.quest-global.com/global/en/job/P-125472"
    assert not phenom.detail(page(**internal), row, slug)
    assert not phenom.detail(page(**mismatch), row, slug)


def test_requires_public_tenant_category_and_detail_agreement():
    jobs, total = phenom.search_page(search([hit(), hit(123, category="Marketing"), hit(124, siteType="internal"),
                                            hit(125, jobSeqNo="OTHERORG111"), hit(jobId="../other")]), SLUG)
    assert total == 5 and jobs == [hit()]
    post = phenom.detail(page(expiryDate="2099-10-01T04:30:00Z"), jobs[0], SLUG)
    assert (post.title, post.company, post.source) == (hit()["title"], COMPANY, "static:" + SLUG)
    assert post.source_expires_at and post.posted_at == "2026-01-20"
    assert post.url == BASE + "/job/111"
    assert post.requisition_id == "111" and post.location == "Bengaluru, India"


@pytest.mark.parametrize("changes", [
    {"jobSeqNo": PREFIX + "12345"}, {"jobId": "222"}, {"siteType": "internal"}, {"title": "Another role"},
    {"postingStatus": "Cancelled", "atsStatus": "Open"}, {"postingStatus": "Hold"}, {"jobVisibility": ["internal"]},
    {"expiryDate": "2020-10-01T00:00:00Z"}, {"closingDate": "unknown"}, {"isJobClosed": True},
    {"category": "Marketing"}, {"postedDate": "2099-01-20T00:00:00Z"}, {"description": ""},
    {"description": "We are fetching job description for you…"},
])
def test_rejects_wrong_employer_closed_or_ambiguous_details(changes):
    assert not phenom.detail(page(**changes), hit(), SLUG)


@pytest.mark.parametrize("doc", ["", "{}", search([]) * 2, search([], 8), search([hit()], 0)])
def test_malformed_search_does_not_report_empty(doc):
    with pytest.raises(watch.WatchError):
        phenom.search_page(doc, SLUG)


def test_prefer_detail_location_when_index_is_stale():
    assert phenom.detail(page(location="Paris, France"), hit(), SLUG).location == "Paris, France"


def test_approved_target_and_robots_required(monkeypatch):
    pytest.importorskip("protego")
    monkeypatch.setattr(phenom.config, "hosted", lambda: False)
    monkeypatch.setattr(phenom.crawl_pages, "_resolve", lambda h: "192.0.2.45")
    seen = []

    async def robots(link, ip, *, robots=False):
        assert robots
        seen.append(link)
        return "User-agent: *\nDisallow: /global/"

    monkeypatch.setattr(phenom.crawl_pages, "_get", robots)
    for url, owner in [(URL, "Other"), (URL + "?evil", COMPANY), (URL, COMPANY)]:
        with pytest.raises(watch.WatchError):
            phenom.jobs(url, owner, SLUG)
    assert seen == ["https://careers.bcg.com/robots.txt"]


def test_hourly_pages_rotate_through_every_rank_and_keep_partial_results(monkeypatch):
    pytest.importorskip("protego")
    monkeypatch.setattr(phenom.config, "hosted", lambda: False)
    monkeypatch.setattr(phenom.crawl_pages, "_resolve", lambda h: "192.0.2.45")
    board = extra_registry.Board("static", SLUG, COMPANY, url=URL)
    seen = set()

    async def wait(delay):
        assert delay >= 1

    async def get(link, ip, *, robots=False):
        if robots:
            return "User-agent: *\nAllow: /"
        if link.startswith(URL):
            start = 100 if link == URL else 110
            return search([hit(i) for i in range(start, start + 10)], 20)
        return page(int(link.split("/")[-1]))

    monkeypatch.setattr(asyncio, "sleep", wait)
    monkeypatch.setattr(phenom.crawl_pages, "_get", get)
    for hour in range(5):
        monkeypatch.setattr(phenom.time, "time", lambda: hour * 3600)
        with pytest.raises(extra_boards.DetailLimit) as caught:
            board.fetch()
        assert len(caught.value.postings) == 12
        seen.update(int(j.requisition_id) for j in caught.value.postings)
    assert seen == set(range(100, 120))
