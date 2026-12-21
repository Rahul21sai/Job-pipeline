"""Employer-published job indexes and active PyjamaHR job details.

Only reviewed indexes and fixed Rentomojo details are requested. The job
links on the Rupeek, Remote and Scaler indexes never receive requests.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import re
from urllib.parse import urljoin

import httpx

from .. import config, watch
from . import enterprise_cards, extra_boards, static_jobs
from .base import JobPosting, html_to_text
from .reviewed_careers import _Page, _text, _INACTIVE


_RENT = "https://jobs.pyjamahr.com/rentomojo/"
_DETAILS = (
    "customer-experience-executive-9",
    "retail-sales-executive-27",
    "home-appliances-trainer-2",
)
TARGETS = {
    "rupeek": ("Rupeek", "https://rupeek.com/careers"),
    "remotecom": ("Remote", "https://remote.com/openings"),
    "scaler": ("Scaler", "https://www.scaler.com/careers"),
    "rentomojo": ("Rentomojo", _RENT + _DETAILS[0]),
}
_REMOTE = re.compile(r"https://apply\.remote\.com/jobs/([a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12})")
_SCALER = re.compile(r"/careers/([a-z0-9]+(?:-[a-z0-9]+){1,20})")


def _post(slug, key, title, link, location, **other):
    return JobPosting(source="static:" + slug, company=TARGETS[slug][0], title=title,
                      board_posting_id=key, url=link, location=location,
                      description_is_summary=not other.get("description"), **other)


def _remote(page):
    if _text(page.find(".//title")) != "Join our team | Remote":
        return
    for section in page.iter("section"):
        header = section.find("./div/h2")
        name = section.get("aria-labelledby", "")
        if (not name.startswith("department-ats:department:") or header is None
                or header.get("id") != name):
            continue
        for anchor in section.findall("./ul/li/a"):
            url = anchor.get("href", "")
            key = _REMOTE.fullmatch(url)
            titles = [_text(s) for s in anchor.iter("span")
                      if any(c.endswith("_title") for c in s.get("class", "").split())]
            if key and len(titles) == 1 and not _INACTIVE.search(_text(anchor)):
                # Region/timezone constraints are role-specific. Keep the full title.
                yield _post("remotecom", key[1], titles[0], url, "Remote",
                            workplace_type="remote", department=_text(header))


def _recent(age, limit):
    match = re.fullmatch(r"(?:about )?(\d{1,5}) (minute|hour|day|week|month)s? ago", age)
    if not match:
        return False
    days = {"minute": 1 / 1440, "hour": 1 / 24, "day": 1, "week": 7, "month": 31}
    return int(match[1]) * days[match[2]] < limit


def _scaler(page):
    if _text(page.find(".//title")) != "Careers | Scaler":
        return
    for card in page.iter("div"):
        if "opening__blocks__one" not in card.get("class", "").split():
            continue
        anchor = card.find("a")
        if anchor is None:
            continue
        path = anchor.get("href", "")
        key = _SCALER.fullmatch(path)
        title = _text(anchor.find("./div/h3[@class='opening__blocks__heading']"))
        meta = _text(anchor.find("./div[@class='opening__blocks__bottom']/p")).rsplit(" - ", 2)
        age = _text(anchor.find("p"))
        if (key and len(meta) == 3 and all(meta) and not _INACTIVE.search(_text(card))
                and age.startswith("Posted ") and _recent(age[7:], 365)):
            yield _post("scaler", key[1], title, urljoin(TARGETS["scaler"][1], path),
                        meta[1], department=meta[0], employment_type=meta[2])


def _rupeek(page):
    if _text(page.find(".//title")) != "Join our team | Rupeek | Careers":
        return
    for anchor in page.iter("a"):
        url = anchor.get("href", "")
        key = re.fullmatch(r"https://www\.linkedin\.com/jobs/view/[a-z0-9-]+-at-rupeek-(\d{9,12})", url)
        meta = [_text(p) for p in anchor.findall("./div/p")]
        if (key and len(meta) == 3 and meta[1].startswith("Location: ")
                and _recent(meta[2], 31)):
            yield _post("rupeek", key[1], meta[0], url, meta[1].removeprefix("Location: "))


def _streamed(html):
    # Next streams the actual employer cards in a React suspense fragment.
    # Include a fragment only when its matching placeholder and commit exist.
    fragments = list(re.finditer(r'<div hidden id="S:(\d{1,6})">', html))
    if len(fragments) > 32:
        return html
    for match in fragments:
        key = match[1]
        placeholder = f'<template id="B:{key}"></template>'
        commit = f'<script>$RC("B:{key}","S:{key}")</script>'
        if html.count(match[0]) == 1 and placeholder in html[:match.start()] and commit in html[match.end():]:
            html = html.replace(match[0], "<div>", 1)
    return html


def _rentomojo(page, url):
    canonical = page.find(".//link[@rel='canonical']")
    records = page.findall(".//script[@type='application/ld+json']")
    if canonical is None or canonical.get("href") != url or len(records) != 1:
        return
    try:
        row = json.loads(records[0].text or "")
        start = datetime.fromisoformat(row["datePosted"])
        end = datetime.fromisoformat(row["validThrough"])
        key = str(row["identifier"]["value"])
        company = row["hiringOrganization"]["name"]
        location = row["jobLocation"]["address"]["addressLocality"]
        title = row["title"]
    except (TypeError, ValueError, KeyError, RecursionError):
        return
    current = datetime.now(timezone.utc)
    if (row.get("@type") != "JobPosting" or company != "Rentomojo" or row.get("directApply") is not True
            or not start.tzinfo or not end.tzinfo or not start <= current < end
            or not re.fullmatch(r"\d{4,12}", key) or not isinstance(title, str)
            or not isinstance(location, str) or not location.strip()
            or _text(page.find(".//title")) != title + " | Apply now"
            or not any(_text(a) == "Apply" and a.get("href", "").startswith(
                "/careers?company=Rentomojo&job_id=" + key + "&") for a in page.iter("a"))):
        return
    desc = row.get("description")
    description = html_to_text(desc, limit=12000) if isinstance(desc, str) else ""
    yield _post("rentomojo", key, title, url, location, posted_at=start.date().isoformat(),
                source_expires_at=int(end.timestamp()), description=description)


def _unique(jobs):
    valid, conflicts = {}, set()
    for job in jobs:
        if (not 3 <= len(job.title) <= 180 or not job.title.isprintable()
                or _INACTIVE.search(job.title) or static_jobs._GENERIC.fullmatch(job.title)):
            continue
        key = job.board_posting_id
        if key in valid and valid[key] != job:
            conflicts.add(key)
        valid[key] = job
    return [v for k, v in valid.items() if k not in conflicts]


def extract(html, url, slug):
    if slug not in TARGETS:
        return []
    if slug == "rentomojo":
        if url not in {_RENT + path for path in _DETAILS}:
            return []
        return _unique(_rentomojo(_Page(html).root, url))
    if url != TARGETS[slug][1]:
        return []
    if slug == "rupeek":
        return _unique(_rupeek(_Page(_streamed(html)).root))
    parser = {"scaler": _scaler, "remotecom": _remote}[slug]
    return _unique(parser(_Page(html).root))


async def _check(url, slug):
    read = await enterprise_cards._reader(url)
    if slug != "rentomojo":
        rows = extract(await read(url), url, slug)
        if not rows:
            raise watch.WatchError("No verifiable employer job cards.")
        return rows
    rows = []
    for path in _DETAILS:
        detail = _RENT + path
        try:
            rows.extend(extract(await read(detail), detail, slug))
        except (watch.WatchError, httpx.HTTPError) as exc:
            if str(exc) in {"Unexpected HTTP status 404.", "Unexpected HTTP status 410."}:
                continue
            if not rows:
                raise
            raise extra_boards.DetailLimit("PyjamaHR job checks interrupted.", _unique(rows)) from exc
    return _unique(rows)


def jobs(url, company, slug):
    if config.hosted() or TARGETS.get(slug) != (company, url):
        raise watch.WatchError("Unapproved employer page.")
    base = config.ROOT / "private/company-review"
    try:
        rows = asyncio.run(asyncio.wait_for(_check(url, slug), 90))
    except extra_boards.DetailLimit as exc:
        raise extra_boards.DetailLimit(str(exc), static_jobs._check_details(exc.postings, base)) from exc
    return static_jobs._check_details(rows, base)
