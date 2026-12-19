"""Offline local sweep transactions and sanitized failure receipts."""
import sqlite3
from types import SimpleNamespace

import pytest

import jf
from jobfinder import collection, config, store
from jobfinder.discover.base import JobPosting


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "fixture.db")
    monkeypatch.setattr(store.database, "hosted", lambda: False)
    monkeypatch.setattr(store.time, "sleep", lambda _: None)
    monkeypatch.setattr(jf.scoring, "fit_score", lambda *a: (0.9, ["fixture"]))
    monkeypatch.setattr(jf, "_gate", lambda rows, *a, **kw: {
        "eligible": [(p, SimpleNamespace(reasons=["fixture"])) for p in rows],
        "needs_eyeball": [], "rejected": [],
    })
    return config.DB_PATH


def _sweep(count=4):
    posts = [JobPosting("greenhouse:fixture", "Example", f"Software Engineer {i}", "India",
                        f"https://job-boards.greenhouse.io/fixture/jobs/{i+1}", description="Test role")
             for i in range(count)]
    return jf._sweep(object(), classify=False, fetch_jds=False, verbose=False,
                     source_runner=lambda *_: (posts, ["Fixture: 4 posting(s)"]), write_batch_size=2)


def _locked():
    exc = sqlite3.OperationalError("private URL https://example.invalid/?token=secret")
    exc.sqlite_errorcode = sqlite3.SQLITE_BUSY
    exc.sqlite_errorname = "SQLITE_BUSY"
    return exc


@pytest.mark.parametrize("method", ["save_discovered_job", "save_market_catalog", "set_eligibility"])
def test_retry_rolls_back_batch_without_counting_twice(isolated, monkeypatch, method):
    original = getattr(store, method)
    calls = []
    migrations = []
    migrate = store._migrate

    def track(conn):
        migrations.append(id(conn))
        migrate(conn)

    def write_then_fail_once(conn, *args, **kwargs):
        result = original(conn, *args, **kwargs)
        calls.append(1)
        if len(calls) == 1:
            raise _locked()
        return result

    monkeypatch.setattr(store, "_migrate", track)
    monkeypatch.setattr(store, method, write_then_fail_once)
    result = _sweep()
    assert len(migrations) == 2
    assert result.new_count == len(result.buckets["eligible"]) == len(result.postings) == 4
    with store.session() as conn:
        for table in ("jobs", "market_catalog", "vacancy_source_history"):
            assert conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0] == 4
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE eligibility='eligible'").fetchone()[0] == 4
    assert _sweep().new_count == 0


def test_real_writer_contention_bounded_then_recovers(isolated, monkeypatch):
    with store.session() as other:
        other.execute("BEGIN IMMEDIATE")
        waits = []

        def release(_):
            waits.append(True)
            other.rollback()

        monkeypatch.setattr(store.time, "sleep", release)
        # Give only this fixture connection a short SQLite wait.
        original = store.connect

        def fast():
            conn = original()
            conn.execute("PRAGMA busy_timeout=5")
            return conn

        monkeypatch.setattr(store, "connect", fast)
        with store.discovery_writer(batched=True, guard=None) as writer:
            assert writer(lambda conn, _: conn.in_transaction, []) is True
        assert waits == [True]


def test_busy_exhaustion_and_unrelated_errors_do_not_repeat_sweep(isolated):
    for make_error, count in [(_locked, 3), (lambda: sqlite3.OperationalError("I/O failed"), 1),
                              (lambda: sqlite3.IntegrityError("constraint"), 1)]:
        attempts = []
        def fail(conn, _):
            attempts.append(True)
            conn.execute("CREATE TABLE rolled_back(x INTEGER)")
            raise make_error()

        with store.discovery_writer(batched=True, guard=None) as writer:
            with pytest.raises(sqlite3.Error):
                writer(fail, [])
            assert writer(lambda c, _: c.execute(
                "SELECT 1 FROM sqlite_master WHERE name='rolled_back'").fetchone(), []) is None
        assert len(attempts) == count


def test_schedule_failure_records_safe_stage_on_legacy_db(isolated, caplog):
    legacy = collection.SCHEMA.replace(",\n    failure_detail TEXT", "")
    with sqlite3.connect(isolated) as conn:
        conn.executescript(legacy)
    collection.configure("boards", True, 60, now=10, path=isolated)
    def save_jobs(*args):
        raise _locked()

    assert collection.run_due(path=isolated, clock=lambda: 10, collector=save_jobs) == {"boards": "failed"}
    row = collection.status(isolated)["runs"][0]
    assert "job writes" in row["failure_detail"] and "SQLITE_BUSY" in row["failure_detail"]

    for text in (str(row), caplog.text):
        assert "secret" not in text and "example.invalid" not in text


def test_partial_with_committed_jobs_ends_board_backoff(isolated):
    collection.configure("boards", True, 60, now=10, path=isolated)
    for now, result in [(10, collection.Batch("failed")), (310, collection.Batch("partial", received=17))]:
        assert collection.run_due(path=isolated, clock=lambda: now, collector=lambda *_: result) == {
            "boards": result.state}
    state = next(s for s in collection.status(isolated)["schedules"] if s["source"] == "boards")
    assert state["last_state"] == "partial" and state["failures"] == 0
    assert state["next_run_at"] == collection._utc(3910)


def test_employer_transport_retry_is_bounded(monkeypatch):
    import httpx
    from unittest.mock import Mock
    from jobfinder.discover import _read_employer
    monkeypatch.setattr("time.sleep", lambda *_: None)
    success = Mock(side_effect=[httpx.ReadTimeout("stall"), ["first"]])
    assert _read_employer(success) == ["first"] and success.call_count == 2
    for exc, calls in [(ConnectionError(), 2), (ValueError("invalid data"), 1),
                       (RuntimeError("rate limited"), 1)]:
        read = Mock(side_effect=exc)
        with pytest.raises(type(exc)):
            _read_employer(read)
        assert read.call_count == calls


def test_board_schedule_retries_only_receipt_and_preserves_counts(isolated, monkeypatch):
    from unittest.mock import Mock
    collection.configure("boards", True, 60, now=10, path=isolated)
    collect = Mock(return_value=collection.Batch("partial", received=72, added=8))
    finish = collection._finish
    tries = []

    def busy_once(*args, **kwargs):
        tries.append(args[3])
        if len(tries) == 1:
            raise _locked()
        return finish(*args, **kwargs)

    monkeypatch.setattr(collection, "_finish", busy_once)
    assert collection.run_due(path=isolated, clock=lambda: 10, collector=collect) == {"boards": "partial"}
    assert collect.call_count == 1 and tries == [collect.return_value] * 2
    receipt = collection.status(isolated)["runs"][0]
    assert (receipt["state"], receipt["received"], receipt["added"]) == ("partial", 72, 8)


def test_targeted_coverage_retries_transactions_not_sources(isolated, monkeypatch):
    from unittest.mock import Mock
    from jobfinder import coverage, resource_feeds

    reserve = Mock(side_effect=[_locked(), 22])
    finish = Mock(side_effect=[_locked(), None])
    collect = Mock(return_value=([], []))
    monkeypatch.setattr(config, "hosted", lambda: False)
    monkeypatch.setattr(coverage.workbench, "reserve_scan", reserve)
    monkeypatch.setattr(coverage.workbench, "finish_scan", finish)
    monkeypatch.setattr(coverage, "load_profile", lambda: object())
    monkeypatch.setattr(coverage.discover, "employer_tasks", lambda *_: [])
    monkeypatch.setattr(coverage, "_employers", lambda *_: {})
    monkeypatch.setattr(resource_feeds, "due_feeds", lambda: [("page:verified", "Pages", lambda: [])])
    monkeypatch.setattr(coverage.discover, "collect_tasks", collect)
    monkeypatch.setattr(coverage, "_publish", lambda *_: None)
    monkeypatch.setattr(coverage, "_refresh", lambda report, _: report)
    coverage.scan(targets=["page:verified"])
    assert reserve.call_count == finish.call_count == 2
    assert finish.call_args_list[0] == finish.call_args_list[1]
    assert collect.call_count == 1


@pytest.mark.parametrize("code,expected", [
    (sqlite3.SQLITE_BUSY, "queued"),
    (sqlite3.SQLITE_LOCKED | (1 << 8), "queued"),
    (sqlite3.SQLITE_IOERR, "failed"),
])
def test_page_import_queues_only_lock_conflicts(isolated, monkeypatch, code, expected):
    from unittest.mock import Mock
    from jobfinder import coverage, source_watch

    exc = _locked()
    exc.sqlite_errorcode = code
    scan = Mock(side_effect=exc)
    monkeypatch.setattr(coverage, "scan", scan)
    monkeypatch.setattr(source_watch, "root", lambda: isolated.parent)
    result = source_watch._ingest({"state": "ready", "verified": 25})
    assert result["state"] == expected
    assert ("retry_after" in result) == (expected == "queued")
    assert result["verified"] == 25 and "secret" not in str(result)
    assert source_watch._read(isolated.parent / "verification-report.json") == result
    scan.assert_called_once_with(targets=["page:verified"], page_import=True)
