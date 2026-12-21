"""Offline fixtures for reviewed career-site formats."""
import json

import pytest

from jobfinder.discover import alternate_cards as source

NESS = ("https://jobs.jobvite.com/ness/jobs/", "Ness Digital Engineering", "ness-digital")
GATEWAY = ("https://www.thegatewaycorp.com/careers", "Gateway Group", "gateway-group")
AEGIS = ("https://www.aegissofttech.com/careers/snowflake-jobs", "Aegis Soft Tech", "aegis-snowflake")
HOME = ("https://sentinel.homelane.com/jobs", "Homelane", "homelane")
HOME_TITLE = "<title>Open Positions at HomeLane | Design &amp; Sales Careers</title>"
HOME_CARD = """<a class="block group" href="/jobs/HL_40"><article>
<h3>Design <strong>Consultant</strong></h3><span><svg class="lucide lucide-map-pin" aria-hidden="true">
<path d="M20 10"></path></svg>Ahmedabad<!-- -->, <!-- -->Gujarat</span>
<span>1–5 years exp</span></article></a>"""


def test_homelane_place_and_title_belong_to_the_individual_listing():
    first, second = source.extract(HOME_TITLE + HOME_CARD * 2 + HOME_CARD.replace("HL_40", "HL_41"), *HOME)
    assert (first.title, first.location) == ("Design Consultant", "Ahmedabad, Gujarat")
    assert first.url == HOME[0] + "/HL_40" and first.board_posting_id == "HL_40"
    assert second.board_posting_id == "HL_41" and not first.posted_at
    assert not source.extract(HOME_CARD, *HOME)
    assert not source.extract(HOME_TITLE + HOME_CARD, HOME[0], "Other", HOME[2])
    assert not source.extract(HOME_TITLE + HOME_CARD, HOME[0] + "?x", *HOME[1:])


@pytest.mark.parametrize("body", [
    HOME_CARD.replace("/jobs/", "//other.test/jobs/"), HOME_CARD.replace("HL_40", "HL_40?x"),
    HOME_CARD.replace("map-pin", "clock"), HOME_CARD.replace("1–5 years exp", "Job closed"),
    "<template>" + HOME_CARD + "</template>", "<div hidden>" + HOME_CARD + "</div>",
    HOME_CARD + HOME_CARD.replace("Ahmedabad", "Mumbai"), HOME_CARD.replace("<h3>", "<h3 hidden>"),
])
def test_homelane_rejects_invalid_and_conflicting_cards(body):
    assert not source.extract(HOME_TITLE + body, *HOME)


def test_ntt_services_uses_only_the_reviewed_successfactors_employer():
    from jobfinder.discover import static_jobs
    url = "https://careers-inc.nttdata.com/search/?q=&locationsearch=India"
    body = """<tr class="data-row"><td class="colTitle">
    <a class="jobTitle-link" href="/job/PAN-India-Oracle-Developer-KA/1446667400/">Oracle Developer</a>
    </td><td><span class="jobLocation">Bengaluru, KA, IN</span></td>
    <td><span class="jobDate">Dec 1, 2026</span></td></tr>"""
    job, = static_jobs.extract(body, url, "NTT DATA Services", "ntt-data-services")
    assert job.source == "static:ntt-data-services" and job.location == "Bengaluru, KA, India"
    assert job.posted_at == "2026-12-01" and job.url.endswith("/1446667400/")
    assert not static_jobs.extract(body, url, "NTT DATA", "ntt-data-services")


def card(code="1234", title="AI/ML", city="Ahmedabad"):
    return f"""<a class="rolecard" href="/jobs/{code}" data-loc="{city}">
        <div class="t">{title}</div><div class="m">Engineering</div>
        <div class="go">View role</div></a>"""


def test_gateway_deduplicates_urls_and_keeps_repeated_titles():
    page = card() + card() + card(code="1235", city="Pune") + card(code="1234?track=yes")
    first, second = source.extract(page, *GATEWAY)
    assert first.title == "AI/ML" and first.location == "Ahmedabad"
    assert first.url == "https://www.thegatewaycorp.com/jobs/1234"
    assert second.location == "Pune" and first.fingerprint != second.fingerprint
    assert not source.extract(card().replace("rolecard", "nav"), *GATEWAY)
    assert not source.extract(card().replace("/jobs/", "//other.example/jobs/"), *GATEWAY)


HEADING = "<title>Ness Digital Engineering Careers</title>"


def table_row(code="oD123abc", location="Hybrid Remote<span>,</span> Pune, India"):
    return f"""<tr><td class="jv-job-list-name">
        <a href="/ness/job/{code}">Architect &amp; Engineer</a></td>
        <td class="jv-job-list-location">{location}</td></tr>"""


def test_jobvite_joins_only_matching_row_and_tenant():
    page = HEADING + table_row() + table_row("oD123def", "2 Locations")
    first, second = source.extract(page, *NESS)
    assert first.title == "Architect & Engineer" and first.location == "Hybrid Remote, Pune, India"
    assert first.board_posting_id == "oD123abc"
    assert first.url == "https://jobs.jobvite.com/ness/job/oD123abc"
    assert first.company == "Ness Digital Engineering"
    assert second.location == ""
    assert not source.extract(page.replace("/ness/", "/another/"), *NESS)
    assert not source.extract(page.replace("Ness Digital Engineering", "Another"), *NESS)
    assert not source.extract(page, NESS[0].replace("/ness/", "/other/"), *NESS[1:])
    assert not source.extract(page, NESS[0], "Other", NESS[2])


def test_nutanix_requires_its_own_jobvite_rows_and_employer_heading():
    args = ("https://jobs.jobvite.com/nutanix", "Nutanix", "nutanix")
    row = table_row("op8YAfwP", "Bangalore, India").replace("/ness/", "/nutanix/")
    heading = "<title>Nutanix Careers</title>"
    job, = source.extract(heading + row + row + table_row(), *args)
    assert job.url == "https://jobs.jobvite.com/nutanix/job/op8YAfwP"
    assert job.source == "static:nutanix" and job.company == "Nutanix"
    assert job.location == "Bangalore, India" and job.board_posting_id == "op8YAfwP"
    assert not source.extract(HEADING + row, *args)
    assert not source.extract(heading + row, args[0] + "/jobs", *args[1:])
    assert not source.extract(heading + row, args[0], "Another employer", args[2])
    assert not source.extract(heading + row, args[0], args[1], "another-tenant")
    assert not source.extract(heading + row.replace("<tr>", "<tr hidden>"), *args)


def opening(**changes):
    fields = {
        "@type": "JobPosting", "title": "Snowflake Developers Jobs",
        "hiringOrganization": {"name": "Aegis Softtech", "sameAs": AEGIS[0]},
        "employmentType": "FULL_TIME", "datePosted": "2024-03-01", "validThrough": "2099-01-01",
        "jobLocation": {"address": {"addressCountry": "India", "addressLocality": "Gujarat"}},
        "baseSalary": {"value": {"minValue": "placeholder", "maxValue": "placeholder"}},
        **changes,
    }
    script = json.dumps(fields).replace('"placeholder"', "00.00")
    return (f'<script type="application/ld+json">{script}</script>'
            '<p><strong>Job Title:</strong> Snowflake Developers</p>'
            '<p><strong>Location:</strong> Gujarat/Remote</p>'
            '<h2>Roles and Responsibilities</h2><p>Build with SQL.</p><button>Apply for job</button>')


def test_individual_aegis_role_requires_a_current_dated_vacancy_and_visible_application():
    job, = source.extract(opening(), *AEGIS)
    assert job.title == "Snowflake Developers"
    assert job.posted_at == "2024-03-01" and job.source_expires_at
    assert job.description == "Build with SQL." and job.location == "Gujarat, India"
    assert job.annual_base_min is None and job.employment_type == "FULL_TIME"
    assert not source.extract(opening().replace("Apply for job", "Closed"), *AEGIS)
    assert not source.extract(opening(), AEGIS[0], AEGIS[1], "aegis-seo")
    assert not source.extract(opening(), AEGIS[0] + "?src=X", *AEGIS[1:])


@pytest.mark.parametrize("changes", [
    {"validThrough": "2024-06-01"}, {"validThrough": "unknown"}, {"datePosted": "2099-02-04"},
    {"hiringOrganization": {"name": "Other", "sameAs": AEGIS[0]}},
    {"hiringOrganization": {"name": "Aegis Softtech", "sameAs": "https://example.org/job"}},
    {"jobLocation": {}}, {"title": "Other Jobs"}, {"employmentType": "CONTRACTOR"},
])
def test_reject_stale_mismatched_or_unsupported_aegis_records(changes):
    assert source.extract(opening(**changes), *AEGIS) == []


def fibe_page(key="software-engineer", title="Software Engineer"):
    url = f"https://www.fibe.in/careers/{key}/"
    html = f"""<title>Fibe (formerly EarlySalary) Careers</title>
        <link rel="canonical" href="{url}"/><h1>{title}</h1>
        <p>Job location : Pune</p>
        <h2>Job Description :</h2><p>Experience: 2 years Location: Pune
        Build reliable applications and improve API performance.</p>
        <h4>Apply for this Job</h4><h4>Upload Resume</h4>
        <input id="dropzone-file" type="file" accept="application/pdf"/>
        <button disabled="">Submit &amp; apply</button>
        <p>Other related jobs No Jobs found</p><p>Apply Now for a loan in Pune.</p>"""
    return html, url, "Fibe", "fibe-" + key


@pytest.mark.parametrize("key,title", [
    ("software-engineer", "Software Engineer"),
    ("qa-lead-automation-and-manual-testing", "QA Lead (Automation and Manual Testing)"),
])
def test_fibe_pune_role_is_independent_from_footer_and_related_jobs(key, title):
    args = fibe_page(key, title)
    job, = source.extract(*args)
    assert job.title == title and job.company == "Fibe" and job.location == "Pune"
    assert job.source == "static:fibe-" + key and job.board_posting_id == key
    assert "Build reliable applications" in job.description and "loan" not in job.description
    assert not job.posted_at
    assert not source.extract(*args[:2], "EarlySalary", args[-1])
    assert not source.extract(*args[:3], "fibe-not-a-job")


@pytest.mark.parametrize("before,after", [
    ("Fibe (formerly EarlySalary)", "Another company"),
    ("Software Engineer", "QA Lead"),
    ("Job location : Pune", "Job location : Bengaluru"),
    ("Location: Pune", "Location: Mumbai"),
    ("Upload Resume", "Job closed"),
    ('type="file"', 'type="tel"'),
    ("Submit &amp; apply", "Learn more"),
    ("Apply for this Job", "Join our newsletter"),
    ("Build reliable", "This position has been filled. Build reliable"),
    ("Build reliable", "Applications are closed. Build reliable"),
    ("Build reliable", "This job is no longer available. Build reliable"),
    ("www.fibe.in", "other.example"),
])
def test_fibe_rejects_wrong_brand_closed_jobs_and_generic_loan_forms(before, after):
    page, *args = fibe_page()
    assert source.extract(page.replace(before, after), *args) == []


def test_jobvite_tenants_cannot_share_titles_ids_or_landing_pages():
    zones = ("https://jobs.jobvite.com/zones/jobs", "Zones", "zones")
    html = (HEADING.replace("Ness Digital Engineering", "Zones LLC.")
            + table_row().replace("/ness/", "/zones/").replace(
                "</tr>", '<td class="jv-job-list-req">24692</td></tr>'))
    job, = source.extract(html, *zones)
    assert job.company == "Zones" and job.requisition_id == job.req_id == "24692"
    assert job.url == "https://jobs.jobvite.com/zones/job/oD123abc"
    assert not source.extract(html, *NESS)
    assert not source.extract(html, zones[0], NESS[1], zones[2])
    assert not source.extract(html, zones[0], zones[1], NESS[2])
    assert not source.extract(html, NESS[0], zones[1], zones[2])
    assert not source.extract(html.replace("/zones/", "/ness/"), *zones)
    assert not source.extract(html.replace("Zones LLC.", "Ness Digital Engineering"), *zones)


@pytest.mark.parametrize("page,source_args", [
    (card(), GATEWAY), (opening(), AEGIS), (HEADING + table_row(), NESS),
    (fibe_page()[0], fibe_page()[1:]),
])
def test_every_board_requires_reviewed_company_slug_and_full_url(page, source_args):
    url, company, slug = source_args
    assert not source.extract(page, url, "Other", slug)
    assert not source.extract(page, url, company, slug + "-other")
    assert not source.extract(page, url + "?company=other", company, slug)


@pytest.mark.parametrize("tag,attrs", [
    ("div", "hidden"), ("div", "disabled"), ("fieldset", "disabled"),
    ("template", ""), ("noscript", ""), ("section", "inert"),
    ("section", 'class="card is-hidden"'), ("section", 'class="disabled"'),
    ("section", 'aria-hidden="true"'), ("section", 'aria-disabled="true"'),
    ("section", 'style="color: red; display: none !important"'),
    ("section", 'style="visibility:hidden"'),
])
def test_inactive_ancestor_skipped_and_next_card_still_visible(tag, attrs):
    def hidden(page):
        return f"<{tag} {attrs}><div><img>{page}</div></{tag}>"
    result, = source.extract(hidden(card()) + card(code="9876"), *GATEWAY)
    assert result.board_posting_id == "9876"
    visible, = source.extract(HEADING + hidden(table_row()) + table_row("oQ567abc"), *NESS)
    assert visible.board_posting_id == "oQ567abc"


def test_inactive_link_or_row_and_status_outside_title_rejected():
    assert not source.extract(card().replace("<a ", "<a disabled "), *GATEWAY)
    assert not source.extract(card(title="Software Engineer (Closed)"), *GATEWAY)
    assert not source.extract(card().replace("View role", "Position has been filled"), *GATEWAY)
    assert not source.extract(HEADING + table_row().replace("<tr>", "<tr hidden>"), *NESS)
    assert not source.extract(HEADING + table_row().replace("<a ", '<a aria-disabled="true" '), *NESS)
    assert not source.extract(HEADING + table_row().replace("</tr>", "<td>Job expired</td></tr>"), *NESS)


def test_conflicting_duplicate_ids_drop_all_copies_including_later_repeats():
    for conflict in [card(title="Other role"), card(city="Pune"), card(title="Role closed")]:
        assert not source.extract(card() + conflict + card(), *GATEWAY)
    assert not source.extract(HEADING + table_row() + table_row(location="Delhi") + table_row(), *NESS)
    assert len(source.extract(HEADING + table_row() * 2, *NESS)) == 1


TESTMU = ("https://www.testmuai.com/career/jobdetails/LT-0016/", "TestMu AI", "testmuai-lt-0016")


def _testmu_page(**changes):
    brand = "TestMu AI (Formerly LambdaTest)"
    schema = {
        "@type": "JobPosting", "title": "Security Engineer", "datePosted": "2026-01-04T14:05:00Z",
        "hiringOrganization": {"name": brand, "sameAs": "https://www.testmuai.com"},
        "identifier": {"name": brand, "value": "LT-0016"}, "employmentType": "Full time",
        "description": "<p>Verify and document product changes with the team in our Noida office.</p>",
        "jobLocation": [{"address": {"addressLocality": "Noida"}}],
        **changes,
    }
    return f"""<title>Security Engineer | Careers at {brand}</title>
        <link rel="canonical" href="https://www.testmuai.com/career/jobdetails/?id=LT-0016">
        <h1>Security Engineer</h1><dl><dt>Openings</dt><dd>1</dd></dl>
        <button data-nova-apply="LT-0016" data-nova-title="Security Engineer">Apply for this role</button>
        <script type="application/ld+json">{json.dumps(schema)}</script>"""


def test_testmu_job_number_visible_apply_and_full_employer_path_must_agree():
    page = _testmu_page()
    job, = source.extract(page, *TESTMU)
    assert job.source == "static:testmuai-lt-0016" and job.company == "TestMu AI"
    assert job.title == "Security Engineer" and job.location == "Noida" and job.posted_at == "2026-01-04"
    assert job.url == TESTMU[0] and job.req_id == job.board_posting_id == job.requisition_id == "LT-0016"
    assert "document product" in job.description and job.employment_type == "Full time"
    assert not source.extract(page, TESTMU[0], "LambdaTest", TESTMU[2])
    assert not source.extract(page, TESTMU[0], TESTMU[1], "testmuai-lt-0002")
    assert not source.extract(page, TESTMU[0] + "?id=LT-0002", *TESTMU[1:])
    assert not source.extract(page, TESTMU[0].replace("LT-0016/", "?id=LT-0016"), *TESTMU[1:])
    assert not source.extract(page + page, *TESTMU)


@pytest.mark.parametrize("before,after", [
    ("<button", "<button disabled"), ("<button", "<div hidden><button"),
    ("<button", "<button aria-disabled='true'"), ("<button", "<p>Role has been filled</p><button"),
    ("<dd>1", "<dd>0"), ("Apply for this role", "Apply for others"),
    ('data-nova-apply="LT-0016"', 'data-nova-apply="LT-0002"'),
    ('data-nova-title="Security Engineer"', 'data-nova-title="Sales Executive"'),
    ("?id=LT-0016", "?id=LT-0002"), ("<h1>Security", "<h1>Software"),
    ("| Careers at TestMu AI", "| Careers at Other Company"),
])
def test_testmu_inactive_mismatched_or_expired_page_is_excluded(before, after):
    assert not source.extract(_testmu_page().replace(before, after), *TESTMU)


@pytest.mark.parametrize("changes", [
    {"title": "Other"}, {"datePosted": "2099-12-12T00:00:00Z"}, {"datePosted": "2026-01-04"},
    {"datePosted": None}, {"identifier": {"value": "LT-0002"}}, {"hiringOrganization": {}},
    {"validThrough": "2026-01-04"}, {"jobLocation": []}, {"description": "<p>.</p>"},
])
def test_testmu_rejects_untrustworthy_structured_postings(changes):
    assert not source.extract(_testmu_page(**changes), *TESTMU)
    assert len(source.extract(card() * 2, *GATEWAY)) == 1
