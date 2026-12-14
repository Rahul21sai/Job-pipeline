"""Local pages for editing and reviewing applicant-approved contact fields."""

from functools import lru_cache
import json
from html import escape
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse

from . import application_email, autofill, catalog, resume_workspace, store
from .hosted_access import is_hosted
from .workspace_ui import workspace

router = APIRouter(dependencies=[Depends(resume_workspace._local)])
router.include_router(application_email.router)
_UI = Path(__file__).with_name("ui")


@lru_cache(maxsize=2)
def _page_template(hosted):
    page = (_UI / "autofill.html").read_text(encoding="utf-8")
    if hosted:
        # The extension reads packets only from a local HTTP loopback tab.
        before, _, rest = page.partition("<!-- EXTENSION START -->")
        page = before + rest.partition("<!-- EXTENSION END -->")[2]
    storage = "in your private cloud database" if hosted else "on this computer"
    return (workspace(page, "autofill")
            .replace("<!-- STORAGE -->", storage)
            .replace("/* STYLE */", (_UI / "autofill.css").read_text(encoding="utf-8"))
            .replace("/* SCRIPT */", (_UI / "autofill.js").read_text(encoding="utf-8")))


def _link(path, **params):
    return escape(path + "?" + urlencode(params))


def _latest_version(conn, row):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='resume_versions' AND type='table'").fetchone():
        versions = resume_workspace._history(conn, row)
        if versions:
            return resume_workspace._get(conn, versions[0]["id"])
    return None


def _resume_action(row, version):
    if version is None:
        return "<p>Prepare and approve a résumé for this job.</p>"
    if resume_workspace.posting_changed(row, version):
        return "<p>The employer posting changed. Check the current description and prepare a new draft.</p>"
    if not version["approved_at"]:
        return "<p>Review the latest draft before attaching a résumé.</p>"
    _, problem = resume_workspace.version_pdf(version)
    if problem:
        return f'<p>PDF unavailable. {escape(problem)}</p>'
    ident = version["id"]
    return ('<p>Review and attach your approved PDF on the application.</p>'
            f'<a href="/api/resume/versions/{ident}/download/pdf">Download approved PDF · v{ident}</a>')


def _job_panel(job, row, target, reason, posting, version):
    host = urlsplit(posting).hostname if posting else ""
    title = escape(row["title"])
    company = escape(row["company"])
    location = escape(row.get("location") or "Location not listed")
    manual = (f'<a class="action secondary" target="_blank" rel="noopener noreferrer" href="{escape(posting)}">'
              "Open original posting ↗</a>" if posting else
              '<p class="muted">Open the employer’s careers site to find the application.</p>')
    lever = bool(target and urlsplit(target).hostname in {"jobs.lever.co", "jobs.eu.lever.co"})
    status = "Supported employer form" if target else "Manual application"
    reason_html = f'<p class="muted">{escape(reason)}</p>' if reason else ""
    return f"""
    <section class="panel opening" aria-labelledby="opening-title" data-job="{escape(job)}"
             data-supported="{str(bool(target)).lower()}" data-portal="{str(lever).lower()}">
      <div>
        <p class="company">{company}</p>
        <h2 id="opening-title">{title}</h2>
        <p class="muted">{location}</p>
      </div>
      <div class="destination">
        <span class="tag">{status}</span>
        <p>{escape(host or "Employer website")}</p>
        {reason_html}
        {manual}
      </div>
    </section>
    <div class="application-links">
      <div><h3>Résumé</h3>{_resume_action(row, version)}
        <a href="{_link('/resume', job=job)}">Open résumé studio</a>
      </div>
      <div><h3>Application tracker</h3><p>Record the date and the résumé you used after you submit.</p>
        <a href="{_link('/tracker', catalog_key=job)}">Open this job in Applications</a>
      </div>
    </div>"""


@router.get("/autofill", response_class=HTMLResponse)
def page(job: str = Query("", max_length=512)):
    hosted = is_hosted()
    panel = ""
    if job:
        with store.session() as conn:
            conn.execute("BEGIN")
            row = catalog._lookup(conn, job)
            target, reason, posting = autofill.job_destination(row)
            version = _latest_version(conn, row)
            email = application_email.instructions(conn, row)
            receipt = application_email.existing_receipt(conn, row)
        if hosted and target:
            target = ""
            reason = "Use Copy for each saved field here. The browser extension requires a local RoleTrail workspace."
        panel = _job_panel(job, row, target, reason, posting, version)
        if email or receipt:
            instruction = escape(email[1]) if email else ""
            panel += f"""<section class="panel" id="email-application">
              <h2>Apply by email</h2><p>{instruction}</p>
              <button type="button" class="action secondary" id="preview-email">Preview email and résumé</button>
              <div id="email-preview" hidden><dl id="email-details"></dl><pre id="email-body"></pre>
              <a id="email-pdf">Review the attached PDF</a>
              <p><label><input type="checkbox" id="email-confirm"> I checked the employer’s application instructions, sender, recipient, message and attached résumé.</label></p>
              <button type="button" class="action primary" disabled id="send-email">Send this application</button></div>
              <p role="status" id="email-status"></p><div id="email-recovery"></div></section>"""
            if receipt:
                panel += '<script type="application/json" id="email-receipt">' + json.dumps(receipt).replace("<", r"\u003c") + '</script>'
    back = _link("/jobs", view="all", job=job) if job else "/jobs?view=all"
    intro = ("Review your contact details before using them on this employer’s application."
             if job else "Save contact details once, then open Autofill from a captured job to review them.")
    return (_page_template(hosted).replace("<!-- BACK -->", back)
            .replace("<!-- INTRO -->", intro).replace("<!-- OPENING -->", panel))
