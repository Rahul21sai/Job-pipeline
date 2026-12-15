"""Only synthetic HTML and a stub of the vetted single-page transport."""
import json

import pytest

from jobfinder import config, watch
from jobfinder.discover import static_jobs as source

PAGE = "https://careers.example.com/list"
ARGS = (PAGE, "Example", "example")


def script(payload):
    body = json.dumps(payload).replace("<", "\\u003c")
    return '<script type="application/ld+json">' + body + "</script>"


def job(**fields):
    return {"@type": "JobPosting", "title": "Platform Engineer",
            "url": "/jobs/platform-202", **fields}


def test_schema_graph_keeps_address_deadline_and_stable_identity():
    html = script({"@graph": [{"@type": "ItemList", "itemListElement": [{"item": job(
        hiringOrganization={"name": "Example Pvt. Ltd."},
        description="<p>Build tools.</p><script>never()</script>",
        jobLocation=[{"address": {"addressLocality": "Bengaluru", "addressCountry": {"name": "IN"}}}],
        datePosted="2026-06-01T21:00:00Z", validThrough="2027-01-01T00:00:00Z",
        identifier={"value": "REQ-42"}, employmentType="FULL_TIME",
    )}]}]})
    rows = source.extract(html + script([job(url="/jobs/platform-202?utm_source=share")]), *ARGS)
    assert len(rows) == 1
    role = rows[0]
    assert role.source == "static:example" and role.company == "Example"
    assert role.title == "Platform Engineer" and role.location == "Bengaluru, IN"
    assert role.description == "Build tools." and role.description_is_summary
    assert role.posted_at == "2026-06-01" and role.source_expires_at == 1798761600
    assert role.url == "https://careers.example.com/jobs/platform-202"
    assert role.requisition_id == "REQ-42" and role.employment_type == "FULL_TIME"
    renamed = source.extract(script(job(title="Edited title")), *ARGS)[0]
    assert role.board_posting_id and role.board_posting_id == renamed.board_posting_id


def test_microdata_and_explicit_title_links_only():
    html = """
    <article itemscope itemtype="https://schema.org/JobPosting">
      <h3 itemprop="title">Cloud Engineer</h3>
      <a itemprop="url" href="/jobs/173">Apply</a>
      <span itemprop="jobLocation">Mumbai</span>
    </article>
    <a class="job-title" data-job-location="Pune" href="/careers/dev-123">Data Engineer</a>
    <a href="/careers/jobs/staff-security-engineer-2ef235">Staff Security Engineer</a>
    <a href="/careers/jobs/staff-security-engineer-2ef235">Remote / Full-time</a>
    <a href="/careers/jobs/staff-security-engineer-2ef235">Learn more</a>
    <a href="/careers/jobs/other-roles-2ef123">Unrelated label</a>
    <a href="/jobs/123">Arbitrary text</a>
    <a class="job-title" href="/careers/prelaunch-123.mp4">Watch presentation</a>
    <a class="job-title" href="/careers/about">About the team</a>"""
    assert [(r.title, r.location) for r in source.extract(html, *ARGS)] == [
        ("Cloud Engineer", "Mumbai"), ("Data Engineer", "Pune"), ("Staff Security Engineer", "")
    ]


def test_job_tiles_bind_each_location_to_the_matching_id():
    html = """
    <li class="job-tile" data-url="/job/Engineering/10240/">
      <a class="jobTitle-link" href="/job/Engineering/10240/">Engineer</a>
      <div id="job-10240-desktop-section-city-value">Pune</div>
      <div id="job-10240-tablet-section-location-value">Pune, India</div>
      <div id="job-99999-mobile-section-location-value">London</div>
    </li>
    <li class="job-tile" data-url="/job/Finance/10241/">
      <a class="jobTitle-link" href="/job/Finance/10248/">Analyst</a>
    </li>
    <li class="job-tile" data-url="/job/Quality/10242/">
      <a class="jobTitle-link" href="/job/Quality/10242/">QA Engineer</a>
    </li>"""
    rows = source.extract(html, *ARGS)
    assert [(row.title, row.location) for row in rows] == [("Engineer", "Pune, India"), ("QA Engineer", "")]


def test_successfactors_table_and_escaped_job_urls():
    html = """
    <table><tr class="data-row">
      <td><a class="jobTitle-link" href="/job/Engineering%2C-Platform/1045346/">Platform engineer</a></td>
      <td><span class="jobLocation">Mumbai, IN</span></td>
    </tr></table>"""
    row, = source.extract(html, *ARGS)
    assert row.location == "Mumbai, IN" and row.title == "Platform engineer"
    assert row.url.endswith("/job/Engineering%2C-Platform/1045346/")


def test_verified_icims_and_freshteam_card_shapes():
    base = "https://careers-hyland.icims.com"
    html = f"""
    <li class="iCIMS_JobCardItem">
      <a href="{base}/jobs/12345/data-engineer/job?in_iframe=1">
        <span class="sr-only">Job Title</span><h3>Data Engineer</h3>
      </a>
      <dl><dt class="iCIMS_JobHeaderField"><span>Job Locations</span></dt>
          <dd class="iCIMS_JobHeaderData"><span>Remote - U.S.</span></dd></dl>
    </li>"""
    job1, = source.extract(html, base + "/jobs/search", "Hyland", "hyland")
    assert (job1.title, job1.location) == ("Data Engineer", "Remote - U.S.")
    card = """
    <a href="/jobs/Example_12/developer" data-portal-location="Bengaluru, India">
      <div class="job-title">Developer</div><div class="job-desc">Summary here</div>
    </a>"""
    job2, = source.extract(card, "https://zolve.freshteam.com/jobs", "Zolve", "zolve")
    assert (job2.title, job2.location) == ("Developer", "Bengaluru, India")


def test_distinct_job_links_and_hidden_metadata_on_reviewed_employer_cards():
    html = """
    <a href="/careers/jobs/data-engineer-2ef235">Data Engineer</a>
    <a href="/careers/jobs/data-engineer-2ef235" tabindex="-1">US Remote / Full-time</a>
    <a href="/careers/jobs/data-engineer-2ef235">Learn more</a>
    """
    row, = source.extract(html, "https://opensea.io/careers", "OpenSea", "opensea")
    assert (row.title, row.location, row.employment_type) == ("Data Engineer", "US Remote", "Full-time")
    cards = """
    <a href="/careers/cloud-engineer--technical--bengaluru-india">
       <p>Cloud Engineer</p><p>Bengaluru, India</p>
    </a>
    <a href="/careers/changing--schema--review"><p>A changed layout</p></a>
    """
    result, = source.extract(cards, "https://retool.com/careers", "Retool", "retool")
    assert (result.title, result.location) == ("Cloud Engineer", "Bengaluru, India")
    assert source.extract(cards, *ARGS) == []


@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "file:///local", "https://user:password@careers.example.com/jobs/3",
    "https://127.0.0.1/jobs/33", "https://careers.example.com.evil.org/jobs/33", "/jobs",
    "/jobs/14#apply", "/jobs/234?token=dummy", "/job/19?next=https://example.org/",
    "//other.example.com/jobs/3", PAGE, "https://job-boards.greenhouse.io/example/jobs/345",
    "https://apply.workable.com/example/j/ABCD/",
    "https://other.careers.hibob.com/jobs/665e8721-b408-4fb4-9606-7f1252dbbff8",
])
def test_no_generic_unsafe_or_duplicate_direct_board_links(url):
    assert source.extract(script(job(url=url)), *ARGS) == []


def test_employer_identity_and_link_scope():
    html = script([
        job(url="https://example.careers.hibob.com/jobs/665e8721-b408-4fb4-9606-7f1252dbbff8",
            jobLocationType="TELECOMMUTE",
            applicantLocationRequirements={"name": "India"}),
        job(url="/detail/88", hiringOrganization={"name": "Another firm"}),
        job(url="/detail/89", validThrough="not a date"),
        job(url="/detail/90", title="Apply now"),
    ])
    result, = source.extract(html, *ARGS)
    assert result.url.endswith("7f1252dbbff8") and result.location == "India; Remote"


def test_markup_and_result_limits(monkeypatch):
    monkeypatch.setattr(source.crawl_pages, "_MAX_HTML", 1000)
    monkeypatch.setattr(source.crawl_pages, "_MAX_ROWS", 1)
    with pytest.raises(source.ListingError):
        source.extract("x" * 1001, *ARGS)
    with pytest.raises(source.ListingError):
        source.extract(script([job(url="/jobs/1"), job(url="/jobs/2")]), *ARGS)


def test_poll_uses_robots_aware_transport_and_fails_closed(monkeypatch):
    calls = []
    monkeypatch.setattr(config, "hosted", lambda: False)
    monkeypatch.setattr(source, "find_spec", lambda _: object())
    monkeypatch.setattr(source.crawl_pages, "_resolve", lambda host: "test-address")

    async def fetch(page, address):
        calls.append((page.url, address))
        return script(job()) if len(calls) == 1 else "<html>Loading…</html>"

    monkeypatch.setattr(source.crawl_pages, "_fetch", fetch)
    assert len(source.jobs(*ARGS)) == 1
    with pytest.raises(source.ListingError, match="No verified listings"):
        source.jobs(*ARGS)
    assert calls == [(PAGE, "test-address")] * 2

    async def denied(*args):
        raise watch.WatchError("Robots disallow this page")

    monkeypatch.setattr(source.crawl_pages, "_fetch", denied)
    with pytest.raises(watch.WatchError, match="Robots disallow"):
        source.jobs(*ARGS)


def test_missing_dependency_and_hosted_fail_before_dns(monkeypatch):
    monkeypatch.setattr(source, "find_spec", lambda _: None)
    monkeypatch.setattr(config, "hosted", lambda: False)
    with pytest.raises(source.ListingError, match="Protego"):
        source.jobs(*ARGS)
    monkeypatch.setattr(config, "hosted", lambda: True)
    with pytest.raises(source.ListingError, match="local"):
        source.jobs(*ARGS)
