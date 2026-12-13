"""HTTP contract for the owner-only review, including privacy across catalog routes."""

from contextlib import contextmanager
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jobfinder import catalog, config, job_insights, store, watch, work_inbox
from jobfinder import resume_workspace as studio
from jobfinder.discover.base import JobPosting
from jobfinder.web import app


BASE = "/api/catalog/jobs"
JD = "Required: Three years operating Kafka in production. Preferred: Python."
QUOTE = "Operated Kafka in production for three years at Project Juniper."
CONTACT = "Fictional Rowan"


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.delenv("JF_HOSTED", raising=False)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.db")
    monkeypatch.setattr(watch, "STATE", tmp_path / "watch.db")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    jobs = [
        JobPosting("greenhouse:example", "Example Co", title, "Bengaluru",
                   f"https://job-boards.greenhouse.io/example/jobs/{pid}", JD,
                   board_posting_id=pid, req_id=f"ENG-{pid}")
        for pid, title in [("701", "Backend Engineer"), ("702", "Platform Engineer")]
    ]
    with store.session() as conn:
        for job in jobs:
            store.upsert_job(conn, job)
        work_inbox._prepare(conn)
        conn.execute("""INSERT INTO relationship_contacts(name, company, title, profile, stage, due, updated, version)
            VALUES(?, 'Example Co', 'Backend Engineer', 'PRIVATE_PROFILE', 'Saved', '', '', 1)""", (CONTACT,))
    draft = studio._prepare(studio.Prepare(job=jobs[0].fingerprint, jd=JD,
                            master=f"Example Applicant\ncontact@example.test\n- {QUOTE}\n- Private unrelated detail."))
    studio._approve(draft["id"], True)
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 41000))
    return client, jobs[0], jobs[1], draft["id"]


def test_review_is_read_only_and_bound_to_one_vacancy(workspace, monkeypatch):
    client, first, second, version = workspace
    session = store.session

    @contextmanager
    def read_only():
        with session() as conn:
            conn.execute("PRAGMA query_only=ON")
            yield conn

    monkeypatch.setattr(store, "session", read_only)
    response = client.get(f"{BASE}/{first.fingerprint}/review")
    assert response.status_code == 200
    assert "no-store" in response.headers["Cache-Control"]
    assert response.headers["Cross-Origin-Resource-Policy"] == "same-origin"
    result = response.json()
    assert result["job_id"] == first.fingerprint
    assert result["review"]["version"] == version
    assert result["availability"]["state"] == "unknown"
    required, optional = result["review"]["requirements"]
    assert required["status"] == "supported" and required["evidence"] == "- " + QUOTE
    assert optional["kind"] == "preferred" and optional["status"] == "missing"
    referral = result["referral"]
    assert referral["url"] == first.url and referral["requisition"] == first.req_id
    assert referral["contact"] == CONTACT and referral["achievement"] == QUOTE
    for private in ("contact@example.test", "Private unrelated detail", "PRIVATE_PROFILE"):
        assert private not in response.text

    # Same employer and identical description, different requisition.
    other = client.get(f"{BASE}/{second.fingerprint}/review")
    assert other.json()["review"]["state"] == "missing"
    assert other.json()["referral"]["requisition"] == second.req_id
    assert QUOTE not in other.text
    assert not watch.STATE.exists()


def test_bulk_and_ordinary_detail_never_include_review_material(workspace):
    client, job, _, _ = workspace
    endpoint = f"{BASE}/{job.fingerprint}"
    assert QUOTE in client.get(endpoint + "/review").text
    for path in (BASE + "?view=all", BASE + "?view=for_you", endpoint):
        response = client.get(path)
        assert response.status_code == 200
        assert QUOTE not in response.text and CONTACT not in response.text
        assert "PRIVATE_PROFILE" not in response.text
        assert "review" not in response.json() and "referral" not in response.json()


@pytest.mark.parametrize("change", ["catalog", "monitor", "withdrawn"])
def test_change_withdraws_private_evidence_and_referral_example(workspace, monkeypatch, change):
    client, job, _, _ = workspace
    endpoint = f"{BASE}/{job.fingerprint}/review"
    assert QUOTE in client.get(endpoint).text
    if change == "monitor":
        # Monitor can detect an edit before the catalog description is refreshed.
        now = int(time.time())
        with store.session() as conn:
            conn.execute("UPDATE resume_versions SET created_at=?", (watch._stamp(now - 60),))
        snapshot = dict(live=1, deadline=None, url=job.url, title=job.title, last_ok=now,
                        seconds=60, failures=0, enabled=1, missing=0, kind="edited", detected=now)
        monkeypatch.setattr(job_insights, "_snapshot", lambda *_: snapshot)
    else:
        with store.session() as conn:
            if change == "catalog":
                conn.execute("UPDATE jobs SET description='Required: Python.' WHERE fingerprint=?",
                             (job.fingerprint,))
            else:
                conn.execute("UPDATE jobs SET status='withdrawn' WHERE fingerprint=?", (job.fingerprint,))
    response = client.get(endpoint)
    data = response.json()
    assert data["availability"]["review_required"] is True
    assert data["review"]["state"] == "stale"
    assert data["review"]["requirements"]
    assert all(row["evidence"] is None for row in data["review"]["requirements"])
    assert not data["referral"]["achievement"] and QUOTE not in response.text


def test_missing_posting_is_not_a_review(workspace):
    client, *_ = workspace
    response = client.get(f"{BASE}/missing/review")
    assert response.status_code == 404
    assert "no-store" in response.headers["Cache-Control"]
    assert CONTACT not in response.text and QUOTE not in response.text


@pytest.mark.parametrize("boundary", ["remote", "cross_origin", "unprotected_hosted", "no_owner"])
def test_owner_boundary_precedes_private_reads(monkeypatch, boundary):
    def forbidden(*args, **kwargs):
        pytest.fail("Unauthorized review reached the private database")

    monkeypatch.setattr(store, "session", forbidden)
    monkeypatch.delenv("JF_HOSTED", raising=False)
    address = "192.0.2.4" if boundary == "remote" else "127.0.0.1"
    origin = "http://localhost"
    target = app
    if boundary in {"unprotected_hosted", "no_owner"}:
        monkeypatch.setenv("JF_HOSTED", "1")
        monkeypatch.delenv("JF_VERCEL_PROTECTION", raising=False)
        origin = "https://roletrail.example"
        monkeypatch.setenv("JF_ALLOWED_ORIGINS", origin)
        if boundary == "no_owner":
            # Verify the router's owner dependency without the platform middleware.
            target = FastAPI()
            target.include_router(catalog.router)
    client = TestClient(target, base_url=origin, client=(address, 41000))
    response = client.get(f"{BASE}/missing/review", headers={
        "Origin": "https://elsewhere.example" if boundary == "cross_origin" else origin,
        "X-Vercel-Authenticated-User-Email": "owner@example.test",
    })
    assert response.status_code == (503 if boundary == "unprotected_hosted" else 403)
