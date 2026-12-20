"""Untrusted rendered page fixtures only. No service or account is required."""
import pytest

from jobfinder.discover import rendered_candidates as rendered

PAGE = "https://www.example.com/careers"
EMPTY = {"leads": [], "boards": {}}


def test_direct_leads_from_rendered_markup_and_outgoing_links():
    html = """
      <a href="/jobs/987">Software Engineer</a>
      <a href="/jobs/881">View details</a>
      <script type="application/ld+json">
      {"@type":"JobPosting","title":"QA Lead","url":"/careers?gh_jid=345"}
      </script>
      <a href="https://other.example.org/jobs/666">Data Scientist</a>"""
    result = rendered.extract(PAGE, html, links=[
        "/jobs/987?utm_source=feed", "https://jobs.example.com/job/qa-engineer-12345",
        "https://jobs.example.com/job/qa-engineer-12345#apply", "/careers", "/jobs/",
        "/jobs/search/799", "/jobs/page/2", "/careers/teams/java-developer",
        "/careers/locations/1001", "/job/881.pdf", "/job/881.svg", "/blog/jobs/881",
    ])
    assert sorted(result["leads"]) == sorted([
        "https://www.example.com/jobs/987", "https://www.example.com/jobs/881",
        "https://www.example.com/careers?gh_jid=345",
        "https://jobs.example.com/job/qa-engineer-12345",
    ])
    assert result["boards"] == {}


def test_supported_boards_are_review_hints_never_direct_openings():
    html = r"""
    <iframe src="//boards.greenhouse.io/embed/job_board?for=example"></iframe>
    <script>window.widget = "https:\/\/jobs.ashbyhq.com\/SampleCo";</script>
    <a href="https://jobs.lever.co/acme/111222">Software Engineer</a>"""
    links = ["https://jobs.lever.co/acme/222333", "https://example.freshteam.com/jobs",
             "https://sample.wd1.myworkdayjobs.com/en-US/External",
             "https://example.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/jobs",
             "https://unknown.darwinbox.in/ms/candidate/careers",
             "https://apply.workable.com/j/12345", "https://jobs.lever.co/jobs"]
    result = rendered.extract(PAGE, html, links)
    assert not result["leads"]
    assert result["boards"] == {
        "greenhouse:example": "https://boards.greenhouse.io/embed/job_board?for=example",
        "ashby:SampleCo": "https://jobs.ashbyhq.com/SampleCo",
        "lever:acme": "https://jobs.lever.co/acme/111222",
        "workday:sample:wd1:External": links[2],
        "oracle:example.fa.us2": links[3],
    }


@pytest.mark.parametrize("page", [
    None, {}, [], "javascript:alert(1)", "http://example.com", "https://127.0.0.1",
    "https://example.local", "https://www.linkedin.com/company/abc",
    "https://www.example.com?token=private", "https://user:private@example.com",
])
def test_invalid_source_never_yields_evidence(page):
    assert rendered.extract(page, '<a href="/jobs/12345">Developer</a>',
                            ["https://jobs.lever.co/acme"]) == EMPTY


def test_bad_destinations_and_embedded_redirects_are_rejected():
    links = [
        "javascript:alert(1)", "file:///jobs/123", "//user:password@example.com/jobs/123",
        "https://jobs.example.com.invalid/job/222", "/jobs/111?redirect_uri=https%3A%2F%2Fexample.org",
        "/jobs/22?from=https%253A%252F%252Fexample.org", "/jobs/%2e%2e/11", "/jobs/55?apiKey=abc",
        "/jobs/55?%74oken=test", "/jobs/55?email=someone%40example.org", "/jobs/55?session=abc",
        "https://jobs.lever.co/acme?access_token=private", "https://jobs.ashbyhq.com/SampleCo/auth",
        "https://jobs.lever.co.bad.org/acme", "https://example.com:443/job/1234",
        None, False, {}, "/jobs/" + "1" * 2048,
    ]
    html = '<a href="/go?next=https://jobs.lever.co/example">Continue</a>'
    assert rendered.extract(PAGE, html, links) == EMPTY


def test_input_limits_do_not_promote_arbitrary_text_or_unbounded_results():
    assert rendered.extract(PAGE, {}, "/jobs/123") == EMPTY
    html = '<a href="/jobs/123">Engineer</a>' + " " * rendered.crawl_pages._MAX_HTML
    assert rendered.extract(PAGE, html) == EMPTY
    links = [f"/jobs/{n}" for n in range(400)]
    assert len(rendered.extract(PAGE, links=links)["leads"]) == 300
