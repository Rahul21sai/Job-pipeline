"""Workday CXS adapter — the platform the target companies actually run on.

Reaches Visa, Salesforce, Target, Shell and Philips, none of which publishes a
Greenhouse/Lever/Ashby board. Four things about this endpoint are unobvious
enough to be worth stating, because getting any of them wrong looks like
"the company has no jobs" rather than like a bug:

1. **It is a POST with a JSON body, not a GET.** A GET returns the SPA shell.
2. **An unknown tenant or site answers HTTP 422, not 404**, and a shard whose
   wildcard DNS catches the name answers 406. Both are misses — data, not
   failures — which matters because a shard sweep is nine misses to one hit by
   design.
3. **Tenant, shard and site slug are each independently unguessable.** The only
   tractable discovery route is the tenant's own `robots.txt`, whose `Sitemap:`
   lines name every site slug it serves. That is how Visa's two sites were
   found.
4. **The list payload carries no description at all** — only `title`,
   `externalPath`, `locationsText`, `postedOn` and `bulletFields`. The
   eligibility gate therefore sees an empty qualifications block for every
   Workday requisition and must route it to human review rather than guess; the
   JD needs a second request, made lazily only for candidates worth it.

`postedOn` is a relative string ("Posted Today", "Posted 2 Days Ago") and is
resolved against an injected `today` rather than stored raw, so a stored date
cannot drift and a test cannot depend on the day it runs.

Tenant seeds live here as a module constant rather than in `config.py`: each
adapter carrying its own table is what lets these adapters be written in
parallel without three of them editing one shared file.
"""
from __future__ import annotations

import json
import re
import time
from datetime import date, timedelta
from threading import BoundedSemaphore
from urllib.parse import unquote, urlsplit

from .. import config
from .base import JobPosting, fetch, html_to_text

HOST = "https://{tenant}.{shard}.myworkdayjobs.com"
JOBS_PATH = "/wday/cxs/{tenant}/{site}/jobs"
DETAIL_PATH = "/wday/cxs/{tenant}/{site}{external_path}"
ROBOTS_PATH = "/robots.txt"

#: Sweep order for shard discovery. A tenant lives on exactly one shard and
#: there is no index, so finding it means trying them.
SHARDS = ("wd1", "wd2", "wd3", "wd5", "wd10", "wd12", "wd101", "wd103",
          "wd105", "wd108")

#: HTTP statuses that mean "no board here", not "something went wrong".
MISS_STATUSES = (406, 422)

PAGE_LIMIT = 20
# City and global searches share one service across the tenant list.
_CONNECTIONS = BoundedSemaphore(4)
#: Hard stop on pagination. A level-aware monitor sorted by recency does not
#: need the tail of a 1,500-requisition board, and an unbounded loop against a
#: third party is the wrong default.
MAX_OFFSET = 200
#: Politeness gap between paged requests to the same host.
PAGE_DELAY = 0.2

#: (tenant, shard, site, company) — verified live, see the plan's Task 1.
SEEDS = [
    ("visa", "wd5", "Visa", "Visa"),
    ("salesforce", "wd12", "External_Career_Site", "Salesforce"),
    ("target", "wd5", "targetcareers", "Target"),
    ("shell", "wd3", "ShellCareers", "Shell"),
    ("philips", "wd3", "jobs-and-careers", "Philips"),
]


class BoardError(RuntimeError):
    """The endpoint answered, but not with a job list."""


# Most tenants have one employer even across multiple sites. Keep their existing
# IDs, and scope only reviewed exceptions to a specific site on a shared tenant.
_SHARED_SITES = {
    "salesforce": {
        ("wd12", "External_Career_Site"): ("Salesforce", "workday:salesforce"),
        ("wd12", "Mulesoft_Careersite"): ("MuleSoft", "workday:salesforce.mulesoft"),
    },
    "priceline": {
        ("wd1", "Priceline"): ("Priceline", "workday:priceline"),
        ("wd1", "BookingHoldings"): ("Booking Holdings", "workday:priceline.bookingholdings"),
    },
}


def board_key(tenant: str, shard: str, site: str, company: str) -> str:
    """Return an empty key for unreviewed pairings on shared Workday accounts."""
    shared = _SHARED_SITES.get(tenant.casefold())
    if shared is None:
        return f"workday:{tenant}"
    approved = shared.get((shard, site))
    if approved and tenant == tenant.casefold() and approved[0] == company:
        return approved[1]
    return ""


class SearchError(BoardError):
    def __init__(self, error, postings):
        super().__init__(str(error))
        self.postings = postings


class TenantMiss(RuntimeError):
    """No board at this tenant/shard/site.

    Deliberately not a subclass of BoardError: a miss is an expected outcome of
    a sweep and is handled by returning no postings, while a BoardError means
    something that should have worked did not.
    """

    def __init__(self, status: int) -> None:
        super().__init__(f"Workday answered HTTP {status}: no board here")
        self.status = status


def _post(url: str, body: str) -> str:
    """POST a CXS query. Raises TenantMiss on 406/422, BoardError otherwise."""
    import requests

    with _CONNECTIONS:
        response = requests.post(
            url, data=body.encode("utf-8"),
            timeout=config.DISCOVER_TIMEOUT,
            headers={"User-Agent": config.USER_AGENT,
                     "Content-Type": "application/json",
                     "Accept": "application/json"},
        )
    if response.status_code in MISS_STATUSES:
        raise TenantMiss(response.status_code)
    if response.status_code >= 400:
        raise BoardError(f"{url} answered HTTP {response.status_code}")
    return response.text


_SITEMAP_LINE = re.compile(r"^\s*sitemap\s*:\s*(\S+)", re.IGNORECASE | re.MULTILINE)


def _slug_from_sitemap(url: str) -> str:
    """`https://t.wd12.myworkdayjobs.com/Futureforce/siteMap.xml` -> `Futureforce`."""
    path = url.split("://", 1)[-1]
    segments = [seg for seg in path.split("/")[1:] if seg]
    if not segments:
        return ""
    first = segments[0]
    # A root-level sitemap names no site.
    if first.lower().endswith(".xml"):
        return ""
    return first


def tenant_sites(tenant: str, shard: str) -> list[str]:
    """Every site slug this tenant serves, read from its own robots.txt.

    This is the discovery route, not a convenience: tenant, shard and site slug
    are independently unguessable and robots.txt is the one place a Workday
    tenant volunteers the third.

    Any failure returns no slugs rather than raising. A sweep across ten shards
    is nine misses by design, so a miss must not abort it.
    """
    url = HOST.format(tenant=tenant, shard=shard) + ROBOTS_PATH
    try:
        robots = fetch(url)
    except Exception:  # noqa: BLE001 - a miss is the expected case here
        return []
    slugs: list[str] = []
    for line in _SITEMAP_LINE.findall(robots or ""):
        slug = _slug_from_sitemap(line)
        if slug and slug not in slugs:
            slugs.append(slug)
    return slugs


def discover_sites(tenant: str,
                   shards: tuple[str, ...] = SHARDS) -> list[tuple[str, str]]:
    """(shard, site) pairs for a tenant, sweeping the shards in known order.

    No delay between shards: each one is a different host, and the politeness
    budget is per-host.
    """
    found: list[tuple[str, str]] = []
    for shard in shards:
        for site in tenant_sites(tenant, shard):
            found.append((shard, site))
    return found


def _as_date(value: str | date | None) -> date | None:
    if value is None:
        return date.today()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


_DAYS_AGO = re.compile(r"(\d+)\s*\+?\s*day", re.IGNORECASE)


def _resolve_posted(relative: str, today: str | date | None = None) -> str:
    """Absolute ISO date from Workday's relative `postedOn` string.

    Workday says "Posted Today", "Posted Yesterday", "Posted 2 Days Ago",
    "Posted 30+ Days Ago". Resolved against an injected `today` (defaulting to
    fetch time) so the stored value is absolute. Anything unparseable returns
    "" rather than a guess — a wrong date on a freshness signal is worse than
    no date.
    """
    base = _as_date(today)
    if base is None:
        return ""
    text = (relative or "").strip().lower()
    if not text:
        return ""
    if "today" in text:
        return base.isoformat()
    if "yesterday" in text:
        return (base - timedelta(days=1)).isoformat()
    match = _DAYS_AGO.search(text)
    if match:
        return (base - timedelta(days=int(match.group(1)))).isoformat()
    return ""


def _posting(job: dict, tenant: str, shard: str, site: str, company: str,
             today: str | date | None) -> JobPosting:
    host = HOST.format(tenant=tenant, shard=shard)
    external = str(job.get("externalPath") or "")
    # bulletFields is tenant-configured. Trust a value as the requisition ID
    # only when it also appears as the exact suffix in the public posting path.
    bullets = job.get("bulletFields") or []
    req = next((b for b in bullets if isinstance(b, str) and b and
                external.rstrip("/").endswith("_" + b)), "")
    return JobPosting(
        source=board_key(tenant, shard, site, company), req_id=req,
        board_posting_id=req or external,
        company=company,
        title=str(job.get("title") or ""),
        location=str(job.get("locationsText") or ""),
        url=f"{host}/{site}{external}" if external else "",
        # Intentionally empty: the list payload has no description, and
        # inventing one would make the eligibility gate read a qualifications
        # block that does not exist.
        description="",
        posted_at=_resolve_posted(str(job.get("postedOn") or ""), today),
    )


def detail_url(posting: JobPosting) -> str:
    """Derive the CXS detail URL from a Workday-hosted public posting."""
    parsed = urlsplit(posting.url)
    host = re.fullmatch(r"([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com", parsed.netloc)
    if parsed.scheme != "https" or not host:
        return ""
    tenant, shard = host.groups()
    site, slash, path = parsed.path.lstrip("/").partition("/")
    key = board_key(tenant, shard, site, posting.company)
    if not key or key != posting.source:
        return ""
    if not (slash and re.fullmatch(r"[a-zA-Z0-9_-]+", site) and path.startswith("job/")):
        return ""
    segments = [unquote(part) for part in path.split("/")]
    if any(part in {"", ".", ".."} or re.search(r"[/\\%?#\x00-\x1f\x7f]", part)
           for part in segments):
        return ""
    return f"https://{parsed.netloc}" + DETAIL_PATH.format(
        tenant=tenant, site=site, external_path=f"/{path}")


def read_detail(raw: str, posting: JobPosting) -> tuple[str, str]:
    """Read the job text and any names hidden by a list-page location count."""
    payload = json.loads(raw)
    info = payload.get("jobPostingInfo") if isinstance(payload, dict) else None
    if not isinstance(info, dict) or not isinstance(info.get("jobDescription"), str):
        raise BoardError("Workday detail has no jobPostingInfo.jobDescription")
    if posting.req_id and info.get("jobReqId") and str(info["jobReqId"]) != posting.req_id:
        raise BoardError("Workday detail has a different requisition ID")
    original = (posting.location or "").strip()
    count = re.fullmatch(r"(\d+)\s+locations?", original, flags=re.IGNORECASE)
    additional = info.get("additionalLocations")
    locations = [info.get("location"), *(additional if isinstance(additional, list) else [])]
    places = list(dict.fromkeys(loc.strip() for loc in locations if isinstance(loc, str) and loc.strip()))
    named = "; ".join(places) if not original or (count and len(places) >= int(count[1])) else ""
    return html_to_text(info["jobDescription"]), named


def jobs(tenant: str, shard: str, site: str, company: str, search: str = "",
         *, today: str | date | None = None, configured_board=False) -> list[JobPosting]:
    """Requisitions from one Workday site.

    Returns no postings for a tenant/site that does not exist (HTTP 422/406) —
    that is a miss, and a sweep has to survive it. But a 200 carrying no
    `jobPostings` key at all raises BoardError: an ATS answering successfully
    with nothing must never read as a healthy empty board, because that
    silently shrinks coverage with no error anywhere to notice.
    """
    if not board_key(tenant, shard, site, company):
        raise BoardError("Unreviewed Workday employer or site on a shared tenant.")
    host = HOST.format(tenant=tenant, shard=shard)
    url = host + JOBS_PATH.format(tenant=tenant, site=site)

    collected: list[JobPosting] = []
    seen = 0
    offset = 0
    total: int | None = None          # set from the first page only; see below
    while True:
        body = json.dumps({"appliedFacets": {}, "limit": PAGE_LIMIT,
                           "offset": offset, "searchText": search})
        try:
            raw = _post(url, body)
            chunk = []
            try:
                payload = json.loads(raw)
            except (TypeError, ValueError) as exc:
                raise BoardError(f"{url} did not return JSON") from exc

            page = payload.get("jobPostings") if isinstance(payload, dict) else None
            if not isinstance(page, list) or any(not isinstance(job, dict) for job in page):
                raise BoardError(
                    f"{url} answered 200 without a jobPostings list. Reading that as "
                    f"an empty board would shrink coverage silently, so it is an "
                    f"error: the key present and empty is the real 'no jobs'."
                )

            for job in page:
                # Philips includes requisition-only placeholders in its offsets.
                # They count toward pagination but have no public listing to save.
                if set(job) == {"bulletFields"}:
                    continue
                try:
                    chunk.append(_posting(job, tenant, shard, site, company, today))
                except (ValueError, TypeError, OverflowError) as error:
                    raise BoardError("Malformed Workday listing") from error
        except TenantMiss as exc:
            # A guessed tenant can miss. An unavailable configured board is a
            # coverage failure, even if an earlier page supplied usable jobs.
            if configured_board:
                raise SearchError(exc, collected) from exc
            return collected
        except (OSError, BoardError) as exc:
            # Request errors inherit OSError. Propagate first-page failures to
            # the usual retry handler, but keep earlier complete pages on a
            # later failure and report incomplete coverage.
            if configured_board and collected:
                raise SearchError(exc, collected) from exc
            raise

        collected.extend(chunk)
        seen += len(page)

        # `total` is only trustworthy on the FIRST page. Measured live against
        # Salesforce, searchText "Bangalore":
        #     offset 0 -> total 88     offset 20/40/60 -> total 0
        # Every later page reports 0. Re-reading it per page made `seen >=
        # total` true on page two, so every Workday search silently stopped at
        # 40 - five different tenant searches all returned exactly 40, and
        # Salesforce Bangalore delivered 40 of its 88. The first page's figure
        # is kept; an empty page still ends the walk, so a wrong or missing
        # total can only cost one extra request, never an endless loop.
        if offset == 0 and isinstance(payload.get("total"), int):
            total = payload["total"]
        if not page:
            break
        if total is not None and seen >= total:
            break
        offset += PAGE_LIMIT
        if offset > MAX_OFFSET:
            break
        time.sleep(PAGE_DELAY)

    if seen and not collected:
        raise BoardError("Workday returned only placeholders without public listings")
    return collected
