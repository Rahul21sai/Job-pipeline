"""Employer-linked Trakstar and Freshteam cards. No scripts or inferred job URLs."""
from __future__ import annotations

import asyncio
from html.parser import HTMLParser
import re
from urllib.parse import urljoin

from .. import config
from . import crawl_pages, observed_cards, static_jobs
from .base import JobPosting


TARGETS = {
    "loginext": ("LogiNext", "https://loginext.hire.trakstar.com/"),
    "ninjacart": ("Ninjacart", "https://ninjacart.freshteam.com/jobs"),
    "bookmyshow": ("BookMyShow", "https://bookmyshow.hire.trakstar.com/"),
    "whatfix": ("Whatfix", "https://whatfix101.hire.trakstar.com/"),
    "moengage": ("MoEngage", "https://moengage.hire.trakstar.com/"),
    "exotel": ("Exotel", "https://exotel.hire.trakstar.com/"),
    "peppercontent": ("Pepper Content", "https://peppercontent-talent.freshteam.com/jobs"),
}
_FRESH = {"peppercontent", "ninjacart"}
_TRAKSTAR = re.compile(r"/jobs/([a-z0-9]{6,14})/")
_FRESHTEAM = re.compile(r"/jobs/([a-zA-Z0-9_-]{12})/[a-z0-9]+(?:-[a-z0-9]+)*")
_CLOSED = re.compile(r"\b(?:expired|filled|closed|no longer available|no longer accepting|"
                     r"talent pool|general application|future opportunities)\b", re.I)


class _Board(HTMLParser):
    def __init__(self, slug):
        super().__init__()
        self.slug = slug
        self.stack = []
        self.card = None
        self.rows = []
        self.nodes = 0
        self.head = []

    def handle_starttag(self, tag, attrs):
        self.nodes += 1
        if self.nodes > 50000 or len(self.stack) > 160 or len(self.rows) > crawl_pages._MAX_ROWS:
            raise static_jobs.ListingError("Employer page exceeds parser limits.")
        if tag == "br" and self.card and self.stack[-1][1] == "location":
            self.card["location"].append("|")
        if tag in static_jobs._VOID:
            return
        a = {k: v or "" for k, v in attrs}
        classes = a.get("class", "").split()
        field = self.stack[-1][1] if self.stack else ""
        if (field == "skip" or tag in {"template", "script", "svg", "style", "noscript"}
                or "hidden" in a or "disabled" in a or a.get("aria-hidden") == "true"
                or a.get("aria-disabled") == "true" or "disabled" in classes or "hidden" in classes
                or observed_cards._HIDDEN.search(a.get("style", ""))):
            self.stack.append((tag, "skip"))
            return
        trak = self.slug not in _FRESH
        if trak:
            start = tag == "div" and "js-careers-page-job-list-item" in classes
        else:
            start = tag == ("a" if self.slug == "peppercontent" else "li") and "heading" in classes
        if start and self.card is None:
            self.card = dict(depth=len(self.stack), path=a.get("data-href"), links=[], body=[], fields=set())
            if self.slug == "peppercontent":
                self.card.update(label=a.get("data-portal-title"), place=a.get("data-portal-location", ""))
        elif tag == "title" and self.card is None:
            field = "head"
        if self.card is not None:
            c = self.card
            if len(attrs) != len(a) or (start and c["depth"] != len(self.stack)):
                c["bad"] = True
            if tag == "a":
                c["links"].append(a.get("href", ""))
            key = ""
            if trak:
                if tag == "h3" and "js-job-list-opening-name" in classes:
                    key = "title"
                    c["label"] = a.get("title")
                elif tag == "div" and "js-job-list-opening-loc" in classes:
                    key = "location"
                    c["place"] = a.get("title")
                elif tag == "div" and "js-job-list-opening-meta" in classes:
                    key = "employment"
            elif self.slug == "peppercontent":
                if tag == "div":
                    if "pc-job-title" in classes:
                        key = "title"
                    elif "location-info" in classes:
                        key = "location"
                    elif "pc-job-action" in classes:
                        key = "action"
            elif tag == "a":
                for cls, name in (("job-title", "title"), ("job-desc", "summary"), ("location-info", "location")):
                    if cls in classes:
                        key = name
                        break
            if key:
                if key in c["fields"]:
                    c["bad"] = True
                c["fields"].add(key)
                field = key
                c[key] = []
        self.stack.append((tag, field))

    def handle_data(self, data):
        if not self.stack or not data.strip():
            return
        field = self.stack[-1][1]
        if field == "head":
            self.head.append(data)
        if self.card is not None and field != "skip":
            self.card["body"].append(data)
            if field in self.card["fields"]:
                self.card[field].append(data)

    def handle_endtag(self, tag):
        if not any(t == tag for t, _ in self.stack):
            return
        while self.stack:
            before, _ = self.stack.pop()
            if self.card is not None:
                if before != tag:
                    self.card["bad"] = True
                if len(self.stack) == self.card["depth"]:
                    if not self.card.get("bad"):
                        self.rows.append(self.card)
                    self.card = None
            if before == tag:
                break


def _posting(card, slug):
    def text(name):
        return static_jobs._text(" ".join(card.get(name, [])))

    links = set(card["links"])
    if len(links) != 1 or _CLOSED.search(text("body")):
        return
    path = links.pop()
    match = (_FRESHTEAM if slug in _FRESH else _TRAKSTAR).fullmatch(path)
    title = text("title")
    if (not match or not 3 <= len(title) <= 240 or not title.isprintable()
            or static_jobs._GENERIC.fullmatch(title) or "<" in title or ">" in title):
        return
    company, base = TARGETS[slug]
    if slug not in _FRESH:
        location = static_jobs._text(card.get("place"))
        employment = text("employment")
        if (card.get("path") != path or title != static_jobs._text(card.get("label"))
                or re.sub(r"\s+,", ",", text("location")) != location):
            return
    elif slug == "peppercontent":
        location = static_jobs._text(card.get("place"))
        visible, separator, employment = text("location").rpartition(", ")
        if (not separator or text("action") != "Learn More" or len(card["links"]) != 1
                or card.get("label") != title.lower().replace(" ", "")
                or visible.partition(",")[0].strip() != location.partition(",")[0].strip()
                or employment not in {"Full Time", "Part Time", "Contract", "Internship"}):
            return
    else:
        if not re.search(r"\bNinjacart\b", text("summary"), re.I):
            return
        location, _, employment = map(str.strip, text("location").partition("|"))
    if not location or len(location) > 500 or not employment or len(employment) > 100:
        return
    return JobPosting(source="static:" + slug, company=company, title=title, location=location,
                      board_posting_id=match[1], url=urljoin(base, path), employment_type=employment,
                      description_is_summary=True, description=text("summary")[:1200])


def extract(html, url, company, slug):
    if (TARGETS.get(slug) != (company, url) or not isinstance(html, str)
            or len(html.encode("utf8", "replace")) > crawl_pages._MAX_HTML):
        return []
    parser = _Board(slug)
    parser.feed(html)
    parser.close()
    label = {"moengage": "MoEngage Inc", "exotel": "Exotel Techcom Pvt Ltd"}.get(slug, company)
    heading = static_jobs._text(" ".join(parser.head))
    if slug == "peppercontent" and heading != "Careers | Pepper Content":
        return []
    if slug not in _FRESH and heading != f"{label} jobs | {label} openings | {label} careers":
        return []
    result, conflicts = {}, set()
    for card in parser.rows:
        job = _posting(card, slug)
        if job and result.setdefault(job.board_posting_id, job) != job:
            conflicts.add(job.board_posting_id)
    return [job for key, job in result.items() if key not in conflicts]


def jobs(url, company, slug):
    if config.hosted() or TARGETS.get(slug) != (company, url):
        raise static_jobs.ListingError("Expected a reviewed local employer board.")
    page = crawl_pages.Page(slug, company, url, "", "", "")
    address = crawl_pages._resolve(crawl_pages._host(url))
    html = asyncio.run(crawl_pages._fetch(page, address))
    rows = extract(html, url, company, slug)
    if not rows:
        raise static_jobs.ListingError("No verified listings found on this employer board.")
    return observed_cards.eligible(rows, config.ROOT / "private/company-review")
