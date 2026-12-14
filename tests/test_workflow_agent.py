"""Exercise workflow decisions against RoleTrail's actual local state."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from jobfinder import autofill, collection, config, leads, private_pack, store, tracker, workflow_agent
from jobfinder.discover.base import JobPosting
from jobfinder.web import app


HEADERS = {"Origin": "http://localhost", "X-RoleTrail": "local"}
PATH = "/api/agent"
MASTER = "Fictional Candidate\nExperience\nBackend Engineer\n- Built Python services."
JD = "Build SQL and Python services for an engineering team."
BOARD_ID = "11223344-5566-7788-99aa-bbccddeeff00"
JOB = JobPosting("ashby:acme", "Acme", "Software Engineer", "Bengaluru",
                 "https://jobs.ashbyhq.com/acme/" + BOARD_ID, board_posting_id=BOARD_ID)


def import_snapshot():
    with store.session() as conn:
        private_pack.opening_rows(conn, [(2, {
            "company": JOB.company, "title": JOB.title, "location": JOB.location,
            "official_url": "https://www.ycombinator.com/companies/acme/jobs/abc123-software-engineer",
            "posting_id": "abc123", "source_seen_at": "2026-06-05", "requirements": JD,
            "application_url": JOB.url,
        })])


def client(**settings):
    return TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000), **settings)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "pilot.db")
    return client()


def state(browser, job=None):
    response = browser.get(PATH + "/state", params={"job": job} if job else {})
    response.raise_for_status()
    return response.json()


def command(browser, job=None, headers=HEADERS, **payload):
    if job:
        payload["job"] = job
    response = browser.post(PATH + "/command", json=payload, headers=headers)
    response.raise_for_status()
    return response.json()


def save_job(job=JOB):
    with store.session() as conn:
        return store.upsert_job(conn, job)[0]


def test_explicit_start_is_idempotent_and_resumes_across_alias_merge(workspace):
    import_snapshot()
    captured, = workspace.get("/api/catalog/jobs?view=all").json()["jobs"]
    old_key = captured["id"]
    empty = state(workspace, old_key)
    assert empty["next"]["id"] == "start"
    assert not empty["vacancy"]["saved"]
    assert command(workspace, old_key, text="Start working on this job")["result"]["confirm_command"] == "start"
    assert command(workspace, old_key, text="Don't start working on this job")["vacancy"]["run"] is None
    assert not state(workspace, old_key)["vacancy"]["saved"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: command(client(), old_key, command="start", confirmed=True), range(2)))
    start = outcomes[0]["vacancy"]["run"]
    assert start == outcomes[1]["vacancy"]["run"]
    assert outcomes[0]["next"]["id"] == "draft_resume"

    save_job()
    current = state(client(), JOB.fingerprint)["vacancy"]
    assert current["job_id"] == JOB.fingerprint and current["saved"] and current["run"] == start
    assert state(client(), old_key)["vacancy"] == current
    global_state = state(client())
    assert global_state["vacancy"] is None and global_state["next"]["id"] == "resume"
    assert [entry["job_id"] for entry in global_state["recent"]] == [JOB.fingerprint]
    assert command(client(), command="start", confirmed=True)["result"]["message"] == "Select a vacancy first."
    assert command(client(), text="Resume my last job")["result"]["confirm_command"] == "resume"
    resumed = command(client(), command="resume", confirmed=True)["vacancy"]["run"]
    assert resumed["started_at"] == start["started_at"] and resumed["last_command"] == "resume"
    with store.session() as conn:
        assert [row[0] for row in conn.execute("SELECT job_key FROM workflow_runs")] == [JOB.fingerprint]
        assert conn.execute("SELECT count(*) FROM catalog_bookmarks").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM applications").fetchone()[0] == 0


def test_draft_approval_packet_and_real_tracker_state(workspace):
    job = replace(JOB, description=JD)
    job_id = save_job(job)
    key = job.fingerprint
    command(workspace, key, command="start", confirmed=True)
    prompt = command(workspace, key, text="Draft my résumé")
    assert prompt["result"]["confirm_command"] == "draft_resume"
    assert prompt["vacancy"]["resume_versions"] == 0
    missing = command(workspace, key, command="draft_resume", confirmed=True)
    assert "master résumé" in missing["result"]["message"]
    assert missing["result"]["href"].startswith("/resume?job=")
    assert missing["vacancy"]["resume_versions"] == 0

    other = JobPosting("greenhouse:test", "Test Company", "Engineer",
                       url="https://boards.greenhouse.io/test/jobs/4242", board_posting_id="4242")
    save_job(other)
    workspace.post("/api/resume/versions", headers=HEADERS,
                   json={"job": other.fingerprint, "master": MASTER, "jd": JD}).raise_for_status()
    with ThreadPoolExecutor(max_workers=2) as pool:
        drafts = list(pool.map(lambda _: command(client(), key, command="draft_resume", confirmed=True), range(2)))
    for draft in drafts:
        assert draft["vacancy"]["resume_versions"] == 1
        assert draft["vacancy"]["approved_resume_version"] is None
        assert draft["next"]["id"] == "prepare"
    version = drafts[0]["vacancy"]["latest_resume_version"]
    data = workspace.get(f"/api/resume/versions/{version}").json()
    assert data["master"] == MASTER and data["jd"] == JD
    workspace.post(f"/api/resume/versions/{version}/approve", headers=HEADERS, json={"reviewed": True}).raise_for_status()
    approved = state(workspace, key)
    assert approved["next"]["id"] == "autofill"
    assert approved["vacancy"]["approved_resume_version"] == version
    workspace.post("/api/autofill/profile", headers=HEADERS,
                   json={"values": {"first": "Fictional"}}).raise_for_status()
    workspace.post("/api/autofill/packet", headers=HEADERS, json={"job": key}).raise_for_status()
    with tracker.session(write=True) as conn:
        assert conn.execute("SELECT count(*) FROM applications").fetchone()[0] == 0
        record = tracker.add_discovered(conn, job_id)
    prepared = state(workspace, key)
    assert prepared["vacancy"]["packet_prepared_at"]
    assert prepared["vacancy"]["tracker_stage"] == "prepared" and not prepared["vacancy"]["applied"]
    assert prepared["next"]["id"] == "log"
    assert prepared["next"]["label"] == "Record a submitted application"
    assert prepared["next"]["href"] == f"/tracker?id={record}#record"
    with tracker.session(write=True) as conn:
        tracker.record_sent(conn, record, at="2026-06-07T12:30Z", channel="careers_page", source="none")
        tracker.action(conn, record, "schedule", "2026-06-08")
    sent = state(workspace, key)
    assert sent["vacancy"]["applied"] and sent["vacancy"]["tracker_stage"] == "applied"
    assert sent["vacancy"]["follow_up_at"] == "2026-06-08"
    assert sent["next"]["id"] == "follow_up"


def test_packet_expiry_and_newer_approval_require_fresh_handoff(workspace):
    job = replace(JOB, description=JD)
    save_job(job)
    key = job.fingerprint
    command(workspace, key, command="start", confirmed=True)
    endpoint = "/api/resume/versions"
    version = workspace.post(endpoint, headers=HEADERS, json={
        "job": key, "master": MASTER, "jd": JD,
    }).json()["id"]
    workspace.post(f"{endpoint}/{version}/approve", headers=HEADERS, json={"reviewed": True}).raise_for_status()
    with store.session() as conn:
        autofill.update_profile(conn, {"first": "Example"})
        autofill.prepare_packet(conn, key)
    assert state(workspace, key)["vacancy"]["packet_recent"]
    newer = workspace.post(endpoint, headers=HEADERS, json={
        "job": key, "master": MASTER + "\n- Tested Python services.", "jd": JD, "base_id": version,
    }).json()["id"]
    workspace.post(f"{endpoint}/{newer}/approve", headers=HEADERS, json={"reviewed": True}).raise_for_status()
    assert state(workspace, key)["next"]["id"] == "autofill"
    now = datetime.now(timezone.utc)
    with store.session() as conn:
        # Keep the receipt for history even after the extension can no longer use it.
        approved = now - timedelta(hours=1)
        conn.execute("UPDATE resume_versions SET approved_at=? WHERE id=?", (approved.isoformat(), newer))
        autofill.prepare_packet(conn, key, now=now - timedelta(milliseconds=autofill.PACKET_TTL_MS))
    expired = state(workspace, key)
    assert expired["vacancy"]["packet_prepared_at"] and not expired["vacancy"]["packet_recent"]
    assert expired["next"]["id"] == "autofill" and not expired["vacancy"]["applied"]
    with store.session() as conn:
        autofill.prepare_packet(conn, key)
        conn.execute("UPDATE jobs SET location=? WHERE fingerprint=?", ("Singapore", key))
    changed = state(workspace, key)
    assert not changed["vacancy"]["packet_recent"] and changed["vacancy"]["posting_changed"]
    assert changed["next"]["id"] == "prepare" and "posting changed" in changed["next"]["detail"]
    page = workspace.get("/autofill", params={"job": key})
    assert "posting changed" in page.text and "Download approved PDF" not in page.text


def test_collect_command_opens_supported_scan_page(workspace, monkeypatch):
    assert command(workspace, command="collect")["result"]["href"] == "/workbench#findBtn"
    monkeypatch.setattr(workflow_agent, "is_hosted", lambda: True)
    assert command(workspace, command="collect")["result"]["href"] == "/collection"


def test_queues_and_guarded_inputs(workspace):
    key = JOB.fingerprint
    save_job()
    with store.session() as conn:
        leads.prepare(conn)
        conn.execute(
            "INSERT INTO research_signals(kind,title,url,source,first_seen) VALUES(?,?,?,?,?)",
            ("other", "Hiring news", "https://example.test/news", "fixture", store.now()),
        )
    before = state(workspace)
    queues = {row["id"]: row for row in before["queues"]}
    assert queues["research"]["count"] == 1
    assert before["next"]["id"] == "research"
    assert command(workspace, text="Configure collection")["result"]["href"] == "/collection"
    assert command(workspace, text="Open autofill", job=key)["result"]["href"].startswith("/autofill?job=")
    assert workspace.get(PATH + "/state", params={"job": "unknown"}).status_code == 404
    payload = {"command": "start", "confirmed": True, "job": key}
    assert workspace.post(PATH + "/command", json=payload).status_code == 403
    assert workspace.post(PATH + "/command", json=payload, headers={"Origin": "http://example.test"}).status_code == 403
    assert workspace.post(PATH + "/command", json={"text": "start", "confirmed": True},
                          headers=HEADERS).status_code == 422
    assert workspace.post(PATH + "/command", json={"text": "x" * 5000}, headers=HEADERS).status_code == 413
    assert TestClient(app, base_url="http://localhost", client=("192.0.2.1", 50000)).get(
        PATH + "/state"
    ).status_code == 403
    assert not state(workspace, key)["vacancy"]["saved"]


def test_connector_and_export_requests_return_links_without_side_effects(workspace, monkeypatch):
    def unavailable(*args, **kwargs):
        pytest.fail("A navigation request must not open the connector or generate an export.")

    monkeypatch.setattr(tracker, "export", unavailable)
    monkeypatch.setattr("jobfinder.connector_setup._body", unavailable)
    links = {
        "Connect Gmail": "/settings/connections#gmail",
        "Connect Telegram": "/settings/connections#telegram",
        "Connect WhatsApp": "/settings/connections#whatsapp",
        "Connect X": "/connections#links",
        "Connect Instagram": "/settings/connections#instagram",
        "Connect Notion": "/settings/connections#notion",
        "Import LinkedIn links": "/connections#linkedin",
        "Export Excel": "/api/tracker/export.xlsx",
        "Search preferences": "/profile",
    }
    before = state(workspace)
    for text, href in links.items():
        for _ in range(2):
            result = command(workspace, text=text)["result"]
            assert result["href"] == href and "confirm_command" not in result
        if text != "Export Excel":
            assert workspace.get(href).status_code == 200
    assert command(workspace, command="connect_x")["result"]["href"] == links["Connect X"]
    assert not command(workspace, text="Connect Gmail and export Excel")["result"]["href"]
    assert state(workspace) == before
    with store.session() as conn:
        for table in ("workflow_runs", "catalog_bookmarks", "applications"):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_collection_counts_use_the_agent_snapshot(workspace, monkeypatch):
    collection.configure("boards", True)
    collection.configure("telegram", False)
    connect = sqlite3.connect
    calls = []

    def count_connections(*args, **kwargs):
        calls.append(args[0])
        return connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", count_connections)
    queues = {item["id"]: item for item in state(workspace)["queues"]}
    assert queues["collection"]["count"] == 1
    assert calls == [str(config.DB_PATH)]
