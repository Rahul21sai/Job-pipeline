import time

from fastapi.testclient import TestClient

from jobfinder import catalog, config, private_pack, store
from jobfinder.discover.base import JobPosting
from jobfinder.profile import Profile
from jobfinder.web import app


def test_catalog_scans_display_skills_only_for_page_and_keeps_full_text_private(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.db")
    rows = [JobPosting("greenhouse:example", "Example", f"Engineer {i}", "India",
                       f"https://job-boards.greenhouse.io/example/jobs/{i}",
                       "<p>Python developer</p> " + "Build software. " * 40 + "Internal tail")
            for i in range(5)]
    with store.session() as conn:
        store.save_market_catalog(conn, rows, personal_fingerprints=set())
    calls = []
    skills = catalog._skills

    def counted(text):
        calls.append(text)
        return skills(text)

    monkeypatch.setattr(catalog, "_skills", counted)
    result = catalog.catalog_jobs(view="all", q="", limit=2, offset=1)
    assert result["total"] == 5
    assert len(calls) == 2
    for job in result["jobs"]:
        assert "Python" in job["skills"]
        assert job["summary"].startswith("Python developer")
        assert job["summary"].endswith("…")
        assert "_display_text" not in job
        assert job["description"] == ""
        assert "Internal tail" not in str(job)


def test_catalog_separates_browse_and_profile_and_persists_bookmarks(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "catalog.db")
    preferences = Profile(target_titles=["Backend Engineer", "Software Engineer", "SDE"],
                          skills=["Python"], locations=["India", "Remote"], custom_search=True,
                          years_experience_start="2024-01-01")
    monkeypatch.setattr(catalog, "load_profile", lambda: preferences)
    backend = JobPosting("ashby:example", "Local Example", "Backend Engineer", "India",
                         "https://jobs.ashbyhq.com/example/abc-123",
                         "Requirements: 2+ years of experience working with Python and PostgreSQL.",
                         "2026-01-02", annual_base_min=100_000, annual_base_currency="USD",
                         workplace_type="Hybrid")
    qa = JobPosting("ashby:example", "Local Example", "Software Engineer - QA", "India")
    artist = JobPosting("ashby:example", "Local Example", "Game Artist", "India")
    abroad = JobPosting("lever:example", "Local Example", "Backend Engineer", "Remote - United States")
    advanced = JobPosting("greenhouse:example", "Local Example", "Software Engineer", "India",
                          description="6+ years of experience working with Java.")
    expired = JobPosting("himalayas", "Local Example", "SDE I", "Remote - India",
                         source_expires_at=int(time.time()) - 1, board_posting_id="gone")
    with store.session() as conn:
        jid, _ = store.upsert_job(conn, backend)
        store.save_market_catalog(conn, [backend, qa, artist, abroad, advanced, expired],
                                  personal_fingerprints={backend.fingerprint})
    client = TestClient(app, base_url="http://localhost")
    payload = client.get("/api/catalog/jobs?view=all&limit=2&sort=title").json()
    assert payload["total"] == 6
    assert len(payload["jobs"]) == 2
    assert client.get("/api/catalog/jobs?view=all&offset=5&limit=2").json()["jobs"]
    assert client.get("/api/catalog/jobs?view=all&role_family=qa").json()["total"] == 1
    assert client.get("/api/catalog/jobs?view=all&role_family=design").json()["total"] == 1
    assert client.get("/api/catalog/jobs?view=all&location=remote_us").json()["total"] == 1
    assert client.get("/api/catalog/jobs?view=all&q=Backend+Python").json()["total"] == 1
    assert client.get("/api/catalog/jobs?view=all&role_family=invalid").status_code == 422
    personal = client.get("/api/catalog/jobs?view=for_you").json()
    assert [job["title"] for job in personal["jobs"]] == ["Backend Engineer"]
    only = personal["jobs"][0]
    assert only["work_mode"] == "hybrid"
    assert only["experience"] == "entry" and "2 years" in only["experience_evidence"]
    assert only["pay"] == "Annual base from USD 100,000"
    assert only["skills"] == ["Python", "PostgreSQL"]
    assert only["posted_at"] == "2026-01-02" and only["date_kind"] == "published"
    assert only["workbench_url"] == f"/workbench?job_id={jid}#tailor"
    endpoint = f"/api/catalog/jobs/{only['id']}"
    assert client.get(endpoint).json()["job"]["description"] == backend.description
    assert client.get(f"/api/catalog/jobs/{expired.fingerprint}").json()["job"]["status"] == "expired"
    assert client.get("/api/catalog/jobs/missing").status_code == 404
    assert client.post(endpoint + "/bookmark", json={"saved": "false"}).status_code == 422
    assert client.post(endpoint + "/bookmark", json={"saved": True}).json()["job"]["saved"]
    assert client.get("/api/catalog/jobs?view=all&saved=true").json()["total"] == 1
    assert not client.post(endpoint + "/bookmark", json={"saved": False}).json()["job"]["saved"]
    with store.session() as conn:
        assert conn.execute("SELECT count(*) FROM applications").fetchone()[0] == 0


def test_imports_use_qualified_opening_rows_and_source_evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "catalog.db")
    with store.session() as conn:
        common = {"company": "Imported example", "official_url": "https://example.com/careers",
                  "source_seen_at": "2026-01-05", "location": "Bengaluru",
                  "source_modified_at": "2026-01-04", "employer_posted_at": "2026-01-02",
                  "requirements": "Requirements: 5 years of experience in Python and Kubernetes.",
                  "advertised_compensation": "Published range INR 1–2 million"}
        private_pack.opening_rows(conn, [(2, {**common, "title": "AI Engineer", "posting_id": "1"}),
                                         (3, {**common, "title": "Artist", "posting_id": "2"})])
        conn.execute("INSERT INTO research_employers(name, name_key) VALUES ('Watchlist only', 'watchlist')")
        conn.execute("UPDATE research_signals SET reviewed=1")
    client = TestClient(app, base_url="http://localhost")
    result = client.get("/api/catalog/jobs?view=all").json()
    assert result["total"] == 2
    ai = next(job for job in result["jobs"] if job["title"] == "AI Engineer")
    job = client.get(f"/api/catalog/jobs/{ai['id']}").json()["job"]
    assert job["status"] == "imported"
    assert job["review_status"] == "Reviewed in research inbox"
    assert job["workbench_url"] == ""
    assert job["requirements"] == common["requirements"]
    assert job["pay"] == common["advertised_compensation"]
    assert job["posted_at"] == common["employer_posted_at"]
    assert job["source_date"] == common["source_modified_at"]
    assert job["first_seen"] == common["source_seen_at"]


def test_role_family_and_unknowns():
    assert catalog.role_family("Software Engineer II, Agentic AI") == "agentic_ai"
    assert catalog.role_family("Staff Machine Learning Engineer") == "ai_ml"
    assert catalog.role_family("Backend Engineer - Test Automation") == "qa"
    assert catalog.role_family("Front-End Developer") == "software"
    assert catalog.role_family("Finance Manager, Software") == "finance"
    assert catalog._experience({"title": "Senior Software Engineer"}) == ("unknown", "", None)
    assert catalog._experience({"title": "Backend Engineer", "description": "Preferred: 3+ years."})[2] is None
    assert catalog._work_mode({"location": "Bengaluru"}) == "unknown"


def test_cached_catalog_rechecks_changed_profile_and_posting(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "catalog.db")
    monkeypatch.setattr(config, "ELIGIBILITY", {"allow_ftc": False, "current_title_level": 1.0,
                                                    "max_level_gap": 1.0})
    profile = Profile(target_titles=["Backend Engineer"], locations=["India"],
                      years_experience_start="2024-01-01", custom_search=True)
    monkeypatch.setattr(catalog, "load_profile", lambda: profile)
    base = JobPosting("lever:fixture", "Employer", "Backend Engineer", "India",
                      "https://jobs.lever.co/fixture/abc-123", "Python is required.")
    senior = JobPosting("lever:fixture", "Employer", "Senior Backend Engineer", "India")
    contract = JobPosting("lever:fixture", "Employer", "Backend Engineer (FTC)", "India")
    legacy = "https://example.com/jobs/backend-special/123?ref=x"
    with store.session() as conn:
        jid, _ = store.upsert_job(conn, base)
        conn.execute("UPDATE jobs SET fingerprint=?, eligibility='rejected' WHERE id=?", (legacy, jid))
        store.save_market_catalog(conn, [senior, contract], personal_fingerprints=set())
    client = TestClient(app, base_url="http://localhost")
    result = client.get("/api/catalog/jobs?view=for_you").json()
    assert [job["title"] for job in result["jobs"]] == [base.title]
    opaque_id = result["jobs"][0]["id"]
    assert opaque_id != legacy and "/" not in opaque_id
    endpoint = f"/api/catalog/jobs/{opaque_id}"
    assert client.get(endpoint).json()["job"]["description"] == base.description
    assert client.post(endpoint + "/bookmark", json={"saved": True}).json()["job"]["saved"]
    profile.target_titles = ["Software Engineer"]
    assert client.get("/api/catalog/jobs?view=for_you").json()["total"] == 0
    profile.target_titles = ["Backend Engineer"]
    with store.session() as conn:
        conn.execute("UPDATE jobs SET description='Minimum 30 years of experience.' WHERE id=?", (jid,))
    assert client.get("/api/catalog/jobs?view=for_you").json()["total"] == 0
    saved_job = client.get("/api/catalog/jobs?view=all&saved=true").json()["jobs"][0]
    assert saved_job["experience"] == "advanced"
    assert saved_job["id"] == opaque_id


def test_broad_role_categories():
    titles = {
        "Product Designer": "design", "Product Manager": "product", "Data Quality Engineer": "data",
        "Chief Financial Officer": "finance", "Technical Recruiter": "hr", "Warehouse Associate": "operations",
        "Account Executive": "commercial", "Penetration Tester": "security",
        "Site Reliability Engineer": "infrastructure", "Customer Success Manager": "support",
        "Physician": "other",
    }
    assert {title: catalog.role_family(title) for title in titles} == titles


def test_jobsinblr_uses_secondary_board_provenance_and_summary_rules(tmp_path, monkeypatch):
    from jobfinder import blr_import

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "blr.db")
    monkeypatch.setattr(config, "ELIGIBILITY", {"current_title_level": 1.0, "max_level_gap": 1.0})
    profile = Profile(target_titles=["AI Engineer"], skills=["Python"], locations=["Bengaluru"],
                      years_experience_start="2024-01-01", custom_search=True)
    monkeypatch.setattr(catalog, "load_profile", lambda: profile)
    source = """Example Labs
AI Engineer, Agentic Systems
Experience
{years} Years
Salary
₹20–30 lakh
Work mode
In office
Location
Bengaluru
Job type
Full time
Posted
3 days ago
Skills they ask for
Python
LangGraph
About the role
Help deliver agentic products.
"""
    for posting_id, years in ((41, 1), (42, 9), (43, 1)):
        url = f"https://jobsinblr.in/job/{posting_id}/ai-engineer-agentic-systems"
        assert blr_import._save(blr_import.parse_import(text=source.format(years=years), url=url)) == 1
    with store.session() as conn:
        conn.execute("UPDATE market_catalog SET source_expires_at=? WHERE fingerprint='jobsinblr:43'",
                     (int(time.time()) - 1,))
    client = TestClient(app, base_url="http://localhost")
    result = client.get("/api/catalog/jobs?view=for_you").json()
    assert [job["id"] for job in result["jobs"]] == ["jobsinblr:41"]
    job = result["jobs"][0]
    assert job["role_family"] == "agentic_ai"
    assert job["experience"] == "entry"
    assert job["source_label"] == "Jobs in BLR"
    assert job["source_kind"] == "discovery"
    assert job["source_kind_label"] == "Secondary public job board"
    assert job["status"] == "imported"
    assert job["description_is_summary"]
    assert job["posted_at"] == ""
    assert job["pay"] == "Salary: ₹20–30 lakh"
    assert any("full experience" in reason for reason in job["match_reasons"])
    assert not any("fits your profile" in reason for reason in job["match_reasons"])
    detail_endpoint = "/api/catalog/jobs/jobsinblr:42"
    detail = client.get(detail_endpoint).json()["job"]
    assert "9 years" in detail["match_reasons"][0]
    saved = client.post(detail_endpoint + "/bookmark", json={"saved": True}).json()["job"]
    assert saved["saved"] and saved["match_reasons"] == detail["match_reasons"]
    expired = client.get("/api/catalog/jobs/jobsinblr:43").json()["job"]
    assert expired["status"] == "expired" and expired["match_reasons"] == ["Expired"]


def test_for_you_omits_submitted_even_when_newer_draft_exists(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "catalog.db")
    role = JobPosting("greenhouse:fixture", "Example", "Software Engineer I", "Bengaluru",
                      "https://boards.greenhouse.io/fixture/jobs/21", "0-2 years of experience in Python")
    with store.session() as conn:
        job_id, _ = store.upsert_job(conn, role)
    client = TestClient(app, base_url="http://localhost")
    assert client.get("/api/catalog/jobs?view=for_you").json()["total"] == 1
    with store.session() as conn:
        for outcome in ("applied", "prepared"):
            store.record_application(conn, job_id=job_id, company="Example", role=role.title, outcome=outcome)
    assert client.get("/api/catalog/jobs?view=for_you").json()["total"] == 0
    assert client.get("/api/catalog/jobs?view=all").json()["jobs"][0]["status"] == "applied"
    assert client.get("/api/catalog/jobs/" + role.fingerprint).json()["job"]["status"] == "applied"
