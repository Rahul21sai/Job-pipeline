"""The hosted UI describes the collector it actually runs, without local polling."""

from contextlib import contextmanager
import sqlite3

from fastapi.testclient import TestClient
import pytest

from jobfinder import agent_team, collection, hosted_collection, store, workflow_agent
from jobfinder.web import app


ORIGIN = "https://roletrail.example"
HEADERS = {"Origin": ORIGIN, "X-RoleTrail": "local"}


@pytest.fixture
def hosted(monkeypatch):
    for key, value in {
        "JF_HOSTED": "1", "JF_AUTH_MODE": "vercel", "VERCEL": "1",
        "JF_VERCEL_PROTECTION": "all", "JF_ALLOWED_ORIGINS": ORIGIN,
        "TURSO_DATABASE_URL": "libsql://fixture.invalid", "TURSO_AUTH_TOKEN": "fixture-only",
    }.items():
        monkeypatch.setenv(key, value)
    return TestClient(app, base_url=ORIGIN, headers=HEADERS)


def forbidden(*args, **kwargs):
    pytest.fail("Hosted collection reached the local worker or its schedule")


def test_hosted_collection_reads_real_receipt_and_has_no_local_schedule_editor(hosted, monkeypatch):
    receipt = {"state": "partial", "run_id": 12, "sources": [
        {"source": "greenhouse:hackerrank", "state": "ok", "received": 30, "error": ""},
        {"source": "ashby:g2", "state": "failed", "received": 0, "error": "Public board request timed out"},
    ]}
    monkeypatch.setattr(hosted_collection, "status", lambda: receipt)
    monkeypatch.setattr(collection, "status", forbidden)
    result = hosted.get("/api/collection")
    assert result.status_code == 200
    data = result.json()
    assert data["mode"] == "hosted"
    assert data["latest_run"] == receipt
    assert {item["company"] for item in data["boards"]} == {"HackerRank", "Observe.AI", "G2"}
    assert data["schedule"] == {"cron": "30 1 * * *", "timezone": "UTC", "managed_by": "deployment"}
    page = hosted.get("/collection")
    assert page.status_code == 200
    assert "01:30 UTC" in page.text and "Account intake is manual" in page.text
    assert "Check employer boards now" in page.text
    assert 'id="editor"' not in page.text and 'id="interval"' not in page.text
    assert "while your computer is running" not in page.text


@pytest.mark.parametrize("source", ["boards", "gmail", "telegram", "x", "instagram"])
def test_hosted_schedule_mutations_never_write_fake_polling_configuration(hosted, monkeypatch, source):
    monkeypatch.setattr(collection, "configure", forbidden)
    response = hosted.post("/api/collection/" + source, json={
        "enabled": True, "interval_minutes": 15, "value": "backend",
    })
    assert response.status_code == 422
    assert "managed by the deployment" in response.json()["detail"]


def test_hosted_manager_does_not_read_local_schedule_and_describes_actual_scope(hosted, monkeypatch):
    monkeypatch.setattr(collection, "status", forbidden)
    monkeypatch.setattr(workflow_agent, "_state", lambda job: {
        "queues": [{"id": "research", "count": 0}], "vacancy": None,
    })
    cards, recommended, _ = agent_team._plan(None)
    by_id = {card["id"]: card for card in cards}
    assert recommended == "boards"
    assert by_id["boards"]["status"] == "ready"
    assert all(name in by_id["boards"]["detail"] for name in ("HackerRank", "Observe.AI", "G2"))
    assert by_id["boards"]["action"] == "Check employer boards"
    assert by_id["social"]["status"] == "needs_input"
    assert "does not poll" in by_id["social"]["detail"]


@pytest.mark.parametrize(("scan_state", "expected"), [
    ("ok", "completed"), ("partial", "review"), ("failed", "failed"),
    ("interrupted", "failed"), ("busy", "review"),
])
def test_hosted_agent_uses_bounded_collector_and_preserves_incomplete_outcomes(hosted, monkeypatch, scan_state, expected):
    calls = []

    def scan():
        calls.append("bounded")
        return {"scan_state": scan_state, "sources": [
            {"source": "greenhouse:hackerrank", "state": "ok"},
        ]}

    monkeypatch.setattr(hosted_collection, "run_scan", scan)
    monkeypatch.setattr(collection, "run_due", forbidden)
    result = agent_team._collect("boards", {"href": "/collection"})
    assert result[0] == expected
    assert calls == ["bounded"]
    if scan_state != "ok":
        assert result[2] == "/collection"


def test_hosted_social_specialist_reviews_existing_links_without_polling(hosted, monkeypatch):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE research_signals(kind TEXT, reviewed INTEGER)")
    db.executemany("INSERT INTO research_signals VALUES(?,?)", [("social", 0), ("social", 0)])

    @contextmanager
    def session():
        yield db

    monkeypatch.setattr(store, "session", session)
    monkeypatch.setattr(collection, "run_due", forbidden)
    card = agent_team._source_card("social", [], 2)
    assert card["status"] == "ready" and card["action"] == "Review research"
    result = agent_team._collect("social", card)
    assert result == ("review", "Unverified leads by source type — social: 2.", "/leads#signals")
    assert db.execute("SELECT SUM(reviewed) FROM research_signals").fetchone()[0] == 0
    db.close()
