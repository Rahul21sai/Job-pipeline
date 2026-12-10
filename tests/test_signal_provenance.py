"""One reviewed research link retains every reporting channel across replays."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from jobfinder import collection, config, inbox_sources, leads, store

URL = "https://job-boards.greenhouse.io/example/jobs/10249"


def test_scheduled_and_manual_sources_share_one_reviewed_link(tmp_path, monkeypatch):
    db = tmp_path / "research.db"
    monkeypatch.setattr(config, "DB_PATH", db)
    board = FastAPI()
    board.include_router(leads.router)
    client = TestClient(board)
    signal = inbox_sources.Signal("Greenhouse", URL, "other")

    def tick(at, timestamp):
        monkeypatch.setattr(store, "now", lambda: timestamp)
        return collection.run_due(path=db, clock=lambda: at,
                                  collector=lambda *_: collection.Batch(signals=(signal,), received=1))

    collection.configure("gmail", True, 15, "Job alerts", path=db, now=100)
    assert tick(100, "2026-01-01T00:00:00+00:00") == {"gmail": "ok"}
    headers = {"X-RoleTrail": "local"}
    first = client.get("/api/research").json()["signals"][0]
    assert client.post(f"/api/research/review/{first['id']}", headers=headers).is_success
    collection.configure("telegram", True, 15, path=db, now=110)
    assert tick(110, "2026-01-01T01:00:00+00:00") == {"telegram": "ok"}
    payload = {"kind": "other", "title": "My copy", "url": URL + "?utm_source=manual"}
    assert client.post("/api/research/signals", headers=headers, json=payload).json() == {"added": False}
    assert tick(1010, "2026-01-03T01:00:00+00:00") == {"gmail": "ok", "telegram": "ok"}
    result = client.get("/api/research").json()
    assert result["signal_count"] == 1
    item, = result["signals"]
    assert item["reviewed"] and item["id"] == first["id"] and item["title"] == first["title"]
    assert item["first_seen"] == first["first_seen"]
    assert item["observations"] == [
        {"source": collection.PROVENANCE["gmail"],
         "first_seen": "2026-01-01T00:00:00+00:00", "last_seen": "2026-01-03T01:00:00+00:00"},
        {"source": "Saved by you",
         "first_seen": "2026-01-01T01:00:00+00:00", "last_seen": "2026-01-01T01:00:00+00:00"},
        {"source": collection.PROVENANCE["telegram"],
         "first_seen": "2026-01-01T01:00:00+00:00", "last_seen": "2026-01-03T01:00:00+00:00"},
    ]


def test_preupgrade_source_and_time_survive_replay(tmp_path, monkeypatch):
    db = tmp_path / "legacy.db"
    monkeypatch.setattr(config, "DB_PATH", db)
    then = "2025-11-21T01:00:00+00:00"
    now = "2026-01-01T01:00:00+00:00"
    with store.session() as conn:
        leads.prepare(conn)
        conn.execute("DROP TABLE research_signal_sources")
        conn.execute("INSERT INTO research_signals(kind,title,url,source,first_seen,reviewed) "
                     "VALUES ('other','Legacy',?,'Original channel',?,1)", (URL, then))
    result = leads.research()["signals"][0]
    assert result["observations"] == [{"source": "Original channel", "first_seen": then, "last_seen": then}]
    monkeypatch.setattr(store, "now", lambda: now)
    with store.session() as conn:
        assert not leads.add_signal(conn, kind="other", title="Replay", url=URL, source="Second channel")
        assert not leads.add_signal(conn, kind="other", title="Replay", url=URL, source="Original channel")
    item = leads.research()["signals"][0]
    assert item["reviewed"] and item["source"] == "Original channel"
    assert item["observations"] == [{"source": "Original channel", "first_seen": then, "last_seen": now},
                                    {"source": "Second channel", "first_seen": now, "last_seen": now}]
