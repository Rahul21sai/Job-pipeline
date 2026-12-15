"""Keyless, publisher-attributed job feeds for the local workspace.

https://weworkremotely.com/remote-job-rss-feed
https://remoteok.com/faq
https://remotive.com/remote-jobs/api
https://github.com/remotive-com/remote-jobs-api

Keep the original listing URL for attribution. These are discovery leads.
Only Jobs in BLR needs HTML, from the supplied public results pages subject to
its current robots rules. No detail pages, application links or APIs there.
"""
from __future__ import annotations

import asyncio
from email.utils import parsedate_to_datetime
from html import unescape
import json
import re
import time
from threading import Lock
from urllib.parse import parse_qsl, urlsplit
from xml.etree import ElementTree

import httpx

from .. import config, market, watch
from . import crawl_pages
from .ats_boards import BoardError, _iso_day
from .base import JobPosting, canonical_job_url, html_to_text
from .extra_boards import SearchError, _posting_url, _read, _text

_WWR = "https://weworkremotely.com/remote-jobs.rss"
_REMOTEOK = "https://remoteok.com/api"
_REMOTIVE = "https://remotive.com/api/remote-jobs"
_BLR = ("https://jobsinblr.in/software-engineer-jobs/?exp=1-3", "https://jobsinblr.in/jobs/")
_REMOTIVE_INTERVAL = 6 * 3600
_remotive_lock = Lock()
_EXCLUDES_INDIA = re.compile(
    r"\b(?:usa?|united states|uk|united kingdom|canada|europe|eu|emea|latam|north america)"
    r"(?:[- ]based)?[- ]only\b|\b(?:no|except|excluding|not open to) (?:applicants from )?india\b",
    re.I,
)


def _receipt():
    # Only the timestamp is needed. No jobs, location history or account data.
    return config.ROOT / "private" / "remotive-last-success"


def _remotive_due():
    try:
        return time.time() >= _receipt().stat().st_mtime + _REMOTIVE_INTERVAL
    except FileNotFoundError:
        return True


def feeds(due_only=False):
    """Metadata for reports. Pass due_only=True when building the actual task list."""
    if config.hosted():
        return []
    results = [
        ("jobsinblr", "Jobs in BLR · Software engineering, 1–3 years and latest jobs", jobsinblr),
        ("weworkremotely", "We Work Remotely · India and worldwide", weworkremotely),
        ("remoteok", "Remote OK · India and worldwide", remoteok),
    ]
    if not due_only or _remotive_due():
        results.append(("remotive", "Remotive · India and worldwide", remotive))
    return results


def _current(rows, convert):
    """Distinguish a valid feed with no local matches from an unreadable feed."""
    if not isinstance(rows, list) or len(rows) > 1000:
        raise BoardError("Invalid public job feed")
    results = {}
    conflicts = set()
    invalid = False
    for row in rows:
        try:
            job = convert(row)
        except (ValueError, OverflowError):
            invalid = True
            continue
        if not job:
            continue
        first = results.setdefault(job.board_posting_id, job)
        if first.company != job.company or first.title != job.title:
            invalid = True
            conflicts.add(job.board_posting_id)
        elif not first.location and job.location:
            first.location = job.location
    if invalid:
        raise SearchError("Invalid or conflicting public job listings",
                          [job for key, job in results.items() if key not in conflicts])
    return list(results.values())


def _remote(source, identity, link, company, title, place, raw, posted,
            employment="", expires=None):
    if not (identity and link and title and company):
        raise ValueError
    if expires is not None and expires <= time.time():
        return None
    if not place:
        return None
    # Keep explicit India or unrestricted worldwide claims. "Remote" or
    # "Asia" alone do not establish eligibility. Descriptions can narrow it.
    location = "Remote - " + place
    description = html_to_text(raw, limit=12001)
    area = market.market_area(location, description, distinguish_worldwide=True)
    if area not in ("remote_india", "remote_worldwide") or _EXCLUDES_INDIA.search(title):
        return None
    return JobPosting(
        source=source, company=unescape(company), title=unescape(title),
        board_posting_id=identity, url=link, location=location,
        workplace_type="Remote", employment_type=employment, posted_at=posted,
        source_expires_at=expires, description=description[:12000],
        description_is_summary=not description or len(description) > 12000,
    )


def _rss_time(value):
    stamp = parsedate_to_datetime(value)
    if not stamp.tzinfo:
        raise ValueError
    return stamp


def _listing_link(value, host, pattern, *, tracking=False):
    link = _posting_url(value, host, pattern)
    parts = urlsplit(link)
    if not link or re.search(r"%(?:2f|5c|2e|25|0[0-9a-f])", parts.path, re.I):
        raise ValueError
    if parts.query and (not tracking or any(
            not key.startswith("utm_") for key, _ in parse_qsl(parts.query, keep_blank_values=True))):
        raise ValueError
    return link


def _wwr_item(item):
    company, _, title = _text(item.findtext("title")).partition(": ")
    link = _listing_link(item.findtext("link"), "weworkremotely.com",
                         r"/remote-jobs/[a-z0-9][a-z0-9_.%-]*/?", tracking=True)
    region = item.findtext("country") or item.findtext("state") or item.findtext("region")
    if region is None:
        raise ValueError
    expires = item.findtext("expires_at")
    published = item.findtext("pubDate")
    return _remote(
        "weworkremotely", canonical_job_url(link), link, company.strip(), title.strip(),
        region.strip(), _text(item.findtext("description")),
        _rss_time(published).date().isoformat() if published else "",
        _text(item.findtext("type")), int(_rss_time(expires).timestamp()) if expires else None,
    )


def weworkremotely():
    xml = _read(_WWR, time.monotonic() + 20)
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", xml, re.I):
        raise BoardError("Unsafe RSS declarations")
    root = ElementTree.fromstring(xml)
    if root.tag != "rss" or not root.findtext("channel/title"):
        raise BoardError("Missing public RSS feed")
    return _current(root.findall("channel/item"), _wwr_item)


def _json_item(row, *, remotive=False):
    if not isinstance(row, dict):
        raise ValueError
    identity = str(row.get("id"))
    if not re.fullmatch("[1-9][0-9]{0,23}", identity):
        raise ValueError
    if remotive:
        source, host = "remotive", "remotive.com"
        title, company, place, posted = "title", "company_name", "candidate_required_location", "publication_date"
        pattern = rf"/remote-jobs/[a-z0-9-]+/[a-z0-9_.%-]+-{identity}/?"
    else:
        source, host = "remoteok", "remoteok.com"
        title, company, place, posted = "position", "company", "location", "date"
        pattern = rf"/remote-jobs/(?:[a-z0-9_.%-]+-)?{identity}/?"
    link = _listing_link(row.get("url"), host, pattern)
    if place not in row:
        raise ValueError
    return _remote(source, identity, link, _text(row.get(company)), _text(row.get(title)),
                   _text(row.get(place)), _text(row.get("description")), _iso_day(row.get(posted)),
                   _text(row.get("job_type")).replace("_", " "))


def remoteok():
    rows = json.loads(_read(_REMOTEOK, time.monotonic() + 20))
    # The first object is the publisher's legal notice, never a job.
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict) or "legal" not in rows[0]:
        raise BoardError("Unexpected Remote OK feed")
    return _current(rows[1:], _json_item)


def remotive():
    # Remotive advises a maximum of four reads a day. The scan reservation
    # serializes workspace scans. Recheck here for callers with a stale task list.
    with _remotive_lock:
        if config.hosted() or not _remotive_due():
            raise BoardError("Remotive is not due for a new check")
        data = json.loads(_read(_REMOTIVE, time.monotonic() + 20))
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise BoardError("Unexpected Remotive feed")
        _receipt().parent.mkdir(parents=True, exist_ok=True)
        _receipt().touch()
        return _current(data["jobs"], lambda row: _json_item(row, remotive=True))


def _blr_card(row):
    # Some job cards list salary before location. Do not present it as a city.
    location = row.location if market.market_area(row.location) in ("india", "remote_india") else ""
    return JobPosting(
        source="jobsinblr", board_posting_id=row.job_id, company=row.company,
        title=row.title, location=location, workplace_type=row.workplace_type,
        employment_type=row.employment_type, url=row.url,
        description=row.description, description_is_summary=True,
    )


async def _blr_pages(address):
    from protego import Protego
    from ..blr_import import parse_import

    # Share one policy and pinned address across the two supplied URLs. The
    # generic single-page crawler would otherwise request robots.txt twice.
    async with asyncio.timeout(15):
        robots = await crawl_pages._get("https://jobsinblr.in/robots.txt", address, robots=True)
    rules = Protego.parse(robots)
    agent = crawl_pages._AGENT
    delay = max(1, rules.crawl_delay(agent) or 0)
    rate = rules.request_rate(agent)
    if rate:
        if rate.start_time or rate.end_time or rate.requests < 1:
            raise BoardError("Jobs in BLR request window needs review")
        delay = max(delay, rate.seconds / rate.requests)
    if delay > 15:
        raise BoardError("Jobs in BLR crawl delay exceeds the worker budget")
    rows = []
    failed = False
    for url in _BLR:
        if not rules.can_fetch(url, agent):
            failed = True
            continue
        await asyncio.sleep(delay)
        try:
            # Identical parser and posting IDs to a saved-page import.
            async with asyncio.timeout(15):
                html = await crawl_pages._get(url, address)
            rows.extend(parse_import(html=html))
        except watch.Limited:
            failed = True
            break
        except watch.WatchError as exc:
            failed = True
            if re.search(r"\b(?:401|403)\b", str(exc)):
                break
        except (ValueError, TimeoutError, httpx.HTTPError):
            failed = True
    jobs = _current(rows, _blr_card)
    if failed:
        raise SearchError("Incomplete Jobs in BLR search", jobs)
    return jobs


def jobsinblr():
    if config.hosted():
        raise BoardError("Public page checks run only in the local workspace")
    address = crawl_pages._resolve(crawl_pages._host(_BLR[0]))
    return asyncio.run(_blr_pages(address))
