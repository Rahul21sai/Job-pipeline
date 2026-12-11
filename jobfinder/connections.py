"""Preview or explicitly run RoleTrail's optional owner connections."""

from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from html import escape
import json
from pathlib import Path
import sqlite3
import sys
from uuid import uuid4

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, JSONResponse

from . import catalog, config, database, mail_digest, notify, store
from .workspace_ui import workspace
from .connection_providers import (
    IntegrationError, NotionClient, NotionSettings, RequestRejected, WhatsAppSettings,
    notion_values, opted_in, posting_match, private_http, send_whatsapp,
)

router = APIRouter()
NO_CACHE = {"Cache-Control": "no-store"}
HTML = Path(__file__).with_name("ui") / "connections.html"
NOTION_ENABLED = "JF_NOTION_ENABLED"
WHATSAPP_ENABLED = "JF_WHATSAPP_ENABLED"
NOTION_SCHEMA = """
CREATE TABLE IF NOT EXISTS notion_identity (
    slot INTEGER PRIMARY KEY CHECK (slot=1), ledger TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notion_sync_items (
    target TEXT NOT NULL, item_key TEXT NOT NULL, page_id TEXT,
    state TEXT NOT NULL CHECK (state IN ('creating', 'linked')), last_stage TEXT,
    PRIMARY KEY (target, item_key)
);
CREATE TABLE IF NOT EXISTS notion_sync_result (
    slot INTEGER PRIMARY KEY CHECK (slot=1), recorded TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('completed', 'needs_attention', 'failed'))
);
"""
WHATSAPP_SCHEMA = """
CREATE TABLE IF NOT EXISTS whatsapp_digest (
    day TEXT PRIMARY KEY, recorded TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('reserved', 'accepted'))
);
"""
WHATSAPP_TEMPLATE = (
    "RoleTrail update for {0}. New saved matches: {1}. Saved jobs to review: {2}. "
    "Follow-ups due: {3}. Open your RoleTrail dashboard for details."
)


def _open(path, *, writable=False):
    conn = database.connect(path, read_only=not writable, must_exist=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def _tables(conn):
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _columns(conn, table):
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _application_rows(conn):
    tables = _tables(conn)
    if "applications" not in tables:
        return []
    has_details = "tracker_details" in tables
    has_jobs = "jobs" in tables
    posting = ["NULLIF(d.posting,'')"] if has_details else []
    if has_jobs:
        posting.append("j.url")
    url = f"COALESCE({', '.join(posting)}, NULL)" if posting else "NULL"
    applied = "a.applied_at" if "applied_at" in _columns(conn, "applications") else "NULL"
    follow_up = "d.follow_up" if has_details else "NULL"
    job_join = "LEFT JOIN jobs j ON j.id = a.job_id" if has_jobs else ""
    details_join = "LEFT JOIN tracker_details d ON d.app = a.id" if has_details else ""
    return conn.execute(f"""
        SELECT a.id, a.company, a.role, a.outcome, {applied} AS applied_at,
               {follow_up} AS follow_up, {url} AS job_url
        FROM applications a {job_join} {details_join} ORDER BY a.id
    """).fetchall()


def _ledger(conn):
    if "notion_identity" in _tables(conn):
        row = conn.execute("SELECT ledger FROM notion_identity WHERE slot=1").fetchone()
        if row:
            return row[0]
    return None


def _prefix(ledger):
    return f"roletrail:{ledger}:"


def _notion_preview(conn):
    ledger = _ledger(conn)
    return [
        notion_values(row, f"{_prefix(ledger)}{row['id']}" if ledger else f"Assigned on sync ({row['id']})")
        for row in _application_rows(conn)
    ]


@contextmanager
def _run_lock(path, name):
    if database.hosted():
        database.exists(path)
        try:
            with database.operation_lock(name):
                yield
        except sqlite3.OperationalError:
            raise IntegrationError(
                f"The {name} operation could not acquire or release its hosted lock. "
                "Check for an active or interrupted operation before retrying."
            ) from None
        return
    # An independent SQLite lock lets the tracker keep writing while an
    # integration waits on the network. The OS releases it on process exit.
    resolved = Path(path).resolve()
    if not resolved.is_file():
        raise IntegrationError("The local RoleTrail database is unavailable. Open the dashboard first.")
    lock_path = resolved.with_name(f"{resolved.name}.{name}.sqlite")
    with closing(sqlite3.connect(lock_path, timeout=0)) as lock:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError:
            raise IntegrationError(f"Another {name} operation is running for this database.") from None
        yield


def _require_enabled(name):
    if not opted_in(name):
        raise IntegrationError(f"Set {name}=true in your private environment to opt in.")


def _associate(conn, target, key, page_id, state, stage=None):
    conn.execute("""
        INSERT INTO notion_sync_items (target, item_key, page_id, state, last_stage) VALUES (?,?,?,?,?)
        ON CONFLICT(target, item_key) DO UPDATE SET
            page_id=excluded.page_id, state=excluded.state, last_stage=excluded.last_stage
    """, (target, key, page_id, state, stage))
    conn.commit()


def _release_create(conn, target, key):
    changed = conn.execute("""
        DELETE FROM notion_sync_items WHERE target=? AND item_key=? AND state='creating'
    """, (target, key)).rowcount
    conn.commit()
    return bool(changed)


def _remove_or_verify_error(key):
    return IntegrationError(
        f"Notion could not find the previously linked or pending page for {key}. "
        "Check Notion for the page, including trash. A pending creation can be released "
        "with --release-notion-create only after checking it was never applied."
    )


def _notion_identities(index, rows):
    """Identify collisions across the whole batch before writing even its first row."""
    applications_by_url = defaultdict(set)
    identities = {}
    for row in rows:
        canonical = posting_match(row["job_url"])
        aliases, conflict = index.lookup(row["company"], row["job_url"]) if index else ((), False)
        urls = {posting_match(url) for url in aliases} | {canonical}
        urls.discard("")
        for url in urls:
            applications_by_url[url].add(row["id"])
        identities[row["id"]] = (canonical, urls, conflict)
    shared = {url for url, ids in applications_by_url.items() if len(ids) > 1}
    return identities, shared


def _reconciliation_reason(identity, shared, key, occupied, conflicting_pages):
    canonical, urls, conflict = identity
    if conflict:
        return "The available posting evidence conflicts."
    if conflicting_pages - {canonical}:
        return "A Notion page for this employer and role has conflicting posting evidence."
    if urls & shared:
        return "Multiple local application records refer to this posting."
    for url in sorted(urls):
        keys = occupied.get(url, set())
        if keys and url != canonical:
            return "A Notion page already uses a verified alternate posting link."
        if keys - {"", key}:
            return "Another RoleTrail ID already uses this posting."
        if key in keys and "" in keys:
            return "Both linked and unlinked Notion pages use this posting."
    return None


def _notion_sync(conn, client):
    conn.executescript(NOTION_SCHEMA)
    conn.execute("INSERT OR IGNORE INTO notion_identity VALUES (1, ?)", (uuid4().hex,))
    conn.commit()
    prefix = _prefix(_ledger(conn))
    client.check_schema()
    rows = _application_rows(conn)
    index = None
    if any(row["job_url"] for row in rows):
        tables = _tables(conn)
        if {"jobs", "market_catalog"} <= tables:
            index = catalog.vacancy_alias_index(conn)
        elif "private_opening_evidence" in tables:
            raise IntegrationError("Open the tracker to upgrade its vacancy catalog before syncing.")
    identities, shared = _notion_identities(index, rows)
    cross_source = any(len(urls) > 1 for _, urls, _ in identities.values())
    pages, candidates = client.pages(prefix, include_other_ledgers=cross_source)
    occupied = defaultdict(set)
    for key, page in pages.items():
        occupied[posting_match(page.values["Posting"])].add(key)
    for url, matches in candidates.items():
        occupied[url].update(page.values["RoleTrail ID"] for page in matches.values())
    # Weak employer/title agreement can hold a write for review, never link two records.
    conflicting_pages = defaultdict(set)
    if index:
        remote = list(pages.values()) + [p for matches in candidates.values() for p in matches.values()]
        for page in remote:
            values = page.values
            if index.lookup(values["Company"], values["Posting"])[1]:
                company_role = (values["Company"].strip().casefold(), values["Role"].strip().casefold())
                conflicting_pages[company_role].add(posting_match(values["Posting"]))
    reconciliation = []
    counts = dict(created=0, updated=0, adopted=0, unchanged=0, protected=0)
    receipts = {
        row["item_key"]: row
        for row in conn.execute("SELECT * FROM notion_sync_items WHERE target=?", (client.source,))
    }

    for row in rows:
        key = f"{prefix}{row['id']}"
        company_role = ((row["company"] or "").strip().casefold(), (row["role"] or "").strip().casefold())
        reason = _reconciliation_reason(
            identities[row["id"]], shared, key, occupied, conflicting_pages.get(company_role, set()),
        )
        if reason:
            counts["protected"] += 1
            reconciliation.append({"application_id": row["id"], "reason": reason})
            continue
        desired = notion_values(row, key)
        receipt = receipts.get(key)
        if existing := pages.get(key):
            if receipt and receipt["page_id"] and receipt["page_id"] != existing.id:
                raise IntegrationError(f"The Notion page for {key} has changed. Verify its RoleTrail ID.")
            if existing.archived:
                counts["protected"] += 1
                continue
            stage = desired["Stage"]
            last_stage = receipt["last_stage"] if receipt else None
            if existing.values == desired:
                counts["unchanged"] += 1
            else:
                current = client.get_page(existing.id)
                current_stage = current.values["Stage"]
                if (
                    current.archived or current.values["RoleTrail ID"] != key
                    or (current_stage != stage and (last_stage is None or current_stage != last_stage))
                ):
                    counts["protected"] += 1
                    continue
                client.update(existing.id, desired)
                counts["updated"] += 1
            if not receipt or receipt["state"] != "linked" or stage != last_stage:
                _associate(conn, client.source, key, existing.id, "linked", stage)
            continue

        canonical = posting_match(row["job_url"])
        matching = candidates.get(canonical, {})
        review = [
            page for page in matching.values() if not page.archived and page.values["Stage"] == "Review"
        ]
        if receipt and (not review or len(review) != 1 or receipt["page_id"] != review[0].id):
            raise _remove_or_verify_error(key)
        if receipt and receipt["state"] == "linked":
            raise _remove_or_verify_error(key)
        if len(matching) == 1 and len(review) == 1:
            page = client.get_page(review[0].id)
            if (
                page.archived or page.values["RoleTrail ID"] or page.values["Stage"] != "Review"
                or posting_match(page.values["Posting"]) != canonical
            ):
                counts["protected"] += 1
                continue
            _associate(conn, client.source, key, page.id, "creating", desired["Stage"])
            try:
                client.update(page.id, desired)
            except RequestRejected:
                if not receipt:
                    _release_create(conn, client.source, key)
                raise
            _associate(conn, client.source, key, page.id, "linked", desired["Stage"])
            del matching[page.id]
            counts["adopted"] += 1
        elif matching:
            # An ambiguous seed or a manually advanced page needs an owner decision.
            counts["protected"] += 1
        else:
            _associate(conn, client.source, key, None, "creating", desired["Stage"])
            try:
                page_id = client.create(desired)
            except RequestRejected:
                _release_create(conn, client.source, key)
                raise
            _associate(conn, client.source, key, page_id, "linked", desired["Stage"])
            counts["created"] += 1
    if reconciliation:
        counts["reconciliation"] = reconciliation
    return counts


def _record_notion_result(conn, state):
    conn.execute("INSERT OR REPLACE INTO notion_sync_result VALUES (1,?,?)", (store.now(), state))
    conn.commit()


def sync_notion(path):
    _require_enabled(NOTION_ENABLED)
    settings = NotionSettings.load()
    with _run_lock(path, "Notion"), closing(_open(path, writable=True)) as conn, private_http() as http:
        client = NotionClient(settings, http)
        try:
            counts = _notion_sync(conn, client)
        except IntegrationError:
            _record_notion_result(conn, "failed")
            raise
        _record_notion_result(conn, "needs_attention" if counts["protected"] else "completed")
    return counts


def _stamp(now):
    return now.astimezone(timezone.utc).isoformat(timespec="seconds")


def _whatsapp_values(conn, now, day):
    columns = _columns(conn, "jobs")
    counts = {}
    if {"eligibility", "assessed_at"}.issubset(columns):
        active = ""
        if "source_expires_at" in columns:
            active = "AND " + store.active_job_sql("j")
        counts = dict(conn.execute(f"""
            SELECT eligibility, COUNT(*) FROM jobs j
            WHERE eligibility IN ('eligible','needs_eyeball')
              AND assessed_at >= ? AND assessed_at <= ? {active}
            GROUP BY eligibility
        """, (_stamp(now - timedelta(days=1)), _stamp(now))).fetchall())
    follow_ups = 0
    tables = _tables(conn)
    if {"tracker_details", "applications"}.issubset(tables):
        follow_ups = conn.execute("""
            SELECT COUNT(*) FROM tracker_details d JOIN applications a ON a.id=d.app
            WHERE d.follow_up <= ? AND a.outcome NOT IN ('offer','withdrawn','rejected','ghosted')
        """, (day,)).fetchone()[0]
    if "outreach_log" in tables:
        follow_ups += conn.execute("""
            SELECT COUNT(*) FROM outreach_log WHERE due <= ? AND state IN ('Drafted','Sent by me')
        """, (day,)).fetchone()[0]
    return day, str(counts.get("eligible", 0)), str(counts.get("needs_eyeball", 0)), str(follow_ups)


def _local_day(now):
    zone = mail_digest._zone(config.env("JF_DIGEST_TZ", "Asia/Kolkata"))
    return now.astimezone(zone).date().isoformat()


def send_digest(path, *, now=None):
    _require_enabled(WHATSAPP_ENABLED)
    settings = WhatsAppSettings.load()
    now = now or datetime.now(timezone.utc)
    day = _local_day(now)
    with _run_lock(path, "WhatsApp"), closing(_open(path, writable=True)) as conn:
        conn.executescript(WHATSAPP_SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        pending = conn.execute("SELECT day FROM whatsapp_digest WHERE state='reserved'").fetchone()
        if pending:
            raise IntegrationError(
                f"WhatsApp delivery for {pending[0]} is unresolved. Verify acceptance before resolving it."
            )
        if conn.execute("SELECT 1 FROM whatsapp_digest WHERE day=?", (day,)).fetchone():
            return f"WhatsApp already accepted the digest for {day}."
        values = _whatsapp_values(conn, now, day)
        conn.execute("INSERT INTO whatsapp_digest VALUES (?,?,'reserved')", (day, _stamp(now)))
        conn.commit()
        try:
            with private_http() as http:
                send_whatsapp(settings, values, http)
        except RequestRejected:
            conn.execute("DELETE FROM whatsapp_digest WHERE day=? AND state='reserved'", (day,))
            conn.commit()
            raise
        conn.execute(
            "UPDATE whatsapp_digest SET state='accepted' WHERE day=? AND state='reserved'", (day,)
        )
        conn.commit()
    return f"WhatsApp accepted the digest for {day}."


def resolve_whatsapp(path, day, *, accepted):
    try:
        day = date.fromisoformat(day).isoformat()
    except ValueError:
        raise IntegrationError("Use the reservation date in YYYY-MM-DD format.") from None
    with _run_lock(path, "WhatsApp"), closing(_open(path, writable=True)) as conn:
        conn.executescript(WHATSAPP_SCHEMA)
        statement = "UPDATE whatsapp_digest SET state='accepted'" if accepted else "DELETE FROM whatsapp_digest"
        changed = conn.execute(statement + " WHERE day=? AND state='reserved'", (day,)).rowcount
        conn.commit()
    if not changed:
        raise IntegrationError("There is no unresolved WhatsApp delivery for that date.")
    return "WhatsApp reservation resolved."


def _config_status(load, enabled=None):
    try:
        load()
    except (IntegrationError, mail_digest.MailError):
        return "needs_setup" if enabled is None or opted_in(enabled) else "off"
    if enabled is None:
        return "configured"
    return "ready" if opted_in(enabled) else "off"


def connection_status(path):
    status = {
        "notion": {"state": _config_status(NotionSettings.load, NOTION_ENABLED), "last_run": None},
        "whatsapp": {"state": _config_status(WhatsAppSettings.load, WHATSAPP_ENABLED), "last_run": None},
        "email": {"state": _config_status(mail_digest.Settings.load), "last_run": None},
        "telegram": {"state": "configured" if notify.configured(config) else "needs_setup"},
    }
    if not database.exists(path):
        return status
    try:
        with closing(_open(path)) as conn:
            tables = _tables(conn)
            for channel, table, query in (
                ("notion", "notion_sync_result", "SELECT recorded,state FROM notion_sync_result"),
                ("whatsapp", "whatsapp_digest", "SELECT day,state FROM whatsapp_digest ORDER BY day DESC LIMIT 1"),
                ("email", "owner_digest", "SELECT day,state FROM owner_digest ORDER BY day DESC LIMIT 1"),
            ):
                if table in tables:
                    row = conn.execute(query).fetchone()
                    if row:
                        status[channel]["last_run"] = dict(row)
    except sqlite3.Error:
        status["history_unavailable"] = True
    return status


STATES = {"off": "Off", "needs_setup": "Needs setup", "ready": "Ready", "configured": "Configured"}
RESULTS = {
    "accepted": "Accepted by provider",
    "completed": "Last sync completed",
    "failed": "Last sync failed",
    "needs_attention": "Last sync protected records",
    "reserved": "Delivery needs verification",
    "sent": "Accepted by provider",
}


@router.get("/api/connections", include_in_schema=False)
def api_connections():
    return JSONResponse(connection_status(config.DB_PATH), headers=NO_CACHE)


@router.get("/connections", response_class=HTMLResponse)
def connections_page():
    html = workspace(HTML.read_text(encoding="utf-8"), "sources")
    html = html.replace("/* SOURCE_STYLE */", HTML.with_suffix(".css").read_text(encoding="utf-8"))
    html = html.replace("/* SOURCE_SCRIPT */", HTML.with_suffix(".js").read_text(encoding="utf-8"))
    status = connection_status(config.DB_PATH)
    for channel in ("notion", "whatsapp", "email", "telegram"):
        record = status[channel]
        state = record["state"]
        html = html.replace(f"{{{channel}_state}}", escape(STATES[state]))
        html = html.replace(f"{{{channel}_class}}", escape(state))
        previous = record.get("last_run")
        text = "No local receipt yet."
        if previous:
            day = previous.get("day") or previous.get("recorded", "")[:10]
            text = f"{RESULTS.get(previous['state'], 'Last run recorded')} · {day}"
        elif status.get("history_unavailable"):
            text = "Local history is temporarily unavailable."
        html = html.replace(f"{{{channel}_history}}", escape(text))
    return HTMLResponse(html, headers=NO_CACHE)


def preview(path, *, notion=True, whatsapp=True, now=None):
    now = now or datetime.now(timezone.utc)
    lines = []
    exists = database.exists(path)
    if not exists:
        lines.append("No local RoleTrail database yet.")
    with closing(_open(path) if exists else sqlite3.connect(":memory:")) as conn:
        if notion:
            rows = _notion_preview(conn)
            lines += [f"Notion preview · {len(rows)} tracker record(s)", json.dumps(rows, indent=2, ensure_ascii=False)]
        if whatsapp:
            lines += ["WhatsApp preview", WHATSAPP_TEMPLATE.format(*_whatsapp_values(conn, now, _local_day(now)))]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=config.DB_PATH, help="local database for preview or recovery")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview-notion", action="store_true", help="preview allowed tracker fields")
    mode.add_argument("--preview-whatsapp", action="store_true", help="preview the owner digest")
    mode.add_argument("--check-notion", action="store_true", help="check Notion access and schema")
    mode.add_argument("--sync-notion", action="store_true", help="write tracker records to Notion")
    mode.add_argument("--send-whatsapp", action="store_true", help="send today's digest to the configured owner")
    mode.add_argument("--release-notion-create", metavar="ROLETRAIL_ID", help="release a verified unsent Notion write")
    mode.add_argument("--resolve-whatsapp-accepted", metavar="DATE", help="record verified WhatsApp acceptance")
    mode.add_argument("--resolve-whatsapp-unsent", metavar="DATE", help="release a verified unsent WhatsApp reservation")
    args = parser.parse_args(argv)
    try:
        if (args.sync_notion or args.send_whatsapp) and not config.is_owner_database(args.db):
            raise IntegrationError(
                "Notion sync and WhatsApp delivery require this checkout's database. "
                "Run from the checkout that owns the records and credentials."
            )
        if args.check_notion:
            with private_http() as http:
                NotionClient(NotionSettings.load(), http).check_schema()
            output = "Notion can read the configured data source and the tracker schema is ready."
        elif args.sync_notion:
            counts = sync_notion(args.db)
            reconciliation = counts.pop("reconciliation", [])
            output = "Notion sync · " + ", ".join(f"{value} {name}" for name, value in counts.items())
            for item in reconciliation:
                output += f"\nApplication {item['application_id']} requires review. {item['reason']}"
        elif args.send_whatsapp:
            output = send_digest(args.db)
        elif args.release_notion_create:
            settings = NotionSettings.load()
            with _run_lock(args.db, "Notion"), closing(_open(args.db, writable=True)) as conn:
                if "notion_sync_items" not in _tables(conn) or not _release_create(
                    conn, settings.source, args.release_notion_create
                ):
                    raise IntegrationError("There is no pending Notion write for that RoleTrail ID.")
            output = "Pending Notion write released."
        elif args.resolve_whatsapp_accepted or args.resolve_whatsapp_unsent:
            output = resolve_whatsapp(
                args.db, args.resolve_whatsapp_accepted or args.resolve_whatsapp_unsent,
                accepted=bool(args.resolve_whatsapp_accepted),
            )
        else:
            output = preview(
                args.db, notion=not args.preview_whatsapp, whatsapp=not args.preview_notion
            )
    except (IntegrationError, mail_digest.MailError) as exc:
        print(exc, file=sys.stderr)
        return 1
    except (sqlite3.Error, OSError):
        print("Could not access the local RoleTrail database. Check the database path and permissions.", file=sys.stderr)
        return 1
    print(output)
    return int(args.sync_notion and bool(counts["protected"]))


if __name__ == "__main__":
    raise SystemExit(main())
