"""Offline tracker acceptance tests. Run in an unconfigured local checkout with pytest.

Use synthetic records and FastAPI's in-process client. The sender is a stub.
These are permanent V1 regression checks.
"""

from contextlib import closing
import hashlib
import io
import json
import socket
import time

from fastapi.testclient import TestClient
from pypdf import PdfReader
import pytest

from jobfinder import (
    config, connector_vault, market, monitor, monitor_delivery,
    monitor_state as state, priority_prepare, store, tracker, watch,
)
from jobfinder.discover.base import posting_url_alias
from jobfinder.web import app

SOURCE = monitor.Source("greenhouse:example", "Example", 60)
ORIGIN = "http://localhost"
HEADERS = {"Origin": ORIGIN, "X-RoleTrail": "local"}
TRACKER = {**HEADERS, "X-RoleTrail": "tracker"}
MASTER = "Alex Example\nExperience\n- Built Kafka consumers.\n- Developed Java APIs for two years."
CITY = "Bengaluru, India"
TITLE = "Software Engineer I"


def listing(ident, now, location=CITY):
    return {
        "id": ident, "title": TITLE, "location": {"name": location},
        "content": "Java and Kafka backend work. Minimum 1 year of experience. Kubernetes preferred.",
        "absolute_url": f"https://boards.greenhouse.io/example/jobs/{ident}",
        "first_published": watch._stamp(now - 12),
    }


@pytest.fixture
def journey(tmp_path, monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError("No network in a synthetic tracker test")

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket, "getaddrinfo", denied)
    monkeypatch.setattr(watch, "STATE", tmp_path / "watch.db")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "jobs.db")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DEFAULT_MASTER_TEX", str(tmp_path / "absent.tex"))
    monkeypatch.setattr(connector_vault, "directory", lambda: tmp_path / "accounts")
    monkeypatch.setattr(priority_prepare, "MASTER", tmp_path / "master.txt")
    priority_prepare.MASTER.write_text(MASTER, encoding="utf-8")
    private = tmp_path / "private"
    private.mkdir()
    (private / "search-profile.json").write_text(json.dumps({
        "target_titles": ["Software Engineer"], "locations": ["Bengaluru", "Remote"],
        "years_experience_start": "2022-01-01", "skills": ["Java", "Kafka"],
    }), encoding="utf-8")
    accepted = []
    monkeypatch.setattr(monitor_delivery, "deliver",
                        lambda body: accepted.append(body) or monitor_delivery.Delivery("accepted"))
    start = int(time.time()) - 600
    initial = listing(10, start)
    career = listing(12, start + 60)
    with closing(state.connect()) as db:
        state.start(db, monitor.Settings((SOURCE,), "telegram", True), start)

        def poll(offset, *extra):
            def fetch(source, raw):
                return watch.snapshot(source.board, get=lambda _: {"jobs": [initial, *extra]}, capture=raw)
            now = start + offset
            obs = monitor.poll(SOURCE, True, fetch=fetch, clock=lambda: now)
            assert not obs.failed and obs.raw is not None and monitor.prepare_observation(SOURCE, obs)
            return state.dispatch(db, now + 1, market.load_evidence(), clock=lambda: now + 1)

        assert poll(0) is None and not accepted
        with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 40004)) as client:
            yield client, poll, career, accepted


def record(client, app_id, pdf=None):
    return client.post(f"/api/tracker/{app_id}/sent", headers=TRACKER, data={
        "at": "2026-01-01T12:00:00Z", "channel": "careers_page",
        "source": "upload" if pdf else "none", "receipt": "fixture-123",
    }, files={"pdf": ("example.pdf", pdf, "application/pdf")} if pdf else None)


def track(client, key):
    response = client.post("/api/tracker/from-catalog", headers=TRACKER, data={"catalog_key": key})
    response.raise_for_status()
    return response.json()["id"]


def track_manually(client, role, suffix):
    link = role["absolute_url"] + suffix
    assert posting_url_alias(link) == posting_url_alias(role["absolute_url"])
    response = client.post("/api/tracker/add", headers=TRACKER,
                           data={"company": "Example", "role": TITLE, "posting": link})
    response.raise_for_status()
    initial = response.json()["id"]
    assert record(client, initial).status_code == 200
    return initial


def test_reviewed_pdf_is_preserved_once(journey):
    client, poll, role, accepted = journey
    assert poll(60, role) == "accepted"
    assert poll(120, role) is None and len(accepted) == 1
    with store.session() as conn:
        [draft] = conn.execute("SELECT * FROM resume_versions").fetchall()
        assert not draft["approved_at"] and "Kubernetes" not in draft["draft"]
        assert all(line in MASTER.splitlines() for line in draft["draft"].splitlines() if line)
    base = f"/api/resume/versions/{draft['id']}"
    assert client.get(base + "/download/pdf").status_code == 409
    assert client.post(base + "/approve", headers=HEADERS, json={"reviewed": False}).status_code == 422
    assert client.post(base + "/approve", headers=HEADERS, json={"reviewed": True}).status_code == 200
    pdf = client.get(base + "/download/pdf").content
    reader = PdfReader(io.BytesIO(pdf))
    assert len(reader.pages) == 1 and reader.pages[0].extract_text().split() == draft["draft"].split()
    app_id = track(client, draft["job_key"])
    assert record(client, app_id, pdf).status_code == 200
    assert record(client, app_id, pdf).status_code == 400
    assert client.get(f"/api/tracker/{app_id}/resume").content == pdf
    with tracker.session() as conn:
        assert tracker.row(conn, app_id)["resume_sha256"] == hashlib.sha256(pdf).hexdigest()
        assert tracker.dashboard(conn)["counts"]["sent"] == 1
    assert client.get("/api/catalog/jobs?view=for_you").json()["total"] == 0


@pytest.mark.parametrize("suffix", ["", "?gh_src=fixture", "?utm_source=job_digest"])
def test_manual_then_catalog_reuses_application(journey, suffix):
    client, poll, role, _ = journey
    manual = track_manually(client, role, suffix)
    poll(60, role)
    [job] = client.get("/api/catalog/jobs?view=all").json()["jobs"]
    linked = track(client, job["id"])
    repeat = record(client, linked)
    with tracker.session() as conn:
        total = tracker.dashboard(conn)["counts"]["sent"]
    assert (linked, repeat.status_code, total) == (manual, 400, 1)


def test_submitted_manual_role_stays_out_of_new_opportunities(journey):
    client, poll, role, accepted = journey
    track_manually(client, role, "")
    poll(60, role)
    personal = client.get("/api/catalog/jobs?view=for_you").json()["total"]
    assert (personal, len(accepted)) == (0, 0)


def test_tracker_preserves_the_location_at_submission(journey):
    client, poll, role, _ = journey
    poll(60, role)
    [job] = client.get("/api/catalog/jobs?view=all").json()["jobs"]
    ident = track(client, job["id"])
    assert record(client, ident).status_code == 200
    with tracker.session() as conn:
        assert tracker.row(conn, ident)["location"] == CITY
    poll(120, {**role, "location": {"name": "Hyderabad, India"}})
    with tracker.session() as conn:
        assert tracker.row(conn, ident)["location"] == CITY
