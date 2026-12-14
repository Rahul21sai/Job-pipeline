from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from jobfinder import agent_team, collection, config, leads, outreach, store, tracker
from jobfinder.discover.base import JobPosting
from jobfinder.web import app


PATH = "/api/agent/team"
HEADERS = {"Origin": "http://localhost", "X-RoleTrail": "local"}
JOB = JobPosting("greenhouse:example", "Example", "Backend Engineer", "India",
                 "https://boards.greenhouse.io/example/jobs/175", board_posting_id="175",
                 description="Build Python and SQL applications.")
MASTER = "Candidate Example\nExperience\nBackend Engineer\n- Built Python services."


@pytest.fixture
def browser(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    return TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))


def dispatch(client, agent, *, job=None, key=None):
    payload = {"agent": agent, "request_id": str(key or uuid4()), "job": job}
    return client.post(PATH + "/run", json=payload, headers=HEADERS)


def test_empty_workspace_permissions_and_receipts(browser):
    data = browser.get(PATH).json()
    assert set(s["id"] for s in data["agents"]) == set(agent_team.SPECIALISTS)
    assert data["recommended"] == "boards"
    assert data["history"] == []
    for agent in agent_team.SPECIALISTS:
        assert dispatch(browser, agent).json()["status"] == "blocked"

    request_id = str(uuid4())
    body = {"agent": "manager", "request_id": request_id}
    assert browser.post(PATH + "/run", json=body).status_code == 403
    assert browser.post(PATH + "/run", json=body, headers={**HEADERS, "Origin": "https://foreign.test"}).status_code == 403
    assert browser.post(PATH + "/run", json={**body, "send": True}, headers=HEADERS).status_code == 422
    first = dispatch(browser, "manager", key=request_id).json()
    assert (first["requested_by"], first["agent"], first["status"]) == ("manager", "boards", "blocked")
    assert dispatch(browser, "manager", key=request_id).json() == first
    assert dispatch(browser, "social", key=request_id).status_code == 409


def test_social_collection_is_scoped_and_non_destructive(browser, monkeypatch):
    collection.configure("boards", True, now=10)
    collection.configure("telegram", True, now=10)
    seen = []
    run_due = collection.run_due

    def collect(source, value, cursor):
        seen.append(source)
        return collection.Batch("partial" if source == "boards" else "ok")

    monkeypatch.setattr(collection, "run_due", lambda *, sources: run_due(sources=sources, collector=collect))
    social = dispatch(browser, "social").json()
    assert social["status"] == "completed" and "telegram: ok" in social["summary"]
    assert seen == ["telegram"]
    board = dispatch(browser, "manager").json()
    assert (board["agent"], board["status"]) == ("boards", "review")
    assert seen == ["telegram", "boards"]
    assert "boards: partial" in board["summary"]
    with store.session() as conn:
        leads.add_signal(conn, kind="social", title="Hiring", url="https://example.com/signal")
    reviewed = dispatch(browser, "manager").json()
    assert reviewed["agent"] == "social"
    assert "social: 1" in reviewed["summary"]
    assert reviewed["href"] == "/leads#signals"
    with store.session() as conn:
        assert conn.execute("SELECT reviewed FROM research_signals").fetchone()[0] == 0


def test_manager_routes_vacancy_through_real_studio_and_application_review(browser):
    previous = replace(JOB, url="https://boards.greenhouse.io/example/jobs/201", board_posting_id="201")
    with store.session() as conn:
        store.upsert_job(conn, JOB)
        store.upsert_job(conn, previous)
    browser.post("/api/resume/versions", headers=HEADERS, json={
        "job": previous.fingerprint, "master": MASTER, "jd": JOB.description,
    }).raise_for_status()
    job = JOB.fingerprint
    response = dispatch(browser, "manager", job=job).json()
    assert response["agent"] == "resume" and response["status"] == "review"
    assert "draft is ready" in response["summary"]
    with store.session() as conn:
        version = conn.execute("SELECT id FROM resume_versions WHERE job_key=?", (job,)).fetchone()[0]
    review = dispatch(browser, "manager", job=job).json()
    assert review["summary"] == f"Résumé version {version} awaits your review and approval."
    assert review["href"].endswith("#review")
    assert "approve" in dispatch(browser, "apply", job=job).json()["summary"]
    browser.post(f"/api/resume/versions/{version}/approve", headers=HEADERS, json={"reviewed": True}).raise_for_status()
    response = dispatch(browser, "manager", job=job).json()
    assert response["agent"] == "apply" and response["href"].startswith("/autofill?job=")
    assert "Add the contact fields" in response["summary"]
    for channel in ("email", "linkedin"):
        brief = dispatch(browser, channel, job=job).json()
        assert brief["href"].startswith(f"/outreach?channel={channel}&job=")
        assert "Backend Engineer at Example" in brief["summary"]
    with store.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM outreach_log").fetchone()[0] == 0


def test_application_email_handoff_requires_employer_instructions_and_approval(browser):
    job = replace(JOB, description=JOB.description + "\nSend your resume to hiring@example.test.")
    with store.session() as conn:
        store.upsert_job(conn, job)
    response = browser.post("/api/resume/versions", headers=HEADERS, json={
        "job": job.fingerprint, "master": MASTER, "jd": job.description,
    })
    version = response.json()["id"]
    assert dispatch(browser, "apply", job=job.fingerprint).json()["href"].startswith("/resume?")
    browser.post(f"/api/resume/versions/{version}/approve", headers=HEADERS, json={"reviewed": True}).raise_for_status()
    receipt = dispatch(browser, "manager", job=job.fingerprint).json()
    assert receipt["href"].endswith("#email-application")
    assert "advertised recipient" in receipt["summary"]
    assert "@" not in receipt["summary"]
    with store.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0] == 0


def test_prior_correspondence_uses_selected_vacancy_and_channel(browser):
    with store.session() as conn:
        store.upsert_job(conn, JOB)
        record = outreach.record(conn, catalog_key=JOB.fingerprint, channel="LinkedIn connection")
        outreach.update(conn, record, "Sent by me")
    assert "Previous LinkedIn connection entry: Sent by me" in dispatch(browser, "linkedin", job=JOB.fingerprint).json()["summary"]
    assert "Previous" not in dispatch(browser, "email", job=JOB.fingerprint).json()["summary"]


def test_manager_reports_due_followup_for_sent_application(browser):
    with tracker.session(write=True) as conn:
        job_id = store.upsert_job(conn, JOB)[0]
        record = tracker.add_discovered(conn, job_id)
        tracker.record_sent(conn, record, at="2025-02-01T10:30Z", channel="careers_page", source="none")
        tracker.action(conn, record, "schedule", "2025-02-06")
    receipt = dispatch(browser, "manager", job=JOB.fingerprint).json()
    assert receipt["agent"] == "follow_up" and receipt["status"] == "review"
    assert receipt["href"] == f"/tracker?id={record}#record"
    assert "follow-up is due (2025-02-06)" in receipt["summary"]


def test_replayed_requests_do_not_dispatch_twice(browser, monkeypatch):
    entered, release = Event(), Event()
    calls = []

    def pause(*args):
        calls.append(args[0])
        entered.set()
        assert release.wait(10)
        return "review", "Finished the check.", "/collection"

    monkeypatch.setattr(agent_team, "_dispatch", pause)
    key = str(uuid4())
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(dispatch, browser, "manager", key=key)
        try:
            assert entered.wait(10)
            assert dispatch(browser, "manager", key=key).json()["status"] == "running"
        finally:
            release.set()
        assert pending.result().json()["status"] == "review"
    assert dispatch(browser, "manager", key=key).json()["status"] == "review"
    assert calls == ["boards"]
    with store.session() as conn:
        conn.execute("UPDATE agent_team_runs SET status='running'")
    recovered = dispatch(browser, "manager", key=key).json()
    assert recovered["status"] == "review" and "interrupted" in recovered["summary"]
    assert calls == ["boards"]
