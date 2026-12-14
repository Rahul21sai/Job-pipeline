"""Inspect local monitor snapshots and edit the next start's source selection."""

from datetime import datetime, timedelta, timezone
from html import escape
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import config
from .hosted_access import is_hosted, require_owner
from .intake_web import _payload
from .market import public_link
from .workspace_ui import workspace

router = APIRouter()
_UI = Path(__file__).with_name("ui")
_IST = timezone(timedelta(hours=5, minutes=30))
_WORKER = {
    "running": ("ready", "Running", ""),
    "stale": ("needs_setup", "Heartbeat overdue", "Check the monitor terminal. Board checks may have stopped."),
    "stopped": ("", "Stopped", "Restart the monitor to resume board checks."),
    "not_started": ("", "Not started", "Use the startup commands below to begin monitoring."),
}
_ALERTS = {
    "ready": "Pending", "undated": "Pending · Undated", "sent": "Sent to Telegram",
    "uncertain": "Check Telegram", "duplicate": "Duplicate", "held": "Held",
    "screened": "No alert · Check eligibility",
}


def _time(stamp, missing="—"):
    if stamp is None:
        return missing
    local = datetime.fromtimestamp(stamp, _IST)
    return f'<time datetime="{local.isoformat()}">{local:%d %b, %H:%M:%S}</time>'


def _freshness(row, now):
    last = row["last_ok"]
    if last is None:
        return "No success yet"
    if last > now:
        return "Check clock"
    return "Within window" if now - last <= 2 * row["interval_seconds"] else "Late"


def _feed_health(sources, now):
    if not sources:
        return ""
    states = [_freshness(row, now) for row in sources]
    current = states.count("Within window")
    parts = [f"{current} of {len(states)} within window"]
    for state in ("Late", "No success yet", "Check clock"):
        if count := states.count(state):
            parts.append(f"{count} {state.lower()}")
    failed = sum(row["failures"] > 0 for row in sources)
    if failed:
        parts.append(f'{failed} latest check{"s" if failed > 1 else ""} failed')
    return f"""<div class="feed-health">
      <strong>Feed freshness</strong><span>{" · ".join(parts)}</span>
      <small>A board is within window if its last successful check was within two polling intervals.
      A failed check can still fall inside that window.</small>
    </div>"""


def _elapsed(start, end):
    if start is None or end is None or end < start:
        return ""
    minutes, seconds = divmod(end - start, 60)
    hours, minutes = divmod(minutes, 60)
    return " ".join(f"{value}{unit}" for value, unit in ((hours, "h"), (minutes, "m"), (seconds, "s"))
                    if value) or "0s"


def _board(row, now, state):
    interval = row["interval_seconds"]
    health = _freshness(row, now)
    tone = "" if health == "Within window" else "warning"
    cadence = f"{interval // 60} min" if interval % 60 == 0 else f"{interval} sec"
    due = row["next_poll"]
    if state != "running":
        poll = "Unconfirmed" if state == "stale" else "Paused"
    elif due is not None and due <= now:
        poll = _time(due)
        poll = f'<span class="warning">Overdue</span> · {poll}' if now > due else "Due now"
    else:
        poll = _time(due, "Waiting")

    notes = []
    if row["failures"] or row["last_error"]:
        count = row["failures"]
        error = escape(row["last_error"] or "Check failed")
        notes.append(f'{count} failed check{"s" if count != 1 else ""} · {error}' if count else error)
    if row["uncertain"]:
        notes.append(f'{row["uncertain"]} unconfirmed · Check your Telegram chat before retrying.')
    warnings = "".join(f'<p class="warning">{note}</p>' for note in notes)
    return f"""<li>
        <div><h3>{escape(row["company"])}</h3><small>{escape(row["board"])} · <span class="cadence">Every {cadence}</span></small></div>
        <div><small>Last successful check</small>{_time(row["last_ok"], "Never")}<small class="{tone}">{health}</small></div>
        <div><small>Next poll</small>{poll}</div>
        <div><small>{row["live"]} live listings</small>{row["pending"]} pending · {row["sent"]} sent</div>
        {warnings}</li>"""


def _actions(row):
    if row.get("missing_once"):
        return "Absent on last check · Awaiting confirmation"
    if row.get("live") != 1:
        return "No longer listed" if row.get("live") == 0 else "Availability unknown"
    actions = []
    if row.get("catalog_id"):
        job = quote(row["catalog_id"], safe="")
        page, label = ("resume", "Review draft") if row.get("draft_ready") else ("jobs", "Review match")
        actions.append(f'<a class="action review" href="/{page}?job={job}">{label}</a>')
    link = public_link(row["url"])
    if link.startswith("https://"):
        actions.append(f'<a class="action" href="{escape(link)}" target="_blank" rel="noopener noreferrer">Employer posting</a>')
    return "".join(actions) or "Posting link unavailable"


def _job(row):
    title = escape(row["title"])
    company = " · ".join(escape(text) for text in (row["company"], row["location"]) if text)
    alert = _ALERTS.get(row["state"], "Unknown")
    lag = _elapsed(row["published"], row["first_seen"])
    detected = f'<small>{lag} after publication</small>' if lag else ""
    if row["state"] == "sent" and row.get("accepted_at") is not None:
        alert += f'<small>Confirmed {_time(row["accepted_at"])}</small>'
        if delay := _elapsed(row["first_seen"], row["accepted_at"]):
            alert += f"<small>{delay} to confirmation</small>"
    tone = "warning" if row["state"] == "uncertain" else ""
    return f"""<li>
        <div><h3>{title}</h3><small>{company}</small></div>
        <div><small>First detected</small>{_time(row["first_seen"])}{detected}</div>
        <div><small>Published</small>{_time(row["published"], "Unknown")}</div>
        <div class="{tone}"><small>Alert</small>{alert}</div>
        <div class="job-actions" role="group" aria-label="{title} · {company}">{_actions(row)}</div></li>"""


def _event(row):
    detail = []
    for key, (old, new) in row["detail"].items():
        if key in ("description", "url"):
            detail.append("Description changed" if key == "description" else "Link changed")
            continue
        if key == "deadline":
            before, after = _time(old), _time(new)
        else:
            before, after = escape(old or "Unknown"), escape(new or "Unknown")
        detail.append(f"{escape(key.capitalize())} · {before} → {after}")
    label = {"sent": "Sent to Telegram", "local": "Recorded locally", "superseded": "Superseded",
             "pending": "Queued", "uncertain": "Check Telegram", "dismissed": "Dismissed", "expired": "Expired"}
    if row["kind"] == "no longer listed":
        detail.append("Missing in two complete checks")
    return f"""<li>
        <div><h3>{escape(row["title"])}</h3><small>{escape(row["company"])}</small></div>
        <div><small>Detected</small>{_time(row["detected"])}</div>
        <div><small>Change</small>{escape(row["kind"].capitalize())}</div>
        <div><small>Alert #{row["id"]}</small>{label.get(row["status"], "Unknown")}</div>
        <div class="diff">{" · ".join(detail)}</div></li>"""


def _signal(signal):
    """Separate the outside warning from the local heartbeat and the board checks."""
    if not signal or not signal["enabled"]:
        return "Off"
    last = f'Last accepted {_time(signal["accepted"], "never")}'
    problem = {"failed": "Last attempt failed", "withheld": "Held back · Boards are late"}.get(signal["result"])
    return f"{problem}<small>{last}</small>" if problem else last


def _snapshot(report):
    state = report["state"]
    tone, label, message = _WORKER[state]
    delivery = "Telegram" if report["delivery"] == "telegram" else "Preview only"
    drafts = "On" if report["prepare"] else "Off"
    if report["prepare"] and report.get("master_available") is False:
        drafts = "Jobs only · Add a master"
    if state == "not_started":
        # The empty database has defaults, not a record of the user's settings.
        delivery = drafts = "Awaiting first run"
    boards = "".join(_board(row, report["checked_at"], state) for row in report["sources"])
    jobs = "".join(_job(row) for row in report["recent"])
    updates = "".join(_event(row) for row in report.get("changes", []))
    mode = "Bengaluru tech" if report.get("scope") == "bengaluru_tech" else "Saved profile"
    options = []
    if report.get("collection"):
        options.append("Social and mail schedules")
    if report.get("applications"):
        options.append("Authorized applications")
    if report.get("change_alerts") and report["delivery"] == "telegram":
        options.append("Change alerts")
    configuration = " · ".join([mode, *options]) if "scope" in report else ""
    return f"""
    <div class="line">
      <div class="state {tone}">{label}</div>
      <small>Snapshot at {_time(report["checked_at"])} IST</small>
    </div>
    {f'<p class="warning">{message}</p>' if message else ''}
    <dl>
      <div><dt>Last heartbeat</dt><dd>{_time(report["heartbeat"], "None yet")}</dd></div>
      <div><dt>Delivery mode</dt><dd>{delivery}</dd></div>
      <div><dt>Résumé preparation</dt><dd>{drafts}</dd></div>
      <div><dt>Outside warning</dt><dd>{_signal(report.get("signal"))}</dd></div>
    </dl>
    {f'<p>Last worker settings · {configuration}</p>' if configuration else ''}
    <section>
      <div class="line"><h2>Employer boards <span>{len(report["sources"])}</span></h2>
        <div class="jump"><a href="#matches">Matches</a><a href="#changes">Changes</a></div></div>
      <p>All times are in India Standard Time. Refreshing reads local status only.</p>
      {_feed_health(report["sources"], report["checked_at"])}
      <ul>{boards or "<li>No board checks recorded yet.</li>"}</ul>
    </section>
    <section>
      <h2 id="matches" tabindex="-1">Recent matches</h2>
      <p>Detection uses the first poll that found the role. Publication can be unknown.
      Confirmation records Telegram acceptance or a manual resolution. It does not indicate when you read the alert.</p>
      <ul>{jobs or "<li>No new matches yet. The first check sets a silent baseline.</li>"}</ul>
    </section>
    <section>
      <h2 id="changes" tabindex="-1">Posting changes</h2>
      <p>Two complete checks must miss a posting before removal is recorded. Confirm closure with the employer.</p>
      <ul>{updates or "<li>No changes recorded for matching roles.</li>"}</ul>
    </section>"""


@router.get("/monitor", response_class=HTMLResponse, include_in_schema=False)
def monitor_screen(request: Request):
    if is_hosted():
        raise HTTPException(404, "The priority monitor is local only.")
    require_owner(request)
    try:
        from .monitor import status_report

        report = status_report()
    except Exception:
        # Avoid exposing local paths, request URLs or credentials in driver errors.
        raise HTTPException(503, "Monitor status is unavailable. Check the local process.") from None
    page = workspace((_UI / "monitor.html").read_text(encoding="utf-8"), "monitor")
    if report["state"] == "not_started":
        page = page.replace("<details>", "<details open>", 1)
    for marker, asset in (("/* SHARED */", "connections.css"), ("/* STYLE */", "monitor.css"),
                          ("/* LOGIC */", "monitor.js")):
        page = page.replace(marker, (_UI / asset).read_text(encoding="utf-8"))
    return page.replace("<!-- SNAPSHOT -->", _snapshot(report))


class Selection(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    revision: str = Field(pattern="^[a-f0-9]{64}$")
    boards: dict[str, int] = Field(max_length=120)
    scope: Literal["profile", "bengaluru_tech"]
    delivery: Literal["auto", "preview", "telegram"]
    prepare: bool
    change_alerts: bool


_edit = Lock()


def _settings(selection=None):
    from . import monitor, watch

    directory = config.ROOT / "private"
    path = directory / "monitor.json"
    try:
        with _edit:
            raw = path.read_bytes() if path.exists() else b""
            revision = hashlib.sha256(raw).hexdigest()
            options = json.loads(raw.decode("utf-8-sig")) if path.exists() else {}
            current = monitor.settings_from_options(directory, options, preview=True)
            if selection is None:
                return dict(
                    revision=revision, scope=current.scope, prepare=current.prepare,
                    delivery=options.get("delivery", "auto"), change_alerts=current.change_alerts,
                    boards={s.board: s.seconds // 60 for s in current.sources if not s.page},
                    pages=sum(1 for s in current.sources if s.page), registry=watch.boards(),
                )
            if revision != selection.revision:
                raise HTTPException(409, "Settings changed. Reopen coverage to load the latest selection.")
            options = selection.model_dump(exclude={"revision"})
            try:
                monitor.settings_from_options(directory, options, preview=True)
            except ValueError:
                raise HTTPException(422, "Select 1–120 boards and approved pages. Use intervals of 1–1440 minutes.") from None
            data = (json.dumps(options, indent=2) + "\n").encode()
            directory.mkdir(mode=0o700, exist_ok=True)
            with NamedTemporaryFile(dir=directory, prefix=".monitor-", delete=False) as f:
                temporary = Path(f.name)
            try:
                temporary.write_bytes(data)
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
            return {"revision": hashlib.sha256(data).hexdigest()}
    except (OSError, ValueError, ImportError):
        raise HTTPException(503, "Check private/monitor.json, approved career pages and file permissions.") from None


def _local(request):
    if is_hosted():
        raise HTTPException(404, "The priority monitor is local only.")
    require_owner(request)


@router.get("/api/monitor/settings", include_in_schema=False)
def read_settings(request: Request):
    _local(request)
    return _settings()


@router.post("/api/monitor/settings", include_in_schema=False)
async def update_settings(request: Request):
    _local(request)
    selection = await _payload(request, Selection, 32768)
    return await run_in_threadpool(_settings, selection)
