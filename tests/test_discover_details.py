"""Exercise detail retrieval through the eligibility and saved job entry points."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
import requests

import jf
from jobfinder import config, eligibility, store, watch
from jobfinder.discover import base, details
from jobfinder.discover.base import JobPosting
from jobfinder.profile import Profile


PROFILE = Profile(locations=["India", "Bengaluru"], avoid_titles=config.DEFAULT_AVOID_TITLES)


def test_gate_fetches_only_prequalified_structured_details(monkeypatch):
    workday = JobPosting("workday:visa", "Visa", "Software Engineer", "2 Locations",
                         "https://visa.wd5.myworkdayjobs.com/Visa/job/Bengaluru/Engineer_R155",
                         req_id="R155")
    oracle = JobPosting("oracle:jpmc", "JPMorgan Chase", "Software Developer", "Bengaluru",
                        "https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/4",
                        description="Requires 0-2 years", description_is_summary=True,
                        req_id="4")
    goldman = JobPosting("goldman:cx_3002", "Goldman Sachs", "Software Engineer", "Bengaluru",
                         "https://higher.gs.com/roles/12", req_id="12")
    qa = replace(workday, title="Software Engineer in Test", req_id="R156")
    overseas = replace(oracle, location="New York")
    wrong_origin = replace(workday, url="https://localhost/Visa/job/Engineer_R155")
    calls = []

    def get(url, *, allow_redirects):
        assert allow_redirects is False
        calls.append(url)
        if "myworkdayjobs" in url:
            return json.dumps({"jobPostingInfo": {
                "jobReqId": "R155", "jobDescription": "<p>Requires 0-2 years of experience.</p>",
                "location": "Bengaluru, India", "additionalLocations": ["Hyderabad, India"],
            }})
        if "jpmc.fa" in url:
            return json.dumps({"items": [{"ExternalDescriptionStr": "<p>Build systems.</p>",
                "ExternalResponsibilitiesStr": "<p>Own APIs.</p>",
                "ExternalQualificationsStr": "<p>Requires 5 years of experience.</p>"}]})
        return "<html>temporarily unavailable</html>"

    monkeypatch.setattr(base, "fetch", get)
    monkeypatch.setattr(config, "ELIGIBILITY", {"years_experience_start": "2024-01-01"})
    result = jf._gate([workday, oracle, goldman, qa, overseas, wrong_origin], PROFILE, verbose=False)
    assert calls == [
        "https://visa.wd5.myworkdayjobs.com/wday/cxs/visa/Visa/job/Bengaluru/Engineer_R155",
        "https://jpmc.fa.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
        "?onlyData=true&expand=all&finder=ById;Id=4,siteNumber=CX_1001",
        "https://hdpc.fa.us2.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
        "?onlyData=true&expand=all&finder=ById;Id=12,siteNumber=CX_3002",
    ]
    assert [p for p, _ in result["eligible"]] == [workday]
    assert [p for p, _ in result["rejected"]] == [oracle, qa, overseas]
    assert [p for p, _ in result["needs_eyeball"]] == [goldman, wrong_origin]
    assert workday.location == "Bengaluru, India; Hyderabad, India"
    assert workday.description == "Requires 0-2 years of experience."
    assert oracle.description == "Build systems.\n\nOwn APIs.\n\nRequires 5 years of experience."
    assert not oracle.description_is_summary


def test_limited_detail_host_stops_and_other_hosts_continue(monkeypatch):
    requests_made, waits = [], []
    now = [0.0]

    def sleep(delay):
        waits.append(delay)
        now[0] += delay

    def get(url, *, allow_redirects):
        assert allow_redirects is False
        requests_made.append(url)
        if url.endswith("/2"):
            response = requests.Response()
            response.status_code = 429
            raise requests.HTTPError(response=response)
        return "<p>A text description</p>"

    monkeypatch.setattr(details.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(details.time, "sleep", sleep)
    monkeypatch.setattr(base, "fetch", get)
    initial = JobPosting("greenhouse:example", "Example", "Software Engineer", "India",
                         "https://job-boards.greenhouse.io/example/jobs/1")
    fetcher = details.DetailFetcher()
    assert fetcher.fetch(initial) == ("A text description", "")
    with pytest.raises(requests.HTTPError):
        fetcher.fetch(replace(initial, url=initial.url[:-1] + "2"))
    assert fetcher.fetch(replace(initial, url=initial.url[:-1] + "3")) == ("", "")
    assert fetcher.fetch(replace(initial, source="ashby:example", url="https://jobs.ashbyhq.com/example/id"))
    assert requests_made == [initial.url, initial.url[:-1] + "2", "https://jobs.ashbyhq.com/example/id"]
    assert waits == [details.REQUEST_DELAY]


@pytest.mark.parametrize("source,url", [
    ("rss", "https://job-boards.greenhouse.io/example/jobs/1"),
    ("himalayas", "https://himalayas.app/companies/example/jobs/engineer/apply"),
    ("adzuna", "https://example.com/redirect"),
    ("greenhouse:example", "https://job-boards.greenhouse.io.example.com/jobs/1"),
    ("workday:visa", "https://visa.wd5.myworkdayjobs.com/Visa/job/%2e%2e/other"),
    ("oracle:jpmc", "https://hdpc.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/3"),
    ("goldman:cx_3002", "https://higher.gs.com@other.example/roles/12"),
])
def test_untrusted_and_provider_apply_urls_are_not_detail_routes(monkeypatch, source, url):
    def unexpected(*args, **kwargs):
        pytest.fail("untrusted listing should never be fetched")

    monkeypatch.setattr(base, "fetch", unexpected)
    job = JobPosting(source, "Example", "Software Engineer", "India", url)
    assert details.DetailFetcher().fetch(job) == ("", "")
    assert details.saved_description(vars(job)) == ("", "India")


def test_redirect_from_trusted_ats_is_not_followed(monkeypatch):
    trusted = "https://job-boards.greenhouse.io/example/jobs/1"

    def get(url, **options):
        assert url == trusted and options["allow_redirects"] is False
        response = requests.Response()
        response.status_code = 302
        response.headers["Location"] = "http://127.0.0.1/"
        return response

    monkeypatch.setattr(requests, "get", get)
    job = JobPosting("greenhouse:example", "Example", "Software Engineer", "India", trusted)
    with pytest.raises(requests.HTTPError, match="Unexpected redirect"):
        details.DetailFetcher().fetch(job)


def test_regate_fills_existing_workday_row_without_creating_another(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.sqlite")
    monkeypatch.setattr(jf, "load_profile", lambda *args: PROFILE)
    monkeypatch.setattr(base, "fetch", lambda url, **kw: json.dumps({"jobPostingInfo": {
        "jobDescription": "<p>Requires 0-2 years of experience.</p>"}}))
    job = JobPosting("workday:visa", "Visa", "Software Engineer", "Bengaluru",
                     "https://visa.wd5.myworkdayjobs.com/Visa/job/Bengaluru/Engineer_R155",
                     board_posting_id="R155", req_id="R155")
    with store.session() as conn:
        row_id, _ = store.upsert_job(conn, job)
        original = dict(store.get_job(conn, row_id))
    assert jf.cmd_regate(SimpleNamespace(resume=None, author=None, classify=False,
                                         fetch_jds=True, limit=10)) == 0
    with store.session() as conn:
        rows = store.list_jobs(conn)
        assert [row["id"] for row in rows] == [row_id]
        assert rows[0]["fingerprint"] == original["fingerprint"]
        assert rows[0]["last_seen"] == original["last_seen"]
        assert rows[0]["description"] == "Requires 0-2 years of experience."


def test_sweep_does_not_gate_a_syndicated_echo_over_an_official_job(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.sqlite")
    original = JobPosting("greenhouse:example", "Example", "Software Engineer", "Bengaluru",
                          "https://job-boards.greenhouse.io/example/jobs/1",
                          "Requires 5+ years of experience.")
    with store.session() as conn:
        jid, _ = store.upsert_job(conn, original)
        store.set_eligibility(conn, jid, "rejected", ["Official evidence"])
    echo = replace(original, source="rss:feed", description="Requires 0-2 years of experience.")
    monkeypatch.setattr(jf, "run_sources", lambda *_: ([echo], []))

    result = jf._sweep(PROFILE, classify=False, fetch_jds=False, verbose=False)

    assert not result.buckets["eligible"]
    with store.session() as conn:
        row = store.get_job(conn, jid)
        assert row["eligibility"] == "rejected"
        assert row["description"] == original.description


def test_sweep_drops_previous_full_text_when_source_version_changes(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.sqlite")
    monkeypatch.setattr(jf, "load_profile", lambda *args: PROFILE)
    original = JobPosting("oracle:jpmc", "JPMorgan Chase", "Software Developer", "Bengaluru",
                        "https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/4",
                        "Requires 0-2 years of experience.", posted_at="2026-09-01", req_id="4")
    with store.session() as conn:
        jid, _ = store.upsert_job(conn, original)
        store.set_eligibility(conn, jid, "eligible", ["Prior evidence"])
    preview = replace(original, posted_at="2026-09-10", description="Requires 0-2 years",
                      description_is_summary=True)
    monkeypatch.setattr(jf, "run_sources", lambda *_: ([preview], []))
    jf._sweep(PROFILE, classify=False, fetch_jds=False, verbose=False)
    assert jf.cmd_regate(SimpleNamespace(resume=None, author=None, classify=False,
                                         fetch_jds=False, limit=10)) == 0

    with store.session() as conn:
        row = store.get_job(conn, jid)
        assert row["eligibility"] == "needs_eyeball"
        assert row["description"] == preview.description
        assert row["description_is_summary"]


def test_application_status_does_not_change_observation_date(monkeypatch, tmp_path):
    observed = "2026-10-01T10:00:00+00:00"
    monkeypatch.setattr(store, "now", lambda: observed)
    with store.session(tmp_path / "tracker.sqlite") as conn:
        row_id, _ = store.upsert_job(conn, JobPosting("manual", "Example", "Software Engineer"))
        monkeypatch.setattr(store, "now", lambda: "2026-10-04T09:00:00+00:00")
        for status in ("prepared", "applied"):
            store.set_job_status(conn, row_id, status)
            row = store.get_job(conn, row_id)
            assert row["status"] == status
            assert row["first_seen"] == row["last_seen"] == observed


@pytest.mark.parametrize("title", [
    "Software Engineer in Test", "Developer in Testing", "Backend Developer (Q/A)",
    "Software Engineering - Quality", "Software Developer, S.D.E.T. III", "SDET2",
    "Software Engineer - Automation Testing", "Quality Analyst II", "Associate Tester",
    "Android Developer / SQA", "Software Quality Engineer", "Software Engineer in Verification and Validation",
])
def test_quality_and_testing_titles_are_excluded_from_candidate_surfaces(title):
    job = JobPosting("manual", "Example", title, "Bengaluru", description="Requires 0-2 years.")
    assert eligibility.is_qa_title(title)
    profile = replace(PROFILE, avoid_titles=[])
    assert eligibility.assess(job, profile, {}).bucket == "rejected"
    assert not watch._target(title)


@pytest.mark.parametrize("title", [
    "Backend Software Engineer", "Software Engineer, Data Quality", "Data Quality Engineer",
    "Software Engineer - A/B Testing Platform", "Software Engineer for Search Quality",
])
def test_developers_can_write_tests_and_work_on_quality_features(title):
    job = JobPosting("manual", "Example", title, "Bengaluru",
                     description="Requires 0-2 years. Write unit tests and work with QA.")
    assert not eligibility.is_qa_title(title)
    assert eligibility.assess(job, PROFILE, {}).bucket == "eligible"
