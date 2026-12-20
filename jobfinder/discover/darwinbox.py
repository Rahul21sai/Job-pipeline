"""Employer-published openings with individual Darwinbox application links.

Only fetch the vetted employer pages. Darwinbox portals, scripts and application
links never receive a request from this adapter.
"""
from __future__ import annotations

import asyncio
from html.parser import HTMLParser
import json
import re

from .. import config
from . import crawl_pages
from .base import JobPosting
from .extra_boards import SearchError
from .static_jobs import ListingError, _GENERIC, _text

TARGETS = {
    "scripbox": ("Scripbox", "https://scripbox.com/pages/careers"),
    "sonataone": ("Sonata Software", "https://www.sonata-software.com/careers/explore"),
    "hrlendingkart": ("Lendingkart", "https://www.lendingkart.com/job"),
}
_SECOND = "https://www.lendingkart.com/job/page/2"
_DETAIL = re.compile(r"https://([a-z0-9-]+)\.darwinbox\.in/ms/candidatev2/main/careers/"
                     r"jobDetails/(a[0-9a-f]{13})(?:\?from=all)?")


def _sonata(payload):
    """Read the same job array that powers the employer's 'Show more' button."""
    match = re.search(r'"jobs":\s*(?=\[)', payload)
    if not match:
        return
    try:
        rows, _ = json.JSONDecoder().raw_decode(payload, match.end())
    except (ValueError, RecursionError):
        return
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("locations"), list):
            continue
        places = [_text(p.get("label")) for p in row["locations"] if isinstance(p, dict)]
        yield dict(title=row.get("title"), url=row.get("url"), id=row.get("id"),
                   location="; ".join(dict.fromkeys(filter(None, places))),
                   req=_text(row.get("code")), employment=_text(row.get("type")),
                   remote=row.get("remote") is True)


class _Cards(HTMLParser):
    def __init__(self, slug):
        super().__init__()
        self.slug = slug
        self.rows = []
        self.card = None
        self.depth = 0
        self.meta = 0
        self.capture = ""
        self.next_page = False
        self.chunks = []
        self.script = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        href = attrs.get("href") or ""
        if self.slug == "sonataone":
            self.script = tag == "script"
        elif self.slug == "scripbox":
            if tag == "a":
                self.card = {"url": href, "meta": []} if "jobrow" in classes else None
                self.meta = 0
                self.capture = ""
            elif self.card is not None:
                if tag == "h3" and "jt" in classes:
                    self.capture = "title"
                elif tag == "div":
                    self.meta = "meta" in classes
                elif tag == "span" and self.meta:
                    self.card["meta"].append("")
                    self.capture = "meta"
        elif tag == "link" and attrs.get("rel") == "next" and href == _SECOND:
            self.next_page = True
        elif tag == "div":
            if {"e-loop-item", "type-job", "status-publish"}.issubset(classes):
                places = [c.removeprefix("job-location-").replace("-", " ").title()
                          for c in classes if c.startswith("job-location-")]
                self.card = {"location": "; ".join(places)}
                self.depth = 1
                self.capture = ""
            elif self.card is not None:
                self.depth += 1
        elif self.card is not None:
            if tag == "h2" and "elementor-heading-title" in classes:
                self.capture = "title"
            elif tag == "a" and "elementor-button-link" in classes:
                self.card["url"] = href

    def handle_data(self, data):
        if self.script and data.startswith("self.__next_f.push(") and data.endswith(")"):
            try:
                chunk = json.loads(data[len("self.__next_f.push("):-1])
            except (ValueError, RecursionError):
                return
            if (isinstance(chunk, list) and len(chunk) == 2 and chunk[0] == 1
                    and isinstance(chunk[1], str)):
                self.chunks.append(chunk[1])
        elif self.card is not None and self.capture == "title":
            self.card["title"] = self.card.get("title", "") + data
        elif self.card is not None and self.capture == "meta":
            self.card["meta"][-1] += data

    def handle_endtag(self, tag):
        if tag == "script":
            self.script = False
        if self.card is None:
            return
        if tag in ("h2", "h3", "span"):
            self.capture = ""
        if self.slug == "scripbox":
            if tag == "div":
                self.meta = 0
            if tag != "a":
                return
            meta = self.card["meta"]
            if len(meta) == 3:
                self.card.update(location=meta[1], employment=meta[2])
        elif tag == "div":
            self.depth -= 1
            if self.depth:
                return
        else:
            return
        self.rows.append(self.card)
        self.card = None


def _target(slug, company):
    target = TARGETS.get(slug)
    if not target or company != target[0]:
        raise ListingError("Unrecognized Darwinbox employer.")
    return target[1]


def extract(html, slug, company):
    """Return verified listings and whether the reviewed second page was linked."""
    _target(slug, company)
    if not isinstance(html, str) or len(html.encode("utf-8")) > crawl_pages._MAX_HTML:
        raise ListingError("Invalid or oversized employer page.")
    parser = _Cards(slug)
    parser.feed(html)
    parser.close()
    rows = _sonata("".join(parser.chunks)) if slug == "sonataone" else parser.rows
    found = {}
    for row in rows:
        title = _text(row.get("title"))
        url = _text(row.get("url"))
        match = _DETAIL.fullmatch(url)
        if (not match or match[1] != slug or row.get("id", match[2]) != match[2]
                or not 3 <= len(title) <= 240 or not title.isprintable() or _GENERIC.fullmatch(title)):
            continue
        found[match[2]] = JobPosting(
            source=f"darwinbox:{slug}", company=company, title=title, url=url,
            board_posting_id=match[2], location=_text(row.get("location"))[:500],
            employment_type=_text(row.get("employment"))[:100], description_is_summary=True,
            requisition_id=row.get("req", "")[:80], workplace_type="remote" if row.get("remote") else "",
        )
        if len(found) > crawl_pages._MAX_ROWS:
            raise ListingError("Employer page exceeds the listing limit.")
    return list(found.values()), parser.next_page


def jobs(slug, company) -> list[JobPosting]:
    if config.hosted():
        raise ListingError("Employer listing checks run only in the local workspace.")
    url = _target(slug, company)
    address = crawl_pages._resolve(crawl_pages._host(url))
    found = {}
    for target in (url, _SECOND):
        page = crawl_pages.Page(slug, company, target, "", "", "")
        try:
            rows, more = extract(asyncio.run(crawl_pages._fetch(page, address)), slug, company)
            if not rows:
                raise ListingError("No verified Darwinbox listings. Review the employer page format.")
        except Exception as exc:
            if found:
                raise SearchError(exc, list(found.values())) from exc
            raise
        found.update((row.board_posting_id, row) for row in rows)
        if not more or slug != "hrlendingkart":
            break
    return list(found.values())
