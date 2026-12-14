"""A source account, schedule, captured job, reviewed PDF and actual submission."""

import io
from time import time
from urllib.parse import parse_qs, quote, urlsplit

from fastapi.testclient import TestClient
from pypdf import PdfReader

from jobfinder import collection, config, connector_vault, inbox_sources, store
from jobfinder.web import app


def test_owner_workflow_survives_source_replay(tmp_path, monkeypatch, offline_x_search):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "pilot.db")
    monkeypatch.setattr(connector_vault, "directory", lambda: tmp_path / "accounts")
    origin = "http://127.0.0.1:8765"
    client = TestClient(app, base_url=origin, client=("127.0.0.1", 50111))
    headers = {"Origin": origin, "X-RoleTrail": "local"}
    post = "https://jobs.ashbyhq.com/acme/45580770-66df-44c2-9a68-143eff3d5d77"
    token = "fictional-testing-value"
    query = "software engineer"
    requests = []

    def provider(name, method, url, **kwargs):
        assert method == "GET" and url == inbox_sources.X_SEARCH
        assert kwargs["headers"]["Authorization"] == "Bearer " + token
        requests.append(kwargs["params"]["query"])
        if requests[-1] == "hiring":
            return {"meta": {"result_count": 0}}
        return {"data": [{"id": "1234", "entities": {"urls": [{"expanded_url": post}]}}],
                "meta": {"result_count": 1}}

    monkeypatch.setattr(inbox_sources, "request", provider)
    def submit(path, payload):
        response = client.post(path, json=payload, headers=headers)
        response.raise_for_status()
        return response.json()

    account = "/api/connector-setup/x"
    assert submit(account + "/save", {"fields": {"token": token}})["configured"]
    assert submit(account + "/verify", {})["verification"] == "verified"
    assert requests == ["hiring"] and collection.status()["runs"] == []
    submit("/api/collection/x", {"enabled": True, "interval_minutes": 15, "value": query})
    first_check = int(time()) + 1
    for moment in (first_check, first_check + 900):
        assert collection.run_due(clock=lambda: moment)["x"] == "ok"
    assert requests == ["hiring", query, query]
    assert [r["added"] for r in collection.status()["runs"]] == [0, 2]
    assert client.get("/api/catalog/jobs?view=all").json()["total"] == 0
    with store.session() as db:
        signal = db.execute("SELECT id FROM research_signals WHERE url=?", (post,)).fetchone()[0]

    job = submit(f"/api/research/signals/{signal}/opening",
                 {"confirmed": True, "url": post, "company": "Acme", "title": "Backend Engineer",
                  "location": "Bengaluru", "requirements": "Python and SQL."})["catalog_id"]
    vacancy = client.get("/api/catalog/jobs/" + quote(job, safe="")).json()["job"]
    assert vacancy["id"] == job
    version = submit("/api/resume/versions",
                     {"job": job, "master": "Morgan Example\n- Wrote services in Python.",
                      "jd": "Python and SQL."})
    assert version["missing"] == ["SQL"]
    root = f"/api/resume/versions/{version['id']}"
    submit(root + "/approve", {"reviewed": True})
    pdf = client.get(root + "/download/pdf")
    assert len(PdfReader(io.BytesIO(pdf.content)).pages) == 1

    # Navigating to the handoff also leaves the ledger untouched.
    assert "Open or create tracking record" in client.get("/tracker", params={"catalog_key": job}).text
    with store.session() as db:
        assert db.execute("SELECT COUNT(*) FROM applications").fetchone()[0] == 0
    tracker = {"Origin": origin, "X-RoleTrail": "tracker"}
    track = client.post("/api/tracker/from-catalog", data={"catalog_key": job}, headers=tracker)
    track.raise_for_status()
    ident = track.json()["id"]
    assert client.post("/api/tracker/from-catalog", data={"catalog_key": job}, headers=tracker).json()["id"] == ident
    with store.session() as db:
        assert not db.execute("SELECT applied_at FROM applications WHERE id=?", (ident,)).fetchone()[0]
    sent = client.post(f"/api/tracker/{ident}/sent", headers=tracker,
                       data={"at": "2026-01-02T10:00:00Z", "channel": "careers_page", "source": "none"})
    sent.raise_for_status()
    with store.session() as db:
        date, = db.execute("SELECT applied_at FROM applications WHERE id=?", (ident,)).fetchone()
        assert date.startswith("2026-01-02")
    assert requests == ["hiring", query, query]


def test_google_callback_navigation_exception_is_narrow():
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50700))
    origin = "http://127.0.0.1"
    grant = client.post("/api/connector-setup/gmail/authorize", json={"fields": {
        "client_id": "012345.apps.googleusercontent.com", "client_secret": "fictional-desktop-secret"
    }}, headers={"Origin": origin, "X-RoleTrail": "local"})
    grant.raise_for_status()
    params = parse_qs(urlsplit(grant.json()["authorization_url"]).query)
    assert params["redirect_uri"] == [origin]
    path = "/?code=fictional&state=" + params["state"][0]
    navigation = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
    response = client.get(path, headers=navigation)
    assert response.status_code == 200 and response.headers["Referrer-Policy"] == "no-referrer"
    for url, headers in ((path, {"Sec-Fetch-Dest": "iframe"}), (path, {"Sec-Fetch-Mode": "cors"}),
                         (path, {"Origin": "https://unrelated.example"}), ("/api/connector-setup", {}), ("/", {})):
        assert client.get(url, headers={**navigation, **headers}).status_code == 403
