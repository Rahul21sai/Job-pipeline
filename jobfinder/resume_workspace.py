"""Private, versioned preparation for a captured vacancy. All operations are offline."""

from __future__ import annotations

import hashlib
import io
import json
import re
import unicodedata
from datetime import datetime, timezone
from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path

import reportlab
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pypdf import PdfReader
from pypdf.errors import PyPdfError
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from starlette.concurrency import run_in_threadpool

from . import catalog, leads, scoring, store
from .workspace_ui import workspace


def _local(request: Request):
    host = request.url.hostname or ""
    try:
        if (request.client and ip_address(request.client.host).is_loopback
                and (host == "localhost" or ip_address(host).is_loopback)):
            return
    except ValueError:
        pass
    raise HTTPException(403, "Open the résumé workspace on this computer.")


router = APIRouter(dependencies=[Depends(_local)])
_UI = Path(__file__).with_name("ui")
_BULLET = re.compile(r"^(?:[-*•‣▪◦]|\d+[.)])\s")
_MAX_BYTES = 512 * 1024
_TABLE = """
CREATE TABLE IF NOT EXISTS resume_versions (
    id INTEGER PRIMARY KEY, job_key TEXT NOT NULL, parent_id INTEGER REFERENCES resume_versions(id),
    request_hash TEXT NOT NULL UNIQUE, source_json TEXT NOT NULL, master TEXT NOT NULL,
    jd TEXT NOT NULL, draft TEXT NOT NULL, terms_json TEXT NOT NULL,
    created_at TEXT NOT NULL, approved_at TEXT
)"""


class Prepare(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    job: str = Field(min_length=1, max_length=512)
    base_id: int | None = Field(default=None, ge=1, le=2**63-1)
    master: str = Field(min_length=1, max_length=45_000)
    jd: str = Field(min_length=1, max_length=65_000)
    draft: str | None = Field(default=None, min_length=1, max_length=45_000)


class Approval(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    reviewed: bool


async def _read(request, model):
    await leads.local_action(request)
    if not request.headers.get("origin"):
        raise HTTPException(403, "Review this change in the local résumé workspace.")
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "Submit a JSON document.")
    data = bytearray()
    async for chunk in request.stream():
        if len(chunk) + len(data) > _MAX_BYTES:
            raise HTTPException(413, "This résumé or job description exceeds the input limit.")
        data.extend(chunk)
    try:
        return model.model_validate_json(data)
    except ValidationError:
        raise HTTPException(422, "Check the inputs and their size. Master and draft allow 45,000 characters, and the job description allows 65,000.") from None


def _schema(conn):
    conn.execute(_TABLE)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_resume_job ON resume_versions(job_key,id)")


def _text(value, label):
    value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not value or any(
        unicodedata.category(ch) in {"Cc", "Cs"} and ch not in "\n\t" for ch in value
    ):
        raise HTTPException(422, f"Enter readable plain text for {label}.")
    return value


def _snapshot(row):
    return {key: row.get(key) or "" for key in (
        "catalog_id", "company", "title", "location", "source", "url", "req_id",
        "description", "description_is_summary", "requirements", "last_seen",
    )}


def _source_jd(source):
    sections = (str(source["description"]), str(source["requirements"]))
    return "\n\n".join(dict.fromkeys(text.strip() for text in sections if text.strip()))


def _history(conn, job):
    keys = set(job.get("alias_ids") or ()) | {job["catalog_id"]}
    # Identity resolution can make an older job key an alias after the first draft.
    return conn.execute("""
        SELECT id, job_key, created_at, approved_at
        FROM resume_versions WHERE job_key IN (SELECT value FROM json_each(?))
        ORDER BY id DESC
    """, (json.dumps(sorted(keys)),)).fetchall()


def _get(conn, version):
    if not 0 < version < 2**63:
        raise HTTPException(404, "Résumé version not found.")
    row = conn.execute("SELECT * FROM resume_versions WHERE id=?", (version,)).fetchone()
    if row is None:
        raise HTTPException(404, "Résumé version not found.")
    return row


def _suggest(master, terms):
    """Keep employment and section context. Select bullets only when the JD provides a signal."""
    lines = master.splitlines()
    bullets = [line for line in lines if _BULLET.match(line.strip())]
    relevant = {line for line in bullets if catalog._skills(line, tuple(terms))}
    if not relevant:
        return master
    return "\n".join(line for line in lines if line not in bullets or line in relevant).strip()


def _validate_selection(master, draft):
    """A draft can remove whole bullets. Preserve statement wording and the order of employers."""
    retained = iter(line.strip() for line in draft.splitlines() if line.strip())
    current = next(retained, None)
    for line in (line.strip() for line in master.splitlines() if line.strip()):
        if line == current:
            current = next(retained, None)
        elif not _BULLET.match(line):
            raise HTTPException(422, "Keep names, headings, dates and non-bullet lines in their original order. Edit the master to correct facts.")
    if current is not None:
        raise HTTPException(422, "Select whole bullet lines from the master in their original order. Add verified facts to the master first.")


@lru_cache(maxsize=1)
def _fonts():
    folder = Path(reportlab.__file__).parent / "fonts"
    regular = TTFont("RoleTrailVera", str(folder / "Vera.ttf"))
    bold = TTFont("RoleTrailVeraBold", str(folder / "VeraBd.ttf"))
    for font in (regular, bold):
        pdfmetrics.registerFont(font)
    return regular, bold


def _layout(text):
    """Measure with the exact export font. Rejected layouts never produce a clipped PDF."""
    regular, bold = _fonts()
    width, height = A4
    margin = 46
    available = width - 2 * margin
    y = height - margin - 15
    rows = []
    for i, line in enumerate(text.splitlines()):
        if not line.strip():
            y -= 6
            continue
        font, size = (bold, 16) if i == 0 else (regular, 10.5)
        words = line.split()
        unsupported = next((ord(c) for word in words for c in word
                            if not font.face.charToGlyph.get(ord(c))), None)
        if unsupported is not None:
            return [], f"The PDF font lacks U+{unsupported:04X}. The UTF-8 text download preserves the original text."
        wrapped = ""
        for word in words:
            if pdfmetrics.stringWidth(word, font.fontName, size) > available:
                return [], "One word or URL exceeds the page width. Shorten it in the master or use the text download."
            candidate = f"{wrapped} {word}" if wrapped else word
            if pdfmetrics.stringWidth(candidate, font.fontName, size) > available:
                rows.append((font.fontName, size, margin, y, wrapped))
                y -= size + 4
                wrapped = word
            else:
                wrapped = candidate
        rows.append((font.fontName, size, margin, y, wrapped))
        y -= size + (8 if i == 0 else 4)
        if y + size < margin:
            return [], "This version exceeds one page. Remove lower-priority bullets or use the text download."
    return rows, ""


def _pdf(rows):
    buffer = io.BytesIO()
    doc = canvas.Canvas(buffer, pagesize=A4, invariant=1)
    doc.setTitle("Résumé")
    for face, size, x, y, line in rows:
        doc.setFont(face, size)
        doc.drawString(x, y, line)
    doc.showPage()
    doc.save()
    return buffer.getvalue()


def _reviewed_pdf(draft):
    """Render the actual export and verify its words survive extraction in draft order."""
    rows, problem = _layout(draft)
    if problem:
        return b"", problem
    content = _pdf(rows)
    try:
        pages = PdfReader(io.BytesIO(content)).pages
        if len(pages) != 1:
            return b"", "The exported PDF must contain exactly one page. Use the UTF-8 text download."
        extracted = pages[0].extract_text() or ""
    except (PyPdfError, ValueError, KeyError, OSError):
        return b"", "The exported PDF could not be read. Use the UTF-8 text download."
    # Wrapping and layout whitespace do not change words, punctuation or their order.
    if extracted.split() != draft.split():
        return b"", "The exported PDF did not preserve every word in draft order. Use the UTF-8 text download."
    return content, ""


def _metrics(row):
    terms = json.loads(row["terms_json"])
    before, before_hits, _ = scoring.ats_coverage(row["master"], terms)
    after, hits, missing = scoring.ats_coverage(row["draft"], terms)
    lines = row["draft"].splitlines()
    evidence = {word: next((i for i, line in enumerate(lines, start=1)
                            if scoring.ats_coverage(line, [word])[1]), None) for word in hits}
    _, problem = _reviewed_pdf(row["draft"])
    return {
        "terms": terms, "before": before if terms else None, "after": after if terms else None,
        "before_count": len(before_hits), "after_count": len(hits), "missing": missing,
        "evidence": evidence, "pdf_problem": problem,
    }


def _version(row):
    return {**{key: row[key] for key in ("id", "created_at", "approved_at", "master", "jd", "draft")},
            "source": json.loads(row["source_json"]), **_metrics(row)}


def _job_state(conn, job_id):
    job = catalog._lookup(conn, job_id)
    history = _history(conn, job)
    return {
        "job": _snapshot(job), "default_jd": _source_jd(_snapshot(job)),
        "latest": _version(_get(conn, history[0]["id"])) if history else None,
        "history": [dict(entry) for entry in history],
    }


def _prepare(payload):
    master = _text(payload.master, "the master résumé")
    jd = _text(payload.jd, "the job description")
    terms = catalog._skills(jd)
    draft = _suggest(master, terms) if payload.draft is None else _text(payload.draft, "the draft")
    _validate_selection(master, draft)
    with store.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _schema(conn)
        job = catalog._lookup(conn, payload.job)
        history = _history(conn, job)
        # Request identity is stable for retries, including response loss after an alias merge.
        digest = hashlib.sha256(json.dumps(
            [payload.job, payload.base_id, master, jd, draft], ensure_ascii=False
        ).encode()).hexdigest()
        prior = conn.execute("SELECT id FROM resume_versions WHERE request_hash=?", (digest,)).fetchone()
        if prior:
            return _version(_get(conn, prior["id"]))
        if payload.base_id != (history[0]["id"] if history else None):
            raise HTTPException(409, "Another version was saved. Reload to review it before saving changes.")
        if history:
            previous = _get(conn, history[0]["id"])
            if (master, jd, draft) == (previous["master"], previous["jd"], previous["draft"]):
                return _version(previous)
        version = conn.execute("""
            INSERT INTO resume_versions(job_key,parent_id,request_hash,source_json,master,jd,draft,
                                        terms_json,created_at) VALUES (?,?,?,?,?,?,?,?,?)
        """, (job["catalog_id"], payload.base_id, digest, json.dumps(_snapshot(job)), master, jd,
              draft, json.dumps(terms), datetime.now(timezone.utc).isoformat())).lastrowid
        return _version(_get(conn, version))


@router.post("/api/resume/versions")
async def prepare(request: Request):
    payload = await _read(request, Prepare)
    return await run_in_threadpool(_prepare, payload)


def _approve(version, reviewed):
    if not reviewed:
        raise HTTPException(422, "Confirm that you reviewed this exact résumé version.")
    with store.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _schema(conn)
        row = _get(conn, version)
        job = catalog._lookup(conn, row["job_key"])
        latest = _history(conn, job)[0]["id"]
        if latest != version:
            raise HTTPException(409, "A newer draft is available. Review that version before approving.")
        if not row["approved_at"]:
            conn.execute("UPDATE resume_versions SET approved_at=? WHERE id=?",
                         (datetime.now(timezone.utc).isoformat(), version))
        return _version(_get(conn, version))


@router.post("/api/resume/versions/{version}/approve")
async def approve(version: int, request: Request):
    payload = await _read(request, Approval)
    return await run_in_threadpool(_approve, version, payload.reviewed)


@router.get("/api/resume/versions/{version}/download/{kind}")
def download(version: int, kind: str):
    with store.session() as conn:
        _schema(conn)
        row = _get(conn, version)
    if not row["approved_at"]:
        raise HTTPException(409, "Review and approve this exact version before downloading.")
    if kind == "pdf":
        content, problem = _reviewed_pdf(row["draft"])
        if problem:
            raise HTTPException(422, problem)
        mime = "application/pdf"
    elif kind == "txt":
        content, mime = row["draft"].encode(), "text/plain; charset=utf-8"
    else:
        raise HTTPException(404, "Choose PDF or UTF-8 text.")
    return Response(content, media_type=mime,
                    headers={"Content-Disposition": f'attachment; filename="resume-{version}.{kind}"'})


@router.get("/api/resume/master")
def recent_master():
    with store.session() as conn:
        _schema(conn)
        row = conn.execute("SELECT master FROM resume_versions ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        raise HTTPException(404, "There is no saved master résumé yet.")
    return {"master": row["master"]}


@router.get("/api/resume/versions/{version}")
def read_version(version: int):
    with store.session() as conn:
        _schema(conn)
        return _version(_get(conn, version))


@router.get("/resume", response_class=HTMLResponse)
def page(job: str | None = None):
    with store.session() as conn:
        _schema(conn)
        if job:
            state = _job_state(conn, job)
        else:
            recent = conn.execute("""SELECT id,job_key,source_json,created_at,approved_at
                                      FROM resume_versions ORDER BY id DESC LIMIT 30""")
            state = {"recent": [{key: row[key] for key in ("id", "job_key", "created_at", "approved_at")}
                                | {"source": json.loads(row["source_json"])} for row in recent]}
    html = workspace((_UI / "resume_workspace.html").read_text(encoding="utf-8"), "resume")
    html = html.replace("/* STYLE */", (_UI / "resume_workspace.css").read_text(encoding="utf-8"))
    html = html.replace("/* SCRIPT */", (_UI / "resume_workspace.js").read_text(encoding="utf-8"))
    # JSON data is never interpolated into executable JavaScript or HTML fragments.
    return html.replace("<!-- STATE -->", json.dumps(state).replace("<", r"\u003c"))
