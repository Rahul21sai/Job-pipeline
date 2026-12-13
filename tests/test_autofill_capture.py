"""Only explicit, reviewed public capture data may become a job."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jobfinder import config, store
from jobfinder.web import app

ORIGIN = "http://127.0.0.1:8765"
HEADERS = {"Origin": ORIGIN, "X-RoleTrail": "local"}
URL = "https://job-boards.greenhouse.io/fern/jobs/431"
FIELDS = {"title": "Backend Engineer", "company": "Fern", "url": URL}


@pytest.fixture
def client(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "capture.db")
    return TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 41234))


def test_capture_requires_owner_and_explicit_local_request(client):
    assert 'id="capture"' in client.get("/autofill").text
    for headers in ({}, {"Origin": ORIGIN}, {**HEADERS, "Origin": "https://elsewhere.test"}):
        assert client.post("/api/autofill/capture", headers=headers, json={"capture": FIELDS}).status_code == 403
    response = client.post("/api/autofill/capture", headers=HEADERS,
                           json={"capture": dict(FIELDS, extra="private")})
    assert response.status_code == 422


@pytest.mark.parametrize("url", ["https://localhost/x", "https://127.0.0.1/job",
                                 "http://example.test/jobs", "https://example.test/job?token=private",
                                 "https://user@example.test/job", "javascript:invalid",
                                 "https://example.test/job#private"])
def test_rejects_unusable_links(client, url):
    response = client.post("/api/autofill/capture", headers=HEADERS, json={"capture": dict(FIELDS, url=url)})
    assert response.status_code == 422
    assert client.get("/api/research").json()["signal_count"] == 0


def test_distinct_links_resolve_to_one_job_and_contact_data_stays_private(client):
    def capture(url):
        response = client.post("/api/autofill/capture", headers=HEADERS, json={"capture": dict(FIELDS, url=url)})
        response.raise_for_status()
        return response.json()

    def confirm(lead, verified):
        data = dict(FIELDS, location="Bengaluru", requirements="Python and Java", confirmed=verified)
        return client.post(f"/api/research/signals/{lead['id']}/opening", headers=HEADERS, json=data)

    manual = capture("https://careers.example.test/123")
    assert manual["added"] and not manual["posting_id"]
    first = capture(URL)
    assert first["posting_id"] == "431" and first["posting_url"] == URL
    assert capture(URL) == {**first, "added": False}
    assert confirm(first, False).status_code == 422
    assert client.get("/api/catalog/jobs?view=all").json()["total"] == 0
    new = confirm(first, True).json()
    assert new["added"]
    alias = capture("https://boards.greenhouse.io/fern/jobs/431")
    assert confirm(alias, True).json() == {**new, "added": False}
    assert client.get("/api/catalog/jobs?view=all").json()["total"] == 1
    with store.session() as conn:
        assert conn.execute("SELECT count(*) FROM research_catalog_links").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM applications").fetchone()[0] == 0
