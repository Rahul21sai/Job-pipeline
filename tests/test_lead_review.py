"""Only explicitly reviewed employer postings enter the catalog from research."""
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from jobfinder import config, leads, private_pack, store
from jobfinder.discover.base import JobPosting
from jobfinder.web import app


POST = "https://x.com/i/web/status/456"
JOB = "https://job-boards.greenhouse.io/example/jobs/12345"
HEADERS = {"X-RoleTrail": "local"}
PATH = "/api/research/signals/1/opening"
FORM = dict(company="Example", title="Backend Engineer", location="Bengaluru",
            requirements="Python", url=JOB, confirmed=True)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "leads.db")
    with store.session() as conn:
        leads.add_signal(conn, kind="social", url=POST, title="Hiring", source="Telegram")
    with TestClient(app, base_url="http://localhost") as client:
        yield client


def save(client, **changes):
    return client.post(PATH, headers=HEADERS, json={**FORM, **changes})


def test_approval_and_replay_keep_identity_and_evidence(client):
    assert client.get("/api/catalog/jobs?view=all").json()["total"] == 0
    first = save(client, url=JOB.replace("job-boards", "boards") + "?utm_source=private").json()
    assert first["added"]
    assert save(client, requirements="Changed").json() == {**first, "added": False}
    job = client.get("/api/catalog/jobs/" + first["catalog_id"]).json()["job"]
    assert job["status"] == "imported" and job["requirements"] == "Python"
    assert job["posting_id"] == "12345" and job["url"] == JOB
    assert client.get("/api/catalog/jobs?view=all").json()["total"] == 1
    lead = next(x for x in client.get("/api/research").json()["signals"] if x["url"] == POST)
    assert lead["reviewed"] and lead["source"] == "Telegram"
    assert [entry["catalog_id"] for entry in lead["catalog_links"]] == [job["id"]]
    with store.session() as conn:
        for table in ("jobs", "applications", "catalog_bookmarks"):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_two_sources_preserve_existing_email_lead_and_distinct_jobs(client):
    with store.session() as conn:
        leads.add_signal(conn, kind="other", url=JOB, title="Mail alert", source="Gmail")
    assert save(client).json()["added"]
    wrong = client.post(PATH.replace("/1/", "/2/"), headers=HEADERS,
                        json={**FORM, "url": JOB.replace("12345", "12346")})
    assert wrong.status_code == 409
    second = client.post(PATH.replace("/1/", "/2/"), headers=HEADERS, json=FORM)
    assert not second.json()["added"]
    assert save(client, url=JOB.replace("12345", "12346")).json()["added"]
    assert save(client, url=JOB.replace("example", "another")).json()["added"]
    assert client.get("/api/catalog/jobs?view=all").json()["total"] == 3
    email = next(x for x in client.get("/api/research").json()["signals"] if x["url"] == JOB)
    assert email["title"] == "Mail alert" and email["source"] == "Gmail"
    assert email["employer_url"] == JOB and len(email["openings"]) == 1


def test_existing_employer_capture_and_conflicting_details(client):
    job = JobPosting("greenhouse:example", "Example", "Backend Engineer", "Bengaluru", JOB)
    with store.session() as conn:
        store.upsert_job(conn, job)
        store.save_market_catalog(conn, [job], personal_fingerprints={job.fingerprint})
    assert save(client, company="Mismatch").status_code == 409
    assert save(client, title="Sales Manager").status_code == 409
    assert save(client).json() == {"added": False, "catalog_id": job.fingerprint}
    assert client.get("/api/catalog/jobs?view=all").json()["total"] == 1


def test_shared_workday_employers_keep_distinct_requisition_ids(client):
    host = "https://priceline.wd1.myworkdayjobs.com"
    path = "/job/India/Engineer_R5947"
    priceline = host + "/Priceline" + path
    holding = host + "/BookingHoldings" + path
    assert leads._posting(priceline)[1:] == ("workday:priceline", "R5947")
    assert leads._posting(holding)[1:] == ("workday:priceline.bookingholdings", "R5947")
    first = save(client, url=priceline, company="Priceline").json()
    other = save(client, url=host + "/en-US/BookingHoldings" + path, company="Booking Holdings").json()
    assert first["added"] and other["added"] and first["catalog_id"] != other["catalog_id"]
    assert save(client, url=holding, company="Booking Holdings").json() == {**other, "added": False}
    assert save(client, url=holding, company="Priceline").status_code == 409
    assert save(client, url=host + "/Unknown" + path).status_code == 422
    assert save(client, url=holding.replace(".wd1.", ".wd3.")).status_code == 422
    assert client.get("/api/catalog/jobs?view=all").json()["total"] == 2


def test_conflicting_import_id_is_protected(client):
    with store.session() as conn:
        private_pack.opening_rows(conn, [(1, dict(FORM, official_url=JOB, posting_id="12346",
                                                   source_seen_at="2026-01-01"))])
    assert save(client).status_code == 409
    assert client.get("/api/catalog/jobs?view=all").json()["total"] == 1
    assert client.get("/api/research").json()["signals"][-1]["reviewed"] == 0


@pytest.mark.parametrize("url", [
    "https://jobs.ashbyhq.com/example/11223344-4556-4321-0223-012345abcdef/application",
    "https://jobs.lever.co/example/11223344-4556-4321-0223-012345abcdef/apply",
    "https://tenant.wd1.myworkdayjobs.com/en-US/External/job/India/Engineer_R1234",
    "https://www.amazon.jobs/en/jobs/123456/engineer",
])
def test_specific_employer_routes(client, url):
    assert save(client, url=url + "?token=secret").json()["added"]
    listing = client.get("/api/catalog/jobs?view=all").json()["jobs"][0]
    assert urlsplit(listing["url"]).hostname == urlsplit(url).hostname
    assert "secret" not in listing["url"] and listing["posting_id"]


@pytest.mark.parametrize("url", [
    POST, "https://job-boards.greenhouse.io/example/jobs/", "https://www.linkedin.com/jobs/view/12345/",
    "https://tenant.wd1.myworkdayjobs.com/Ext/job/India/Engineer", "https://jobs.ashbyhq.com/example/all",
    "https://job-boards.greenhouse.io.fake/example/jobs/1234", JOB.replace("https:", "http:"),
    JOB.replace("https://", "https://name:pass@"),
])
def test_unsupported_or_private_link(client, url):
    assert save(client, url=url).status_code == 422
    assert client.get("/api/catalog/jobs?view=all").json()["total"] == 0


def test_permission_validation_and_stale_leads(client):
    assert client.post(PATH, json=FORM).status_code == 403
    assert client.post(PATH, headers={**HEADERS, "Origin": "https://elsewhere.test"},
                       json=FORM).status_code == 403
    assert client.post(PATH.replace("/1/", "/404/"), json=FORM, headers=HEADERS).status_code == 404
    for invalid in ({"confirmed": False}, {"confirmed": "yes"}, {"location": " "},
                    {"title": ""}, {"company": "fake@example.test"}):
        assert save(client, **invalid).status_code == 422
    assert client.get("/api/research").json()["signals"][0]["reviewed"] == 0
    assert client.get("/api/catalog/jobs?view=all").json()["total"] == 0
