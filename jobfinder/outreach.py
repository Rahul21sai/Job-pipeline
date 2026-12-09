"""User-authored correspondence and follow-up dates. No sending or contact enrichment."""

from datetime import date
from pathlib import Path
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from .workspace_ui import workspace
from . import store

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


class New(BaseModel):
    job_id: int | None = None
    company: str = Field(default="", max_length=150)
    role: str = Field(default="", max_length=200)
    channel: str


class Change(BaseModel):
    state: str
    due: date | None = None


def record(conn, *, job_id=None, company="", role="", channel):
    if channel not in CHANNELS:
        raise ValueError("Select an outreach channel.")
    if job_id is not None:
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
    return workspace((Path(__file__).with_name("ui") / "outreach.html").read_text(encoding="utf-8"), "outreach")


@router.get("/api/outreach")
def list_outreach():
    with store.session() as conn:
        prepare(conn)
        rows = conn.execute(
            "SELECT * FROM outreach_log ORDER BY (state IN ('Replied','Closed')), (due IS NULL), due,id DESC"
        )
        return {"templates": TEMPLATES, "rows": [dict(r) for r in rows]}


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
