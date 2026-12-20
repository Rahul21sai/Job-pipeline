"""Synthetic fixtures covering three employer-specific public ATS formats."""
import json

import pytest

from jobfinder.discover import extra_registry, hosted_careers as boards
from jobfinder.discover.static_jobs import ListingError

POST = "11111111-1111-4111-8111-111111111111"
DEEL = f"https://jobs.deel.com/klarna/job-details/{POST}/overview"
TEAMTAILOR = "https://crunchbase.na.teamtailor.com/jobs/123456-principal-engineer"
FACTORIAL = "/embed/job_posting/artist-654321"


def extract(slug, html):
    company, url = boards.TARGETS[slug]
    return boards.extract(html, url, company, slug)


def crunchbase(link=TEAMTAILOR):
    return f"""<title>Current job openings - Crunchbase</title>
        <ul><li><a href="{link}"><span></span>Principal Engineer</a>
          <span title="California, New York">Multiple locations</span>
          <span>Fully Remote</span>
        </li></ul>"""


def funplus(path=FACTORIAL):
    return f"""<title>FunPlus - Job offers, offices and team</title>
        <h3 class="factorial__headingFontFamily">Lisbon</h3>
        <ul><li data-location-key="city:lisbon" data-job-postings-url="{path}">
        <div class="factorial__headingFontFamily">Senior Level Artist</div>
        <div>Hybrid</div><a href="{path}">Apply now</a></li></ul>"""


def klarna(link=DEEL, slug="klarna", **changes):
    row = {"title": "Data Engineer", "id": POST, "jobId": "test-id",
           "job": {"id": "test-id", "jobLocations": [
               {"location": {"name": "Stockholm", "country": {"name": "Sweden"}}}],
               "workArrangementEnum": "HYBRID",
               "jobEmploymentTypes": [{"employmentType": {"name": "Full-time"}}]}}
    data = json.dumps({"preferredOrganizationName": "Klarna", "jobPostings": [row | changes],
                       "orgSlug": slug}, separators=(",", ":"))
    items = {"@type": "ItemList", "itemListElement": [{"@type": "ListItem", "url": link}]}
    return ('<link rel="canonical" href="https://jobs.deel.com/klarna"/>'
            f'<script type="application/ld+json">{json.dumps(items)}</script>'
            f'<script>self.__next_f.push({json.dumps([1, data])})</script>')


def test_teamtailor_only_published_roles_on_approved_employer():
    item, = extract("crunchbase", crunchbase())
    assert (item.title, item.location, item.url, item.workplace_type, item.board_posting_id) == (
        "Principal Engineer", "California, New York", TEAMTAILOR, "remote", "123456")
    assert not extract("crunchbase", crunchbase(TEAMTAILOR.replace("crunchbase.", "other.")))
    assert not extract("crunchbase", crunchbase(TEAMTAILOR + "?redirect=other"))
    assert not extract("crunchbase", crunchbase().replace("Crunchbase", "Unrelated"))
    assert not extract("crunchbase", crunchbase().replace("Principal Engineer", "Job closed"))


def test_factorial_requires_agreeing_card_and_link():
    role, = extract("funplus", funplus())
    assert (role.company, role.title, role.location, role.workplace_type) == (
        "FunPlus", "Senior Level Artist", "Lisbon", "hybrid")
    assert role.url == "https://funplus.factorialhr.com" + FACTORIAL
    assert not extract("funplus", funplus().replace(FACTORIAL, FACTORIAL + "1", 1))
    assert not extract("funplus", funplus("//wrong.invalid" + FACTORIAL))
    assert not extract("funplus", funplus().replace("Apply now", "Position filled"))


def test_deel_requires_both_explicit_url_and_matching_published_record():
    role, = extract("klarna", klarna())
    assert (role.title, role.url, role.location, role.workplace_type, role.employment_type) == (
        "Data Engineer", DEEL, "Stockholm, Sweden", "hybrid", "Full-time")
    assert role.board_posting_id == POST
    assert not role.posted_at
    assert not extract("klarna", klarna(DEEL.replace("klarna", "other")))
    assert not extract("klarna", klarna(slug="unrelated"))
    assert not extract("klarna", klarna(id="wrong"))
    assert not extract("klarna", klarna(jobId="wrong"))
    assert not extract("klarna", klarna(isPublished=False))
    assert not extract("klarna", klarna(title="Apply now"))
    assert not extract("klarna", klarna().replace("self.__next_f.push(", "self.__next_f.push(invalid"))


def test_registry_dispatch_uses_local_transport_and_preserves_gone_filter(monkeypatch, tmp_path):
    monkeypatch.setattr(boards.config, "hosted", lambda: False)
    monkeypatch.setattr(boards.config, "ROOT", tmp_path)
    company, url = boards.TARGETS["crunchbase"]
    monkeypatch.setattr(boards.crawl_pages, "_resolve", lambda host: "example-address")
    calls = []

    async def fetch(page, address):
        calls.append((page.url, address))
        return crunchbase()

    monkeypatch.setattr(boards.crawl_pages, "_fetch", fetch)
    board = extra_registry.Board("static", "crunchbase", company, url=url)
    role, = board.fetch()
    assert role.source == "static:crunchbase"
    from jobfinder.discover import verified_pages
    monkeypatch.setattr(verified_pages, "_cache", lambda base: {TEAMTAILOR: {"state": "Gone"}})
    assert not board.fetch()
    with pytest.raises(ListingError):
        boards.jobs(url, "Other", "crunchbase")
    with pytest.raises(ListingError):
        boards.jobs(url + "/login", company, "crunchbase")
    monkeypatch.setattr(boards.config, "hosted", lambda: True)
    with pytest.raises(ListingError):
        board.fetch()
    assert calls == [(url, "example-address")] * 2
