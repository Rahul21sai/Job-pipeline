"""Durable local monitor state. The ready rows in priority_posts are the alert queue."""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
import sqlite3
import time

from . import (alert_policy, config, monitor_changes as changes, monitor_delivery, priority_prepare,
               watch)
from .discover.base import employer_identity, canonical_job_url
from .profile import load_profile


@contextmanager
def singleton():
    """Crash-safe OS-backed lock, separate from the databases used by the UI."""
    path = watch.STATE.with_name("monitor-lock.db")
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=0)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            raise ValueError("Monitor already running or lock unavailable.") from exc
        yield


def connect():
    if config.hosted():
        raise ValueError("Use a persistent local worker with its own SQLite storage.")
    db = sqlite3.connect(watch.STATE, timeout=10)
    db.row_factory = sqlite3.Row
    return db


def start(db, settings, now):
    watch._init(db)
    changes.init(db)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS monitor_state(
          id INTEGER PRIMARY KEY CHECK(id=1), heartbeat INTEGER, running INTEGER, delivery TEXT,
          prepare INTEGER, send_after INTEGER DEFAULT 0, refusals INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS monitor_sources(
          board TEXT PRIMARY KEY, company TEXT, platform TEXT, seconds INTEGER, enabled INTEGER,
          failures INTEGER DEFAULT 0, last_error TEXT DEFAULT '', draft_error TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS monitor_receipts(
          identity TEXT PRIMARY KEY, board TEXT, ident TEXT, reserved_at INTEGER, accepted_at INTEGER,
          UNIQUE(board,ident));
        CREATE TABLE IF NOT EXISTS monitor_retries(
          board TEXT, ident TEXT, due INTEGER NOT NULL, attempts INTEGER NOT NULL,
          PRIMARY KEY(board,ident));
        CREATE TABLE IF NOT EXISTS monitor_signal(
          id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER, attempted INTEGER, result TEXT,
          accepted INTEGER);
        CREATE TABLE IF NOT EXISTS monitor_decisions(
          board TEXT, ident TEXT, checked INTEGER NOT NULL, basis TEXT NOT NULL,
          PRIMARY KEY(board,ident));
        CREATE INDEX IF NOT EXISTS monitor_queue ON priority_posts(state,live,first_seen);
    """)
    with db:
        db.execute("""INSERT INTO monitor_state(id,heartbeat,running,delivery,prepare) VALUES(1,?,1,?,?)
            ON CONFLICT(id) DO UPDATE SET heartbeat=excluded.heartbeat,running=1,
              delivery=excluded.delivery,prepare=excluded.prepare""",
                   (now, settings.delivery, settings.prepare))
        previous = db.execute("SELECT scope FROM monitor_options WHERE id=1").fetchone()
        if (previous[0] if previous else "profile") != settings.scope:
            db.execute("UPDATE monitor_events SET status='superseded' WHERE status='pending'")
        # A re-enabled board may have pending matches from an older scope. Check
        # before the first send and leave unrelated standalone watch boards alone.
        pending = db.execute("SELECT * FROM priority_posts WHERE state IN ('ready','undated')").fetchall()
        if pending:
            enabled = {source.board for source in settings.sources}
            preferences, _ = watch.search_settings(watch.search_preferences_path())
            for post in pending:
                if post["board"] not in enabled:
                    continue
                match = (changes.bengaluru_tech(post["title"], post["location"])
                         if settings.scope == "bengaluru_tech" else watch._target(post["title"], preferences))
                if not match:
                    db.execute("UPDATE priority_posts SET state='non_target' WHERE board=? AND ident=?",
                               (post["board"], post["ident"]))
        if not settings.change_alerts or settings.delivery != "telegram":
            db.execute("UPDATE monitor_events SET status='superseded' WHERE status='pending'")
        db.execute("INSERT OR REPLACE INTO monitor_options VALUES(1,?,?,?,?)",
                   (settings.scope, settings.change_alerts, settings.collection, settings.applications))
        db.execute("""INSERT INTO monitor_signal(id,enabled) VALUES(1,?)
                      ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled""", (settings.outage,))
        db.execute("UPDATE monitor_sources SET enabled=0")
        for source in settings.sources:
            db.execute("""INSERT INTO monitor_sources(board,company,platform,seconds,enabled)
                VALUES(?,?,?,?,1) ON CONFLICT(board) DO UPDATE SET company=excluded.company,
                platform=excluded.platform,seconds=excluded.seconds,enabled=1""",
                       (source.board, source.company, source.platform, source.seconds))


def beat(db, now, running=True):
    with db:
        db.execute("UPDATE monitor_state SET heartbeat=?,running=? WHERE id=1", (now, running))


def record_failure(db, source, now, limited):
    with db:
        message = ("Rate limited. Waiting for the provider cooldown." if limited else
                   "Check failed. Last complete snapshot kept.")
        db.execute("UPDATE monitor_sources SET failures=failures+1,last_error=? WHERE board=?",
                   (message, source.board))
        count = db.execute("SELECT failures FROM monitor_sources WHERE board=?",
                           (source.board,)).fetchone()[0]
        delay = min(3600, source.seconds * 2 ** min(count - 1, 6))
        db.execute("UPDATE priority_boards SET next_poll=max(next_poll,?) WHERE board=?",
                   (now + delay, source.board))


def due_times(db):
    return dict(db.execute("""SELECT s.board, max(coalesce(b.next_poll,0),coalesce(l.until_at,0))
        FROM monitor_sources s LEFT JOIN priority_boards b ON b.board=s.board
        LEFT JOIN priority_limits l ON l.platform=s.platform WHERE s.enabled=1"""))


def _identity(row):
    # A public URL across two boards may still refer to the same requisition.
    # Distinct authoritative IDs on one board must not collapse to one title.
    ident = row["ident"]
    job_id = ident[3:] if ident.startswith("id:") else ""
    native = employer_identity(row["board"], row["url"], job_id)
    if native:
        return native
    return canonical_job_url(row["url"]) or row["board"] + "/" + ident


def basis(profile):
    """What a decision was based on. The broad city scope does not use a profile."""
    return alert_policy.revision(profile) if profile else "bengaluru_tech"


def record_decisions(db, board, qualified, checked, based_on):
    """Replace this board's decisions in the same transaction as its snapshot."""
    db.execute("DELETE FROM monitor_decisions WHERE board=?", (board,))
    db.executemany("INSERT INTO monitor_decisions VALUES(?,?,?,?)",
                   [(board, ident, checked, based_on) for ident in qualified])


def _current_basis(db):
    """Preferences can change after a posting was queued. Read them at send time."""
    options = db.execute("SELECT scope FROM monitor_options WHERE id=1").fetchone()
    return basis(None if options and options["scope"] == "bengaluru_tech" else load_profile())


def record_signal(db, now, result):
    with db:
        db.execute("UPDATE monitor_signal SET attempted=?,result=? WHERE id=1", (now, result))
        if result == "sent":
            db.execute("UPDATE monitor_signal SET accepted=? WHERE id=1", (now,))


def repair_clock(db, now):
    """A clock set back leaves times in the future, which would pause every check."""
    horizon = now + watch.DAY + 3600
    with db:
        db.execute("""UPDATE priority_boards SET next_poll=?
                      WHERE next_poll>? OR (last_ok>? AND next_poll>?)""", (now, horizon, now+60, now))
        db.execute("UPDATE monitor_retries SET due=? WHERE due>?", (now, horizon))
        db.execute("UPDATE monitor_state SET send_after=? WHERE send_after>?", (now, horizon))


def _already_applied(rows):
    """Consult the ledger before reserving an alert, even when Studio is disabled."""
    if not rows or not config.DB_PATH.is_file():
        return set()
    from . import tracker

    with closing(sqlite3.connect(config.DB_PATH.resolve().as_uri() + "?mode=ro", uri=True,
                                timeout=0.2)) as jobs:
        jobs.row_factory = sqlite3.Row
        jobs.execute("BEGIN")
        if not jobs.execute("SELECT 1 FROM sqlite_master WHERE name='applications'").fetchone():
            return set()
        applied = tracker.submitted_fingerprints(jobs)
        manual = tracker.manual_submissions(jobs, alert_rows=rows)
        for row in rows:
            links = manual.get(tracker.company_key(row["company"]))
            if links and tracker.posting_key(row["url"]) in links:
                if not tracker._shared_posting(jobs, row["company"], row["url"]):
                    applied.add(_identity(row))
        return applied


def reserve(db, now):
    """Reserve at most one send, committing before any provider I/O."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        state = db.execute("SELECT * FROM monitor_state WHERE id=1").fetchone()
        if state["delivery"] != "telegram" or now < state["send_after"]:
            return None
        rows = db.execute("""SELECT p.*,s.company,d.basis FROM priority_posts p
            JOIN monitor_sources s ON s.board=p.board AND s.enabled=1
            JOIN priority_boards b ON b.board=p.board
            JOIN monitor_decisions d ON d.board=p.board AND d.ident=p.ident AND d.checked=b.last_ok
            LEFT JOIN monitor_retries t ON t.board=p.board AND t.ident=p.ident
            WHERE coalesce(t.due,0)<=? AND p.live=1 AND p.state IN ('ready','undated') AND p.first_seen>=?
              AND (p.deadline IS NULL OR p.deadline>?)
              AND (p.published IS NULL OR p.published BETWEEN ? AND ?)
              AND b.last_ok BETWEEN ?-max(600,2*s.seconds) AND ? AND p.first_seen<=?
            ORDER BY p.first_seen,p.board,p.ident""", (now, now-watch.DAY, now, now-watch.DAY, now, now, now, now)).fetchall()
        # Send only on a full check of the latest snapshot with today's preferences.
        # Remove stale decisions from the visible queue. A complete new poll can
        # promote a screened row again, including after preferences are widened.
        current = _current_basis(db) if rows else None
        db.executemany("UPDATE priority_posts SET state='screened' WHERE board=? AND ident=?",
                       [(r["board"], r["ident"]) for r in rows if r["basis"] != current])
        ready = [row for row in rows if row["basis"] == current]
        try:
            applied = _already_applied(ready)
        except (OSError, sqlite3.Error):
            # A busy ledger is retried on the next dispatch without recording a send.
            return None
        for row in watch.priority_order(ready, True):
            key = _identity(row)
            if key in applied:
                db.execute("UPDATE priority_posts SET state='duplicate' WHERE board=? AND ident=?",
                           (row["board"], row["ident"]))
                continue
            existing = db.execute("SELECT * FROM monitor_receipts WHERE identity=?", (key,)).fetchone()
            if existing:
                if existing["accepted_at"] is not None:
                    db.execute("UPDATE priority_posts SET state='duplicate' WHERE board=? AND ident=?",
                               (row["board"], row["ident"]))
                continue
            db.execute("INSERT INTO monitor_receipts VALUES(?,?,?,?,NULL)",
                       (key, row["board"], row["ident"], now))
            db.execute("UPDATE priority_posts SET state='uncertain' WHERE board=? AND ident=?",
                       (row["board"], row["ident"]))
            return row
        return changes.reserve(db, now)


def dispatch(db, now, evidence, *, clock=time.time):
    row = reserve(db, now)
    if row is None:
        return None
    board, ident = row["board"], row["ident"]
    update = "kind" in row.keys()
    text = changes.text(row) if update else watch.alert_text(row, board, row["company"], evidence)
    result = monitor_delivery.deliver(text)
    finished = max(now, int(clock()))
    with db:
        db.execute("BEGIN IMMEDIATE")
        if update:
            if result.status == "accepted":
                db.execute("UPDATE monitor_events SET status='sent',accepted=? WHERE id=?",
                           (finished, row["id"]))
            elif result.status == "deferred":
                wait = max(min(3600, 30 * 2**min(7, row["attempts"])), result.retry_after)
                db.execute("""UPDATE monitor_events SET due=?, status=CASE WHEN EXISTS (
                              SELECT 1 FROM monitor_events WHERE board=? AND ident=? AND id>?)
                              THEN 'superseded' ELSE 'pending' END WHERE id=?""",
                           (finished+wait, board, ident, row["id"], row["id"]))
                _defer_chat(db, finished, result.retry_after)
                return result.status
            db.execute("UPDATE monitor_state SET send_after=?,refusals=0 WHERE id=1", (finished+2,))
            return result.status
        if result.status == "accepted":
            db.execute("UPDATE priority_posts SET state='sent' WHERE board=? AND ident=?", (board,ident))
            db.execute("UPDATE monitor_receipts SET accepted_at=? WHERE board=? AND ident=?",
                       (finished,board,ident))
        elif result.status == "deferred":
            db.execute("""UPDATE priority_posts SET state=CASE WHEN published IS NULL
                       THEN 'undated' ELSE 'ready' END WHERE board=? AND ident=?""", (board,ident))
            db.execute("DELETE FROM monitor_receipts WHERE board=? AND ident=?", (board,ident))
            # One rejected message must not monopolize the queue. A provider
            # Retry-After or a run of errors also defers the entire chat.
            item = db.execute("SELECT attempts FROM monitor_retries WHERE board=? AND ident=?",
                              (board, ident)).fetchone()
            attempt = (item[0] if item else 0) + 1
            wait = max(min(3600, 30 * 2 ** min(7, attempt-1)), result.retry_after)
            db.execute("INSERT OR REPLACE INTO monitor_retries VALUES(?,?,?,?)",
                       (board, ident, finished+wait, attempt))
            _defer_chat(db, finished, result.retry_after)
            return result.status
        # If the response was ambiguous, keep the reservation for an explicit
        # decision, including when this process dies before receiving the ACK.
        db.execute("DELETE FROM monitor_retries WHERE board=? AND ident=?", (board, ident))
        db.execute("UPDATE monitor_state SET send_after=?,refusals=0 WHERE id=1", (finished+2,))
    return result.status


def _defer_chat(db, finished, retry_after):
    count = db.execute("SELECT refusals FROM monitor_state WHERE id=1").fetchone()[0]
    delay = max(2 if count < 2 else min(1800, 30 * 2 ** min(6, count-2)), retry_after)
    db.execute("UPDATE monitor_state SET send_after=?,refusals=refusals+1 WHERE id=1",
               (finished+delay,))


def resolve(board, ident, accepted):
    if not watch.STATE.exists():
        raise ValueError("No monitor database found.")
    with singleton(), closing(connect()) as db:
        return watch._resolve(db, board, ident, accepted)


def _review_links(db, rows):
    """Join only confirmed local captures. A replaced jobs database may reuse IDs."""
    if not rows or not config.DB_PATH.is_file() or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='priority_captures'").fetchone():
        return
    from .catalog import _catalog_id
    try:
        with closing(sqlite3.connect(config.DB_PATH.resolve().as_uri()+"?mode=ro", uri=True,
                                    timeout=0.5)) as jobs:
            jobs.execute("BEGIN")
            has_versions = jobs.execute(
                "SELECT 1 FROM sqlite_master WHERE name='resume_versions'").fetchone()
            for item in rows:
                if not item["live"]:
                    continue
                captured = db.execute("SELECT job_id FROM priority_captures WHERE board=? AND ident=?",
                                      (item["board"], item["ident"])).fetchone()
                if not captured:
                    continue
                record = jobs.execute("SELECT fingerprint,url FROM jobs WHERE id=?",
                                      (captured[0],)).fetchone()
                if not record or record[1] != item["url"]:
                    continue
                item["catalog_id"] = _catalog_id(record[0])
                item["draft_ready"] = bool(has_versions and jobs.execute(
                    "SELECT 1 FROM resume_versions WHERE job_key=? LIMIT 1", (record[0],)).fetchone())
    except sqlite3.Error:
        # A busy or uninitialized Studio should never hide the independent alert history.
        return


def status_report():
    now = int(time.time())
    report = dict(checked_at=now, heartbeat=None, state="not_started", delivery="preview",
                  prepare=False, master_available=False, sources=[], recent=[],
                  signal=dict(enabled=False, attempted=None, result=None, accepted=None))
    if config.hosted() or not watch.STATE.is_file():
        return report
    with closing(sqlite3.connect(watch.STATE.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='monitor_state'").fetchone():
            return report
        db.execute("BEGIN")
        state = db.execute("SELECT * FROM monitor_state WHERE id=1").fetchone()
        if not state:
            return report
        heartbeat = state["heartbeat"]
        status = "running" if -5 <= now-heartbeat <= 90 else "stale"
        report.update(heartbeat=heartbeat, state=status if state["running"] else "stopped",
                      delivery=state["delivery"], prepare=bool(state["prepare"]),
                      master_available=priority_prepare.MASTER.is_file())
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='monitor_options'").fetchone():
            options = db.execute("SELECT * FROM monitor_options WHERE id=1").fetchone()
            if options:
                report.update(scope=options["scope"], change_alerts=bool(options["change_alerts"]),
                              collection=bool(options["collection"]), applications=bool(options["applications"]))
            report["changes"] = [dict(item, detail=json.loads(item["detail"])) for item in db.execute("""
                SELECT e.*,s.company FROM monitor_events e
                JOIN monitor_sources s ON s.board=e.board AND s.enabled=1
                ORDER BY e.id DESC LIMIT 30""")]
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='monitor_signal'").fetchone():
            signal = db.execute("SELECT enabled,attempted,result,accepted FROM monitor_signal").fetchone()
            if signal:
                report["signal"] = dict(signal, enabled=bool(signal["enabled"]))
        due = due_times(db)
        for item in db.execute("""SELECT s.*, b.last_ok, coalesce(sum(p.live),0) AS live,
              count(CASE WHEN p.state IN ('ready','undated') AND p.live=1
              AND p.first_seen>=? AND (p.deadline IS NULL OR p.deadline>?) THEN 1 END) AS pending,
              count(CASE WHEN p.state='sent' THEN 1 END) AS sent,
              count(CASE WHEN p.state='uncertain' THEN 1 END) AS uncertain
              FROM monitor_sources s LEFT JOIN priority_boards b ON b.board=s.board
              LEFT JOIN priority_posts p ON p.board=s.board
              WHERE s.enabled=1 GROUP BY s.board ORDER BY s.company""", (now-watch.DAY,now)):
            errors = [item["last_error"], item["draft_error"]]
            if item["pending"] and state["delivery"] == "telegram" and db.execute(
                    "SELECT 1 FROM monitor_retries WHERE board=? AND due>? LIMIT 1",
                    (item["board"],now)).fetchone():
                errors.append("Telegram declined delivery. Retry queued.")
            report["sources"].append(dict(
                board=item["board"], company=item["company"], last_ok=item["last_ok"],
                next_poll=due[item["board"]] or None, interval_seconds=item["seconds"],
                failures=item["failures"], last_error=" ".join(filter(None,errors)),
                live=item["live"], pending=item["pending"], sent=item["sent"], uncertain=item["uncertain"]))
        report["recent"] = [dict(row) for row in db.execute("""SELECT s.company,p.board,p.ident,
            p.title,p.location,p.url,p.first_seen,p.published,p.state,p.live,r.accepted_at
            FROM priority_posts p JOIN monitor_sources s ON s.board=p.board AND s.enabled=1
            LEFT JOIN monitor_receipts r ON r.board=p.board AND r.ident=p.ident
            WHERE p.state IN ('ready','undated','sent','uncertain','duplicate','screened')
            ORDER BY p.first_seen DESC,p.board,p.ident LIMIT 30""")]
        if "changes" in report:
            for item in report["recent"]:
                if not item["live"]:
                    history = db.execute("SELECT missing FROM monitor_history WHERE board=? AND ident=?",
                                         (item["board"], item["ident"])).fetchone()
                    item["missing_once"] = bool(history and history[0] == 1)
        _review_links(db, report["recent"])
    return report
