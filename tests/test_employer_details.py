"""Offline coverage for independently verified public JS-hosted job details."""
import json
from unittest.mock import AsyncMock

import pytest

from jobfinder import watch
from jobfinder.discover import extra_boards, extra_registry, employer_details as cards, static_jobs

GN = "gnani-ai"
BD = "bytedance"
DETAIL = "Build reliable models for customer workflows and development. " * 3


def detail_url(slug, i=0):
    return cards._PREFIX[slug] + cards._SEEDS[slug][i]


def gnani(i=0, **changes):
    row = dict(title="Support Engineer", code=cards._SEEDS[GN][i], location=["Bengaluru", "Mumbai"],
               websitePublishDate="2026-01-01", vacancies=3)
    row.update(changes)
    payload = json.dumps([1, json.dumps({"job": row}, separators=(",", ":"))])
    return f"""<title>Apply for Support Engineer | Careers at Gnani.ai</title>
    <span>Job Description</span><h4>Support Engineer</h4><p>Bengaluru / Mumbai</p>
    <div>Responsibilities</div>{DETAIL}<h4>Submit your application</h4>
    <form><input type="file" style="display:none">
    <button type="submit">Submit Application</button></form>
    <p>Applying For</p><p>Support Engineer</p><p>Bengaluru / Mumbai</p>
    <script>self.__next_f.push({payload})</script>"""


def bytedance(i=0):
    ident = cards._SEEDS[BD][i]
    return f"""<title>Software Engineer</title><p>Life at ByteDance</p>
    <h2>Software Engineer</h2>Location<!-- -->: Singapore Team : Backend
    Employment Type : Intern Job Code : A1002
    <a href="https://jobs.bytedance.com/en/resume/{ident}/apply">
    <button data-tracking="job-apply-button" tracking-value="{ident}">Apply to this job</button></a>
    Share this listing: Responsibilities {DETAIL} Qualifications Python"""


def parse(html, slug):
    return cards.extract(html, detail_url(slug), cards.TARGETS[slug][0], slug)


def test_individual_public_evidence():
    job, = parse(gnani(), GN)
    assert (job.title, job.location, job.posted_at, job.url) == (
        "Support Engineer", "Bengaluru; Mumbai", "2026-01-01", detail_url(GN))
    assert job.source == "static:gnani-ai" and "Submit" not in job.description
    second, = parse(bytedance(), BD)
    assert (second.title, second.location, second.requisition_id, second.employment_type) == (
        "Software Engineer", "Singapore", "A1002", "Intern")
    assert second.source == "static:bytedance" and second.url == detail_url(BD)


@pytest.mark.parametrize("slug,body", [(GN, gnani()), (BD, bytedance())])
def test_strict_employer_origin_and_application_state(slug, body):
    company = cards.TARGETS[slug][0]
    url = detail_url(slug)
    for invalid in (url + "#other", url + "?link=jobs", url.replace("https://", "http://"),
                    url.replace(".com/", ".com.rogue/").replace(".ai/", ".ai.rogue/"), detail_url(slug, 1)):
        assert not cards.extract(body, invalid, company, slug)
    assert not cards.extract(body, url, "Other", slug)
    assert not cards.extract(body, url, company, "wrong")
    for bad in ("<template>", "<div hidden>", '<div aria-hidden="true">', '<div style="display:none">'):
        assert not parse(bad + body, slug)
    assert not parse(body.replace("<button", "<button disabled"), slug)
    assert not parse(body + "<p>Applications closed</p>", slug)


@pytest.mark.parametrize("changes", [
    {"title": "Wrong"}, {"vacancies": 0}, {"vacancies": True}, {"location": ["Chennai"]},
    {"websitePublishDate": "2999-01-01"}, {"websitePublishDate": "2025-02-30"},
    {"isActive": False}, {"closed": True}, {"validThrough": "2025-10-01"},
])
def test_gnani_rejects_inactive_or_ambiguous_records(changes):
    assert not parse(gnani(**changes), GN)


def test_gnani_requires_exact_record_and_form():
    assert not parse(gnani().replace('type="file"', 'type="text"'), GN)
    assert not parse(gnani().replace('self.__next_f.push(', 'self.__next_f.push(x'), GN)
    assert not parse(gnani() + gnani(), GN)
    assert parse(gnani().replace(DETAIL, DETAIL + " closed-won deals "), GN)


def test_bytedance_requires_matching_button_and_mount():
    body = bytedance()
    assert not parse(body.replace("jobs.bytedance.com", "external.test"), BD)
    assert not parse(body.replace("A1002", "N/A"), BD)
    assert not parse(body.replace("tracking-value", "other"), BD)
    hidden = '<div hidden id="S:1">' + body + "</div>"
    assert not parse(hidden, BD)
    mounted = ('<template id="B:0"></template><template id="P:1"></template>' + hidden
               + '<script>$RS("S:1","P:1")</script><script>$RC("B:0","S:0")</script>')
    assert parse(mounted, BD)
    assert not parse(mounted.replace("<button", "<button aria-disabled='true'"), BD)


def test_registry_dispatch_uses_one_reader_and_honors_budget(monkeypatch):
    employer, url = cards.TARGETS[GN]
    links = [detail_url(GN, i) for i in range(len(cards._SEEDS[GN]))]
    source = {u: gnani(i) for i, u in enumerate(links)}
    source[url] = f'<a href="{links[0]}">Developer</a><a href="https://external.test/apply/123">fake</a>'
    read = AsyncMock(side_effect=lambda u: source[u])
    factory = AsyncMock(return_value=read)
    monkeypatch.setattr(cards.enterprise_cards, "_reader", factory)
    monkeypatch.setattr(cards.config, "hosted", lambda: False)
    monkeypatch.setattr(static_jobs, "find_spec", lambda _: True)
    monkeypatch.setattr(static_jobs, "_check_details", lambda jobs, _: jobs)
    rows = extra_registry.Board("static", GN, employer, url=url).fetch()
    assert {r.url for r in rows} == set(links)
    assert read.await_count == 1 + cards._BATCH
    factory.assert_awaited_once_with(url)
    with pytest.raises(watch.WatchError):
        cards.jobs(url + "?other", employer, GN)
    factory.assert_awaited_once_with(url)


def test_interrupt_preserves_prior_results_and_stops(monkeypatch):
    employer, url = cards.TARGETS[GN]
    limit = watch.Limited("120")
    read = AsyncMock(side_effect=["", gnani(), limit])
    monkeypatch.setattr(cards.enterprise_cards, "_reader", AsyncMock(return_value=read))
    monkeypatch.setattr(cards.config, "hosted", lambda: False)
    with pytest.raises(extra_boards.DetailLimit) as error:
        cards.jobs(url, employer, GN)
    assert error.value.__cause__ is limit and len(error.value.postings) == 1
    assert read.await_count == 3


def test_coinswitch_index_rejects_conflicts_or_unrelated_departments():
    row = dict(job_id=662, job_name="Security Engineer", apply_link="CoinSwitch/jobs/662")

    def index(items):
        text = json.dumps({"department": [["Engineering", items], ["Lemonn Operations", [row]]]})
        html = f"<title>Careers at CoinSwitch</title><script>window.jobsList = {text};</script>"
        return cards._coin_index(cards._Page(html, "coinswitch"))

    assert index([row]) == {"662": ("Security Engineer", "Engineering")}
    assert not index([row, dict(row, job_name="Different")])
    assert not index([dict(row, apply_link="External/jobs/662")])


def test_coinswitch_requires_current_same_employer_visibility_and_role():
    title = "Security Engineer"
    entry = dict(job_id=662, job_name=title, company_name="CoinSwitch", company_path="CoinSwitch",
                 ACTIVE_JOB_VISIBILITY=[1], JOB_VISIBILITY_CLOSED=6, job_visibility_id=1)
    schema = {"@type": "JobPosting", "title": title, "hiringOrganization": {"name": "CoinSwitch"},
              "identifier": {"name": "CoinSwitch", "value": "db_414f3ee558b6db0cf7f63784ecc6e01d__662"},
              "directApply": True, "description": "About CoinSwitch " + DETAIL, "datePosted": "2026-04-08",
              "jobLocation": {"address": {"addressCountry": "India", "addressLocality": "Bangalore"}}}
    url = cards._PREFIX["coinswitch"] + "662"

    def check(info, ld):
        html = (f'<title>Apply to {title} at CoinSwitch</title>'
                f'<script>var convertedToJSON = {json.dumps(info)};</script>'
                f'<script type="application/ld+json">{json.dumps(ld)}</script>')
        return cards.extract(html, url, "CoinSwitch", "coinswitch")

    job, = check(entry, schema)
    assert job.posted_at == "2026-04-08" and job.location == "Bangalore, India"
    assert not check(dict(entry, job_visibility_id=6), schema)
    assert not check(dict(entry, company_path="Other"), schema)
    assert not check(entry, dict(schema, validThrough="2024-02-20"))
    assert not check(entry, dict(schema, description="About PeepalCo " + DETAIL))
    assert not check(entry, dict(schema, title="Other title"))


def test_mckinsey_needs_active_technology_record_with_its_own_application(monkeypatch):
    slug = "mckinsey-tech"
    company, url = cards.TARGETS[slug]
    title = "Data Engineer II"
    record = dict(jobID="114115", title=title, friendlyURL=url.rsplit("/", 1)[1],
                  recordTypeName=["Job"], status="Active", interest="Tech & AI",
                  jobApplyURL="https://mckinsey.avature.net/en_US/careers/ApplicationMethods?folderId=114115",
                  hiringLocations=["Toronto (Canada)"], whatYouWillDo=DETAIL, yourBackground=DETAIL)

    def body(**changes):
        component = {"props": {"jobDetails": dict(record, **changes)}}
        data = json.dumps({"props": {"pageProps": {"componentProps": {"1": component}}}})
        return (f"<title>Jobs | Careers | McKinsey &amp; Company</title>{title} 114115 Toronto"
                f'<script id="__NEXT_DATA__">{data}</script>')

    role, = cards.extract(body(), url, company, slug)
    assert role.requisition_id == "114115" and role.location == "Toronto (Canada)"
    assert not role.posted_at
    for bad in [body(jobID="115286"), body(status="Closed"), body(jobApplyURL="https://example.org"),
                body(interest="Finance"), body(hiringLocations=[]), body(title="Another role")]:
        assert not cards.extract(bad, url, company, slug)
    assert not cards.extract(body(), cards._FIXED[slug][1], company, slug)
    read = AsyncMock(side_effect=[body(), watch.WatchError("Unexpected HTTP status 410.")])
    monkeypatch.setattr(cards.enterprise_cards, "_reader", AsyncMock(return_value=read))
    monkeypatch.setattr(cards.config, "hosted", lambda: False)
    with pytest.raises(extra_boards.DetailLimit) as limit:
        cards.jobs(url, company, slug)
    assert [job.url for job in limit.value.postings] == [url]


def test_mailchimp_needs_team_specific_description_and_matching_apply_button():
    slug = "intuit-mailchimp"
    company, url = cards.TARGETS[slug]
    ident = url.rsplit("/", 1)[1]
    apply = "https://intuit.avature.net/externalCareers/JobApplication?pipelineId=24259"
    data = {"@type": "JobPosting", "url": url, "identifier": {"value": "24259"},
            "title": "Engineer", "hiringOrganization": {"name": "Intuit"}, "datePosted": "2026-01-01",
            "description": "Intuit Mailchimp " + DETAIL,
            "jobLocation": [{"address": {"addressLocality": "New York", "addressRegion": "New York",
                                         "addressCountry": "United States"}}]}

    def body(**changes):
        return (f'<title>Engineer at Intuit</title>Engineer Location New York, New York Job ID 24259 '
                f'<a href="{apply}" data-apply-url="{apply}" data-job-id="{ident}" data-job-id="{ident}" '
                'data-job-title="Engineer" data-selector-name="job-apply-link" data-job-organization-id="27595">'
                'Apply Now</a> Job Overview Intuit Mailchimp work '
                f'<script type="application/ld+json">{json.dumps(dict(data, **changes))}</script>')

    role, = cards.extract(body(), url, company, slug)
    assert role.location == "New York, New York, United States" and role.requisition_id == "24259"
    for bad in [body(description="Intuit TurboTax " + DETAIL + " and Mailchimp"),
                body(validThrough="2020-02-01"), body(jobLocation=[]), body(url=url + "?redirect"),
                body().replace(ident, "999", 1), body().replace("<a ", '<a href="/other" '),
                body().replace("<a ", "<a hidden "), body().replace("24259", "77777", 1)]:
        assert not cards.extract(bad, url, company, slug)


def test_indiamart_requires_both_applications_to_match_the_current_role():
    slug = "indiamart"
    company, url = cards.TARGETS[slug]
    title = "Tele Sales and Servicing | B2B Sales"
    link = '<a href="https://imerp.intermesh.net/im-job-application/auth/jobid/MjIy">Apply Now</a>'
    html = (f"<title>{title} | IndiaMART InterMESH Ltd</title><h1>{title}</h1>{link}"
            f"Job Description : Key Responsibilities {DETAIL}{link} IndiaMART InterMESH Ltd.")
    job, = cards.extract(html, url, company, slug)
    assert job.title == title and job.requisition_id == "MjIy" and not job.location
    assert not cards.extract(html, cards._FIXED[slug][1], company, slug)
    assert not cards.extract(html.replace("MjIy", "MjIx", 1), url, company, slug)
    assert not cards.extract(html + " Position closed", url, company, slug)
