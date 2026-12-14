"""Owner review queue and narrowly scoped, one-use email authorizations.

Level 3 is the default. Level 4 requires a local owner, explicit SMTP setup, a
policy switch, an exact packet authorization and a separately started worker.
Nothing in a catalog import, résumé approval, page view or preview grants consent.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from . import application_email as delivery
from . import autofill, catalog, config, resume_workspace as studio, store, tracker, watch, workflow_agent
from .discover import board_registry
from .discover.base import employer_identity
from .hosted_access import require_owner
from .workspace_ui import workspace

router = APIRouter(dependencies=[Depends(require_owner)])
_UI = Path(__file__).with_name("ui")
_WRITE = [Depends(delivery._local_write)]
_LIFETIME = timedelta(hours=24)


class Switch(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    sender: str = Field(min_length=1, max_length=254)
    daily_cap: int = Field(ge=1, le=20)
    confirmed: bool


class Ticket(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    id: int = Field(ge=1, le=2**63-1)


class Draft(delivery.Preview):
    confirmed: bool


def _local():
    if config.hosted() or not config.is_owner_database(config.DB_PATH):
        raise HTTPException(403, "Level 4 delivery is only available in the local owner workspace.")


def _schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS approval_policy(
        id INTEGER PRIMARY KEY CHECK(id=1), sender TEXT NOT NULL,
        daily_cap INTEGER NOT NULL CHECK(daily_cap BETWEEN 1 AND 20), checked_at TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS approval_queue(
        id INTEGER PRIMARY KEY, job TEXT NOT NULL, company TEXT NOT NULL, title TEXT NOT NULL,
        sender TEXT NOT NULL, recipient TEXT NOT NULL, preview TEXT NOT NULL, version INTEGER NOT NULL,
        authorized TEXT NOT NULL, state TEXT NOT NULL, reason TEXT,
        started TEXT, app INTEGER, message_id TEXT UNIQUE, outcome TEXT,
        subject TEXT, body TEXT, posting TEXT, sha TEXT)""")
    conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS approval_open
        ON approval_queue(job) WHERE state='queued'""")


def _policy(conn):
    if not autofill._table_exists(conn, "approval_policy"):
        return None
    return conn.execute("SELECT * FROM approval_policy WHERE id=1").fetchone()


def _today(conn, now):
    # Count reservations, including refused or uncertain attempts, even after a stop.
    return conn.execute("SELECT count(*) FROM approval_queue WHERE started>=?",
                        (now.date().isoformat(),)).fetchone()[0]


def _recent(stamp, now):
    try:
        return timedelta(0) <= now - datetime.fromisoformat(stamp.replace("Z", "+00:00")) < _LIFETIME
    except (TypeError, ValueError, AttributeError):
        return False


def _watch_guard(job, observed, authorized):
    """Veto a stale packet using committed local events, never a live board request.

    Only the primary ATS board and a matching employer fingerprint count. Missing
    or pre-event watch stores, unwatched jobs and unresolvable identities supply
    no extra evidence. A single missed poll is not a confirmed removal. Events
    committed after reservation cannot retract an email already in flight.
    """
    board = job["source"]
    if board.partition(":")[0] not in board_registry.PLATFORMS:
        return
    # A later catalog refresh cannot silently renew an older authorization.
    # The monitor only records seconds. A tie needs a later observation.
    cutoff = min(int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
                 for s in (observed, authorized) if s)
    try:
        watch.STATE.stat()
        uri = watch.STATE.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=0.2)) as db:
            if not autofill._table_exists(db, "monitor_events"):
                return
            for ident, in db.execute("""SELECT DISTINCT ident FROM monitor_events
                    WHERE board=? AND detected>=?
                    AND kind IN ('edited','no longer listed','deadline passed','relisted')""",
                    (board, cutoff)):
                # An explicit provider ID outranks a reused or outdated URL.
                if not isinstance(ident, str):
                    raise sqlite3.DatabaseError("Unreadable posting identity")
                if ident.startswith("id:"):
                    key = employer_identity(board, "", ident[3:])
                elif ident.startswith("url:"):
                    key = employer_identity("", ident[4:])
                else:
                    continue
                if key == job["catalog_id"]:
                    raise HTTPException(409, "The monitor recorded a posting change. "
                                             "Refresh the employer listing and review the packet again.")
    except FileNotFoundError:
        return
    except (OSError, sqlite3.Error):
        raise HTTPException(409, "Could not check local monitor history. "
                                 "Verify it before authorizing delivery.") from None


def _check(conn, job, now, authorized=None):
    """Match the assessed employer listing and recompute against today's profile."""
    _local()
    if not set(job["alias_ids"]).isdisjoint(catalog._submitted(conn, [job])):
        raise HTTPException(409, "An application is already recorded for this vacancy.")
    if job["identity_review"] or not job.get("job_id"):
        raise HTTPException(409, "Verify the employer and posting identity before applying.")
    current = conn.execute(f"""SELECT last_seen FROM jobs WHERE id=? AND fingerprint=?
        AND assessed_at IS NOT NULL AND eligibility='eligible' AND {store.active_job_sql()} AND {store.verified_eligibility_sql()}""",
                           (job["job_id"], job["catalog_id"])).fetchone()
    if not current or catalog._status(job, now.timestamp()) != "captured":
        raise HTTPException(409, "Automatic submission requires an active employer listing with verified eligibility.")
    if not _recent(current["last_seen"], now):
        raise HTTPException(409, "Refresh the employer listing. Its last observation must be under 24 hours old.")
    _watch_guard(job, current["last_seen"], authorized)
    if catalog._profile_fit(catalog._personalize(job, catalog._profile(), now), "captured") != "matches":
        raise HTTPException(409, "Your current profile does not confirm eligibility. Review this job manually.")
    if delivery.existing_receipt(conn, job):
        raise HTTPException(409, "An email attempt already exists. Review its receipt in Applications.")


@router.post("/api/approvals/enable", dependencies=_WRITE)
def enable(payload: Switch):
    _local()
    settings = delivery._settings()
    if not payload.confirmed or not settings or payload.sender != settings.owner:
        raise HTTPException(409, "Check the sending account and confirm the daily limit.")
    with tracker.session(write=True) as conn:
        _schema(conn)
        if _policy(conn):
            raise HTTPException(409, "Level 4 is already on. Stop it before changing accounts or limits.")
        conn.execute("INSERT INTO approval_policy(id,sender,daily_cap) VALUES(1,?,?)", (payload.sender, payload.daily_cap))
    return {"enabled": True}


@router.post("/api/approvals/stop", dependencies=_WRITE)
def stop():
    _local()
    with tracker.session(write=True) as conn:
        _schema(conn)
        conn.execute("DELETE FROM approval_policy")
        changed = conn.execute("""UPDATE approval_queue SET state='held', reason='Level 4 stopped.'
            WHERE state='queued'""").rowcount
    return {"enabled": False, "cancelled": changed}


@router.post("/api/approvals/draft", dependencies=_WRITE)
def draft(payload: Draft):
    if not payload.confirmed:
        raise HTTPException(422, "Confirm use of the latest saved master résumé.")
    return {"message": workflow_agent._draft(payload.job)}


@router.post("/api/approvals/authorize", dependencies=_WRITE)
def authorize(payload: delivery.Send):
    _local()
    settings = delivery._settings()
    if not settings or not payload.confirmed:
        raise HTTPException(422, "Review the packet and authorize a single email.")
    with tracker.session(write=True) as conn:
        policy = _policy(conn)
        if not policy or policy["sender"] != settings.owner:
            raise HTTPException(409, "Enable Level 4 for this sending account first.")
        job = catalog._lookup(conn, payload.job)
        now = datetime.now(timezone.utc)
        _check(conn, job, now)
        packet, _ = delivery._packet(conn, job, settings)
        if packet["preview_id"] != payload.preview_id:
            raise HTTPException(409, "The reviewed email has changed. Preview the new version.")
        if conn.execute("""SELECT 1 FROM approval_queue WHERE job IN
            (SELECT value FROM json_each(?)) AND state IN ('queued','reserved')""",
                        (json.dumps(job["alias_ids"]),)).fetchone():
            raise HTTPException(409, "This job has already been queued or attempted.")
        ident = conn.execute("""INSERT INTO approval_queue
            (job,company,title,sender,recipient,preview,version,authorized,state)
            VALUES(?,?,?,?,?,?,?,?,'queued')""",
            (job["catalog_id"], job["company"], job["title"], settings.owner, packet["recipient"],
             packet["preview_id"], packet["version"], now.isoformat())).lastrowid
    return {"id": ident, "state": "queued"}


@router.post("/api/approvals/hold", dependencies=_WRITE)
def hold(payload: Ticket):
    _local()
    if not _cancel(payload.id, "Returned to manual review."):
        raise HTTPException(409, "This authorization has already been cancelled or reserved. Check delivery history.")
    return {"state": "held"}


def _cancel(ident, reason):
    with tracker.session(write=True) as conn:
        if not autofill._table_exists(conn, "approval_queue"):
            return False
        return conn.execute("""UPDATE approval_queue SET state='held',reason=?
            WHERE id=? AND state='queued'""", (reason, ident)).rowcount == 1


def _reserve(conn, item, job, packet, app, message_id, started):
    """Runs under delivery's BEGIN IMMEDIATE, before any outbound network call."""
    policy = _policy(conn)
    now = datetime.now(timezone.utc)
    if (not policy or policy["sender"] != packet["sender"] or item["sender"] != packet["sender"]
            or job["catalog_id"] != item["job"] or packet["recipient"] != item["recipient"]
            or packet["preview_id"] != item["preview"] or not _recent(item["authorized"], now)):
        raise HTTPException(409, "Authorization expired or changed. Review the packet again.")
    if _today(conn, datetime.fromisoformat(started)) >= policy["daily_cap"]:
        raise HTTPException(409, "Daily limit reached during reservation. Review before reauthorizing.")
    _check(conn, job, now, item["authorized"])
    updated = conn.execute("""UPDATE approval_queue SET state='reserved',started=?,app=?,message_id=?,
        subject=?,body=?,posting=?,sha=? WHERE id=? AND state='queued' AND preview=?""",
        (started, app, message_id, packet["subject"], packet["body"], packet["posting"],
         packet["sha"], item["id"], packet["preview_id"]))
    if updated.rowcount != 1:
        raise HTTPException(409, "This authorization is no longer active.")


def worker_tick():
    """Attempt at most one authorized packet. Only the monitor calls this function."""
    if config.hosted() or not config.is_owner_database(config.DB_PATH):
        return {"state": "off"}
    with store.session() as conn:
        policy = _policy(conn)
        if not policy:
            return {"state": "off"}
        now = datetime.now(timezone.utc)
        conn.execute("UPDATE approval_policy SET checked_at=? WHERE id=1 AND sender=?",
                     (now.isoformat(), policy["sender"]))
        next_item = conn.execute("SELECT * FROM approval_queue WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
        if not next_item:
            return {"state": "idle"}
        item = dict(next_item)
        if _recent(item["authorized"], now) and _today(conn, now) >= policy["daily_cap"]:
            return {"state": "blocked", "reason": "Daily limit reached."}

    def reserve(conn, job, packet, app, message_id, started):
        _reserve(conn, item, job, packet, app, message_id, started)

    try:
        payload = delivery.Send(job=item["job"], preview_id=item["preview"], confirmed=True)
        receipt = delivery._deliver(payload, authorize=reserve)
    except HTTPException as error:
        _cancel(item["id"], error.detail)
        return {"state": "blocked"}
    # Manual retries can replace a refused receipt. Preserve this attempt's own outcome.
    # A crash or unknown SMTP result leaves a durable reservation. Never replay it.
    with store.session() as conn:
        conn.execute("UPDATE approval_queue SET outcome=? WHERE message_id=?",
                     (receipt["status"], receipt["message_id"]))
    return {"state": receipt["status"], "app": receipt["app"]}


def _journal(conn):
    if not autofill._table_exists(conn, "approval_queue"):
        return [], [], {}
    queue, history, holds = [], [], {}
    receipts = {}
    if autofill._table_exists(conn, "application_email_receipts"):
        receipts = dict(conn.execute("SELECT message_id,state FROM application_email_receipts"))
    seen = set()
    for row in conn.execute("SELECT * FROM approval_queue ORDER BY id DESC"):
        item = dict(row)
        del item["preview"]
        if item["state"] == "queued":
            item["expires"] = (datetime.fromisoformat(item["authorized"]) + _LIFETIME).isoformat()
            queue.append(item)
        elif item["state"] == "held":
            if item["job"] not in seen:
                holds[item["job"]] = item["reason"]
        else:
            item["state"] = receipts.get(item["message_id"], item["outcome"] or "unresolved")
            history.append(item)
        seen.add(item["job"])
    return queue, history, holds


def _reviews(conn, queue, holds, local):
    saved = catalog._saved_ids(conn)
    latest = {}
    if autofill._table_exists(conn, "resume_versions"):
        for row in conn.execute("""SELECT id,job_key,approved_at FROM resume_versions
                WHERE id IN (SELECT MAX(id) FROM resume_versions GROUP BY job_key)"""):
            latest[row["job_key"]] = row
    drafts = {catalog._catalog_id(row[0]) for row in conn.execute(
        """SELECT fingerprint FROM jobs JOIN applications ON jobs.id=applications.job_id
           WHERE applications.applied_at IS NULL AND applications.outcome='prepared'""")}
    include = saved | latest.keys() | drafts | holds.keys()
    if not include:
        return []
    skip = catalog._submitted(conn) | {row["job"] for row in queue}
    rows = []
    now = datetime.now(timezone.utc)
    for job in catalog._rows(conn):
        keys = job["alias_ids"]
        if include.isdisjoint(keys) or not skip.isdisjoint(keys):
            continue
        version = max((latest[k] for k in keys if k in latest), key=lambda row: row["id"], default=None)
        available = catalog._status(job, now.timestamp()) not in catalog._INACTIVE and not job["identity_review"]
        ready = False
        if not available:
            message = "Check the posting status and employer identity."
        elif not version:
            message = "Prepare a résumé from the job description."
        elif not version["approved_at"]:
            message = "Review your latest résumé and approve the PDF."
        elif not local:
            message = "Review the application manually in this workspace."
        elif not delivery.instructions(conn, job):
            message = "The employer has not provided clear, verified email instructions."
        else:
            try:
                _check(conn, job, now)
                if studio.posting_changed(job, studio._get(conn, version["id"])):
                    raise HTTPException(409, "The posting changed. Approve a new résumé version.")
            except HTTPException as error:
                message = error.detail
            else:
                ready = True
                message = "Employer accepts applications by email."
        rows.append({"job": job["catalog_id"], "company": job["company"], "title": job["title"],
                     "location": job.get("location") or "", "version": version["id"] if version else None,
                     "approved": bool(version and version["approved_at"]), "available": available,
                     "ready": ready, "message": message, "hold": next((holds[k] for k in keys if k in holds), "")})
    return sorted(rows, key=lambda item: (not item["ready"], -(item["version"] or 0), item["company"].casefold()))


@router.get("/api/approvals")
def state():
    local = not config.hosted() and config.is_owner_database(config.DB_PATH)
    settings = delivery._settings() if local else None
    with store.session() as conn:
        conn.execute("BEGIN")
        policy = _policy(conn) if local else None
        queue, history, holds = _journal(conn) if local else ([], [], {})
        review = _reviews(conn, queue, holds, local)
        return {"local": local, "sender": settings.owner if settings else "",
                "checked_at": policy["checked_at"] if policy else None,
                "enabled": bool(policy), "account": policy["sender"] if policy else "",
                "daily_cap": policy["daily_cap"] if policy else 1,
                "used": _today(conn, datetime.now(timezone.utc)) if policy else 0,
                "review": review, "queued": queue, "history": history}


@router.get("/api/approvals/{ident}/attachment")
def attachment(ident: int):
    """Read the reserved bytes even after a manual retry or a newer résumé draft."""
    _local()
    with store.session() as conn:
        if not 0 < ident < 2**63 or not autofill._table_exists(conn, "approval_queue"):
            raise HTTPException(404, "No email attachment was reserved.")
        row = conn.execute("""SELECT q.version,q.sha,f.content FROM approval_queue q
            JOIN tracker_files f ON q.sha=f.sha WHERE q.id=? AND q.message_id IS NOT NULL""", (ident,)).fetchone()
    if not row:
        raise HTTPException(404, "No email attachment was reserved.")
    if hashlib.sha256(row["content"]).hexdigest() != row["sha"]:
        raise HTTPException(409, "The stored PDF does not match the original attachment.")
    return Response(row["content"], media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="resume-{row["version"]}.pdf"'})


@router.get("/approvals", response_class=HTMLResponse)
def page():
    markup = workspace((_UI / "approvals.html").read_text(encoding="utf-8"), "approvals")
    return (markup.replace("/* STYLE */", (_UI / "approvals.css").read_text(encoding="utf-8"))
            .replace("/* SCRIPT */", (_UI / "approvals.js").read_text(encoding="utf-8")))
