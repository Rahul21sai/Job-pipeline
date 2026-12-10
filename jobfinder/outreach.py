"""Applicant-reviewed, single-recipient outreach and follow-up history."""

from datetime import date
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import make_msgid
import hashlib
import json
import re
import secrets
from pathlib import Path
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field
from .workspace_ui import workspace
from . import config, store

router = APIRouter()
STATES = ("Drafted", "Sent by me", "Replied", "Closed")
# Template arguments are explicitly supplied by the owner and remain in browser memory.
TEMPLATES = {
    "HR email": (
        "Subject: {role} at {company}\n\n{greeting}\n\n"
        "I’m interested in the {role} opening at {company}.{reason}{posting}\n\n"
        "{proof}\n\nWould you be open to a brief conversation about the role?{signature}"
    ),
    "LinkedIn connection": (
        "{greeting} I’m interested in {role} at {company}. {proof} Would you be open to connecting?"
    ),
    "Founder or CTO": (
        "{greeting}\n\nI’m interested in {role} at {company}.{reason}{posting}\n\n"
        "{proof}\n\nWould you be open to a brief conversation about the team’s needs?{signature}"
    ),
    "Referral request": (
        "{greeting}\n\nI’m considering the {role} opening at {company}.{reason}{posting}\n\n"
        "{proof}\n\nWould you feel comfortable referring me for this role?{signature}"
    ),
    "Follow-up": (
        "{greeting}\n\nI’m following up on my note about {role} at {company}.{posting}\n\n"
        "{proof}\n\nIs the role still open?{signature}"
    ),
}
CHANNELS = tuple(TEMPLATES)


def prepare(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS outreach_log(
      id INTEGER PRIMARY KEY, job_id INTEGER REFERENCES jobs(id), company TEXT NOT NULL,
      role TEXT NOT NULL, channel TEXT NOT NULL, state TEXT NOT NULL, due TEXT, touched TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS outreach_events(
      id INTEGER PRIMARY KEY, log_id INTEGER REFERENCES outreach_log(id), state TEXT NOT NULL,
      recorded_at TEXT NOT NULL, due TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS outreach_vacancies(
        log_id INTEGER PRIMARY KEY REFERENCES outreach_log(id), catalog_key TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS outreach_vacancy_key ON outreach_vacancies(catalog_key)")


def for_vacancy(conn, job):
    """Find correspondence carrying this vacancy's catalog alias or legacy job ID."""
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                              "AND name IN ('outreach_log','outreach_vacancies')")}
    if "outreach_log" not in tables:
        return []
    keys = tuple(job["alias_ids"])
    placeholders = ",".join("?" for _ in keys)
    joins = "LEFT JOIN jobs j ON j.id=l.job_id"
    predicates = [f"j.fingerprint IN ({placeholders})", "l.job_id=?"]
    args = [*keys, job.get("job_id")]
    if "outreach_vacancies" in tables:
        joins += " LEFT JOIN outreach_vacancies v ON v.log_id=l.id"
        predicates.append(f"v.catalog_key IN ({placeholders})")
        args.extend(keys)
    return conn.execute(f"SELECT l.* FROM outreach_log l {joins} WHERE " +
                        " OR ".join(predicates) + " ORDER BY l.id DESC", args).fetchall()


class New(BaseModel):
    job_id: int | None = None
    catalog_key: str | None = Field(default=None, max_length=512)
    company: str = Field(default="", max_length=150)
    role: str = Field(default="", max_length=200)
    channel: str


class Change(BaseModel):
    state: str
    due: date | None = None


def record(conn, *, job_id=None, catalog_key=None, company="", role="", channel):
    if catalog_key:
        from . import catalog

        job = catalog._lookup(conn, catalog_key)
        if (company and company != job["company"]) or (role and role != job["title"]):
            raise ValueError("Reopen the selected posting to refresh its employer and role.")
        if job_id is not None and job_id != job.get("job_id"):
            raise ValueError("The tracker job differs from the selected posting.")
        job_id, company, role, catalog_key = job.get("job_id"), job["company"], job["title"], job["catalog_id"]
    if channel not in CHANNELS:
        raise ValueError("Select an outreach channel.")
    if job_id is not None and not catalog_key:
        job = store.get_job(conn, job_id)
        if job is None:
            raise ValueError("That job is not in your tracker.")
        company, role = job["company"], job["title"]
    if not company.strip() or not role.strip() or "@" in company + role:
        raise ValueError("Use an employer and role. Keep contact details outside the ledger.")
    prepare(conn)
    stamp = store.now()
    i = conn.execute(
        """INSERT INTO outreach_log(job_id,company,role,channel,state,touched)
       VALUES(?,?,?,?,?,?)""",
        (job_id, company.strip(), role.strip(), channel, "Drafted", stamp),
    ).lastrowid
    conn.execute(
        "INSERT INTO outreach_events(log_id,state,recorded_at) VALUES(?,?,?)", (i, "Drafted", stamp)
    )
    if catalog_key:
        conn.execute("INSERT INTO outreach_vacancies VALUES (?,?)", (i, catalog_key))
    return i


def update(conn, i, state, due=None):
    prepare(conn)
    r = conn.execute("SELECT * FROM outreach_log WHERE id=?", (i,)).fetchone()
    if not r:
        raise ValueError("No matching outreach entry.")
    allowed = {
        "Drafted": {"Drafted", "Sent by me", "Closed"},
        "Sent by me": {"Sent by me", "Replied", "Closed"},
        "Replied": {"Replied", "Closed"},
        "Closed": {"Closed"},
    }
    if state not in allowed[r["state"]]:
        raise ValueError("Choose a valid next stage for this entry.")
    due = due.isoformat() if due and state not in ("Replied", "Closed") else None
    if (state, due) == (r["state"], r["due"]):
        return False
    stamp = store.now()
    conn.execute(
        "UPDATE outreach_log SET state=?,due=?,touched=? WHERE id=?", (state, due, stamp, i)
    )
    conn.execute(
        "INSERT INTO outreach_events(log_id,state,recorded_at,due) VALUES(?,?,?,?)",
        (i, state, stamp, due),
    )
    return True


def _local(request):
    if all(request.headers.get(name) != "local" for name in ("x-roletrail", "x-req-radar")):
        raise HTTPException(403, "Use the local outreach page.")


@router.get("/outreach", response_class=HTMLResponse)
def page():
    ui = Path(__file__).with_name("ui")
    return workspace((ui / "outreach.html").read_text(encoding="utf-8"), "outreach").replace(
        "{{CONNECTION_SEARCH_JS}}", (ui / "outreach_connections.js").read_text(encoding="utf-8"))


@router.get("/api/outreach")
def list_outreach():
    with store.session() as conn:
        _email_receipts(conn)
        rows = conn.execute(
            "SELECT * FROM outreach_log ORDER BY (state IN ('Replied','Closed')), (due IS NULL), due,id DESC"
        )
        receipts = dict(conn.execute("""SELECT log_id,status FROM outreach_email_receipts ORDER BY
            CASE status WHEN 'accepted' THEN 4 WHEN 'uncertain' THEN 3 WHEN 'sending' THEN 2 ELSE 1 END"""))
        attempts = {}
        for attempt in conn.execute("""SELECT log_id,status,message_id,attempted_at FROM outreach_smtp_attempts ORDER BY rowid"""):
            attempts[attempt["log_id"]] = dict(attempt)
        return {"templates": TEMPLATES, "rows": [dict(r) for r in rows], "smtp_enabled": _email_enabled(),
                "email_receipts": receipts, "latest_email_attempts": attempts}


@router.post("/api/outreach")
def create(payload: New, request: Request):
    _local(request)
    try:
        with store.session() as conn:
            return {"id": record(conn, **payload.model_dump())}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/outreach/{i}")
def change(i: int, payload: Change, request: Request):
    _local(request)
    try:
        with store.session() as conn:
            return {"changed": update(conn, i, payload.state, payload.due)}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class EmailDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    recipient: str = Field(min_length=3, max_length=254)
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=8000)
    company: str = Field(min_length=1, max_length=150)
    role: str = Field(min_length=1, max_length=200)
    channel: str = "HR email"
    catalog_key: str | None = Field(default=None, max_length=512)
    log_id: int | None = Field(default=None, gt=0)


class EmailSend(EmailDraft):
    ticket: str = Field(min_length=32, max_length=128)
    confirmed: bool


def _email_enabled():
    return (config.env("JF_OUTREACH_SMTP_ENABLED").strip().lower() == "true"
            and config.is_owner_database(config.DB_PATH))


def _email_account(payload, request):
    from . import mail_digest
    from .connector_setup import _origin
    from .provider_setup_service import MAIL

    origin = _origin(request)
    if (request.headers.getlist("origin") != [origin]
            or request.headers.getlist("x-roletrail") != ["local"]
            or request.headers.getlist("sec-fetch-site") not in ([], ["same-origin"], ["none"])):
        raise HTTPException(403, "Review outreach in the local application.")
    if not _email_enabled():
        raise HTTPException(409, "Enable outreach SMTP in your local settings or open your email app.")
    try:
        normalized = Address(addr_spec=payload.recipient).addr_spec
        (payload.subject + payload.body).encode("utf-8")
    except (ValueError, IndexError, HeaderParseError):
        raise HTTPException(422, "Check the email address and message text.") from None
    if (normalized != payload.recipient or not re.fullmatch(MAIL, payload.recipient) or not payload.subject.strip() or not payload.body.strip()
            or re.search(r"[\x00-\x1f\x7f]", payload.subject)
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", payload.body)
            or payload.channel not in CHANNELS or payload.channel == "LinkedIn connection"):
        raise HTTPException(422, "Check the single recipient, subject, email template and message.")
    try:
        return mail_digest.Settings.load()
    except (mail_digest.MailError, OSError):
        raise HTTPException(409, "Configure your SMTP account in Account settings first.") from None


def _receipt_key(payload, sender):
    # Keep message content and addresses out of the tracker. Bind the ticket to
    # the sender and all approved fields, including its exact role association.
    fields = [sender, payload.recipient, payload.subject, payload.body,
              payload.company, payload.role, payload.channel, payload.catalog_key]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()


def _envelope_key(payload, sender):
    # SMTP domains are case-insensitive. Preserve both local parts and the
    # exact displayed addresses bound to the separate preview ticket.
    def envelope_address(mailbox):
        local, domain = mailbox.rsplit("@", 1)
        return local + "@" + domain.lower()

    fields = [envelope_address(sender), envelope_address(payload.recipient), payload.subject, payload.body]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()


def _email_receipts(conn):
    prepare(conn)
    conn.execute("""CREATE TABLE IF NOT EXISTS outreach_email_receipts(
        fingerprint TEXT PRIMARY KEY, ticket TEXT NOT NULL UNIQUE,
        log_id INTEGER NOT NULL REFERENCES outreach_log(id), status TEXT NOT NULL, envelope_key TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS outreach_smtp_attempts(
        message_id TEXT PRIMARY KEY, ticket TEXT NOT NULL UNIQUE, log_id INTEGER NOT NULL REFERENCES outreach_log(id),
        status TEXT NOT NULL, attempted_at TEXT NOT NULL)""")


def _email_record(conn, payload):
    if not payload.log_id:
        try:
            return record(conn, company=payload.company, role=payload.role, channel=payload.channel, catalog_key=payload.catalog_key)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    job = None
    if payload.catalog_key:
        from . import catalog

        job = catalog._lookup(conn, payload.catalog_key)
        if (job["company"], job["title"]) != (payload.company, payload.role):
            raise HTTPException(409, "Reopen the selected job to refresh its employer and role.")
    row = conn.execute("SELECT * FROM outreach_log WHERE id=?", (payload.log_id,)).fetchone()
    if (not row or row["state"] != "Drafted"
            or (row["company"], row["role"], row["channel"]) != (payload.company, payload.role, payload.channel)
            or (job and payload.log_id not in {r["id"] for r in for_vacancy(conn, job)})):
        raise HTTPException(409, "Choose a matching unsent draft.")
    return row["id"]


@router.post("/api/outreach/email/preview")
def preview_email(payload: EmailDraft, request: Request):
    settings = _email_account(payload, request)
    key = _receipt_key(payload, settings.owner)
    with store.session() as conn:
        _email_receipts(conn)
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM outreach_email_receipts WHERE fingerprint=?", (key,)).fetchone()
        if row and payload.log_id is not None and payload.log_id != row["log_id"]:
            raise HTTPException(409, "This message belongs to a different outreach entry.")
        if row and row["status"] in {"sending", "uncertain", "accepted"}:
            raise HTTPException(409, "This message has a delivery attempt. Check the tracker and mailbox before any further action.")
        if row and conn.execute("SELECT state FROM outreach_log WHERE id=?", (row["log_id"],)).fetchone()[0] != "Drafted":
            raise HTTPException(409, "This outreach entry has already moved beyond the draft stage.")
        if row and row["status"] == "ready":
            log_id, ticket = row["log_id"], row["ticket"]
        else:
            log_id = row["log_id"] if row else _email_record(conn, payload)
            ticket = secrets.token_urlsafe(32)
            conn.execute("""INSERT INTO outreach_email_receipts VALUES (?,?,?,'ready',?)
                ON CONFLICT(fingerprint) DO UPDATE SET ticket=excluded.ticket,status='ready'""", (key, ticket, log_id, _envelope_key(payload, settings.owner)))
    return {"ticket": ticket, "log_id": log_id, "sender": settings.owner, "recipient": payload.recipient,
            "subject": payload.subject, "body": payload.body}


@router.post("/api/outreach/email/send")
def send_email(payload: EmailSend, request: Request):
    from . import mail_digest

    settings = _email_account(payload, request)
    if not payload.confirmed:
        raise HTTPException(422, "Confirm the sender, recipient and exact message before sending.")
    try:
        message = EmailMessage()
        message["To"], message["From"], message["Subject"] = payload.recipient, settings.owner, payload.subject
        message_id = make_msgid(domain="roletrail.local")
        message["Message-ID"] = message_id
        message.set_content(payload.body)
        message.as_bytes()  # Validate serialization before reserving an external send.
    except (ValueError, TypeError, UnicodeError):
        raise HTTPException(422, "The reviewed email could not be prepared for delivery.") from None
    key = _receipt_key(payload, settings.owner)
    with store.session() as conn:
        _email_receipts(conn)
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""SELECT r.*, l.state FROM outreach_email_receipts r
            JOIN outreach_log l ON l.id=r.log_id WHERE fingerprint=? AND ticket=?""", (key, payload.ticket)).fetchone()
        if not row:
            raise HTTPException(409, "Preview this exact message and sender before sending.")
        if payload.log_id is not None and payload.log_id != row["log_id"]:
            raise HTTPException(409, "This review belongs to a different outreach entry.")
        if row["status"] == "accepted":
            prior = conn.execute("SELECT message_id FROM outreach_smtp_attempts WHERE ticket=?", (payload.ticket,)).fetchone()
            return {"log_id": row["log_id"], "status": "accepted", "message_id": prior[0] if prior else None}
        if row["status"] != "ready" or row["state"] != "Drafted":
            raise HTTPException(409, "Check the prior attempt and mailbox before taking further action.")
        # Reserve this ledger entry as well as the exact message. Two tabs may
        # hold different edited previews for a single draft.
        prior = conn.execute("""SELECT 1 FROM outreach_email_receipts WHERE (log_id=? OR envelope_key=?)
            AND status IN ('sending','uncertain','accepted')""", (row["log_id"], row["envelope_key"])).fetchone()
        if prior:
            raise HTTPException(409, "The outreach entry already has a delivery attempt.")
        conn.execute("UPDATE outreach_email_receipts SET status='sending' WHERE fingerprint=?", (key,))
        conn.execute("INSERT INTO outreach_smtp_attempts VALUES (?,?,?,'sending',?)",
                     (message_id, payload.ticket, row["log_id"], store.now()))
    try:
        mail_digest.send_to_mailbox(settings, message, payload.recipient)
    except mail_digest.DefinitelyUnsent:
        outcome = "refused"
    except (mail_digest.MailError, OSError):
        outcome = "uncertain"
    else:
        outcome = "accepted"
    with store.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE outreach_email_receipts SET status=? WHERE fingerprint=?", (outcome, key))
        conn.execute("UPDATE outreach_smtp_attempts SET status=? WHERE message_id=?", (outcome, message_id))
        if outcome == "accepted":
            state = conn.execute("SELECT state FROM outreach_log WHERE id=?", (row["log_id"],)).fetchone()[0]
            if state == "Drafted":
                update(conn, row["log_id"], "Sent by me")
    return {"log_id": row["log_id"], "status": outcome, "message_id": message_id}
