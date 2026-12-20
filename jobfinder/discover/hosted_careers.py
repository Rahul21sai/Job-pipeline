"""Employer-reviewed public jobs on Teamtailor, Factorial and Deel.

Read one fixed employer board per check. Never execute scripts, follow posting
links, or infer an application URL from a name, title or internal job ID.
"""
from __future__ import annotations

import asyncio
from html.parser import HTMLParser
import json
import re
from urllib.parse import urljoin

from .. import config
from . import crawl_pages, static_jobs
from .base import JobPosting

TARGETS = {
    "crunchbase": ("Crunchbase", "https://crunchbase.na.teamtailor.com/jobs"),
    "funplus": ("FunPlus", "https://funplus.factorialhr.com/embed/jobs"),
    "klarna": ("Klarna", "https://jobs.deel.com/klarna"),
}
_TEAMTAILOR = re.compile(r"https://crunchbase\.na\.teamtailor\.com/jobs/(\d{5,12})-[a-z0-9-]{2,250}")
_FACTORIAL = re.compile(r"/embed/job_posting/[a-z0-9-]{2,250}-(\d{5,12})")
_DEEL = re.compile(r"https://jobs\.deel\.com/klarna/job-details/(" + static_jobs._UUID + r")/overview")
_CLOSED = re.compile(r"\b(?:position filled|no longer accepting|job expired|job closed|lorem ipsum)\b", re.I)


def _object(value):
    return value if isinstance(value, dict) else {}


def _objects(value):
    return (item for item in value if isinstance(item, dict)) if isinstance(value, list) else ()


class _Board(HTMLParser):
    """Collect only published cards or JSON data. Ignore other page content."""

    def __init__(self, slug):
        super().__init__()
        self.slug = slug
        self.heading = self.office = self.canonical = ""
        self.rows = []
        self.card = None
        self.field = ""
        self.script = None
        self.links = {}
        self.chunks = []

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "title":
            self.field = "heading"
        if self.slug == "klarna":
            if tag == "link" and attr.get("rel") == "canonical":
                self.canonical = attr.get("href")
            if tag == "script":
                self.script = attr.get("type", "")
            return
        if tag == "h3" and "factorial__headingFontFamily" in (attr.get("class") or "").split():
            self.office = ""
            self.field = "office"
        if tag == "li":
            self.card = {"path": attr.get("data-job-postings-url"), "text": [], "title": [],
                         "place": attr.get("data-location-key"), "link": "", "location": ""}
        if self.card is None:
            return
        if tag == "a":
            self.card["link"] = attr.get("href") or ""
            if self.slug == "crunchbase":
                self.field = "title"
        if tag == "span" and attr.get("title"):
            self.card["location"] = attr["title"]
        if tag == "div" and "factorial__headingFontFamily" in (attr.get("class") or "").split():
            if self.slug == "funplus":
                self.field = "title"

    def handle_data(self, data):
        if self.slug == "klarna" and self.script is not None:
            self._json(data)
        elif self.field == "heading":
            self.heading += data
        elif self.field == "office":
            self.office += data
        elif self.card is not None:
            self.card["text"].append(data)
            if self.field == "title":
                self.card["title"].append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self.script = None
        if tag in ("title", "h3", "a", "div", "li"):
            self.field = ""
        if tag != "li" or self.card is None:
            return
        item, self.card = self.card, None
        text = static_jobs._text(" ".join(item["text"]))
        if _CLOSED.search(text):
            return
        link = item["link"]
        if self.slug == "funplus":
            match = _FACTORIAL.fullmatch(link)
            if not match or link != item["path"] or "Apply now" not in text:
                return
            link = urljoin(TARGETS[self.slug][1], link)
            location = self.office if item["place"] else ""
        else:
            match = _TEAMTAILOR.fullmatch(link)
            if not match:
                return
            location = item["location"]
        arrangement = "remote" if "Fully Remote" in text else "hybrid" if "Hybrid" in text else ""
        self.rows.append((match[1], link, " ".join(item["title"]), location, arrangement, ""))

    def _json(self, data):
        try:
            if self.script == "application/ld+json":
                schema = _object(json.loads(data))
                if schema.get("@type") != "ItemList":
                    return
                for item in _objects(schema.get("itemListElement")):
                    link = item.get("url")
                    if item.get("@type") == "ListItem" and isinstance(link, str) and (m := _DEEL.fullmatch(link)):
                        self.links[m[1]] = link
            elif data.startswith("self.__next_f.push(") and data.endswith(")"):
                block = json.loads(data[len("self.__next_f.push("):-1])
                if isinstance(block, list) and len(block) == 2 and block[0] == 1 and isinstance(block[1], str):
                    self.chunks.append(block[1])
        except (ValueError, RecursionError):
            return

    def deel(self):
        # Only use the intersection of published ItemList URLs and board cards.
        data = "".join(self.chunks)
        marker = '"jobPostings":'
        if (self.canonical != TARGETS["klarna"][1] or '"preferredOrganizationName":"Klarna"' not in data
                or data.count(marker) != 1):
            return
        try:
            rows, end = json.JSONDecoder().raw_decode(data, data.index(marker) + len(marker))
        except (ValueError, RecursionError):
            return
        if not data.startswith(',"orgSlug":"klarna"', end):
            return
        for item in _objects(rows):
            token = item.get("id")
            job = _object(item.get("job"))
            if (not isinstance(token, str) or token not in self.links or not job.get("id")
                    or job["id"] != item.get("jobId") or item.get("isPublished") is False):
                continue
            places = []
            for pair in _objects(job.get("jobLocations")):
                place = _object(pair.get("location"))
                names = [static_jobs._text(x) for x in (place.get("name"), _object(place.get("country")).get("name"))]
                places.append(", ".join(dict.fromkeys(filter(None, names))))
            types = [static_jobs._text(_object(t.get("employmentType")).get("name"))
                     for t in _objects(job.get("jobEmploymentTypes"))]
            mode = static_jobs._text(job.get("workArrangementEnum")).lower()
            self.rows.append((token, self.links[token], item.get("title"), "; ".join(dict.fromkeys(places)),
                              mode if mode in {"remote", "hybrid", "on_site"} else "", ", ".join(types)))


def extract(html, url, company, slug):
    if (TARGETS.get(slug) != (company, url) or not isinstance(html, str)
            or len(html.encode("utf8", "replace")) > crawl_pages._MAX_HTML):
        return []
    parser = _Board(slug)
    parser.feed(html)
    parser.close()
    if slug == "klarna":
        parser.deel()
    elif static_jobs._text(parser.heading) != {
            "funplus": "FunPlus - Job offers, offices and team",
            "crunchbase": "Current job openings - Crunchbase"}[slug]:
        return []
    jobs = {}
    for token, link, role, location, mode, employment in parser.rows:
        title = static_jobs._text(role)
        if (not 3 <= len(title) <= 240 or not title.isprintable() or static_jobs._GENERIC.fullmatch(title)
                or _CLOSED.search(title) or "<" in title or ">" in title):
            continue
        jobs[token] = JobPosting(source="static:" + slug, company=company, title=title,
                                 url=link, board_posting_id=token,
                                 location=static_jobs._text(location)[:500], workplace_type=mode,
                                 employment_type=employment[:100], description_is_summary=True)
        if len(jobs) > crawl_pages._MAX_ROWS:
            raise static_jobs.ListingError("Employer page exceeds the listing limit.")
    return list(jobs.values())


def jobs(url, company, slug):
    if config.hosted() or TARGETS.get(slug) != (company, url):
        raise static_jobs.ListingError("Expected a reviewed local employer board.")
    page = crawl_pages.Page(slug, company, url, "", "", "")
    address = crawl_pages._resolve(crawl_pages._host(url))
    html = asyncio.run(crawl_pages._fetch(page, address))
    rows = extract(html, url, company, slug)
    if not rows:
        raise static_jobs.ListingError("No verified listings found on this employer board.")
    return static_jobs._check_details(rows, config.ROOT / "private/company-review")
