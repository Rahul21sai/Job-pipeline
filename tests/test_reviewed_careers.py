"""Live boundaries of the public index and direct-detail adapters."""
import asyncio
import json

import pytest

from jobfinder import employer_scopes
from jobfinder.discover import reviewed_careers as boards
from jobfinder.discover import _PRODUCT_TERMS


def parse(slug, html, detail=None):
    name, url = boards.TARGETS[slug]
    return boards.extract(html, url, name, slug, detail)


def test_cgi_requires_a_visible_employer_row_and_matching_requisition():
    html = """<title>Careers | CGI.com</title>
    <table><tr><td><a href="xweb.asp?NTKN=c&amp;clid=21001&amp;Page=JobDetails&amp;Jobid=J1226-1179&amp;BRID=1358859&amp;lang=1">J1226-1179</a></td>
    <td>Developer</td><td>Software</td><td>Hyderabad</td><td name="CountryCell">India</td></tr></table>"""
    result, = parse("cgi", html + html)
    assert result.location == "Hyderabad, India"
    assert result.url.endswith("&Page=JobDetails&Jobid=J1226-1179&BRID=1358859&lang=1")
    assert result.description_is_summary
    assert not parse("cgi", html + html.replace("Developer", "Writer"))
    for old, new in [("clid=21001", "clid=21003"), (">J1226-1179", ">J1226-1180"),
                     ("CGI.com", "Example"), ("xweb.asp", "//other.example"),
                     ("<tr>", "<tr hidden>"), ("Software", "Position is closed")]:
        assert not parse("cgi", html.replace(old, new))


def test_mtoag_card_is_scoped_to_one_listing():
    card = """<title>Careers | MTOAG</title><div>
    <h3>We're Hiring | Developer</h3>Experience 1 year Location Jaipur Employment Type Full-time
    <a href="/career_post/flutter-developer">View More</a></div>"""
    job, = parse("mtoag", card)
    assert (job.title, job.location) == ("Developer", "Jaipur")
    bad_geo, = parse("mtoag", card.replace("Location Jaipur", "Location Developer"))
    assert not bad_geo.location
    for attrs in ['class="hidden"', 'class="d-none"', 'inert', 'style="display:none"', 'aria-hidden="true"']:
        assert not parse("mtoag", card.replace("<div>", "<div " + attrs + ">"))
    for value in ("Applications are closed", "Position closed", "No longer hiring"):
        assert not parse("mtoag", card.replace("1 year", value))
    assert not parse("mtoag", card.replace("/career_post/", "//other.example/"))
    assert not boards.extract(card, boards.TARGETS["mtoag"][1], "Wrong", "mtoag")


def test_direct_pages_need_current_index_and_application():
    title = "Senior Manager, Customer Success &amp; Growth"
    index = f'<a href="/who-we-are/careers/senior-manager-customer-success-growth">{title} (OPEN)</a>'
    detail = (f'<title>TeamGantt</title><body><h1>{title}</h1>Remote (US)'
              '<a href="mailto:candidates@teamgantt.com?subject=Application">Apply now</a></body>')
    assert len(parse("teamgantt", index, detail)) == 1
    assert not parse("teamgantt", index.replace("OPEN", "CLOSED"), detail)
    assert not parse("teamgantt", index, detail.replace("Apply now", "Closed"))
    index = '<a href="./career-and-culture/director-of-product-management">View</a>'
    title = "Director of Product Management"
    detail = (f'<title>{title} | Careers | OpenXcell</title><body>{title} Remote Full-Time United States '
              '<a href="https://forms.gle/example">Apply Now</a></body>')
    assert len(parse("openxcell", index, detail)) == 1
    assert not parse("openxcell", index, detail.replace("forms.gle/", "forms.gle.example/"))


def test_epam_reject_expiry_duplicates_wrong_identifier_and_unknown_location():
    url = boards.TARGETS["epam"][1]
    data = {"@type": "JobPosting", "title": "Java Engineer", "hiringOrganization": {"name": "EPAM Systems"},
            "identifier": {"value": boards._REQUISITIONS[0].removesuffix("_en")},
            "datePosted": "2026-01-01", "validThrough": "2099-01-01T10:01:00Z",
            "jobLocation": [{"address": {"addressCountry": "India"}}]}

    def page(item):
        return ('<h1>Java Engineer</h1><button>Apply</button>'
                f'<script type="application/ld+json">{json.dumps(item)}</script>')

    html = page(data)
    assert boards._epam(html, url).location == "India"
    assert not boards._epam(html + html, url)
    assert not boards._epam(html.replace("Apply", "Apply later"), url)
    for field, value in [("validThrough", "2020-01-01"), ("hiringOrganization", {"name": "Other"}),
                         ("datePosted", "bad"), ("jobLocation", [None]), ("title", "Other"),
                         ("identifier", {"value": "invalid"}), ("jobLocationType", "TELECOMMUTE")]:
        assert not boards._epam(page({**data, field: value}), url)

    async def read(link):
        if link == url:
            return html
        raise boards.watch.WatchError("Unexpected HTTP status 410.")

    assert len(asyncio.run(boards._epam_batch(read))) == 1


@pytest.mark.parametrize("source,employer,label,term", [
    ("workday:redhat", "Red Hat", "Ansible (Red Hat)", "Consultant, Ansible"),
    ("workday:broadcom", "Broadcom", "VMware", "Product Manager - VMware vSphere"),
    ("workday:salesforce", "Salesforce", "Informatica", "Informatica Cloud Account Executive"),
    ("workday:tencent", "Tencent", "Tencent Games", "Game Research & Development Intern"),
    ("smartrecruiters:SAPITBusinessSysteme", "SAP", "SAP SE (Services/Consulting)", "Business Processes Consultant"),
    ("static:deloitte-us", "Deloitte", "Deloitte Consulting LLP (Services)", "US E-Consulting Services - Architect")
])
def test_explicit_product_and_service_title_required(source, employer, label, term):
    rule = next(r for r in employer_scopes._RULES[source] if r.label == label)
    reg = {label: {"url": rule.seed}}
    tenant = {source: employer}
    row = dict(company=employer, source=source, title=term, url=rule.prefix + ("" if source.startswith("static") else "1"))
    assert employer_scopes.owners(row, reg, tenant) == {label}
    for change in [dict(title="Product Specialist"), dict(url="https://example.org/"), dict(company="Other")]:
        assert not employer_scopes.owners(row | change, reg, tenant)
    assert not employer_scopes.owners(row, {}, tenant)
    assert not employer_scopes.owners(row, reg, {})
    assert _PRODUCT_TERMS.get(("salesforce", "wd12", "Mulesoft_Careersite", "MuleSoft")) is None


@pytest.mark.parametrize("place", ["Jaipur (On-site)", "Sodala , Jaipur", "Thane, Maharashtra",
                                   "Bhubaneswar, Orissa", "Trivandrum, Kerala", "Nagpur", "Chandigarh, Punjab",
                                   "Ghaziabad, Uttar Pradesh", "Patna, Bihar", "Coimbatore, Tamil Nadu"])
def test_non_metro_india_locations_on_employer_cards(place):
    from jobfinder import employer_jobs
    assert employer_jobs._in_india(place)
    assert not employer_jobs._in_india("Thanet, UK")
    assert not employer_jobs._in_india("5 Locations")


def test_shared_salesforce_requisition_preserves_both_filters_without_double_counting():
    from collections import Counter
    from jobfinder import employer_jobs as ej

    base = "https://salesforce.wd12.myworkdayjobs.com/"
    sf = dict(source="workday:salesforce", company="Salesforce", title="Informatica Sales Specialist",
              location="Bengaluru", url=base + "External_Career_Site/job/India/Role_JR347118")
    ms = dict(sf, source="workday:salesforce.mulesoft", company="MuleSoft",
              url=base + "Mulesoft_Careersite/job/India/Role_JR347118-2")
    pairs = [(ms, {"MuleSoft", "Informatica"}), (sf, {"Salesforce", "Informatica"})]
    for inputs in (pairs, pairs[::-1]):
        counts = Counter({"Informatica": 2, "Salesforce": 1, "MuleSoft": 1})
        assert ej._combine_shared(list(inputs), counts) == [(sf, set(counts))]
        assert set(counts.values()) == {1}
    for different in [dict(location="New York"), dict(url=ms["url"].replace("JR347118", "JR347119")),
                      dict(title="Different"), dict(company="Unknown"), dict(url=sf["url"])]:
        items = [(ms | different, {"MuleSoft"}), (sf, {"Salesforce"})]
        assert len(ej._combine_shared(items, Counter())) == 2
