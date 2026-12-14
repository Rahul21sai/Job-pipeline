"""Local dashboard for recording actions after the owner takes them."""

from __future__ import annotations

from datetime import date, datetime, timezone
from html import escape
from pathlib import Path
from urllib.parse import urlencode, quote
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, Response
from . import catalog, interview_practice, tracker_answers, workspace_ui
from .hosted_access import require_owner
from . import store, tracker as t

router = APIRouter()
MEDIA = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
OPTIONS = {
    "careers_page": "Company careers page",
    "email_application": "Employer application mailbox",
    "hiring_manager_email": "Hiring manager email",
    "recruiter_inbound": "Recruiter contacted me",
    "cold_apply": "Cold application",
    "referral": "Referral",
    "job_board": "Job board",
    "internal": "Internal",
    "contest": "Contest",
    "other": "Other",
    "linkedin": "LinkedIn",
    "hr_email": "Email to a recruiter",
    "linkedin_connection": "LinkedIn connection request",
    "referral_request": "Referral request",
}
_UI = Path(__file__).with_name("ui")
STYLE = (_UI / "tracker.css").read_text(encoding="utf-8")
SCRIPT = (_UI / "tracker.js").read_text(encoding="utf-8")

STAGES = {s: {"screen": "Screening"}.get(s, s.title()) for s in store.OUTCOMES}
OPTIONS.update(STAGES)


def esc(value):
    return escape(str(value if value is not None else ""), quote=True)


def options(values):
    return "".join(
        f'<option value="{esc(v)}">{esc(OPTIONS.get(v, v.title()))}</option>' for v in values
    )


def input_(label, key, typ="text", extra=""):
    return f'<label>{label}<input type="{typ}" name="{key}" {extra}></label>'


def form(path, fields, button):
    cls = 'secondary' if path.endswith('/action') else ''
    return (
        f'<form class="line" data-path="{path}" method="post" autocomplete="off">{fields}'
        f'<button type="submit" class="{cls}">{button}</button></form>'
    )


def validated_link(value):
    if value:
        try:
            return t.url(value)
        except ValueError:
            pass
    return None


def answer_fields():
    return """
    <details class="answer-entry"><summary>Save submitted answers (optional)</summary>
    <p class="meta">Copy the exact fields you shared, such as notice period and availability.
    Leave out credentials, ID numbers, bank details and personal demographics.
    These answers are encrypted in your workspace and excluded from exports.</p>
    <div data-pairs></div>
    <div class="line">
      <button type="button" class="secondary" data-add-pair>Add a field</button>
      <button type="button" class="secondary" data-profile>Choose from profile</button>
    </div>
    <div data-profile-fields hidden></div>
    <label class="confirm"><input type="checkbox" name="consent" value="yes">
    I reviewed these answers and want to save them with this application.</label></details>"""


def answer_panel(conn, app, endpoint):
    saved = conn.execute("SELECT saved FROM tracker_answers WHERE app=?", (app,)).fetchone()
    if not saved:
        return form(endpoint + "/answers", answer_fields(), "Save answers").replace(
            'class="line"', 'class="line answers-only"', 1)
    return f"""
    <section class="answers-read">
      <h3>Submitted answers</h3>
      <p class="meta">Saved {pretty_timestamp(saved['saved'])} · Excluded from exports</p>
      <dl id="answer-values" hidden></dl>
      <div class="line">
        <button class="secondary" type="button" data-reveal="{endpoint}/answers/show"
            aria-controls="answer-values" aria-expanded="false">Show answers</button>
        <form method="post" data-path="{endpoint}/answers/remove" data-delete>
          <button class="quiet danger" type="submit">Remove copy</button>
        </form>
      </div>
    </section>"""


def detail(conn, r):
    app = r["id"]
    endpoint = f"/api/tracker/{app}"
    stage = r["outcome"]
    link = validated_link(r["job_url"])
    desc = f"<h2>{esc(r['role'])} · {esc(r['company'])}</h2>"
    desc += f'<p class="meta">Record {app} · {esc(STAGES.get(stage, stage))}'
    if link:
        desc += (
            f' · <a href="{esc(link)}" target="_blank" rel="noopener noreferrer">Open posting {icon("external")}</a>'
        )
    if r["source"]:
        desc += f' · {esc(r["source"])}'
    desc += "</p>"
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='application_email_receipts'").fetchone():
        delivery = conn.execute("""SELECT state, message_id, job_key FROM application_email_receipts e
            JOIN resume_versions v ON e.version=v.id WHERE app=?""", (app,)).fetchone()
        if delivery:
            href = "/autofill?" + urlencode({"job": delivery["job_key"]}) + "#email-application"
            desc += f'<p class="meta">Application email · {esc(delivery["state"])} · <a href="{esc(href)}">View delivery receipt</a></p>'
    if r["applied_at"] or stage != "prepared":
        desc += (
            f'<p class="facts">Submitted <b>{pretty_timestamp(r["applied_at"])}</b>'
            f" via {esc(OPTIONS.get(r['channel'], r['channel']) or 'unknown')}. "
            f"Confirmation reference <b>{esc(r['receipt'] or 'not recorded')}</b>.</p>"
        )
        if r["applied_at"]:
            invite = {"screen": "Prepare for screening", "interview": "Prepare for interview"}.get(
                stage, "Interview practice")
            desc += (
                f'<a class="practice-link" href="/tracker/{app}/practice">'
                f'{icon("practice")}<span>{invite}<small>6 questions · {esc(r["role"])}</small></span>'
                f'{icon("right")}</a>'
            )
        if r["resume_sha256"]:
            desc += (
                f'<p class="facts"><a href="{endpoint}/resume">Download the submitted PDF</a>'
                f" · {esc(r['filename'])}<br><small>SHA-256 <code>{esc(r['resume_sha256'])}</code></small></p>"
            )
        else:
            desc += f'<p class="meta">No PDF snapshot saved. Version on record: {esc(r["resume_version"] or "unknown")}.</p>'
        if r["applied_at"]:
            desc += answer_panel(conn, app, endpoint)
        desc += form(
            endpoint + "/action",
            '<input type="hidden" name="kind" value="stage">'
            f'<input type="hidden" name="expected" value="{esc(stage)}">'
            f'<label>New stage<select required name="value"><option value="">Choose a stage</option>{options([s for s in store.OUTCOMES if s not in ("prepared", stage)])}</select></label>',
            "Update stage",
        )
        if not r["first_response_at"]:
            desc += form(
                endpoint + "/action",
                '<input type="hidden" name="kind" value="reply">'
                + input_("When did a person first reply?", "value", "datetime-local", "required"),
                "Record reply",
            )
        else:
            desc += f'<p class="meta">First reply {pretty_timestamp(r["first_response_at"])}</p>'
    else:
        prepared = conn.execute("SELECT pdf_path FROM applications WHERE id=?", (app,)).fetchone()[0]
        prepared_option = '<option value="prepared">Current prepared PDF</option>' if prepared else ''
        desc += "<p>Record a completed application here. This form saves details only.</p>"
        desc += form(
            endpoint + "/sent",
            input_("Submitted at", "at", "datetime-local", "required")
            + f'<label>Channel<select name="channel">{options(t.CHANNELS)}</select></label>'
            + input_("Confirmation reference (optional)", "receipt", "text", 'maxlength="200"')
            + input_("Application portal link", "posting", "url", f'value="{esc(link or "")}"')
            + f'<label>Résumé used<select name="source">{prepared_option}'
            '<option value="upload">Choose the exact PDF</option><option value="none">No copy available</option></select></label>'
            + input_("Submitted PDF (up to 10 MiB)", "pdf", "file", 'accept="application/pdf"')
            + answer_fields(),
            "Record my submission",
        )
    if stage not in t.CLOSED:
        desc += "<details><summary>Log a message you already sent</summary>"
        desc += (
            form(
                endpoint + "/action",
                '<input type="hidden" name="kind" value="outreach">'
                + f'<label>Message type<select name="value">{options(t.OUTREACH)}</select></label>'
                + input_("Sent at", "at", "datetime-local", "required"),
                "Record outreach",
            )
            + "</details>"
        )
    if r["applied_at"] or stage != "prepared" or t.has_outreach(conn, app):
        if stage not in t.CLOSED:
            desc += form(
                endpoint + "/action",
                '<input type="hidden" name="kind" value="schedule">'
                + input_(
                    "Next follow-up", "value", "date", f'required value="{esc(r["follow_up"])}"'
                ),
                "Save follow-up date",
            )
            if r["follow_up"]:
                desc += form(
                    endpoint + "/action",
                    '<input type="hidden" name="kind" value="done">'
                    + f'<label>Followed up via<select name="value">{options(t.CONTACT_CHANNELS)}</select></label>',
                    "Log completed follow-up",
                )
                desc += form(
                    endpoint + "/action",
                    '<input type="hidden" name="kind" value="cancel">',
                    "Cancel follow-up",
                )
    events = t.history(conn, app)
    if events:
        desc += (
            "<details><summary>Activity history</summary><div class='scroll'><table><thead><tr><th>Recorded (UTC)</th>"
            "<th>Action</th><th>Details</th></tr></thead><tbody>"
        )
        for e in events:
            desc += f"<tr><td>{esc(e['recorded'])}</td><td>{esc(e['event'])}</td><td>{esc(e['detail'])}</td></tr>"
        desc += "</tbody></table></div></details>"
    else:
        desc += "<small>Earlier records may have no activity history.</small>"
    return desc


ICONS = {
    "practice": "M8 9h8m-8 4h5M4 4h16v13H9l-5 4z",
    "left": "M15 6 9 12l6 6",
    "right": "M9 6l6 6-6 6",
    "external": "M6 18 18 6M7 6h11v11",
    "table": "M3 4h18v16H3zM3 9h18M3 14h18M10 9v11",
    "board": "M3 4h4v15H3zM10 4h4v9h-4zM17 4h4v12h-4z",
    "columns": "M3 4h18v16H3zM9 4v16M15 4v16",
    "export": "M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
    "add": "M12 4v16M4 12h16",
    "close": "M6 6l12 12M18 6 6 18",
    "move": "M4 8h16l-4-4M20 16H4l4 4",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0zM15 15l6 6",
    "pdf": "M5 3h9l5 5v13H5zM14 3v6h5M9 13h6M9 17h4",
}
COLUMNS = {
    "company": "Company", "role": "Role", "outcome": "Stage", "applied_at": "Applied",
    "channel": "Channel", "follow_up": "Follow-up", "filename": "Résumé", "job_url": "Portal",
}
VIEWS = {"all": "All", "draft": "Prepared", "sent": "Submitted", "replies": "Replies", "due": "Follow-ups due"}


def icon(key):
    return f'<svg aria-hidden="true" viewBox="0 0 24 24"><path d="{ICONS[key]}"/></svg>'


def pretty_timestamp(value):
    if not value:
        return "date unavailable"
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if not moment.tzinfo:
            return esc(value)
        moment = moment.astimezone(timezone.utc)
    except ValueError:
        return esc(value)
    return f'<time datetime="{esc(value)}">{moment.day} {moment:%b %Y, %H:%M} UTC</time>'


def pretty_day(value):
    if not value:
        return "—"
    try:
        day = date.fromisoformat(value[:10])
    except ValueError:
        return esc(value)
    return f'<time datetime="{esc(value)}" title="{esc(value)}">{day.day} {day:%b %Y}</time>'


def company_name(name):
    return f'<span class="initial" aria-hidden="true">{esc((name or "?")[:1].upper())}</span>{esc(name)}'


def stage_label(stage):
    return f'<span class="stage" data-stage="{esc(stage)}">{esc(STAGES.get(stage, stage))}</span>'


def render_table(rows, href, sort, desc, due):
    headers, entries = [], []
    for key, label in COLUMNS.items():
        active = key == sort
        direction = ' aria-sort="descending"' if active and desc else (' aria-sort="ascending"' if active else "")
        arrow = (" ↓" if desc else " ↑") if active else ""
        link = href(sort=key, desc=int(active and not desc), p=1)
        headers.append(f'<th scope="col" data-col="{key}"{direction}><a href="{link}">{label}{arrow}</a></th>')
    for r in rows:
        ident = r["id"]
        link = href(id=ident) + "#record"
        portal = validated_link(r["job_url"])
        cells = {
            "company": f'<a href="{link}" class="company">{company_name(r["company"])}</a>',
            "role": f'<a href="{link}">{esc(r["role"])}</a>',
            "outcome": stage_label(r["outcome"]),
            "applied_at": pretty_day(r["applied_at"]),
            "channel": esc(OPTIONS.get(r["channel"], r["channel"]) or "—"),
            "follow_up": pretty_day(r["follow_up"]),
            "filename": (f'<a class="external" href="/api/tracker/{ident}/resume" title="{esc(r["filename"])}">'
                         f'{icon("pdf")} PDF</a>' if r["resume_sha256"] else "—"),
            "job_url": (f'<a class="external" target="_blank" rel="noopener noreferrer" href="{esc(portal)}" '
                        f'aria-label="Open posting for {esc(r["company"])}">Open {icon("external")}</a>' if portal else "—"),
        }
        entries.append('<tr' + (' class="is-due"' if ident in due else '') + '>' + ''.join(
            f'<td data-col="{k}">{v}</td>' for k, v in cells.items()) + '</tr>')
    return (f'<div class="scroll" tabindex="0" role="region" aria-label="Applications table">'
            f'<table class="ledger"><thead><tr>{"".join(headers)}</tr></thead>'
            f'<tbody>{"".join(entries)}</tbody></table></div>')


def render_board(rows, href, due):
    lanes = {s: [] for s in STAGES}
    for r in rows:
        ident, stage = r["id"], r["outcome"]
        link = href(id=ident) + "#record"
        move = (f'<a class="quiet" href="{link}" aria-label="Record submission for {esc(r["company"])}">{icon("add")}</a>'
                if stage == "prepared" else
                f'<button type="button" class="quiet" data-move aria-label="Move {esc(r["company"])} · {esc(r["role"])}">{icon("move")}</button>')
        when = ('Applied ' + pretty_day(r["applied_at"]) if r["applied_at"]
                else "Awaiting submission" if stage == "prepared" else "Date unavailable")
        if r["follow_up"]:
            when = 'Follow up ' + pretty_day(r["follow_up"])
        lanes.setdefault(stage, []).append(f"""
        <article class="application" data-app="{ident}" draggable="true">
          <div class="spread"><a class="company" draggable="false" href="{link}">{company_name(r['company'])}</a>{move}</div>
          <a class="job" draggable="false" href="{link}">{esc(r["role"])}</a>
          <p class="{"overdue" if ident in due else "meta"}">{when}</p>
        </article>""")
    columns = ''.join(
        f'<section class="lane" data-lane="{esc(s)}"><h2>{stage_label(s)}<span>{len(cards)}</span></h2>'
        f'{"".join(cards) or "<p class=placeholder>No records</p>"}</section>' for s, cards in lanes.items())
    return f"""
    <div class="board" tabindex="0" role="region" aria-label="Applications board">{columns}</div>
    <p class="meta">Drag a card or use its move button. Open a prepared record to confirm a real submission.</p>
    <dialog id="move" aria-labelledby="move-title"><div class="spread">
      <h2 id="move-title">Move application</h2>{close_button()}</div>
      <p id="moving"></p><form method="post" class="line" data-board>
        <input type="hidden" name="kind" value="stage"><input type="hidden" name="expected">
        <label>Move to<select name="value" required>{options(list(STAGES)[1:])}</select></label>
        <p class="meta" data-closing hidden>This stage clears any scheduled follow-up.</p>
        <button type="submit">Confirm move</button>
      </form><p role="alert"></p>
    </dialog>"""


def close_button():
    return f'<button type="button" data-close class="quiet" aria-label="Close">{icon("close")}</button>'


@router.get("/tracker", response_class=HTMLResponse)
def page(view: str = "all", id: int = 0, job_id: int = 0, p: int = 1, q: str = "",
         catalog_key: str = "", layout: str = "table", sort: str = "", desc: bool = False,
         stage: str = ""):
    view = view if view in VIEWS else "all"
    layout = "board" if layout == "board" else "table"
    sort = sort if sort in COLUMNS else ""
    stage = stage if stage in STAGES else ""
    q = q.strip()
    with t.session() as conn:
        d = t.dashboard(conn)
        pending = ""
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='portal_attempts'").fetchone():
            for attempt in conn.execute("""SELECT p.job,a.company,a.role FROM portal_attempts p
                    JOIN applications a ON a.id=p.tracker_id WHERE p.state='pending'
                    AND a.applied_at IS NULL ORDER BY p.id DESC"""):
                link = "/autofill?" + urlencode({"job": attempt["job"]})
                pending += (f'<p class="panel">Awaiting employer confirmation · {esc(attempt["company"])} · '
                            f'{esc(attempt["role"])} · <a href="{esc(link)}">Check submission in Autofill</a></p>')
        rows, due = d["rows"], set(d["due"])
        counts = {"all": len(rows), "draft": d["counts"]["prepared"], **d["counts"]}
        if view == "due":
            index = {r["id"]: r for r in rows}
            rows = [index[k] for k in d["due"]]
        elif view == "draft":
            rows = [r for r in rows if r["outcome"] == "prepared" and not r["applied_at"]]
        elif view in {"sent", "replies"}:
            rows = [r for r in rows if (r["outcome"] != "prepared" or r["applied_at"])
                    and (view == "sent" or r["first_response_at"])]
        if stage:
            rows = [r for r in rows if r["outcome"] == stage]
        if q:
            rows = [r for r in rows if q.casefold() in (r["company"] + " " + r["role"]).casefold()]
        if sort:
            known = [r for r in rows if r[sort]]
            known.sort(key=lambda r: r[sort].casefold(), reverse=desc)
            rows = known + [r for r in rows if not r[sort]]
        selected = (
            conn.execute("SELECT 1 FROM applications WHERE id=?", (id,)).fetchone() if id else False
        )
        if id and not selected:
            raise HTTPException(404, "No such application.")
        focused = (
            '<div class="panel">' + detail(conn, t.row(conn, id)) + "</div>" if selected else ""
        )
        if catalog_key:
            vacancy = catalog._lookup(conn, catalog_key)
            focused += (
                '<section class="panel"><span class="tag">Selected opening</span>'
                f"<h2>{esc(vacancy['title'])} · {esc(vacancy['company'])}</h2>"
                + form("/api/tracker/from-catalog",
                       f'<input type="hidden" name="catalog_key" value="{esc(catalog_key)}">',
                       "Open or create tracking record")
                + "<p>Record the submission date and résumé after applying.</p></section>"
            )
        if job_id:
            job = store.get_job(conn, job_id)
            if job is None:
                raise HTTPException(404, "No such job.")
            focused += (
                '<div class="panel"><span class="tag">Discovered posting</span>'
                f"<h2>{esc(job['title'])} · {esc(job['company'])}</h2>"
                + form(
                    "/api/tracker/from-job",
                    f'<input type="hidden" name="job_id" value="{job_id}">',
                    "Track this job",
                )
                + "</div>"
            )
    end = max(1, (len(rows) + 29) // 30)
    p = max(1, min(p, end))

    def href(**changes):
        values = dict(view=view, q=q, p=p, layout=layout, sort=sort, desc=int(desc), stage=stage)
        args = {k: v for k, v in (values | changes).items() if v}
        return "/tracker?" + esc(urlencode(args))

    tabs = "".join(
        f'<a href="{href(view=k, p=1, stage="")}"{" aria-current=page" if k == view else ""}>{v}<span>{counts[k]}</span></a>'
        for k, v in VIEWS.items())
    switch = "".join(
        f'<a href="{href(layout=k)}"{" aria-current=page" if k == layout else ""}>{icon(k)}{k.title()}</a>'
        for k in ("table", "board"))
    fields = ''.join(
        f'<label><input type="checkbox" data-column="{k}" checked>{label}</label>'
        for k, label in COLUMNS.items() if k not in ("company", "role"))
    column_menu = (f'<details class="menu"><summary class="btn" aria-label="Choose columns" title="Columns">{icon("columns")}</summary>'
                   f'<div>{fields}</div></details>' if layout == "table" else "")
    if layout == "board" and rows:
        column_menu = (f'<div class="line" role="group" aria-label="Scroll stages">'
                       f'<button type="button" class="secondary" data-scroll="-1" aria-label="Earlier stages">{icon("left")}</button>'
                       f'<button type="button" class="secondary" data-scroll="1" aria-label="Later stages">{icon("right")}</button></div>')
    stages = "".join(f'<option value="{k}"{" selected" if k == stage else ""}>{v}</option>' for k, v in STAGES.items())
    pager = " ".join(f'<a class="btn" href="{href(p=n)}">{label}</a>'
                     for n, label in ((p - 1, "Previous"), (p + 1, "Next")) if 1 <= n <= end)
    manual = form(
        "/api/tracker/add",
        input_("Company", "company", extra="required")
        + input_("Role", "role", extra="required")
        + input_("Job posting link", "posting", "url", "required"),
        "Add to tracker",
    )
    chunk = rows[(p - 1) * 30:p * 30]
    if not chunk:
        if counts["all"]:
            content = (f'<div class="empty"><h2>No applications in this view.</h2>'
                       f'<a href="/tracker?layout={layout}">Clear filters</a></div>')
        else:
            content = (f'<div class="empty">{icon("board")}<h2>Track your first application</h2>'
                       '<p>Choose a job from discovery or add an opening using its posting link.</p>'
                       '<a class="btn" href="/jobs">Browse jobs</a></div>')
    elif layout == "table":
        content = render_table(chunk, href, sort, desc, due)
    else:
        content = render_board(chunk, href, due)
    if focused:
        focused = f"""<dialog id="record" aria-label="Application details">
          <div class="spread"><span class="meta">Application details</span>{close_button()}</div>
          <div role="alert"></div>{focused}</dialog>"""
    status = f"{(p - 1) * 30 + 1}–{(p - 1) * 30 + len(chunk)} of {len(rows)}" if chunk else "0"
    return f"""<!doctype html>
    <html lang="en"><head>{workspace_ui.THEME_HEAD}<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Applications · RoleTrail</title><style>{STYLE}{workspace_ui.STYLE}</style></head><body>
    {workspace_ui.navigation("tracker")}
    <main class="tracker">
      <header class="spread">
        <h1>Applications</h1>
        <div class="line">
          <details class="menu"><summary class="btn" aria-label="Export">{icon("export")}<span>Export</span></summary>
            <div><a href="/api/tracker/export.csv">Download CSV</a><a href="/api/tracker/export.xlsx">Download Excel</a></div>
          </details>
          <button id="new-app" type="button" aria-haspopup="dialog">{icon("add")}Add job</button>
        </div>
      </header>
      {pending}
      <div class="tabs" role="group" aria-label="Application views">{tabs}</div>
      <div class="spread toolbar">
        <form class="line search" action="/tracker" method="get">
          <input type="hidden" name="view" value="{view}"><input type="hidden" name="layout" value="{layout}">
          <input type="hidden" name="sort" value="{sort}"><input type="hidden" name="desc" value="{int(desc)}">
          <label>{icon("search")}<input aria-label="Find a company or role" type="search" name="q" placeholder="Search company or role" value="{esc(q)}"></label>
          <select aria-label="Filter by stage" name="stage"><option value="">All stages</option>{stages}</select>
          <button class="secondary" type="submit">Filter</button>
        </form>
        <div class="line">{column_menu}<div class="switch" role="group" aria-label="Layout">{switch}</div></div>
      </div>
      <div id="notice" role="alert"></div>
      {content}
      <footer class="spread"><span>{status} records · Submission dates in UTC · Follow-ups as of {esc(d["today"])}</span>
      <div class="line">{pager}</div></footer>
      <dialog id="add-job" aria-labelledby="add-title"><div class="spread">
        <h2 id="add-title">Add a job from another platform</h2>{close_button()}</div>
        <p class="meta">New jobs stay in Prepared until you confirm submission.</p>
        <div role="alert"></div>{manual}</dialog>
      {focused}
    </main><script>{SCRIPT}</script></body></html>"""


def require_tracker_form(request: Request):
    if all(request.headers.get(name) != "tracker" for name in ("x-roletrail", "x-req-radar")):
        raise HTTPException(403, "Use the local tracker form.")


def write(app, fn):
    try:
        with t.session(write=True) as conn:
            result = fn(conn)
        return {"id": app or result}
    except KeyError:
        raise HTTPException(404, "No such application.") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/api/tracker/from-job", dependencies=[Depends(require_tracker_form)])
def from_job(job_id: int = Form(...)):
    return write(None, lambda c: t.add_discovered(c, job_id))


@router.post("/api/tracker/from-catalog", dependencies=[Depends(require_tracker_form)])
def from_catalog(catalog_key: str = Form(...)):
    def track(conn):
        vacancy = catalog._lookup(conn, catalog_key)
        aliases, conflict = catalog.vacancy_aliases(conn, vacancy["company"], vacancy["url"])
        if aliases and not conflict:
            matched = t.matching_records(conn, vacancy["company"], aliases)
            if len(matched) > 1:
                raise ValueError("Multiple tracking records exist for this vacancy. Review them in Applications.")
            if matched:
                return matched[0]["id"]
        if vacancy.get("job_id"):
            return t.add_discovered(conn, vacancy["job_id"])
        return t.add_external(conn, vacancy["company"], vacancy["title"], vacancy["url"])
    return write(None, track)


@router.post("/api/tracker/add", dependencies=[Depends(require_tracker_form)])
def add(
    company: str = Form(...),
    role: str = Form(...),
    posting: str = Form(...),
):
    return write(None, lambda c: t.add_external(c, company, role, posting))


@router.post("/api/tracker/{app}/sent", dependencies=[Depends(require_tracker_form)])
def sent(
    app: int,
    request: Request,
    at: str = Form(...),
    channel: str = Form(...),
    receipt: str = Form(""),
    source: str = Form("prepared"),
    posting: str = Form(""),
    pdf: UploadFile | None = File(None),
    answers: str = Form(""),
    consent: str = Form(""),
):
    if answers or consent:
        require_owner(request)

    def apply(c):
        t.record_sent(
            c,
            app,
            at=at,
            channel=channel,
            receipt=receipt,
            source=source,
            posting=posting,
            name=pdf.filename if pdf else "",
            uploaded=pdf.file.read(t.MAX_PDF + 1) if pdf and source == "upload" else None,
        )

        if answers or consent:
            tracker_answers.save(c, app, tracker_answers.parse(answers), consent=consent == "yes")

    return write(app, apply)


@router.post("/api/tracker/{app}/answers", dependencies=[Depends(require_tracker_form), Depends(require_owner)])
def save_answers(app: int, answers: str = Form(...), consent: str = Form("")):
    return write(app, lambda c: tracker_answers.save(
        c, app, tracker_answers.parse(answers), consent=consent == "yes"))


@router.post("/api/tracker/{app}/answers/show", dependencies=[Depends(require_tracker_form), Depends(require_owner)])
def show_answers(app: int, response: Response):
    response.headers["Cache-Control"] = "no-store"
    try:
        with t.session() as conn:
            return {"answers": tracker_answers.read(conn, app)}
    except KeyError:
        raise HTTPException(404, "No saved answers on this application.") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/api/tracker/{app}/answers/remove", dependencies=[Depends(require_tracker_form), Depends(require_owner)])
def remove_answers(app: int, confirm: str = Form("")):
    if confirm != "remove":
        raise HTTPException(400, "Confirm removal of the saved answers.")
    return write(app, lambda c: tracker_answers.remove(c, app))


@router.post("/api/tracker/{app}/action", dependencies=[Depends(require_tracker_form)])
def change(
    app: int,
    kind: str = Form(...),
    value: str = Form(""),
    at: str = Form(""),
    expected: str = Form(""),
):
    def update(conn):
        if kind == "stage" and expected and t.row(conn, app)["outcome"] != expected:
            raise ValueError("This stage has changed. Refresh before moving the application.")
        t.action(conn, app, kind, value, at)

    return write(app, update)


@router.get("/tracker/{app}/practice", response_class=HTMLResponse, dependencies=[Depends(require_owner)])
def practice(app: int):
    if not 0 < app < 2**63:
        raise HTTPException(404, "No such application.")
    with t.session() as conn:
        try:
            record = t.row(conn, app)
        except KeyError:
            raise HTTPException(404, "No such application.") from None
        if not record["applied_at"]:
            raise HTTPException(409, "Record the actual submission before starting practice.")
        source = interview_practice.read_source(conn, record)
    return HTMLResponse(
        interview_practice.render(record, source),
        headers={"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"},
    )


@router.get("/api/tracker/{app}/resume")
def get_resume(app: int):
    with t.session() as conn:
        r = conn.execute(
            """SELECT d.filename,f.content FROM tracker_details d
                          JOIN tracker_files f ON f.sha=d.sha WHERE d.app=?""",
            (app,),
        ).fetchone()
    if not r:
        raise HTTPException(404, "No submitted PDF copy was saved.")
    return Response(
        bytes(r["content"]),
        media_type="application/pdf",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(r["filename"], safe=""),
            "Cache-Control": "no-store",
        },
    )


@router.get("/api/tracker/export.{fmt}")
def download(fmt: str):
    if fmt not in MEDIA:
        raise HTTPException(404, "Unknown report.")
    with t.session() as conn:
        content = t.export(conn, fmt)
    return Response(
        content,
        media_type=MEDIA[fmt],
        headers={
            "Content-Disposition": f'attachment; filename="job-tracker.{fmt}"',
            "Cache-Control": "no-store",
        },
    )
