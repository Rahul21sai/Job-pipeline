"""Review and send one approved résumé to the mailbox advertised for one employer vacancy."""
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import make_msgid
import hashlib
import json
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import autofill, catalog, config, mail_digest, resume_workspace, store, tracker
from .connector_setup import _origin
from .discover.base import from_employer
from .vacancy_identity import company_key, public_alias_url

router = APIRouter(prefix="/api/application-email")
_ADDRESS = r"[A-Za-z0-9_+%-]+(?:\.[A-Za-z0-9_+%-]+)*@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+"
_INSTRUCTION = re.compile(
    r"(?:(?:to apply|how to apply)[,:]?\s+)?(?:please\s+)?"
    r"(?:(?:send|email|submit)\s+(?:your|a)\s+(?:résumé|resume|CV|application)\s+to|"
    r"apply\s+by\s+(?:emailing|email\s+to)|to\s+apply[,:]?\s+email)\s+"
    r"(" + _ADDRESS + r")[.!]?", re.IGNORECASE | re.ASCII)
_NEGATIVE = re.compile(
    r"\b(?:do not|don['’]t|never|cannot|unable to)\s+(?:apply|send|submit|email|accept)"
    r"|\bno (?:e-?mail applications|applications (?:via|by) e-?mail)"
    r"|\b(?:e-?mail applications?|applications? (?:via|by) e-?mail)\s+"
    r"(?:(?:is|are|will be|will)\s+)?(?:not|never|no longer)\s+(?:be )?(?:accepted|considered|reviewed|processed)"
    r"|\b(?:e-?mail application (?:route|option)|application (?:inbox|mailbox))\s+"
    r"(?:is|has been)\s+(?:closed|discontinued|no longer (?:available|active|accepted))"
    r"|\b(?:only accept applications|accept applications only|applications must be (?:made|submitted)|apply only)\s+"
    r"(?:through|via|on|using)\s+(?:(?:our|the|company|online|careers?|application)\s+)*(?:portal|website|site|page)\b",
    re.I,
)
_EXTRA_REQUIREMENTS = re.compile(
    r"\b(?:subject line|(?:email|use the|with the) subject|subject[: ]+must|cover(?:ing)? letter|"
    r"writing sample|code sample|salary expectations|work samples?|portfolios?|"
    r"application form|transcripts?|letters? of recommendation|references? (?:required|with)|"
    r"copy (?:in|to)|carbon copy|bcc|cc[: ])\b|"
    r"\b(?:attach|enclose|include|mention|quote|provide)\b.{0,70}"
    r"\b(?:subject|reference|code|link|sample|letter|document|notice period|expectations|salary|file name)\b", re.I)
_RECOVERY = "Check the sender’s mail-provider delivery logs for this Message-ID. If acceptance is verified, record that confirmation here. Leave an unknown attempt pending."
_SCHEMA = """CREATE TABLE IF NOT EXISTS application_email_receipts(
    app INTEGER PRIMARY KEY REFERENCES applications(id), state TEXT NOT NULL, preview TEXT NOT NULL,
    message_id TEXT NOT NULL UNIQUE, started TEXT NOT NULL, recipient TEXT NOT NULL, posting TEXT NOT NULL,
    version INTEGER NOT NULL, sha TEXT NOT NULL REFERENCES tracker_files(sha), filename TEXT NOT NULL)"""


def instructions(conn, row):
    """Read original employer text, never an aggregated description or candidate input."""
    target, _, _ = autofill.job_destination(row)
    if not target or not row.get("job_id"):
        return None
    source = store.get_job(conn, row["job_id"])
    if (not source or source["description_is_summary"] or source["source"] != row["source"]
            or source["fingerprint"] != row["catalog_id"]):
        return None
    # A corroborated alias can supply additional employer instructions. Do not
    # use historical publisher or referral text as authority for email delivery.
    matches = {}
    primary_recipient = None
    for observed in conn.execute("""SELECT source,fingerprint,description,description_is_summary FROM jobs
               WHERE fingerprint IN (SELECT value FROM json_each(?))""", (json.dumps(row["alias_ids"]),)):
        if not from_employer(observed["source"]) or observed["description_is_summary"]:
            continue
        description = observed["description"] or ""
        if _NEGATIVE.search(description) or _EXTRA_REQUIREMENTS.search(description):
            return None
        for sentence in re.split(r"\n+|(?<=[.!?])\s+", description):
            line = " ".join(sentence.split())
            if match := _INSTRUCTION.fullmatch(line):
                if len(match[1]) > 254:
                    return None
                matches[match[1]] = line
                if observed["fingerprint"] == row["catalog_id"]:
                    primary_recipient = match[1]
    if primary_recipient and len(matches) == 1:
        return primary_recipient, matches[primary_recipient]
    return None


def _local_write(request: Request):
    if (request.headers.getlist("origin") != [_origin(request)]
            or request.headers.getlist("x-roletrail") != ["local"]
            or request.headers.getlist("sec-fetch-site") not in ([], ["same-origin"], ["none"])):
        raise HTTPException(403, "Review the email application in this local workspace.")


class Preview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    job: str = Field(min_length=1, max_length=254)


class Send(Preview):
    preview_id: str = Field(pattern="^[a-f0-9]{64}$")
    confirmed: bool


class ConfirmReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    app: int = Field(gt=0, le=2**63-1)
    message_id: str = Field(min_length=1, max_length=200)
    provider_confirmed: bool


def _settings():
    if (config.env("JF_APPLICATION_SMTP_ENABLED").lower().strip() == "true"
            and config.is_owner_database(config.DB_PATH)):
        try:
            return mail_digest.Settings.load()
        except (mail_digest.MailError, OSError):
            pass
    return None


def _packet(conn, vacancy, settings):
    from .portal import avoid_duplicate

    avoid_duplicate(conn, vacancy)
    evidence = instructions(conn, vacancy)
    if not evidence:
        raise HTTPException(409, "An active verified employer posting must explicitly invite applications at one email address.")
    resume_workspace._schema(conn)
    history = resume_workspace._history(conn, vacancy)
    if not history or not history[0]["approved_at"]:
        raise HTTPException(409, "Approve the latest résumé version for this vacancy in the résumé studio first.")
    version = resume_workspace._get(conn, history[0]["id"])
    if resume_workspace.posting_changed(vacancy, version):
        raise HTTPException(409, "The employer posting changed. Check the current description in Résumé Studio, "
                                 "then prepare and approve a new version before sending.")
    pdf, problem = resume_workspace.version_pdf(version)
    if problem:
        raise HTTPException(409, problem)
    title = " ".join(vacancy["title"].split())
    company = " ".join(vacancy["company"].split())
    name = version["draft"].splitlines()[0]
    subject = f"Application for {title}"
    if not autofill._clean_text(subject, 254):
        raise HTTPException(409, "Check the role title on the employer posting.")
    recipient, instruction = evidence
    packet = {"job": vacancy["catalog_id"], "sender": settings.owner if settings else "", "recipient": recipient,
              "subject": subject, "body": f"Dear {company} hiring team,\n\nI am applying for the {title} position. My résumé is attached.\n\nThank you,\n{name}",
              "posting": vacancy["url"], "instruction": instruction, "version": version["id"],
              "filename": f"resume-{version['id']}.pdf", "sha": hashlib.sha256(pdf).hexdigest()}
    # Bind the confirmation to current terms without sending the full posting to the client.
    evidence = resume_workspace._posting_evidence(vacancy)
    confirmation = json.dumps([packet, evidence, vacancy.get("req_id")], sort_keys=True, ensure_ascii=False)
    packet["preview_id"] = hashlib.sha256(confirmation.encode()).hexdigest()
    return packet, pdf


@router.post("/preview", dependencies=[Depends(_local_write)])
def preview(payload: Preview):
    with store.session() as conn:
        conn.execute("BEGIN")
        vacancy = catalog._lookup(conn, payload.job)
        packet, _ = _packet(conn, vacancy, _settings())
    return packet


def _receipt(row):
    return {"app": row["app"], "status": row["state"], "message_id": row["message_id"],
            "recipient": row["recipient"], "sha": row["sha"], "version": row["version"],
            "recovery": _RECOVERY if row["state"] in {"reserved", "uncertain"} else ""}


def existing_receipt(conn, vacancy):
    if not all(autofill._table_exists(conn, table) for table in ("application_email_receipts", "resume_versions")):
        return None
    rows = conn.execute("""SELECT delivery.* FROM application_email_receipts delivery
        JOIN resume_versions v ON v.id=delivery.version
        WHERE v.job_key IN (SELECT value FROM json_each(?)) ORDER BY app LIMIT 2""",
                        (json.dumps(vacancy["alias_ids"]),)).fetchall()
    if len(rows) > 1:
        raise HTTPException(409, "Multiple delivery records match this vacancy. Review the application tracker.")
    return _receipt(rows[0]) if rows else None


def _tracker_for_delivery(conn, vacancy):
    """Do not let a newer draft hide an earlier submission or adopt an unrelated role."""
    keys = set(vacancy["alias_ids"])
    urls = {public_alias_url(url) or url for url in (vacancy["url"], *vacancy["_cross_urls"])}
    owner = company_key(vacancy["company"])
    title = company_key(vacancy["title"])
    matches = []
    for item in conn.execute("""
        SELECT a.id, a.job_id, a.company, a.role, a.applied_at, a.outcome,
               j.fingerprint, j.url, d.posting
        FROM applications a LEFT JOIN jobs j ON j.id=a.job_id
        LEFT JOIN tracker_details d ON d.app=a.id
    """):
        links = {public_alias_url(link) or link for link in (item["posting"], item["url"]) if link}
        same_job = item["job_id"] == vacancy["job_id"] or item["fingerprint"] in keys
        if not same_job and not links.intersection(urls):
            continue
        if item["applied_at"] or item["outcome"] != "prepared":
            raise HTTPException(409, "An existing tracker entry records a submission or later stage for this vacancy. Review Applications.")
        if (company_key(item["company"]) != owner or company_key(item["role"]) != title
                or (item["job_id"] is not None and not same_job) or links - urls):
            raise HTTPException(409, "A tracking record identifies a different employer, role or posting. Resolve it in Applications before sending.")
        matches.append(item["id"])
    if len(matches) > 1:
        raise HTTPException(409, "Multiple tracker drafts match this vacancy. Review them in Applications before sending.")
    if matches:
        return matches[0]
    app = store.record_application(conn, job_id=vacancy["job_id"], company=vacancy["company"], role=vacancy["title"])
    tracker.log(conn, app, "Saved posting", f"Job {vacancy['job_id']}")
    return app


def _record_acceptance(conn, row, wording):
    application = tracker.row(conn, row["app"])
    if (application["applied_at"] or application["outcome"] != "prepared"
            or tracker._other_submission(conn, row["app"])):
        # Other clients can update legacy ledgers outside tracker.record_sent.
        # Never replace an existing application date, channel, stage or PDF.
        conn.execute("UPDATE application_email_receipts SET state='accepted_review' WHERE app=?", (row["app"],))
        tracker.log(conn, row["app"], "Application email accepted", f"{wording} {row['message_id']}. Review the existing submission record.")
        return
    conn.execute("UPDATE application_email_receipts SET state='accepted' WHERE app=?", (row["app"],))
    attachment = conn.execute("SELECT content FROM tracker_files WHERE sha=?", (row["sha"],)).fetchone()[0]
    tracker.record_sent(conn, row["app"], at=row["started"], channel="email_application", source="upload",
                        receipt=f"{wording} {row['message_id']}", posting=row["posting"],
                        uploaded=attachment, name=row["filename"])


@router.post("/send", dependencies=[Depends(_local_write)])
def send(payload: Send):
    return _deliver(payload)


def _deliver(payload: Send, *, authorize=None):
    """Reserve once before SMTP. A worker must authorize under this same lock."""
    settings = _settings()
    if not settings:
        raise HTTPException(409, "Enable application SMTP and configure your sending account in the owner workspace.")
    if not payload.confirmed:
        raise HTTPException(422, "Review and confirm the recipient, message and attached PDF.")
    with tracker.session(write=True) as conn:
        conn.execute(_SCHEMA)
        vacancy = catalog._lookup(conn, payload.job)
        existing = existing_receipt(conn, vacancy)
        if authorize and existing:
            raise HTTPException(409, "An email attempt already exists. Review its receipt in Applications.")
        if existing and existing["status"] != "refused":
            return existing
        packet, pdf = _packet(conn, vacancy, settings)
        if packet["preview_id"] != payload.preview_id:
            raise HTTPException(409, "The email application changed. Preview its current details again.")
        app = _tracker_for_delivery(conn, vacancy)
        prior = conn.execute("SELECT * FROM application_email_receipts WHERE app=?", (app,)).fetchone()
        if authorize and prior:
            raise HTTPException(409, "Check the existing delivery receipt in Applications.")
        if prior and prior["state"] != "refused":
            return _receipt(prior)
        application = tracker.row(conn, app)
        if application["applied_at"] or application["outcome"] != "prepared":
            raise HTTPException(409, "This application is already recorded in the tracker.")
        message_id = make_msgid(domain="roletrail.local")
        # Construct and serialize before committing the reservation, so malformed
        # headers or content never leave an unsent application stranded.
        try:
            message = EmailMessage()
            message["From"], message["To"] = settings.owner, packet["recipient"]
            message["Subject"], message["Message-ID"] = packet["subject"], message_id
            message.set_content(packet["body"])
            message.add_attachment(pdf, maintype="application", subtype="pdf", filename=packet["filename"])
            message.as_bytes()
        except (ValueError, UnicodeError, TypeError):
            raise HTTPException(422, "The application message could not be prepared. Review the job title and résumé.") from None
        started = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if authorize:
            authorize(conn, vacancy, packet, app, message_id, started)
        conn.execute("INSERT OR IGNORE INTO tracker_files VALUES(?,?)", (packet["sha"], pdf))
        conn.execute("""INSERT INTO application_email_receipts VALUES(?, 'reserved', ?,?,?,?,?,?,?,?)
            ON CONFLICT(app) DO UPDATE SET state='reserved',preview=excluded.preview,
            message_id=excluded.message_id,started=excluded.started,recipient=excluded.recipient,
            posting=excluded.posting,version=excluded.version,sha=excluded.sha,filename=excluded.filename""",
                     (app, payload.preview_id, message_id, started, packet["recipient"], packet["posting"],
                      packet["version"], packet["sha"], packet["filename"]))
    try:
        mail_digest.send_to_mailbox(settings, message, packet["recipient"])
    except mail_digest.DefinitelyUnsent:
        state = "refused"
    except (mail_digest.MailError, OSError):
        state = "uncertain"
    else:
        state = "accepted"
    with tracker.session(write=True) as conn:
        row = conn.execute("SELECT * FROM application_email_receipts WHERE app=?", (app,)).fetchone()
        if row["state"] == "reserved" and row["message_id"] == message_id:
            if state == "accepted":
                _record_acceptance(conn, row, "SMTP accepted")
            else:
                conn.execute("UPDATE application_email_receipts SET state=? WHERE app=?", (state, app))
        return _receipt(conn.execute("SELECT * FROM application_email_receipts WHERE app=?", (app,)).fetchone())


@router.post("/confirm-acceptance", dependencies=[Depends(_local_write)])
def confirm_acceptance(payload: ConfirmReceipt):
    if not payload.provider_confirmed or not config.is_owner_database(config.DB_PATH):
        raise HTTPException(409, "Confirm the sending provider’s delivery record in the owner workspace.")
    with tracker.session(write=True) as conn:
        conn.execute(_SCHEMA)
        row = conn.execute("SELECT * FROM application_email_receipts WHERE app=? AND message_id=?",
                           (payload.app, payload.message_id)).fetchone()
        if not row or row["state"] not in {"reserved", "uncertain", "accepted", "accepted_review"}:
            raise HTTPException(409, "No matching pending delivery receipt.")
        if row["state"] in {"reserved", "uncertain"}:
            _record_acceptance(conn, row, "Provider acceptance confirmed by owner")
        return _receipt(conn.execute("SELECT * FROM application_email_receipts WHERE app=?", (payload.app,)).fetchone())
