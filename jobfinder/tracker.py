"""Private application ledger. Records owner-reported actions and never sends them."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from textwrap import wrap
from urllib.parse import urlsplit

from . import config, hosted_files, store
from .discover.base import canonical_job_url, posting_url_alias
from .vacancy_identity import company_key, public_alias_url
from .eligibility import is_qa_title

CHANNELS = (
    "careers_page",
    "email_application",
    "referral",
    "recruiter_inbound",
    "hiring_manager_email",
    "job_board",
    "internal",
    "contest",
    "cold_apply",
    "other",
)
CONTACT_CHANNELS = ("email", "linkedin", "portal", "phone", "other")
OUTREACH = ("hr_email", "hiring_manager_email", "linkedin_connection", "referral_request")
CLOSED = ("rejected", "withdrawn", "offer", "ghosted")
MAX_PDF = 10 * 1024 * 1024

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tracker_files (
    sha TEXT PRIMARY KEY, content BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS tracker_details (
    app INTEGER PRIMARY KEY REFERENCES applications(id),
    posting TEXT, receipt TEXT, filename TEXT,
    sha TEXT REFERENCES tracker_files(sha), follow_up TEXT
);
CREATE TABLE IF NOT EXISTS tracker_role_snapshots (
    app INTEGER PRIMARY KEY REFERENCES applications(id), description TEXT NOT NULL,
    location TEXT, source TEXT
);
CREATE TABLE IF NOT EXISTS tracker_answers (
    app INTEGER PRIMARY KEY REFERENCES applications(id),
    saved TEXT NOT NULL, content BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS tracker_history (
    id INTEGER PRIMARY KEY, app INTEGER NOT NULL REFERENCES applications(id),
    recorded TEXT NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tracker_history_app ON tracker_history(app,id);
CREATE TRIGGER IF NOT EXISTS tracker_outcome AFTER UPDATE OF outcome ON applications
WHEN OLD.outcome IS NOT NEW.outcome BEGIN
    INSERT INTO tracker_history(app,recorded,event,detail)
    VALUES(NEW.id,strftime('%Y-%m-%dT%H:%M:%fZ','now'),'Stage changed',
           OLD.outcome || ' → ' || NEW.outcome);
    UPDATE tracker_details SET follow_up = NULL
    WHERE app = NEW.id AND NEW.outcome IN ('rejected','withdrawn','offer','ghosted');
END;
"""

QUERY = """
SELECT a.id, a.company, a.role, COALESCE(NULLIF(d.posting,''),j.url) AS job_url,
       COALESCE(s.source,j.source) AS source, COALESCE(s.location,j.location) AS location,
       a.created_at, a.outcome, a.channel, a.applied_at,
       a.first_response_at, a.response_kind, a.resume_version, a.ats_coverage,
       d.receipt, d.filename, d.sha AS resume_sha256, d.follow_up
FROM applications a LEFT JOIN jobs j ON j.id=a.job_id
LEFT JOIN tracker_details d ON d.app=a.id
LEFT JOIN tracker_role_snapshots s ON s.app=a.id
"""

FIELDS = (
    "id",
    "company",
    "role",
    "job_url",
    "source",
    "location",
    "created_at",
    "outcome",
    "channel",
    "applied_at",
    "first_response_at",
    "response_kind",
    "resume_version",
    "ats_coverage",
    "receipt",
    "filename",
    "resume_sha256",
    "follow_up",
)

REVIEW_COLUMNS = (
    ("role", "Role", 32),
    ("company", "Company", 23),
    ("location", "Location", 26),
    ("role_group", "Role group", 24),
    ("posting_id", "Posting ID", 20),
    ("source_url", "Source URL", 40),
    ("last_checked", "Last checked", 30),
    ("requirements", "Requirements", 58),
    ("cautions", "Cautions", 56),
    ("priority", "Priority", 18),
    ("stage", "Stage", 18),
    ("next_action", "Next action", 36),
    ("next_date", "Next action date", 20),
)
REVIEW_STAGES = ("To review", "Reviewing", "Ready to apply", "Applied", "Follow up", "Passed")


def prepare(conn):
    """Install additive tables before beginning any write transaction."""
    if conn.in_transaction:
        raise RuntimeError("Prepare tracker tables before starting a transaction.")
    conn.executescript(_SCHEMA)


@contextmanager
def session(*, write=False, db_path=None):
    with store.session(db_path) as conn:
        prepare(conn)
        if write:
            conn.execute("BEGIN IMMEDIATE")
        yield conn


def clean(value, label, size=200):
    value = (value or "").strip()
    if len(value) > size or any(ord(ch) < 32 for ch in value):
        raise ValueError(f"Invalid {label}.")
    return value


def url(value):
    value = clean(value, "posting link", 4096)
    parts = urlsplit(value)
    if (
        not value
        or parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username
        or parts.password
        or "\\" in parts.netloc
        or any(c.isspace() for c in parts.netloc)
    ):
        raise ValueError("Enter an http or https job posting link without credentials.")
    return value


def iso_time(value):
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            raise ValueError
        dt = dt.astimezone(timezone.utc)
    except (AttributeError, ValueError):
        raise ValueError("Enter a date and time with a timezone.") from None
    if dt > datetime.now(timezone.utc):
        raise ValueError("An action already taken cannot be dated in the future.")
    return dt.isoformat(timespec="seconds")


def day(value):
    try:
        return date.fromisoformat(value).isoformat()
    except (ValueError, TypeError):
        raise ValueError("Enter a valid follow-up date.") from None


def row(conn, app):
    r = conn.execute(QUERY + " WHERE a.id=?", (app,)).fetchone()
    if r is None:
        raise KeyError(app)
    return dict(r)


def log(conn, app, event, detail):
    conn.execute(
        "INSERT INTO tracker_history(app,recorded,event,detail) VALUES(?,?,?,?)",
        (app, store.now(), event, detail),
    )


def posting_key(link):
    """Drop known campaign tags while preserving job identifiers in queries and fragments."""
    # Lever reports a posting URL but its browser form appends /apply.
    if link and "lever.co/" in link:
        parts = urlsplit(link)
        path = parts.path.rstrip("/")
        if parts.netloc.lower() in {"jobs.lever.co", "jobs.eu.lever.co"} and path.endswith("/apply"):
            form = public_alias_url(parts._replace(path=path[:-6]).geturl())
            if form and posting_url_alias(form).startswith("board:"):
                return posting_url_alias(form)
    public = public_alias_url(link)
    return posting_url_alias(public) if public else canonical_job_url(link) or link


def _verified_links(conn, company, posting):
    # Reuse the same employer and publisher corroboration as the job drawer.
    from .catalog import vacancy_aliases

    aliases, conflict = vacancy_aliases(conn, company, posting)
    return aliases if aliases and not conflict else (posting,)


def submitted(record):
    return bool(record and (record["applied_at"] or record["outcome"] != "prepared"))


def matching_records(conn, company, links, *, manual_only=False):
    """Only match an employer's verified posting URLs. Never use a job title as identity."""
    keys = {posting_key(link) for link in links if link}
    if not keys:
        return []
    query = QUERY + " WHERE a.job_id IS NULL" if manual_only else QUERY
    owner = company_key(company)
    return [record for record in conn.execute(query)
            if company_key(record["company"]) == owner and posting_key(record["job_url"]) in keys]


def submitted_fingerprints(conn):
    return {row[0] for row in conn.execute("""
        SELECT fingerprint FROM jobs WHERE status='applied'
        UNION SELECT j.fingerprint FROM jobs j JOIN applications a ON a.job_id=j.id
        WHERE a.applied_at IS NOT NULL OR a.outcome!='prepared'""")}


def manual_submissions(conn, *, alert_rows=()):
    """Keep unlinked receipts visible even before the matching employer poll."""
    results = {}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='tracker_details'").fetchone():
        for company, link in conn.execute("""
                SELECT a.company, d.posting FROM applications a JOIN tracker_details d ON d.app=a.id
                WHERE a.job_id IS NULL AND d.posting!=''
                  AND (a.applied_at IS NOT NULL OR a.outcome!='prepared')"""):
            results.setdefault(company_key(company), set()).add(posting_key(link))
    # Alert candidates are raw provider rows. Expand a publisher URL only for
    # employers in this batch and only when the catalog confirms the match.
    if results and alert_rows:
        from .catalog import _rows

        for name in results.keys() & {company_key(row["company"]) for row in alert_rows}:
            for job in _rows(conn, name):
                if job["_cross_urls"] and not job["identity_review"]:
                    keys = {posting_key(url) for url in job["_cross_urls"]}
                    if not results[name].isdisjoint(keys):
                        results[name].update(keys)
    return results


def _shared_posting(conn, company, posting):
    """A board may publish two distinct requisitions behind one posting URL."""
    alias = posting_url_alias(posting)
    strong = conn.execute("""
        SELECT fingerprint FROM jobs
        WHERE lower(company)=lower(?) AND (url=? OR (identity_url=? AND identity_url!=''))
          AND fingerprint LIKE 'board:%'
        UNION
        SELECT fingerprint FROM market_catalog
        WHERE lower(company)=lower(?) AND url=? AND fingerprint LIKE 'board:%'
        LIMIT 2
    """, (company, posting, alias, company, posting)).fetchall()
    return len(strong) > 1


def add_external(conn, company, role, posting):
    company, role, posting = clean(company, "company"), clean(role, "role"), url(posting)
    if not company or not role:
        raise ValueError("Enter the company and role.")
    if _shared_posting(conn, company, posting):
        raise ValueError("This link belongs to multiple requisitions. Save the specific posting from the catalog.")
    existing = matching_records(conn, company, _verified_links(conn, company, posting))
    if len(existing) > 1:
        raise ValueError("Several application records share this link. Open the intended record in the tracker.")
    if existing:
        return existing[0]["id"]
    app = store.record_application(conn, company=company, role=role)
    conn.execute("INSERT INTO tracker_details(app, posting) VALUES(?,?)", (app, posting))
    log(conn, app, "Added manually", posting)
    return app


def add_discovered(conn, job_id):
    job = store.get_job(conn, job_id)
    if job is None:
        raise KeyError(job_id)
    record = conn.execute(
        "SELECT id, applied_at, outcome FROM applications WHERE job_id=? "
        "ORDER BY (applied_at IS NOT NULL OR outcome!='prepared') DESC, id DESC LIMIT 1", (job_id,)
    ).fetchone()
    if submitted(record):
        return record["id"]
    if job["url"] and not _shared_posting(conn, job["company"], job["url"]):
        urls = _verified_links(conn, job["company"], job["url"])
        manual = matching_records(conn, job["company"], urls, manual_only=True)
        if len(manual) > 1:
            raise ValueError("Several applications share this posting. Review them in Applications.")
        if manual and (not record or submitted(manual[0])):
            app = manual[0]["id"]
            conn.execute("UPDATE applications SET job_id=? WHERE id=?", (job_id, app))
            return app
    if record:
        return record["id"]
    app = store.record_application(conn, job_id=job_id, company=job["company"], role=job["title"])
    log(conn, app, "Saved posting", f"Job {job_id}")
    return app


def _other_submission(conn, app, posting=None):
    """Check the linked ID first, then manual records made before the job was linked."""
    if conn.execute("""
        SELECT 1 FROM applications
        WHERE job_id=(SELECT job_id FROM applications WHERE id=?) AND id!=?
          AND (applied_at IS NOT NULL OR outcome!='prepared') LIMIT 1
    """, (app, app)).fetchone():
        return True
    current = row(conn, app)
    for link in {posting, current["job_url"]}:
        if link and not _shared_posting(conn, current["company"], link):
            urls = _verified_links(conn, current["company"], link)
            if any(other["id"] != app and submitted(other)
                   for other in matching_records(conn, current["company"], urls)):
                return True
    return False


def record_sent(
    conn, app, *, at, channel, receipt="", source="prepared", uploaded=None, name="", posting=""
):
    r = row(conn, app)
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='application_email_receipts'").fetchone():
        if conn.execute("""
            SELECT 1 FROM application_email_receipts WHERE state IN ('reserved','uncertain')
              AND (app=? OR app IN (SELECT id FROM applications
                                    WHERE job_id=(SELECT job_id FROM applications WHERE id=?)))
            LIMIT 1
        """, (app, app)).fetchone():
            raise ValueError("An email application is awaiting delivery confirmation. Check its delivery receipt in Application autofill.")
    if r["applied_at"] or r["outcome"] != "prepared":
        raise ValueError(
            "This record is already marked as sent. Its original details are preserved."
        )
    posting = url(posting) if posting else (r["job_url"] or "")
    if _other_submission(conn, app, posting):
        raise ValueError("A submission is already recorded for this job. Open the existing application.")
    at, receipt = iso_time(at), clean(receipt, "confirmation reference")
    if channel not in CHANNELS or source not in {"prepared", "upload", "none"}:
        raise ValueError("Choose a valid channel and resume source.")
    sha = filename = None
    if source != "none":
        if source == "prepared":
            path = conn.execute("SELECT pdf_path FROM applications WHERE id=?", (app,)).fetchone()[
                0
            ]
            try:
                if hosted_files.is_artifact_ref(path):
                    artifact = hosted_files.read_artifact(path, max_bytes=MAX_PDF, conn=conn)
                    if not artifact.filename.lower().endswith(".pdf"):
                        raise ValueError("Choose a generated PDF to attach a copy.")
                    uploaded, name = artifact.data, artifact.filename
                else:
                    if hosted_files.hosted():
                        raise ValueError("The prepared PDF is not in private hosted storage. Upload the actual PDF.")
                    resolved = Path(path).resolve(strict=True)
                    if (
                        not resolved.is_relative_to(config.OUTPUT_DIR.resolve())
                        or resolved.suffix.lower() != ".pdf"
                    ):
                        raise ValueError(
                            "The file is outside the generated PDF directory. Choose the actual PDF to attach a copy."
                        )
                    with resolved.open("rb") as handle:
                        uploaded = handle.read(MAX_PDF + 1)
                    name = Path(path).name
            except (OSError, TypeError):
                raise ValueError(
                    "The prepared PDF is unavailable. Choose the actual file or record that no copy is available."
                ) from None
        if not uploaded or len(uploaded) > MAX_PDF or not uploaded.startswith(b"%PDF-"):
            raise ValueError("Choose a PDF no larger than 10 MiB.")
        filename = clean((name or "resume.pdf").replace("\\", "/").split("/")[-1], "filename")
        sha = hashlib.sha256(uploaded).hexdigest()
        conn.execute("INSERT OR IGNORE INTO tracker_files VALUES(?,?)", (sha, uploaded))
    conn.execute(
        """INSERT INTO tracker_details(app,posting,receipt,filename,sha)
                    VALUES(?,?,?,?,?) ON CONFLICT(app) DO UPDATE SET posting=excluded.posting,
                    receipt=excluded.receipt,filename=excluded.filename,sha=excluded.sha""",
        (app, posting, receipt, filename, sha),
    )
    conn.execute(
        """UPDATE applications SET applied_at=?,channel=?,outcome='applied',
                    resume_version=?,updated_at=? WHERE id=?""",
        (at, channel, filename, store.now(), app),
    )
    # Preserve the original location and source even when the same board ID is
    # edited later. Only quote a full description from the exact verified role.
    linked = conn.execute("SELECT j.url FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.id=?",
                          (app,)).fetchone()
    verified = linked[0] if linked and posting_key(linked[0]) == posting_key(posting) else None
    conn.execute("""
        INSERT OR IGNORE INTO tracker_role_snapshots(app, description, location, source)
        SELECT a.id, CASE WHEN j.url = ? AND a.company = j.company AND a.role = j.title
                           AND j.description_is_summary = 0 AND length(trim(j.description)) > 0
                          THEN substr(j.description, 1, 65000) ELSE '' END,
               COALESCE(j.location,''), COALESCE(j.source,'')
        FROM applications a LEFT JOIN jobs j ON a.job_id=j.id WHERE a.id=?
    """, (verified, app))
    log(conn, app, "Submission recorded", f"{at} via {channel}. PDF: {sha or 'no copy recorded'}")


def has_outreach(conn, app):
    return bool(
        conn.execute(
            "SELECT 1 FROM tracker_history WHERE app=? AND event='Outreach logged' LIMIT 1", (app,)
        ).fetchone()
    )


def action(conn, app, kind, value, at=""):
    r = row(conn, app)
    if kind == "outreach" and value in OUTREACH:
        detail = iso_time(at) + " via " + value
        seen = conn.execute(
            "SELECT 1 FROM tracker_history WHERE app=? AND event='Outreach logged' AND detail=?",
            (app, detail),
        ).fetchone()
        if not seen:
            log(conn, app, "Outreach logged", detail)
        return
    can_schedule = kind in {"schedule", "done", "cancel"} and has_outreach(conn, app)
    if r["outcome"] == "prepared" and not r["applied_at"] and not can_schedule:
        raise ValueError(
            "Record the submission first, or log a message before scheduling an outreach follow-up."
        )
    if kind == "stage" and value in store.OUTCOMES and value != "prepared":
        store.set_outcome(conn, app, value)
    elif kind == "reply":
        at = iso_time(value)
        if r["first_response_at"]:
            raise ValueError("A first reply is already recorded.")
        if r["applied_at"] and datetime.fromisoformat(at) < datetime.fromisoformat(
            r["applied_at"].replace("Z", "+00:00")
        ).astimezone(timezone.utc):
            raise ValueError("A reply cannot precede the submission.")
        store.set_response(conn, app, "human", at)
        log(conn, app, "Human reply recorded", at)
    elif kind in {"schedule", "done", "cancel"}:
        if r["outcome"] in CLOSED:
            raise ValueError("Follow-ups are closed for this stage.")
        if kind != "schedule" and not r["follow_up"]:
            raise ValueError("There is no pending follow-up.")
        new_due = day(value) if kind == "schedule" else None
        if kind == "done" and value not in CONTACT_CHANNELS:
            raise ValueError("Choose how you followed up.")
        if new_due == r["follow_up"]:
            return
        conn.execute(
            """INSERT INTO tracker_details(app,follow_up) VALUES(?,?)
                        ON CONFLICT(app) DO UPDATE SET follow_up=excluded.follow_up""",
            (app, new_due),
        )
        log(
            conn,
            app,
            {
                "schedule": "Follow-up scheduled",
                "done": "Follow-up completed",
                "cancel": "Follow-up cancelled",
            }[kind],
            new_due or value or r["follow_up"],
        )
    else:
        raise ValueError("Unknown action or stage.")


def dashboard(conn, today=None):
    today = day(today) if today else date.today().isoformat()
    rows = [dict(r) for r in conn.execute(QUERY + " ORDER BY a.id DESC")]
    # Existing CLI records may have a later stage without a recorded send time.
    sent = [r for r in rows if r["applied_at"] or r["outcome"] != "prepared"]
    due = sorted(
        (
            r
            for r in rows
            if r["follow_up"] and r["follow_up"] <= today and r["outcome"] not in CLOSED
        ),
        key=lambda r: (r["follow_up"], r["id"]),
    )
    return {
        "today": today,
        "rows": rows,
        "due": [r["id"] for r in due],
        "counts": {
            "prepared": len(rows) - len(sent),
            "sent": len(sent),
            "replies": sum(bool(r["first_response_at"]) for r in sent),
            "due": len(due),
        },
    }


def history(conn, app=None):
    return [
        dict(r)
        for r in conn.execute(
            "SELECT app,recorded,event,detail FROM tracker_history"
            + (" WHERE app=?" if app is not None else "")
            + " ORDER BY id DESC",
            (app,) if app is not None else (),
        )
    ]


def csv_cell(v):
    if isinstance(v, str) and (
        v.startswith(("\t", "\r", "\n"))
        or v.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))
    ):
        return "'" + v
    return v


def _review_queue(conn):
    records = conn.execute(
        """SELECT e.company,e.title,e.location,e.posting_id,e.last_observed,e.evidence,s.url
           FROM private_opening_evidence e JOIN research_signals s ON s.id=e.signal_id
           ORDER BY e.last_observed DESC, e.company COLLATE NOCASE, e.title COLLATE NOCASE,
                    e.signal_id,e.role_key"""
    )
    rows = []
    for row in records:
        if is_qa_title(row["title"]):
            continue
        evidence = json.loads(row["evidence"])
        fragment = evidence.get("job_fragment")
        rows.append(
            {
                "role": row["title"],
                "company": row["company"],
                "location": row["location"],
                "role_group": evidence.get("role_group"),
                "posting_id": row["posting_id"],
                "source_url": row["url"] + ("#" + fragment if fragment else ""),
                "last_checked": row["last_observed"],
                "requirements": evidence.get("requirements"),
                "cautions": evidence.get("eligibility_review"),
                "priority": evidence.get("review_priority"),
                "stage": "To review",
                "next_action": None,
                "next_date": None,
            }
        )
    return rows


def export(conn, fmt):
    snapshot = dashboard(conn)
    if fmt == "csv":
        out = io.StringIO(newline="")
        writer = csv.writer(out)
        writer.writerow(FIELDS)
        writer.writerows([csv_cell(r[f]) for f in FIELDS] for r in snapshot["rows"])
        return out.getvalue().encode("utf-8-sig")
    if fmt != "xlsx":
        raise ValueError("Unknown export format.")
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.worksheet.datavalidation import DataValidation

    out = io.BytesIO()
    wb = Workbook()
    wb.remove(wb.active)
    sheets = [
        ("Applications", FIELDS, snapshot["rows"]),
        ("Activity", ("app", "recorded", "event", "detail"), history(conn)),
    ]
    available = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table, title, fields in (
        (
            "outreach_log",
            "Outreach",
            ("id", "job_id", "company", "role", "channel", "state", "due", "touched"),
        ),
        ("outreach_events", "Outreach history", ("id", "log_id", "state", "recorded_at", "due")),
    ):
        if table in available:
            rows = [
                dict(r) for r in conn.execute(f"SELECT {','.join(fields)} FROM {table} ORDER BY id")
            ]
            sheets.append((title, fields, rows))
    review_rows = _review_queue(conn) if "private_opening_evidence" in available else []
    if review_rows:
        sheets.append(("Review queue", tuple(field for field, _, _ in REVIEW_COLUMNS), review_rows))
    for title, fields, rows in sheets:
        ws = wb.create_sheet(title)
        is_review = title == "Review queue"
        ws.append(tuple(label for _, label, _ in REVIEW_COLUMNS) if is_review else fields)
        review_alignment = Alignment(vertical="top", wrap_text=True)
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="164E4B")
        for n, r in enumerate(rows, 2):
            for i, f in enumerate(fields, 1):
                value = r[f]
                if isinstance(value, str):
                    value = ILLEGAL_CHARACTERS_RE.sub("", value)
                cell = ws.cell(n, i, value)
                if f in {"job_url", "source_url"} and value:
                    try:
                        cell.hyperlink = url(value)
                        cell.style = "Hyperlink"
                    except ValueError:
                        pass
                if isinstance(value, str):
                    cell.data_type = "s"  # untrusted job titles/receipts must be literal text
                if is_review:
                    cell.alignment = review_alignment
                    if f == "next_date":
                        cell.number_format = "yyyy-mm-dd"
            if is_review:
                lines = max(
                    sum(
                        max(1, len(wrap(line, width - 4)))
                        for line in str(r[field] or "").split("\n")
                    )
                    for field, _, width in REVIEW_COLUMNS
                )
                ws.row_dimensions[n].height = min(409, 15 * lines + 7)
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        if is_review:
            ws.freeze_panes = "C2"
            if not snapshot["rows"]:
                wb.active = ws
            ws.row_dimensions[1].height = 26
            stages = DataValidation(
                type="list",
                formula1='"' + ",".join(REVIEW_STAGES) + '"',
                allow_blank=True,
                showErrorMessage=True,
                errorTitle="Choose a stage",
                error="Select a stage from the list.",
            )
            ws.add_data_validation(stages)
            stage_column = get_column_letter(fields.index("stage") + 1)
            stages.add(f"{stage_column}2:{stage_column}{ws.max_row}")
            for i, (_, _, width) in enumerate(REVIEW_COLUMNS, 1):
                ws.column_dimensions[get_column_letter(i)].width = width
            continue
        for i, f in enumerate(fields, 1):
            ws.column_dimensions[get_column_letter(i)].width = min(
                65,
                max(14, len(f) + 3, max((len(str(r.get(f) or "")) + 2 for r in rows), default=0)),
            )
    wb.save(out)
    return out.getvalue()
