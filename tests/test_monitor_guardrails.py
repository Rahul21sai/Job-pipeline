"""Offline checks at the shared boundary between the priority watcher and monitor."""

from contextlib import closing
import sqlite3

import pytest

from jobfinder import monitor, monitor_state as state, watch

T = 1_795_000_000
SOURCE = monitor.Source("ashby:demo", "Demo", 120)
OTHER = monitor.Source("ashby:second", "Second", 120)


def posting(number, **changes):
    return {"id": str(number), "location": "Bengaluru", "title": "Software Engineer I",
            "jobUrl": f"https://jobs.ashbyhq.com/demo/{number}", **changes}


def poll(source, at, *jobs):
    def fetch(board, raw):
        return watch.snapshot(board.board, get=lambda _: {"jobs": list(jobs)}, capture=raw)
    return monitor.poll(source, False, fetch=fetch, clock=lambda: at)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(watch, "STATE", tmp_path / "priority.db")
    with closing(state.connect()) as conn:
        state.start(conn, monitor.Settings((SOURCE, OTHER), "telegram", False), T)
        assert not poll(SOURCE, T, posting(1)).failed
        assert not poll(OTHER, T).failed
        yield conn


@pytest.mark.parametrize("invalid", [
    {"location": {"name": "Bengaluru"}}, {"location": ["India"]},
    {"id": ["1"]}, {"id": True}, {"workplaceType": {"name": "Hybrid"}},
    {"title": "Engineer\ud800"}, {"location": "India\0Bengaluru"},
])
def test_malformed_listing_fails_only_its_poll_and_preserves_previous_snapshot(db, invalid):
    assert poll(SOURCE, T + 120, posting(2), posting(3, **invalid)).failed
    assert db.execute("SELECT last_ok FROM priority_boards WHERE board=?",
                      (SOURCE.board,)).fetchone()[0] == T
    assert [tuple(r) for r in db.execute("SELECT ident,live FROM priority_posts")] == [("id:1", 1)]
    # An absent location is a valid listing that waits for review without an alert.
    assert not poll(OTHER, T + 120, posting(4, location=None), posting(5)).failed
    row = state.reserve(db, T + 120)
    assert row["board"] == OTHER.board and row["ident"] == "id:5"
    assert state.reserve(db, T + 120) is None
    assert db.execute("SELECT state FROM priority_posts WHERE ident='id:4'").fetchone()[0] == "screened"


def reserve_one(db):
    assert not poll(SOURCE, T + 120, posting(2)).failed
    assert state.reserve(db, T + 120)["ident"] == "id:2"


def test_standalone_unsent_resolution_releases_monitor_reservation(db):
    reserve_one(db)
    watch._resolve(db, SOURCE.board, "id:2", False)
    assert db.execute("SELECT count(*) FROM monitor_receipts").fetchone()[0] == 0
    assert not poll(SOURCE, T + 240, posting(2)).failed
    assert state.reserve(db, T + 240)["ident"] == "id:2"


def test_standalone_accepted_resolution_completes_monitor_reservation(db, monkeypatch):
    reserve_one(db)
    monkeypatch.setattr(watch.time, "time", lambda: T + 125)
    watch._resolve(db, SOURCE.board, "id:2", True)
    assert db.execute("SELECT accepted_at FROM monitor_receipts").fetchone()[0] == T + 125
    assert not poll(SOURCE, T + 240, posting(2)).failed
    assert state.reserve(db, T + 240) is None


def test_failed_resolution_rolls_back_both_records(db):
    reserve_one(db)
    db.execute("""CREATE TRIGGER block_release BEFORE DELETE ON monitor_receipts
                  BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        watch._resolve(db, SOURCE.board, "id:2", False)
    assert db.execute("SELECT state FROM priority_posts WHERE ident='id:2'").fetchone()[0] == "uncertain"
    assert db.execute("SELECT accepted_at FROM monitor_receipts").fetchone()[0] is None


def test_hosted_resolution_leaves_local_receipts_alone(db, monkeypatch):
    reserve_one(db)
    monkeypatch.setenv("JF_HOSTED", "1")
    watch._resolve(db, SOURCE.board, "id:2", True)
    assert db.execute("SELECT accepted_at FROM monitor_receipts").fetchone()[0] is None


def legacy_scan(db, at, interval, rows):
    return watch._scan(db, SOURCE.board, SOURCE.company, at, interval,
                       lambda _: rows, False, True, None, {})


def test_daily_watch_handoff_keeps_claim_cooldown_and_recent_additions(db):
    # The old daily watcher stamps its claim and last success with the same clock.
    start = T + 120
    legacy_scan(db, start, watch.DAY, {})
    due = start + watch.DAY
    assert state.due_times(db)[SOURCE.board] == due
    with db:
        db.execute("INSERT INTO priority_limits VALUES (?,?)", (SOURCE.platform, due + 30))
    assert state.due_times(db)[SOURCE.board] == due + 30
    assert not poll(SOURCE, due + 1, posting(2)).failed
    assert db.execute("SELECT last_ok FROM priority_boards WHERE board=?",
                      (SOURCE.board,)).fetchone()[0] == start
    assert not poll(SOURCE, due + 31, posting(2, publishedAt=watch._stamp(due - 400)),
                    posting(3, publishedAt=watch._stamp(start - 100))).failed
    assert state.due_times(db)[SOURCE.board] == due + 31 + SOURCE.seconds
    assert state.reserve(db, due + 31)["ident"] == "id:2"
    assert state.reserve(db, due + 31) is None


@pytest.mark.parametrize("mode", ["legacy", "long_gap", "failed_claim"])
def test_handoff_does_not_relax_other_baselines_or_preempt_failed_claim(db, mode):
    start = T + 120
    legacy_scan(db, start, watch.DAY, {})
    due = start + watch.DAY + 1
    if mode == "legacy":
        legacy_scan(db, due, 900, {"id:2": ("Software Engineer I", "India",
                    "https://example.test/jobs/2", due - 100, None)})
    elif mode == "long_gap":
        assert not poll(SOURCE, start + 2 * watch.DAY + 1, posting(2)).failed
    else:
        assert poll(SOURCE, due, posting(2, location=["bad"])).failed
        assert not poll(SOURCE, due + 1, posting(2)).failed
        assert not db.execute("SELECT 1 FROM priority_posts WHERE ident='id:2'").fetchone()
        assert not poll(SOURCE, due + SOURCE.seconds, posting(2)).failed
    assert db.execute("SELECT state FROM priority_posts WHERE ident='id:2'").fetchone()[0] == "baseline"
