from datetime import datetime, timezone
import json

import pytest
from fastapi.testclient import TestClient

from jobfinder import autofill, config, store
from jobfinder.discover.base import JobPosting
from jobfinder.web import app

UUID = "dc6faa2a-4693-4d8e-bd00-ac988e8920e4"
ORIGIN = {"Origin": "http://localhost"}
PROFILE = {
    "first": "  Aarav ", "last": "Example", "email": "fixture@example.com",
    "phone": "+91 98765 43210", "linkedin": "https://www.linkedin.com/in/example",
    "github": "https://github.com/example", "portfolio": "https://example.com/work",
    "city": "Bengaluru",
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "autofill.db")
    return TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))


def add_job(source, url, job_id="", **fields):
    opening = JobPosting(source, "Fixture Employer", "Software Engineer", "Bengaluru",
                         url, board_posting_id=job_id, **fields)
    with store.session() as conn:
        tracker_key, _ = store.upsert_job(conn, opening)
    return opening.fingerprint, tracker_key


def test_profile_only_uses_confirmed_fields_and_clears_them(client):
    endpoint = "/api/autofill/profile"
    original = client.get(endpoint)
    assert original.headers["cache-control"] == "no-store"
    assert original.json()["values"] == dict.fromkeys(autofill.FIELD_LIMITS, "")
    saved = client.post(endpoint, json={"values": PROFILE}, headers=ORIGIN)
    assert saved.status_code == 200
    expected = {**PROFILE, "first": "Aarav", "full": ""}
    assert saved.json()["values"] == expected
    assert client.get(endpoint).json()["values"] == expected
    assert client.post(endpoint, json={"values": {"phone": ""}}, headers=ORIGIN).json() == {
        "values": {**expected, "phone": ""}
    }


@pytest.mark.parametrize(("field", "value"), [
    ("work_authorization", "private test value"), ("email", "private test value"),
    ("first", "private\ntest value"), ("phone", 12345), ("first", "a" * 101),
    ("github", "https://fake-github.example.com/private-test"),
    ("linkedin", "https://www.linkedin.com/jobs/view/12345"),
    ("portfolio", "https://example.com/?token=private-test"),
    ("last", "\u202eprivate test value"),
])
def test_validation_is_atomic_and_errors_do_not_echo_private_values(client, field, value):
    endpoint = "/api/autofill/profile"
    client.post(endpoint, json={"values": {"city": "Pune"}}, headers=ORIGIN)
    blocked = client.post(endpoint, json={"values": {"city": "Delhi", field: value}}, headers=ORIGIN)
    assert blocked.status_code == 422
    assert str(value) not in blocked.text
    assert blocked.headers["cache-control"] == "no-store"
    assert client.get(endpoint).json()["values"]["city"] == "Pune"


def test_autofill_origin_and_method_guards(client, monkeypatch):
    monkeypatch.setenv("JF_ALLOWED_ORIGINS", "https://owner.example")
    proxy = TestClient(app, base_url="https://owner.example", client=("127.0.0.1", 50000))
    remote_peer = TestClient(app, base_url="http://localhost", client=("192.0.2.1", 50000))
    for participant in (proxy, remote_peer):
        assert participant.get("/api/autofill/profile").status_code == 403
        for path in ["/api/autofill/profile", "/api/autofill/packet"]:
            assert participant.post(path, json={}, headers={
                "Origin": str(participant.base_url)
            }).status_code == 403
    for path in ["/api/autofill/profile", "/api/autofill/packet"]:
        assert client.get(path, headers={"Origin": "https://elsewhere.example"}).status_code == 403
        assert client.post(path, json={}).status_code == 403
        assert client.post(path, json={}, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert client.post(path, content="", headers=ORIGIN).status_code == 415
        assert client.post(path, json={}, headers={"Host": "elsewhere.example"}).status_code == 400


@pytest.mark.parametrize(("source", "host", "path", "target"), [
    ("ashby", "jobs.ashbyhq.com", f"/example/{UUID}?utm_source=list", f"/example/{UUID}/application"),
    ("ashby", "jobs.ashbyhq.com", f"/example/{UUID}/application", f"/example/{UUID}/application"),
    ("lever", "jobs.lever.co", f"/example/{UUID}/", f"/example/{UUID}/apply"),
    ("lever", "jobs.eu.lever.co", f"/example/{UUID}/apply", f"/example/{UUID}/apply"),
    *(("greenhouse", host, "/example/jobs/123?gh_src=tracked", "/example/jobs/123") for host in (
        "boards.greenhouse.io", "boards.eu.greenhouse.io",
        "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io",
    )),
])
def test_packet_exact_destination_all_supported_hosts(client, source, host, path, target):
    job_id, tracker_key = add_job(f"{source}:example", f"https://{host}{path}",
                                  "123" if source == "greenhouse" else UUID)
    client.post("/api/autofill/profile", json={"values": PROFILE}, headers=ORIGIN)
    with store.session() as conn:
        application_id = store.record_application(
            conn, job_id=tracker_key, company="Fixture Employer", role="Software Engineer"
        )
        before = dict(conn.execute("SELECT * FROM applications WHERE id=?", (application_id,)).fetchone())
    response = client.post("/api/autofill/packet", json={"job": job_id}, headers=ORIGIN)
    result = response.json()
    assert response.status_code == 200, result
    assert response.headers["cache-control"] == "no-store"
    assert result["schema"] == autofill.SCHEMA
    assert result["target"] == f"https://{host}{target}"
    assert result["job"] == {"id": job_id, "title": "Software Engineer", "company": "Fixture Employer"}
    assert result["values"] == {**PROFILE, "first": "Aarav", "full": ""}
    remaining = result["expires_at"] - int(datetime.now(timezone.utc).timestamp() * 1000)
    assert 590_000 < remaining <= 600_000
    with store.session() as conn:
        assert before == dict(conn.execute("SELECT * FROM applications").fetchone())
        receipt = autofill.prepared_receipt(conn, job_id)
        assert receipt["job"] == job_id and receipt["prepared_at"]
        assert "example.com" not in json.dumps(receipt)


@pytest.mark.parametrize(("source", "url", "posting_id"), [
    ("workday:visa", "https://visa.wd5.myworkdayjobs.com/Visa/job/India/Engineer_R123", "R123"),
    ("ashby:example", f"https://jobs.ashbyhq.com/fake/{UUID}", UUID),
    ("ashby:example", f"https://jobs.ashbyhq.com:443/example/{UUID}", UUID),
    ("ashby:example", f"https://jobs.ashbyhq.com.example.com/example/{UUID}", UUID),
    ("ashby:example", f"https://jobs.ashbyhq.com/example/{UUID}?jobId=example", UUID),
    ("ashby:example", f"https://jobs.ashbyhq.com/example/{UUID}#form", UUID),
    ("ashby:example", f"https://jobs.ashbyhq.com/example/{UUID}", "different"),
    ("manual", f"https://jobs.ashbyhq.com/example/{UUID}", UUID),
])
def test_manual_fallback_keeps_posting_without_private_fields(client, source, url, posting_id):
    job_id, _ = add_job(source, url, posting_id)
    client.post("/api/autofill/profile", json={"values": PROFILE}, headers=ORIGIN)
    response = client.post("/api/autofill/packet", json={"job": job_id}, headers=ORIGIN)
    assert response.status_code == 409
    assert set(response.json()) == {"reason", "posting_url"}
    assert response.json()["posting_url"] == url
    with store.session() as conn:
        assert autofill.prepared_receipt(conn, job_id) is None


@pytest.mark.parametrize(("state", "reason"), [
    ("closed", "closed or expired"), ("expired", "closed or expired"),
    ("archived", "closed or expired"), ("withdrawn", "closed or expired"),
    ("dated", "closed or expired"), ("rejected", "ruled out"), ("ambiguous", "identity check"),
])
def test_no_receipt_for_inactive_ineligible_or_ambiguous_vacancies(client, state, reason):
    url = f"https://jobs.ashbyhq.com/example/{UUID}"
    job_id, tracker_key = add_job("ashby:example", url, UUID)
    with store.session() as conn:
        if state == "dated":
            conn.execute("UPDATE jobs SET source_expires_at=1 WHERE id=?", (tracker_key,))
        elif state == "rejected":
            conn.execute("UPDATE jobs SET eligibility='rejected' WHERE id=?", (tracker_key,))
        elif state == "ambiguous":
            # Multiple native records claim precisely the same employer link.
            store.upsert_job(conn, JobPosting("ashby:example", "Fixture Employer", "Software Engineer",
                                             url=url, board_posting_id="conflicting-id"))
        else:
            store.set_job_status(conn, tracker_key, state)
        autofill.update_profile(conn, PROFILE)
    response = client.post("/api/autofill/packet", json={"job": job_id}, headers=ORIGIN)
    assert response.status_code == 409 and reason in response.json()["reason"]
    with store.session() as conn:
        assert autofill.prepared_receipt(conn, job_id) is None


def test_alias_packet_uses_canonical_trusted_source_and_upserts_receipt(client):
    url = f"https://jobs.ashbyhq.com/example/{UUID}"
    canonical, _ = add_job("ashby:example", url, UUID)
    # A publisher can be linked by its verified employer job URL, and its
    # publisher-side posting ID must never become the application requisition.
    alias = "secondary-fixture"
    with store.session() as conn:
        stamp = store.now()
        conn.execute("""INSERT INTO market_catalog
            (fingerprint, source, company, title, url, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (alias, "publisher", "Fixture Employer", "Software Engineer", url, stamp, stamp))
        autofill.update_profile(conn, PROFILE)
    with store.session() as conn:
        alias = autofill.catalog._catalog_id(alias)
        assert autofill.prepare_packet(conn, alias)["job"]["id"] == alias
        assert autofill.prepare_packet(conn, canonical)["job"]["id"] == canonical
        assert autofill.prepared_receipt(conn, alias) == autofill.prepared_receipt(conn, canonical)
        assert conn.execute("SELECT count(*) FROM autofill_prepared").fetchone()[0] == 1


def test_empty_profile_or_missing_job_does_not_prepare(client):
    job_id, _ = add_job("lever:example", f"https://jobs.lever.co/example/{UUID}", UUID)
    endpoint = "/api/autofill/packet"
    blocked = client.post(endpoint, json={"job": job_id}, headers=ORIGIN)
    assert blocked.status_code == 409
    assert blocked.json()["reason"].startswith("Save at least one")
    assert client.post(endpoint, json={"job": "missing"}, headers=ORIGIN).status_code == 404
    with store.session() as conn:
        assert autofill.prepared_receipt(conn, job_id) is None
