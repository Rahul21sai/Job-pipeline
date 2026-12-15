"""Four companies that run their own board instead of a third-party ATS.

Amazon, Apple, Atlassian and AMD each publish a working public JSON feed, so
they need no scraping and no login — but each one is shaped differently enough
that a single generic adapter would be a lie. Hence four bespoke fetchers in one
file, sharing the JSON plumbing, the date parser and `BoardError`.

Endpoint tables are module constants on purpose. They are tenant-specific detail
that only this module can act on, so putting them in `config.py` would make four
parallel adapters contend for one file for no benefit.

Every fetcher raises `BoardError` when the key it expects is missing from the
response. Returning `[]` there would be indistinguishable from "this company
has no India roles today", which silently shrinks coverage — the exact failure
mode the design doc calls out (spec §5, Review Focus #4). Apple is the one board
where that key is not at the top level: it lives inside a `res` envelope, and
reading it off the top level was enough to make the board look dead.
"""
from __future__ import annotations

import json
import re
import time
from urllib.parse import urlencode

from .. import config
from .base import JobPosting, fetch, html_to_text

# ── Endpoint table ───────────────────────────────────────────────────────────
AMAZON_URL = "https://www.amazon.jobs/en/search.json"
AMAZON_SITE = "https://www.amazon.jobs"
AMAZON_RESULT_LIMIT = 100

APPLE_URL = "https://jobs.apple.com/api/v1/search"
APPLE_DETAILS = "https://jobs.apple.com/en-in/details/{position_id}"
# Sent so the call is attributable to the page it imitates. Measured 2026-09-28:
# Apple currently answers identically without it (200, same 160 records), so it
# is no longer load-bearing — but it costs nothing and the endpoint has gated on
# it before.
APPLE_REFERER = "https://jobs.apple.com/en-in/search"
APPLE_INDIA_LOCATION = "postLocation-INDC"
# The key the location ids go under inside `filters`. This was
# `postingpostLocation`, which Apple now *silently ignores*: a request carrying
# it comes back with the unfiltered worldwide total (5,462) and Saudi Arabian
# and Japanese requisitions on the first page. `locations` — what the search
# page itself sends — returns 160 records, every one of them in India. Both
# spellings answer 200, so only the location names in the body reveal which one
# the server honoured.
APPLE_LOCATION_FILTER = "locations"
# Apple wraps the entire result in a top-level `res` object:
# `{"res": {"searchResults": [...], "totalRecords": 5462, ...}}`. It did not
# when this adapter was written, and reading `searchResults` off the top level
# is what made the whole board look dead. Both scopes are checked below, so a
# revert costs nothing.
APPLE_ENVELOPE_KEY = "res"
# MANDATORY. Apple answers HTTP 200 with zero results when the request body
# carries no `format` key — a silent empty success that is indistinguishable
# from "no India roles". Re-measured 2026-09-28: with `format`, 160 records;
# without it, `totalRecords: 0`. This is the single most load-bearing constant
# here.
APPLE_DATE_FORMAT = {"longDate": "MMMM D, YYYY", "mediumDate": "MMM D, YYYY"}

ATLASSIAN_URL = "https://www.atlassian.com/endpoint/careers/listings"

AMD_URL = "https://careers.amd.com/api/jobs"
AMD_DEFAULT_LOCATION = "Bangalore, India"
AMD_PAGE_LIMIT = 100
AMD_MAX_PAGES = 3
# careers.amd.com/robots.txt sets `crawl-delay: 5`. Honoured literally between
# paged requests to this host; the other three hosts set no crawl delay.
AMD_CRAWL_DELAY = 5.0


class BoardError(RuntimeError):
    """A board answered, but not with the payload shape it documents."""


# ── Shared plumbing ──────────────────────────────────────────────────────────
def _json(url: str):
    try:
        return json.loads(fetch(url))
    except json.JSONDecodeError as exc:
        raise BoardError(f"{url} did not return JSON") from exc


def _post(url: str, body: str, headers: dict[str, str] | None = None) -> str:
    """POST a pre-serialised JSON body. Separate from `base.fetch` because that
    one is GET-only, and two of these boards are POST-only."""
    import requests

    merged = {"User-Agent": config.USER_AGENT,
              "Content-Type": "application/json",
              "Accept": "application/json"}
    merged.update(headers or {})
    response = requests.post(url, data=body.encode("utf-8"),
                             timeout=config.DISCOVER_TIMEOUT, headers=merged)
    response.raise_for_status()
    return response.text


def _post_json(url: str, body: dict, headers: dict[str, str] | None = None):
    raw = _post(url, json.dumps(body), headers=headers)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BoardError(f"{url} did not return JSON") from exc


_MONTHS = {name: number for number, names in enumerate(
    [("january", "jan"), ("february", "feb"), ("march", "mar"),
     ("april", "apr"), ("may",), ("june", "jun"), ("july", "jul"),
     ("august", "aug"), ("september", "sep", "sept"), ("october", "oct"),
     ("november", "nov"), ("december", "dec")], start=1)
    for name in names}

_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_MONTH_FIRST = re.compile(r"^([A-Za-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})$")
_DAY_FIRST = re.compile(r"^(\d{1,2})\s+([A-Za-z]+)\.?\s+(\d{4})$")


def _iso_date(raw: str | None) -> str:
    """"September 18, 2026" -> "2026-09-18". Unparseable -> "".

    Deliberately not `strptime("%B %d, %Y")`: that is locale-dependent, so it
    would start returning "" on a machine with a non-English LC_TIME and quietly
    strip every posting date. An explicit month table cannot drift.
    """
    text = (raw or "").strip()
    if not text:
        return ""
    iso = _ISO.match(text)
    if iso:
        return text[:10]
    match = _MONTH_FIRST.match(text)
    if match:
        month_name, day, year = match.group(1), match.group(2), match.group(3)
    else:
        match = _DAY_FIRST.match(text)
        if not match:
            return ""
        day, month_name, year = match.group(1), match.group(2), match.group(3)
    month = _MONTHS.get(month_name.lower())
    if month is None:
        return ""
    return f"{int(year):04d}-{month:02d}-{int(day):02d}"


# `\bindia\b` rather than a substring test: "India" as a substring also matches
# "Indiana", and a naive India filter is how a Salesforce query for
# "Software Engineer India" ends up returning "Indiana - Indianapolis"
# (spec §5). The city list catches boards that name the city and not the country.
_INDIA = re.compile(r"\bindia\b", re.IGNORECASE)
_INDIA_CITIES = re.compile(
    r"\b(bengaluru|bangalore|hyderabad|pune|chennai|mumbai|gurgaon|gurugram|"
    r"noida|new delhi|delhi|kolkata|ahmedabad|kochi|cochin|coimbatore|jaipur|"
    r"indore|chandigarh|thiruvananthapuram|trivandrum|mysuru|mysore|nagpur|"
    r"visakhapatnam|bhubaneswar|vadodara|surat|lucknow)\b", re.IGNORECASE)


def _is_india(location: str) -> bool:
    text = location or ""
    return bool(_INDIA.search(text) or _INDIA_CITIES.search(text))


def _text(raw: str | None) -> str:
    """Board descriptions are HTML fragments. Plain text passes through."""
    return html_to_text(raw) if raw else ""


def _join_blocks(*blocks: str) -> str:
    return "\n\n".join(block for block in blocks if block)


# ── Amazon ───────────────────────────────────────────────────────────────────
def amazon(query: str,
           location: str = "Bengaluru, India") -> list[JobPosting]:
    """Amazon's own search endpoint. Descriptions arrive inline.

    No second request per requisition: `description`, `basic_qualifications` and
    `preferred_qualifications` all come back in the list payload, and all three
    are concatenated into `JobPosting.description`. Task 4's eligibility gate
    parses the qualifications block out of that text, so dropping either
    qualifications field here silently breaks the gate.
    """
    url = f"{AMAZON_URL}?" + urlencode({
        "base_query": query,
        "loc_query": location,
        "country": "IND",
        "result_limit": AMAZON_RESULT_LIMIT,
        "sort": "recent",
    })
    payload = _json(url)
    if not isinstance(payload, dict) or "jobs" not in payload:
        raise BoardError(f"amazon.jobs returned no 'jobs' key: {url}")

    out: list[JobPosting] = []
    for job in payload.get("jobs") or []:
        path = job.get("job_path") or ""
        number = re.search(r"/jobs/(\d+)(?:/|$)", path)
        out.append(JobPosting(
            source="amazon",
            req_id=number[1] if number else str(job.get("id_icims") or ""),
            company="Amazon",
            title=job.get("title", ""),
            location=job.get("location", ""),
            url=f"{AMAZON_SITE}{path}" if path else "",
            description=_join_blocks(
                _text(job.get("description")),
                _text(job.get("basic_qualifications")),
                _text(job.get("preferred_qualifications")),
            ),
            posted_at=_iso_date(job.get("posted_date")),
        ))
    return out


# ── Apple ────────────────────────────────────────────────────────────────────
def apple(query: str, location_id: str = APPLE_INDIA_LOCATION, *,
          page: int = 1) -> list[JobPosting]:
    """Apple's search API. POST, the body must carry `format`, and the results
    arrive nested under `res`.

    Omit `format` and Apple answers HTTP 200 with `searchResults: []` — not an
    error, not an empty board, just nothing. Validating on status alone would
    record "Apple has no India roles" against 5,462 live records.

    `searchResults` present and empty is therefore ambiguous in principle, but
    not in practice: this function always sends `format`, so the only way to
    reach an empty list is a query that genuinely matched nothing (measured
    against a nonsense query). It returns no postings, like every other board.
    """
    body = {
        "query": query,
        "filters": {APPLE_LOCATION_FILTER: [location_id]},
        "page": page,
        "locale": "en-in",
        "sort": "newest",
        "format": dict(APPLE_DATE_FORMAT),
    }
    payload = _post_json(APPLE_URL, body,
                         headers={"Referer": APPLE_REFERER})
    results = _apple_results(payload)
    if results is None:
        raise BoardError("jobs.apple.com returned no 'searchResults' key")

    out: list[JobPosting] = []
    for job in results:
        if not isinstance(job, dict):
            continue
        position_id = str(job.get("positionId") or "")
        out.append(JobPosting(
            source="apple",
            board_posting_id=position_id,
            company="Apple",
            title=job.get("postingTitle", ""),
            location=_apple_location(job.get("locations")),
            url=(APPLE_DETAILS.format(position_id=position_id)
                 if position_id else ""),
            description=_text(job.get("jobSummary")),
            # `postDateInGMT` is a real timestamp ("2026-09-27T07:21:07.801Z");
            # `postingDate` is rendered through the `format` block above and
            # arrives as "27 Sept 2026". _iso_date parses both, but only the
            # first cannot be changed underneath us by a format tweak.
            posted_at=_iso_date(job.get("postDateInGMT")
                                or job.get("postingDate")),
            # `reqId` ("200686019-0321", or "PIPE-…" for pipeline roles) is the
            # number a referrer would be asked for; `positionId` is the bare
            # number in the URL. Prefer the former, fall back to the latter.
            req_id=str(job.get("reqId") or position_id),
        ))
    return out


def _apple_results(payload) -> list | None:
    """The `searchResults` array, from inside the `res` envelope or the top
    level, whichever this version of the API is using. None means neither.

    Returning None rather than [] is the whole point: the caller has to be able
    to tell "the key is gone" from "the key is there and empty".
    """
    if not isinstance(payload, dict):
        return None
    scopes = [payload.get(APPLE_ENVELOPE_KEY), payload]
    for scope in scopes:
        if isinstance(scope, dict) and isinstance(scope.get("searchResults"),
                                                  list):
            return scope["searchResults"]
    return None


def _apple_location(locations) -> str:
    """`locations` is a list of location objects; tolerate bare strings too.

    Each live entry splits the place from the country — `{"name": "Bengaluru",
    "countryName": "India", ...}` — and only the country-level entries have the
    two equal. They are rejoined here so a city-only posting does not reach the
    India filter, the fingerprint and the PDF as a bare "Bengaluru".
    Multi-location postings are separated with "; ", as in the Atlassian and
    Oracle adapters, because each part already contains a comma.
    """
    if isinstance(locations, str):
        return locations
    names: list[str] = []
    for entry in locations or []:
        if isinstance(entry, dict):
            name = str(entry.get("name") or entry.get("city") or "")
            country = str(entry.get("countryName") or "")
            if country and country != name:
                name = f"{name}, {country}" if name else country
        else:
            name = str(entry)
        if name and name not in names:
            names.append(name)
    return "; ".join(names)


# ── Atlassian ────────────────────────────────────────────────────────────────
def atlassian(include_catalog: bool = False) -> list[JobPosting]:
    """Read Atlassian's full listing dump, with an option to keep non-India rows.

    The endpoint takes no parameters and returns a bare top-level JSON array of
    every open job (~1.9 MB, no pagination), so an empty array can never be a
    legitimate answer — it is treated as no data, like a missing key.
    """
    payload = _json(ATLASSIAN_URL)
    if not isinstance(payload, list):
        raise BoardError("atlassian listings endpoint did not return an array")
    if not payload:
        raise BoardError("atlassian listings endpoint returned an empty array")

    out: list[JobPosting] = []
    for job in payload:
        if not isinstance(job, dict):
            continue
        # Both spellings appear in the live dump, in the same response.
        location = job.get("locations")
        if location is None:
            location = job.get("location")
        location = _atlassian_location(location)
        catalog_only = not _is_india(location)
        if catalog_only and not include_catalog:
            continue
        # The current iCIMS response offers a posting page and a separate
        # ?mode=apply form. Prefer the posting for review. updatedDate is a
        # portal edit timestamp and cannot establish when the role opened.
        portal = job.get("portalJobPost")
        posting_url = portal.get("portalUrl") if isinstance(portal, dict) else None
        link = posting_url or job.get("applyUrl") or job.get("apply_url")
        if not isinstance(link, str) or not link.strip():
            raise BoardError("atlassian listing has no posting or application link")
        description = _text(job.get("description")) or _join_blocks(
            _text(job.get("overview")), _text(job.get("responsibilities")),
            _text(job.get("qualifications")))
        out.append(JobPosting(
            source="atlassian",
            board_posting_id=str(job.get("id") or ""),
            company="Atlassian",
            title=job.get("title", ""),
            location=location,
            catalog_only=catalog_only,
            url=link.strip(),
            description=description,
            employment_type=job.get("type") or "",
            posted_at=_iso_date(job.get("posted_date")
                                or job.get("published_at")),
        ))
    return out


def _atlassian_location(location) -> str:
    if isinstance(location, str):
        return location
    if isinstance(location, dict):
        return str(location.get("name") or location.get("city") or "")
    if isinstance(location, list):
        parts = [_atlassian_location(entry) for entry in location]
        return "; ".join(part for part in parts if part)
    return ""


# ── AMD ──────────────────────────────────────────────────────────────────────
def amd(query: str, location: str = AMD_DEFAULT_LOCATION, *,
        max_pages: int = AMD_MAX_PAGES) -> list[JobPosting]:
    """AMD's Phenom-backed board. Each job is wrapped in a `data` key.

    `time.sleep(AMD_CRAWL_DELAY)` before every page after the first, because
    careers.amd.com/robots.txt asks for `crawl-delay: 5`.
    """
    out: list[JobPosting] = []
    for page in range(1, max(1, max_pages) + 1):
        if page > 1:
            time.sleep(AMD_CRAWL_DELAY)
        url = f"{AMD_URL}?" + urlencode({
            "keywords": query,
            "location": location,
            "page": page,
            "limit": AMD_PAGE_LIMIT,
        })
        payload = _json(url)
        if not isinstance(payload, dict) or "jobs" not in payload:
            raise BoardError(f"careers.amd.com returned no 'jobs' key: {url}")

        jobs = payload.get("jobs") or []
        for wrapper in jobs:
            data = (wrapper or {}).get("data") if isinstance(wrapper, dict) \
                else None
            if not isinstance(data, dict):
                continue
            out.append(JobPosting(
                source="amd",
                req_id=str(data.get("req_id") or ""),
                company="AMD",
                title=data.get("title", ""),
                location=_amd_location(data),
                url=data.get("apply_url", ""),
                description=_text(data.get("description")),
                posted_at=_iso_date(data.get("posted_date")
                                    or data.get("create_date")),
            ))
        # A short page is the last page. Checking that rather than trusting
        # `totalCount` keeps this terminating even if the count disagrees with
        # what the pages actually hand back.
        if len(jobs) < AMD_PAGE_LIMIT:
            break
    return out


def _amd_location(data: dict) -> str:
    parts = [data.get("city"), data.get("state"), data.get("country")]
    return ", ".join(str(part) for part in parts if part)


ALL = (amazon, apple, atlassian, amd)
