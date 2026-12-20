"""Offline India careers tests with synthetic, public-looking examples."""
from html import escape
import json

import pytest

from jobfinder.discover import india_cards as source


def board(slug):
    company, url = source.SOURCES[slug]
    return url, company, slug


def vacancy(**extra):
    return dict({
        "id": "102070000019725033", "Posting_Title": "Software Engineer", "Publish": True,
        "Is_Locked": False, "Date_Opened": "2025-11-15", "City": "Bengaluru", "Country": "India",
        "Job_Description": "Work on a public product.", "Job_Type": "New",
    }, **extra)


def list_html(rows, slug="qure-ai"):
    _, url, title = source._ZOHO[slug]
    return (f'<title>{title}</title><meta property="og:url" content="{url}">'
            f'<input id="jobs" type="hidden" value="{escape(json.dumps(rows))}">')


@pytest.mark.parametrize("slug,code", [("qure-ai", "102070000019725033"), ("netweb-software", "63046000009327059")])
def test_public_postings_use_individual_detail_id_and_true_publication_flag(slug, code):
    items = [vacancy(id=code), vacancy(Publish=False), vacancy(Publish="false"),
             vacancy(Is_Locked=True), vacancy(Posting_Title="Expired"), vacancy(id="bad"),
             vacancy(Date_Opened="tomorrow"), vacancy(Date_Opened="3000-01-02")]
    url, company, slug = board(slug)
    job, = source.extract(list_html(items, slug), url, company, slug)
    assert job.title == "Software Engineer" and job.company == company
    assert job.location == "Bengaluru, India" and job.url == url + "/" + code
    assert job.board_posting_id == code and job.posted_at == "2025-11-15"
    assert job.description == "Work on a public product." and not job.employment_type


def test_refuse_conflicting_ids_wrong_brand_and_wrong_canonical_site():
    assert not source.extract(list_html([vacancy(), vacancy(Posting_Title="Other")]), *board("qure-ai"))
    page = list_html([vacancy()])
    assert not source.extract(page.replace("Qure.ai", "Another"), *board("qure-ai"))
    assert not source.extract(page.replace("career.qure.ai", "example.org"), *board("qure-ai"))
    assert not source.extract(page, *board("netweb-software"))


JAR = """<title>Careers At Jar - Join The Leading Gold Savings App In India</title>
<div class="job-item" data-department="Engineering">
<div class="font-frank">Engineer</div><span>&bull; <span>Bengaluru</span></span>
<a href="https://changejar.applytojob.com/apply/job_20251120090550_ABCDEF0123456789">Apply</a></div>"""


def test_jar_uses_only_visible_cards_and_exact_application_tenant():
    visible, = source.extract("<template>" + JAR + "</template>" + JAR, *board("jar"))
    assert visible.title == "Engineer" and visible.location == "Bengaluru"
    assert visible.url.endswith("/job_20251120090550_ABCDEF0123456789")
    for before, after in [("changejar.", "other."), ("job-item", "job-item disabled"),
                          ("Engineer</div>", "Engineer (closed)</div>"), ("At Jar", "At Other"),
                          ("ABCDEF0123456789", "ABCDEF0123456789?src=other")]:
        assert not source.extract(JAR.replace(before, after), *board("jar"))
    assert not source.extract('<section style="display: none">' + JAR + "</section>", *board("jar"))


ABC = """<h1>Data Engineer</h1><p>Location: India Maharashtra Kharghar</p>
<p>Organization: Financial Services</p><h2>Job Description:</h2>
<p>Aditya Birla Capital Limited is hiring for its engineering division.
Develop and test the data platform.</p>
<a href="https://abgcareers.peoplestrong.com/job/detail/ABG111830">Apply to Job</a>"""


def test_aditya_birla_requires_the_reviewed_division_and_matching_application():
    args = board("abc-abg111830")
    row, = source.extract(ABC, *args)
    assert row.requisition_id == "ABG111830" and row.title == "Data Engineer"
    assert row.location == "India Maharashtra Kharghar" and not row.posted_at
    for before, after in [("Capital Limited", "Housing Limited"), ("ABG111830", "ABG000000"),
                          ("Financial Services", "Chemicals"), ("Apply to Job", "Closed"),
                          ("Data Engineer", "Other title")]:
        assert not source.extract(ABC.replace(before, after), *args)


def qburst(**changes):
    url = board("qburst-dc-dev-183")[0]
    item = {"@type": "JobPosting", "@id": url + "#jobposting", "url": url, "title": "Senior Engineer",
            "datePosted": "2025-01-02T09:00:00Z", "jobLocation": {"name": "India - Trivandrum"},
            "hiringOrganization": {"name": "QBurst", "@id": "https://www.qburst.com/#organization"},
            "description": "<p>Build mobile applications.</p>", **changes}
    return ('<script type="application/ld+json">' + json.dumps({"@graph": [item]})
            + '</script><h2>Apply For Senior Engineer</h2>')


def test_qburst_visible_application_matches_listing_and_expiry():
    args = board("qburst-dc-dev-183")
    role, = source.extract(qburst(validThrough="2099-09-01"), *args)
    assert role.title == "Senior Engineer" and role.location == "India - Trivandrum"
    assert role.source_expires_at and role.posted_at == "2025-01-02"
    assert role.description == "Build mobile applications."
    for changes in ({"validThrough": "2025-02-01"}, {"validThrough": "invalid"}, {"url": "https://other.example"},
                    {"hiringOrganization": {"name": "Other"}}, {"title": "Other"}, {"datePosted": "3000-02-03"}):
        assert not source.extract(qburst(**changes), *args)


@pytest.mark.parametrize("slug,html", [
    ("qure-ai", list_html([vacancy()])), ("jar", JAR),
    ("abc-abg111830", ABC), ("qburst-dc-dev-183", qburst()),
])
def test_exact_public_source_only(slug, html):
    url, name, slug = board(slug)
    assert not source.extract(html, url + "?x=y", name, slug)
    assert not source.extract(html, url, "Other", slug)
    assert not source.extract(html, url, name, slug + "-other")


def test_qburst_cities_are_kept_together_on_one_listing():
    args = board("qburst-dc-dev-183")
    cities = [{"name": city} for city in ("India - Trivandrum", "India - Chennai", "India - Bangalore")]
    role, = source.extract(qburst(jobLocation=cities + cities[:1]), *args)
    assert role.location == "India - Trivandrum; India - Chennai; India - Bangalore"
    assert not source.extract(qburst(jobLocation=cities + [{"name": "Other"}]), *args)
    assert not source.extract(qburst(jobLocation=[]), *args)


def test_zoho_remote_does_not_imply_india_and_opened_date_is_not_synthesized():
    page = list_html([vacancy(Remote_Job=True, Country=None, City=None)])
    role, = source.extract(page, *board("qure-ai"))
    assert role.workplace_type == "remote" and role.location == "Remote"
    assert not source.extract(list_html([vacancy(Date_Opened=None)]), *board("qure-ai"))


def test_same_employer_different_role_urls_are_not_interchangeable():
    assert not source.extract(ABC, *board("abc-abg111943"))
    assert not source.extract(qburst(), *board("qburst-ler-pyt-001"))
