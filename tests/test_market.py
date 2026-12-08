"""No live calls. Job geography, evidence and source clocks are separate facts."""

import json

import pytest

from jobfinder import config, market, store
from jobfinder.discover.base import JobPosting


@pytest.fixture(autouse=True)
def isolate_local_pay_targets(monkeypatch):
    for name in ("JF_ANNUAL_BASE_INR", "JF_ANNUAL_BASE_USD"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(
    "loc,expected",
    [
        ("Bengaluru, India", "india"),
        ("HYBRID / Pune", "india"),
        ("India - no remote", "india"),
        ("Canada (on-site)", "international"),
        ("Remote — Worldwide", "remote_india"),
        ("Remote - India", "remote_india"),
        ("India / USA - remote", "remote_india"),
        ("Remote (US only)", "remote_us"),
        ("Remote: Germany", "remote_other"),
        ("Remote - US or Canada", "remote_other"),
        ("Remote (APAC)", "remote_unknown"),
        ("Remote", "remote_unknown"),
        ("Remote – worldwide excluding India", "remote_unknown"),
        ("Remote - global - approved jurisdictions", "remote_unknown"),
        ("2 Locations", "unknown"),
        ("", "unknown"),
        ("Indiana", "unknown"),
    ],
)
def test_work_location(loc, expected):
    assert market.market_area(loc) == expected


def test_remote_conditions_can_narrow_a_worldwide_heading():
    assert market.market_area("Worldwide Remote", "People must reside in Canada.") == "remote_other"
    assert (
        market.market_area("Remote India", "You must be based in the United States.")
        == "remote_unknown"
    )
    assert (
        market.market_area("Remote", "We have an office in the United States.") == "remote_unknown"
    )
    assert market.market_area("Remote worldwide", "We cannot hire in India.") == "remote_unknown"


@pytest.mark.parametrize(
    "source,date_kind,posted",
    [
        ("greenhouse:test", "updated", ""),
        ("rss:feed", "source date", ""),
        ("careerjet", "source date", ""),
        ("workday:tenant", "posting estimate", ""),
        ("ashby:test", "published", "2026-12-04"),
        ("apple", "published", "2026-12-04"),
    ],
)
def test_source_clock(source, date_kind, posted):
    row = dict(source=source, posted_at="2026-12-04", first_seen="2026-12-08T00:00:00Z")
    seg = market.segment(row)
    assert (seg["date_kind"], seg["posted_at"]) == (date_kind, posted)
    assert seg["first_seen"] == row["first_seen"]
    assert seg["source_date"] == row["posted_at"]


def test_missing_date_stays_unknown_and_an_unseen_job_has_no_first_seen():
    job = JobPosting("lever:test", "Unknown", "Software Engineer")
    assert market.segment(job)["first_seen"] == market.segment(job)["posted_at"] == ""
    assert market.segment(job)["company_tag_keys"] == ["unclassified"]


def write_manifest(path):
    record = {"company": "Acme", "as_of": "2026-10-11", "source_url": "https://example.org/a"}
    pay = dict(
        record,
        kind="annual_base",
        lower_bound=3300000,
        currency="INR",
        job_url="https://example.org/jobs/1",
    )
    records = [
        dict(record, kind="startup"),
        pay,
        dict(record, kind="fortune500", edition=2026),
        dict(record, kind="startup", company="Missing", source_url="javascript:abc"),
        dict(record, kind="fortune500", company="Undated", edition=None),
        dict(record, kind="startup", company="Undated", as_of="unknown"),
    ]
    path.write_text(json.dumps({"annual_base_targets": {"INR": 3000000}, "records": records}))
    return market.load_evidence(path)


def test_evidence_is_independent_per_employer_and_pay_per_role(tmp_path):
    evidence = write_manifest(tmp_path / "evidence.json")
    job = {"company": "ACME", "url": "https://example.org/jobs/1"}
    assert market.segment(job, evidence=evidence)["company_tag_keys"] == [
        "startup",
        "fortune500",
        "high_pay",
    ]
    for name in ("Missing", "Undated", "Acme Competitor"):
        assert market.segment(dict(job, company=name), evidence=evidence)["company_tag_keys"] == [
            "unclassified"
        ]
    for raw in (dict(job, url="https://example.org/jobs/2"), dict(job, url="")):
        assert "high_pay" not in market.segment(raw, evidence=evidence)["company_tag_keys"]
    evidence["thresholds"]["USD"] = 120000
    evidence["thresholds"].pop("INR")
    assert "high_pay" not in market.segment(job, evidence=evidence)["company_tag_keys"]


def test_malformed_local_manifest_is_not_a_fatal_error(tmp_path):
    path = tmp_path / "manifest"
    for bad in ("not json", "123", "[]", '{"records":{}}'):
        path.write_text(bad)
        assert market.load_evidence(path) == {"companies": {}, "salaries": {}, "thresholds": {}}


def test_geography_gate_requires_explicit_remote_country():
    from jobfinder import eligibility
    from .test_eligibility import CFG, PROF, TODAY, Job

    def verdict(location, jd="0-2 years"):
        return eligibility.assess(Job("Software Engineer", jd, location), PROF, CFG, today=TODAY)

    assert verdict("Remote").bucket == "needs_eyeball"
    assert verdict("Remote APAC").bucket == "needs_eyeball"
    assert verdict("Remote - Worldwide").bucket == "eligible"
    assert verdict("Remote India").bucket == "eligible"
    assert verdict("Remote US").bucket == "rejected"
    assert verdict("Remote", "0-2 years. You must be based in the USA.").bucket != "eligible"


def test_catalog_and_saved_jobs_are_not_added_together(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    (tmp_path / "targets").mkdir()
    (tmp_path / "targets" / "companies.json").write_text('[{"name":"One"},{"name":"Two"}]')
    (tmp_path / "targets" / "ats_map.json").write_text(
        '{"verified":[{"ats":"lever","slug":"one"},{"ats":"lever","slug":"one"}]}'
    )
    with store.session(tmp_path / "test.db") as conn:
        assert market.coverage(conn) == {"target_names": 2, "registered_boards": 1, "saved_jobs": 0}


def test_market_page_filters_every_row_and_escapes_untrusted_postings(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from jobfinder.market_web import router

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "r.db")
    app = FastAPI()
    app.include_router(router)
    http = TestClient(app)
    with store.session() as conn:
        for loc, title, src, url in (
            ("India", "SDE I", "greenhouse:test", "https://example.org/jobs/1"),
            ("Remote - US", "AI <script>alert(1)</script>", "ashby:test", "javascript:alert(1)"),
        ):
            store.upsert_job(
                conn, JobPosting(src, "Acme", title, loc, url=url, posted_at="2026-10-11")
            )
    page = http.get("/markets", params={"area": "remote_us", "q": "Acme"})
    assert page.status_code == 200
    assert "1 matching saved jobs" in page.text and "SDE I" not in page.text
    assert "&lt;script&gt;alert" in page.text and 'href="javascript:' not in page.text
    assert "Published 2026-10-11" in page.text
    assert "Updated 2026-10-11" in http.get("/markets?area=india").text
    assert http.get("/markets?origin=bogus").status_code == 422
    assert http.get("/markets?page=0").status_code == 422


def test_greenhouse_first_publication_and_update_survive_storage(monkeypatch, tmp_path):
    from jobfinder.discover import ats_boards

    record = {
        "title": "SDE",
        "absolute_url": "https://example.org/jobs/1",
        "updated_at": "2026-11-17T01:03:00Z",
        "first_published": "2026-10-05T02:00:00Z",
    }
    monkeypatch.setattr(ats_boards, "_json", lambda url: {"jobs": [record]})
    job = ats_boards.greenhouse("sample")[0]
    with store.session(tmp_path / "db") as conn:
        jid, _ = store.upsert_job(conn, job)
        original = store.get_job(conn, jid)
        info = market.segment(original)
        assert (info["posted_at"], info["date_kind"], info["source_date"]) == (
            "2026-10-05",
            "updated",
            "2026-11-17",
        )
        record.pop("first_published")
        job = ats_boards.greenhouse("sample")[0]
        _, fresh = store.upsert_job(conn, job)
        assert not fresh
        assert market.segment(store.get_job(conn, jid))["posted_at"] == "2026-10-05"
        job.url = "https://example.org/jobs/2"
        store.upsert_job(conn, job)
        assert market.segment(store.get_job(conn, jid))["posted_at"] == ""


def test_ashby_salary_minimum_and_workplace_do_not_change_dedup_key(monkeypatch, tmp_path):
    from jobfinder.discover import ats_boards

    role = {
        "title": "AI Engineer",
        "location": "India",
        "jobUrl": "https://example.org/job/1",
        "workplaceType": "Remote",
        "compensation": {
            "compensationTiers": [
                {
                    "components": [
                        {
                            "compensationType": "Salary",
                            "minValue": amount,
                            "interval": "1 YEAR",
                            "currencyCode": "INR",
                        }
                    ]
                }
                for amount in [3600000, 3000000]
            ]
        },
    }

    def respond(url):
        assert "includeCompensation=true" in url
        return {"jobs": [dict(role, isListed=False), role]}

    monkeypatch.setattr(ats_boards, "_json", respond)
    monkeypatch.setenv("JF_ANNUAL_BASE_INR", "3000000")
    (job,) = ats_boards.ashby("acme")
    assert job.location == "India" and market.segment(job)["market"] == "remote_india"
    before = JobPosting("ashby:acme", job.company, job.title, job.location, url=job.url)
    assert before.fingerprint == job.fingerprint
    with store.session(tmp_path / "db") as conn:
        jid, _ = store.upsert_job(conn, before)
        assert store.upsert_job(conn, job) == (jid, False)
        info = market.segment(store.get_job(conn, jid), evidence=market.load_evidence())
        assert info["market"] == "remote_india" and info["company_tag_keys"] == ["high_pay"]
        assert "3,000,000" in info["proofs"][0]["label"]
        monkeypatch.setenv("JF_ANNUAL_BASE_INR", "3100000")
        info = market.segment(store.get_job(conn, jid), evidence=market.load_evidence())
        assert "high_pay" not in info["company_tag_keys"]
        role["compensation"] = {}
        store.upsert_job(conn, ats_boards.ashby("acme")[0])
        assert store.get_job(conn, jid)["annual_base_min"] is None


@pytest.mark.parametrize(
    "interval,currency,amount",
    [
        ("1 HOUR", "USD", 40),
        ("1 YEAR", "USD", None),
        ("1 YEAR", "USD", -12),
        ("1 YEAR", None, 130000),
    ],
)
def test_noncomparable_salary_never_counts(interval, currency, amount):
    from jobfinder.discover.ats_boards import _annual_floor

    comp = {
        "summaryComponents": [
            {
                "compensationType": "Salary",
                "interval": interval,
                "currencyCode": currency,
                "minValue": amount,
            }
        ]
    }
    assert _annual_floor(comp) == (None, "")


def test_conflicting_residence_clauses_never_auto_qualify():
    assert (
        market.market_area(
            "Remote - Worldwide", "You must live in India. You must reside in Canada."
        )
        == "remote_unknown"
    )
    assert market.market_area("Remote USA only - no India") == "remote_unknown"
    assert market.market_area("Remote Hyderabad, Pakistan") != "remote_india"
