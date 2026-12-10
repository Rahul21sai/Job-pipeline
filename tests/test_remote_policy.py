"""The Bengaluru shortlist and the unrestricted catalog use different scopes."""
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jobfinder import catalog, config, eligibility, market, store
from jobfinder.discover.base import JobPosting
from jobfinder.profile import Profile, load_profile

NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)


def posting(location, *, mode=None, description="", title="Backend Engineer"):
    return JobPosting(
        "lever:example", "Example", title, location,
        description="0-2 years of experience. " + description, workplace_type=mode,
    )


@pytest.fixture(params=[None, ["Bengaluru", "Remote"], ["Bangalore", "India", "Remote"]])
def search(request, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    profile = load_profile(str(tmp_path / "absent.tex"))
    if request.param is not None:
        profile.locations = request.param
        profile.custom_search = True
    return profile


@pytest.mark.parametrize("job,bucket", [
    (posting("Bangalore"), "eligible"),
    (posting("Bengaluru, India", mode="Hybrid"), "eligible"),
    (posting("India", mode="remote"), "eligible"),
    (posting("Remote - India"), "eligible"),
    (posting("Remote", description="You must be based in India."), "eligible"),
    (posting("Remote worldwide"), "needs_eyeball"),
    (posting("Remote"), "needs_eyeball"),
    (posting("Remote, APAC"), "needs_eyeball"),
    (posting("Remote, Mumbai, India"), "needs_eyeball"),
    (posting("Remote India", description="You must live in Mumbai."), "needs_eyeball"),
    (posting("Remote India", description="You must reside in the United States."), "needs_eyeball"),
    (posting("Mumbai, India"), "rejected"),
    (posting("Hyderabad, India", mode="hybrid"), "rejected"),
    (posting("Remote - US only"), "rejected"),
    (posting("Remote - Canada"), "rejected"),
])
def test_bengaluru_remote_scope(search, job, bucket):
    result = eligibility.assess(job, search, config.ELIGIBILITY, today=NOW)
    assert result.bucket == bucket, result.reasons
    if bucket == "needs_eyeball":
        assert any(check["topic"] == "location" and check["kind"] == "unsure"
                   for check in eligibility.explain(result.reasons))


def test_preserves_other_profile_choices():
    local = Profile(locations=["Bengaluru"], custom_search=True)
    country = Profile(locations=["India", "Remote"], custom_search=True)
    canada = Profile(locations=["Toronto", "Canada", "Remote"], custom_search=True)
    assert eligibility._location_ok(posting("Remote - India"), local)[0] == "fail"
    assert eligibility._location_ok(posting("Mumbai, India"), country)[0] == "ok"
    assert eligibility._location_ok(posting("Remote - India"), canada)[0] == "fail"
    assert eligibility._location_ok(posting("Remote - Canada"), canada)[0] == "ok"


def test_all_jobs_retains_every_market_and_qa(search, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "catalog.db")
    monkeypatch.setattr(catalog, "load_profile", lambda: search)
    jobs = [
        posting("Bengaluru", title="SDE I"), posting("Bangalore"),
        posting("Remote - India", title="Applied AI Engineer"),
        posting("India", mode="Remote", title="Agentic AI Developer"),
        posting("Remote - Worldwide"), posting("Remote"), posting("Remote - US only"),
        posting("Mumbai, India"), posting("Bengaluru", title="Software Engineer - QA"),
    ]
    with store.session() as conn:
        store.save_market_catalog(conn, jobs, personal_fingerprints=set())
    app = FastAPI()
    app.include_router(catalog.router)
    with TestClient(app) as client:
        captured = client.get("/api/catalog/jobs?view=all").json()
        assert captured["total"] == len(jobs)
        for key, count in (("remote_india", 2), ("remote_worldwide", 1),
                           ("remote_unknown", 1), ("remote_us", 1)):
            result = client.get("/api/catalog/jobs", params={"view": "all", "location": key}).json()
            assert result["total"] == count, key
            assert all(job["market_label"] == market.MARKETS[key] for job in result["jobs"])
        worldwide = next(job for job in captured["jobs"] if job["market"] == "remote_worldwide")
        detail = client.get("/api/catalog/jobs/" + worldwide["id"]).json()["job"]
        assert any("India" in reason for reason in detail["match_reasons"])
        selected = client.get("/api/catalog/jobs?view=for_you").json()
        assert selected["total"] == 4
        assert {job["title"] for job in selected["jobs"]} == {
            "SDE I", "Backend Engineer", "Applied AI Engineer", "Agentic AI Developer",
        }
