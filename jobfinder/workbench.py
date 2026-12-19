"""Run the private morning workflow from one scheduler entry; email is explicit."""

from __future__ import annotations
import argparse
from datetime import datetime, timedelta, timezone
import re
import sys

from . import config, leads, mail_digest, store
from .profile import load_profile


def prepare(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS workbench_runs(
      id INTEGER PRIMARY KEY, started TEXT NOT NULL, finished TEXT, scan_state TEXT NOT NULL,
      received INTEGER NOT NULL DEFAULT 0, new_count INTEGER NOT NULL DEFAULT 0,
      successful INTEGER NOT NULL DEFAULT 0, failures INTEGER NOT NULL DEFAULT 0,
      mail TEXT NOT NULL DEFAULT 'not run', funding TEXT NOT NULL DEFAULT 'not run')""")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS funding_refresh(source TEXT PRIMARY KEY, last_ok TEXT)"""
    )


def scan_active(conn, now=None):
    """Check whether an unfinished scan still owns the shared reservation."""
    now = now or datetime.now(timezone.utc)
    if "collection_run" in {r[1] for r in conn.execute("PRAGMA table_info(workbench_runs)")}:
        # A suspended scheduler retains its OS lock. Do not let a manual
        # request steal the slot merely because two wall-clock hours elapsed.
        if conn.execute(
            """SELECT 1 FROM workbench_runs w JOIN collection_schedules s
               ON s.active_run=w.collection_run
               WHERE s.source='boards' AND w.finished IS NULL LIMIT 1"""
        ).fetchone():
            return True
    return conn.execute(
        """SELECT 1 FROM workbench_runs WHERE finished IS NULL AND started>?
           LIMIT 1""",
        ((now - timedelta(hours=2)).isoformat(timespec="seconds"),),
    ).fetchone() is not None


def page_import_active(conn):
    return conn.execute(
        "SELECT 1 FROM workbench_runs WHERE finished IS NULL AND scan_state='page_import' LIMIT 1"
    ).fetchone() is not None


def interrupt_page_import(conn):
    """Only the process holding the page watch lock may retire a lost import."""
    conn.execute(
        """UPDATE workbench_runs SET finished=?,scan_state='interrupted'
           WHERE finished IS NULL AND scan_state='page_import'""",
        (store.now(),),
    )


def reserve_scan(now=None, *, collection_run=None, page_import=False):
    """Claim the shared scan slot before starting network requests."""
    now = now or datetime.now(timezone.utc)
    with store.session() as conn:
        prepare(conn)
        conn.execute("BEGIN IMMEDIATE")
        if not config.hosted() and page_import_active(conn):
            # The scheduler may restart before the page watcher. Probe its OS
            # lock without waiting, even after a suspend longer than two hours.
            from . import source_watch
            with source_watch.reservation(recover_import=False) as acquired:
                if not acquired:
                    return None
                interrupt_page_import(conn)
        if scan_active(conn, now):
            return None
        if collection_run is not None:
            if "collection_run" not in {r[1] for r in conn.execute("PRAGMA table_info(workbench_runs)")}:
                conn.execute("ALTER TABLE workbench_runs ADD COLUMN collection_run INTEGER")
            return conn.execute(
                """INSERT INTO workbench_runs(started,scan_state,collection_run)
                   VALUES(?,'running',?)""",
                (now.isoformat(timespec="seconds"), collection_run),
            ).lastrowid
        return conn.execute(
            "INSERT INTO workbench_runs(started,scan_state) VALUES(?,?)",
            (now.isoformat(timespec="seconds"), "page_import" if page_import else "running"),
        ).lastrowid


def source_coverage(result):
    """Count source results separately from configuration and skip notes."""
    healthy = sum(bool(re.search(r": \d+ posting\(s\)$", note)) for note in result.notes)
    failures = sum(" failed:" in note for note in result.notes)
    state = (
        "partial"
        if failures and (healthy or result.postings)
        else ("ok" if healthy or result.postings else "failed")
    )
    return state, healthy, failures


def finish_scan(run_id, state, received, new_count, healthy, failures, *,
                delivery="not run", funding="not run"):
    with store.session() as conn:
        conn.execute(
            """UPDATE workbench_runs SET finished=?,scan_state=?,received=?,new_count=?,
         successful=?,failures=?,mail=?,funding=? WHERE id=?""",
            (store.now(), state, received, new_count, healthy, failures, delivery, funding, run_id),
        )


def run(*, send=False, model=False, details=True, sweep=None, mail=None, funding=None, now=None):
    # Reuse the CLI sweep, which owns deduplication, scoring, eligibility and persistence.
    if sweep is None:
        from jf import _sweep as sweep
    mail = mail or mail_digest.run
    funding = funding or leads.sync_funding
    now = now or datetime.now(timezone.utc)
    ts = now.isoformat(timespec="seconds")
    run_id = reserve_scan(now)
    if run_id is None:
        print("Another scan is in progress. If interrupted, its reservation expires after two hours.")
        return 1
    state = "failed"
    received = new_count = healthy = failures = 0
    delivery = "held"
    refresh = "not due"
    try:
        result = sweep(load_profile(), classify=model, fetch_jds=details, verbose=False)
        received = len(result.postings)
        new_count = result.new_count
        state, healthy, failures = source_coverage(result)
    except Exception as exc:
        print("Discovery stopped:", type(exc).__name__, file=sys.stderr)
    try:
        with store.session() as conn:
            due = conn.execute(
                "SELECT COUNT(*) FROM funding_refresh WHERE last_ok>=?",
                ((now - timedelta(days=7)).isoformat(timespec="seconds"),),
            ).fetchone()[0] < len(leads.FEEDS)
        if due:
            # Do network I/O between short independent writes. A failed feed remains due.
            with store.session() as conn:
                results = funding(conn)
                for k, v in results.items():
                    if v["status"] == "ok":
                        conn.execute(
                            """INSERT INTO funding_refresh VALUES(?,?)
                          ON CONFLICT(source) DO UPDATE SET last_ok=excluded.last_ok""",
                            (k, ts),
                        )
            refresh = "ok" if all(v["status"] == "ok" for v in results.values()) else "partial"
    except Exception as exc:
        refresh = "failed"
        print("Funding check stopped:", type(exc).__name__, file=sys.stderr)
    try:
        if state in {"ok", "partial"}:
            coverage = f"Source checks: {healthy} successful, {failures} failed."
            if state == "partial":
                coverage += " Coverage is partial; failed sources may have openings."
            output = mail(
                config.DB_PATH,
                send=send,
                zone=config.env("JF_DIGEST_TZ", "Asia/Kolkata"),
                coverage=coverage,
            )
            delivery = "send checked" if send else "preview"
            print(output)
        else:
            print("No healthy discovery source. Delivery held. Existing jobs were preserved.")
    except Exception as exc:
        delivery = "failed"
        print(
            "Mail step stopped:",
            str(exc) if isinstance(exc, mail_digest.MailError) else type(exc).__name__,
            file=sys.stderr,
        )
    finish_scan(run_id, state, received, new_count, healthy, failures,
                delivery=delivery, funding=refresh)
    print(
        f"Scan {state}; {received} distinct postings, {new_count} new. Source checks {healthy} successful, {failures} failed. Email {delivery}. Funding {refresh}."
    )
    return int(state != "ok" or delivery == "failed" or refresh in {"partial", "failed"})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--send", action="store_true", help="send the personal email when the sweep succeeds"
    )
    p.add_argument(
        "--classify",
        action="store_true",
        help="allow the configured model to review ambiguous experience wording",
    )
    p.add_argument(
        "--no-fetch-jds", action="store_true", help="disable secondary page fetches during gating"
    )
    a = p.parse_args()
    return run(send=a.send, model=a.classify, details=not a.no_fetch_jds)


if __name__ == "__main__":
    raise SystemExit(main())
