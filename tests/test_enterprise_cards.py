"""Synthetic public indexes and detail captures. No external requests."""
import asyncio
import gzip
from datetime import datetime, timezone
import json
from unittest.mock import AsyncMock

import pytest

from jobfinder import watch
from jobfinder.discover import enterprise_cards as ec

WIPRO = "https://careers.wipro.com/job/Bengaluru-Developer-IND/227797-en_US/"
FUJITSU = "https://www.jobs.global.fujitsu.com/job/Pune-Developer-MH/15554-en_US/"
CODEWAVE = "https://codewave.com/careers"
GODREJ = "https://careers.godrejindustries.com/in/en/job/GGXGGZINP101018ENIN/Data-Engineer"
DETAIL = "We need an engineer to build, test and maintain reliable applications for our growing software team. " * 2


def label(name, value):
    return (f'<span class="joblayouttoken-label">{name}:</span>'
            f'<span class="rtltextaligneligible">{value}</span>')


def opening(fujitsu=False):
    url = FUJITSU if fujitsu else WIPRO
    company = "FUJITSU LIMITED" if fujitsu else "Wipro Limited"
    apply = ('<a class="unify-apply-now" href="/talentcommunity/apply/15554/?locale=en_US">Apply now</a>'
             if fujitsu else "")
    identity = (label("Job Location", "Pune") + label("Req Id", "15554") if fujitsu else
                label("City", "Bengaluru") + label("State/Province", "Karnataka") +
                '<button id="unifyApplyNowTopButton">Apply now</button>'
                '<a id="applyOption--manual">Apply Now</a><script>var x={jobID : 227797,};</script>')
    return f"""<title>Developer Job Details | {company}</title><link rel="canonical" href="{url}">
    {apply}<div class="jobDisplayShell" itemtype="http://schema.org/JobPosting">
    <span itemprop="title">Developer</span>{identity}{label('Posting Start Date', '11/24/25')}
    <span itemprop="description">{DETAIL}</span></div>"""


@pytest.mark.parametrize("slug,url,city,ident", [
    ("wipro", WIPRO, "Bengaluru, Karnataka", "227797"),
    ("fujitsu", FUJITSU, "Pune", "15554"),
])
def test_approved_successfactors_details(slug, url, city, ident):
    owner = ec.TARGETS[slug][0]
    html = opening(slug == "fujitsu")
    row, = ec.extract(html, url, owner, slug)
    assert (row.title, row.location, row.posted_at) == ("Developer", city, "2025-11-24")
    assert row.source == f"static:{slug}" and row.board_posting_id == ident
    assert row.source_expires_at is None
    assert not ec.extract(html, url, "Another", slug)
    assert not ec.extract(html, url + "?locale=other", owner, slug)
    assert not ec.extract(html, url.replace(ident, "123456"), owner, slug)


@pytest.mark.parametrize("old,new", [
    ("Developer Job Details", "Another Job Details"), ("Wipro Limited", "Another"),
    ("jobID : 227797", "jobID : 226688"), ("applyOption--manual", "other"),
    ("<button", "<button disabled"), ("<div class", "<div hidden class"),
    ("11/24/25", "12/31/65"), ("11/24/25", "not a date"), (DETAIL, "Short"),
    (DETAIL, DETAIL + "This position has been filled."), ("</div>", label("Closing Date", "11/25/25") + "</div>"),
])
def test_mismatched_or_inactive_details(old, new):
    assert not ec.extract(opening().replace(old, new), WIPRO, "Wipro", "wipro")


@pytest.mark.parametrize("label_name", ["Posting End Date", "Closing Date"])
def test_sap_closing_day_is_inclusive_and_saved_for_dashboard(monkeypatch, label_name):
    class Clock(datetime):
        current = datetime(2026, 12, 31, 23, 59, 59, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz):
            return cls.current.astimezone(tz)

    monkeypatch.setattr(ec, "datetime", Clock)
    html = opening().replace("</div>", label(label_name, "12/31/26") + "</div>")
    job, = ec.extract(html, WIPRO, "Wipro", "wipro")
    Clock.current = datetime(2027, 1, 1, tzinfo=timezone.utc)
    assert job.source_expires_at == int(Clock.current.timestamp())
    assert not ec.extract(html, WIPRO, "Wipro", "wipro")


def test_sap_earliest_supplied_deadline_wins_and_malformed_dates_fail_closed():
    dates = label("Posting End Date", "12/31/2099") + label("Closing Date", "02/29/2096")
    html = opening(True).replace("</div>", dates + "</div>")
    job, = ec.extract(html, FUJITSU, "Fujitsu", "fujitsu")
    assert job.source_expires_at == int(datetime(2096, 3, 1, tzinfo=timezone.utc).timestamp())
    assert not ec.extract(html.replace("02/29/2096", "bad"), FUJITSU, "Fujitsu", "fujitsu")


def test_fujitsu_requires_requisition_matched_application():
    for old in ("apply/15554/", ">15554<", "unify-apply-now"):
        assert not ec.extract(opening(True).replace(old, "other"), FUJITSU, "Fujitsu", "fujitsu")


def codewave():
    record = dict(id=35527, title="AI builder", city="Bangalore", country="India",
                  apply="https://codewave.com/apply?job_id=35527", blocks=[{"text": DETAIL}])
    return f"""<title>Careers at Codewave</title><link rel="canonical" href="{CODEWAVE}">
        <details class="job-row" data-job-id="35527">AI builder
        <a href="/apply" data-apply-job="35527" data-apply-title="AI builder"
        data-apply-location="Bangalore, India">Apply for this role</a></details>
        <script type="application/json" id="careers-data">{json.dumps({"jobs": [record]})}</script>"""


def test_codewave_requires_visible_job_and_exact_form():
    html = codewave()
    args = (CODEWAVE, "Codewave Technologies", "codewave")
    job, = ec.extract(html, *args)
    assert job.url == "https://codewave.com/apply?job_id=35527" and job.title == "AI builder"
    assert not job.posted_at
    for bad in ('<div hidden>' + html, html.replace('data-apply-job="35527"', 'data-apply-job="45527"'),
                html.replace('job_id=35527', 'job_id=45527'), html.replace('<a href', '<a disabled href'),
                html.replace("AI builder", "Job expired"), html.replace("Bangalore, India", "Pune, India")):
        assert not ec.extract(bad, *args)


def godrej(**extra):
    record = dict(companyCode="GCPL", company_name="GODREJ CONSUMER PRODUCTS LIMITED",
                  jobSeqNo="GGXGGZINP101018ENIN", siteType="external", jobVisibility=["external"],
                  postedDate="2025-12-02T05:00:00.000+0000", country="India", location="Mumbai, India",
                  title="Data Engineer", description=DETAIL)
    payload = {"jobDetail": {"status": 200, "hits": 1, "data": {"job": record | extra}}}
    return f"<script>const data={json.dumps(payload)}</script>"


def test_godrej_group_requires_exact_gcpl_and_current_role():
    assert ec._godrej(godrej(), GODREJ).title == "Data Engineer"
    for change in (dict(companyCode="GIL"), dict(company_name="Other"), dict(effectiveStatus=False),
                   dict(jobVisibility=["internal"]), dict(expiryDate="2026-03-01T00:00:00+0000"),
                   dict(jobSeqNo="GGXGGZINP101019ENIN")):
        assert not ec._godrej(godrej(**change), GODREJ)


def rss(place="Mumbai, MH, IN", expire="2099-01-01", ident="14002350"):
    return f"""<rss xmlns:g="http://base.google.com/ns/1.0"><channel><title>Careers at Colgate</title>
       <item><title>Developer ({place})</title><description>{DETAIL}</description>
       <g:location>{place}</g:location><g:employer>Colgate-Palmolive</g:employer>
       <g:expiration_date>{expire}</g:expiration_date>
       <link>https://jobs.colgate.com/job/Developer/{ident}/</link>
       <guid>{ident}</guid><g:id>{ident}</g:id></item></channel></rss>"""


@pytest.mark.parametrize("place,location", [("Mumbai, MH, IN", "Mumbai, MH, India"), ("Paris, FR", "Paris, FR")])
def test_colgate_preserves_global_locations_and_deadlines(place, location):
    job, = ec._colgate(rss(place))
    assert job.location == location and job.source_expires_at and not job.posted_at
    assert job.source_expires_at == int(datetime(2099, 1, 2, tzinfo=timezone.utc).timestamp())
    assert job.title == "Developer" and job.board_posting_id == "14002350"


@pytest.mark.parametrize("bad", [
    rss(expire="2020-01-01"), rss().replace("jobs.colgate.com", "other.com"),
    rss().replace("<guid>1", "<guid>9"), rss().replace("Colgate-Palmolive", "Another"),
    rss().replace("Developer (", "Job expired ("), "<!DOCTYPE rss>" + rss(),
    "<!ENTITY item 'unsafe'>" + rss(), "<broken",
])
def test_colgate_invalid_or_expired_rows_not_imported(bad):
    with pytest.raises(watch.WatchError):
        ec._colgate(bad)


def index(*urls):
    rows = "".join(f"<url><loc>{u}</loc></url>" for u in urls)
    return f'<urlset xmlns="http://www.google.com/schemas/sitemap/0.9">{rows}</urlset>'


def test_only_the_matching_host_and_public_indian_job_paths_are_read():
    link = WIPRO.replace("227797-en_US", "13800555")
    urls = (link, link, link.replace("careers.wipro.com", "other.example"), link + "?redirect=1",
            link.replace("Developer", "Foo%2Fbar"), link.replace("Bengaluru", "Paris"))
    assert ec._sitemap(index(*urls), "wipro") == [link]
    with pytest.raises(watch.WatchError):
        ec._sitemap(index(link), "fujitsu")


def test_exact_board_check_precedes_dns(monkeypatch):
    monkeypatch.setattr(ec.crawl_pages, "_resolve", lambda h: pytest.fail("network"))
    for args in ((WIPRO, "Wipro", "wipro"), (ec.TARGETS["wipro"][1], "Fujitsu", "wipro")):
        with pytest.raises(watch.WatchError):
            ec.jobs(*args)


@pytest.mark.parametrize("policy", ["User-agent: *\nDisallow: /sitemap.xml", "User-agent: *\nCrawl-delay: 100"])
def test_robots_applies_to_sitemap(monkeypatch, policy):
    monkeypatch.setattr(ec.config, "hosted", lambda: False)
    monkeypatch.setattr(ec.crawl_pages, "_resolve", lambda host: "192.0.2.20")
    monkeypatch.setattr(ec.crawl_pages, "_get", AsyncMock(return_value=policy))
    fake = AsyncMock()
    monkeypatch.setattr(ec, "_read_xml", fake)
    with pytest.raises(watch.WatchError):
        ec.jobs(ec.TARGETS["wipro"][1], "Wipro", "wipro")
    fake.assert_not_awaited()


def test_streamed_carousel_supplies_only_reviewed_candidates():
    page = ec._View()
    page.feed(f'<div hidden><a href="{GODREJ}?utm_source=job">Apply</a></div>'
              f'<a href="{GODREJ}.other">wrong</a><script>var u="{GODREJ}"</script>')
    assert page.candidates == [GODREJ]
    assert not page.records


def test_compressed_index_limits(monkeypatch):
    def read(value, encoding="gzip"):
        response = ec.httpx.Response(200, stream=ec.httpx.ByteStream(value),
                                     headers={"Content-Encoding": encoding})
        return asyncio.run(ec._xml_body(response))

    monkeypatch.setattr(ec, "_MAX_INDEX", 100)
    valid = gzip.compress(b"x" * 100)
    assert read(valid) == "x" * 100
    for invalid in (valid[:-2], valid + valid, b"invalid", gzip.compress(b"x" * 101)):
        with pytest.raises(watch.WatchError):
            read(invalid)
    with pytest.raises(watch.WatchError):
        read(b"x" * 101, "identity")
    with pytest.raises(watch.WatchError):
        read(valid, "unsupported")


def test_pinned_sitemap_transport(monkeypatch):
    client = ec.httpx.AsyncClient

    async def handler(request):
        assert request.url.host == "192.0.2.20"
        assert request.headers["Host"] == request.extensions["sni_hostname"] == "careers.wipro.com"
        assert "Cookie" not in request.headers
        return ec.httpx.Response(200, stream=ec.httpx.ByteStream(b"<urlset/>"),
                                 headers={"Content-Type": "application/xml"})

    def factory(**kwargs):
        assert not kwargs["trust_env"] and not kwargs["follow_redirects"]
        return client(transport=ec.httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(ec.httpx, "AsyncClient", factory)
    assert asyncio.run(ec._read_xml(ec.TARGETS["wipro"][1], "192.0.2.20")) == "<urlset/>"


@pytest.mark.parametrize("change", ["host", "path", "query", "rate"])
def test_only_follow_one_matching_localized_route_and_preserve_partial(monkeypatch, change):
    web = ec.TARGETS["wipro"][1]
    first = WIPRO.replace("227797-en_US", "13800555")
    second = first.replace("13800555", "13800554")
    invalid = {"host": WIPRO.replace("wipro.com", "other.com"),
               "path": WIPRO.replace("Bengaluru", "Pune"), "query": WIPRO + "?id=2"}
    seen = []

    async def read(url, xml=False):
        seen.append(url)
        if url == web:
            assert xml
            return index(first, second)
        if url == first:
            raise ec.crawl_pages.PageRedirect(302, WIPRO)
        if url == WIPRO:
            return opening()
        if url == second:
            if change == "rate":
                raise watch.Limited("135")
            raise ec.crawl_pages.PageRedirect(302, invalid[change])
        pytest.fail("unexpected fetch")

    monkeypatch.setattr(ec.config, "hosted", lambda: False)
    monkeypatch.setattr(ec, "_reader", AsyncMock(return_value=read))
    with pytest.raises(ec.extra_boards.DetailLimit) as exc:
        ec.jobs(web, "Wipro", "wipro")
    assert [r.url for r in exc.value.postings] == [WIPRO]
    assert seen == [web, first, WIPRO, second]
    if change == "rate":
        assert isinstance(exc.value.__cause__, watch.Limited)
        assert exc.value.__cause__.retry_after == "135"


def test_conflicting_rss_rows_are_not_silently_overwritten():
    original = rss()
    row = original[original.index("<item>"):original.index("</item>") + 7]
    assert len(ec._colgate(original.replace("<item>", row + "<item>"))) == 1
    other = row.replace("Developer (", "Analyst (")
    with pytest.raises(watch.WatchError):
        ec._colgate(original.replace("<item>", other + "<item>"))


@pytest.mark.parametrize("role", ["Sao-Paulo-Hill's-SP", "Tokyo-%EF%BC%88Developer%EF%BC%89"])
def test_employer_path_preserves_punctuation_without_allowing_separators(role):
    xml = rss().replace("/job/Developer/", f"/job/{role}/")
    job, = ec._colgate(xml)
    assert f"/job/{role}/" in job.url
    with pytest.raises(watch.WatchError):
        ec._colgate(xml.replace(role, role + "%2Fother"))


def test_wipro_inline_apply_form_stays_inside_job_scope():
    wrapped = opening().replace("<button", "<form>Apply<button").replace("</button>", "</button></form>")
    assert ec.extract(wrapped, WIPRO, "Wipro", "wipro")


QA_URL = "https://qapitol.ai/careers/sde-ii-jd114"


def qa_page(**changes):
    data = {"@type": "JobPosting", "@context": "https://schema.org", "title": "SDE II",
            "hiringOrganization": {"name": "Qapitol", "sameAs": "https://qapitol.ai"},
            "identifier": {"name": "Qapitol", "value": "sde-ii-jd114"}, "url": QA_URL,
            "description": DETAIL * 2, "directApply": True, "datePosted": "2026-01-12",
            "jobLocation": {"@type": "Place", "address": {"addressLocality": "Bengaluru",
                                                          "addressCountry": "IN"}}}
    return f"""<script type="application/ld+json">{json.dumps(data | changes)}</script>
    <h1>SDE II</h1><form><input type="file"><button type="submit">Submit application</button></form>"""


def test_qapitol_visible_index_links_only():
    anchor = '<a href="/careers/sde-ii-jd114"><div>SDE II</div><div>Bengaluru</div></a>'
    assert ec._qa_links(anchor + anchor) == {QA_URL: "SDE II"}
    for html in (f"<div hidden>{anchor}</div>", anchor.replace("/careers/", "https://other.test/careers/"),
                 anchor.replace("SDE II", "Position expired"), anchor.replace("jd114", "jd114?x=y")):
        assert not ec._qa_links(html)


def test_qapitol_public_form_matches_detail_record():
    row = ec._qa_detail(qa_page(), QA_URL, "SDE II")
    custom = qa_page().replace('<input type="file">', '<input hidden type="file">')
    custom += '<form><button type="submit">Subscribe</button></form>'
    assert ec._qa_detail(custom, QA_URL, "SDE II") == row
    assert row.source == "static:qapitol-qa" and row.company == "Qapitol QA"
    assert row.url == QA_URL and "Bengaluru" in row.location and row.posted_at == "2026-01-12"
    for html in (qa_page().replace("<button", "<button disabled"),
                 qa_page().replace("<form", "<form hidden"), qa_page().replace("<h1>SDE II", "<h1>Other"),
                 qa_page(hiringOrganization={"name": "Qapitol", "sameAs": "https://other.test"}),
                 qa_page(url=QA_URL + "?x=1"), qa_page(directApply=False),
                 qa_page(validThrough="2026-01-16"), qa_page(datePosted="2099-01-01"),
                 qa_page(identifier={"name": "Qapitol", "value": "sde-ii-jd117"})):
        assert ec._qa_detail(html, QA_URL, "SDE II") is None
