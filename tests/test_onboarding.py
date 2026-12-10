import json

import pytest
from fastapi.testclient import TestClient

from jobfinder import config, eligibility, store, workbench
from jobfinder.discover.base import JobPosting
from jobfinder.profile import load_profile, search_preferences_path
from jobfinder.web import app


@pytest.fixture
def profile_client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.db")
    monkeypatch.setitem(config.ELIGIBILITY, "years_experience_start", "")
    return TestClient(app, base_url="http://127.0.0.1:8765")


SETTINGS = {
    "target_titles": "Backend Engineer\nBackend Engineer\nData Analyst",
    "skills": "Go\nC++",
    "locations": "Toronto\nCanada\nRemote",
    "years_experience_start": "2020-06-20",
}


def posting(*, title="Backend Engineer I", location="Toronto", description="1+ years of experience"):
    return JobPosting(source="fixture", company="Example", title=title, location=location,
                      description=description, url="https://example.com/job")


def test_first_run_profile_is_used_by_screening(profile_client):
    assert profile_client.get("/api/profile").json() == {"configured": False}
    assert "Search preferences" in profile_client.get("/profile").text
    response = profile_client.post("/profile", data=SETTINGS)
    assert response.status_code == 200
    assert "Search preferences saved." in response.text
    assert profile_client.get("/api/profile").json() == {"configured": True}
    persisted = load_profile()
    assert persisted.target_titles == ["Backend Engineer", "Data Analyst"]
    assert persisted.locations == ["Toronto", "Canada", "Remote"]
    assert {"Go", "C++"} <= set(persisted.skills)
    assert persisted.years_experience_start == "2020-06-20"
    assert "2020-06-20" in TestClient(app, base_url="http://127.0.0.1:8765").get("/profile").text
    for job, expected in (
        (posting(), "eligible"),
        (posting(title="Platform Engineer I"), "rejected"),
        (posting(title="Junior Data Analyst"), "eligible"),
        (posting(location="Bengaluru"), "rejected"),
        (posting(location="Remote - Worldwide"), "eligible"),
        (posting(location="Remote", description="Must reside in India. 1+ years of experience"),
         "rejected"),
    ):
        assert eligibility.assess(job, persisted, config.ELIGIBILITY,
                                  today="2024-01-01").bucket == expected


def test_existing_private_config_and_unrelated_fields_are_preserved(profile_client, monkeypatch):
    legacy = config.ROOT / "jobfinder.yml"
    contents = ("# Keep this comment.\nauthor: Synthetic Name\n"
                "target_titles: [Systems Engineer]\nlocations: [Glasgow]\n"
                "avoid_titles: [Recruiter]\nkeyword_allowlist: [Kubernetes]\n"
                "extra_settings: { token: private-value }\n")
    legacy.write_text(contents, encoding="utf-8")
    dotenv = config.ROOT / ".env"
    dotenv.write_text("JF_EXPERIENCE_START=2022-04-01\nPRIVATE_KEY=fixture-secret\n", encoding="utf-8")
    monkeypatch.setitem(config.ELIGIBILITY, "years_experience_start", "2022-04-01")
    path = search_preferences_path()
    path.parent.mkdir()
    path.write_text(json.dumps({"unrelated": "other-private-value"}), encoding="utf-8")
    page = profile_client.get("/profile").text
    assert "Systems Engineer" in page
    assert "2022-04-01" in page
    assert all(private not in page for private in (
        "private-value", "fixture-secret", "Synthetic Name",
    ))
    assert profile_client.post("/profile", data=SETTINGS).status_code == 200
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["unrelated"] == "other-private-value"
    assert "years_experience_start" not in saved
    profile = load_profile()
    assert eligibility.candidate_experience_start(profile, config.ELIGIBILITY) == "2022-04-01"
    assert profile.avoid_titles == ["Recruiter"]
    assert profile.keyword_allowlist == {"kubernetes"}
    assert legacy.read_text(encoding="utf-8") == contents
    assert dotenv.read_text(encoding="utf-8") == (
        "JF_EXPERIENCE_START=2022-04-01\nPRIVATE_KEY=fixture-secret\n"
    )


def test_invalid_and_cross_origin_changes_do_not_save(profile_client):
    assert profile_client.post("/profile", data=SETTINGS,
                               headers={"Origin": "https://foreign.example"}).status_code == 403
    wrong = SETTINGS | {"target_titles": "<b>Example</b>", "years_experience_start": "9999-01-01"}
    result = profile_client.post("/profile", data=wrong)
    assert result.status_code == 422
    assert "&lt;b&gt;Example&lt;/b&gt;" in result.text
    assert profile_client.post("/profile", data=SETTINGS | {"locations": "  "}).status_code == 422
    path = search_preferences_path()
    assert not path.exists()
    path.parent.mkdir()
    path.write_text("{ corrupt", encoding="utf-8")
    assert profile_client.get("/profile").status_code == 409
    assert profile_client.post("/profile", data=SETTINGS).status_code == 409
    with pytest.raises(ValueError, match="Could not read local search preferences"):
        load_profile()
    assert path.read_text(encoding="utf-8") == "{ corrupt"


def test_rechecking_saved_jobs_offline_uses_current_preferences(profile_client):
    with store.session() as conn:
        job_id, _ = store.upsert_job(conn, posting())
    assert profile_client.post("/profile", data=SETTINGS).status_code == 200
    scan_id = workbench.reserve_scan()
    assert profile_client.post("/profile/recheck").status_code == 409
    workbench.finish_scan(scan_id, "ok", 0, 0, 1, 0)
    assert "Rechecked 1 saved job." in profile_client.post("/profile/recheck").text
    with store.session() as conn:
        first = conn.execute("SELECT eligibility, assessed_at, last_seen FROM jobs WHERE id=?",
                             (job_id,)).fetchone()
    assert first["eligibility"] == "eligible"
    assert profile_client.post("/profile/recheck").status_code == 200
    with store.session() as conn:
        assert conn.execute("SELECT eligibility, assessed_at, last_seen FROM jobs WHERE id=?",
                            (job_id,)).fetchone() == first
