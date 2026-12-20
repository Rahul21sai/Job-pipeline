"""Reviewed India employer pages with structured public vacancy data.

Zoho Recruit embeds a JSON list on the public careers page. No login, browser
state or candidate APIs are used. Indium's older format requires an additional
public detail page check in place of the normal publication flag.
"""
from __future__ import annotations

import asyncio
from html.parser import HTMLParser
import json
import re
from urllib.parse import urlsplit

from .. import config
from .ats_boards import BoardError
from .base import JobPosting, html_to_text
from .extra_boards import SearchError

PLATFORMS = ("zoho", "zoho-in")
_TENANT = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


class _ZohoPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.board_url = ""
        self.jobs = []

    def handle_starttag(self, tag, attrs):
        if tag not in ("input", "meta"):
            return
        row = dict(attrs)
        if tag == "meta" and row.get("property") == "og:url":
            self.board_url = row.get("content") or ""
        if tag == "input" and row.get("id") == "jobs":
            self.jobs.append(row.get("value") or "")


def _host(slug, provider="zoho"):
    if provider not in PLATFORMS or not isinstance(slug, str) or not _TENANT.fullmatch(slug):
        raise BoardError("Invalid Zoho Recruit tenant.")
    suffix = "in" if provider == "zoho-in" else "com"
    return f"{slug}.zohorecruit.{suffix}"


def _path(slug, provider):
    # Zoho's public site names are case-sensitive. Do not follow redirects
    # or fall back to another region if the registered site is unavailable.
    if (provider, slug) == ("zoho-in", "go-yubi"):
        return "/jobs/careers"
    return "/jobs/Careers"


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _listing_rows(html, slug, provider):
    """Require the canonical tenant and a typed public listing array, even when empty."""
    host = _host(slug, provider)
    site = _path(slug, provider)
    page = _ZohoPage()
    page.feed(html)
    page.close()
    parsed = urlsplit(page.board_url)
    if (parsed.scheme != "https" or parsed.netloc != host or parsed.path.rstrip("/") != site
            or len(page.jobs) != 1):
        raise BoardError("Missing or mismatched Zoho Recruit careers page.")
    try:
        rows = json.loads(page.jobs[0])
    except ValueError as error:
        raise BoardError("Invalid Zoho Recruit vacancy data.") from error
    if not isinstance(rows, list):
        raise BoardError("Expected a Zoho Recruit vacancy list.")

    return rows


def extract(html, slug, company, *, provider="zoho"):
    host = _host(slug, provider)
    site = _path(slug, provider)
    rows = _listing_rows(html, slug, provider)
    postings = {}
    incomplete = False
    for row in rows:
        if not isinstance(row, dict) or type(row.get("Publish")) is not bool:
            incomplete = True
            continue
        if not row["Publish"] or row.get("Is_Locked") is True:
            continue
        title = _text(row.get("Posting_Title"))
        job_id = _text(row.get("id"))
        # The numeric opening ID, not the title slug, identifies the posting.
        path = re.sub(r"[^a-zA-Z0-9]+", "-", title).strip("-")
        if not re.fullmatch(r"[0-9]{1,32}", job_id) or not path:
            incomplete = True
            continue
        city, country = _text(row.get("City")), _text(row.get("Country"))
        if country == "IN":
            country = "India"
        experience = html_to_text(_text(row.get("Work_Experience")), limit=200)
        postings[job_id] = JobPosting(
            source=f"{provider}:{slug}", company=company, title=title, board_posting_id=job_id,
            url=f"https://{host}{site}/{job_id}/{path}?source=CareerSite",
            location=", ".join(filter(None, (city, country))),
            employment_type=_text(row.get("Job_Type")),
            description=f"Work experience: {experience}" if experience else "",
            description_is_summary=True,
        )
    if incomplete:
        raise SearchError("Some Zoho Recruit listings could not be verified.", list(postings.values()))
    return list(postings.values())


def _jobs(slug, company, provider):
    from . import crawl_pages

    if config.hosted():
        raise BoardError("Zoho Recruit checks run only in the local workspace.")
    url = f"https://{_host(slug, provider)}{_path(slug, provider)}"
    page = crawl_pages.Page(slug, company, url, "", "", "")
    address = crawl_pages._resolve(crawl_pages._host(url))
    html = asyncio.run(crawl_pages._fetch(page, address))
    if (provider, slug) == ("zoho", "indiumsoft"):
        from .zoho import indium

        def detail(target):
            job = crawl_pages.Page(slug, company, target, "", "", "")
            return asyncio.run(crawl_pages._fetch(job, address))

        return indium(_listing_rows(html, slug, provider), company, detail)
    return extract(html, slug, company, provider=provider)


def zoho(slug, company):
    return _jobs(slug, company, "zoho")


def zoho_in(slug, company):
    return _jobs(slug, company, "zoho-in")
