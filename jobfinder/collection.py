"""Durable, opt-in local collection. Run with --status, --due or --worker."""

from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import sqlite3
from threading import Event, Thread
from time import time

from . import (
    config,
    database,
    connections,
    connector_vault,
    inbox_sources,
    leads,
    mail_import,
    provider_setup_service,
    store,
)

SOURCES = ("boards", "gmail", "telegram", "x", "instagram")
DEFAULT_INTERVAL = 360
MIN_INTERVAL, MAX_INTERVAL = 15, 7 * 24 * 60
POLL_SECONDS = 30
BOARD_RECOVERY_SECONDS = 15 * 60
PROVENANCE = {
    "gmail": "Scheduled Gmail label",
    "telegram": "Scheduled Telegram owner inbox",
    "x": "Scheduled X recent search",
    "instagram": "Scheduled Instagram hashtag",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS collection_schedules(
    source TEXT PRIMARY KEY, enabled INTEGER NOT NULL, interval_minutes INTEGER NOT NULL,
    value TEXT NOT NULL, next_due INTEGER, generation INTEGER NOT NULL DEFAULT 1,
    cursor TEXT NOT NULL DEFAULT '', cursor_owner TEXT NOT NULL DEFAULT '', failures INTEGER NOT NULL DEFAULT 0,
    last_state TEXT, finished INTEGER, active_run INTEGER
);
CREATE TABLE IF NOT EXISTS collection_runs(
    id INTEGER PRIMARY KEY, source TEXT NOT NULL, state TEXT NOT NULL, started INTEGER NOT NULL,
    finished INTEGER, received INTEGER NOT NULL DEFAULT 0, added INTEGER NOT NULL DEFAULT 0,
    failure_detail TEXT
);
"""


def available_sources(sources=SOURCES):
    return tuple(source for source in sources if source != "x" or config.X_SEARCH_ENABLED)


def _open(path, *, read=False):
    conn = database.connect(path, read_only=read, timeout=10)
    conn.row_factory = sqlite3.Row
    return closing(conn)


def _utc(timestamp):
    return (
        datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="seconds")
        if timestamp is not None
        else None
    )


def _default(source):
    return dict(
        source=source,
        enabled=False,
        interval_minutes=DEFAULT_INTERVAL,
        value="",
        next_run_at=None,
        last_state=None,
        last_finished_at=None,
        failures=0,
        running=False,
    )


def status(path=None):
    path = Path(path or config.DB_PATH)
    schedules = {source: _default(source) for source in SOURCES}
    runs = []
    if database.exists(path):
        with _open(path, read=True) as conn:
            conn.execute("BEGIN")
            if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name='collection_schedules' AND type='table'"
            ).fetchone():
                for row in conn.execute("SELECT * FROM collection_schedules"):
                    schedules[row["source"]] = dict(
                        source=row["source"],
                        enabled=bool(row["enabled"]),
                        interval_minutes=row["interval_minutes"],
                        value=row["value"],
                        failures=row["failures"],
                        next_run_at=_utc(row["next_due"]),
                        last_state=row["last_state"],
                        last_finished_at=_utc(row["finished"]),
                        running=row["active_run"] is not None,
                    )
                for row in conn.execute("SELECT * FROM collection_runs ORDER BY id DESC LIMIT 25"):
                    runs.append(
                        dict(
                            source=row["source"],
                            state=row["state"],
                            started_at=_utc(row["started"]),
                            finished_at=_utc(row["finished"]),
                            received=row["received"],
                            added=row["added"],
                        )
                    )
                    if "failure_detail" in row.keys() and row["failure_detail"]:
                        runs[-1]["failure_detail"] = row["failure_detail"]
    if not config.X_SEARCH_ENABLED:
        schedules["x"] = {**_default("x"), "disabled_reason": config.X_SEARCH_NOTICE}
    return {"schedules": list(schedules.values()), "runs": runs}


def configure(source, enabled, interval_minutes=DEFAULT_INTERVAL, value="", *, path=None, now=None):
    if source not in SOURCES or type(enabled) is not bool:
        raise ValueError("Choose a supported source and schedule state.")
    if enabled and source not in available_sources():
        raise ValueError(config.X_SEARCH_NOTICE)
    if type(interval_minutes) is not int or not MIN_INTERVAL <= interval_minutes <= MAX_INTERVAL:
        raise ValueError("Choose an interval from 15 minutes to 7 days.")
    if not isinstance(value, str) or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("Enter a valid source setting.")
    value = value.strip()
    if source == "instagram":
        value = value.removeprefix("#")
    valid = {
        "boards": not value,
        "telegram": not value,
        "gmail": len(value) <= 225 and (bool(value) or not enabled),
        "x": len(value) <= 512 and (bool(value) or not enabled),
        "instagram": bool(re.fullmatch(r"\w{1,100}", value)) or not value and not enabled,
    }
    if not valid[source]:
        raise ValueError("Check the custom label, search query or hashtag for this source.")
    now = int(time() if now is None else now)
    path = Path(path or config.DB_PATH)
    database.prepare_parent(path)
    with _open(path) as conn, conn:
        conn.executescript(SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        old = conn.execute(
            "SELECT * FROM collection_schedules WHERE source=?", (source,)
        ).fetchone()
        if old and (old["enabled"], old["interval_minutes"], old["value"]) == (
            enabled,
            interval_minutes,
            value,
        ):
            return
        # Preserve the committed queue position across pause/resume. A scope edit starts over.
        cursor = old["cursor"] if old and old["value"] == value else ""
        conn.execute(
            """
            INSERT INTO collection_schedules(source, enabled, interval_minutes, value, next_due, cursor)
            VALUES(?,?,?,?,?,?) ON CONFLICT(source) DO UPDATE SET enabled=excluded.enabled,
            interval_minutes=excluded.interval_minutes, value=excluded.value, next_due=excluded.next_due,
            cursor=excluded.cursor, generation=generation+1, failures=0""",
            (source, enabled, interval_minutes, value, now if enabled else None, cursor),
        )


@dataclass(frozen=True)
class Batch:
    state: str = "ok"
    signals: tuple = ()
    cursor: str = ""
    received: int = 0
    added: int = 0
    recover_boards: bool = False
    boards_checked: int = 0


def _board_failure(exc):
    """Only fixed stage names, code line numbers and standard error categories.

    Exception strings, tracebacks, task labels and posting data may include
    private URLs or API secrets. Do not record them even in local receipts.
    """
    stages = {
        "_boards": "board collection", "_sweep": "sweep", "legacy_sources": "sources",
        "save_jobs": "job writes", "save_catalog": "catalog writes",
        "save_sources": "source history", "save_verdicts": "eligibility writes",
        "_gate": "eligibility", "reserve_scan": "reservation", "finish_scan": "completion",
        "_finish": "schedule update", "_publish": "coverage publication",
        "_migrate": "schema migration", "transaction": "batch transaction",
    }
    stage = "board collection"
    trace = exc.__traceback__
    while trace:
        name = trace.tb_frame.f_code.co_name
        if name in stages:
            stage = f"{stages[name]} (line {trace.tb_lineno})"
        trace = trace.tb_next
    kind = next((cls.__name__ for cls in (
        sqlite3.IntegrityError, sqlite3.OperationalError, sqlite3.ProgrammingError,
        sqlite3.Error, MemoryError, TimeoutError, OSError, UnicodeError, OverflowError,
        ValueError, TypeError, KeyError, AttributeError, RuntimeError, Exception)
        if isinstance(exc, cls)), "Exception")
    if isinstance(exc, sqlite3.Error):
        code = getattr(exc, "sqlite_errorname", "")
        if (isinstance(code, str) and code.startswith("SQLITE_")
                and isinstance(getattr(sqlite3, code, None), int)):
            kind += " " + code
    return f"{stage}: {kind}"


def _boards(*, collection_run=None):
    if database.hosted():
        from .hosted_collection import run_scan
        result = run_scan()
        return Batch(result["scan_state"], received=result.get("unique", 0),
                     added=result.get("new", 0))
    from functools import partial
    from jf import _sweep
    from . import coverage, workbench
    from .profile import load_profile

    run_id = store.retry_busy(lambda: workbench.reserve_scan(collection_run=collection_run))
    if run_id is None:
        return Batch("busy")
    state = "failed"
    healthy = failures = received = added = 0
    try:
        # Keep the previous complete report visible until the new jobs, catalog
        # and eligibility decisions have all been persisted successfully.
        report = {}
        sweep = _sweep(load_profile(), classify=False, fetch_jds=False, verbose=False,
                       source_runner=partial(coverage.legacy_sources, on_checked=report.update),
                       write_batch_size=250)
        received, added = len(sweep.postings), sweep.new_count
        if report:
            report.update(ingested=True, unique=received, new=added)
            coverage._publish(report)
        state, healthy, failures = workbench.source_coverage(sweep)
    finally:
        store.retry_busy(lambda: workbench.finish_scan(run_id, state, received, added, healthy, failures))
    return Batch(state, received=received, added=added,
                 recover_boards=bool(coverage.recovery_targets(report)),
                 boards_checked=sum(bool(r["checked_at"]) for r in report.get("targets", ())))


def _recover_boards(run_id):
    """Recheck current failures only. A manual refresh may have fixed some already."""
    from . import coverage

    targets = coverage.recovery_targets(coverage.status())
    if not targets:
        return Batch("skipped")
    try:
        report = coverage.scan(targets=targets, collection_run=run_id)
    except coverage.Busy:
        return Batch("busy")
    states = {row["state"] for row in report["targets"]}
    state = "ok" if states <= {"empty", "jobs"} else "partial"
    if states == {"failed"}:
        state = "failed"
    return Batch(state, received=report["unique"], added=report["new"])


def collect(source, value, cursor):
    """Use the same scoped credentials, protocol validation and link allowlist as live intake."""
    if source == "x" and not config.X_SEARCH_ENABLED:
        raise ValueError(config.X_SEARCH_NOTICE)
    api = inbox_sources
    if source == "boards":
        return _boards()

    # Advance the queue position only after the corresponding links commit.
    next_cursor = ""
    partial = False

    def request(provider, method, url, **kwargs):
        nonlocal next_cursor, partial
        gmail_page = source == "gmail" and url == api.GMAIL + "/messages"
        telegram_page = source == "telegram" and url.endswith("/getUpdates")
        if cursor and (gmail_page or telegram_page):
            kwargs["params"]["pageToken" if gmail_page else "offset"] = cursor
        try:
            response = api.request(provider, method, url, **kwargs)
        except api.InboxProblem as error:
            # Gmail may expire a page token between periodic runs. Restart just
            # that list query. Previously committed links are idempotent.
            if not (gmail_page and cursor and str(error).startswith("Gmail returned HTTP 400.")):
                raise
            del kwargs["params"]["pageToken"]
            response = api.request(provider, method, url, **kwargs)
        if response.get("error"):
            raise ValueError("Provider reported an error")
        if source == "x" and response.get("errors"):
            if not response.get("data"):
                raise ValueError("Search returned only errors")
            partial = True
        if gmail_page:
            token = response.get("nextPageToken", "")
            if not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9_+/=%.-]{0,2048}", token):
                raise ValueError("Invalid page token")
            next_cursor = token
        if telegram_page:
            rows = response.get("result")
            if (
                not isinstance(rows, list)
                or len(rows) > 100
                or any(
                    not isinstance(row, dict)
                    or type(row.get("update_id")) is not int
                    or not 0 <= row["update_id"] < 2**63 - 1
                    for row in rows
                )
            ):
                raise ValueError("Invalid update identifiers")
            next_cursor = str(max(row["update_id"] for row in rows) + 1) if rows else cursor
        return response

    if source == "gmail":
        token = api.google_access_token(request, "JOBFINDER_GMAIL_OAUTH_FILE", api.GMAIL_SCOPE)
        messages, _ = api.gmail_messages(request, value, 10, token)
        signals = api.collect(
            url for raw in messages for _, url in mail_import.inspect_message(raw).links
        )
    elif source == "telegram":
        signals = api.telegram_signals(request, 100)
    elif source == "x":
        signals = api.x_signals(request, value, 10)
    elif source == "instagram":
        signals = api.instagram_signals(request, value, 10)
    else:
        raise ValueError("Unknown source")
    return Batch(
        "partial" if partial else "ok",
        signals=tuple(signals),
        cursor=next_cursor,
        received=len(signals),
    )


def _due(row, now, allow_recovery):
    if not row["enabled"] or row["next_due"] is None:
        return False
    if row["next_due"] <= now:
        return True
    # If the laptop woke close to the next full sweep, wait for that instead.
    return (allow_recovery and row["source"] == "boards" and "board_retry_at" in row.keys()
            and row["board_retry_at"] is not None and row["board_retry_at"] <= now
            and row["next_due"] >= now + BOARD_RECOVERY_SECONDS)


def _claim(path, source, now, *, allow_recovery=False):
    with _open(path) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if "cursor_owner" not in {
            column[1] for column in conn.execute("PRAGMA table_info(collection_schedules)")
        }:
            # Legacy offsets have no account provenance. The first bound run starts afresh.
            conn.execute(
                "ALTER TABLE collection_schedules ADD COLUMN cursor_owner TEXT NOT NULL DEFAULT ''"
            )
        row = conn.execute(
            "SELECT * FROM collection_schedules WHERE source=?", (source,)
        ).fetchone()
        if row is None:
            return None
        if row["active_run"] is not None:
            # The OS released the previous worker's exclusive sidecar lock on exit.
            if source == "boards" and "collection_run" in {
                r[1] for r in conn.execute("PRAGMA table_info(workbench_runs)")
            }:
                # Release only this interrupted worker's slot, never a manual scan.
                conn.execute(
                    """UPDATE workbench_runs SET finished=?,scan_state='interrupted'
                       WHERE finished IS NULL AND collection_run=?""",
                    (_utc(now), row["active_run"]),
                )
            conn.execute(
                "UPDATE collection_runs SET state='interrupted',finished=? WHERE id=?",
                (now, row["active_run"]),
            )
            conn.execute(
                """UPDATE collection_schedules SET active_run=NULL,last_state='interrupted',
                         finished=? WHERE source=?""",
                (now, source),
            )
        if not _due(row, now, allow_recovery):
            return None
        if source == "boards" and "board_retry_at" in row.keys():
            # Consume once, before network I/O, even if the process is later interrupted.
            conn.execute("UPDATE collection_schedules SET board_retry_at=NULL WHERE source='boards'")
        run_id = conn.execute(
            "INSERT INTO collection_runs(source,state,started) VALUES(?,'running',?)", (source, now)
        ).lastrowid
        conn.execute(
            "UPDATE collection_schedules SET active_run=? WHERE source=?", (run_id, source)
        )
        return row, run_id


def _finish(path, row, run_id, result, now, *, cursor_owner=None, failure_detail=None,
            recovery=False):
    source, state = row["source"], result.state
    with _open(path) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute(
            "SELECT * FROM collection_schedules WHERE source=?", (source,)
        ).fetchone()
        added = result.added
        if current["generation"] != row["generation"]:
            state = "reconfigured"
        elif state == "reconfigured":
            # Account replacement during provider I/O makes this batch and its offsets obsolete.
            conn.execute(
                """UPDATE collection_schedules SET cursor='',cursor_owner='',next_due=?,
                         failures=0 WHERE source=?""",
                (now, source),
            )
        elif state in {"ok", "partial"}:
            for item in result.signals:
                added += leads.add_signal(
                    conn,
                    kind=item.kind,
                    title=f"{item.platform} research lead",
                    url=item.url,
                    source=PROVENANCE[source],
                )
        if state != "reconfigured" and not recovery:
            # Record partial board health on the run, but a committed catalog
            # ends the consecutive failure streak for scheduler backoff.
            bad = state in {"failed", "partial"} and not (
                source == "boards" and state == "partial" and result.received)
            failures = min(row["failures"] + 1, 32) if bad else 0
            interval = row["interval_minutes"] * 60
            delay = min(300 * 2 ** min(6, failures - 1), interval) if bad else interval
            if state == "busy":
                delay = 300
            elif source == "boards" and not database.hosted() and (not bad or result.boards_checked):
                # Start to start for normal scans. After suspend or an overrun,
                # coalesce missed intervals and give providers a quiet window.
                # A completed empty or throttled sweep must not be replayed by
                # the five-minute backoff used for worker/transaction failures.
                started = conn.execute(
                    "SELECT started FROM collection_runs WHERE id=?", (run_id,)
                ).fetchone()[0]
                delay = max(300, interval - max(0, now - started))
                if result.recover_boards and delay >= 2 * BOARD_RECOVERY_SECONDS:
                    if "board_retry_at" not in current.keys():
                        conn.execute("ALTER TABLE collection_schedules ADD COLUMN board_retry_at INTEGER")
                    conn.execute(
                        "UPDATE collection_schedules SET board_retry_at=? WHERE source='boards'",
                        (now + BOARD_RECOVERY_SECONDS,),
                    )
            owner = row["cursor_owner"] if cursor_owner is None else cursor_owner
            previous = row["cursor"] if owner == row["cursor_owner"] else ""
            cursor = result.cursor if state == "ok" else previous
            conn.execute(
                "UPDATE collection_schedules SET next_due=?,failures=?,cursor=?,cursor_owner=? WHERE source=?",
                (now + delay, failures, cursor, owner, source),
            )
        if recovery:
            # Preserve the full sweep's health, finish timestamp and next due time.
            conn.execute("UPDATE collection_schedules SET active_run=NULL WHERE source=?", (source,))
        else:
            conn.execute(
                "UPDATE collection_schedules SET active_run=NULL,last_state=?,finished=? WHERE source=?",
                (state, now, source),
            )
        conn.execute(
            "UPDATE collection_runs SET state=?,finished=?,received=?,added=? WHERE id=?",
            ("targeted_" + state if recovery else state, now, result.received, added, run_id),
        )
        if failure_detail and source == "boards":
            # Older installations can keep their schedule and full run history.
            if "failure_detail" not in {r[1] for r in conn.execute("PRAGMA table_info(collection_runs)")}:
                conn.execute("ALTER TABLE collection_runs ADD COLUMN failure_detail TEXT")
            conn.execute("UPDATE collection_runs SET failure_detail=? WHERE id=?", (failure_detail, run_id))
        conn.execute("""DELETE FROM collection_runs WHERE finished IS NOT NULL AND id NOT IN
                     (SELECT id FROM collection_runs ORDER BY id DESC LIMIT 200)""")
    return state


def _collect_private(path, row, run_id, clock):
    source = row["source"]
    settings = provider_setup_service.auth_snapshot(source)
    owner = provider_setup_service.fingerprint(settings)
    cursor = row["cursor"] if row["cursor_owner"] == owner else ""
    with connector_vault.using(source, settings):
        batch = collect(source, row["value"], cursor)
    # Account changes and receipt commits serialize in the same order. The
    # short guard excludes settings writes while the local inbox transaction runs.
    with provider_setup_service.identity_guard(source, owner) as matches:
        if not matches:
            batch = Batch("reconfigured")
        return _finish(path, row, run_id, batch, int(clock()), cursor_owner=owner)


def run_due(*, path=None, clock=time, collector=collect, stop=None, sources=SOURCES):
    path = Path(path or config.DB_PATH)
    if collector is collect and not config.is_owner_database(path):
        raise ValueError("Live collection uses this checkout's owner database.")
    if not database.exists(path):
        return {}
    with _open(path, read=True) as conn:
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='collection_schedules'"
        ).fetchone():
            return {}
        now = int(clock())
        scheduled_boards = collector is collect and not database.hosted()
        due = [row["source"]
               for row in conn.execute("SELECT * FROM collection_schedules ORDER BY next_due,source")
               if row["active_run"] is not None or _due(row, now, scheduled_boards)]
    results = {}
    for source in due:
        if stop is not None and stop.is_set():
            break
        if source not in available_sources() or source not in sources:
            continue
        try:
            # A SQLite lock on a separate file holds across network I/O without locking the app DB.
            # OS process exit releases it immediately. Recheck the schedule under the lock.
            with connections._run_lock(path, "collect-" + source):
                started = int(clock())
                claim = _claim(path, source, started, allow_recovery=scheduled_boards)
                if claim is None:
                    continue
                row, run_id = claim
                if source == "boards":
                    detail = None
                    recovery = row["next_due"] > started
                    try:
                        if recovery:
                            batch = _recover_boards(run_id)
                        elif scheduled_boards:
                            batch = _boards(collection_run=run_id)
                        else:
                            batch = collector(source, row["value"], row["cursor"])
                    except Exception as exc:
                        detail = _board_failure(exc)
                        logging.getLogger(__name__).warning("Board run %d failed at %s", run_id, detail)
                        batch = Batch("failed")
                    # A lock during receipt publication must not discard a
                    # committed sweep's counts or replay its network requests.
                    finished = int(clock())
                    results[source] = store.retry_busy(
                        lambda: _finish(path, row, run_id, batch, finished,
                                        failure_detail=detail, recovery=recovery))
                    continue
                try:
                    if source in PROVENANCE and collector is collect:
                        results[source] = _collect_private(path, row, run_id, clock)
                    else:
                        batch = collector(source, row["value"], row["cursor"])
                        results[source] = _finish(path, row, run_id, batch, int(clock()))
                except Exception:
                    # Request URLs or exceptions can contain bot tokens and private message data.
                    results[source] = _finish(path, row, run_id, Batch("failed"), int(clock()))
        except connections.IntegrationError:
            continue  # A live worker owns this source.
    return results


def _page_loop(stop):
    """A board sweep can span many ticks. Page reservations stay in source_watch."""
    while not stop.is_set():
        if not config.hosted() and config.DB_PATH == config.ROOT / "data" / "jobfinder.db":
            try:
                from . import source_watch
                if (source_watch.root() / "enabled").is_file():
                    boards = next(s for s in status()["schedules"] if s["source"] == "boards")
                    source_watch.schedule(stop, boards)
            except Exception as exc:
                logging.getLogger(__name__).warning("Page schedule unavailable (%s)", type(exc).__name__)
        stop.wait(POLL_SECONDS)


def _improvement_loop(stop):
    """Keep optional source review off the board and page scheduling paths."""
    while not stop.is_set():
        try:
            if (not config.hosted() and config.DB_PATH == config.ROOT / "data" / "jobfinder.db"
                    and (config.ROOT / "private/company-review/improve-enabled").is_file()):
                from . import source_improvement
                source_improvement.tick(stop)
        except Exception as exc:
            logging.getLogger(__name__).warning("Source review deferred (%s)", type(exc).__name__)
        stop.wait(60)


def _loop(stop):
    pages = Thread(target=_page_loop, args=(stop,), name="roletrail-page-scheduler", daemon=True)
    pages.start()
    improve = Thread(target=_improvement_loop, args=(stop,), name="roletrail-source-review", daemon=True)
    improve.start()
    try:
        while not stop.is_set():
            try:
                run_due(stop=stop)
            except (sqlite3.Error, OSError) as exc:
                logging.getLogger(__name__).warning("Schedule unavailable (%s)", type(exc).__name__)
            stop.wait(POLL_SECONDS)
    finally:
        stop.set()
        pages.join(timeout=1)
        improve.join(timeout=1)


def start_worker():
    stop = Event()
    thread = Thread(target=_loop, args=(stop,), name="roletrail-collector", daemon=True)
    thread.start()
    return stop, thread


def stop_worker(worker):
    stop, thread = worker
    stop.set()
    thread.join(timeout=1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    for option in ("status", "due", "worker"):
        mode.add_argument("--" + option, action="store_true")
    args = parser.parse_args(argv)
    if args.status:
        print(json.dumps(status(), indent=2))
    elif args.due:
        results = run_due()
        print(json.dumps(results))
        return int(any(state in ("failed", "partial") for state in results.values()))
    else:
        try:
            _loop(Event())
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
