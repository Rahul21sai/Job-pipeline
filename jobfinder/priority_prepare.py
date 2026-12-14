"""Turn an opted-in priority observation into a local, unapproved Studio draft."""

from __future__ import annotations

import hashlib
import json
import time

from fastapi import HTTPException

from . import alert_policy, catalog, config, resume_workspace as studio, store, tracker, workflow_agent
from .discover import ats_boards
from .profile import load_profile
from .watch import priority_order

MASTER = config.ROOT / "private" / "priority-master.txt"


def _posting(board, company, raw, observation):
    """Use the exact snapshot that triggered the alert. No additional HTTP call."""
    provider, slug = board.split(":")
    if provider == "page":
        from .discover.base import JobPosting
        if not isinstance(raw, JobPosting) or (raw.source, raw.company) != (board, company):
            raise ValueError("Unexpected career-page record.")
        posting = raw
    else:
        payload = [raw] if provider == "lever" else {"jobs": [raw]}
        [posting] = ats_boards.adapter(provider)(slug, company, get_json=lambda url: payload)
    if posting.url != observation["url"] or posting.title != observation["title"]:
        raise ValueError("The observation and the employer response do not match.")
    posting.source_expires_at = observation["deadline"]
    return posting


def _prepare(posting, job_id, master):
    with store.session() as conn:
        saved = store.get_job(conn, job_id)
        key = catalog._catalog_id(saved["fingerprint"])
        job = catalog._lookup(conn, key)
        studio._schema(conn)
        tracker.prepare(conn)
        path = "/jobs?job=" + key
        if (saved["eligibility"] != "eligible" or job["identity_review"]
                or catalog._status(job, time.time()) in catalog._INACTIVE
                or not posting.description.strip() or posting.description_is_summary
                or (job["url"], job["description"]) != (posting.url, posting.description)):
            return "Check eligibility and employer details", path, None
        if workflow_agent._tracking(conn, job):
            return "Already tracked", path, None
        path = "/resume?job=" + key
        if studio._history(conn, job):
            return "Review existing version", path, None
        if not master:
            return "Add a master in Studio", path, None
        jd = studio._source_jd(studio._snapshot(job))
    # Studio checks version concurrency and allows only complete lines from the master.
    version = studio._prepare(studio.Prepare(job=key, master=master, jd=jd))
    label = "Review draft" if not version["pdf_problem"] else "Review draft and PDF layout"
    return label, path, version["id"]


def capture(db, board, company, raw, now, include_undated, limit, prefer_india):
    """Replay unfinished captures on a subsequent complete, still-live snapshot."""
    from jf import _sweep

    if config.hosted():
        raise ValueError("Priority preparation is local only.")
    # A slow Studio task can finish after a newer poll. Never replay an older
    # description against the newer queue state.
    last = db.execute("SELECT last_ok FROM priority_boards WHERE board=?", (board,)).fetchone()
    if last and last[0] and last[0] > now:
        return []
    db.execute("""CREATE TABLE IF NOT EXISTS priority_captures(
        board TEXT, ident TEXT, created INTEGER, job_id INTEGER, version_id INTEGER,
        outcome TEXT NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(board,ident))""")
    rows = db.execute("""
        SELECT p.*, c.digest FROM priority_posts p LEFT JOIN priority_captures c
          ON p.board=c.board AND p.ident=c.ident
        WHERE p.board=? AND p.live=1 AND p.first_seen>=?
          AND ((p.state IN ('ready','screened','sent','uncertain','duplicate') AND p.published BETWEEN ? AND ?)
               OR (? AND p.published IS NULL AND p.state IN ('undated','screened','sent','uncertain','duplicate')))
        ORDER BY p.first_seen,p.ident
    """, (board, now - 86400, now - 86400, now, include_undated)).fetchall()
    if not rows:
        return []
    # Follow changes during the first day without sending a second notification.
    # Record a fingerprint only, never another copy of the master or raw payload.
    selected, postings, lines = [], [], []
    profile = load_profile()
    based_on = alert_policy.revision(profile)
    master = MASTER.read_text(encoding="utf-8-sig").strip() if MASTER.is_file() else ""
    for row in priority_order(rows, prefer_india):
        try:
            posting = _posting(board, company, raw[row["ident"]], row)
            if posting.description.strip():
                studio._text(posting.description, "the job description")
        except (TypeError, ValueError, KeyError, AttributeError, HTTPException):
            lines.append(f"Skipped an unreadable posting on {board}. It will be checked again.")
            continue
        fields = [posting.title, posting.location, posting.url, posting.description,
                  posting.description_is_summary, posting.employment_type, posting.workplace_type,
                  posting.source_expires_at, posting.requisition_id,
                  bool(master), based_on]
        digest = hashlib.sha256(json.dumps(fields).encode()).hexdigest()
        if row["digest"] != digest:
            selected.append((row, digest))
            postings.append(posting)
        if len(postings) == limit:
            break
    if not postings:
        return lines
    result = _sweep(profile, fetch_jds=False, classify=False, verbose=False,
                    source_runner=lambda *_: (postings, []))
    for (row, digest), posting in zip(selected, postings):
        job_id = result.job_ids.get(id(posting))
        if job_id is None:  # Another item in this snapshot is the canonical posting.
            continue
        try:
            label, path, version = _prepare(posting, job_id, master)
        except (ValueError, HTTPException):
            lines.append(f"Saved job {job_id}. Check the description and master in Studio. Preparation will retry.")
            continue
        with db:
            db.execute("""INSERT INTO priority_captures VALUES (?,?,?,?,?,?,?)
                        ON CONFLICT(board,ident) DO UPDATE SET
                        job_id=excluded.job_id, version_id=coalesce(excluded.version_id,version_id),
                        outcome=excluded.outcome, digest=excluded.digest""",
                       (board, row["ident"], now, job_id, version, label, digest))
        lines.append(f"{label} · {posting.title} · http://127.0.0.1:8765{path}")
    return lines
