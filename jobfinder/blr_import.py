"""Import public Jobs in BLR listings supplied by the user, entirely offline."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from starlette.datastructures import UploadFile

from .workspace_ui import workspace
from . import store
from .discover.base import _normalise_key, from_employer

router = APIRouter()
_FORM = Path(__file__).with_name("ui") / "blr_import.html"
_HOST = "https://jobsinblr.in"
_JOB_PATH = re.compile(r"/job/([0-9]{1,24})/[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_MAX_INPUT = 2 * 1024 * 1024
_MAX_POSTINGS = 100
_PREVIEW_TTL = 900
_PREVIEW_LIMIT = 16
_previews = OrderedDict()
_lock = Lock()
_FIELDS = {"experience", "salary", "work mode", "location", "job type", "posted"}
_WORK_MODES = {"in office": "OnSite", "on-site": "OnSite", "onsite": "OnSite",
               "hybrid": "Hybrid", "remote": "Remote"}
_EXPERIENCE = re.compile(
    r"(?:\d+(?:\.\d+)?\s*(?:[-–—]\s*\d+(?:\.\d+)?\s*|\+\s*)?(?:yrs?|years?)|"
    r"freshers?|entry[- ]level)", re.I
)
_EMPLOYMENT = re.compile(r"full[- ]time|part[- ]time|contract|temporary|internship", re.I)


@dataclass(frozen=True)
class Listing:
    job_id: str
    url: str
    company: str
    title: str
    location: str = ""
    workplace_type: str = ""
    employment_type: str = ""
    description: str = ""


def _job_link(value, *, allow_relative=False):
    value = value.strip()
    if len(value) > 512:
        return None
    if value.startswith(_HOST):
        value = value[len(_HOST):]
    elif not allow_relative:
        return None
    if match := _JOB_PATH.fullmatch(value):
        return match[1], _HOST + value
    return None


def _lines(text):
    return [line for raw in text.splitlines() if (line := " ".join(raw.split()))]


def _label(value):
    return value.rstrip(":").casefold()


class _SavedPage(HTMLParser):
    _HIDDEN = {"head", "script", "style", "template", "noscript", "svg", "iframe", "canvas"}
    _BREAKS = {"a", "br", "div", "h1", "h2", "h3", "h4", "li", "p", "section", "tr", "dt", "dd", "span"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.text = []
        self.anchors = []
        self.anchor = None
        self.href = None
        self.cards = []
        self.card = None
        self.card_field = None
        self.card_link = None

    def _append(self, text):
        self.text.append(text)
        if self.anchor is not None:
            self.anchor.append(text)

    def handle_starttag(self, tag, attrs):
        if tag in self._HIDDEN:
            self.hidden.append(tag)
        if self.hidden:
            return
        if tag in self._BREAKS:
            self._append("\n")
        if tag == "article":
            self.card = []
            self.card_field = self.card_link = None
        if self.card is not None and self.card_field is None and tag in {"h3", "p", "li", "span"}:
            self.card_field = (tag, len(self.text))
        if tag == "a":
            href = next((value for key, value in attrs if key == "href"), "") or ""
            self.href = _job_link(href, allow_relative=True)
            if self.card_field and self.card_field[0] == "h3" and self.href:
                self.card_link = self.href
            self.anchor = [] if self.href and self.card is None else None

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
            return
        if tag == "a" and self.anchor is not None:
            self.anchors.append((self.href, "".join(self.anchor)))
            self.anchor = self.href = None
        if self.card_field and tag == self.card_field[0]:
            value = " ".join("".join(self.text[self.card_field[1]:]).split())
            if value:
                self.card.append((tag, value))
            self.card_field = None
        if tag == "article" and self.card is not None:
            if self.card_link:
                self.cards.append((self.card_link, self.card))
            self.card = self.card_field = self.card_link = None
        if tag in self._BREAKS:
            self._append("\n")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data):
        if not self.hidden:
            self._append(data)


def _result_card(link, parts):
    heading = next((i for i, (tag, _) in enumerate(parts) if tag == "h3"), None)
    if heading is None:
        return None
    company = next((value for tag, value in parts[:heading] if tag == "p"), "")
    title = parts[heading][1]
    if not company or len(company) > 160 or len(title) > 200:
        return None
    facts = parts[heading + 1:]
    location = work_mode = employment = experience = ""
    for tag, value in facts:
        if tag != "li":
            continue
        if _EXPERIENCE.fullmatch(value):
            experience = value
        elif mode := _WORK_MODES.get(value.casefold()):
            work_mode = mode
        elif _EMPLOYMENT.fullmatch(value):
            employment = value
        elif not location and not re.match(r"(?:via\b|posted\b|not disclosed\b|[-—]+$)", value, re.I):
            location = value[:120]
    summary_index = next((i for i, (tag, _) in enumerate(facts) if tag == "p"), None)
    description = [f"Experience: {experience}"] if experience else []
    if summary_index is not None:
        summary = facts[summary_index][1]
        skills = [value for tag, value in facts[summary_index + 1:]
                  if tag == "span" and not re.match(r"(?:posted|via)\b", value, re.I)]
        if skills:
            description.append("Skills: " + ", ".join(skills))
        description.append(summary)
    return Listing(*link, company, title, location, work_mode, employment,
                   "\n".join(description)[:6000])


def _detail(text, link):
    lines = _lines(text)
    for i, line in enumerate(lines):
        if i >= 2 and _label(line) in _FIELDS and _label(line) != "posted":
            fields = {key: lines[j + 1] for j in range(i, min(i + 18, len(lines) - 1))
                      if (key := _label(lines[j])) in _FIELDS and _label(lines[j + 1]) not in _FIELDS}
            if len(fields) >= 2:
                break
    else:
        return None
    company, title = lines[i - 2:i]
    if len(company) > 160 or len(title) > 200:
        return None
    details = []
    experience = fields.get("experience", "")[:100]
    if experience:
        details.append(f"Experience: {experience}")
    salary = fields.get("salary", "")[:100]
    if salary and salary.casefold() != "not disclosed":
        details.append(f"Salary: {salary}")
    for j, line in enumerate(lines[i:], i):
        key = _label(line)
        if key == "skills they ask for":
            skills = []
            for skill in lines[j + 1:j + 41]:
                if _label(skill) == "about the role":
                    break
                skills.append(skill)
            details.append("Skills: " + ", ".join(skills))
        if key == "about the role":
            details.extend(lines[j + 1:j + 201])
            break
    return Listing(*link, company, title, fields.get("location", "")[:120],
                   _WORK_MODES.get(fields.get("work mode", "").casefold(), ""),
                   fields.get("job type", "")[:100], "\n".join(details)[:6000])


def parse_import(*, html="", text="", url=""):
    if url and not (link := _job_link(url)):
        raise ValueError("Enter the full HTTPS address of a Jobs in BLR job detail page.")
    if bool(html) == bool(text):
        raise ValueError("Choose one saved HTML file or paste the visible text from one detail page.")
    if not html and not url:
        raise ValueError("Enter the Jobs in BLR detail page address with the pasted text.")
    postings = {}
    if html:
        page = _SavedPage()
        page.feed(html)
        page.close()
        if url:
            text = "".join(page.text)
        else:
            for target, parts in page.cards:
                if posting := _result_card(target, parts):
                    postings.setdefault(posting.job_id, posting)
            for target, label in page.anchors:
                # A card link must contain both the company and title. Text-only
                # navigation links and half-saved client shells carry neither.
                lines = [line for line in _lines(label) if _label(line) != "new"]
                if (len(lines) == 2 and len(lines[0]) <= 160 and len(lines[1]) <= 200
                        and all(_normalise_key(line) for line in lines)):
                    postings.setdefault(target[0], Listing(*target, *lines))
    if url and (posting := _detail(text, link)):
        postings[posting.job_id] = posting
    if not postings:
        raise ValueError("No readable jobs found. For a detail page, copy its visible text and provide its address.")
    if len(postings) > _MAX_POSTINGS:
        raise ValueError(f"This page contains more than {_MAX_POSTINGS} jobs. Import a smaller page.")
    return list(postings.values())


def _preview_token(listings):
    token = token_urlsafe(24)
    cutoff = monotonic() - _PREVIEW_TTL
    with _lock:
        while _previews and (next(iter(_previews.values()))[0] < cutoff
                             or len(_previews) >= _PREVIEW_LIMIT):
            _previews.popitem(last=False)
        _previews[token] = monotonic(), listings
    return token


def _matching_employers(conn):
    def key(row):
        return tuple(_normalise_key(row[field]) for field in ("company", "title", "location"))

    return {key(row) for row in conn.execute(
        "SELECT source, company, title, location FROM market_catalog "
        "UNION SELECT source, company, title, location FROM jobs"
    ) if from_employer(row["source"])}


def _save(listings):
    stamp = store.now()
    saved = 0
    with store.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        employers = _matching_employers(conn)
        for posting in listings:
            key = tuple(map(_normalise_key, (posting.company, posting.title, posting.location)))
            if all(key) and key in employers:
                continue
            cursor = conn.execute("""
                INSERT INTO market_catalog (
                    fingerprint, source, company, title, location, url, description,
                    description_is_summary, req_id, employment_type, workplace_type,
                    first_seen, last_seen
                ) VALUES (?, 'jobsinblr', ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)
                ON CONFLICT(fingerprint) DO NOTHING
                """, (f"jobsinblr:{posting.job_id}", posting.company, posting.title,
                      posting.location, posting.url, posting.description, posting.job_id,
                      posting.employment_type, posting.workplace_type, stamp, stamp))
            saved += cursor.rowcount
    return saved


def _response(content="", status=200):
    page = workspace(_FORM.read_text(encoding="utf-8"), "sources").replace("{{RESULT}}", content)
    return HTMLResponse(page, status_code=status, headers={
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'"
    })


async def _bounded(request):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _MAX_INPUT:
            raise HTTPException(413, "The import is over 2 MiB. Try a smaller HTML save or paste the detail text.")
        body.extend(chunk)

    async def receive():
        return {"type": "http.request", "body": bytes(body), "more_body": False}

    return Request(request.scope, receive=receive)


@router.get("/jobs/import", response_class=HTMLResponse)
def import_page():
    return _response()


@router.post("/jobs/import/preview", response_class=HTMLResponse)
async def preview(request: Request):
    limited = await _bounded(request)
    try:
        async with limited.form(max_files=1, max_fields=3, max_part_size=_MAX_INPUT) as form:
            upload = form.get("html")
            source = await upload.read() if isinstance(upload, UploadFile) else b""
            text, url = form.get("text", ""), form.get("url", "")
            if not isinstance(text, str) or not isinstance(url, str):
                raise ValueError("Choose a saved HTML file or paste the visible text and address.")
            listings = parse_import(html=source.decode("utf-8-sig"), text=text.strip(), url=url.strip())
    except UnicodeDecodeError:
        return _response("<p role='alert'>The saved page is not UTF-8. Paste the visible job details instead.</p>", 400)
    except ValueError as exc:
        return _response(f"<p role='alert'>{escape(str(exc))}</p>", 400)
    token = _preview_token(listings)
    items = "".join(
        f"<li><strong>{escape(item.title)}</strong><br>{escape(item.company)}"
        f"{' · ' + escape(item.location) if item.location else ''}"
        f"<br><a href=\"{escape(item.url)}\" rel=\"noreferrer\">Public listing</a></li>"
        for item in listings
    )
    return _response(f"""<section><h2>Preview</h2><p>{len(listings)} listing(s) ready to import.</p>
        <ul>{items}</ul><form method="post" action="/jobs/import/commit">
        <input type="hidden" name="token" value="{token}">
        <button>Import these listings</button></form></section>""")


@router.post("/jobs/import/commit", response_class=HTMLResponse)
async def commit(request: Request):
    limited = await _bounded(request)
    async with limited.form(max_files=0, max_fields=1) as form:
        token = form.get("token", "")
    with _lock:
        pending = _previews.pop(token, None) if isinstance(token, str) else None
    if not pending or monotonic() - pending[0] > _PREVIEW_TTL:
        return _response("<p role='alert'>This preview expired or was already used. Preview the listings again.</p>", 400)
    listings = pending[1]
    saved = _save(listings)
    skipped = len(listings) - saved
    return _response(f"<p role='status'>Imported {saved} listing(s). Skipped {skipped} existing match(es).</p>")
