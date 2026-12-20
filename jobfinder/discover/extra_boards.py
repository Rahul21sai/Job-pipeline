"""Public employer widgets. Call only with an explicitly linked, reviewed tenant.

https://workable.readme.io/reference/jobs-1
https://developers.smartrecruiters.com/docs/endpoints
https://support.recruitee.com/en/articles/8213076-faq-api
"""
from __future__ import annotations

from contextlib import nullcontext
from contextvars import ContextVar
import json
import re
import sqlite3
import time
from contextlib import closing
from urllib.parse import urlsplit
from xml.etree import ElementTree

import requests

from .. import config, database
from .ats_boards import BoardError, _iso_day, timestamp
from .base import JobPosting, employer_identity, html_to_text

PLATFORMS = ("smartrecruiters", "workable", "recruitee", "keka", "breezy", "bamboohr")
MAX_BYTES = 8 * 1024 * 1024
MAX_PAGES = 3
MAX_DETAILS = 12
_client = ContextVar("posting_client", default=None)
_TENANT = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}")
_SUBDOMAIN = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")


class SearchError(BoardError):
    """Keep valid listings while reporting incomplete coverage."""

    def __init__(self, reason, postings):
        super().__init__(str(reason))
        self.postings = postings


class DetailLimit(SearchError):
    """A scheduled check can continue with verified links from the previous pass."""


def adapter(kind):
    return globals().get(kind) if kind in PLATFORMS else None


def _validate(slug, company, *, domain=False):
    pattern = _SUBDOMAIN if domain else _TENANT
    if (not isinstance(slug, str) or not pattern.fullmatch(slug)
            or not isinstance(company, str) or not company.strip()):
        raise BoardError("Missing employer name or invalid board token")


def _read(url, deadline):
    """Do not send ambient credentials or follow redirects from public widgets."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise requests.Timeout("Public board check timed out")
    existing = _client.get()
    with (nullcontext(existing) if existing is not None else requests.Session()) as client:
        client.trust_env = False
        with client.get(url, headers={"User-Agent": config.USER_AGENT},
                        stream=True, timeout=min(left, 12), allow_redirects=False) as response:
            if response.status_code != 200:
                raise requests.HTTPError(f"Public board returned HTTP {response.status_code}",
                                         response=response)
            data = bytearray()
            for chunk in response.iter_content(65536):
                if time.monotonic() > deadline:
                    raise requests.Timeout("Public board check timed out")
                if len(data) + len(chunk) > MAX_BYTES:
                    raise BoardError("Public board response exceeds limit")
                data.extend(chunk)
    return data.decode("utf-8-sig")


def _json(url, deadline):
    value = json.loads(_read(url, deadline))
    if not isinstance(value, dict):
        raise BoardError("Expected an employer feed object")
    return value


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _location(row):
    country = _text(row.get("country") or row.get("countryName") or row.get("countryCode"))
    if country.lower() == "in":
        country = "India"
    parts = (_text(row.get("city")), _text(row.get("state") or row.get("region")), country)
    return ", ".join(dict.fromkeys(p for p in parts if p))


def _posting_url(value, host, pattern):
    url = _text(value)
    if not url or len(url) > 2048 or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        return ""
    try:
        p = urlsplit(url)
    except ValueError:
        return ""
    if (p.scheme == "https" and p.netloc.lower() == host.lower()
            and not p.fragment and re.fullmatch(pattern, p.path, re.I | re.ASCII)):
        return url
    return ""


def _results(postings, received):
    # Workable repeats the same posting ID for each advertised city.
    unique = {}
    conflicts = set()
    invalid = len(postings) != received
    for job in postings:
        first = unique.setdefault(job.board_posting_id, job)
        if first is job:
            continue
        if (first.company, first.url, first.title) != (job.company, job.url, job.title):
            invalid = True
            conflicts.add(job.board_posting_id)
        elif job.location and job.location not in first.location.split("; "):
            first.location = "; ".join(filter(None, (first.location, job.location)))
    if invalid:
        raise SearchError("Board returned invalid or conflicting listings",
                          [job for key, job in unique.items() if key not in conflicts])
    return list(unique.values())


def _helpshift_role(title, location, text):
    # Other Keywords Studios teams also mention using Helpshift software.
    # Require a reviewed employer statement at the start of the Pune posting.
    return (location == "Pune, Maharashtra, India"
            and not re.search(r"\b(?:pooling|talent pool|expression of interest)\b", title, re.I)
            and " ".join(text.split()).startswith((
                "About the company Helpshift - A Keywords Studio,",
                "About Us Helpshift - A Keywords Studio,",
                "Company Overview Helpshift is a Keywords Studios company ",
            )))


def workable(slug: str, company: str) -> list[JobPosting]:
    _validate(slug, company, domain=True)
    # Workable's documented /api/accounts route redirects to this public
    # widget. Address the exact HTTPS host directly, without open redirects.
    data = _json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true",
                 time.monotonic() + 20)
    rows = data.get("jobs")
    if not _text(data.get("name")) or not isinstance(rows, list):
        raise BoardError("Workable returned an invalid account")
    if re.sub(r"\W", "", data["name"].casefold()) != re.sub(r"\W", "", company.casefold()):
        raise BoardError("Workable employer name changed. Review the account.")
    keywords = (slug, company, data["name"]) == ("keywords-intl1", "Keywords Studios", "Keywords Studios")
    excluded = set()
    postings = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title, code = _text(row.get("title")), _text(row.get("shortcode"))
        if not title or not re.fullmatch(r"[a-zA-Z0-9_-]+", code):
            continue
        path = rf"/(?:{re.escape(slug)}/)?j/{re.escape(code)}/?"
        link = (_posting_url(row.get("url"), "apply.workable.com", path)
                or _posting_url(row.get("application_url"), "apply.workable.com", path))
        if not link:
            continue
        mode = {"remote": "Remote", "on_site": "OnSite", "hybrid": "Hybrid"}.get(
            _text(row.get("workplace_type")).lower(), "Remote" if row.get("telecommuting") is True else "")
        text = html_to_text(_text(row.get("description")), limit=12001)
        location = _location(row)
        if keywords and not _helpshift_role(title, location, text):
            excluded.add(code)
        postings.append(JobPosting(
            source=f"workable:{slug}", company=company, board_posting_id=code,
            title=title, url=link, location=location, workplace_type=mode,
            requisition_id=_text(row.get("code")),
            posted_at=_iso_day(row.get("published_on")), employment_type=_text(row.get("employment_type")),
            description=text[:12000], description_is_summary=not text or len(text) > 12000,
        ))
    if keywords:
        # Workable may repeat an ID by location. Every copy must agree.
        for posting in postings:
            if posting.board_posting_id not in excluded:
                posting.department = "Helpshift"
    return _results(postings, len(rows))


def _smart_posting(row, slug, company):
    employer = row.get("company")
    if not isinstance(employer, dict) or _text(employer.get("identifier")).lower() != slug.lower():
        return None
    code, title = str(row.get("id") or ""), _text(row.get("name"))
    if not title or not re.fullmatch(r"[0-9]{1,30}", code):
        return None
    link = _posting_url(row.get("postingUrl"), "jobs.smartrecruiters.com",
                        rf"/{re.escape(slug)}/{code}(?:-[^/?#]+)?/?")
    if not link:
        return None
    location = row.get("location") or {}
    employment = row.get("typeOfEmployment") or {}
    sections = (row.get("jobAd") or {}).get("sections") or {}
    text = "\n\n".join(html_to_text(_text((sections.get(key) or {}).get("text")), limit=12001)
                        for key in ("jobDescription", "qualifications", "additionalInformation")).strip()
    return JobPosting(
        source=f"smartrecruiters:{slug}", board_posting_id=code, company=company,
        title=title, location=_location(location), url=link, requisition_id=_text(row.get("refNumber")),
        employment_type=_text(employment.get("label")), posted_at=_iso_day(row.get("releasedDate")),
        workplace_type=("Hybrid" if location.get("hybrid") is True
                        else "Remote" if location.get("remote") is True else ""),
        description=text[:12000], description_is_summary=not text or len(text) > 12000,
    )


def _smart_prior(slug, rows):
    """Reuse verified links from the private store only for this page's current IDs.

    No separate cache of employer content. Carry forward the existing text for
    scoring when the list omits it, including explicitly truncated descriptions.
    """
    if config.hosted() or not rows:
        return {}
    source = f"smartrecruiters:{slug}"
    identities = {employer_identity(source, "", key): (key, row) for key, row in rows.items()}
    placeholders = ",".join("?" for _ in identities)
    sql = ("SELECT fingerprint, url, posted_at, title, description, description_is_summary "
           f"FROM jobs WHERE source=? AND fingerprint IN ({placeholders})")
    prior = {}
    try:
        with closing(database.connect(config.DB_PATH, read_only=True, timeout=1)) as conn:
            for fp, link, day, title, description, summary in conn.execute(sql, (source, *identities)):
                key, current = identities[fp]
                if (not day or day != _iso_day(current.get("releasedDate"))
                        or title != _text(current.get("name")) or not isinstance(link, str)
                        or "?" in link or "#" in link or employer_identity("", link) != fp
                        or (current.get("postingUrl") and current["postingUrl"] != link)):
                    continue
                prior[key] = (link, description or "", bool(summary))
    except (sqlite3.Error, OSError):
        # Empty workspaces and unavailable local stores start with public detail checks.
        return {}
    return prior


def smartrecruiters(slug: str, company: str, *, global_fallback=False) -> list[JobPosting]:
    # Reuse one TLS connection for this employer's listing and its bounded details.
    with requests.Session() as client:
        client.trust_env = False
        token = _client.set(client)
        try:
            return _smartrecruiters(slug, company, global_fallback=global_fallback)
        finally:
            _client.reset(token)


def _wise_platform(row, now):
    """Wise's keyword endpoint also returns unrelated jobs mentioning the platform."""
    employer = row.get("company")
    posted = timestamp(row.get("releasedDate"))
    return (isinstance(employer, dict) and employer.get("identifier") == "Wise"
            and employer.get("name") == "Wise"
            and posted is not None and now - 90 * 86400 <= posted <= now
            and bool(re.search(r"\bWise Platform\b", _text(row.get("name")), re.I)))


def _smartrecruiters(slug: str, company: str, *, global_fallback=False) -> list[JobPosting]:
    """Prefer India. Only a confirmed empty page can trigger a reviewed global fallback."""
    _validate(slug, company)
    wise = (slug, company) == ("Wise", "Wise Platform")
    if not wise and (slug.casefold() == "wise" or company.casefold() == "wise platform"):
        raise BoardError("Only the reviewed Wise Platform scope is available on this tenant.")
    now = time.time()
    base = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"
    deadline = time.monotonic() + 40
    postings = []
    offset = details = 0
    expected_total = None
    seen = set()
    query = "q=Platform&" if wise else "country=in&"
    scoped_total = 0
    try:
        for page in range(MAX_PAGES):
            if page:
                time.sleep(.3)
            data = _json(f"{base}?{query}limit=100&offset={offset}", deadline)
            if (page == 0 and not wise and global_fallback and data.get("content") == []
                    and type(data.get("totalFound")) is int and data["totalFound"] == 0
                    and data.get("offset", 0) == 0):
                query = ""
                time.sleep(.3)
                data = _json(f"{base}?limit=100&offset=0", deadline)
            rows, total = data.get("content"), data.get("totalFound")
            if (not isinstance(rows, list) or type(total) is not int or total < 0
                    or (expected_total is not None and total != expected_total)
                    or data.get("offset", offset) != offset or len(rows) > 100
                    or offset + len(rows) > total or (not rows and offset < total)):
                raise BoardError("SmartRecruiters returned an inconsistent page")
            expected_total = total
            # The India feeds currently fit on one page. Prioritize newly
            # released roles if the public API omits posting links.
            def released(row):
                return (timestamp(row.get("releasedDate")) or 0) if isinstance(row, dict) else 0

            current = {}
            for row in sorted(rows, key=released, reverse=True):
                if not isinstance(row, dict) or (wise and not _wise_platform(row, now)):
                    continue
                key = str(row.get("id") or "")
                if not re.fullmatch(r"[0-9]{1,30}", key) or key in seen:
                    continue
                seen.add(key)
                current[key] = row
            scoped_total += len(current)
            prior = _smart_prior(slug, current)
            pending = []
            for key, row in current.items():
                if key in prior:
                    row = dict(row, postingUrl=prior[key][0])
                elif wise or not row.get("postingUrl"):
                    pending.append(key)
                    continue
                job = _smart_posting(row, slug, company)
                if job is not None:
                    if key in prior and not job.description:
                        job.description, job.description_is_summary = prior[key][1:]
                    postings.append(job)
            for key in pending[:MAX_DETAILS - details]:
                time.sleep(.3)
                # Ignore arbitrary ref URLs. Only request that posting on the
                # same explicitly configured public employer endpoint.
                details += 1
                try:
                    detail = _json(f"{base}/{key}", deadline)
                except requests.HTTPError as exc:
                    if getattr(exc.response, "status_code", None) in (404, 410):
                        if wise:
                            scoped_total -= 1
                        continue  # A role closed between the list and detail reads.
                    raise
                if str(detail.get("id")) == key:
                    if wise and (not _wise_platform(detail, now)
                                 or _text(detail.get("name")) != _text(current[key].get("name"))):
                        scoped_total -= 1
                        continue
                    job = _smart_posting(detail, slug, company)
                    if job is not None:
                        postings.append(job)
            offset += len(rows)
            if offset >= total:
                break
    except (requests.RequestException, BoardError, ValueError, AttributeError, TypeError) as exc:
        if postings:
            raise SearchError("SmartRecruiters check stopped early", postings) from exc
        raise
    if wise:
        if offset < total or (len(postings) < scoped_total and details >= MAX_DETAILS):
            raise DetailLimit("Reached the Wise Platform page or detail limit", postings)
        return _results(postings, scoped_total)
    if len(postings) < total and (details >= MAX_DETAILS or offset < total):
        raise DetailLimit("Reached the SmartRecruiters India page or detail limit", postings)
    return _results(postings, total)


def keka(slug: str, company: str) -> list[JobPosting]:
    """The public careers widget lists active roles for the default portal.

    Its published app (cdn.keka.com/careers/v/2026/scripts/app/app.min.js)
    uses the same portal base for the list and /jobdetails/{id} pages.
    """
    _validate(slug, company, domain=True)
    base = f"https://{slug}.keka.com/careers"
    rows = json.loads(_read(f"{base}/api/jobs/default/active", time.monotonic() + 20))
    if not isinstance(rows, list):
        raise BoardError("Keka returned an invalid active job list")
    postings = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        code, title = str(row.get("id") or ""), _text(row.get("title"))
        places = row.get("jobLocations") or []
        if not title or not re.fullmatch(r"[1-9][0-9]{0,24}", code) or not isinstance(places, list):
            continue
        locations = [_location(place) or _text(place.get("name"))
                     for place in places if isinstance(place, dict)]
        text = html_to_text(_text(row.get("description")), limit=12001)
        postings.append(JobPosting(
            source=f"keka:{slug}", company=company, board_posting_id=code,
            title=title, url=f"{base}/jobdetails/{code}", requisition_id=_text(row.get("jobNumber")),
            location="; ".join(dict.fromkeys(filter(None, locations))),
            posted_at=_iso_day(row.get("publishedOn")),
            description=text[:12000] or html_to_text(_text(row.get("excerpt"))),
            description_is_summary=not text or len(text) > 12000,
        ))
    return _results(postings, len(rows))


def breezy(slug: str, company: str) -> list[JobPosting]:
    """Published /json widget. Bare arrays alone don't verify a tenant."""
    _validate(slug, company, domain=True)
    host = f"{slug}.breezy.hr"
    rows = json.loads(_read(f"https://{host}/json", time.monotonic() + 20))
    if not isinstance(rows, list):
        raise BoardError("Breezy returned an invalid job list")
    postings = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        code, title = _text(row.get("id")), _text(row.get("name"))
        employer = row.get("company")
        if (not title or not re.fullmatch(r"[a-zA-Z0-9-]+", code) or not isinstance(employer, dict)
                or _text(employer.get("friendly_id")).casefold() != slug.casefold()):
            continue
        link = _posting_url(row.get("url"), host, rf"/p/{re.escape(code)}(?:-[^/?#]+)?/?")
        if not link:
            continue
        place = row.get("location") or {}
        locations = row.get("locations") or [place]
        if not isinstance(locations, list) or not isinstance(place, dict):
            continue
        names = [_text(p.get("name")) for p in locations if isinstance(p, dict)]
        postings.append(JobPosting(
            source=f"breezy:{slug}", company=company, board_posting_id=code, title=title, url=link,
            location="; ".join(dict.fromkeys(filter(None, names))) or _text(place.get("name")),
            workplace_type="Remote" if place.get("is_remote") is True else "",
            employment_type=_text((row.get("type") or {}).get("name")),
            posted_at=_iso_day(row.get("published_date")), description_is_summary=True,
        ))
    return _results(postings, len(rows))


def bamboohr(slug: str, company: str) -> list[JobPosting]:
    """Use the same JSON URL as the employer's /js/embed.js widget."""
    _validate(slug, company, domain=True)
    host = f"{slug}.bamboohr.com"
    data = _json(f"https://{host}/jobs/embed2.php?version=1.0.0&format=json", time.monotonic() + 20)
    departments = data.get("departments")
    if data.get("success") is not True or not isinstance(departments, list):
        raise BoardError("BambooHR returned an invalid widget")
    rows = []
    for department in departments:
        if not isinstance(department, dict) or not isinstance(department.get("positions"), list):
            raise BoardError("Missing BambooHR department positions")
        rows.extend(department["positions"])
    postings = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title, code = _text(row.get("name")), str(row.get("id") or "")
        if not title or not re.fullmatch(r"[0-9]{1,25}", code):
            continue
        link = _posting_url(row.get("url"), host, rf"/careers/{code}/?")
        if link:
            postings.append(JobPosting(
                source=f"bamboohr:{slug}", company=company, board_posting_id=code,
                title=title, url=link, location=_text(row.get("location")), description_is_summary=True,
            ))
    return _results(postings, len(rows))


def recruitee(slug: str, company: str) -> list[JobPosting]:
    """Public XML offer feed only. The Careers API requires a separate token."""
    _validate(slug, company, domain=True)
    host = f"{slug}.recruitee.com"
    xml = _read(f"https://{host}/api/offers.xml", time.monotonic() + 20)
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)", xml, re.I):
        raise BoardError("Unsupported XML declaration")
    root = ElementTree.fromstring(xml)
    # Some public Recruitee XML feeds wrap the array in a single Rails hash.
    if root.tag == "hash" and len(root) == 1 and root[0].tag == "offers":
        root = root[0]
    if root.tag != "offers" or any(node.tag != "offer" for node in root):
        raise BoardError("Recruitee returned an invalid offers feed")
    postings = []
    for node in root:
        row = {f.tag.replace("-", "_"): _text(f.text) for f in node}
        title, code = row.get("title"), row.get("id", "")
        link = _posting_url(row.get("careers_url") or row.get("url"), host, r"/o/[^/?#]+/?")
        if not title or not link or not re.fullmatch(r"[0-9]{1,25}", code):
            continue
        text = html_to_text("\n\n".join([row.get("description", ""), row.get("requirements", "")]),
                            limit=12001)
        postings.append(JobPosting(
            source=f"recruitee:{slug}", company=company, board_posting_id=code, title=title, url=link,
            location=_location(row) or row.get("location", ""), posted_at=_iso_day(row.get("published_at")),
            description=text[:12000], description_is_summary=not text or len(text) > 12000,
        ))
    return _results(postings, len(root))
