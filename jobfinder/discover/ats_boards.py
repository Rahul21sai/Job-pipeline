"""Public ATS board endpoints: Greenhouse, Lever, Ashby.

These are public JSON interfaces. Respect each source's terms and rate limits.

JPMorgan, Goldman Sachs, Visa and Apple are covered by separate adapters.
"""
from __future__ import annotations

import json
import math
import re
from datetime import date, datetime

from . import board_registry
from .base import JobPosting, fetch, html_to_text

GREENHOUSE_URL = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs"
LEVER_URL = "https://api.lever.co/v0/postings/{token}?mode=json"
ASHBY_URL = ("https://api.ashbyhq.com/posting-api/job-board/{token}"
             "?includeCompensation=true")


class BoardError(RuntimeError):
    pass


class UnsupportedBoard(BoardError):
    """A retired board or a known employer identity mismatch."""


def _company(kind: str, token: str, company: str | None) -> str:
    name, reason = board_registry.board_info(kind, token)
    if reason:
        raise UnsupportedBoard(reason)
    return company or name


def _json(url: str):
    try:
        return json.loads(fetch(url))
    except json.JSONDecodeError as exc:
        raise BoardError(f"{url} did not return JSON") from exc


def _jobs(payload, board: str, key: str | None = None) -> list[dict]:
    if key is not None:
        payload = payload.get(key) if isinstance(payload, dict) else None
    if not isinstance(payload, list) or any(not isinstance(job, dict) for job in payload):
        raise BoardError(f"{board} did not return a list of job records")
    return payload


def _description(*parts: str | None) -> tuple[str, bool]:
    """Preserve section boundaries. Incomplete descriptions require review."""
    limit = 12_000
    sections = []
    length = 0
    incomplete = False
    for raw in parts:
        if raw is None:
            continue
        if not isinstance(raw, str):
            incomplete = True
            continue
        # Greenhouse returns HTML-escaped HTML, Lever returns HTML.
        text = raw.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
        section = html_to_text(text, limit=limit + 1)
        if section:
            length += len(section) + (2 if sections else 0)
            sections.append(section)
            if length > limit:
                incomplete = True
                break
    return "\n\n".join(sections)[:limit], incomplete


def _lever_description(job: dict) -> tuple[str, bool]:
    """Lever supplies the introduction, named lists and closing text separately."""
    parts = [job.get("descriptionPlain") or job.get("description")]
    sections = job.get("lists")
    malformed = sections is not None and not isinstance(sections, list)
    for section in sections if isinstance(sections, list) else ():
        if not isinstance(section, dict) or not isinstance(section.get("content"), str):
            malformed = True
            continue
        parts.extend((section.get("text"), section["content"]))
    parts.append(job.get("additionalPlain") or job.get("additional"))
    description, incomplete = _description(*parts)
    return description, malformed or incomplete


def timestamp(value):
    """Convert only zoned employer timestamps to Unix seconds."""
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return int(t.timestamp()) if t.tzinfo is not None else None
    except (ValueError, OSError, OverflowError):
        return None


def _iso_day(value):
    try:
        day = str(value)[:10]
        return date.fromisoformat(day).isoformat() if len(day) == 10 else ""
    except ValueError:
        return ""


def _requisition(value):
    """Some boards publish a placeholder such as "See Opening ID" in this field."""
    text = " ".join(str(value or "").split())
    return text if re.search(r"\d", text) and len(text) <= 60 else ""


def _annual_floor(comp):
    """Lowest published salary across all annual tiers in a single currency."""
    if not isinstance(comp, dict):
        return None, ""
    tiers = comp.get("compensationTiers")
    if tiers is None or tiers == []:
        tiers = [{"components": comp.get("summaryComponents")}]
    if not isinstance(tiers, list):
        return None, ""
    floors, units = [], set()
    for tier in tiers:
        items = tier.get("components") if isinstance(tier, dict) else None
        if not isinstance(items, list):
            return None, ""
        salary = [r for r in items if isinstance(r, dict) and r.get("compensationType") == "Salary"]
        if not salary:
            return None, ""
        for item in salary:
            amount, unit = item.get("minValue"), item.get("currencyCode")
            if (type(amount) not in (float, int) or not math.isfinite(amount) or amount <= 0
                or not isinstance(unit, str) or not re.fullmatch("[A-Z]{3}", unit)
                or item.get("interval") != "1 YEAR"):
                return None, ""
            floors.append(amount)
            units.add(unit)
    return (min(floors), units.pop()) if len(units) == 1 else (None, "")


def _greenhouse_link(token, job):
    """Resolve known HTTP-only feed fields to verified HTTPS job destinations."""
    listing = job.get("absolute_url") or ""
    if token == "block" and listing.startswith("http://block.xyz/careers/jobs/"):
        return "https:" + listing[5:]
    ident = str(job.get("id") or "")
    if re.fullmatch(r"[1-9][0-9]*", ident):
        if token == "circleci" and listing == f"http://www.circleci.com/careers/jobs/{ident}/?gh_jid={ident}":
            return f"https://circleci.com/careers/jobs/{ident}/?gh_jid={ident}"
        if token == "squarespace" and listing == f"http://www.squarespace.com/about/careers?gh_jid={ident}":
            return f"https://job-boards.greenhouse.io/embed/job_app?for=squarespace&token={ident}"
    return listing


def _greenhouse_department(token, job, description=""):
    """Only consume reviewed, single-valued fields from the named tenant."""
    metadata = job.get("metadata")
    if token not in ("block", "deliveroo", "ocadogroup") or not isinstance(metadata, list):
        return ""

    def field(identifier, name):
        rows = [m for m in metadata if isinstance(m, dict)
                and (m.get("id") == identifier or m.get("name") == name)]
        if len(rows) != 1:
            return ""
        row = rows[0]
        value = row.get("value")
        if (row.get("id") != identifier or row.get("name") != name
                or row.get("value_type") != "single_select"
                or not isinstance(value, str) or len(value) > 150):
            return ""
        return value.strip()

    if token == "block":
        return field(5039617008, "Business Unit")
    if token == "ocadogroup":
        # Job family alone cannot distinguish Ocado Technology from other
        # divisions that also hire software and data engineers.
        if re.search(r"\b(?:We are Ocado Technology|(?:stream at|area of) Ocado Technology|"
                     r"Ocado Technology (?:builds the systems|is building|is changing))\b",
                     " ".join(description.split()), re.I):
            return "Ocado Technology"
        return field(6609916101, "Job Family")
    # This board also carries Wolt positions.
    if field(40636812, "Umbrella Corp:") == "Deliveroo":
        return field(174556, "Job Family")
    return ""


def greenhouse(token: str, company: str | None = None,
               with_content: bool = False, *, get_json=None) -> list[JobPosting]:
    """Postings from a Greenhouse board.

    with_content=False by default. Adding ?content=true returns the full JD HTML
    for every posting, which across ~20 boards means 7,000 descriptions, a
    three-minute fetch and a 48MB database — to score a list where all that is
    needed is the title and location. `jf apply` re-fetches the full JD from the
    posting URL for the one job actually being applied to.
    """
    company = _company("greenhouse", token, company)
    url = GREENHOUSE_URL.format(token=token)
    if with_content or token == "ocadogroup":
        url += "?content=true"
    payload = (get_json or _json)(url)
    out: list[JobPosting] = []
    for job in _jobs(payload, "Greenhouse", "jobs"):
        if token == "deliveroo" and isinstance(job.get("metadata"), list) and any(
                isinstance(m, dict) and m.get("id") == 40636812 and m.get("name") == "Umbrella Corp:"
                and m.get("value") != "Deliveroo" for m in job["metadata"]):
            continue
        location = (job.get("location") or {}).get("name", "")
        description, incomplete = _description(job.get("content"))
        department = _greenhouse_department(token, job, description)
        if token == "ocadogroup" and not with_content:
            description, incomplete = "", True
        out.append(JobPosting(
            source=f"greenhouse:{token}",
            board_posting_id=str(job.get("id") or ""),
            company=company,
            title=job.get("title", ""),
            location=location,
            url=_greenhouse_link(token, job),
            department=department,
            description=description, description_is_summary=incomplete,
            posted_at=_iso_day(job.get("updated_at")),
            first_published=_iso_day(job.get("first_published")),
            source_expires_at=timestamp(job.get("application_deadline")),
            requisition_id=_requisition(job.get("requisition_id")),
        ))
    return out


def lever(token: str, company: str | None = None, *, get_json=None) -> list[JobPosting]:
    company = _company("lever", token, company)
    payload = (get_json or _json)(LEVER_URL.format(token=token))
    out: list[JobPosting] = []
    for job in _jobs(payload, "Lever"):
        categories = job.get("categories") or {}
        department = categories.get("department")
        description, incomplete = _lever_description(job)
        out.append(JobPosting(
            source=f"lever:{token}",
            board_posting_id=str(job.get("id") or ""),
            company=company,
            title=job.get("text", ""),
            location=categories.get("location", ""),
            employment_type=categories.get("commitment") or "",
            department=department.strip() if isinstance(department, str) and len(department) <= 150 else "",
            workplace_type=job.get("workplaceType") or "",
            url=job.get("hostedUrl", ""),
            description=description, description_is_summary=incomplete,
        ))
    return out


def ashby(token: str, company: str | None = None, *, get_json=None) -> list[JobPosting]:
    company = _company("ashby", token, company)
    payload = (get_json or _json)(ASHBY_URL.format(token=token))
    out: list[JobPosting] = []
    for job in _jobs(payload, "Ashby", "jobs"):
        if job.get("isListed") is False:
            continue
        low, currency = _annual_floor(job.get("compensation"))
        loc = job.get("location") or ""
        workplace = job.get("workplaceType")
        description, incomplete = _description(job.get("descriptionPlain") or job.get("descriptionHtml"))
        out.append(JobPosting(
            source=f"ashby:{token}",
            board_posting_id=str(job.get("id") or ""),
            company=company,
            title=job.get("title", ""),
            location=loc,
            employment_type=job.get("employmentType") or "",
            workplace_type=workplace if workplace in ("Remote", "Hybrid", "OnSite") else "",
            annual_base_min=low, annual_base_currency=currency,
            url=job.get("jobUrl", ""),
            description=description, description_is_summary=incomplete,
            posted_at=_iso_day(job.get("publishedAt")),
        ))
    return out


BOARD_KINDS = ("greenhouse", "lever", "ashby")


def adapter(kind: str):
    """Resolve a board adapter by name at call time.

    Deliberately not a dict of function objects: a dict captured at import time
    freezes the references, which makes the adapters unpatchable in tests and
    silently ignores any later override.
    """
    if kind not in BOARD_KINDS:
        return None
    return globals().get(kind)


def probe(kind: str, token: str) -> tuple[bool, str]:
    """Check whether a board token is real, without ingesting anything."""
    fn = adapter(kind)
    if fn is None:
        return False, f"unknown board type {kind!r}"
    try:
        postings = fn(token)
    except Exception as exc:  # noqa: BLE001 - reported, not raised
        return False, f"{type(exc).__name__}: {exc}"
    return True, f"{len(postings)} posting(s)"
