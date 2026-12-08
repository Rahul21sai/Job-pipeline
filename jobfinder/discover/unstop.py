"""Unstop public opportunity API — the cleanest India-native source, legally.

**Why this one is unambiguous.** Unstop's `robots.txt` does two things no other
India job board does: it sets `Allow: /api/public/*`, naming the exact endpoint
below as open, and it explicitly whitelists `anthropic-ai` and `Claude-Web` as
permitted user-agents. That is about as close to written consent as exists in
this space, and it is why Unstop is in while Naukri (which sets `Disallow: /`
specifically for `claudebot`, `Claude-User` and `Claude-SearchBot`) and
Instahyre (whose ToS forbids exactly this, permissive robots.txt
notwithstanding) are both out. Recording the reason here so it survives: a
future reader must not "tidy up" this module alongside the refused sources.

    GET https://unstop.com/api/public/opportunity/search-result
        ?opportunity=jobs&per_page=50&searchTerm={term}

**The payload is double-nested.** Jobs are at `payload["data"]["data"]`, not
`payload["data"]` — the outer `data` is a Laravel paginator envelope carrying
`current_page`, `total`, `last_page` and friends. A missing level at either
depth raises BoardError rather than returning `[]`: a 200 with nothing in it is
a changed contract, not a healthy empty board, and reading it as success
silently shrinks coverage with no error anywhere.

`total` caps at 10000 regardless of the real hit count, so it is reported, not
trusted as a pagination bound.

Unlike Workday, Unstop returns the **full job description inline** in `details`,
so the eligibility gate can read the qualifications block without a second
request per requisition.
"""
from __future__ import annotations

import json
import urllib.parse

from .base import JobPosting, fetch, html_to_text

SEARCH_URL = "https://unstop.com/api/public/opportunity/search-result"
SITE = "https://unstop.com"


class BoardError(RuntimeError):
    pass


def _unwrap(payload) -> list:
    """Dig `payload["data"]["data"]` out, or say why it is not there."""
    if not isinstance(payload, dict) or "data" not in payload:
        raise BoardError(
            "Unstop response carried no top-level 'data' key "
            f"(keys: {sorted(payload)[:8] if isinstance(payload, dict) else type(payload).__name__}). "
            "Treated as no data, not as an empty board."
        )
    envelope = payload["data"]
    if not isinstance(envelope, dict) or "data" not in envelope:
        raise BoardError(
            "Unstop response carried no nested 'data' key — jobs live at "
            "payload['data']['data'], inside the paginator envelope "
            f"(envelope keys: {sorted(envelope)[:8] if isinstance(envelope, dict) else type(envelope).__name__})."
        )
    jobs = envelope["data"]
    if not isinstance(jobs, list):
        raise BoardError(
            f"Unstop payload['data']['data'] was {type(jobs).__name__}, "
            "expected a list of opportunities."
        )
    return jobs


def _names(raw) -> str:
    """Join a locations value that may be a string, or a list of either strings
    or `{name: ...}` / `{city: ...}` objects."""
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, list):
        parts = []
        for item in raw:
            if isinstance(item, dict):
                parts.append(str(item.get("name") or item.get("city")
                                  or item.get("location") or "").strip())
            elif item:
                parts.append(str(item).strip())
        return ", ".join(p for p in parts if p)
    return ""


def _location(job: dict, detail: dict) -> str:
    """Resolve a location from the several places Unstop puts one.

    Checked in order of specificity. Most listings are `type: "wfh"` with every
    location field empty, so the work-mode field is the honest last resort —
    "Remote" is Unstop's own answer, not an inference about where the role sits.
    """
    for candidate in (detail.get("location"),      # singular, older shape
                      detail.get("locations"),
                      job.get("locations")):
        text = _names(candidate)
        if text:
            return text

    address = job.get("address_with_country_logo") or {}
    if isinstance(address, dict):
        text = ", ".join(str(address.get(k) or "").strip()
                         for k in ("city", "state", "country"))
        text = ", ".join(p for p in (x.strip() for x in text.split(",")) if p)
        if text:
            return text

    if str(detail.get("type") or "").lower() == "wfh":
        return "Remote"
    return ""


def _experience_line(detail: dict) -> str:
    """Render `min_experience` / `max_experience` as a readable requirement.

    Both are frequently null. When present this is the only machine-readable
    YOE signal in the payload, and the eligibility gate reads prose, so it is
    transcribed into the description rather than dropped. A transcription of the
    API's own structured field, not a guess.
    """
    low, high = detail.get("min_experience"), detail.get("max_experience")
    if low is None and high is None:
        return ""
    if low is not None and high is not None:
        if low == high:
            return f"Experience: {low}+ years"
        return f"Experience: {low}-{high} years"
    if low is not None:
        return f"Experience: {low}+ years"
    return f"Experience: up to {high} years"


def _url(job: dict) -> str:
    raw = (job.get("seo_url") or job.get("public_url")
           or job.get("short_url") or "")
    raw = str(raw).strip()
    if not raw:
        return ""
    if raw.startswith("http://") or raw.startswith("https://"):
        return raw
    return f"{SITE}/{raw.lstrip('/')}"


def search(term: str, per_page: int = 50) -> list[JobPosting]:
    """One page of Unstop job opportunities matching `term`.

    Raises BoardError when either `data` level is absent.
    """
    params = {"opportunity": "jobs", "per_page": per_page, "searchTerm": term}
    url = f"{SEARCH_URL}?{urllib.parse.urlencode(params)}"

    try:
        payload = json.loads(fetch(url))
    except json.JSONDecodeError as exc:
        raise BoardError("Unstop did not return JSON") from exc

    out: list[JobPosting] = []
    for job in _unwrap(payload):
        if not isinstance(job, dict):
            continue
        detail = job.get("jobDetail") or {}
        if not isinstance(detail, dict):
            detail = {}
        organisation = job.get("organisation") or {}
        if not isinstance(organisation, dict):
            organisation = {}

        body = html_to_text(job.get("details") or "")
        experience = _experience_line(detail)
        description = "\n\n".join(p for p in (experience, body) if p)

        out.append(JobPosting(
            source="unstop",
            company=str(organisation.get("name") or "").strip(),
            title=str(job.get("title") or "").strip(),
            location=_location(job, detail),
            url=_url(job),
            description=description,
            # start_date and approved_date are frequently null; updated_at is
            # always populated and is the closest honest stand-in.
            posted_at=str(job.get("start_date") or job.get("approved_date")
                          or job.get("updated_at") or "")[:10],
        ))
    return out
