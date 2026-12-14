"""Owner-only inbox and relationships over RoleTrail's existing records.

Inbox rows are projections. Reading them doesn't fetch mail, advance an application,
confirm delivery, create leads or change the priority monitor's receipt state.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
import re
import sqlite3
from typing import Literal
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import config, leads, store
from .hosted_access import is_hosted, require_owner
from .workspace_ui import workspace

router = APIRouter(dependencies=[Depends(require_owner)])
_UI = Path(__file__).with_name("ui")


def _page(active):
    def read(extension):
        return (_UI / f"work_inbox.{extension}").read_text(encoding="utf-8")

    html = (read("html").replace("{{PAGE}}", active)
            .replace("{{TITLE}}", active.capitalize()).replace("/* STYLE */", read("css"))
            .replace("/* SCRIPT */", read("js")))
    return workspace(html, active)


@router.get("/inbox", response_class=HTMLResponse)
def inbox_page():
    return _page("inbox")


@router.get("/relationships", response_class=HTMLResponse)
def relationships_page():
    return _page("relationships")


class Contact(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    name: str = Field(min_length=1, max_length=120)
    company: str = Field(min_length=1, max_length=160)
    title: str = Field(default="", max_length=120)
    profile: str = Field(default="", max_length=512)
    stage: Literal["Saved", "Contacted", "Reply received", "Interview", "Closed"] = "Saved"
    due: str = Field(default="", max_length=10)
    note: str = Field(default="", max_length=1000)
    version: int = Field(default=0, ge=0)


def _prepare(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS relationship_contacts(
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, company TEXT NOT NULL,
        title TEXT NOT NULL, profile TEXT NOT NULL, stage TEXT NOT NULL, due TEXT NOT NULL,
        updated TEXT NOT NULL, version INTEGER NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS relationship_history(
        id INTEGER PRIMARY KEY, contact INTEGER NOT NULL REFERENCES relationship_contacts(id)
        ON DELETE CASCADE, recorded TEXT NOT NULL, stage TEXT NOT NULL, due TEXT NOT NULL,
        note TEXT NOT NULL)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS relationship_events_by_contact
                    ON relationship_history(contact,id)""")


def _profile(value):
    if not value:
        return ""
    try:
        parsed = urlsplit(value)
        if (parsed.scheme == "https" and parsed.netloc.lower() in {
                "linkedin.com", "in.linkedin.com", "www.linkedin.com"}
                and re.fullmatch(r"/in/[\w-]{2,120}/?", parsed.path)):
            return "https://www.linkedin.com" + parsed.path.rstrip("/") + "/"
    except ValueError:
        pass
    raise HTTPException(422, "Enter a public LinkedIn profile URL or leave it blank.")


async def _contact(request: Request):
    await leads.local_action(request)
    if request.headers.get("origin") != require_owner(request):
        raise HTTPException(403, "Use the private Relationships page.")
    if request.headers.get("content-type", "").partition(";")[0] != "application/json":
        raise HTTPException(415, "Use the contact form.")
    body = bytearray()
    async for block in request.stream():
        if len(body) + len(block) > 12_288:
            raise HTTPException(413, "Choose a shorter contact note.")
        body.extend(block)
    try:
        data = Contact.model_validate_json(body)
        if data.due and date.fromisoformat(data.due).isoformat() != data.due:
            raise ValueError
    except (ValidationError, ValueError):
        # Keep private notes and submitted names out of validation errors.
        raise HTTPException(422, "Check the contact name, company and follow-up date.") from None
    data.profile = _profile(data.profile)
    if data.stage == "Closed":
        data.due = ""
    return data


@router.post("/api/relationships")
@router.post("/api/relationships/{contact_id}")
def save_contact(data: Contact = Depends(_contact), contact_id: int | None = None):
    stamp = store.now()
    values = (data.name, data.company, data.title, data.profile, data.stage, data.due, stamp)
    with store.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _prepare(conn)
        if contact_id is None:
            contact_id = conn.execute("""INSERT INTO relationship_contacts
                (name,company,title,profile,stage,due,updated,version) VALUES(?,?,?,?,?,?,?,1)""",
                values).lastrowid
        else:
            changed = conn.execute("""UPDATE relationship_contacts SET name=?,company=?,title=?,
                profile=?,stage=?,due=?,updated=?,version=version+1 WHERE id=? AND version=?""",
                (*values, contact_id, data.version))
            if not changed.rowcount:
                raise HTTPException(409, "This contact changed. Refresh before editing it again.")
        conn.execute("""INSERT INTO relationship_history(contact,recorded,stage,due,note)
            VALUES(?,?,?,?,?)""", (contact_id, stamp, data.stage, data.due, data.note))
    return {"id": contact_id}


@router.delete("/api/relationships/{contact_id}")
async def delete_contact(contact_id: int, version: int, request: Request):
    await leads.local_action(request)
    if request.headers.get("origin") != require_owner(request):
        raise HTTPException(403, "Use the private Relationships page.")
    return await run_in_threadpool(_remove, contact_id, version)


def _remove(contact_id, version):
    with store.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _prepare(conn)
        if not conn.execute("SELECT 1 FROM relationship_contacts WHERE id=? AND version=?",
                            (contact_id, version)).fetchone():
            raise HTTPException(409, "This contact changed. Refresh before removing it.")
        conn.execute("DELETE FROM relationship_history WHERE contact=?", (contact_id,))
        conn.execute("DELETE FROM relationship_contacts WHERE id=?", (contact_id,))
    return {"removed": True}


def _stamp(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds")
    return value or ""


def _item(group, title, detail, source, stamp, href, **fields):
    return dict(group=group, title=title, detail=detail, source=source,
                stamp=_stamp(stamp), href=href, **fields)


def _tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _tracker_events(conn, tables, today):
    due = "d.follow_up" if "tracker_details" in tables else "NULL"
    join = "LEFT JOIN tracker_details d ON a.id=d.app" if "tracker_details" in tables else ""
    for r in conn.execute(f"""SELECT a.id,company,role,outcome,response_kind,first_response_at,
        updated_at,{due} AS due FROM applications a {join}"""):
        href = f"/tracker?id={r['id']}"
        title = f"{r['company']} · {r['role']}"
        if r["outcome"] in {"screen", "interview", "offer"}:
            label = {"screen": "Screening", "interview": "Interview", "offer": "Offer"}[r["outcome"]]
            group = "Interviews" if r["outcome"] != "offer" else "Replies"
            yield _item(group, title, f"{label} stage", "Applications", r["updated_at"], href)
        elif r["outcome"] == "rejected":
            yield _item("Decisions", title, "Application rejected", "Applications", r["updated_at"], href)
        elif r["first_response_at"] and r["response_kind"] == "human":
            yield _item("Replies", title, "Human reply recorded", "Applications",
                        r["first_response_at"], href)
        if r["due"] and r["due"] <= today and r["outcome"] not in {
                "offer", "withdrawn", "rejected", "ghosted"}:
            yield _item("Follow-ups", title, "Follow-up due", "Applications", r["due"], href)
    if "application_email_receipts" in tables:
        for r in conn.execute("""SELECT app,company,role,state,started FROM application_email_receipts
                JOIN applications ON app=applications.id WHERE state IN ('refused','uncertain','accepted_review')"""):
            label = {"refused": "Delivery refused", "uncertain": "Delivery uncertain · verify first",
                     "accepted_review": "Accepted by SMTP · check submission record"}[r["state"]]
            yield _item("Issues", f"{r['company']} · {r['role']}", label, "Application email",
                        r["started"], f"/tracker?id={r['app']}")


def _relationship_events(conn, tables, today):
    if "relationship_contacts" in tables:
        for r in conn.execute("""SELECT c.id,c.name,c.company,c.stage,c.due,c.updated,
                (SELECT min(h.recorded) FROM relationship_history h WHERE h.contact=c.id
                  AND h.id>COALESCE((SELECT max(prior.id) FROM relationship_history prior
                         WHERE prior.contact=c.id AND prior.stage<>c.stage),0)) AS stage_since
                FROM relationship_contacts c"""):
            href = f"/relationships?contact={r['id']}"
            title = f"{r['name']} · {r['company']}"
            if r["stage"] in {"Interview", "Reply received"}:
                group = "Replies" if r["stage"] == "Reply received" else "Interviews"
                yield _item(group, title, r["stage"], "Relationships", r["stage_since"] or r["updated"], href)
            if r["due"] and r["due"] <= today:
                yield _item("Follow-ups", title, "Contact follow-up due", "Relationships", r["due"], href)
    if "outreach_log" in tables:
        for r in conn.execute("SELECT company,role,channel,state,due,touched FROM outreach_log"):
            title = f"{r['company']} · {r['role']}"
            if r["state"] == "Replied":
                yield _item("Replies", title, f"{r['channel']} · reply recorded",
                            "Outreach", r["touched"], "/outreach")
            elif r["state"] != "Closed" and r["due"] and r["due"] <= today:
                yield _item("Follow-ups", title, r["channel"], "Outreach", r["due"], "/outreach")
    if "outreach_smtp_attempts" in tables:
        for r in conn.execute("""SELECT company,role,status,attempted_at FROM outreach_smtp_attempts
                JOIN outreach_log ON outreach_log.id=log_id
                WHERE outreach_smtp_attempts.rowid IN (
                    SELECT max(rowid) FROM outreach_smtp_attempts GROUP BY log_id)
                AND status IN ('uncertain','refused')"""):
            label = "Delivery refused" if r["status"] == "refused" else "Delivery uncertain · verify first"
            yield _item("Issues", f"{r['company']} · {r['role']}", label, "Outreach",
                        r["attempted_at"], "/outreach")


def _sources(conn, tables, report):
    if "collection_schedules" in tables:
        for r in conn.execute("""SELECT source,last_state,finished FROM collection_schedules
                WHERE enabled=1 AND last_state IN ('failed','partial')"""):
            if r["source"] == "x" and not config.X_SEARCH_ENABLED:
                continue
            yield _item("Issues", r["source"], "Last collection " + r["last_state"],
                        "Schedules", r["finished"], "/collection")
    if "workbench_runs" in tables:
        r = conn.execute("""SELECT finished,scan_state,failures FROM workbench_runs
            WHERE finished IS NOT NULL ORDER BY id DESC LIMIT 1""").fetchone()
        if r and (r["scan_state"] in {"failed", "partial"} or r["failures"]):
            yield _item("Issues", "Job discovery", "Last scan · " + r["scan_state"],
                        "Discovery", r["finished"], "/status")
    for source in report["sources"]:
        if source["last_error"]:
            yield _item("Issues", source["company"], "Check source or delivery",
                        "Priority monitor", report.get("heartbeat"), "/monitor")
    # A later edit supersedes the original alert's display for that posting. An
    # unresolved delivery attempt still needs its own independent review action.
    seen = set()
    for change in report.get("changes", ()):
        if change["status"] in {"superseded", "dismissed"}:
            continue
        key = change["url"] or (change["board"], change["ident"])
        uncertain = change["status"] == "uncertain"
        if key in seen and not uncertain:
            continue
        seen.add(key)
        label = change["kind"].capitalize()
        if change["kind"] == "edited" and change["detail"]:
            label += " · " + ", ".join(sorted(change["detail"]))
        if uncertain:
            label += " · delivery uncertain"
        yield _item("Issues" if uncertain else "Priority",
                    f"{change['company']} · {change['title']}", label, "Posting changes",
                    change["detected"], "/monitor")
    for r in report["recent"]:
        if r["state"] == "duplicate" or (not r["live"] and r["state"] != "uncertain"):
            continue
        key = r["url"] or (r["board"], r["ident"])
        if key in seen and r["state"] != "uncertain":
            continue
        seen.add(key)
        label = {"ready": "Ready for review", "undated": "Posting date unknown",
                 "sent": "Alert sent", "uncertain": "Delivery uncertain · verify first"}[r["state"]]
        group = "Issues" if r["state"] == "uncertain" else "Priority"
        href = "/monitor"
        if r.get("catalog_id") and r["state"] != "uncertain":
            href = "/jobs?job=" + quote(r["catalog_id"], safe="")
        yield _item(group, f"{r['company']} · {r['title']}", label, "Priority monitor",
                    r["first_seen"], href)
    if "research_signals" in tables:
        for r in conn.execute("""SELECT id,title,company,url,source,first_seen FROM research_signals
                WHERE reviewed=0 ORDER BY first_seen DESC,id DESC LIMIT 250"""):
            if r["url"] not in seen:
                yield _item("Leads", r["title"], r["company"] or "Verify the employer posting",
                            r["source"], r["first_seen"], "/leads#signals",
                            signal=r["id"], url=leads.clean_url(r["url"]))


@router.get("/api/inbox")
def inbox():
    warning = ""
    report = {"sources": [], "recent": []}
    if not is_hosted():
        try:
            from .monitor_state import status_report
            report = status_report()
        except (OSError, sqlite3.Error, ImportError, ValueError):
            warning = "Priority history is unavailable. Other records are shown."
    today = date.today().isoformat()
    with store.session() as conn:
        tables = _tables(conn)
        items = list(_tracker_events(conn, tables, today))
        items.extend(_relationship_events(conn, tables, today))
        items.extend(_sources(conn, tables, report))
    # Separate records with distinct application IDs must remain independently actionable.
    unique = {tuple(item.values()): item for item in items}
    rows = sorted(unique.values(), key=lambda item: item["stamp"], reverse=True)
    return {"items": rows, "warning": warning, "today": today}


@router.get("/api/relationships")
def relationships():
    companies = {}
    contacts = {}

    def company(name):
        key = " ".join(name.split()).casefold()
        return companies.setdefault(key, dict(company=name, people=[], activity=[], applications=0, outreach=0))

    with store.session() as conn:
        tables = _tables(conn)
        if "relationship_contacts" in tables:
            for row in conn.execute("SELECT * FROM relationship_contacts ORDER BY updated DESC,id DESC"):
                person = dict(row, history=[])
                contacts[row["id"]] = person
                company(row["company"])["people"].append(person)
            for row in conn.execute("""SELECT contact,recorded,stage,due,note FROM relationship_history
                    ORDER BY id DESC"""):
                contacts[row["contact"]]["history"].append(dict(row))
        for row in conn.execute("SELECT id,company,role,outcome,updated_at FROM applications"):
            c = company(row["company"])
            c["applications"] += 1
            c["activity"].append(dict(label=row["role"], state=row["outcome"], stamp=row["updated_at"],
                                      href=f"/tracker?id={row['id']}"))
        if "outreach_log" in tables:
            key = "v.catalog_key" if "outreach_vacancies" in tables else "NULL"
            join = "LEFT JOIN outreach_vacancies v ON l.id=v.log_id" if "outreach_vacancies" in tables else ""
            for row in conn.execute(f"""SELECT l.company,l.role,l.channel,l.state,l.touched,{key} AS job
                    FROM outreach_log l {join}"""):
                c = company(row["company"])
                c["outreach"] += 1
                href = "/outreach"
                if row["job"]:
                    href += "?job=" + quote(row["job"], safe="")
                c["activity"].append(dict(label=f"{row['role']} · {row['channel']}", state=row["state"],
                                          stamp=row["touched"], href=href))
    for c in companies.values():
        c["activity"].sort(key=lambda item: item["stamp"], reverse=True)
        c["updated"] = max([r["stamp"] for r in c["activity"]] + [p["updated"] for p in c["people"]])
    return {"companies": sorted(companies.values(), key=lambda c: c["updated"], reverse=True)}


@router.get("/api/workspace/search")
def search_records(q: str):
    """Return owner-visible navigation targets only. Notes and answers never enter search."""
    term = q.strip()
    if not 2 <= len(term) <= 150:
        return {"records": []}
    with store.session() as conn:
        matches = [
            dict(title=r["role"], info="Application · " + r["company"], url=f"/tracker?id={r['id']}")
            for r in conn.execute("""
                SELECT id,role,company FROM applications
                WHERE instr(lower(company || ' ' || role), lower(?)) > 0
                ORDER BY updated_at DESC,id DESC LIMIT 4""", (term,))
        ]
        if "relationship_contacts" in _tables(conn):
            matches.extend(
                dict(title=r["name"], info="Contact · " + r["company"],
                     url=f"/relationships?contact={r['id']}")
                for r in conn.execute("""
                    SELECT id,name,company FROM relationship_contacts
                    WHERE instr(lower(name || ' ' || company || ' ' || title), lower(?)) > 0
                    ORDER BY updated DESC,id DESC LIMIT 4""", (term,))
            )
    return {"records": matches}
