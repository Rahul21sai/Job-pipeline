"""Local manager for source collection and vacancy-specific specialists."""

from datetime import date, datetime, timezone
from typing import Literal
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import application_email, autofill, catalog, collection, config, connections, outreach, resume_workspace, store, tracker, workflow_agent
from .intake_web import _payload

router = APIRouter(prefix="/api/agent/team")
Agent = Literal["manager", "boards", "social", "resume", "apply", "email", "linkedin"]
SPECIALISTS = {
    "boards": ("Job boards", "Collect postings from enabled employer boards.", "Check due boards"),
    "social": ("Social research", "Collect authorized links and triage the research inbox.", "Check research"),
    "resume": ("ATS résumé", "Prepare and review résumé evidence for this vacancy.", "Prepare résumé"),
    "apply": ("Application assistant", "Check the employer destination and prepare the application handoff.", "Check application"),
    "email": ("Cold email", "Review prior outreach and prepare a role-specific email.", "Prepare email brief"),
    "linkedin": ("LinkedIn connections", "Research a connection and prepare a role-specific note.", "Prepare connection brief"),
}
_CREATE = """CREATE TABLE IF NOT EXISTS agent_team_runs (
    id TEXT PRIMARY KEY, requested_by TEXT NOT NULL, agent TEXT NOT NULL, job TEXT,
    status TEXT NOT NULL, summary TEXT NOT NULL, href TEXT NOT NULL, created_at TEXT NOT NULL
)"""


class Run(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    agent: Agent
    job: str | None = Field(default=None, min_length=1, max_length=512)
    request_id: UUID


def _href(path, **values):
    return path + "?" + urlencode(values)


def _card(agent, status, detail, href):
    name, description, action = SPECIALISTS[agent]
    return dict(id=agent, name=name, description=description, status=status, detail=detail, action=action, href=href)


def _source_card(agent, schedules, research):
    if config.hosted():
        if agent == "boards":
            from .hosted_collection import BOARDS

            names = ", ".join(board.company for board in BOARDS)
            return {**_card(agent, "ready", f"Check {names} now. The deployment also schedules one daily check.", "/collection"),
                    "description": "Check the official employer boards enabled for this hosted workspace.",
                    "action": "Check employer boards"}
        if research:
            return {**_card(agent, "ready", f"{research} research {'lead awaits' if research == 1 else 'leads await'} verification. Account intake is manual in this workspace.", "/leads#signals"),
                    "description": "Review imported links and captured research.", "action": "Review research"}
        return {**_card(agent, "needs_input", "Import links or run a manual account preview in Sources. This deployment does not poll social accounts in the background.", "/connections"),
                "description": "Import and review research links.", "action": "Open Sources"}
    relevant = [s for s in schedules if (s["source"] == "boards") == (agent == "boards") and s["enabled"]]
    now = datetime.now(timezone.utc)
    due = sum(1 for s in relevant if not s["running"] and s["next_run_at"]
              and datetime.fromisoformat(s["next_run_at"]) <= now)
    if due:
        return _card(agent, "ready", f"{due} enabled {'source is' if due == 1 else 'sources are'} due for collection.", "/collection")
    if agent == "social" and research:
        return _card(agent, "ready", f"{research} research {'lead awaits' if research == 1 else 'leads await'} verification.", "/leads#signals")
    if relevant:
        return _card(agent, "waiting", "The next enabled check is scheduled or already running.", "/collection")
    return _card(agent, "needs_input", "Enable a source in Collection to start polling.", "/collection")


def _job_cards(vacancy):
    if not vacancy:
        return [_card(key, "needs_input", "Choose a vacancy in Jobs and open Work on this job.", "/jobs")
                for key in ("resume", "apply", "email", "linkedin")]
    job = vacancy["job_id"]
    resume = _href("/resume", job=job)
    form = _href("/autofill", job=job)
    active = vacancy["status"] not in catalog._INACTIVE
    review = _href("/jobs", job=job)
    status = "ready" if active else "needs_input"
    detail = "Check the captured description and the latest résumé version."
    cards = [_card("resume", status, detail if active else "Recheck this inactive vacancy before preparing a résumé.",
                   resume if active else review),
             _card("apply", status, "Check the employer application route and approved résumé." if active else
                   "Recheck this inactive vacancy before preparing an application.", form if active else review)]
    version = vacancy["latest_resume_version"]
    if version and active:
        approved = version == vacancy["approved_resume_version"]
        detail = (f"Résumé version {version} is approved. Review its files and coverage." if approved
                  else f"Résumé version {version} awaits your review and approval.")
        cards[0].update(detail=detail, action="Review résumé version", href=resume + "#review")
    if vacancy["applied"]:
        target = _href("/tracker", id=vacancy["tracker_id"]) + "#record"
        due = vacancy["follow_up_at"]
        stage = vacancy["tracker_stage"]
        if stage in tracker.CLOSED:
            detail = f"This application is recorded as {stage}. Review its history."
        elif due and due <= date.today().isoformat():
            detail = f"Your follow-up is due ({due}). Review the existing application and record the outcome."
        elif due:
            detail = f"Your follow-up is scheduled for {due}. Review the application record."
        else:
            detail = "The submission is recorded. Review the application or schedule a follow-up."
        cards[1] = {**_card("apply", "ready", detail, target), "action": "Review application"}
    for key in ("email", "linkedin"):
        href = _href("/outreach", channel=key, job=job)
        detail = ("Check previous contact and review a role-specific email." if key == "email" else
                  "Check prior connection activity and review a role-specific LinkedIn note.")
        cards.append(_card(key, status, detail if active else "Verify the opening is still active before outreach.",
                           href if active else review))
    return cards


def _plan(job):
    state = workflow_agent._state(job)
    research = next(q["count"] for q in state["queues"] if q["id"] == "research")
    schedules = [] if config.hosted() else collection.status()["schedules"]
    cards = [_source_card(agent, schedules, research) for agent in ("boards", "social")]
    vacancy = state["vacancy"]
    cards.extend(_job_cards(vacancy))
    if vacancy:
        approved = vacancy["latest_resume_version"] and vacancy["latest_resume_version"] == vacancy["approved_resume_version"]
        recommendation = "apply" if vacancy["applied"] or approved else "resume"
    else:
        recommendation = next((item["id"] for item in cards if item["status"] == "ready"), "boards")
    return cards, recommendation, vacancy


def _collect(agent, card):
    if config.hosted() and agent == "boards":
        from . import hosted_collection

        result = hosted_collection.run_scan()
        state = result["scan_state"]
        if state == "busy":
            return "review", "An employer scan is already running. Review its receipt in Collection.", "/collection"
        details = ", ".join(f"{source['source']}: {source['state']}" for source in result["sources"])
        if state == "ok":
            return "completed", f"Employer boards checked: {details}. Review the saved openings in Jobs.", "/jobs"
        if state == "partial":
            return "review", f"Some employer boards could not be checked: {details}. Review source coverage before retrying.", "/collection"
        return "failed", "The employer scan did not finish. Review its receipt before retrying.", "/collection"
    sources = ("boards",) if agent == "boards" else tuple(collection.PROVENANCE)
    result = {} if config.hosted() else collection.run_due(sources=sources)
    if result:
        details = ", ".join(f"{source}: {state}" for source, state in sorted(result.items()))
        status = "completed" if all(state == "ok" for state in result.values()) else "review"
        if all(state == "failed" for state in result.values()):
            status = "failed"
        return status, "Collection results — " + details + ".", "/collection"
    if agent == "social":
        with store.session() as conn:
            groups = conn.execute("""SELECT kind,COUNT(*) FROM research_signals
                WHERE reviewed=0 GROUP BY kind ORDER BY kind""").fetchall()
        if groups:
            counts = ", ".join(f"{row[0]}: {row[1]}" for row in groups)
            return "review", "Unverified leads by source type — " + counts + ".", "/leads#signals"
    if config.hosted():
        return "blocked", "No research links are waiting. Import links or run a manual preview in Sources.", "/connections"
    return "blocked", "No enabled source was due or available. Check the schedule and latest run.", card["href"]


def _dispatch(agent, job, card, vacancy):
    if card["status"] != "ready":
        return "blocked", card["detail"], card["href"]
    if agent in {"boards", "social"}:
        return _collect(agent, card)
    if agent == "apply" and vacancy["applied"]:
        return "review", card["detail"], card["href"]
    if agent == "resume" and vacancy["latest_resume_version"]:
        return "review", card["detail"], card["href"]
    with store.session() as conn:
        row = catalog._lookup(conn, job)
        if row["identity_review"] or catalog._status(row, datetime.now(timezone.utc).timestamp()) in catalog._INACTIVE:
            return "blocked", "Verify the identity and current status of the posting first.", _href("/jobs", job=job)
        if agent == "apply":
            target, reason, _ = autofill.job_destination(row)
            if not target:
                return "review", reason, card["href"]
            if not vacancy["latest_resume_version"] or vacancy["latest_resume_version"] != vacancy["approved_resume_version"]:
                return "review", "Review and approve the latest résumé for this role.", _href("/resume", job=job)
            if application_email.instructions(conn, row):
                return ("review", "The employer explicitly accepts applications by email. "
                        "Review the advertised recipient and the approved résumé before sending.",
                        card["href"] + "#email-application")
            fields = sum(bool(value) for value in autofill.get_profile(conn).values())
            return "review", (f"The employer form matches this vacancy. Review {fields} saved profile field(s) in Autofill."
                              if fields else "The employer form matches. Add the contact fields you want to share."), card["href"]
        if agent in {"email", "linkedin"}:
            channel = "LinkedIn connection" if agent == "linkedin" else "email"
            records = outreach.for_vacancy(conn, row)
            previous = next((r for r in records if (r["channel"] == "LinkedIn connection") == (agent == "linkedin")), None)
            prior = f"Previous {channel} entry: {previous['state']}. " if previous else ""
            return "review", f"{prior}Review the recipient and your evidence for {row['title']} at {row['company']}.", card["href"]
    message = workflow_agent._draft(job)
    with store.session() as conn:
        row = catalog._lookup(conn, job)
        has_draft = bool(resume_workspace._history(conn, row))
    return "review" if has_draft else "blocked", message, card["href"]


def _history(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM agent_team_runs ORDER BY rowid DESC LIMIT 20")]


def _prior(conn, payload):
    row = conn.execute("SELECT * FROM agent_team_runs WHERE id=?", (str(payload.request_id),)).fetchone()
    if row and (row["requested_by"], row["job"]) != (payload.agent, payload.job):
        raise HTTPException(409, "This request ID was used for a different agent task.")
    return dict(row) if row else None


def run(payload):
    with store.session() as conn:
        conn.execute(_CREATE)
        prior = _prior(conn, payload)
        if prior and prior["status"] != "running":
            return prior
    # One manager owns the shared dispatch at a time. Collection holds its own per-source
    # locks as well. The sidecar lock releases on process exit without locking the ledger.
    try:
        with connections._run_lock(config.DB_PATH, "agent-team"):
            return _run_locked(payload)
    except connections.IntegrationError:
        with store.session() as conn:
            prior = _prior(conn, payload)
        if prior:
            return prior
        raise HTTPException(409, "The manager is working on another task. Retry this request when it finishes.") from None


def _run_locked(payload):
    with store.session() as conn:
        # The lock proves there is no live dispatcher behind any leftover running receipt.
        conn.execute("""UPDATE agent_team_runs SET status='review',
            summary='The previous run was interrupted. Check the specialist workspace before starting again.'
            WHERE status='running'""")
        prior = _prior(conn, payload)
        if prior:
            return prior
    cards, recommended, vacancy = _plan(payload.job)
    agent = recommended if payload.agent == "manager" else payload.agent
    card = next(c for c in cards if c["id"] == agent)
    key = str(payload.request_id)
    with store.session() as conn:
        conn.execute("INSERT INTO agent_team_runs VALUES (?,?,?,?,?,?,?,?)",
                     (key, payload.agent, agent, payload.job, "running", "Specialist is working.", card["href"], store.now()))
    try:
        outcome = _dispatch(agent, payload.job, card, vacancy)
    except Exception:
        # A provider exception may embed an account identifier or credential.
        outcome = "failed", "The specialist could not finish. Review its workspace before retrying.", card["href"]
    with store.session() as conn:
        conn.execute("UPDATE agent_team_runs SET status=?,summary=?,href=? WHERE id=?", (*outcome, key))
        return _prior(conn, payload)


@router.get("")
def team(request: Request, job: str | None = Query(default=None, min_length=1, max_length=512)):
    workflow_agent._request_origin(request)
    agents, recommended, _ = _plan(job)
    with store.session() as conn:
        conn.execute(_CREATE)
        return {"agents": agents, "recommended": recommended, "history": _history(conn)}


@router.post("/run")
async def run_team(request: Request):
    workflow_agent._request_origin(request, required=True)
    payload = await _payload(request, Run, 2048)
    return await run_in_threadpool(run, payload)
