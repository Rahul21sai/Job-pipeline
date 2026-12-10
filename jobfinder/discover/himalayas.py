"""Opt-in search of the public Himalayas remote jobs API."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

from ..market import public_link
from .base import JobPosting, fetch, html_to_text

SEARCH_URL = "https://himalayas.app/jobs/api/search"
QUERIES = ("software engineer", "backend developer", "AI engineer")
MAX_PAGES = 2
REQUEST_DELAY = 1.0


class SearchError(RuntimeError):
    """Search stopped early. Previously returned jobs can still be used."""

    def __init__(self, cause: Exception, postings: list[JobPosting]):
        super().__init__(str(cause) or type(cause).__name__)
        self.postings = postings


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _timestamp(value) -> int | None:
    if type(value) is not int or value <= 0:
        return None
    # The current reference specifies seconds. Older OpenAPI examples used ms.
    if value >= 100_000_000_000:
        value //= 1000
    return value if value <= 253_402_300_799 else None


def _india_offset(value) -> bool:
    if value == 5.5:
        return True
    offset = _text(value).upper().removeprefix("UTC").lstrip("+")
    return offset in {"5:30", "05:30", "5.5", "0530"}


def _location(job: dict) -> str:
    zones = job.get("timezoneRestrictions")
    if zones and (not isinstance(zones, list) or not any(map(_india_offset, zones))):
        return ""
    countries = job.get("locationRestrictions")
    if countries is None:
        # The country filter includes worldwide results. Without the list we
        # have India eligibility evidence but cannot distinguish worldwide.
        return "Remote - India"
    if not isinstance(countries, list):
        return ""
    if not countries:
        return "Remote - Worldwide"
    names = []
    for entry in countries:
        name = _text(entry.get("name") or entry.get("alpha2")) if isinstance(entry, dict) else _text(entry)
        if name and name.casefold() in {"india", "in"}:
            name = "India"
        if name and name not in names:
            names.append(name)
    return "Remote - " + "; ".join(names) if "India" in names else ""


def _posting(job: dict, now: float) -> JobPosting | None:
    guid, title, company = map(_text, (job.get("guid"), job.get("title"), job.get("companyName")))
    link = public_link(job.get("applicationLink"))
    expires = _timestamp(job.get("expiryDate"))
    location = _location(job)
    if not (guid and title and company and link and expires and expires > now and location):
        return None
    updated = _timestamp(job.get("pubDate"))
    full_description = html_to_text(_text(job.get("description")))
    return JobPosting(
        source="himalayas", company=company, title=title, location=location,
        workplace_type="Remote", url=link, board_posting_id=guid, source_expires_at=expires,
        description=full_description or _text(job.get("excerpt")),
        description_is_summary=not full_description,
        posted_at=datetime.fromtimestamp(updated, timezone.utc).date().isoformat() if updated else "",
    )


def search() -> list[JobPosting]:
    """Search India, including eligible worldwide roles, without an API key."""
    results: dict[str, JobPosting] = {}
    first = True
    for query in QUERIES:
        for page in range(1, MAX_PAGES + 1):
            if not first:
                time.sleep(REQUEST_DELAY)
            first = False
            params = urlencode({"q": query, "country": "IN", "ai_training": "hide",
                                "sort": "recent", "page": page})
            try:
                payload = json.loads(fetch(f"{SEARCH_URL}?{params}", allow_redirects=False))
                jobs = payload.get("jobs") if isinstance(payload, dict) else None
                if not isinstance(jobs, list):
                    raise ValueError("Himalayas returned no jobs array")
            except Exception as exc:  # Keep matches already read, including on HTTP 429.
                raise SearchError(exc, list(results.values())) from exc
            if not jobs:
                break
            now = time.time()
            for item in jobs:
                if isinstance(item, dict) and (job := _posting(item, now)):
                    results.setdefault(job.board_posting_id, job)
    return list(results.values())
