"""Local scheduler regressions, using a synthetic clock and offline board adapters."""

from datetime import datetime, timedelta, timezone
from threading import Event, current_thread
from types import SimpleNamespace

import pytest
import requests

from jobfinder import collection, config, connections, coverage, source_watch, workbench


@pytest.fixture
def local_schedule(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "data/jobfinder.db")
    collection.configure("boards", True, 60, now=100)
    return config.DB_PATH


@pytest.mark.parametrize("duration,next_due", [(800, 3700), (6 * 3600, 100 + 6 * 3600 + 300)])
def test_hourly_cadence_and_sleep_during_a_sweep(local_schedule, duration, next_due):
    now = 100

    def collect(*_):
        nonlocal now
        now += duration
        return collection.Batch("partial", received=80)

    assert collection.run_due(clock=lambda: now, collector=collect) == {"boards": "partial"}
    now = next_due - 1
    assert collection.run_due(clock=lambda: now, collector=collect) == {}
    now = next_due
    assert collection.run_due(clock=lambda: now, collector=collect) == {"boards": "partial"}


def test_stale_scheduler_releases_only_its_reserved_slot(local_schedule):
    with connections._run_lock(local_schedule, "collect-boards"):
        _, run_id = collection._claim(local_schedule, "boards", 100)
        assert workbench.reserve_scan(collection_run=run_id)
        # Even a long laptop suspend cannot make a live scan safe to overlap.
        assert workbench.reserve_scan(datetime.now(timezone.utc) + timedelta(hours=4)) is None
        assert collection.run_due(clock=lambda: 101, collector=lambda *_: collection.Batch()) == {}

    def after_crash(*_):
        assert workbench.reserve_scan()
        return collection.Batch()

    assert collection.run_due(clock=lambda: 102, collector=after_crash) == {"boards": "ok"}
    assert [r["state"] for r in collection.status()["runs"]] == ["ok", "interrupted"]
    with connections._run_lock(local_schedule, "collect-boards"):
        assert collection._claim(local_schedule, "boards", 3702)
    assert collection.run_due(clock=lambda: 3703) == {"boards": "busy"}


@pytest.mark.parametrize("page_first", [True, False])
def test_restart_during_page_import_releases_only_its_slot(local_schedule, monkeypatch, page_first):
    import jf

    def sweep(*args, **kwargs):
        return SimpleNamespace(notes=["a: 1 posting(s)"], postings=[1], new_count=1)

    monkeypatch.setattr(jf, "_sweep", sweep)
    monkeypatch.setattr("jobfinder.profile.load_profile", lambda: object())
    with source_watch.reservation() as acquired:
        assert acquired
        page_id = workbench.reserve_scan(page_import=True)
        assert page_id
        assert collection.run_due(clock=lambda: 100) == {"boards": "busy"}
        assert workbench.reserve_scan(datetime.now(timezone.utc) + timedelta(hours=4)) is None

    # Simulate OS process exit before finish_scan. Whether the scheduler or
    # page watcher restarts first, the next board tick can actually run.
    if page_first:
        with source_watch.reservation() as acquired:
            assert acquired
            assert collection.run_due(clock=lambda: 400) == {"boards": "ok"}
    else:
        assert collection.run_due(clock=lambda: 400) == {"boards": "ok"}
    with collection._open(local_schedule, read=True) as db:
        previous = db.execute("SELECT * FROM workbench_runs WHERE id=?", (page_id,)).fetchone()
        assert previous["scan_state"] == "interrupted" and previous["finished"]

    manual_id = workbench.reserve_scan()
    assert manual_id
    with source_watch.reservation() as acquired:
        assert acquired
        assert workbench.reserve_scan(page_import=True) is None
    assert collection.run_due(clock=lambda: 4000) == {"boards": "busy"}


def test_manual_targeted_verification_never_claims_the_page_worker_slot(local_schedule, monkeypatch):
    from jobfinder import resource_feeds

    monkeypatch.setattr(coverage, "load_profile", lambda: object())
    monkeypatch.setattr(coverage.discover, "employer_tasks", lambda *_: [])
    monkeypatch.setattr(resource_feeds, "due_feeds", lambda: [("page:verified", "Pages", lambda: [])])
    observed = []

    def observe(tasks, *_, **kwargs):
        with collection._open(local_schedule, read=True) as db:
            observed.append(workbench.page_import_active(db))
        return [], []

    monkeypatch.setattr(coverage.discover, "collect_tasks", observe)
    coverage.scan(targets=["page:verified"])
    with source_watch.reservation() as acquired:
        assert acquired
        coverage.scan(targets=["page:verified"], page_import=True)
    assert observed == [False, True]


def test_widespread_failure_one_targeted_recovery_without_moving_full_sweep(local_schedule, monkeypatch):
    import jf

    failed = [f"test:{n}" for n in range(6)]
    healthy = ["test:working", "test:limited", "test:blocked", "test:invalid"]
    calls = []
    tasks = [(key, lambda k=key: calls.append(k) or []) for key in failed + healthy]
    monkeypatch.setattr(coverage.discover, "employer_tasks", lambda *_: tasks)
    monkeypatch.setattr(coverage, "_employers", lambda rows: {k: k for k, _ in rows})
    monkeypatch.setattr("jobfinder.profile.load_profile", lambda: object())
    monkeypatch.setattr(coverage, "load_profile", lambda: object())
    monkeypatch.setattr("jobfinder.resource_feeds.feeds", lambda: [])

    def sweep(*_, source_runner, **kwargs):
        audit = coverage._Audit(coverage._employers(tasks), {})
        for key in failed:
            audit.observe(key, [], TimeoutError(), checked_at="old")
        audit.observe("test:working", [], None, checked_at="old")
        audit.observe("test:limited", [], RuntimeError("HTTP 429"), checked_at="old")
        audit.observe("test:blocked", [], requests.exceptions.SSLError("secret"), checked_at="old")
        audit.observe("test:invalid", [], ValueError(), checked_at="old")
        source_runner.keywords["on_checked"](audit.report())
        return SimpleNamespace(notes=["a: 1 posting(s)", "b failed: timeout"], postings=[1], new_count=1)

    monkeypatch.setattr(jf, "_sweep", sweep)
    assert collection.run_due(clock=lambda: 100) == {"boards": "partial"}
    initial = coverage._read()
    assert "secret" not in str(initial)
    assert collection.run_due(clock=lambda: 999) == {}
    assert not calls
    assert collection.run_due(clock=lambda: 1000) == {"boards": "ok"}
    assert collection.run_due(clock=lambda: 2000) == {}
    assert sorted(calls) == failed
    updated = coverage._read()
    assert updated["finished_at"] == initial["finished_at"]
    assert updated["targets"][6:] == initial["targets"][6:]
    assert all(r["state"] == "empty" for r in updated["targets"][:6])
    schedule = collection.status()["schedules"][0]
    assert schedule["last_state"] == "partial" and schedule["next_run_at"] == collection._utc(3700)


def test_wake_close_to_next_hour_skips_pending_retry(local_schedule):
    batch = collection.Batch("partial", received=1, recover_boards=True)
    collection.run_due(clock=lambda: 100, collector=lambda *_: batch)
    assert collection.run_due(clock=lambda: 3500) == {}
    assert collection.run_due(clock=lambda: 3700, collector=lambda *_: collection.Batch()) == {"boards": "ok"}
    assert collection.run_due(clock=lambda: 3701) == {}


def test_all_throttled_sweep_waits_for_regular_cadence(local_schedule):
    batch = collection.Batch("failed", boards_checked=375)
    collection.run_due(clock=lambda: 100, collector=lambda *_: batch)
    assert collection.run_due(clock=lambda: 3699, collector=lambda *_: batch) == {}
    assert collection.run_due(clock=lambda: 3700, collector=lambda *_: batch) == {"boards": "failed"}


def test_publication_retries_a_temporary_windows_read_lock(local_schedule, monkeypatch):
    from pathlib import Path

    original, attempts = Path.replace, []

    def replace(path, target):
        attempts.append(path)
        if len(attempts) == 1:
            raise PermissionError()
        return original(path, target)

    monkeypatch.setattr(Path, "replace", replace)
    coverage._publish({"finished_at": "fresh"})
    assert attempts[0] == attempts[1] and coverage._read()["finished_at"] == "fresh"


def test_page_tick_runs_during_blocked_board_and_stops_cleanly(local_schedule, monkeypatch, tmp_path):
    (tmp_path / "enabled").touch()
    monkeypatch.setattr(source_watch, "root", lambda: tmp_path)
    monkeypatch.setattr(collection, "POLL_SECONDS", .01)
    blocked, observed = Event(), Event()
    page_threads = set()

    def hold_board(*, stop):
        blocked.set()
        stop.wait(5)

    def tick(stop, schedule):
        if blocked.is_set() and schedule["enabled"]:
            page_threads.add(current_thread())
            observed.set()

    monkeypatch.setattr(collection, "run_due", hold_board)
    monkeypatch.setattr(source_watch, "schedule", tick)
    worker = collection.start_worker()
    try:
        assert observed.wait(3)
    finally:
        collection.stop_worker(worker)
    assert not worker[1].is_alive()
    assert len(page_threads) == 1 and not next(iter(page_threads)).is_alive()
