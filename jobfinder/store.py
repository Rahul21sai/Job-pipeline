"""SQLite tracker. The local file is the source of truth.

This is what makes the two halves one app: a job discovered by `jf find` keeps
its JD and its extracted keywords, so `jf apply` needs no copy-paste, and the
applications table records what was actually sent with what keyword coverage.
Over enough applications that answers whether coverage correlates with replies.
"""
from __future__ import annotations

import json
import hashlib
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path

from . import config, database
from .discover.base import dedupe, employer_identity, from_employer, posting_url_alias, unstop_identity

_HOSTED_SCHEMA_READY = set()
_HOSTED_SCHEMA_LOCK = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint   TEXT UNIQUE NOT NULL,
    identity_url  TEXT,
    req_id        TEXT,
    source        TEXT NOT NULL,
    company       TEXT NOT NULL,
    title         TEXT NOT NULL,
    location      TEXT,
    url           TEXT,
    description   TEXT,
    description_is_summary INTEGER NOT NULL DEFAULT 0,
    posted_at     TEXT,
    source_expires_at INTEGER,
    first_published TEXT,
    annual_base_min REAL,
    annual_base_currency TEXT,
    workplace_type TEXT,
    employment_type TEXT,
    fit_score     REAL,
    fit_reasons   TEXT,
    status        TEXT NOT NULL DEFAULT 'new',
    first_seen    TEXT NOT NULL,
    last_seen     TEXT NOT NULL,
    eligibility        TEXT,
    eligibility_reasons TEXT,
    assessed_at        TEXT
);

CREATE TABLE IF NOT EXISTS market_catalog (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT UNIQUE NOT NULL,
    source TEXT NOT NULL,
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT,
    url TEXT,
    description TEXT,
    description_is_summary INTEGER NOT NULL DEFAULT 0,
    posted_at TEXT,
    first_published TEXT,
    source_expires_at INTEGER,
    req_id TEXT,
    employment_type TEXT,
    workplace_type TEXT,
    annual_base_min REAL,
    annual_base_currency TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vacancy_source_history (
    fingerprint TEXT NOT NULL,
    company TEXT NOT NULL,
    source TEXT NOT NULL,
    url TEXT NOT NULL,
    posting_id TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    PRIMARY KEY(fingerprint, company, source, url)
);

CREATE TABLE IF NOT EXISTS catalog_bookmarks (
    catalog_id TEXT PRIMARY KEY,
    saved_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS applications (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id         INTEGER REFERENCES jobs(id),
    company        TEXT NOT NULL,
    role           TEXT NOT NULL,
    pdf_path       TEXT,
    tex_path       TEXT,
    subject        TEXT,
    keywords       TEXT,
    ats_coverage   REAL,
    page_count     INTEGER,
    guard_report   TEXT,
    provider       TEXT,
    model          TEXT,
    input_tokens   INTEGER,
    output_tokens  INTEGER,
    outcome        TEXT NOT NULL DEFAULT 'prepared',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    channel           TEXT,
    applied_at        TEXT,
    first_response_at TEXT,
    response_kind     TEXT,
    resume_version    TEXT
);

CREATE INDEX IF NOT EXISTS idx_jobs_status    ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_fit       ON jobs(fit_score DESC);
CREATE INDEX IF NOT EXISTS idx_apps_job       ON applications(job_id);
CREATE INDEX IF NOT EXISTS idx_apps_outcome   ON applications(outcome);
-- idx_jobs_eligibility is deliberately NOT here. This script runs before
-- _migrate(), so on a database created before the eligibility columns existed
-- the index would reference a column that has not been added yet and every
-- connect() would fail. _migrate() creates it after the ALTER TABLEs.
"""

# Application lifecycle. 'prepared' means a PDF exists but nothing was sent.
OUTCOMES = ("prepared", "applied", "screen", "interview", "offer",
            "rejected", "ghosted", "withdrawn")

# How a rejection happened, which is more informative than that it happened.
# Sub-hour means an ATS form-answer knockout — a field value, not the resume.
# Days means a human read it. Silence means queue filtering.
RESPONSE_KINDS = ("knockout", "human", "silence")

# Where the eligibility gate (jobfinder/eligibility.py) puts a requisition.
ELIGIBILITY_BUCKETS = ("eligible", "needs_eyeball", "rejected")

# Additive-only schema upgrade. The live database is the source of truth: it
# holds thousands of job rows from sweeps that take twenty minutes of live
# fetching to reproduce, so columns are added and nothing is ever dropped,
# renamed or recreated.
# The first and second complete checks of the employer board that missed a job.
LISTING_COLUMNS = (
    ("requisition_id", "TEXT"),
    ("missing_since", "INTEGER"),
    ("delisted_at", "INTEGER"),
)
NEW_COLUMNS: dict[str, tuple[tuple[str, str], ...]] = {
    "jobs": (
        ("identity_url", "TEXT"),
        ("req_id", "TEXT"),
        ("description_is_summary", "INTEGER NOT NULL DEFAULT 0"),
        ("source_expires_at", "INTEGER"),
        ("first_published", "TEXT"),
        ("annual_base_min", "REAL"),
        ("annual_base_currency", "TEXT"),
        ("workplace_type", "TEXT"),
        ("employment_type", "TEXT"),
        *LISTING_COLUMNS,
        ("eligibility", "TEXT"),
        ("eligibility_reasons", "TEXT"),
        ("assessed_at", "TEXT"),
    ),
    "market_catalog": (*LISTING_COLUMNS, ("department", "TEXT")),
    "tracker_role_snapshots": (("location", "TEXT"), ("source", "TEXT")),
    "applications": (
        ("channel", "TEXT"),
        ("applied_at", "TEXT"),
        ("first_response_at", "TEXT"),
        ("response_kind", "TEXT"),
        ("resume_version", "TEXT"),
    ),
}

# An application with outcome 'prepared' and no applied_at was never actually
# sent, so it is not part of any funnel. Counting drafts as sent understates
# every conversion rate, which is how a channel that works gets killed.
_SENT = "(outcome != 'prepared' OR applied_at IS NOT NULL)"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def active_job_sql(alias: str = "jobs") -> str:
    """SQL condition for live listings. Callers supply a fixed table alias."""
    expires = f"{alias}.source_expires_at"
    return (f"({expires} IS NULL OR {expires} > CAST(strftime('%s', 'now') AS INTEGER))"
            f" AND {alias}.status NOT IN ('archived','closed','expired','withdrawn')"
            f" AND {alias}.delisted_at IS NULL"
            f" AND {alias}.fingerprint NOT LIKE 'historical:%'"
            f" AND ({alias}.fingerprint LIKE 'board:%' OR NOT EXISTS ("
            f" SELECT 1 FROM jobs authoritative WHERE authoritative.identity_url = {alias}.identity_url"
            " AND authoritative.fingerprint LIKE 'board:%'))")


def verified_eligibility_sql(alias: str = "jobs") -> str:
    """Hold old degree assumptions back from automatic recommendations."""
    return (f"({alias}.eligibility <> 'eligible' OR COALESCE({alias}.eligibility_reasons, '')"
            " NOT LIKE '%degree-substitutable%')")


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _migrate(conn: sqlite3.Connection) -> None:
    """Bring an older database up to the current schema, additively.

    `CREATE TABLE IF NOT EXISTS` silently skips a table that already exists, so
    a database created before the eligibility and channel columns existed never
    gets them from SCHEMA alone. Each missing column is added with ALTER TABLE
    guarded by PRAGMA table_info; nothing is dropped, renamed or recreated.
    Idempotent by construction, so it runs on every connect().
    """
    for table, columns in NEW_COLUMNS.items():
        existing = _table_columns(conn, table)
        if not existing:            # table absent; SCHEMA above just made it
            continue
        if any(name not in existing for name, _ in columns) and not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
            existing = _table_columns(conn, table)
        for name, declaration in columns:
            if name not in existing:
                conn.execute(
                    f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")

                if table == "jobs" and name == "employment_type":
                    conn.execute("""UPDATE jobs SET employment_type=(
                        SELECT m.employment_type FROM market_catalog m
                        WHERE m.fingerprint=jobs.fingerprint AND m.source=jobs.source)""")
                if table == "jobs" and name == "identity_url":
                    legacy = conn.execute("SELECT id,url FROM jobs").fetchall()
                    conn.executemany("UPDATE jobs SET identity_url=? WHERE id=?",
                                     ((posting_url_alias(url) or None, jid) for jid, url in legacy))

    conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_identity_url ON jobs(identity_url)")
    # Only safe once the column above exists, which is why it is not in SCHEMA.
    conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_eligibility "
                 "ON jobs(eligibility)")
    # Committed here rather than left to the caller: connect() is also used
    # outside session(), and an uncommitted ALTER TABLE is rolled back on close,
    # which would leave the database unmigrated every single run.
    conn.commit()


def connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    path = Path(db_path or config.DB_PATH)
    database.prepare_parent(path)
    conn = database.connect(path)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        if database.hosted():
            url, token = database._settings()
            identity = (url, hashlib.sha256(token.encode()).digest(), str(path.resolve()))
            # Functions may handle concurrent requests in one process. Mark the
            # immutable deployment schema ready only after every migration commits.
            with _HOSTED_SCHEMA_LOCK:
                if identity not in _HOSTED_SCHEMA_READY:
                    conn.executescript(SCHEMA)
                    _migrate(conn)
                    _HOSTED_SCHEMA_READY.add(identity)
        else:
            conn.executescript(SCHEMA)
            _migrate(conn)
        return conn
    except BaseException:
        conn.close()
        raise


@contextmanager
def session(db_path: str | Path | None = None):
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def retry_busy(operation):
    """Retry only local lock conflicts, after the operation has rolled back.

    SQLite already waits up to five seconds per lock acquisition. Two short
    pauses allow a competing monitor or dashboard writer to finish. Never
    replay a hosted operation or retry constraint, disk, or data errors.
    """
    for attempt in range(3):
        try:
            return operation()
        except sqlite3.OperationalError as exc:
            code = getattr(exc, "sqlite_errorcode", 0)
            if (attempt == 2 or database.hosted()
                    or (code & 0xff) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)):
                raise
            time.sleep(0.15 * (attempt + 1))


@contextmanager
def discovery_writer(*, batched, guard):
    """Share one local connection across short transactions, never across workers.

    Only database work belongs in a retried callback. Return pending updates to
    the caller, which publishes them after the commit. Keep guarded transactions
    on their existing single-use sessions and never replay an external lease.
    """
    if not batched or guard is not None or database.hosted():
        def once(save, rows):
            with session() as conn:
                conn.execute("BEGIN IMMEDIATE")
                if guard is not None:
                    guard(conn)
                return save(conn, rows)
        yield once
        return

    conn = retry_busy(connect)
    try:
        def write(save, rows):
            def transaction():
                # sqlite3.Connection rolls back both failed bodies and failed
                # commits, leaving the connection ready for the next attempt.
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    return save(conn, rows)
            return retry_busy(transaction)
        yield write
    finally:
        conn.close()


def _remember_posting_sources(conn, postings, stamp):
    from .vacancy_identity import public_alias_url

    def observations():
        for posting in postings:
            fingerprint = posting.fingerprint
            if not fingerprint.startswith("board:"):
                continue
            if url := public_alias_url(posting.url):
                yield (fingerprint, posting.company, posting.source, url,
                       str(getattr(posting, "req_id", "") or getattr(posting, "board_posting_id", "") or ""), stamp, stamp)

    conn.executemany("""
        INSERT INTO vacancy_source_history VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(fingerprint, company, source, url) DO UPDATE SET
            last_seen=MAX(last_seen, excluded.last_seen),
            posting_id=COALESCE(NULLIF(excluded.posting_id, ''), posting_id)
    """, observations())


def _storage_fingerprint(conn, posting):
    """Preserve old bookmarks, drafts and tracker links on an exact Unstop replay."""
    key = posting.fingerprint
    if not key.startswith("unstop:") or unstop_identity(posting.url) != key:
        return key
    # Pre-upgrade rows used a 20-character title/location hash. Never attach
    # another listing to that history based only on a similar title or company.
    matches = conn.execute(
        """SELECT fingerprint FROM jobs WHERE fingerprint=? OR (
           source='unstop' AND identity_url=? AND length(fingerprint)=20
           AND fingerprint NOT LIKE '%:%') LIMIT 2""",
        (key, posting_url_alias(posting.url)),
    ).fetchall()
    return matches[0][0] if len(matches) == 1 else key


def save_market_catalog(conn, postings, *, personal_fingerprints) -> None:
    """Retain board results for browsing using only information from the scan."""
    stamp = now()
    postings = list(postings)
    _remember_posting_sources(conn, postings, stamp)

    def records():
        for p in dedupe(postings):
            key = _storage_fingerprint(conn, p)
            if key.startswith("board:") and not from_employer(p.source):
                # A syndicated replay can add provenance above, but it cannot
                # replace an employer's metadata or revive a withdrawn role.
                prior = conn.execute("SELECT source FROM market_catalog WHERE fingerprint=?", (key,)).fetchone()
                if prior and from_employer(prior[0]):
                    continue
            yield (key, p.source, p.company, p.title, p.location, p.url,
                   "" if key in personal_fingerprints else p.description,
                   p.description_is_summary, p.posted_at, p.first_published, p.source_expires_at,
                   p.req_id, p.employment_type, p.workplace_type, p.annual_base_min,
                   p.annual_base_currency, stamp, stamp, p.requisition_id, getattr(p, "department", ""))

    conn.executemany(
        """INSERT INTO market_catalog (
            fingerprint, source, company, title, location, url, description,
            description_is_summary, posted_at, first_published, source_expires_at,
            req_id, employment_type, workplace_type, annual_base_min,
            annual_base_currency, first_seen, last_seen, requisition_id, department
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(fingerprint) DO UPDATE SET
            department = excluded.department,
            missing_since = NULL, delisted_at = NULL, requisition_id = excluded.requisition_id,
            source = excluded.source, company = excluded.company,
            title = excluded.title, location = excluded.location, url = excluded.url,
            description = CASE WHEN excluded.source='jobsinblr' AND excluded.description_is_summary=1
                AND market_catalog.description_is_summary=0 AND market_catalog.description <> ''
                THEN market_catalog.description ELSE excluded.description END,
            description_is_summary = CASE WHEN excluded.source='jobsinblr' AND excluded.description_is_summary=1
                AND market_catalog.description_is_summary=0 AND market_catalog.description <> ''
                THEN 0 ELSE excluded.description_is_summary END,
            posted_at = excluded.posted_at, first_published = excluded.first_published,
            source_expires_at = CASE WHEN market_catalog.source=excluded.source
                AND market_catalog.url=excluded.url
                THEN COALESCE(excluded.source_expires_at, market_catalog.source_expires_at)
                ELSE excluded.source_expires_at END, req_id = excluded.req_id,
            employment_type = excluded.employment_type, workplace_type = excluded.workplace_type,
            annual_base_min = excluded.annual_base_min,
            annual_base_currency = excluded.annual_base_currency,
            last_seen = excluded.last_seen
        WHERE NOT (excluded.source IN ('earlyapply','clanx','page:verified')
                   AND market_catalog.source NOT IN ('earlyapply','clanx','page:verified'))""",
        records(),
    )


# ── Jobs ─────────────────────────────────────────────────────────────────────
def upsert_job(conn: sqlite3.Connection, job) -> tuple[int, bool]:
    """Insert or refresh a posting. Returns (job_id, is_new)."""
    jid, previous = _upsert_job(conn, job)
    return jid, previous is None


def _upsert_job(conn, job):
    stamp = now()
    fp = _storage_fingerprint(conn, job)
    _remember_posting_sources(conn, (job,), stamp)
    alias = posting_url_alias(job.url)
    existing = conn.execute("SELECT * FROM jobs WHERE fingerprint=?", (fp,)).fetchone()
    # A title-only row from an old database might already carry a provable
    # employer URL. Never let an indistinguishable aggregator listing overwrite
    # that row (and thereby retarget an existing application).
    if existing and not fp.startswith("board:"):
        protected = employer_identity(existing["source"], existing["url"])
        if protected and protected != fp and alias != posting_url_alias(existing["url"]):
            # If that strong ID already has another row, preserve this older
            # row under a unique archival key. Never guess which FK to move.
            conflict = conn.execute("SELECT 1 FROM jobs WHERE fingerprint=?", (protected,)).fetchone()
            new_fp = f"historical:{existing['id']}" if conflict else protected
            conn.execute("UPDATE jobs SET fingerprint=? WHERE id=?", (new_fp, existing["id"]))
            existing = None
    if existing is None and fp.startswith("board:") and alias:
        # Promote only one exactly matching historical URL. Updating its
        # fingerprint in place preserves foreign keys, state and first_seen.
        matches = conn.execute("SELECT * FROM jobs WHERE identity_url=? LIMIT 2",
                               (alias,)).fetchall()
        if len(matches) == 1 and not matches[0]["fingerprint"].startswith(("board:", "historical:")):
            existing = matches[0]
            conn.execute("UPDATE jobs SET fingerprint=? WHERE id=?", (fp, existing["id"]))

    if existing and fp.startswith("board:") and from_employer(existing["source"]) and (
            not from_employer(job.source)):
        # A syndicated echo cannot replace the employer URL, salary or dates.
        return existing["id"], existing

    published = getattr(job, "first_published", "")
    base_min = getattr(job, "annual_base_min", None)
    currency = getattr(job, "annual_base_currency", "")
    workplace = getattr(job, "workplace_type", "")
    employment = getattr(job, "employment_type", "")
    expires = getattr(job, "source_expires_at", None)
    description = job.description
    summary = bool(getattr(job, "description_is_summary", False))
    req = (getattr(job, "req_id", "") or None) if from_employer(job.source) else None
    if existing:
        # The active URL, source and source-derived dates/compensation travel
        # together. Fingerprints may join a career board and an aggregator.
        # Do not attribute the first source's date or salary to a new URL.
        # company, title and location are refreshed rather than preserved: the
        # fingerprint normalises them, so "veeva" and "Veeva" collapse to the
        # same row and the stored display name would otherwise stay whatever
        # was seen first. Same for fit_reasons, which change when the scoring
        # rules change.
        url, source, stamp_source = job.url, job.source, job.posted_at
        if not url and existing["url"]:
            url, source, stamp_source = (existing["url"], existing["source"], existing["posted_at"])
            employment = existing["employment_type"]
            published, base_min, currency, workplace, expires = (existing[k] for k in (
                "first_published", "annual_base_min", "annual_base_currency", "workplace_type",
                "source_expires_at"))
        elif source == existing["source"] and url == existing["url"]:
            published = published or existing["first_published"]
            expires = expires if expires is not None else existing["source_expires_at"]
        if not req and source == existing["source"]:
            req = existing["req_id"]
        location = job.location
        same_version = (source, url, stamp_source) == (
            existing["source"], existing["url"], existing["posted_at"])
        missing_details = not (description or "").strip() or summary
        if (same_version and missing_details and existing["description"]
                and not existing["description_is_summary"]):
            description = existing["description"]
            summary = existing["description_is_summary"]
            if not location or re.fullmatch(r"\d+\s+locations?", location.strip(), re.I):
                location = existing["location"] or location
        conn.execute(
            """UPDATE jobs SET last_seen = ?, url = ?, identity_url = ?, source = ?, posted_at = ?,
               first_published = ?, annual_base_min = ?, annual_base_currency = ?, workplace_type = ?, employment_type = ?,
               source_expires_at = ?, company = ?, title = ?, location = ?,
               description = ?, description_is_summary = ?, req_id = ?,
               requisition_id = COALESCE(NULLIF(?, ''), requisition_id),
               missing_since = NULL, delisted_at = NULL,
               fit_score = COALESCE(?, fit_score),
               fit_reasons = COALESCE(?, fit_reasons)
               WHERE id = ?""",
            (stamp, url, posting_url_alias(url) or None, source, stamp_source, published, base_min,
             currency, workplace, employment, expires, job.company, job.title, location,
             description, summary, req, getattr(job, "requisition_id", ""), job.fit_score,
             json.dumps(job.fit_reasons) if job.fit_reasons else None,
             existing["id"]),
        )
        return existing["id"], existing

    cursor = conn.execute(
        """INSERT INTO jobs (fingerprint, identity_url, source, company, title, location, url,
                             description, description_is_summary, posted_at, source_expires_at,
                             fit_score, fit_reasons,
                             first_seen, last_seen, first_published,
                             annual_base_min, annual_base_currency, workplace_type, employment_type, req_id,
                             requisition_id)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (fp, alias or None, job.source, job.company, job.title, job.location,
         job.url, description, summary, job.posted_at, expires, job.fit_score,
         json.dumps(job.fit_reasons) if job.fit_reasons else None,
         stamp, stamp, published, base_min, currency, workplace, employment, req,
         getattr(job, "requisition_id", "")),
    )
    return cursor.lastrowid, None


def sync_listings(conn, board, live, checked, read, profile):
    """Apply one complete employer snapshot to existing records only.

    A missing ID needs two complete checks. A return must refresh its terms
    before it re-enters the feed. The worker's 24-hour alert window and
    draft limits do not apply to existing jobs.
    """
    from . import eligibility, scoring

    # The observation and any change event have the same time, even if it
    # takes a while for the jobs database to become available.
    stamp = datetime.fromtimestamp(checked, timezone.utc).isoformat(timespec="seconds")
    tables = {}
    withdrawals = []
    edits = []
    for table in ("jobs", "market_catalog"):
        rows = conn.execute(f"SELECT * FROM {table} WHERE source=? AND fingerprint LIKE 'board:%'",
                            (board,)).fetchall()
        for row in rows:
            key = row["fingerprint"]
            if key in live:
                tables.setdefault(key, {})[table] = row
                continue
            missing = row["missing_since"]
            if missing is None:
                withdrawals.append((table, "missing_since", row["id"]))
            elif row["delisted_at"] is None and missing < checked:
                withdrawals.append((table, "delisted_at", row["id"]))

    confirmed = {"jobs": [], "market_catalog": []}
    for key, saved in tables.items():
        try:
            posting = read(key)
        except (KeyError, TypeError, AttributeError, ValueError):
            # An unreadable item cannot establish a return after a withdrawal.
            continue
        if posting.fingerprint != key or posting.source != board:
            continue
        fields = {name: getattr(posting, name) for name in (
            "title", "location", "url", "description", "description_is_summary", "workplace_type",
            "employment_type", "source_expires_at", "requisition_id", "posted_at", "first_published",
            "annual_base_min", "annual_base_currency")}
        for table, old in saved.items():
            # Store a personal job's full description only once.
            current = fields.copy()
            if table == "market_catalog" and "jobs" in saved:
                current["description"] = ""
            if old["missing_since"] is None and all(
                    old[name] == value or (old[name] is None and value == "")
                    for name, value in current.items()):
                confirmed[table].append(old["id"])
                continue
            assessment = None
            if table == "jobs":
                current["identity_url"] = posting_url_alias(posting.url) or None
                verdict = eligibility.assess(posting, profile, config.ELIGIBILITY)
                previous = old["assessed_at"] if verdict.bucket == old["eligibility"] else None
                score, reasons = scoring.fit_score(posting, profile)
                assessment = (verdict, previous, score, reasons)
            edits.append((table, old["id"], current, assessment, posting if old["url"] != posting.url else None))

    # Acquire the writer only after the last potentially slow posting parse.
    # Keep withdrawals, edits and confirmations atomic for this snapshot.
    for table, column, jid in withdrawals:
        conn.execute(f"UPDATE {table} SET {column}=? WHERE id=?", (checked, jid))
    for table, jid, current, assessment, moved in edits:
        if assessment is not None:
            verdict, previous, score, reasons = assessment
            set_eligibility(conn, jid, verdict.bucket, verdict.reasons, assessed_at=previous)
            set_fit_score(conn, jid, score, reasons)
        changes = ", ".join(name + "=?" for name in current)
        conn.execute(f"""UPDATE {table} SET {changes}, last_seen=?, missing_since=NULL,
                         delisted_at=NULL WHERE id=?""", (*current.values(), stamp, jid))
        if moved is not None:
            _remember_posting_sources(conn, (moved,), stamp)

    # Confirm earlier edits without renewing their assessment or triggering
    # another digest. A distinct later observation clears a same-second tie.
    for table, ids in confirmed.items():
        if ids:
            conn.execute(f"""UPDATE {table} SET last_seen=? WHERE last_seen<?
                             AND id IN (SELECT value FROM json_each(?))""", (stamp, stamp, json.dumps(ids)))


ELIGIBILITY_FIELDS = (
    "source", "url", "posted_at", "title", "location", "description", "description_is_summary",
    "workplace_type", "employment_type", "source_expires_at",
)


def eligibility_evidence(row):
    return tuple(row[k] for k in ELIGIBILITY_FIELDS)


def save_discovered_job(conn, posting):
    jid, previous = _upsert_job(conn, posting)
    current = get_job(conn, jid)
    if previous is not None and eligibility_evidence(previous) != eligibility_evidence(current):
        # Detail requests run outside this transaction. Hold the old verdict
        # back until the changed posting has been assessed.
        conn.execute("UPDATE jobs SET eligibility=NULL, eligibility_reasons=NULL, assessed_at=NULL "
                     "WHERE id=?", (jid,))
    return current, previous


def get_job(conn: sqlite3.Connection, job_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()


def list_jobs(conn, status: str | None = None, limit: int = 50,
              min_score: float | None = None) -> list[sqlite3.Row]:
    query = f"SELECT * FROM jobs WHERE {active_job_sql()}"
    params: list = []
    if status:
        query += " AND status = ?"
        params.append(status)
    if min_score is not None:
        query += " AND fit_score >= ?"
        params.append(min_score)
    query += " ORDER BY fit_score DESC NULLS LAST, last_seen DESC LIMIT ?"
    params.append(limit)
    return conn.execute(query, params).fetchall()


def set_job_status(conn, job_id: int, status: str) -> None:
    conn.execute("UPDATE jobs SET status = ? WHERE id = ?", (status, job_id))


def set_job_details(conn, job_id: int, description: str, location: str, *, summary=False) -> None:
    conn.execute("UPDATE jobs SET description = ?, location = ?, description_is_summary = ? WHERE id = ?",
                 (description, location, summary, job_id))


# ── Eligibility ──────────────────────────────────────────────────────────────
def set_eligibility(conn, job_id: int, bucket: str,
                    reasons: list[str], *, assessed_at: str | None = None) -> None:
    """Record the gate's verdict for one requisition.

    `assessed_at` is stamped here rather than derived, because eligibility is
    clock-dependent — candidate years of experience grow — so the digest needs
    to know *when* a verdict was reached to spot newly eligible reqs.
    """
    if bucket not in ELIGIBILITY_BUCKETS:
        raise ValueError(f"bucket must be one of {ELIGIBILITY_BUCKETS}")
    conn.execute(
        """UPDATE jobs SET eligibility = ?, eligibility_reasons = ?,
           assessed_at = ? WHERE id = ?""",
        (bucket, json.dumps(list(reasons or [])), assessed_at or now(), job_id),
    )


def set_fit_score(conn, job_id: int, score: float,
                  reasons: list[str]) -> None:
    """Rewrite a stored fit score after a scoring-rule change.

    Not upsert_job: that also bumps `last_seen`, which means "last seen in a
    sweep", and a re-score fetched nothing. Stored scores do not follow a rule
    change on their own - after the QA-steering fix the live rows kept ranking
    "Associate Software Engineer - Test Automation" first until rescored.
    """
    conn.execute("UPDATE jobs SET fit_score = ?, fit_reasons = ? WHERE id = ?",
                 (score, json.dumps(list(reasons)) if reasons else None,
                  job_id))


def refresh_reasons(conn, job_id: int, reasons: list[str]) -> None:
    """Rewrite the explanation of a verdict WITHOUT re-stamping it.

    For a requisition whose bucket did not move. `assessed_at` records when the
    bucket was *reached*, and store.newly_eligible reads it to decide what is
    news - so re-stamping an unchanged verdict would make every eligible
    requisition "new" again and re-alert all of them in the next morning brief.

    But the reasons still have to be refreshable: they embed a computed
    years-of-experience figure, and after the config-read bug they said "has
    0.0y" on rows where the real figure is 0.9y. A wrong explanation on a right
    verdict is still a wrong thing shown to a person.
    """
    conn.execute("UPDATE jobs SET eligibility_reasons = ? WHERE id = ?",
                 (json.dumps(list(reasons or [])), job_id))


def list_by_eligibility(conn, bucket: str, limit: int = 50, *, title_filter=None) -> list:
    rows = conn.execute(
        f"""SELECT * FROM jobs WHERE eligibility = ? AND {active_job_sql()}
           AND {verified_eligibility_sql()}
           ORDER BY fit_score DESC NULLS LAST, last_seen DESC LIMIT ?""",
        (bucket, limit if title_filter is None else -1),
    )
    if title_filter is None:
        return rows.fetchall()
    matches = (row for row in rows if title_filter(row["title"]))
    return list(islice(matches, limit if limit >= 0 else None))


def newly_eligible(conn, since: str) -> list:
    """Requisitions that became eligible after `since` — the alert feed.

    `assessed_at` is always UTC ISO-8601 from now(), so the string comparison is
    chronological.
    """
    return conn.execute(
        f"""SELECT * FROM jobs
           WHERE eligibility = 'eligible' AND assessed_at > ? AND {active_job_sql()}
           AND {verified_eligibility_sql()}
           ORDER BY assessed_at DESC, fit_score DESC NULLS LAST""",
        (since,),
    ).fetchall()


# ── Applications ─────────────────────────────────────────────────────────────
def record_application(conn, **fields) -> int:
    fields.setdefault("outcome", "prepared")
    keywords = fields.get("keywords")
    if isinstance(keywords, (list, tuple)):
        fields["keywords"] = json.dumps(list(keywords))
    report = fields.get("guard_report")
    if isinstance(report, (dict, list)):
        fields["guard_report"] = json.dumps(report)

    stamp = now()
    fields["created_at"] = stamp
    fields["updated_at"] = stamp

    columns = ", ".join(fields)
    holders = ", ".join("?" for _ in fields)
    cursor = conn.execute(
        f"INSERT INTO applications ({columns}) VALUES ({holders})",
        list(fields.values()),
    )
    return cursor.lastrowid


def set_outcome(conn, application_id: int, outcome: str) -> None:
    if outcome not in OUTCOMES:
        raise ValueError(f"outcome must be one of {OUTCOMES}")
    conn.execute(
        "UPDATE applications SET outcome = ?, updated_at = ? WHERE id = ?",
        (outcome, now(), application_id),
    )


def set_response(conn, application_id: int, kind: str,
                 at: str | None = None) -> None:
    """Record the first response to an application, and what kind it was.

    'silence' deliberately leaves `first_response_at` NULL: `responded` counts
    non-null `first_response_at`, so stamping a timestamp for a non-response
    would report ghosting as engagement and invert the diagnostic.
    """
    if kind not in RESPONSE_KINDS:
        raise ValueError(f"kind must be one of {RESPONSE_KINDS}")
    stamp = now()
    responded_at = None if kind == "silence" else (at or stamp)
    conn.execute(
        """UPDATE applications SET response_kind = ?, first_response_at = ?,
           updated_at = ? WHERE id = ?""",
        (kind, responded_at, stamp, application_id),
    )


def list_applications(conn, limit: int = 100) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT a.*, j.url AS job_url, j.title AS job_title
           FROM applications a LEFT JOIN jobs j ON j.id = a.job_id
           ORDER BY a.created_at DESC LIMIT ?""", (limit,)
    ).fetchall()


# ── Market signal ────────────────────────────────────────────────────────────
def keyword_frequency(conn, limit: int = 40) -> list[tuple[str, int]]:
    """Which keywords the target market asks for most, across every JD seen.

    Deterministic, free, and only possible because discovery and tailoring
    share one store — this is the payoff for merging the two halves.
    """
    counts: dict[str, int] = {}
    for row in conn.execute("SELECT keywords FROM applications "
                            "WHERE keywords IS NOT NULL"):
        try:
            for keyword in json.loads(row["keywords"]):
                key = keyword.strip().lower()
                if key:
                    counts[key] = counts.get(key, 0) + 1
        except (json.JSONDecodeError, TypeError):
            continue
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]


def coverage_by_outcome(conn) -> list[sqlite3.Row]:
    """Mean ATS coverage grouped by outcome — the feedback loop."""
    return conn.execute(
        """SELECT outcome, COUNT(*) AS n, ROUND(AVG(ats_coverage), 1) AS avg_cov
           FROM applications WHERE ats_coverage IS NOT NULL
           GROUP BY outcome ORDER BY n DESC"""
    ).fetchall()


# ── Channel instrumentation ──────────────────────────────────────────────────
def channel_funnel(conn) -> list[sqlite3.Row]:
    """application → response → interview, per channel.

    Channel is the whole point. Measured application-to-offer is 6.4% for a warm
    referral against 0.18% for cold apply — a 36x gap that stays invisible in
    his own data unless the funnel is readable per channel.

    Rows expose `channel`, `sent`, `responded`, `interviews`. A NULL or empty
    channel reports as 'unknown' rather than as a blank label.
    """
    return conn.execute(
        f"""SELECT COALESCE(NULLIF(channel, ''), 'unknown') AS channel,
                   SUM(CASE WHEN {_SENT} THEN 1 ELSE 0 END) AS sent,
                   SUM(CASE WHEN first_response_at IS NOT NULL
                            THEN 1 ELSE 0 END) AS responded,
                   SUM(CASE WHEN outcome IN ('interview', 'offer')
                            THEN 1 ELSE 0 END) AS interviews
           FROM applications
           GROUP BY COALESCE(NULLIF(channel, ''), 'unknown')
           ORDER BY sent DESC, channel"""
    ).fetchall()


def response_latency_buckets(conn) -> list[sqlite3.Row]:
    """How long the first response took, bucketed by what that implies.

    Latency is a diagnostic, not a metric. Under an hour is an ATS form-answer
    knockout — a field value, not the resume. Days means a human read it.
    Silence means queue filtering. That turns "I'm being ghosted" into
    "channel X knocks me out on a form field".

    Rows expose `bucket` and `n`. Derived from the timestamps, independently of
    the `response_kind` label a human typed, so the two can be cross-checked.
    Only applications actually sent are counted: silence from a draft that was
    never submitted is not ghosting.
    """
    return conn.execute(
        f"""SELECT bucket, COUNT(*) AS n FROM (
                SELECT CASE
                    WHEN first_response_at IS NULL THEN 'silence'
                    -- a response whose send time was never recorded: the
                    -- latency is unknown but a reply is still a reply
                    WHEN applied_at IS NULL THEN 'human'
                    WHEN julianday(first_response_at)
                         - julianday(applied_at) < 1.0 / 24 THEN 'knockout'
                    ELSE 'human'
                END AS bucket
                FROM applications WHERE {_SENT})
           GROUP BY bucket
           ORDER BY CASE bucket WHEN 'knockout' THEN 0
                                WHEN 'human' THEN 1 ELSE 2 END"""
    ).fetchall()
