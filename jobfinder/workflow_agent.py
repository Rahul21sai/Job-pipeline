"""Local workflow guidance over the catalog, résumé workspace and application tracker."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from starlette.concurrency import run_in_threadpool

from . import autofill, catalog, config, leads, outreach, resume_workspace, store, tracker, workbench
from .connector_setup import _origin
from .hosted_access import is_hosted

router = APIRouter(prefix="/api/agent")
Command = Literal["start", "save", "resume", "next", "collection", "configure", "collect", "sources",
                  "research", "shortlist", "prepare", "draft_resume", "autofill", "log", "follow_up",
                  "outreach", "alerts", "tracker", "connect_gmail", "connect_telegram", "connect_whatsapp",
                  "connect_x", "connect_instagram", "connect_notion", "linkedin", "export_excel", "preferences"]
_PHRASES = {
    "start": ("start", "start working on this job", "work on this job"),
    "save": ("save", "save this job", "add this job to my shortlist"),
    "resume": ("resume", "resume this job", "resume my last job", "continue my last job"),
    "next": ("next", "what should i do next", "what's next", "what is next", "show my next step"),
    "collection": ("collection", "show collection"),
    "configure": ("configure", "configure collection", "set up collection"),
    "collect": ("collect", "collect jobs", "find new jobs"),
    "sources": ("sources", "show sources"),
    "research": ("research", "review research", "show research"),
    "shortlist": ("shortlist", "show my shortlist", "open shortlist"),
    "prepare": ("prepare", "prepare my resume", "prepare my résumé", "prepare this application"),
    "draft_resume": ("create résumé draft", "draft my résumé", "draft my resume"),
    "autofill": ("autofill", "open autofill"),
    "log": ("log", "log an application", "log this application", "record my submission"),
    "follow_up": ("follow up", "show follow-ups", "review follow-ups"),
    "outreach": ("outreach", "open outreach", "draft outreach"),
    "alerts": ("alerts", "show alerts", "preview alerts"),
    "tracker": ("tracker", "show tracker", "open tracker"),
    "connect_gmail": ("connect gmail", "set up gmail"),
    "connect_telegram": ("connect telegram", "set up telegram"),
    "connect_whatsapp": ("connect whatsapp", "set up whatsapp"),
    "connect_x": ("connect x", "connect twitter", "set up x", "set up twitter"),
    "connect_instagram": ("connect instagram", "set up instagram"),
    "connect_notion": ("connect notion", "set up notion"),
    "linkedin": ("connect linkedin", "import linkedin links", "linkedin"),
    "export_excel": ("export excel", "export to excel", "download excel"),
    "preferences": ("search preferences", "open search preferences", "edit search preferences"),
}
_MUTATIONS = {"start", "save", "resume", "draft_resume"}
_COMMANDS = {phrase: command for command, phrases in _PHRASES.items() for phrase in phrases}
_LINKS = {
    "connect_gmail": ("Open Gmail setup.", "/settings/connections#gmail"),
    "connect_telegram": ("Open Telegram intake setup.", "/settings/connections#telegram"),
    "connect_whatsapp": ("Open WhatsApp alerts setup.", "/settings/connections#whatsapp"),
    "connect_x": (config.X_SEARCH_NOTICE, "/connections#links"),
    "connect_instagram": ("Open Instagram intake setup.", "/settings/connections#instagram"),
    "connect_notion": ("Open Notion tracker setup.", "/settings/connections#notion"),
    "linkedin": ("Open Sources to paste LinkedIn posting links.", "/connections#linkedin"),
    "export_excel": ("Download the tracker workbook.", "/api/tracker/export.xlsx"),
    "preferences": ("Open your job search preferences.", "/profile"),
}
_CREATE = """
CREATE TABLE IF NOT EXISTS workflow_runs (
    job_key TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_command TEXT NOT NULL
)
"""


class CommandRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    job: str | None = Field(default=None, min_length=1, max_length=512)
    command: Command | None = None
    text: str | None = Field(default=None, min_length=1, max_length=300)
    confirmed: bool = False

    @model_validator(mode="after")
    def one_command(self):
        if (self.command is None) == (self.text is None) or (self.confirmed and self.command not in _MUTATIONS):
            raise ValueError("Provide one command.")
        return self


def _request_origin(request, *, required=False):
    expected = _origin(request)
    origins = request.headers.getlist("origin")
    if ((origins or required) and origins != [expected]
            or request.headers.getlist("sec-fetch-site") not in ([], ["same-origin"], ["none"])):
        raise HTTPException(403, "Open the workflow agent directly on this computer.")


def _action(command, label, detail, href, **fields):
    return {"id": command, "label": label, "detail": detail, "href": href, **fields}


def _url(path, **params):
    return path + "?" + urlencode(params)


def _queues(conn, shortlist_count):
    today = date.today().isoformat()
    research = conn.execute("SELECT count(*) FROM research_signals WHERE reviewed=0").fetchone()[0]
    outreach_due = conn.execute(
        "SELECT count(*) FROM outreach_log WHERE state NOT IN ('Replied','Closed') AND due<=?", (today,)
    ).fetchone()[0]
    ledger = tracker.dashboard(conn, today)["counts"]
    # Reuse this read snapshot. A second connection can block behind a
    # pending writer whose commit is waiting for this snapshot to close.
    has_schedules = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='collection_schedules'"
    ).fetchone()
    enabled = (conn.execute("SELECT count(*) FROM collection_schedules WHERE enabled!=0 AND (source!='x' OR ?)",
                            (int(config.X_SEARCH_ENABLED),)).fetchone()[0]
               if has_schedules else 0)
    last_scan = conn.execute("SELECT scan_state, finished FROM workbench_runs ORDER BY id DESC LIMIT 1").fetchone()
    collection_detail = "Review scheduled sources and recent runs."
    if last_scan and last_scan["finished"]:
        outcomes = {"ok": "Completed", "failed": "Failed", "partial": "Partial results"}
        outcome = outcomes.get(last_scan["scan_state"])
        if outcome:
            collection_detail = f"Last board scan on {last_scan['finished'][:10]} · {outcome}."
    elif workbench.scan_active(conn):
        collection_detail = "A board scan is running."
    return [
        _action("collection", "Collection", collection_detail, "/collection", count=enabled),
        _action("sources", "Sources", "Review sources or import links and saved alerts.", "/connections#links", count=None),
        _action("research", "Research", "Review untriaged research signals.", "/leads", count=research),
        _action("shortlist", "Shortlist", "Open your saved vacancies.", "/jobs?saved=true", count=shortlist_count),
        _action("outreach", "Outreach", "Draft outreach or review due follow-ups.", "/outreach", count=outreach_due),
        _action("alerts", "Alerts", "Preview today's personal notifications.", "/connections#delivery", count=None),
        _action("tracker", "Applications", "Review applications and scheduled follow-ups.", "/tracker", count=ledger["sent"]),
        _action("follow_up", "Follow-ups", "Review applications with a follow-up due.", "/tracker?view=due", count=ledger["due"]),
    ]


def _tracking(conn, job):
    # A prior submission takes precedence over a newer draft, including manual receipts.
    keys = job["alias_ids"]
    marks = ",".join("?" for _ in keys)
    record = conn.execute(
        tracker.QUERY + f" WHERE (j.fingerprint IN ({marks}) OR a.job_id=?)"
        " ORDER BY (a.applied_at IS NOT NULL OR a.outcome!='prepared') DESC,a.id DESC LIMIT 1",
        (*keys, job.get("job_id")),
    ).fetchone()
    if tracker.submitted(record):
        return record

    aliases, conflict = (), False
    if job["_cross_urls"]:
        related = catalog._rows(conn, job["company"])
        aliases, conflict = catalog.vacancy_identity.AliasIndex(related).lookup(job["company"], job["url"])
    if not job["url"] or conflict or job["identity_review"] or tracker._shared_posting(conn, job["company"], job["url"]):
        return record
    rows = tracker.matching_records(conn, job["company"], [job["url"], *aliases], manual_only=True)
    return rows[0] if len(rows) == 1 and (not record or tracker.submitted(rows[0])) else record


def _add_run(conn, job, runs, command):
    canonical = job["catalog_id"]
    if command in {"start", "save"} and catalog._saved_ids(conn).isdisjoint(job["alias_ids"]):
        conn.execute("INSERT INTO catalog_bookmarks VALUES (?,?)", (canonical, store.now()))
    if len(runs) == 1 and runs[0]["job_key"] == canonical and runs[0]["last_command"] == command:
        return
    # An employer posting can absorb an older alias after collection. Fold both
    # runs back into the canonical key while preserving when work first started.
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    oldest = min((run["started_at"] for run in runs), default=now)
    conn.executemany("DELETE FROM workflow_runs WHERE job_key=?", ((row["job_key"],) for row in runs))
    conn.execute("INSERT INTO workflow_runs VALUES (?,?,?,?)", (canonical, oldest, now, command))


def _recent_packet(packet, latest, now):
    """A historical preparation alone does not establish a current handoff."""
    if not packet or not latest or not latest["approved_at"] or is_hosted():
        return False
    try:
        prepared = datetime.fromisoformat(packet["prepared_at"])
        approved = datetime.fromisoformat(latest["approved_at"])
        return approved <= prepared <= now < prepared + timedelta(milliseconds=autofill.PACKET_TTL_MS)
    except (TypeError, ValueError, OverflowError):
        return False


def _vacancy(conn, job, grouped_runs, bookmarks):
    versions = resume_workspace._history(conn, job)
    latest = versions[0] if versions else None
    approval = next((row["id"] for row in versions if row["approved_at"]), None)
    record = _tracking(conn, job)
    now = datetime.now(timezone.utc)
    applied = bool(record and (record["applied_at"] or record["outcome"] != "prepared"))
    changed = False
    if latest and not applied:
        source = conn.execute("SELECT source_json FROM resume_versions WHERE id=?", (latest["id"],)).fetchone()
        changed = resume_workspace.posting_changed(job, source)
        if changed:
            approval = None
    packet = autofill.prepared_receipt(conn, job["catalog_id"])
    recent = not changed and _recent_packet(packet, latest, now)
    runs = grouped_runs.get(job["catalog_id"], [])
    run = ({**{key: runs[0][key] for key in ("updated_at", "last_command")},
            "started_at": min(row["started_at"] for row in runs)} if runs else None)
    return {
        "job_id": job["catalog_id"], "title": job["title"], "company": job["company"],
        "status": catalog._status(job, now.timestamp()),
        "saved": not bookmarks.isdisjoint(job["alias_ids"]),
        "resume_versions": len(versions), "latest_resume_version": latest["id"] if latest else None,
        "approved_resume_version": approval, "applied": applied,
        "posting_changed": changed,
        "tracker_stage": record["outcome"] if record else None,
        "tracker_id": record["id"] if record else None,
        "follow_up_at": record["follow_up"] if record else None, "run": run,
        "packet_prepared_at": packet["prepared_at"] if packet else None,
        "packet_recent": recent and bool(autofill.job_destination(job, now)[0]),
    }


def _job_action(command, vacancy):
    key = vacancy["job_id"]
    tracker_url = (_url("/tracker", id=vacancy["tracker_id"]) if vacancy["tracker_id"]
                   else _url("/tracker", catalog_key=key)) + "#record"
    if command == "draft_resume":
        return _action(command, "Create résumé draft", "Use your saved master résumé and captured posting to create a draft for review.", "")
    if command == "prepare":
        return _action(command, "Prepare résumé", "Open the résumé workspace for this posting.", _url("/resume", job=key))
    if command == "autofill":
        return _action(command, "Open autofill", "Review which application fields have supporting evidence.", _url("/autofill", job=key))
    if command == "log":
        return _action(command, "Open application record", "Record the actual submission after you apply.", tracker_url)
    if command == "follow_up":
        return _action(command, "Review follow-up", "Open the tracker record for this application.",
                       tracker_url if vacancy["tracker_id"] else "/tracker?view=due")
    return _action("review", "Review posting", "Open the captured posting and check its status.", _url("/jobs", view="all", job=key))


def _next(vacancy, recent, queues):
    if vacancy is None:
        if recent:
            job = recent[0]
            return _action("resume", "Resume last job", f'{job["title"]} · {job["company"]}', _url("/agent", job=job["job_id"]))
        for command in ("follow_up", "shortlist", "research"):
            item = queues[command]
            if item["count"]:
                return item
        return queues["sources"]
    if vacancy["applied"]:
        command = "follow_up" if vacancy["tracker_stage"] not in tracker.CLOSED else "log"
        if command == "log":
            return {**_job_action(command, vacancy), "detail": "Review the recorded application and its history."}
        return _job_action(command, vacancy)
    if vacancy["status"] in catalog._INACTIVE:
        return _job_action("review", vacancy)
    if not vacancy["saved"]:
        return _action("start", "Start working on this job", "Save this vacancy and start a workflow.", "")
    if vacancy["latest_resume_version"] is None:
        return _job_action("draft_resume", vacancy)
    if vacancy["posting_changed"]:
        return {**_job_action("prepare", vacancy), "label": "Update résumé draft",
                "detail": "The employer posting changed. Check the current description and prepare a new draft."}
    if vacancy["approved_resume_version"] != vacancy["latest_resume_version"]:
        return {**_job_action("prepare", vacancy), "label": "Review résumé draft",
                "detail": "Review the latest résumé version in the workspace."}
    if vacancy["packet_recent"]:
        return {**_job_action("log", vacancy), "label": "Record a submitted application",
                "detail": "Finish the application on the employer site first. Use the tracker only after you submit."}
    return _job_action("autofill", vacancy)


def _result(command, vacancy, next_step, queues, confirmed):
    if command is None:
        return None
    if command in _LINKS:
        message, href = _LINKS[command]
        return {"message": message, "href": href}
    if command in _MUTATIONS and not confirmed:
        if not vacancy:
            return {"message": "Select a vacancy first.", "href": ""}
        messages = {
            "start": "Save this vacancy and start a workflow?",
            "save": "Save this vacancy to your shortlist?",
            "resume": "Resume this vacancy's saved workflow?",
            "draft_resume": "Create a résumé draft using your saved master and the captured job description?",
        }
        return {"message": messages[command], "href": "", "confirm_command": command}
    if command == "next":
        step = next_step
    elif command in {"start", "save", "resume"}:
        message = {
            "start": "The vacancy is saved and its workflow is ready.",
            "save": "The vacancy is saved to your shortlist.",
            "resume": "The saved workflow is open.",
        }[command]
        return {"message": message, "href": ""}
    elif command in queues and (command != "follow_up" or not vacancy):
        step = queues[command]
    elif command == "configure":
        step = _action(command, "Configure collection", "Open the collection settings.", "/collection")
    elif command == "collect":
        if is_hosted():
            step = _action(command, "Run a board scan", "Open Schedules to check employers now.", "/collection")
        else:
            step = _action(command, "Run a board scan", "Open Workbench to start a board scan.", "/workbench#findBtn")
    elif vacancy:
        step = _job_action(command, vacancy)
    else:
        step = queues["shortlist"] if command in {"prepare", "autofill"} else queues["tracker"]
        return {"message": "Select a vacancy to continue, or open " + step["label"].lower() + ".", "href": step["href"]}
    return {"message": step["detail"], "href": step["href"]}


def _draft(job_id):
    if not job_id:
        return "Select a vacancy before creating a résumé draft."
    with store.session() as conn:
        resume_workspace._schema(conn)
        job = catalog._lookup(conn, job_id)
        if not catalog._submitted(conn, [job]).isdisjoint(job["alias_ids"]):
            return "An application is already recorded for this vacancy. Open Applications to follow up."
        if resume_workspace._history(conn, job):
            return "This vacancy already has a résumé version. Open it to review the draft."
        if catalog._status(job, datetime.now(timezone.utc).timestamp()) in catalog._INACTIVE:
            return "This posting is inactive. Review the posting before preparing a résumé."
        if job["identity_review"]:
            return "Review the posting's identity before preparing a résumé."
        snapshot = resume_workspace._snapshot(job)
        jd = resume_workspace._source_jd(snapshot)
        if not jd or (job.get("description_is_summary") and not snapshot["requirements"]):
            return "The capture has no full job description. Open the résumé workspace to add it."
        master = conn.execute("SELECT master FROM resume_versions ORDER BY id DESC LIMIT 1").fetchone()
        if not master:
            return "Save your master résumé in the résumé workspace before creating an agent draft."
        try:
            payload = resume_workspace.Prepare(job=job["catalog_id"], master=master["master"], jd=jd)
        except ValidationError:
            return "Review the length of the master résumé and job description in the résumé workspace."
    try:
        resume_workspace._prepare(payload)
    except HTTPException as error:
        if error.status_code == 409:
            return "A résumé version was saved for this vacancy. Open the workspace to review it."
        if error.status_code == 422:
            return "Review the master résumé and job description in the résumé workspace."
        raise
    return "Your résumé draft is ready to review."


def _state(job_id, command=None, *, unrecognized=False, confirmed=False):
    draft_message = _draft(job_id) if command == "draft_resume" and confirmed else None
    with tracker.session() as conn:
        leads.prepare(conn)
        outreach.prepare(conn)
        workbench.prepare(conn)
        resume_workspace._schema(conn)
        conn.execute(_CREATE)
        update_run = confirmed and command in {"start", "save", "resume"}
        conn.execute("BEGIN IMMEDIATE" if update_run else "BEGIN")

        job = catalog._lookup(conn, job_id) if job_id else None
        bookmarks = catalog._saved_ids(conn)
        runs = conn.execute("SELECT * FROM workflow_runs ORDER BY updated_at DESC,job_key").fetchall()
        by_alias = _known_jobs(conn, job, bookmarks | {run["job_key"] for run in runs})

        grouped = {}
        for run in runs:
            row = by_alias.get(run["job_key"])
            if row:
                grouped.setdefault(row["catalog_id"], []).append(run)

        if command == "resume" and not job and grouped:
            job = by_alias[next(iter(grouped))]
        if update_run:
            if not job:
                return _response(conn, grouped, None, by_alias, bookmarks, None, message=(
                    "No saved workflow is available yet." if command == "resume" else "Select a vacancy first."
                ))
            key = job["catalog_id"]
            existing = grouped.get(key, [])
            if command != "resume" or existing:
                _add_run(conn, job, existing, command)
                fresh = conn.execute("SELECT * FROM workflow_runs WHERE job_key=?", (key,)).fetchone()
                grouped[key] = [fresh]
                by_alias[key] = job
                bookmarks = catalog._saved_ids(conn)
            else:
                return _response(conn, grouped, job, by_alias, bookmarks, None, message=(
                    "This vacancy has no saved workflow. Start working on it to create one."
                ))
        message = draft_message
        if unrecognized:
            message = "Choose a listed action or enter a single request such as “What should I do next?”"
        if command == "resume" and not job:
            message = "No saved workflow is available yet."
        return _response(conn, grouped, job, by_alias, bookmarks, command, message=message,
                         confirmed=confirmed)


def _known_jobs(conn, selected, keys):
    by_alias = {}
    if selected:
        by_alias.update(dict.fromkeys(selected["alias_ids"], selected))
    for key in sorted(keys):
        if key in by_alias:
            continue
        try:
            vacancy = catalog._lookup(conn, key)
        except HTTPException as error:
            if error.status_code != 404:
                raise
            continue
        by_alias.update(dict.fromkeys(vacancy["alias_ids"], vacancy))
    return by_alias


def _response(conn, grouped, job, by_alias, bookmarks, command, message=None, confirmed=False):
    shortlist_count = len({by_alias[key]["catalog_id"] for key in bookmarks if key in by_alias})
    queues = _queues(conn, shortlist_count)
    latest = sorted(grouped.items(), key=lambda item: item[1][0]["updated_at"], reverse=True)
    recent = [
        {"job_id": key, "title": by_alias[key]["title"], "company": by_alias[key]["company"],
         "updated_at": runs[0]["updated_at"]}
        for key, runs in latest[:8]
    ]
    vacancy = _vacancy(conn, job, grouped, bookmarks) if job else None
    by_command = {item["id"]: item for item in queues}
    next_step = _next(vacancy, recent, by_command)
    if message:
        link = _url("/resume", job=vacancy["job_id"]) if command == "draft_resume" and vacancy else ""
        result = {"message": message, "href": link}
    else:
        result = _result(command, vacancy, next_step, by_command, confirmed)
    return {"queues": queues, "recent": recent, "vacancy": vacancy, "next": next_step, "result": result}


@router.get("/state")
def state(request: Request, job: str | None = Query(default=None, min_length=1, max_length=512)):
    _request_origin(request)
    return _state(job)


@router.post("/command")
async def command(request: Request):
    _request_origin(request, required=True)
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "Submit a JSON workflow command.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 4096:
            raise HTTPException(413, "This workflow command exceeds the input limit.")
        body.extend(chunk)
    try:
        payload = CommandRequest.model_validate_json(body)
    except ValidationError:
        raise HTTPException(422, "Choose a workflow action or enter a short request.") from None
    selected = payload.command
    if payload.text is not None:
        phrase = " ".join(payload.text.casefold().replace("’", "'").split()).rstrip(".!?")
        selected = _COMMANDS.get(phrase)
    return await run_in_threadpool(
        _state, payload.job, selected, unrecognized=selected is None, confirmed=payload.confirmed
    )
