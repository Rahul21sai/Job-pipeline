"""Private, versioned preparation for a captured vacancy. All operations are offline."""

from __future__ import annotations

import hashlib
import io
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from time import time

import reportlab
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PyPdfError
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from starlette.concurrency import run_in_threadpool

from . import alert_policy, catalog, leads, pdfmeta, scoring, store
from .hosted_access import is_hosted, require_owner
from .workspace_ui import workspace


def _local(request: Request):
    require_owner(request)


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
        "employment_type", "workplace_type",
    )}


def _source_jd(source):
    sections = (str(source["description"]), str(source["requirements"]))
    return "\n\n".join(dict.fromkeys(text.strip() for text in sections if text.strip()))


def _posting_evidence(snapshot):
    """Compare captured terms separately from the applicant's manually edited JD.

    Observation timestamps and verified URL aliases can change on a routine scan.
    A material change to the role or its requirements needs a fresh review.
    """
    fields = ("company", "title", "location", "employment_type", "workplace_type")
    return tuple(" ".join(str(snapshot.get(key) or "").split()) for key in fields) + (
        " ".join(_source_jd(_snapshot(snapshot)).split()),
        bool(snapshot.get("description_is_summary")),
    )


def posting_changed(row, version):
    """Check the current catalog row against a full saved résumé version."""
    return _posting_evidence(row) != _posting_evidence(json.loads(version["source_json"]))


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
    groups = []
    group = None
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        if not _BULLET.match(line.strip()):
            group = None
            continue
        if group is None:
            group = []
            groups.append(group)
        group.append(i)
    vocabulary = tuple(terms)
    hits = {i for group in groups for i in group if catalog._skills(lines[i], vocabulary)}
    if not hits:
        return master
    # Headings must stay in the draft. Retain a supporting fact for every
    # role or project even if only another section contains matching terms.
    omit = set()
    for group in groups:
        selected = hits.intersection(group) or {group[0]}
        omit.update(i for i in group if i not in selected)
    return "\n".join(line for i, line in enumerate(lines) if i not in omit).strip()


def _validate_selection(master, draft):
    """A draft can remove whole bullets. Preserve statement wording and the order of employers."""
    retained = iter(line.strip() for line in draft.splitlines() if line.strip())
    current = next(retained, None)
    choices = []
    for number, raw in enumerate(master.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        if _BULLET.match(line):
            choices.append({"line": number, "included": line == current})
        if line == current:
            current = next(retained, None)
        elif not _BULLET.match(line):
            raise HTTPException(422, "Keep names, headings, dates and non-bullet lines in their original order. Edit the master to correct facts.")
    if current is not None:
        raise HTTPException(422, "Select whole bullet lines from the master in their original order. Add verified facts to the master first.")
    return choices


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


@dataclass(frozen=True)
class PDFReview:
    problem: str = ""
    content: bytes = b""
    readback: str = ""
    keywords: tuple[str, ...] = ()


def _review_export(row):
    """Read the final PDF, including its document properties, before sharing any results."""
    draft = row["draft"]
    rows, problem = _layout(draft)
    if problem:
        return PDFReview(problem)

    # New versions freeze the candidate terms with the captured posting. Older approved
    # versions must keep their original bytes, including the absence of any added tags.
    candidates = json.loads(row["source_json"]).get("pdf_keywords", [])
    keywords = pdfmeta.body_keywords(pdfmeta.body_keywords(candidates, row["jd"]), draft)
    try:
        content = _pdf(rows)
        reader = PdfReader(io.BytesIO(content))
        if keywords:
            writer = PdfWriter(clone_from=reader)
            writer.add_metadata({"/Keywords": ", ".join(keywords)})
            buffer = io.BytesIO()
            writer.write(buffer)
            content = buffer.getvalue()
            reader = PdfReader(io.BytesIO(content))
        if len(reader.pages) != 1:
            return PDFReview("The exported PDF must contain exactly one page. Use the UTF-8 text download.")
        extracted = reader.pages[0].extract_text() or ""
        embedded = (reader.metadata or {}).get("/Keywords") or ""
    except (PyPdfError, ValueError, KeyError, OSError):
        return PDFReview("The exported PDF could not be read. Use the UTF-8 text download.")
    if extracted.split() != draft.split():
        return PDFReview("The exported PDF did not preserve every word in draft order. Use the UTF-8 text download.")
    if embedded != ", ".join(keywords) or pdfmeta.body_keywords(keywords, extracted) != keywords:
        return PDFReview("The PDF keywords could not be verified against its visible text. Use the UTF-8 text download.")
    return PDFReview(content=content, readback=extracted, keywords=tuple(keywords))


def version_pdf(row):
    """Serve the same reviewed artifact to downloads, autofill and application email."""
    export = _review_export(row)
    return export.content, export.problem


def _metrics(row):
    terms = json.loads(row["terms_json"])
    before, before_hits, _ = scoring.ats_coverage(row["master"], terms)
    after, hits, missing = scoring.ats_coverage(row["draft"], terms)
    lines = row["draft"].splitlines()
    evidence = {word: next((i for i, line in enumerate(lines, start=1)
                            if scoring.ats_coverage(line, [word])[1]), None) for word in hits}
    export = _review_export(row)
    return {
        "terms": terms, "before": before if terms else None, "after": after if terms else None,
        "before_count": len(before_hits), "after_count": len(hits), "missing": missing,
        "evidence": evidence, "pdf_problem": export.problem,
        "pdf_keywords": list(export.keywords), "pdf_text": export.readback,
    }


def _version(row):
    snapshot = json.loads(row["source_json"])
    return {
        **{key: row[key] for key in ("id", "created_at", "approved_at", "master", "jd", "draft")},
        "source": _snapshot(snapshot), "legacy_pdf": "pdf_keywords" not in snapshot,
        "choices": _validate_selection(row["master"], row["draft"]), **_metrics(row),
    }


def _job_state(conn, job_id):
    job = catalog._lookup(conn, job_id)
    history = _history(conn, job)
    snapshot = _snapshot(job)
    latest = _get(conn, history[0]["id"]) if history else None
    return {
        "job": snapshot, "default_jd": _source_jd(snapshot),
        "posting_changed": latest is not None and posting_changed(snapshot, latest),
        "latest": _version(latest) if latest is not None else None,
        "history": [dict(entry) for entry in history],
        "has_master": bool(history) or conn.execute("SELECT 1 FROM resume_versions LIMIT 1").fetchone() is not None,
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
        snapshot = _snapshot(job)
        snapshot["pdf_keywords"] = pdfmeta.body_keywords(terms, draft)
        if history:
            previous = _get(conn, history[0]["id"])
            if ((master, jd, draft) == (previous["master"], previous["jd"], previous["draft"])
                    and (not snapshot["pdf_keywords"] or "pdf_keywords" in json.loads(previous["source_json"]))
                    and not posting_changed(snapshot, previous)):
                return _version(previous)
        version = conn.execute("""
            INSERT INTO resume_versions(job_key,parent_id,request_hash,source_json,master,jd,draft,
                                        terms_json,created_at) VALUES (?,?,?,?,?,?,?,?,?)
        """, (job["catalog_id"], payload.base_id, digest, json.dumps(snapshot), master, jd,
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
        if posting_changed(job, row):
            raise HTTPException(409, "The posting changed. Review the current details and save a new version before approval.")
        if not row["approved_at"]:
            status = catalog._status(job, time())
            if status in catalog._INACTIVE:
                reason = "no longer listed" if status == "delisted" else status
                raise HTTPException(409, f"This job is {reason}. The draft is kept. "
                                         "Confirm with the employer and run a new scan before approving.")
            if alert_policy.ruled_out(job, catalog._profile):
                raise HTTPException(409, "The posting is outside your current eligibility criteria. "
                                         "Check the employer details and recheck the saved job.")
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
        content, problem = version_pdf(row)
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
            state = {"recent": []}
            for row in recent:
                source = json.loads(row["source_json"])
                state["recent"].append({
                    **{key: row[key] for key in ("id", "job_key", "created_at", "approved_at")},
                    "source": {key: source.get(key) for key in ("title", "company")},
                })
    html = workspace((_UI / "resume_workspace.html").read_text(encoding="utf-8"), "resume")
    if is_hosted():
        html = html.replace("saved privately on this computer", "saved in your private workspace")
    html = html.replace("/* STYLE */", (_UI / "resume_workspace.css").read_text(encoding="utf-8"))
    html = html.replace("/* SCRIPT */", (_UI / "resume_workspace.js").read_text(encoding="utf-8"))
    # JSON data is never interpolated into executable JavaScript or HTML fragments.
    return html.replace("<!-- STATE -->", json.dumps(state).replace("<", r"\u003c"))
