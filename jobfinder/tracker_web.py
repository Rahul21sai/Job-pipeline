"""Local dashboard for recording actions after the owner takes them."""

from __future__ import annotations

from html import escape
from urllib.parse import urlencode, quote
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, Response
from . import catalog, workspace_ui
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
STYLE = """
:root {
  color-scheme: light;
  font: 14px/1.5 "Instrument Sans", "Segoe UI", system-ui, sans-serif;
  color: var(--rt-ink);
  background: var(--rt-canvas);
  --surface: var(--rt-surface);
  --line: var(--rt-border);
  --muted: var(--rt-secondary);
  --navy: var(--rt-action);
}
:root[data-theme="dark"] { color-scheme: dark; }
* { box-sizing: border-box; }
body { margin: 0; }
main { max-width: 1160px; margin: auto; padding: 32px 24px 48px; }
a { color: var(--navy); text-underline-offset: 3px; }
.site-header { background: var(--surface); border-bottom: 1px solid var(--line); }
nav, .line, .actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
nav { max-width: 1160px; margin: auto; padding: 10px 24px; }
nav a { display: inline-block; padding: 6px 9px; color: var(--muted); text-decoration: none; border-radius: 6px; }
nav a:hover, nav a[aria-current="page"] { color: var(--navy); background: var(--rt-soft); }
nav strong { margin-right: 12px; font-size: 1.15rem; letter-spacing: -.04em; }
nav strong a { padding-left: 0; color: var(--navy); }
.page-title { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: 12px; }
.page-title p { color: var(--muted); margin: 5px 0 0; }
h1, h2, h3 { color: var(--navy); letter-spacing: -.025em; line-height: 1.15; }
h1 { font-size: clamp(2rem, 5vw, 2.65rem); margin: 0; font-weight: 700; letter-spacing: -.045em; }
h2 { font-size: 1.2rem; margin: 0; }
.tag, small, .meta { color: var(--muted); }
.tag { display: block; font-size: .8rem; margin-bottom: 4px; }
.meta { margin: 4px 0; }
.stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin: 20px 0; }
.stats div, .panel { background: var(--surface); border: 1px solid var(--line); border-radius: 8px; padding: 14px; }
.stats strong { display: block; font-size: 1.65rem; font-weight: 700; line-height: 1.2; font-variant-numeric: tabular-nums; }
.stats span { color: var(--muted); }
.panel { margin: 12px 0; min-width: 0; }
details { margin-top: 8px; }
summary { color: var(--navy); cursor: pointer; font-weight: 650; }
label { display: flex; flex-direction: column; gap: 4px; font-size: .9rem; font-weight: 600; max-width: 100%; }
form.line { margin: 12px 0 0; align-items: flex-end; }
form.search { margin-bottom: 10px; }
input, select, button, .btn {
  min-height: 36px;
  max-width: 100%;
  padding: 7px 10px;
  border: 1px solid var(--rt-control);
  border-radius: 8px;
  background: var(--surface);
  color: inherit;
  font: inherit;
}
button, .btn { cursor: pointer; background: var(--navy); color: var(--rt-action-text); border-color: var(--navy); font-weight: 600; text-decoration: none; }
button:hover, .btn:hover { background: var(--rt-action-hover); }
button:disabled { cursor: wait; opacity: .65; }
.btn.secondary { background: var(--surface); color: var(--navy); border-color: var(--line); }
.btn.secondary:hover { background: var(--rt-soft); }
:focus-visible { outline: 2px solid var(--rt-focus); outline-offset: 2px; }
.list-heading { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: 12px; margin: 22px 0 8px; }
.filters a { padding: 6px 9px; color: var(--muted); text-decoration: none; border-radius: 6px; font-weight: 600; }
.filters a:hover, .filters a[aria-current="page"] { background: var(--rt-soft); color: var(--navy); }
.search label { flex: 1 1 190px; }
.entries { display: grid; gap: 8px; }
.entry { display: flex; gap: 12px; align-items: center; justify-content: space-between; margin: 0; }
.entry h3 { margin: 0 0 4px; font-size: 1rem; overflow-wrap: anywhere; }
.entry h3 a { text-decoration: none; }
.entry h3 a:hover { text-decoration: underline; }
.entry-status { display: flex; flex-wrap: wrap; gap: 4px; justify-content: flex-end; }
.badge { display: inline-block; padding: 2px 8px; border-radius: 6px; background: var(--rt-soft); color: var(--rt-secondary); font-size: .8rem; }
.attn { background: var(--rt-warning); color: var(--rt-warning-text); }
.facts { overflow-wrap: anywhere; }
code { font-size: .85rem; }
#notice:not(:empty) { background: var(--rt-error); color: var(--rt-error-text); border: 1px solid var(--rt-error-border); border-radius: 8px; padding: 10px 12px; font-weight: 650; }
.empty { margin: 0; padding: 25px; text-align: center; color: var(--muted); }
table { width: 100%; border-collapse: collapse; text-align: left; }
td, th { padding: 8px; border-bottom: 1px solid var(--line); vertical-align: top; overflow-wrap: anywhere; }
footer { margin-top: 16px; }
.pager:not(:empty) { margin-bottom: 8px; }
@media (max-width: 580px) {
  main { padding: 20px 14px 36px; }
  nav { padding: 8px 14px; gap: 3px; }
  nav strong { width: 100%; }
  .stats { grid-template-columns: 1fr 1fr; }
  .entry { align-items: flex-start; flex-direction: column; gap: 6px; }
  form.line:not(.search) { align-items: stretch; flex-direction: column; }
  label, label > input, label > select { width: 100%; min-width: 0; }
}
"""


def esc(value):
    return escape(str(value if value is not None else ""), quote=True)


def options(values):
    return "".join(
        f'<option value="{esc(v)}">{esc(OPTIONS.get(v, v.title()))}</option>' for v in values
    )


def input_(label, key, typ="text", extra=""):
    return f'<label>{label}<input type="{typ}" name="{key}" {extra}></label>'


def form(path, fields, button):
    return (
        f'<form class="line" data-path="{path}">{fields}'
        f'<button type="submit">{button}</button></form>'
    )


def validated_link(value):
    if value:
        try:
            return t.url(value)
        except ValueError:
            pass
    return None


def detail(conn, r):
    app = r["id"]
    endpoint = f"/api/tracker/{app}"
    stage = r["outcome"]
    link = validated_link(r["job_url"])
    desc = f"<h2>{esc(r['role'])} · {esc(r['company'])}</h2>"
    desc += f'<p class="meta">Record {app} · {esc(stage.title())}'
    if link:
        desc += (
            f' · <a href="{esc(link)}" target="_blank" rel="noopener noreferrer">Open posting ↗</a>'
        )
    desc += "</p>"
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='application_email_receipts'").fetchone():
        delivery = conn.execute("""SELECT state, message_id, job_key FROM application_email_receipts e
            JOIN resume_versions v ON e.version=v.id WHERE app=?""", (app,)).fetchone()
        if delivery:
            href = "/autofill?" + urlencode({"job": delivery["job_key"]}) + "#email-application"
            desc += f'<p class="meta">Application email · {esc(delivery["state"])} · <a href="{esc(href)}">View delivery receipt</a></p>'
    if r["applied_at"] or stage != "prepared":
        desc += (
            f'<p class="facts">Submitted <b>{esc(r["applied_at"] or "date unavailable")}</b>'
            f" via {esc(OPTIONS.get(r['channel'], r['channel']) or 'unknown')}. "
            f"Confirmation reference <b>{esc(r['receipt'] or 'not recorded')}</b>.</p>"
        )
        if r["resume_sha256"]:
            desc += (
                f'<p class="facts"><a href="{endpoint}/resume">Download the submitted PDF</a>'
                f" · {esc(r['filename'])}<br><small>SHA-256 <code>{esc(r['resume_sha256'])}</code></small></p>"
            )
        else:
            desc += f'<p class="meta">No PDF snapshot saved. Version on record: {esc(r["resume_version"] or "unknown")}.</p>'
        desc += form(
            endpoint + "/action",
            '<input type="hidden" name="kind" value="stage">'
            f'<label>New stage<select name="value">{options([s for s in store.OUTCOMES if s not in ("prepared", stage)])}</select></label>',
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
            desc += f'<p class="meta">First reply {esc(r["first_response_at"])}</p>'
    else:
        desc += "<p>After you submit, record when and how you applied and which PDF you used.</p>"
        desc += form(
            endpoint + "/sent",
            input_("Submitted at", "at", "datetime-local", "required")
            + f'<label>Channel<select name="channel">{options(t.CHANNELS)}</select></label>'
            + input_("Confirmation reference (optional)", "receipt", "text", 'maxlength="200"')
            + input_("Posting link", "posting", "url", f'value="{esc(link or "")}"')
            + '<label>Resume used<select name="source"><option value="prepared">Current prepared PDF</option>'
            '<option value="upload">Choose the exact PDF</option><option value="none">No copy available</option></select></label>'
            + input_("PDF for “Choose the exact PDF”", "pdf", "file", 'accept="application/pdf"'),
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
            "<details><summary>Activity history</summary><table><thead><tr><th>Recorded (UTC)</th>"
            "<th>Action</th><th>Details</th></tr></thead><tbody>"
        )
        for e in events:
            desc += f"<tr><td>{esc(e['recorded'])}</td><td>{esc(e['event'])}</td><td>{esc(e['detail'])}</td></tr>"
        desc += "</tbody></table></details>"
    else:
        desc += "<small>Earlier records may have no activity history.</small>"
    return desc


@router.get("/tracker", response_class=HTMLResponse)
def page(view: str = "all", id: int = 0, job_id: int = 0, p: int = 1, q: str = "", catalog_key: str = ""):
    with t.session() as conn:
        d = t.dashboard(conn)
        rows = d["rows"]
        if view == "due":
            index = {r["id"]: r for r in rows}
            rows = [index[k] for k in d["due"]]
        elif view == "draft":
            rows = [r for r in rows if r["outcome"] == "prepared" and not r["applied_at"]]
        if q:
            rows = [r for r in rows if q.casefold() in (r["company"] + " " + r["role"]).casefold()]
        counts = d["counts"]
        stats = "".join(
            f"<div><strong>{counts[k]}</strong><span>{v}</span></div>"
            for k, v in (
                ("prepared", "Not sent"),
                ("sent", "Applications sent"),
                ("replies", "First replies"),
                ("due", "Follow-ups due"),
            )
        )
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
        items = []
        for r in rows[(p - 1) * 30 : p * 30]:
            ident = r["id"]
            due = (
                f' <span class="badge attn">Follow up {esc(r["follow_up"])}</span>'
                if r["follow_up"]
                else ""
            )
            items.append(
                f'<article class="panel entry"><div>'
                f'<h3><a href="/tracker?id={ident}#record">{esc(r["role"])} · {esc(r["company"])}</a></h3>'
                f"<small>Record {ident} · {esc(r['applied_at'] or 'No submission date')}</small></div>"
                f'<div class="entry-status"><span class="badge">{esc(r["outcome"].title())}</span>'
                f"{due}</div></article>"
            )
        pager = " ".join(
            f'<a href="/tracker?{esc(urlencode(dict(view=view, q=q, p=n)))}">{label}</a>'
            for n, label in ((p - 1, "Previous"), (p + 1, "Next"))
            if 1 <= n <= end
        )
        manual = form(
            "/api/tracker/add",
            input_("Company", "company", extra="required")
            + input_("Role", "role", extra="required")
            + input_("Job posting link", "posting", "url", "required"),
            "Add to tracker",
        )
    filters = "".join(
        f'<a href="{url}"{(" aria-current=page" if active else "")}>{label}</a>'
        for url, label, active in (
            ("/tracker", "All applications", view not in {"due", "draft"}),
            ("/tracker?view=draft", "Prepared only", view == "draft"),
            ("/tracker?view=due", "Follow-ups due", view == "due"),
        )
    )
    return f"""<!doctype html>
    <html lang="en"><head>{workspace_ui.THEME_HEAD}<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Application tracker · RoleTrail</title><style>{STYLE}{workspace_ui.STYLE}</style></head><body>
    {workspace_ui.navigation("tracker")}
    <main>
      <header class="page-title">
        <div><h1>Application tracker</h1><p>Keep a record of what you sent, the resume you used, and when to follow up.</p></div>
        <div class="actions"><a class="btn secondary" href="/api/tracker/export.csv">Download CSV</a>
        <a class="btn" href="/api/tracker/export.xlsx">Download Excel</a></div>
      </header>
      <div class="stats">{stats}</div>
      <div id="notice" role="alert"></div><section id="record">{focused}</section>
      <details class="panel"><summary>Add a job from another platform</summary>{manual}</details>
      <section aria-labelledby="application-list">
        <div class="list-heading">
          <h2 id="application-list">{"Due follow-ups" if view == "due" else "Prepared applications" if view == "draft" else "Applications"} ({len(rows)})</h2>
          <div class="actions filters" role="group" aria-label="Application views">{filters}</div>
        </div>
        <form class="line search" action="/tracker" method="get"><input type="hidden" name="view" value="{esc(view)}">
          <label>Find a company or role<input type="search" name="q" value="{esc(q)}"></label><button>Search</button>
        </form>
        <div class="entries">{"".join(items) or '<p class="panel empty">No applications in this view.</p>'}</div>
      </section>
      <footer><div class="line pager">{pager}</div><small>Dates for follow-ups use this computer’s local day, {esc(d["today"])}. Recorded timestamps use UTC.</small></footer>
    </main><script>{SCRIPT}</script></body></html>"""


SCRIPT = """
document.addEventListener('submit', async function(event){
 const form=event.target;
 if (!form.dataset.path) return;
 event.preventDefault(); const submit=form.querySelector('button'), notice=document.getElementById('notice');
 submit.disabled=true; notice.textContent='';
 try {
   const data=new FormData(form);
   if (data.has("pdf") && !data.get("pdf").size) data.delete("pdf");
   for (const f of form.querySelectorAll('[type=datetime-local]')) {
     if(f.value) data.set(f.name,new Date(f.value).toISOString());
   }
   const r=await fetch(form.dataset.path,{method:'POST',headers:{'X-RoleTrail':'tracker'},body:data});
   const result=await r.json();
   if(!r.ok) throw Error(typeof result.detail==='string'?result.detail:'Please check the form fields.');
   const next='/tracker?id='+encodeURIComponent(result.id)+'#record';
   history.replaceState(null,"",next); location.reload();
 } catch(e) {notice.textContent=e.message;notice.scrollIntoView({block:'center'});}
 finally{submit.disabled=false;}
});
"""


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
            placeholders = ",".join("?" for _ in aliases)
            matched = conn.execute(
                "SELECT id FROM (" + t.QUERY + ") WHERE lower(company)=lower(?) "
                + f"AND job_url IN ({placeholders}) LIMIT 2", (vacancy["company"], *aliases),
            ).fetchall()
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
    at: str = Form(...),
    channel: str = Form(...),
    receipt: str = Form(""),
    source: str = Form("prepared"),
    posting: str = Form(""),
    pdf: UploadFile | None = File(None),
):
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

    return write(app, apply)


@router.post("/api/tracker/{app}/action", dependencies=[Depends(require_tracker_form)])
def change(
    app: int,
    kind: str = Form(...),
    value: str = Form(""),
    at: str = Form(""),
):
    return write(app, lambda c: t.action(c, app, kind, value, at))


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
