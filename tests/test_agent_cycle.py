"""Evaluate a bounded manager cycle using a synthetic vacancy and collection responses."""

from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from jobfinder import collection, config, store
from jobfinder.discover.base import JobPosting
from jobfinder.web import app

PATH = "/api/agent/team/cycle"
ORIGIN = {"Origin": "http://localhost", "X-RoleTrail": "local"}


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "owner.db")
    posting = JobPosting("greenhouse:fern", "Fern Example", "Backend Engineer", "Bengaluru",
                         "https://boards.greenhouse.io/fern/jobs/17", board_posting_id="17",
                         description="Develop Python services.")
    with store.session() as conn:
        store.upsert_job(conn, posting)
        earlier = replace(posting, board_posting_id="15", url="https://boards.greenhouse.io/fern/jobs/15")
        store.upsert_job(conn, earlier)
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 40123))
    client.post("/api/resume/versions", headers=ORIGIN, json={
        "job": earlier.fingerprint, "master": "Casey Example\nExperience\n- Developed Python services.",
        "jd": earlier.description,
    }).raise_for_status()
    return client, posting.fingerprint


def test_cycle_replays_its_original_plan_and_stops_at_resume_review(workspace, monkeypatch):
    client, job = workspace
    collection.configure("boards", True, now=10)
    collection.configure("telegram", True, now=10)
    collected = []
    run_due = collection.run_due

    def collect(source, value, cursor):
        collected.append(source)
        return collection.Batch("ok")

    monkeypatch.setattr(collection, "run_due", lambda *, sources: run_due(sources=sources, collector=collect))
    body = {"job": job, "request_id": str(uuid4())}
    response = client.post(PATH, headers=ORIGIN, json=body)
    response.raise_for_status()
    result = response.json()
    assert [r["agent"] for r in result["steps"]] == ["boards", "social", "resume"]
    assert result["finished"] and result["steps"][-1]["status"] == "review"
    assert result["next_href"].startswith("/resume?job=")
    assert client.post(PATH, headers=ORIGIN, json=body).json() == result
    assert collected == ["boards", "telegram"]
    assert client.post(PATH, headers=ORIGIN, json={**body, "job": None}).status_code == 409
    with store.session() as conn:
        assert conn.execute("SELECT count(*) FROM applications").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM outreach_log").fetchone()[0] == 0


def test_empty_cycle_retains_result_and_rejects_foreign_origin(workspace):
    client, _ = workspace
    body = {"request_id": str(uuid4())}
    assert client.post(PATH, json=body).status_code == 403
    assert client.post(PATH, headers={"Origin": "https://other.example"}, json=body).status_code == 403
    first = client.post(PATH, headers=ORIGIN, json=body).json()
    assert first["finished"] and first["steps"] == [] and first["next_href"] == "/collection"
    collection.configure("boards", True, now=10)
    assert client.post(PATH, headers=ORIGIN, json=body).json() == first


def test_cycle_stops_on_partial_coverage_before_other_tools(workspace, monkeypatch):
    client, job = workspace
    collection.configure("boards", True, now=10)
    collection.configure("telegram", True, now=10)
    monkeypatch.setattr(collection, "run_due", lambda *, sources: {"boards": "partial"})
    first = client.post(PATH, headers=ORIGIN, json={"job": job, "request_id": str(uuid4())}).json()
    assert [r["agent"] for r in first["steps"]] == ["boards"]
    assert first["next_href"] == "/collection" and "partial" in first["stop_reason"]
