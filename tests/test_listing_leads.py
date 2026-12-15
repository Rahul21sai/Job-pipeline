"""Untrusted, synthetic page captures only. All discovery stays offline."""
import json

import pytest

from jobfinder.discover.listing_leads import extract

PAGE = "https://www.example.com/careers/"


def test_card_buttons_have_local_titles_and_locations():
    html = """
    <li><p>Java Application Developer</p><span>Experience: 0-1 year</span>
    <a href="/job/java-application-developer">View details</a>
    <a href="https://www.example.com/">Apply Now</a></li>
    <article><h3 class="job-title">QA Engineer</h3>
    <p class="job-location">Bengaluru</p><p>Platform</p>
    <a href="https://example.sensehq.com/careers/jobs/36512">Apply Now</a></article>
    <li><a href="/jobs/45678">See role</a></li>
    """
    assert extract(html, PAGE) == [
        dict(title="Java Application Developer", url="https://www.example.com/job/java-application-developer",
             location="", kind="link"),
        dict(title="QA Engineer", url="https://example.sensehq.com/careers/jobs/36512",
             location="Bengaluru", kind="link")]


def test_link_chunks_dedup_and_prefer_view_link():
    html = """
    <a href="/careers/positions/12991?tab=apply"><h3>Software Engineer I</h3>
        <p class="job-location">India</p><span>Engineering</span></a>
    <a href="/careers/positions/12991">Software Engineer I</a>
    <a href="/careers/positions/12991?utm_medium=site">Software Engineer I</a>
    <a href="https://jobs.lever.co/example/2d3f18f1-be3d-4d55-b45d-c90c901c5a86">
        <span>AI &amp; ML Developer</span><span>Remote</span></a>"""
    rows = extract(html, PAGE)
    assert [row["title"] for row in rows] == ["Software Engineer I", "AI & ML Developer"]
    assert rows[0]["url"] == "https://www.example.com/careers/positions/12991"
    assert rows[0]["location"] == "India"


def test_embedded_json_data_without_running_scripts():
    flight = {"jobs": [{"attributes": {
        "title": "SDE II", "external_link": "https://jobs.example.com/dept/job-details/16243/application",
        "location_name": "Bangalore", "is_listed": True}}]}
    html = """<script>window.jobs = [{"jobTitle":"Java Developer","applyUrl":"/jobs/113355",
        "location":{"name":"Hyderabad"}},{"jobTitle":"QA Engineer","id":999}]</script>"""
    html += "<script>self.__next_f.push(" + json.dumps([1, "0:" + json.dumps(flight)]) + ")</script>"
    html += """<script type="application/ld+json">{"@graph":[{"@type":"JobPosting","title":"QA Lead",
        "url":"/careers?gh_jid=115478","jobLocation":{"address":{"addressLocality":"Pune",
        "addressCountry":"IN"}}}]}</script>"""
    rows = extract(html, PAGE)
    assert [(r["title"], r["location"], r["kind"]) for r in rows] == [
        ("Java Developer", "Hyderabad", "embedded"), ("SDE II", "Bangalore", "embedded"),
        ("QA Lead", "Pune, IN", "structured")]


@pytest.mark.parametrize("url", [
    "javascript:alert('x')", "data:text/html,/jobs/12345", "file:///jobs/12345", "http://www.example.com/jobs/12345",
    "https://localhost/jobs/12345", "https://127.0.0.1/jobs/12345", "https://[::1]/jobs/12345",
    "https://user@example.com/jobs/12345", "https://example.com:5000/jobs/12345", "https://example.internal/jobs/12345",
    "https://unrelated.site/jobs/12345", "//evil.org/jobs/12345", "https://jobs.lever.co.bad.org/jobs/12345",
    "/jobs/12345?next=https%3A%2F%2Fexample.org", "/jobs/12345?token=private", r"/\evil.example/jobs/12345",
    "#apply", "/jobs", "/careers/openings", "/careers/software-engineering", "/jobs?keyword=engineer",
    "/careers/apply", "/blog/jobs/12345", "/job/12345.pdf",
    "/careers/top-roles/software-developers-and-software-engineers", "/careers/teams/qa-engineer",
    "/jobs/office-assistant-helper+zwqxj1466534506", "/go/View-All-Jobs/8506400/",
    "/article/careers/day-life-data-engineer", "/careers/management-trainee-program",
])
def test_reject_unsafe_urls_and_general_pages(url):
    assert extract(f'<a href="{url}">Software Engineer</a>', PAGE) == []


def test_shared_domains_and_encoded_redirects_do_not_prove_an_employer():
    assert not extract('<a href="https://other.co.uk/jobs/123">Java Developer</a>', "https://jobs.co.uk/")
    assert not extract('<a href="/jobs/123?from=https%253A%252F%252Fother.org">Java Developer</a>', PAGE)
    assert not extract('<a href="/jobs/123">Java Developer</a>', None)


def test_ignore_non_postings_missing_data_and_bad_pages():
    html = """
    <nav><a href="/jobs/12345">Software Engineer</a></nav>
    <a href="/jobs/44444">View all jobs</a>
    <a href="/jobs/88888">Apply Now</a>
    <script>window.jobs = [{"title":"Analyst","url":"/jobs/45678","is_listed":false}]</script>
    <script type="application/json">{"jobTitle":"Developer", "url":"/job/4444"</script>"""
    assert extract(html, PAGE) == []
    assert extract('<a href="/jobs/12345">Java Developer</a>', 'http://127.0.0.1/') == []
    assert extract("x" * (2 * 1024 * 1024 + 1), PAGE) == []


def test_explicit_short_id_and_standalone_careers_role():
    html = '<a href="/jobs/42">SDE I</a><a href="/java-developer">Java Developer</a>'
    assert len(extract(html, PAGE)) == 1
    assert len(extract(html, "https://careers.example.com/")) == 2


def test_limit_prefers_technical_roles():
    html = "".join(f'<a href="/jobs/{i}">Sales Manager</a>' for i in range(1000, 1310))
    html += '<a href="/jobs/123456">SDET - Automation</a>'
    rows = extract(html, PAGE)
    assert len(rows) == 300
    assert rows[0]["title"] == "SDET - Automation"
