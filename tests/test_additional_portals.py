import json

import pytest

from jobfinder.discover import additional_portals as sites
from jobfinder.discover.base import JobPosting, dedupe


STAMP = 1797340575695
ROLE = {"company": "Example", "key": "Example:44", "id": "44", "title": "Software Engineer",
        "location": "Bengaluru, India", "lastSeen": STAMP - 5, "postedAt": STAMP - 30_000,
        "approx": False, "url": "https://job-boards.greenhouse.io/example/jobs/44"}


def test_clanx_public_links_only(monkeypatch):
    page = """<span>2 jobs</span>
        <a href="/o/ml-role">ML Engineer</a><span>On-site</span><span>Bengaluru</span>
        <a href="/o/ml-role">View job</a>
        <a href="/o/ml-role-2">ML Engineer</a><span>Remote</span><span>.</span>
        <a href="/o/ml-role-2/c/new">Apply now</a>
        <a href="https://evil.example/o/no">Bad</a><script><a href="/o/script">Ignore</a></script>"""
    monkeypatch.setattr(sites, "_page", lambda _: page)
    first, second = sites.clanx()
    assert first.url == "https://jobs.clanx.ai/o/ml-role" and first.company == "ClanX"
    assert first.location == "Bengaluru" and first.workplace_type == "OnSite"
    assert not second.location and second.workplace_type == "Remote"
    assert second.description_is_summary and second.board_posting_id == "ml-role-2"


def test_clanx_changed_or_incomplete_pages_are_visible(monkeypatch):
    monkeypatch.setattr(sites, "_page", lambda _: "<html>Blocked</html>")
    with pytest.raises(sites.BoardError):
        sites.clanx()
    monkeypatch.setattr(sites, "_page", lambda _: "<b>2 jobs</b><a href='/o/one'>Engineer</a>"
                        "<b>Hybrid</b><b>Mumbai</b>")
    with pytest.raises(sites.SearchError) as error:
        sites.clanx()
    assert len(error.value.postings) == 1


def test_earlyapply_uses_only_public_asset_and_rejects_stale_or_foreign_listings(monkeypatch):
    reads = []
    jobs = [ROLE, ROLE, dict(ROLE, lastSeen=STAMP - sites._DAY - 1),
            dict(ROLE, location="Indiana"), dict(ROLE, location="Remote")]
    monkeypatch.setattr(sites, "_page", lambda _: "https://new.example/jobs.json")
    monkeypatch.setattr(sites.time, "time", lambda: STAMP / 1000)
    monkeypatch.setattr(sites, "_read", lambda url, _: reads.append(url) or json.dumps(
        {"now": STAMP, "jobs": jobs}))
    with pytest.raises(sites.BoardError):
        sites.earlyapply()
    assert not reads
    monkeypatch.setattr(sites, "_page", lambda _: sites._ASSET)
    [role] = sites.earlyapply()
    assert reads == [sites._ASSET]
    assert role.url == ROLE["url"] and role.board_posting_id == ROLE["key"]
    assert role.posted_at == "2026-12-15" and not role.req_id and role.description_is_summary


@pytest.mark.parametrize("company,url", [
    ("Microsoft", "https://apply.careers.microsoft.com/careers/job/44"),
    ("Meta", "https://www.metacareers.com/profile/job_details/44"),
])
def test_earlyapply_reviewed_global_roles_keep_their_real_location(company, url):
    role = dict(ROLE, company=company, key=company + ":44", url=url, location="Seattle, WA")
    rows = [role, dict(role, company="Other"), dict(role, key="Other:44"),
            dict(role, url=ROLE["url"]), dict(role, id="45"), dict(role, location=""),
            dict(role, lastSeen=STAMP - sites._DAY - 1), dict(role, id=None),
            dict(role, company="Other", location="Bengaluru, India")]
    [result] = sites._early_jobs({"now": STAMP, "jobs": rows}, STAMP)
    assert (result.company, result.url, result.location) == (company, url, "Seattle, WA")


def test_validated_job_paths_and_approximate_dates():
    rows = [
        dict(ROLE, url="https://www.google.com/about/careers/applications/jobs/results/44-title",
             approx=True),
        dict(ROLE, url="https://www.okta.com/company/careers/job-listing/?gh_jid=45", id="45",
             key="Okta:45", postedAt=None),
    ]
    del rows[0]["id"]
    first, second = sites._early_jobs({"now": STAMP, "jobs": rows}, STAMP)
    assert not first.posted_at and not second.posted_at


def test_direct_ats_evidence_wins_and_portfolio_labels_are_excluded():
    rows = [ROLE, dict(ROLE, company="a16z", url="https://jobs.ashbyhq.com/example/abc123")]
    [secondary] = sites._early_jobs({"now": STAMP, "jobs": rows}, STAMP)
    primary = JobPosting("greenhouse:example", "Example", "Software Engineer", url=ROLE["url"],
                        board_posting_id="44", description="Complete job description")
    assert dedupe([secondary, primary]) == [primary]


def test_partial_earlyapply_preserves_valid_jobs_and_marks_missing_timestamp():
    rows = [ROLE, dict(ROLE, lastSeen=None)]
    with pytest.raises(sites.SearchError) as error:
        sites._early_jobs({"now": STAMP, "jobs": rows}, STAMP)
    assert [job.url for job in error.value.postings] == [ROLE["url"]]


@pytest.mark.parametrize("url", [
    "https://www.google.com/", "http://jobs.ashbyhq.com/example/123",
    "https://jobs.ashbyhq.com.example.org/example/123", "https://localhost/jobs/44",
    "https://www.google.com/about/careers/applications/jobs/results/45-title",
    "https://www.okta.com/jobs?gh_jid=44&redirect=https://example.com",
    "https://www.okta.com/login?gh_jid=44",
    "https://www.okta.com/jobs?gh_jid=45", "https://earlyapply.site/",
])
def test_no_unreviewed_destinations_or_publisher_homepages(url):
    assert not sites._job_url(url, "44")


@pytest.mark.parametrize("payload", [{}, {"now": STAMP - sites._DAY - 1, "jobs": []}])
def test_earlyapply_expired_snapshot_is_not_zero_jobs(payload):
    with pytest.raises(sites.BoardError):
        sites._early_jobs(payload, STAMP)
