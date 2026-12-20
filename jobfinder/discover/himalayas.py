"""Opt-in search of the public Himalayas remote jobs API."""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

from ..market import public_link
from .base import JobPosting, fetch, html_to_text

SEARCH_URL = "https://himalayas.app/jobs/api/search"
QUERIES = ("software engineer", "backend developer", "AI engineer")
MAX_PAGES = 2
REQUEST_DELAY = 1.0
_request_lock = threading.Lock()
_next_request = 0.0


def _read(params: str):
    """Share the same host budget across board workers and the general search."""
    global _next_request
    with _request_lock:
        delay = _next_request - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        _next_request = time.monotonic() + REQUEST_DELAY
    data = json.loads(fetch(f"{SEARCH_URL}?{params}", allow_redirects=False))
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise ValueError("Himalayas returned no jobs array")
    return data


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
    if "India" not in names:
        return ""
    if len(names) > 8:
        return f"Remote - India and {len(names) - 1} other locations"
    return "Remote - " + "; ".join(names)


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


def company_jobs(slug: str, company: str) -> list[JobPosting]:
    """Check one reviewed employer, retaining the feed's attribution and expiry."""
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug) or not company.strip():
        raise ValueError("Invalid Himalayas company")
    results = {}
    for page in range(1, MAX_PAGES + 1):
        params = urlencode({"company": slug, "country": "IN", "ai_training": "hide",
                            "sort": "recent", "page": page})
        try:
            data = _read(params)
            jobs = data["jobs"]
            for item in jobs:
                if (not isinstance(item, dict) or item.get("companySlug") != slug
                        or item.get("companyName") != company):
                    raise ValueError("Himalayas returned another employer")
                job = _posting(item, time.time())
                if not job:
                    continue
                guid = job.board_posting_id
                if (not re.fullmatch(rf"https://himalayas\.app/companies/{re.escape(slug)}/jobs/[a-zA-Z0-9_-]+", guid)
                        or urlsplit(job.url)._replace(query="", fragment="").geturl() != guid):
                    raise ValueError("Unexpected Himalayas posting URL")
                results[guid] = replace(job, source=f"himalayas:{slug}")
            total = data.get("totalCount")
            if not jobs or (type(total) is int and page * 20 >= total) or (total is None and len(jobs) < 20):
                return list(results.values())
        except Exception as exc:
            raise SearchError(exc, list(results.values())) from exc
    raise SearchError(ValueError("Himalayas company page limit reached"), list(results.values()))


def search() -> list[JobPosting]:
    """Search India, including eligible worldwide roles, without an API key."""
    results: dict[str, JobPosting] = {}
    for query in QUERIES:
        for page in range(1, MAX_PAGES + 1):
            params = urlencode({"q": query, "country": "IN", "ai_training": "hide",
                                "sort": "recent", "page": page})
            try:
                jobs = _read(params)["jobs"]
            except Exception as exc:  # Keep matches already read, including on HTTP 429.
                raise SearchError(exc, list(results.values())) from exc
            if not jobs:
                break
            now = time.time()
            for item in jobs:
                if isinstance(item, dict) and (job := _posting(item, now)):
                    results.setdefault(job.board_posting_id, job)
    return list(results.values())
