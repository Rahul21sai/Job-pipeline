"""Single-use Lever handoffs. Only the extension can act on the employer tab."""
from datetime import datetime, timezone
import hashlib
import json
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import approvals, autofill, catalog, config, resume_workspace as studio, tracker
from .hosted_access import require_owner


def _local(request: Request):
    origin = require_owner(request)
    if (config.hosted() or request.headers.getlist("origin") != [origin]
            or request.headers.getlist("x-roletrail") != ["local"]):
        raise HTTPException(403, "Review the application on this computer.")


router = APIRouter(prefix="/api/autofill", dependencies=[Depends(_local)])
_DIGEST = r"^[a-f0-9]{64}$"


class Selection(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    job: str = Field(min_length=1, max_length=254)


class Reserve(Selection):
    version_id: int = Field(gt=0, lt=2**63)
    target: str = Field(min_length=1, max_length=512)
    pdf_sha256: str = Field(pattern=_DIGEST)
    form_sha256: str = Field(pattern=_DIGEST)
    expires_at: int = Field(gt=0, lt=2**63)


class Resolution(Selection):
    attempt: int = Field(gt=0, lt=2**63)
    outcome: Literal["confirmed", "not_sent", "cancelled"]
    checked: bool
    receipt: str = Field(default="", max_length=200)


def _schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS portal_attempts(
        id INTEGER PRIMARY KEY, job TEXT NOT NULL, target TEXT NOT NULL,
        version INTEGER NOT NULL, sha TEXT NOT NULL, expires INTEGER NOT NULL,
        contact_hash TEXT NOT NULL, form_hash TEXT, started TEXT, tracker_id INTEGER,
        state TEXT NOT NULL CHECK(state IN ('prepared','pending','confirmed','not_sent','cancelled'))
    )""")
    conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS portal_pending ON portal_attempts(job)
                 WHERE state IN ('prepared','pending')""")


def _find(conn, row):
    if not autofill._table_exists(conn, "portal_attempts"):
        return None
    return conn.execute("""SELECT * FROM portal_attempts WHERE job IN
        (SELECT value FROM json_each(?)) AND state IN ('pending','prepared','confirmed')
        ORDER BY CASE state WHEN 'pending' THEN 0 WHEN 'confirmed' THEN 1 ELSE 2 END, id DESC LIMIT 1""",
        (json.dumps(row["alias_ids"]),)).fetchone()


def avoid_duplicate(conn, job):
    existing = _find(conn, job)
    if existing and existing["state"] in {"pending", "confirmed"}:
        raise HTTPException(409, "Check the earlier portal attempt in Autofill before applying again.")


def _verify(conn, row, now, target):
    if not target or urlsplit(target).hostname not in {"jobs.lever.co", "jobs.eu.lever.co"}:
        raise HTTPException(409, "Automatic submission is available for supported Lever forms only.")
    avoid_duplicate(conn, row)
    approvals._check(conn, row, now)
    if autofill._table_exists(conn, "approval_queue") and conn.execute(
        """SELECT 1 FROM approval_queue WHERE job IN (SELECT value FROM json_each(?))
           AND state IN ('queued','reserved')""", (json.dumps(row["alias_ids"]),)
    ).fetchone():
        raise HTTPException(409, "Check the pending email application in Approvals first.")
    studio._schema(conn)
    versions = studio._history(conn, row)
    if not versions or not versions[0]["approved_at"]:
        raise HTTPException(409, "Approve the latest résumé PDF for this role first.")
    version = studio._get(conn, versions[0]["id"])
    if studio.posting_changed(row, version):
        raise HTTPException(409, "The employer posting changed. Review the current résumé again.")
    pdf, problem = studio.version_pdf(version)
    if problem:
        raise HTTPException(409, problem)
    return version["id"], hashlib.sha256(pdf).hexdigest()


def _contact_digest(values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


@router.post("/portal-prepare")
def prepare(payload: Selection):
    now = datetime.now(timezone.utc)
    with tracker.session(write=True) as conn:
        _schema(conn)
        row = catalog._lookup(conn, payload.job)
        try:
            packet = autofill.prepare_packet(conn, payload.job, now=now)
        except autofill.AutofillUnavailable as exc:
            raise HTTPException(409, str(exc)) from None
        version, sha = _verify(conn, row, now, packet["target"])
        # Replacing the packet invalidates the other tab, even for the same PDF.
        conn.execute("""UPDATE portal_attempts SET state='cancelled' WHERE state='prepared'
                      AND job IN (SELECT value FROM json_each(?))""", (json.dumps(row["alias_ids"]),))
        conn.execute("""INSERT INTO portal_attempts(job,target,version,sha,expires,contact_hash,state)
                      VALUES(?,?,?,?,?,?,'prepared')""",
                     (row["catalog_id"], packet["target"], version, sha, packet["expires_at"],
                      _contact_digest(packet["values"])))
        packet["portal"] = {"version_id": version, "pdf_sha256": sha}
        return packet


@router.post("/portal-reserve")
def reserve(payload: Reserve):
    """Reserve under a write lock before touching Submit. Never retry an unknown result."""
    now = datetime.now(timezone.utc)
    stamp = int(now.timestamp()*1000)
    with tracker.session(write=True) as conn:
        row = catalog._lookup(conn, payload.job)
        item = _find(conn, row)
        if not item or item["state"] != "prepared" or not (
            item["expires"] == payload.expires_at and stamp < item["expires"] <= stamp + autofill.PACKET_TTL_MS
            and item["target"] == payload.target and item["sha"] == payload.pdf_sha256
            and item["version"] == payload.version_id
            and item["contact_hash"] == _contact_digest(autofill.get_profile(conn))
        ):
            raise HTTPException(409, "This application changed, expired or was already attempted. Check Autofill.")
        target, _, _ = autofill.job_destination(row, now)
        if target != payload.target or _verify(conn, row, now, target) != (payload.version_id, payload.pdf_sha256):
            raise HTTPException(409, "Review the updated destination and approved résumé again.")
        app = tracker.add_discovered(conn, row["job_id"])
        record = tracker.row(conn, app)
        if record["applied_at"] or record["outcome"] != "prepared":
            raise HTTPException(409, "The application is already in your submission history.")
        conn.execute("""UPDATE portal_attempts SET state='pending',form_hash=?,started=?,tracker_id=?
                        WHERE id=?""", (payload.form_sha256, now.isoformat(), app, item["id"]))
        return {"reserved": True}


@router.post("/portal-status")
def status(payload: Selection):
    with tracker.session() as conn:
        item = _find(conn, catalog._lookup(conn, payload.job))
        if not item:
            return {"state": "idle"}
        state = item["state"]
        if state == "prepared" and item["expires"] <= int(datetime.now(timezone.utc).timestamp()*1000):
            return {"state": "idle"}
        if state == "pending" and tracker.row(conn, item["tracker_id"])["applied_at"]:
            state = "confirmed"
        return {"state": state, "attempt": item["id"], "version": item["version"]}


@router.post("/portal-resolve")
def resolve(payload: Resolution):
    with tracker.session(write=True) as conn:
        item = _find(conn, catalog._lookup(conn, payload.job))
        if (not payload.checked or not item or item["id"] != payload.attempt
                or item["state"] not in {"prepared", "pending"}):
            raise HTTPException(409, "Check the current attempt and employer confirmation first.")
        state = payload.outcome
        if (item["state"] == "prepared") != (state == "cancelled"):
            raise HTTPException(409, "The attempt changed. Refresh and verify the employer result.")
        if state == "cancelled":
            conn.execute("UPDATE portal_attempts SET state='cancelled' WHERE id=?", (item["id"],))
            return {"state": state}
        if tracker.row(conn, item["tracker_id"])["applied_at"]:
            state = "confirmed"
        elif state == "confirmed":
            version = studio._get(conn, item["version"])
            pdf, problem = studio.version_pdf(version)
            if problem or hashlib.sha256(pdf).hexdigest() != item["sha"]:
                raise HTTPException(409, "Record the actual document in Applications.")
            try:
                tracker.record_sent(conn, item["tracker_id"], at=item["started"],
                                    channel="careers_page", source="upload", uploaded=pdf,
                                    name=f"resume-{item['version']}.pdf", receipt=payload.receipt,
                                    posting=item["target"])
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from None
        conn.execute("UPDATE portal_attempts SET state=? WHERE id=?", (state, item["id"]))
        return {"state": state}
