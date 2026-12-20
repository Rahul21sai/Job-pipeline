"""Opt-in search of the public Himalayas remote jobs API."""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

import requests

from ..market import public_link
from .base import JobPosting, fetch, html_to_text

SEARCH_URL = "https://himalayas.app/jobs/api/search"
QUERIES = ("software engineer", "backend developer", "AI engineer")
MAX_PAGES = 2
GLOBAL_COMPANY_PAGES = 5
REQUEST_DELAY = 1.0
_request_lock = threading.Lock()
_next_request = 0.0
_cooldown_until = 0.0
_reviewed_pages = {}


def _params(slug, page, include_global):
    filters = {} if include_global else {"country": "IN"}
    return urlencode({"company": slug, **filters, "ai_training": "hide", "sort": "recent", "page": page})


def reuse_review(slug, data, checked_at, *, include_global=False):
    """Reuse a recent first page once. Normal URL, expiry and tenant checks still run."""
    if not 0 <= time.time() - checked_at < 3600 or not isinstance(data.get("jobs"), list):
        raise ValueError("Expected a company response checked within the last hour")
    with _request_lock:
        _reviewed_pages[_params(slug, 1, include_global)] = (checked_at, data)


def pause_requests(seconds=300):
    """Share a provider cooldown across all search workers."""
    global _cooldown_until
    with _request_lock:
        _cooldown_until = max(_cooldown_until, time.monotonic() + seconds)


def _read(params: str):
    """Share the same host budget across board workers and the general search."""
    global _next_request, _cooldown_until
    from ..watch import Limited
    with _request_lock:
        cached = _reviewed_pages.pop(params, None)
        if cached and 0 <= time.time() - cached[0] < 3600:
            return cached[1]
        remaining = _cooldown_until - time.monotonic()
        if remaining > 0:
            raise Limited(str(int(remaining) + 1))
        delay = _next_request - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        _next_request = time.monotonic() + REQUEST_DELAY
        try:
            data = json.loads(fetch(f"{SEARCH_URL}?{params}", allow_redirects=False))
        except requests.HTTPError as exc:
            if getattr(exc.response, "status_code", None) != 429:
                raise
            retry = exc.response.headers.get("Retry-After", "")
            wait = int(retry) if re.fullmatch(r"[0-9]{1,9}", retry) else 300
            _cooldown_until = time.monotonic() + max(60, wait)
            raise Limited(retry) from exc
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


def _location(job: dict, *, include_global=False) -> str:
    zones = job.get("timezoneRestrictions")
    if zones and (not isinstance(zones, list) or (not include_global and not any(map(_india_offset, zones)))):
        return ""
    countries = job.get("locationRestrictions")
    if countries is None:
        # The country filter includes worldwide results. Without the list we
        # have India eligibility evidence but cannot distinguish worldwide.
        return "" if include_global else "Remote - India"
    if not isinstance(countries, list):
        return ""
    if not countries:
        if include_global and zones:
            return "Remote - Time zone restrictions apply"
        return "Remote - Worldwide"
    names = []
    for entry in countries:
        name = _text(entry.get("name") or entry.get("alpha2")) if isinstance(entry, dict) else _text(entry)
        if name and name.casefold() in {"india", "in"}:
            name = "India"
        if name and name not in names:
            names.append(name)
    if not names or ("India" not in names and not include_global):
        return ""
    if len(names) > 8:
        primary = "India" if "India" in names else names[0]
        return f"Remote - {primary} and {len(names) - 1} other locations"
    return "Remote - " + "; ".join(names)


def _posting(job: dict, now: float, *, include_global=False) -> JobPosting | None:
    guid, title, company = map(_text, (job.get("guid"), job.get("title"), job.get("companyName")))
    link = public_link(job.get("applicationLink"))
    expires = _timestamp(job.get("expiryDate"))
    location = _location(job, include_global=include_global)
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


def company_jobs(slug: str, company: str, *, include_global=False) -> list[JobPosting]:
    """Check one reviewed employer, retaining the feed's attribution and expiry."""
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug) or not company.strip():
        raise ValueError("Invalid Himalayas company")
    results = {}
    limit = GLOBAL_COMPANY_PAGES if include_global else MAX_PAGES
    for page in range(1, limit + 1):
        params = _params(slug, page, include_global)
        try:
            data = _read(params)
            jobs = data["jobs"]
            for item in jobs:
                if (not isinstance(item, dict) or item.get("companySlug") != slug
                        or item.get("companyName") != company):
                    raise ValueError("Himalayas returned another employer")
                job = _posting(item, time.time(), include_global=include_global)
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
