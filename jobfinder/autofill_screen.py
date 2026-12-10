"""Local pages for editing and reviewing applicant-approved contact fields."""

from functools import lru_cache
from html import escape
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse

from . import autofill, catalog, resume_workspace, store
from .workspace_ui import workspace

router = APIRouter(dependencies=[Depends(resume_workspace._local)])
_UI = Path(__file__).with_name("ui")


@lru_cache(maxsize=1)
def _page_template():
    return (workspace((_UI / "autofill.html").read_text(encoding="utf-8"), "autofill")
            .replace("/* STYLE */", (_UI / "autofill.css").read_text(encoding="utf-8"))
            .replace("/* SCRIPT */", (_UI / "autofill.js").read_text(encoding="utf-8")))


def _link(path, **params):
    return escape(path + "?" + urlencode(params))


def _approved_version(conn, row):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='resume_versions' AND type='table'").fetchone():
        return next((version["id"] for version in resume_workspace._history(conn, row)
                     if version["approved_at"]), None)
    return None


def _job_panel(job, row, target, reason, posting, version):
    host = urlsplit(posting).hostname if posting else ""
    title = escape(row["title"])
    company = escape(row["company"])
    location = escape(row.get("location") or "Location not listed")
    manual = (f'<a class="action secondary" target="_blank" rel="noopener noreferrer" href="{escape(posting)}">'
              "Open original posting ↗</a>" if posting else
              '<p class="muted">Open the employer’s careers site to find the application.</p>')
    status = "Supported employer form" if target else "Manual application"
    reason_html = f'<p class="muted">{escape(reason)}</p>' if reason else ""
    approved = (f'<a href="/api/resume/versions/{version}/download/pdf">Download approved PDF · v{version}</a>'
                if version else "")
    return f"""
    <section class="panel opening" aria-labelledby="opening-title" data-job="{escape(job)}"
             data-supported="{str(bool(target)).lower()}">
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
      <div><h3>Résumé</h3><p>Review and attach your approved PDF on the application.</p>
        {approved}<a href="{_link('/resume', job=job)}">Open résumé studio</a>
      </div>
      <div><h3>Application tracker</h3><p>Record the date and the résumé you used after you submit.</p>
        <a href="{_link('/tracker', catalog_key=job)}">Open this job in Applications</a>
      </div>
    </div>"""


@router.get("/autofill", response_class=HTMLResponse)
def page(job: str = Query("", max_length=512)):
    panel = ""
    if job:
        with store.session() as conn:
            conn.execute("BEGIN")
            row = catalog._lookup(conn, job)
            target, reason, posting = autofill.job_destination(row)
            version = _approved_version(conn, row)
        panel = _job_panel(job, row, target, reason, posting, version)
    back = _link("/jobs", view="all", job=job) if job else "/jobs?view=all"
    intro = ("Review your contact details before using them on this employer’s application."
             if job else "Save contact details once, then open Autofill from a captured job to review them.")
    return (_page_template().replace("<!-- BACK -->", back)
            .replace("<!-- INTRO -->", intro).replace("<!-- OPENING -->", panel))
