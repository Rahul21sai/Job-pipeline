"""Owner-approved contact fields and vacancy-specific application handoffs."""
from datetime import datetime, timezone
import json
import re
import unicodedata
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import alert_policy, catalog, market, store
from .connector_setup import _origin as local_owner_origin
from .discover.base import canonical_job_url, employer_identity

def _owner_only(request: Request):
    return local_owner_origin(request)


router = APIRouter(prefix="/api/autofill", dependencies=[Depends(_owner_only)])
SCHEMA = "roletrail.autofill.v1"
PACKET_TTL_MS = 10 * 60 * 1000
FIELD_LIMITS = {
    "first": 100, "last": 100, "full": 200, "email": 254, "phone": 64,
    "linkedin": 254, "github": 254, "portfolio": 254, "city": 100,
}
_SLUG = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}"
_UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
_BOARD_PAGES = {
    "ashby": (
        {"jobs.ashbyhq.com"}, re.compile(rf"/({_SLUG})/({_UUID})(?:/application)?"),
        "/application",
    ),
    "lever": (
        {"jobs.lever.co", "jobs.eu.lever.co"}, re.compile(rf"/({_SLUG})/({_UUID})(?:/apply)?"),
        "/apply",
    ),
    "greenhouse": (
        {"boards.greenhouse.io", "boards.eu.greenhouse.io", "job-boards.greenhouse.io",
         "job-boards.eu.greenhouse.io"},
        re.compile(rf"/({_SLUG})/jobs/([0-9]{{1,25}})"), "",
    ),
}
_PROFILE_LINK = {
    "linkedin": (re.compile(r"(?:[a-z]{2}\.|www\.)?linkedin\.com"),
                 re.compile(r"/in/[a-z0-9_%.-]+/?", re.I | re.ASCII)),
    "github": (re.compile(r"(?:www\.)?github\.com"),
               re.compile(r"/[a-z0-9][a-z0-9-]*/?", re.I | re.ASCII)),
}


class AutofillUnavailable(ValueError):
    def __init__(self, reason, posting_url=""):
        super().__init__(reason)
        self.posting_url = posting_url


def _table_exists(conn, table):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _clean_text(value, limit):
    if not isinstance(value, str):
        return False
    if any(unicodedata.category(ch) in {"Cc", "Cs", "Zl", "Zp"}
           or ch in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
           for ch in value):
        return False
    return len(value.encode("utf-16-le")) // 2 <= limit


def _profile_url(field, value):
    if not market.public_link(value) or re.search(r"[\s\\?#]", value):
        return False
    try:
        parsed = urlsplit(value)
        allowed = parsed.port is None and not parsed.username and not parsed.password
    except ValueError:
        return False
    if not allowed or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", parsed.hostname):
        return False
    if field == "portfolio":
        return True
    host, path = _PROFILE_LINK[field]
    return bool(host.fullmatch(parsed.hostname) and path.fullmatch(parsed.path))


def _valid_value(field, value):
    if not value:
        return True
    if field == "email":
        return bool(re.fullmatch(r"[^\s@<>]+@[^\s@<>.]+(?:\.[^\s@<>.]+)+", value))
    if field == "phone":
        return bool(re.fullmatch(r"\+?[0-9(). -]+", value)
                    and 7 <= len(re.findall(r"[0-9]", value)) <= 18)
    if field in {"linkedin", "github", "portfolio"}:
        return _profile_url(field, value)
    # Require text for names and city, allowing international spelling.
    return any(ch.isalpha() for ch in value)


def get_profile(conn):
    """Return only the approved profile fields, empty until explicitly entered."""
    values = dict.fromkeys(FIELD_LIMITS, "")
    if _table_exists(conn, "autofill_profile"):
        for field, value in conn.execute("SELECT field, value FROM autofill_profile"):
            if field in FIELD_LIMITS and _clean_text(value, FIELD_LIMITS[field]):
                if _valid_value(field, value):
                    values[field] = value
    return values


def update_profile(conn, values):
    """Merge confirmed fields. An empty value clears the stored entry."""
    if not isinstance(values, dict) or not values.keys() <= FIELD_LIMITS.keys():
        raise ValueError("Use the contact fields shown in the candidate profile.")
    validated = {}
    for field, value in values.items():
        if not _clean_text(value, FIELD_LIMITS[field]) or not _valid_value(field, value.strip()):
            raise ValueError("Check the profile fields and try again.")
        validated[field] = value.strip()
    conn.execute("""CREATE TABLE IF NOT EXISTS autofill_profile(
        field TEXT PRIMARY KEY, value TEXT NOT NULL
    )""")
    conn.executemany("DELETE FROM autofill_profile WHERE field=?", (
        (field,) for field, value in validated.items() if not value
    ))
    conn.executemany("""INSERT INTO autofill_profile VALUES (?, ?)
        ON CONFLICT(field) DO UPDATE SET value=excluded.value
    """, ((field, value) for field, value in validated.items() if value))
    return get_profile(conn)


def _board_target(row, url):
    source = row.get("source", "").lower()
    family, _, tenant = source.partition(":")
    if family not in _BOARD_PAGES or not url or not url.isascii() or "#" in url:
        return ""
    hosts, pattern, suffix = _BOARD_PAGES[family]
    original, normalized = urlsplit(url), urlsplit(canonical_job_url(url))
    if original.scheme != "https" or original.netloc.lower() not in hosts or normalized.query:
        return ""
    path = original.path.rstrip("/")
    match = pattern.fullmatch(path)
    if not match or match[1].lower() != tenant:
        return ""
    # A direct board observation must identify the same requisition as the URL.
    target_id = employer_identity(source, url, match[2])
    if target_id != row.get("catalog_id"):
        return ""
    if suffix:
        path = f"/{match[1]}/{match[2]}{suffix}"
    return f"https://{original.netloc.lower()}{path}"


def job_destination(row, now=None):
    """Return the exact supported form URL, a block reason and the manual link."""
    now = now or datetime.now(timezone.utc)
    posting = market.public_link(row.get("url"))
    if catalog._status(row, now.timestamp()) in catalog._INACTIVE:
        return "", "This vacancy is closed or expired. Check the original posting.", posting
    if row.get("identity_review"):
        return "", "This vacancy needs an identity check. Verify it on the original posting.", posting
    if alert_policy.ruled_out(row, catalog._profile, today=now):
        return "", "This vacancy was ruled out by your eligibility review. Check the original posting.", posting
    if not (target := _board_target(row, posting)):
        return "", "A supported employer form could not be verified. Open the posting to continue manually.", posting
    return target, "", posting


def _record_prepared(conn, row, now):
    conn.execute("""CREATE TABLE IF NOT EXISTS autofill_prepared(
        catalog_id TEXT PRIMARY KEY, prepared_at TEXT NOT NULL
    )""")
    # The catalog owner can change after two sources are verified as aliases.
    conn.executemany("DELETE FROM autofill_prepared WHERE catalog_id=?", (
        (alias,) for alias in row["alias_ids"] if alias != row["catalog_id"]
    ))
    conn.execute("""INSERT INTO autofill_prepared VALUES (?, ?)
        ON CONFLICT(catalog_id) DO UPDATE SET prepared_at=excluded.prepared_at
    """, (row["catalog_id"], now.isoformat(timespec="microseconds")))


def prepared_receipt(conn, catalog_job_id):
    """Return the last explicit preparation, including when the ID was an alias."""
    if not _table_exists(conn, "autofill_prepared"):
        return None
    try:
        row = catalog._lookup(conn, catalog_job_id)
    except HTTPException as exc:
        if exc.status_code == 404:
            return None
        raise
    prepared_at = max((
        record[0] for alias in row["alias_ids"]
        if (record := conn.execute(
            "SELECT prepared_at FROM autofill_prepared WHERE catalog_id=?", (alias,)
        ).fetchone())
    ), default=None)
    return {"job": row["catalog_id"], "prepared_at": prepared_at} if prepared_at else None


def prepare_packet(conn, job_id, *, now=None):
    """Build a short-lived packet and record only preparation metadata."""
    now = now or datetime.now(timezone.utc)
    row = catalog._lookup(conn, job_id)
    target, reason, posting = job_destination(row, now)
    if not target:
        raise AutofillUnavailable(reason, posting)
    job = {"id": job_id, "company": row["company"].strip(), "title": row["title"].strip()}
    if not all(value and _clean_text(value, 254) for value in job.values()):
        raise AutofillUnavailable("Check the vacancy details on the original posting.", posting)
    values = get_profile(conn)
    if not any(values.values()):
        raise AutofillUnavailable("Save at least one candidate profile field before preparing autofill.", posting)
    _record_prepared(conn, row, now)
    return {
        "schema": SCHEMA, "target": target, "values": values, "job": job,
        "expires_at": int(now.timestamp() * 1000) + PACKET_TTL_MS,
    }


def _error(status, reason, **fields):
    return JSONResponse({"reason": reason, **fields}, status_code=status)


async def _payload(request, origin, key, limit):
    if request.headers.getlist("origin") != [origin]:
        return None, _error(403, "Open RoleTrail directly to prepare autofill.")
    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if content_type != "application/json":
        return None, _error(415, "Send JSON from the autofill page.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            return None, _error(413, "The autofill request is too large.")
        data.extend(chunk)
    try:
        payload = json.loads(data)
    except (ValueError, RecursionError):
        payload = None
    if not isinstance(payload, dict) or payload.keys() != {key}:
        return None, _error(422, "Check the autofill request and try again.")
    return payload[key], None


@router.get("/profile")
def api_profile():
    with store.session() as conn:
        return {"values": get_profile(conn)}


def _save(values):
    try:
        with store.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            return {"values": update_profile(conn, values)}
    except ValueError as exc:
        return _error(422, str(exc))


@router.post("/profile")
async def api_update_profile(request: Request, origin: str = Depends(_owner_only)):
    values, error = await _payload(request, origin, "values", 8192)
    return error if error is not None else await run_in_threadpool(_save, values)


def _prepare(job):
    if not isinstance(job, str) or not _clean_text(job, 254):
        return _error(422, "Choose a vacancy from the catalog.")
    try:
        with store.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            return prepare_packet(conn, job)
    except AutofillUnavailable as exc:
        return _error(409, str(exc), posting_url=exc.posting_url)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        return _error(404, "Captured posting was not found.")


@router.post("/packet")
async def api_prepare_packet(request: Request, origin: str = Depends(_owner_only)):
    job, error = await _payload(request, origin, "job", 2048)
    return error if error is not None else await run_in_threadpool(_prepare, job)


def _capture_signal(capture):
    """Keep pasted links in research until the owner confirms the employer snapshot."""
    from . import leads
    from urllib.parse import parse_qsl

    if not isinstance(capture, dict) or capture.keys() != {"url", "company", "title"}:
        return _error(422, "Review the job link, employer and role.")
    for key, limit in (("url", 2000), ("company", 200), ("title", 420)):
        if not _clean_text(capture[key], limit) or capture[key].strip().startswith(("=", "+", "-", "@")):
            return _error(422, "Check the job link, employer and role.")
    title, company = capture["title"].strip(), capture["company"].strip()
    raw = market.public_link(capture["url"].strip())
    try:
        parsed = urlsplit(raw)
        query = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
        allowed = (title and parsed.scheme == "https" and parsed.username is None and parsed.port is None
                   and re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}", parsed.hostname or "")
                   and not parsed.hostname.endswith((".local", ".localhost", ".internal"))
                   and not parsed.fragment and len(query) <= 1
                   and all(k.lower() in {"jk", "jobid", "job_id", "gh_jid", "currentjobid"}
                           and re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", v) for k, v in query))
    except ValueError:
        allowed = False
    if not allowed:
        return _error(422, "Enter a title and public HTTPS posting link without tracking or private parameters.")
    url = leads.clean_url(raw)
    with store.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        leads.prepare(conn)
        added = leads.add_signal(conn, kind="opening", title=title, company=company, url=url,
                                 source="Browser capture")
        ident = conn.execute("SELECT id FROM research_signals WHERE url=?", (url,)).fetchone()[0]
    posting = leads._posting(url)
    return {"added": bool(added), "id": ident, "posting_url": posting[0] if posting else "",
            "posting_id": posting[2] if posting else ""}


@router.post("/capture")
async def api_capture(request: Request, origin: str = Depends(_owner_only)):
    from . import config

    if config.hosted() or request.headers.getlist("x-roletrail") != ["local"]:
        raise HTTPException(403, "Use the local RoleTrail workspace.")
    capture, error = await _payload(request, origin, "capture", 16_384)
    return error if error is not None else await run_in_threadpool(_capture_signal, capture)
