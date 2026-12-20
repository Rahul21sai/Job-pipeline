"""Reviewed Phenom boards. Verify each public search hit against its live detail."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import html
import json
import re
import time

from .. import config, watch
from . import crawl_pages, extra_boards
from .base import JobPosting, html_to_text

# An exact link limits both the search and all subsequent detail requests.
TARGETS = {
    "bcg-technology": ("Boston Consulting Group", "https://careers.bcg.com/global/en", "BCG1US"),
    "maruti-suzuki": ("Maruti Suzuki", "https://careers.marutisuzuki.com/in/en", "MSIMSIIN"),
    "titan-company": ("Titan Company", "https://careers.titan.in/in/en", "TVPTITIN"),
    "virtusa": ("Virtusa", "https://www.virtusa.com/careers/job-search/global/en", "VIRVIRGLOBAL"),
    "xoriant": ("Xoriant", "https://careers.xoriant.com/in/en", "XAAXAAGB"),
    "ntt-global": ("NTT DATA", "https://careers.nttdata.com/global/en", "NTT1GLOBAL"),
    "idfc-first-bank": ("IDFC FIRST Bank", "https://careers.idfcfirst.bank.in/in/en", "IFBAIN"),
    "quest-global": ("QUEST Global", "https://careers.quest-global.com/global/en", "QGRQGAGLOBAL"),
}
MAX_DETAILS = 12
_TECH = "Technology and Engineering"


def _text(value):
    return " ".join(html.unescape(value).split()) if isinstance(value, str) else ""


def _block(page, key):
    if not isinstance(page, str) or len(page.encode()) > crawl_pages._MAX_HTML:
        return {}
    # The assignment contains JSON beside other scripts. Do not execute JavaScript.
    parts = list(re.finditer(r'"' + key + r'"\s*:\s*(?=\{)', page))
    if len(parts) != 1:
        return {}
    try:
        obj, _ = json.JSONDecoder().raw_decode(page, parts[0].end())
    except (ValueError, RecursionError):
        return {}
    if not isinstance(obj, dict) or obj.get("status") != 200 or not isinstance(obj.get("data"), dict):
        return {}
    return obj


def _external(row, slug):
    if not isinstance(row, dict) or row.get("siteType") != "external":
        return False
    visibility = row.get("jobVisibility", ["external"])
    if not isinstance(visibility, list) or "external" not in visibility:
        return False
    if slug == "bcg-technology" and row.get("category") != _TECH:
        return False
    for field in ("postingStatus", "atsStatus", "positionStatus", "jobStatus"):
        if row.get(field) is not None and _text(row[field]).lower() not in {"open", "active", "a", "posted"}:
            return False
    if any(row.get(key) for key in ("isExpired", "isJobExpired", "isClosed", "isJobClosed")):
        return False
    key, seq = row.get("jobId"), row.get("jobSeqNo")
    if slug in ("idfc-first-bank", "quest-global"):
        # Both tenants embed the public P-number in their external sequence.
        suffix = "ENIN" if slug == "idfc-first-bank" else "EXTERNALENGLOBAL"
        if (not isinstance(key, str) or not re.fullmatch(r"P-[0-9]{5,9}", key)
                or seq != f"{TARGETS[slug][2]}P{key[2:]}{suffix}"
                or (slug == "idfc-first-bank" and row.get("country") != "India")):
            return False
    return (isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{1,74}", key)
            and isinstance(seq, str) and seq.startswith(TARGETS[slug][2])
            and re.fullmatch(r"[A-Z0-9_-]{8,110}", seq)
            and 3 <= len(_text(row.get("title"))) <= 240)


def search_page(page, slug):
    obj = _block(page, "eagerLoadRefineSearch")
    jobs = obj.get("data", {}).get("jobs")
    total = obj.get("totalHits")
    if (not isinstance(jobs, list) or type(total) is not int or not 0 <= len(jobs) <= min(total, 100)
            or len(jobs) != obj.get("hits") or (total and not jobs)):
        raise watch.WatchError("Missing or inconsistent employer search results.")
    return [row for row in jobs if _external(row, slug)], total


def _places(row):
    parts = []
    locations = row.get("multi_location")
    for item in locations if isinstance(locations, list) else []:
        if isinstance(item, dict):
            place = ", ".join(filter(None, map(_text, (item.get("city"), item.get("state"), item.get("country")))))
        else:
            place = _text(item)
        if place and place not in parts:
            parts.append(place)
    return "; ".join(parts) or _text(row.get("location"))


def detail(page, hit, slug):
    obj = _block(page, "jobDetail")
    job = obj.get("data", {}).get("job")
    if obj.get("hits") != 1 or not _external(hit, slug) or not _external(job, slug):
        return None
    if any(job[k] != hit[k] for k in ("jobId", "jobSeqNo")):
        return None
    title = _text(job["title"])
    description = html_to_text(_text(job.get("description")))
    place = _places(job) or _places(hit)
    if description.lower().startswith("we are fetching job description for you"):
        return None
    if not place or len(description) < 40 or _text(hit["title"]) != title:
        return None
    try:
        posted = datetime.fromisoformat(job["postedDate"])
        if posted.tzinfo is None or posted > datetime.now(timezone.utc):
            return None
        deadlines = [datetime.fromisoformat(job[k]) for k in
                     ("expiryDate", "expirationDate", "postingEndDate", "closingDate") if job.get(k)]
        if any(t.tzinfo is None or t <= datetime.now(timezone.utc) for t in deadlines):
            return None
    except (KeyError, ValueError, TypeError, OverflowError):
        return None
    company, base, _ = TARGETS[slug]
    return JobPosting(source="static:" + slug, company=company, title=title, location=place[:500],
                      url=base + "/job/" + job["jobId"], description=description[:12000],
                      board_posting_id=job["jobSeqNo"], requisition_id=job["jobId"],
                      source_expires_at=int(min(deadlines).timestamp()) if deadlines else None,
                      posted_at=posted.date().isoformat(), employment_type=_text(job.get("type")))


async def _collect(url, slug, address, result):
    from protego import Protego

    agent = crawl_pages._AGENT
    host = crawl_pages._host(url)
    policy = Protego.parse(await crawl_pages._get(f"https://{host}/robots.txt", address, robots=True))
    delay = max(1.0, policy.crawl_delay(agent) or 0)
    rate = policy.request_rate(agent)
    if rate:
        if rate.start_time or rate.end_time or rate.requests < 1:
            raise watch.WatchError("Employer request window needs review.")
        delay = max(delay, rate.seconds / rate.requests)
    if delay > 15:
        raise watch.WatchError("Employer crawl delay exceeds the check budget.")

    async def read(link):
        if not policy.can_fetch(link, agent):
            raise watch.WatchError("Employer policy disallows the requested page.")
        await asyncio.sleep(delay)
        return await crawl_pages._get(link, address)

    first, total = search_page(await read(url), slug)
    # Keep checking the first page and advance the second page each hour.
    # Compare IDs since a site can silently ignore the requested offset.
    hour = int(time.time() // 3600)

    def rank(row):
        return "india" not in _places(row).casefold(), not re.search(
            r"engineer|software|developer|\bAI\b|data|cloud|architect", row["title"], re.I)

    first.sort(key=rank)
    # Check every row of the rotating page. Rotate the remaining budget on
    # page one too, so lower ranked rows cannot be permanently starved.
    head = max(1, MAX_DETAILS - 10)
    start = (hour * head) % max(1, len(first))
    first = first[start:] + first[:start]
    async def candidates():
        for hit in first[:head]:
            yield hit
        if total > 10:
            offset = 10 * (1 + hour % ((total - 1) // 10))
            other, _ = search_page(await read(f"{url}?from={offset}&s=1"), slug)
            for hit in sorted(other, key=rank):
                yield hit
        for hit in first[head:]:
            yield hit

    seen = set()
    async for row in candidates():
        key = row["jobId"]
        if key in seen:
            continue
        if len(seen) == MAX_DETAILS:
            break
        seen.add(key)
        try:
            page = await read(TARGETS[slug][1] + "/job/" + key)
        except watch.WatchError as exc:
            if str(exc) in {"Unexpected HTTP status 404.", "Unexpected HTTP status 410."}:
                continue
            raise
        if job := detail(page, row, slug):
            result.append(job)
    return total


def jobs(url, company, slug):
    if config.hosted() or slug not in TARGETS:
        raise watch.WatchError("This source requires a reviewed local employer.")
    owner, base, _ = TARGETS[slug]
    if owner != company or url != base + "/search-results":
        raise watch.WatchError("Employer or search URL does not match the reviewed source.")
    address = crawl_pages._resolve(crawl_pages._host(url))
    results = []

    async def check():
        async with asyncio.timeout(45):
            return await _collect(url, slug, address, results)

    try:
        total = asyncio.run(check())
    except Exception as exc:
        if not results:
            raise
        raise extra_boards.SearchError(exc, results) from exc
    if total > len(results):
        raise extra_boards.DetailLimit("Only individually verified employer search results are included.", results)
    return results
