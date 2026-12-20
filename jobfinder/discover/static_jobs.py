"""Read one vetted employer page. Never follow links or execute page scripts.

Results are limited to the listings visible on that one page. The adapter does
not follow pagination, run searches or request additional posting details.
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timezone
import hashlib
from html.parser import HTMLParser
from importlib.util import find_spec
import json
import re
from urllib.parse import parse_qsl, urljoin, urlsplit

from .. import config, watch
from . import crawl_pages
from .base import JobPosting, _normalise_key, canonical_job_url, html_to_text

_SCHEMA = {"JobPosting", "https://schema.org/JobPosting", "http://schema.org/JobPosting"}
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_DETAIL = re.compile(r"/(?:jobs?|jobopenings|openings?|positions?|vacanc(?:y|ies)|roles?|careers?)/"
                     r"(?:(?:view|details?|job)/)?[\w.-]+(?:/[\w.-]+)*/?$", re.I)
_NAMED_DETAIL = re.compile(r"/(?:jobs?|openings?|positions?|roles?)/([a-z0-9]+(?:-[a-z0-9]+)+)"
                           r"-(?:[a-f0-9]{6,64}|[0-9]{3,})/?$", re.I)
_UUID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
_SAP_JOB = re.compile(r"/job/[^/?#]{1,350}/([0-9]{4,})/?$")
_SAP_PLACE = re.compile(r"job-([0-9]+)-(?:desktop|tablet|mobile)-section-(city|location)-value")
_TITLE_LINK = {
    "hackerearth.applytojob.com": r"/apply/jobs/details/[A-Za-z0-9]{10}",
    "www.girikon.com": r"/blog/jobopenings/[\w-]+-girik[0-9]+/",
    "www.openenvoy.com": r"/job/[\w-]+",
    "sentry.io": "/careers/" + _UUID + "/",
    "www.gojek.com": "/en-id/careers/" + _UUID,
    "www.grab.careers": r"/en/jobs/[0-9]{10,}/[\w-]+/",
    "www.grazitti.com": r"https://www\.grazitti\.com/job/[\w-]+/",
    "www.technource.com": r"https://www\.technource\.com/jobs/[\w-]+/",
    "careers.dxc.com": r"/job/\d{6,}/[\w-]+/",
    "careers.scoro.com": r"https://careers\.scoro\.com/jobs/\d{5,}-[\w-]+",
    "careers.rapid7.com": r"https://careers\.rapid7\.com/jobs/[\w-]+-" + _UUID,
    "www.pega.com": r"/about/careers/\d{4,}/[\w-]+",
    "www.valtech.com": r"/career/jobs/\d{6,}/",
    "www.creatio.com": r"/company/careers/job-openings/[\w-]+",
    "wise.jobs": r"/job/[\w-]+-jid-\d+",
}
_CARD = {
    **_TITLE_LINK,
    "retool.com": r"/careers/(?:[a-z0-9]+(?:-[a-z0-9]+)*-{2,3}){2}[a-z0-9]+(?:-[a-z0-9]+)*",
    "neatlogs.com": r"/careers/[a-z0-9]+(?:-[a-z0-9]+)+",
    "temporal.io": "/careers/" + _UUID,
    "monday.com": "/careers/" + _UUID,
    "www.artie.com": "/careers/" + _UUID,
    "www.drip.com": "/careers/" + _UUID,
    "snowplow.io": r"https://snowplow\.careers\.hibob\.com/jobs/" + _UUID,
    "careers.drcsystems.com": r"https://careers\.drcsystems\.com/jobs/[\w-]+/",
    "careers-hyland.icims.com": r"https://careers-hyland\.icims\.com/jobs/\d+/[\w.%-]+/job",
    "zolve.freshteam.com": r"/jobs/[\w-]+/[\w-]+",
    "careers.netapp.com": r"/job/[\w-]+/[\w-]+/\d+/\d+",
    "jobs.intuit.com": r"/job/[\w-]+/[\w-]+/\d+/\d+",
    "netcompany.com": r"/job/REF[A-Za-z0-9]+-[\w%-]+/",
    "www.rapidops.com": r"/careers/[\w-]+/",
    "www.shopify.com": r"/careers/[\w-]+_" + _UUID,
    "www.imagine.art": r"/careers/jobs/[\w-]+",
    "experionglobal.com": r"https://experionglobal\.com/jobs/[\w-]+/",
    "niqorobotics.com": r"https://niqorobotics\.com/job/[\w-]+/",
    "jobs.zalando.com": r"/en/jobs/[0-9]{6,}-[\w()%-]+",
    "www.xicom.biz": r"https://www\.xicom\.biz/careers/job-description/[\w-]+/",
    "www.zoominfo.com": r"/careers/jr\d+/[\w-]+",
    "www.ema.ai": r"/careers/jobs/" + _UUID,
}
_GENERIC = re.compile(r"(?:apply(?: now)?|read more|view(?: all)?(?: open)? "
                      r"(?:jobs?|positions?|openings?|details)|careers?|open positions|open application|learn more|"
                      r"job details|join (?:us|our team)|see more)", re.I)


class ListingError(watch.WatchError):
    """A configured page is no longer supplying verifiable job listings."""


def _text(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def _list(value):
    return value if isinstance(value, list) else [value]


def _schema(value):
    return any(isinstance(item, str) and item in _SCHEMA for item in _list(value))


def _linked(value, depth=0):
    if depth > 10:
        return
    for item in _list(value):
        if not isinstance(item, dict):
            continue
        if _schema(item.get("@type")):
            yield item
        else:
            for key in ("@graph", "itemListElement", "item", "mainEntity", "hasPart"):
                if key in item:
                    yield from _linked(item[key], depth + 1)


def _card_fields(host, record, words):
    """Site-specific card formats, inspected on the registered employer pages.

    Never infer a URL from a title or requisition number. A changed card layout
    must be inspected before we use its text as title and location again.
    """
    words = [word for word in map(_text, words) if word and word != "·"]
    if host in _TITLE_LINK and len(words) == 1:
        title, location = words[0], record["jobLocation"] or ""
    elif host == "careers.drcsystems.com" and record["_label"].startswith("Apply for "):
        title, location = record["_label"].removeprefix("Apply for "), ""
    elif host == "careers-hyland.icims.com" and len(words) == 2 and words[0] == "Job Title":
        title, location = words[1], ""
    elif host == "zolve.freshteam.com" and words and record["jobLocation"]:
        title, location = words[0], record["jobLocation"]
    elif host in ("retool.com", "temporal.io", "netcompany.com", "www.rapidops.com",
                  "careers.netapp.com", "jobs.intuit.com", "www.shopify.com", "www.zoominfo.com") and len(words) == 2:
        title, location = words
    elif host == "www.imagine.art" and len(words) == 5:
        title, location, mode, record["employmentType"], _ = words
        location += " · " + mode
    elif host == "experionglobal.com" and len(words) == 4:
        title, record["description"], record["employmentType"], location = words
    elif host == "niqorobotics.com" and len(words) == 4 and words[-1].lower() == "apply now":
        title, location = words[:2]
    elif host == "jobs.zalando.com" and len(words) == 4 and words[-1] == "View job":
        title, location = words[0], words[2]
    elif host == "www.xicom.biz" and len(words) == 5 and words[-2] == "Location:":
        title, location = words[0], words[4]
    elif host == "www.ema.ai" and len(words) > 4 and words[3] == "APPLY" and words[0] == words[4]:
        title, location = words[0], "" if words[2] == "Other" else words[2]
    elif host in ("monday.com", "snowplow.io") and len(words) == 3:
        title, _, location = words
    elif host == "www.artie.com" and len(words) == 5:
        title, _, location, record["employmentType"], mode = words
        location += " · " + mode
    elif host == "neatlogs.com" and len(words) == 5:
        _, title, location, record["employmentType"], record["description"] = words
    elif host == "www.drip.com" and len(words) == 3 and record["title"] == words[0]:
        title, location, _ = words
    else:
        return False
    record.update(title=title, jobLocation=location)
    return True


class _Listings(HTMLParser):
    """Recognize schema.org and explicitly marked title links, never free-text matches."""

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.stack = []
        self.rows = []
        self.microdata = None
        self.listing = None
        self.capture = None
        self.nodes = 0

    def _add(self, record):
        if len(self.rows) >= 3 * crawl_pages._MAX_ROWS:
            raise ListingError("Too many structured records on one page.")
        self.rows.append(record)

    def handle_starttag(self, tag, attrs):
        self.nodes += 1
        if self.nodes > 50000 or len(self.stack) > 160:
            raise ListingError("Employer markup exceeds the parser limits.")
        attrs = dict(attrs)
        if tag not in _VOID:
            self.stack.append(tag)
        if any(t in self.stack for t in ("template", "noscript", "svg", "style")):
            return
        if tag == "script":
            if (attrs.get("type") or "").split(";")[0].strip().lower() == "application/ld+json":
                self.capture = (len(self.stack), "ld", [], {})
            return
        classes = (attrs.get("class") or "").lower().split()
        if ((tag == "li" and ("job-tile" in classes or "data-job-row" in attrs or "icims_jobcarditem" in classes))
                or (tag == "tr" and "data-row" in classes)):
            self.listing = (len(self.stack), attrs, {})
        if self.listing:
            _, container, fields = self.listing
            if "joblocation" in classes and fields.get("_posting") and tag == "span":
                self.capture = (len(self.stack), "jobLocation", [], fields)
                return
            if tag == "dt" and "icims_jobheaderfield" in classes:
                self.capture = (len(self.stack), "_field", [], fields)
                return
            if tag == "dd" and fields.get("_field") == "Job Locations" and "icims_jobheaderdata" in classes:
                self.capture = (len(self.stack), "jobLocation", [], fields)
                return
            place = _SAP_PLACE.fullmatch(attrs.get("id") or "")
            if place and place[1] == fields.get("_posting"):
                if place[2] == "location" or not fields.get("jobLocation"):
                    self.capture = (len(self.stack), "jobLocation", [], fields)
                return
            if tag == "a" and "jobtitle-link" in classes:
                href = attrs.get("href") or ""
                match = _SAP_JOB.fullmatch(href)
                if match and (container.get("data-url") == href or "data-row" in (container.get("class") or "").split()):
                    if not fields:
                        fields.update(url=href, _posting=match[1], _anchor=True)
                        self._add(fields)
                    self.capture = (len(self.stack), "title", [], fields)
                return
        if self.microdata is None and _schema((attrs.get("itemtype") or "").split()):
            self.microdata = (len(self.stack), {})
        if self.microdata:
            props = (attrs.get("itemprop") or "").split()
            row = self.microdata[1]
            for key in ("url", "title", "jobLocation", "datePosted", "validThrough", "description"):
                if key not in props:
                    continue
                value = attrs.get("content") or attrs.get("datetime") or attrs.get("href")
                if value:
                    row[key] = value
                elif tag not in _VOID:
                    self.capture = (len(self.stack), key, [], row)
                break
        elif tag == "a" and attrs.get("href") and len(attrs["href"]) <= 2048:
            explicit = (attrs.get("data-job-id") or attrs.get("data-job-title") or
                        {"job-title", "job_title", "jobtitle", "position-title", "opening-title"} & set(classes))
            path = attrs["href"].split("?", 1)[0]
            named = _NAMED_DETAIL.search(path)
            if (not named and self.host in ("www.tatvasoft.com", "careers.multidots.com")
                    and len(self.stack) > 1 and self.stack[-2] in ("h2", "h3", "h4")):
                named = re.search(r"/(?:careers?|jobs?|openings?|roles?)/([a-z0-9]+(?:-[a-z0-9]+)+)/?$", path, re.I)
            card = self.host in _CARD and re.fullmatch(_CARD[self.host], path, re.I)
            if explicit or named or card:
                location = self.listing[1].get("data-location") if self.listing else ""
                self.capture = (len(self.stack), "anchor", [], {
                    "url": attrs["href"], "title": attrs.get("data-job-title") or attrs.get("data-label"),
                    "jobLocation": attrs.get("data-job-location") or attrs.get("data-portal-location") or location,
                    "_anchor": True,
                    "_label": attrs.get("aria-label") or "",
                    "_title_slug": named[1].lower() if named and not explicit else "",
                    "_card": bool(card), "_metadata": attrs.get("tabindex") == "-1",
                })

    def handle_data(self, data):
        if self.capture and (self.capture[1] == "ld" or
                             not {"script", "style", "svg", "template", "noscript"}.intersection(self.stack)):
            self.capture[2].append(data)

    def handle_endtag(self, tag):
        if tag not in self.stack:
            return
        while self.stack:
            depth = len(self.stack)
            closing = self.stack.pop()
            if self.capture and self.capture[0] == depth:
                _, key, chunks, record = self.capture
                self.capture = None
                if key == "ld":
                    try:
                        blob = json.loads("".join(chunks))
                    except (ValueError, RecursionError):
                        blob = None
                    for item in _linked(blob):
                        self._add(item)
                elif key == "anchor" and record["_card"]:
                    if _card_fields(self.host, record, chunks):
                        if self.host == "careers-hyland.icims.com" and self.listing:
                            self.listing = (*self.listing[:2], record)
                        self._add(record)
                elif key == "anchor":
                    record["title"] = record["title"] or " ".join(chunks)
                    # A link with an exact title slug and stable ID can be repeated
                    # for location, apply or navigation. Only accept the title link.
                    normalized = re.sub(r"[^a-z0-9]+", "-", record["title"].lower()).strip("-")
                    if (record["_title_slug"] == normalized or
                            (not record["_title_slug"] and not record["_card"]
                             and not record["_metadata"] and len(list(filter(None, map(_text, chunks)))) <= 1)):
                        self._add(record)
                    elif (self.host == "opensea.io" and record["_metadata"] and self.rows
                          and self.rows[-1].get("url") == record["url"]):
                        location, divider, kind = _text(record["title"]).rpartition(" / ")
                        if location and divider:
                            self.rows[-1].update(jobLocation=location, employmentType=kind)
                else:
                    record[key] = _text(" ".join(chunks))
            if self.microdata and self.microdata[0] == depth:
                self._add(self.microdata[1])
                self.microdata = None
            if self.listing and self.listing[0] == depth:
                self.listing = None
            if closing == tag:
                break


def _address(value):
    if not isinstance(value, dict):
        return _text(value)
    address = value.get("address", value)
    if not isinstance(address, dict):
        return _text(address)
    parts = []
    for key in ("addressLocality", "addressRegion", "addressCountry"):
        item = address.get(key)
        if text := _text(item.get("name") if isinstance(item, dict) else item):
            parts.append(text)
    return ", ".join(parts) or _text(value.get("name"))


def _key(value):
    return _normalise_key(_text(value)).replace(" ", "")


def _external(host, path, company):
    # Platforms with a supported direct adapter are registered separately.
    tenant = re.fullmatch(r"([\w-]+)\.careers\.hibob\.com", host)
    return bool(tenant and _key(company) and _key(tenant[1]) == _key(company)
                and re.fullmatch("/jobs/" + _UUID, path))


def _detail(page, href, company, anchor):
    if isinstance(href, dict):
        href = href.get("@id")
    if not isinstance(href, str) or not href or re.search(r"[\s\\#\x00-\x1f]", href):
        return ""
    try:
        url = urljoin(page, href)
        host = crawl_pages._host(url)
        parts = urlsplit(url)
        canonical = canonical_job_url(url)
        if not canonical or canonical == canonical_job_url(page):
            return ""
        if re.search(r"\.(?:pdf|mp4|png|jpe?g|gif|webp|svg|css|js|zip)$", parts.path, re.I):
            return ""
        if any(k.lower() in {"redirect", "redirect_uri", "returnurl", "next", "url", "target",
                             "token", "password", "code", "auth", "email", "key", "session"}
               for k, _ in parse_qsl(parts.query)):
            return ""
        if host != crawl_pages._host(page):
            return url if _external(host, parts.path, company) else ""
        if anchor:
            if not _DETAIL.search(parts.path):
                return ""
            # A title-class navigation link to /careers/about is not an opening.
            leaf = parts.path.rstrip("/").rsplit("/", 1)[-1]
            if not re.search(r"[0-9]|[\w]+[-_][\w]+", leaf):
                return ""
        return url
    except ValueError:
        return ""


def _expiry(value):
    if not value:
        return None
    if len(value) == 10:
        return int(datetime.combine(date.fromisoformat(value), time.max, tzinfo=timezone.utc).timestamp())
    stamp = watch._time(value)
    if stamp is None:
        raise ValueError("Invalid posting deadline.")
    return stamp


def _posting(row, page, company, slug):
    org = row.get("hiringOrganization")
    name = _text(org.get("name") if isinstance(org, dict) else org)
    if name and (_key(name) != _key(company) or not _key(name)):
        return None
    title = _text(row.get("title"))
    if not 3 <= len(title) <= 240 or not title.isprintable() or _GENERIC.fullmatch(title):
        return None
    link = _detail(page, row.get("url") or row.get("@id"), company,
                   row.get("_anchor") and not row.get("_card") and not row.get("_posting"))
    if not link:
        return None
    expiry = _expiry(_text(row.get("validThrough")))
    posted = _text(row.get("datePosted"))[:10]
    if posted:
        posted = date.fromisoformat(posted).isoformat()
    locations = [_address(place) for place in _list(row.get("jobLocation"))]
    remote = _text(row.get("jobLocationType")).upper() == "TELECOMMUTE"
    if remote:
        locations.extend(_address(place) for place in _list(row.get("applicantLocationRequirements")))
        locations.append("Remote")
    identifier = row.get("identifier")
    req = _text(identifier.get("value") if isinstance(identifier, dict) else identifier)
    return JobPosting(
        source="static:" + slug, company=company, title=title, url=link,
        board_posting_id=hashlib.sha256(canonical_job_url(link).encode()).hexdigest()[:32],
        requisition_id=req if re.fullmatch(r"[\w.-]{1,80}", req) else "",
        location="; ".join(dict.fromkeys(filter(None, locations)))[:500],
        workplace_type="remote" if remote else "",
        description=html_to_text(_text(row.get("description"))), description_is_summary=True,
        posted_at=posted, source_expires_at=expiry,
        employment_type=", ".join(filter(None, map(_text, _list(row.get("employmentType")))))[:100],
    )


def extract(html, url, company, slug) -> list[JobPosting]:
    """Parse only supplied HTML. An empty list means no verified listing signal."""
    host = crawl_pages._host(url)
    if not isinstance(html, str) or len(html.encode("utf-8")) > crawl_pages._MAX_HTML:
        raise ListingError("Invalid or oversized employer page.")
    if host not in _CARD:
        lower = html.lower()
        if not any(key in lower for key in ("ld+json", "jobposting", "data-job", "job-title",
                                             "jobtitle", "job_title", "position-title", "opening-title",
                                             "/job/", "/jobs/", "/opening/", "/openings/", "/role/",
                                             "/roles/", "/position/", "/positions/", "/careers/", "/career/")):
            return []
    parser = _Listings(host)
    parser.feed(html)
    parser.close()
    results = {}
    for row in parser.rows:
        try:
            item = _posting(row, url, company, slug)
        except (ValueError, OSError, OverflowError, UnicodeError):
            continue
        if item is None:
            continue
        previous = results.get(item.board_posting_id)
        if not previous or len(item.description) > len(previous.description):
            results[item.board_posting_id] = item
        if len(results) > crawl_pages._MAX_ROWS:
            raise ListingError("Employer page exceeds the listing limit.")
    return list(results.values())


def jobs(url, company, slug) -> list[JobPosting]:
    """Fetch the single registered page through the robots-aware, DNS-pinned transport."""
    if config.hosted():
        raise ListingError("Static listing checks run only in the local workspace.")
    if find_spec("protego") is None:
        raise ListingError("Static listing checks require the optional Protego dependency.")
    page = crawl_pages.Page(slug, company, url, "", "", "")
    address = crawl_pages._resolve(crawl_pages._host(url))
    html = asyncio.run(crawl_pages._fetch(page, address))
    rows = extract(html, url, company, slug)
    if not rows:
        raise ListingError("No verified listings found. The page or listing format needs review.")
    return rows
