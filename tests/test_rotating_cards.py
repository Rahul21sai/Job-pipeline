"""Synthetic fixtures for single-employer career sources."""
import json
from unittest.mock import AsyncMock
from xml.etree import ElementTree

import pytest

from jobfinder import watch
from jobfinder.discover import enterprise_cards, extra_boards, rotating_cards


URL = "https://www.wayfair.com/careers/job/software-engineer/2-20740"


def page(**changes):
    job = dict(title="Software Engineer", description="Design and maintain the company platform. " * 4,
               datePosted="2026-01-01T02:00:00", url="https://wayfair.avature.net/en_US/careers?folderId=20740",
               hiringOrganization=dict(name="Wayfair", sameAs="https://www.wayfair.com/careers"),
               jobLocation=dict(address=dict(addressLocality="Bangalore", addressCountry="India")))
    data = json.dumps(job | {"@type": "JobPosting"} | changes)
    return f"""<link rel="canonical" href="{URL}">
    <title>Software Engineer | Wayfair</title><h1>Software Engineer</h1>
    <dl><dt>Requisition ID:</dt><dd>20740</dd></dl>
    <button name="20740" type="button"><span>Apply</span></button>
    <script type="application/ld+json">{data}</script>"""


def test_wayfair_matching_visible_card_and_detail():
    j = rotating_cards.detail(page(), URL)
    assert (j.url, j.company, j.location, j.posted_at) == (URL, "Wayfair", "Bangalore, India", "2026-01-01")
    assert j.board_posting_id == j.requisition_id == "20740"
    assert enterprise_cards.TARGETS["wayfair"] == ("Wayfair", rotating_cards.INDEX)


@pytest.mark.parametrize("body", [
    page(title="Unrelated job"), page(url="https://wayfair.avature.net/en_US/careers?folderId=20741"),
    page(hiringOrganization={"name": "Other"}), page(datePosted="2099-05-01"),
    page(validThrough="2010-05-01"), page().replace("<button", "<button disabled"),
    page().replace("<button", "<div hidden><button").replace("</button>", "</button></div>"),
    page().replace("Apply", "Closed"), page().replace("Requisition ID:", "Other:"),
    page() + page(), page(description="This job has been filled. " * 8), page().replace(URL, URL + "?a"),
])
def test_wayfair_rejects_unverified_or_inactive_applications(body):
    assert rotating_cards.detail(body, URL) is None


def test_wayfair_restricts_sitemap_to_reviewed_detail_paths():
    def feed(*urls):
        parts = "".join(f"<url><loc>{url}</loc></url>" for url in urls)
        return ElementTree.fromstring(f'<urlset xmlns="{rotating_cards._NS[1:-1]}">{parts}</urlset>')
    assert rotating_cards.links(feed(URL, URL, URL.replace("wayfair.com", "elsewhere.com"),
                            URL + "?other", URL.replace("engineer", "engineer%2F.."))) == [URL]
    assert not rotating_cards.links(feed(URL, URL.replace("engineer", "manager")))


TRAVEL_URL = rotating_cards.TRAVEL + "/mj000424-software-engineer-customer-care"
TRAVEL_CARD = """<title>Software Engineer</title><h1>Software Engineer</h1>
<div><span>Job Posting Date</span><span>2026.01.02</span></div>
<div><span>Job Type</span><span>Regular</span></div>
<div><span>Team</span><span>Engineering</span></div>
<div><span>Location</span><span>BSD City, Indonesia</span></div>
<a href="https://hire-r1.mokahr.com/social-recruitment/traveloka/100008526#/job/5280cde5-0cda-43ab-bb83-f4cac0d73e1b/apply">
<span>Apply Now</span></a>
<h1>Job Description</h1><i>Job ID: MJ000424</i><p>Join Traveloka as a software engineer to build and
maintain our regional platform serving millions of customers.</p>
<h2>Similar Jobs</h2><a href="/jobs/mj000477-senior-backend-engineer-ai">Related job</a>
<a href="https://other.com/jobs/mj000425-anything">Other site</a>
<a href="/jobs/mj000475-elsewhere?redirect=other.com">Redirect</a>"""


def test_traveloka_requires_requisition_and_employer_apply_link():
    job, links = rotating_cards.travel_detail(TRAVEL_CARD, TRAVEL_URL)
    assert (job.title, job.company, job.location) == ("Software Engineer", "Traveloka", "BSD City, Indonesia")
    assert job.posted_at == "2026-01-02" and job.requisition_id == "MJ000424"
    assert "Related job" not in job.description
    assert links == [rotating_cards.TRAVEL + "/mj000477-senior-backend-engineer-ai"]
    assert not rotating_cards.travel_detail(TRAVEL_CARD, TRAVEL_URL.replace("traveloka.com", "other.com"))[0]
    assert len({url for hour in range(5) for url in rotating_cards.travel_starts(hour)}) == 15


@pytest.mark.parametrize("before, after", [
    ("100008526", "100008529"), ("MJ000424", "MJ000426"), ("2026.01.02", "2099.01.02"),
    ("Apply Now", "Job closed"), ("<a href", "<a hidden href"),
    ("Software Engineer</h1>", "Other job</h1>"), ("Join Traveloka", "Job has been filled at Traveloka"),
])
def test_inactive_traveloka_card_cannot_contribute_links(before, after):
    assert rotating_cards.travel_detail(TRAVEL_CARD.replace(before, after), TRAVEL_URL) == (None, [])


def test_traveloka_visits_only_the_reviewed_site_and_preserves_partial_results(monkeypatch):
    calls = []

    async def read(url):
        calls.append(url)
        if url == TRAVEL_URL:
            return TRAVEL_CARD
        if len(calls) == 2:
            raise watch.WatchError("Unexpected HTTP status 500.")
        raise watch.WatchError("Unexpected HTTP status 404.")

    monkeypatch.setattr(enterprise_cards.config, "hosted", lambda: False)
    monkeypatch.setattr(enterprise_cards, "_reader", AsyncMock(return_value=read))
    with pytest.raises(extra_boards.DetailLimit) as exc:
        enterprise_cards.jobs(rotating_cards.TRAVEL, "Traveloka", "traveloka")
    assert [j.url for j in exc.value.postings] == [TRAVEL_URL]
    assert all(link.startswith(rotating_cards.TRAVEL + "/") for link in calls)
    assert len(calls) == len(set(calls)) <= 12
    assert rotating_cards.TRAVEL + "/mj000477-senior-backend-engineer-ai" in calls
