from datetime import date, datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from jobfinder import advisor, config, leads, outreach, private_pack, scoring, store, tracker, workbench
from jobfinder.discover.base import JobPosting
from jobfinder.profile import load_profile


NOW = datetime(2026, 12, 8, 19, tzinfo=timezone.utc)
RECENT = "2026-12-08T18:40:00+00:00"
YESTERDAY_IST = "2026-12-08T18:20:00+00:00"
DESCRIPTION = "Requirements\n1+ years of professional software development experience. Use Python and Kubernetes."


@pytest.fixture
def profile(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "brief.db")
    monkeypatch.setitem(config.ELIGIBILITY, "years_experience_start", "2022-01-01")
    monkeypatch.setitem(config.ELIGIBILITY, "current_title_level", 1.0)
    monkeypatch.setitem(config.ELIGIBILITY, "max_level_gap", 1.0)
    loaded = load_profile(str(tmp_path / "missing.tex"))
    loaded.skills = ["Python", "C", "Kubernetes"]
    monkeypatch.setattr(advisor, "load_profile", lambda: loaded)
    return loaded


def save_job(conn, name, *, title="Software Engineer I", source="greenhouse:acme",
             first=RECENT, last=RECENT, **fields):
    values = {
        "company": "Acme", "url": f"https://example.org/jobs/{name}",
        "location": "Bengaluru, India", "description": DESCRIPTION, "board_posting_id": name,
    }
    job = JobPosting(source, title=title, **(values | fields))
    job_id, _ = store.upsert_job(conn, job)
    conn.execute("UPDATE jobs SET first_seen=?,last_seen=? WHERE id=?", (first, last, job_id))
    return job_id


def test_clean_brief_does_not_invent_records(profile):
    with store.session() as conn:
        payload = advisor.build_brief(conn, profile, NOW)
        tables = private_pack.tables(conn)

    assert payload["date"] == "2026-12-09"
    assert payload["timezone"] == "Asia/Kolkata"
    assert all(count == 0 for count in payload["summary"].values())
    assert not payload["priorities"] and not payload["followups"]
    assert payload["scans"] == {
        "status": "not_run", "latest": None, "recent": [], "last_success": None,
        "stale": True, "interrupted": False,
    }
    assert tables.isdisjoint({"workbench_runs", "tracker_details", "research_employers"})


def test_ranked_records_respect_source_dates_location_and_qa(profile):
    with store.session() as conn:
        employer_date = save_job(conn, "new", source="greenhouse:acme", first_published="2026-12-09")
        local_only = save_job(conn, "observed", posted_at="2026-12-09")
        previous_day = save_job(conn, "old", first=YESTERDAY_IST)
        stale = save_job(conn, "stale", first="2026-11-12", last="2026-11-19")
        syndicated = save_job(conn, "rss", source="rss:acme", posted_at="2026-12-09")
        qa = save_job(conn, "sdet", title="Software Engineer I, SDET", first_published="2026-12-09")
        outside = save_job(conn, "civil", title="Civil Engineer I", first_published="2026-12-09")
        for job_id in (qa, outside):
            store.set_eligibility(conn, job_id, "eligible", ["No minimum experience"])
        save_job(conn, "country", location="Remote - United States")
        submitted = save_job(conn, "submitted")
        store.record_application(
            conn, job_id=submitted, company="Acme", role="Engineer", outcome="interview"
        )
        more = [save_job(conn, f"app-{index}") for index in range(14)]
        payload = advisor.build_brief(conn, profile, NOW)

    ids = [job["id"] for job in payload["priorities"]]
    assert ids[:2] == [employer_date, local_only]
    assert qa not in ids and outside not in ids
    assert previous_day not in ids
    assert submitted not in ids
    assert sum(job["recommendation"] == "apply" for job in payload["priorities"]) == 12
    assert ids[-2:] == [syndicated, stale]
    assert payload["summary"]["apply"] == len(more) + 3
    assert payload["summary"]["verify"] == 2
    assert payload["summary"]["employer_published_today"] == 1
    assert payload["summary"]["newly_observed"] == len(more) + 5
    local_dates = payload["priorities"][1]["freshness"]
    assert local_dates["first_observed_today"] is True
    assert local_dates["employer_published"] is None
    assert local_dates["source_date_kind"] == "updated"
    assert payload["priorities"][-1]["freshness"]["observation_status"] == "stale"


def test_followups_and_partial_scan_use_ist(profile):
    with store.session() as conn:
        tracker.prepare(conn)
        workbench.prepare(conn)
        app = tracker.add_external(conn, "Acme", "Developer", "https://example.org/jobs/1")
        tracker.action(conn, app, "outreach", "hr_email", at="2021-01-01T09:00:00Z")
        tracker.action(conn, app, "schedule", "2026-12-09")
        scheduled = outreach.record(conn, company="Watch", role="Backend Engineer", channel="HR email")
        outreach.update(conn, scheduled, "Sent by me", date(2026, 12, 8))
        replied = outreach.record(conn, company="Old", role="Backend Engineer", channel="HR email")
        outreach.update(conn, replied, "Sent by me", date(2026, 12, 8))
        outreach.update(conn, replied, "Replied")
        conn.execute(
            """INSERT INTO workbench_runs(started,finished,scan_state,successful,failures)
               VALUES(?,?,'ok',3,0), (?,?,'partial',1,2)""",
            (YESTERDAY_IST, YESTERDAY_IST, RECENT, RECENT),
        )
        partial = advisor.build_brief(conn, profile, NOW)
        conn.execute(
            "INSERT INTO workbench_runs(started,finished,scan_state,failures) VALUES(?,?,'failed',3)",
            (RECENT, RECENT),
        )
        failed = advisor.build_brief(conn, profile, NOW)

    assert [(r["kind"], r["due_on"]) for r in partial["followups"]] == [
        ("outreach", "2026-12-08"), ("application", "2026-12-09")
    ]
    assert partial["pipeline"] == {"prepared": 1, "sent": 0, "replies": 0, "interview": 0, "due": 1}
    assert partial["summary"]["followups"] == 2
    assert partial["scans"]["status"] == "partial"
    assert partial["scans"]["latest"]["checked_today"] is True
    assert partial["scans"]["latest"]["successful"] == 1
    assert partial["scans"]["recent"][1]["checked_today"] is False
    assert failed["scans"]["status"] == "failed"
    assert failed["scans"]["last_success"]["scan_state"] == "partial"


def test_private_pack_keeps_leads_distinct_from_openings_and_jobs(profile):
    page = "https://example.org/careers"
    fieldnames = (
        "company,title,official_url,posting_id,location,source_seen_at,"
        "employer_posted_at,source_modified_at,publication_date_basis,requirements,"
        "review_priority,eligibility_review"
    )
    data = (
        f"{fieldnames}\n"
        f"Watch,Backend Engineer,{page},A,Bengaluru,2026-12-09,2026-12-03,2026-12-09,Board date,Python,6 · Stretch,Check dates\n"
        f"Watch,ML Engineer,{page},B,Bengaluru,2026-12-09,,2026-12-09,,Kubernetes,1 · Check first,Confirm India\n"
        f"Watch,Software Engineer Q/A,{page},C,Bengaluru,2026-12-09,,,,,,"
    ).encode()
    with store.session() as conn:
        leads.import_companies(conn, b"company,source_ids\nWatch,B01\n")
        private_pack.opening_rows(conn, private_pack.parse_openings(data))
        payload = advisor.build_brief(conn, profile, NOW)

    assert payload["priorities"] == []
    assert payload["summary"]["research_leads"] == 1
    assert payload["summary"]["checked_openings"] == 2
    openings = payload["private_pack"]["checked_openings"]
    assert {row["posting_id"] for row in openings} == {"A", "B"}
    assert len({row["role_key"] for row in openings}) == 2
    assert {row["url"] for row in openings} == {page}
    assert openings[0]["freshness"]["first_observed_today"] is True
    assert openings[0]["freshness"]["employer_published"] is None
    assert openings[0]["requirements"] == "Kubernetes"
    assert openings[0]["review_priority"] == "1 · Check first"
    assert openings[0]["eligibility_review"] == "Confirm India"
    assert openings[1]["publication_date_basis"] == "Board date"


def test_offline_review_explains_fit_and_compares_literal_resume_evidence(profile):
    with store.session() as conn:
        job = save_job(
            conn, "review", source="ashby:acme", annual_base_min=100_000,
            annual_base_currency="INR",
            description="Requirements\n2+ years of professional software development experience. Use Python, C, and Kubernetes.",
        )
        qa = save_job(conn, "review-qa", title="Software Engineer I, SDET")
    app = FastAPI()
    app.include_router(advisor.router)

    keywords = ["Python", "C", "C++", "C#", "Kubernetes", "data pipeline"]
    before = "Python and C++ processed data with a pipeline. Candidate's private sentence."
    after = "Python, C, C++, and C# with a Kubernetes data pipeline."
    with TestClient(app) as client:
        base = client.get(f"/api/advisor/jobs/{job}")
        comparison = client.post(
            f"/api/advisor/jobs/{job}",
            json={
                "keywords": [*keywords, "python"],
                "resume_before": before,
                "resume_after": after,
            },
        )
        assert client.get(f"/api/advisor/jobs/{qa}").json()["evaluation"]["decision"] == "skip"
        assert client.get("/api/advisor/jobs/0").status_code == 404
        assert client.get("/api/advisor/jobs/9223372036854775808").status_code == 404
        assert [record["id"] for record in client.get("/api/advisor/jobs").json()] == [job]
        assert "Résumé keyword coverage" in client.get(f"/advisor?job_id={job}").text
        assert client.get("/api/brief").status_code == 200

    assert base.headers["Cache-Control"] == "no-store"
    assert base.json()["resume_coverage"] is None
    assert comparison.status_code == 200
    payload = comparison.json()
    assert payload["job"]["pay"]["annual_base_min"] == 100_000
    assert payload["job"]["market"] == "india"
    assert payload["evaluation"]["experience"]["minimum_years"] == 2
    assert payload["evaluation"]["skills"]["matched"] == ["Python", "C", "Kubernetes"]
    assert payload["resume_coverage"] == {
        "keywords": keywords,
        "source": "supplied",
        "before": {"percentage": 33.3, "matched": ["Python", "C++"],
                   "missing": ["C", "C#", "Kubernetes", "data pipeline"]},
        "after": {"percentage": 100.0, "matched": keywords, "missing": []},
        "delta": 66.7,
        "added": ["C", "C#", "Kubernetes", "data pipeline"],
        "removed": [],
    }
    for version, resume in (("before", before), ("after", after)):
        score, matched, missing = scoring.ats_coverage(resume, keywords)
        assert payload["resume_coverage"][version] == {
            "percentage": score, "matched": matched, "missing": missing,
        }
    assert any("newly visible terms" in item for item in payload["evaluation"]["gap_prompts"])
    assert "Candidate's private sentence" not in comparison.text


def test_summary_only_and_expired_listings_never_advise_apply(profile):
    with store.session() as conn:
        summary = save_job(
            conn, "summary-only", source="oracle:acme", description_is_summary=True,
        )
        store.set_eligibility(conn, summary, "eligible", ["Stale verdict on excerpt"])
        expired = save_job(
            conn, "expired", source="himalayas", source_expires_at=1,
            location="Remote, worldwide",
        )
        payload = advisor.build_brief(conn, profile, NOW)
    assert [job["id"] for job in payload["priorities"]] == [summary]
    assert payload["summary"]["apply"] == 0
    assert payload["summary"]["verify"] == 1

    app = FastAPI()
    app.include_router(advisor.router)
    with TestClient(app) as client:
        sample = client.post(
            f"/api/advisor/jobs/{summary}", json={"resume_after": "Python"}
        ).json()
        prior = client.get(f"/api/advisor/jobs/{expired}").json()
        assert client.get("/api/advisor/jobs", params={"q": "worldwide"}).json() == []

    assert sample["job"]["description_is_summary"] is True
    assert sample["job"]["has_description"] is False
    assert sample["evaluation"]["decision"] == "verify"
    assert sample["evaluation"]["skills"]["matched"] == []
    assert sample["resume_coverage"]["source"] == "unavailable"
    assert prior["evaluation"]["decision"] == "skip"
    assert prior["job"]["is_active"] is False
    assert prior["job"]["workbench_url"] is None
    assert prior["job"]["source_label"] == "Himalayas"
    assert prior["job"]["source_url"] == "https://himalayas.app/"
