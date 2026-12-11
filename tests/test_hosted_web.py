"""HTTP work is awaited, and its receipts survive a new application client."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from jobfinder import config, hosted_tasks, store, web


@pytest.fixture
def receipt_db(tmp_path, monkeypatch):
    path = tmp_path / "receipts.db"

    @contextmanager
    def session(*args, **kwargs):
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    monkeypatch.setattr(store, "session", session)


@pytest.fixture
def hosted_client(receipt_db, monkeypatch):
    for name, value in {
        "JF_HOSTED": "1", "JF_AUTH_MODE": "vercel", "VERCEL": "1",
        "JF_VERCEL_PROTECTION": "all", "JF_ALLOWED_ORIGINS": "https://roletrail.test",
        "TURSO_DATABASE_URL": "libsql://fixture.invalid", "TURSO_AUTH_TOKEN": "fixture-token",
        "CRON_SECRET": "fixture-cron-secret-with-at-least-32-characters",
    }.items():
        monkeypatch.setenv(name, value)

    def no_worker():
        pytest.fail("Hosted app started a permanent worker")

    monkeypatch.setattr(web.collection, "start_worker", no_worker)
    with TestClient(web.app, base_url="https://roletrail.test") as client:
        yield client


def test_task_claim_is_atomic_and_survives_process_state(receipt_db):
    with ThreadPoolExecutor(max_workers=2) as pool:
        owners = list(pool.map(lambda _: hosted_tasks.claim("find"), range(2)))
    assert sum(owner is not None for owner in owners) == 1
    owner = next(owner for owner in owners if owner)
    with hosted_tasks.owner_scope(owner):
        hosted_tasks.update("find", state="done", found=3, new=3)
    web._TASKS.clear()
    assert hosted_tasks.read("find")["new"] == 3


def test_interrupted_claim_can_be_replaced_but_old_owner_cannot_write(receipt_db, monkeypatch):
    now = 1000
    monkeypatch.setattr(hosted_tasks.time, "time", lambda: now)
    old_owner = hosted_tasks.claim("tailor")
    now += 601
    assert hosted_tasks.read("tailor")["state"] == "error"
    new_owner = hosted_tasks.claim("tailor")
    with hosted_tasks.owner_scope(old_owner):
        hosted_tasks.update("tailor", state="done", application_id=99)
    assert hosted_tasks.read("tailor")["state"] == "running"
    with hosted_tasks.owner_scope(new_owner):
        hosted_tasks.update("tailor", state="done", application_id=100)
    assert hosted_tasks.read("tailor")["application_id"] == 100


def test_find_waits_for_completed_scan_and_persists_receipt(hosted_client, monkeypatch):
    from jobfinder import hosted_collection

    observed = []

    def scan():
        observed.append("completed")
        return {"state": "done", "found": 5, "unique": 4, "new": 3, "notes": []}

    monkeypatch.setattr(hosted_collection, "run_scan", scan)
    response = hosted_client.post("/api/find", headers={"Origin": "https://roletrail.test"})
    assert response.status_code == 200
    assert response.json()["completed"] is True
    assert observed == ["completed"]
    web._TASKS.clear()
    with TestClient(web.app, base_url="https://roletrail.test") as second:
        assert second.get("/api/task/find").json()["new"] == 3


def test_failed_scan_is_not_reported_as_completed(hosted_client, monkeypatch):
    from jobfinder import hosted_collection

    def failed():
        raise RuntimeError("private provider credential must not be reflected")

    monkeypatch.setattr(hosted_collection, "run_scan", failed)
    response = hosted_client.post("/api/find")
    assert response.status_code == 503
    receipt = hosted_client.get("/api/task/find").json()
    assert receipt["state"] == "error"
    assert "credential" not in receipt["error"]


def test_cron_requires_its_own_secret(hosted_client, monkeypatch):
    from jobfinder import hosted_collection

    called = []
    monkeypatch.setattr(hosted_collection, "run_scan", lambda: called.append(True) or {"state": "done"})
    assert hosted_client.get("/api/cron/collect").status_code == 401
    assert hosted_client.get("/api/cron/collect", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert called == []
    response = hosted_client.get("/api/cron/collect", headers={
        "Authorization": "Bearer " + config.env("CRON_SECRET")})
    assert response.status_code == 200
    assert called == [True]


def test_hosted_missing_storage_fails_closed(hosted_client, monkeypatch):
    monkeypatch.delenv("TURSO_AUTH_TOKEN")
    assert hosted_client.get("/api/status").status_code == 503
    assert hosted_client.get("/api/health").status_code == 503


def test_health_uses_durable_database(hosted_client):
    response = hosted_client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["storage"] == "libsql"


def test_vercel_system_origin_is_exact_and_does_not_trust_other_projects(hosted_client, monkeypatch):
    monkeypatch.delenv("JF_ALLOWED_ORIGINS")
    monkeypatch.setenv("VERCEL_URL", "roletrail.test")
    assert hosted_client.get("/api/health").status_code == 200
    assert hosted_client.get("/api/health", headers={"Host": "someone-else.vercel.app"}).status_code == 400


@pytest.mark.parametrize("value", ["1", "true", "yes", " true "])
def test_hosted_mode_spellings_all_keep_the_access_gate(hosted_client, monkeypatch, value):
    monkeypatch.setenv("JF_HOSTED", value)
    monkeypatch.delenv("JF_VERCEL_PROTECTION")
    assert hosted_client.get("/api/health").status_code == 503


def test_legacy_tailoring_does_not_claim_to_start_without_hosted_compiler(hosted_client):
    response = hosted_client.post("/api/tailor", data={"company": "Example", "role": "Engineer"})
    assert response.status_code == 422
    assert response.json()["href"] == "/resume"
    assert hosted_client.get("/api/task/tailor").json() == {"state": "idle"}
