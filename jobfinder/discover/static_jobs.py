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
from . import alternate_cards, crawl_pages, employer_rss, india_cards, observed_cards, regional_cards
from . import company_cards, enterprise_cards, product_cards
from .base import JobPosting, _normalise_key, canonical_job_url, html_to_text

_SCHEMA = {"JobPosting", "https://schema.org/JobPosting", "http://schema.org/JobPosting"}
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_DETAIL = re.compile(r"/(?:jobs?|jobopenings|openings?|positions?|vacanc(?:y|ies)|roles?|careers?)/"
                     r"(?:(?:view|details?|job)/)?[\w.-]+(?:/[\w.-]+)*/?$", re.I)
_NAMED_DETAIL = re.compile(r"/(?:jobs?|openings?|positions?|roles?)/([a-z0-9]+(?:-[a-z0-9]+)+)"
                           r"-(?:[a-f0-9]{6,64}|[0-9]{3,})/?$", re.I)
_UUID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
_EMPLOYERS = {
    "careers.hikeapp.com": "Hike",
    "aufaittechnologies.com": "Aufait Technologies",
    **enterprise_cards.EMPLOYERS,
    **india_cards.EMPLOYERS,
    **alternate_cards.EMPLOYERS,
    **regional_cards.EMPLOYERS,
    **observed_cards.EMPLOYERS,
    "jobs.slalom.com": "Slalom Consulting",
    "usijobs.deloitte.com": "Deloitte",
    "apply.deloitte.com": "Deloitte",
    "careers.jio.com": "Jio",
    "www.itransition.com": "Itransition", "www.zycus.com": "Zycus",
    "bolt.eu": "Bolt", "www.framer.com": "Framer", "www.nowfloats.com": "NowFloats",
    "computools.com": "Computools", "indatalabs.com": "InData Labs",
    "www.splashtop.com": "Splashtop", "www.teamwork.com": "Teamwork",
    "www.teamviewer.com": "TeamViewer",
}
_TEAMVIEWER = r"/jobs/[0-9]{6,9}-[a-z0-9-]{2,240}"
_ZYCUS_JOB = r"/jobs/[A-Z0-9]{7,12}"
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
    "www.framer.com": r"\./[a-z0-9]+(?:-[a-z0-9]+)+",
    "www.splashtop.com": r"/job-openings/[a-z0-9-]+",
    "computools.com": r"https://computools\.com/career/[a-z0-9-]+/",
    "www.teamwork.com": r"/careers/[a-f0-9]{2}\.[a-f0-9]{3}/",
    "indatalabs.com": r"https://indatalabs\.com/careers/[a-z0-9-]+",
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
    elif host == "www.framer.com" and len(words) == 3 and record["_role"]:
        title, _, location = words
    elif host == "www.splashtop.com" and words == ["Learn More"] and record["_label"].endswith(" — Learn More"):
        title, location = record["_label"].removesuffix(" — Learn More"), ""
    elif host == "computools.com" and not words and "btn-link" in record["_classes"]:
        title, location = record["_label"], ""
    elif host == "www.teamwork.com" and len(words) == 1 and "tw-link" in record["_classes"]:
        title, location = words[0], ""
    elif host == "indatalabs.com" and words == ["See Details"] and "open-positions__details-link" in record["_classes"]:
        title = record["title"]
        location, _, record["employmentType"] = _text(record["jobLocation"]).partition(" · ")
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


def _nowfloats(blob):
    """The employer publishes a ListItem URL and a matching expandable role card."""
    if not isinstance(blob, dict) or not isinstance(blob.get("@graph"), list):
        return
    for page in blob["@graph"]:
        if not isinstance(page, dict) or page.get("@type") != "CollectionPage":
            continue
        roles = page.get("mainEntity")
        if (not isinstance(roles, dict) or roles.get("@type") != "ItemList"
                or roles.get("name") != "Open roles at NowFloats"
                or not isinstance(roles.get("itemListElement"), list)):
            continue
        for role in roles["itemListElement"]:
            if not isinstance(role, dict) or role.get("@type") != "ListItem":
                continue
            url = _text(role.get("url"))
            job = re.fullmatch(r"https://www\.nowfloats\.com/careers\?job=(job_[a-f0-9]{10})", url)
            fields = re.fullmatch(r"(.{3,200}) \(([^(),]+), ([^()]{2,480})\)", _text(role.get("name")))
            if job and fields:
                yield {"url": url, "title": fields[1], "jobLocation": fields[3], "_role_id": job[1]}


def _published_jobs(host, payload):
    """Decode only the employer's published job array. Do not evaluate the page scripts."""
    key = "parsedJobs" if host == "bolt.eu" else "jobs"
    match = re.search(r'"' + key + r'":\s*(?=\[)', payload)
    if not match:
        return
    try:
        jobs, _ = json.JSONDecoder().raw_decode(payload, match.end())
    except (ValueError, RecursionError):
        return
    for job in jobs:
        if not isinstance(job, dict):
            continue
        if host == "bolt.eu":
            header, body = job.get("header"), job.get("body")
            if not isinstance(header, dict) or not isinstance(body, dict):
                continue
            link = body.get("applyLinkProps")
            path = _text(link.get("href")) if isinstance(link, dict) else ""
            ident = re.fullmatch("/en/careers/positions/(" + _UUID + ")/", path)
            if not ident or ident[1] != job.get("id") or not isinstance(header.get("locations"), list):
                continue
            places = [", ".join(filter(None, (_text(x.get("city")), _text(x.get("country")))))
                      for x in header["locations"] if isinstance(x, dict)]
            yield {"title": header.get("roleTitle"), "url": path, "jobLocation": places,
                   "description": body.get("description"),
                   "datePosted": _text(body.get("jobPostedDate")).removeprefix("$D")}
        elif host == "www.teamviewer.com":
            url = _text(job.get("url"))
            if (not re.fullmatch(r"https://careers\.teamviewer\.com" + _TEAMVIEWER, url)
                    or not isinstance(job.get("regions"), list)):
                continue
            places = [place for region in job["regions"]
                      if isinstance(region, dict) and isinstance(region.get("locations"), list)
                      for place in region["locations"] if isinstance(place, str)]
            yield {"title": job.get("title"), "url": url, "jobLocation": places}


class _Listings(HTMLParser):
    """Recognize schema.org and explicitly marked title links, never free-text matches."""

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.stack = []
        self.rows = []
        self.next_data = []
        self.role_ids = set()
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
            elif self.host in {"bolt.eu", "www.teamviewer.com"}:
                self.capture = (len(self.stack), "next", [], {})
            return
        classes = (attrs.get("class") or "").lower().split()
        if self.host == "www.nowfloats.com" and tag == "li" and re.fullmatch(
                r"role-job_[a-f0-9]{10}", attrs.get("id") or ""):
            self.role_ids.add(attrs["id"].removeprefix("role-"))
        if ((self.host == "indatalabs.com" and tag == "li" and "open-positions__item" in classes)
                or (self.host == "www.teamwork.com" and tag == "tr" and "opportunities-table-row" in classes)):
            self.listing = (len(self.stack), attrs, {})
        if ((tag == "li" and ("job-tile" in classes or "data-job-row" in attrs or "icims_jobcarditem" in classes))
                or (tag == "tr" and "data-row" in classes)):
            self.listing = (len(self.stack), attrs, {})
        if self.listing:
            _, container, fields = self.listing
            if self.host == "www.itransition.com" and container.get("href") == fields.get("url"):
                if tag == "h5" and "vacancy-link-title" in classes:
                    self.capture = (len(self.stack), "title", [], fields)
                if tag == "span" and "vacancy-tag-city" in classes:
                    self.capture = (len(self.stack), "_city", [], fields)
                return
            if self.host == "www.zycus.com" and "jobbox-item" in (container.get("class") or "").split():
                href = attrs.get("href") or ""
                if (tag == "a" and len(self.stack) > 1 and self.stack[-2] == "h3"
                        and re.fullmatch(r"https://zycus\.talismatic\.com" + _ZYCUS_JOB, href)):
                    fields["url"] = href
                    self.capture = (len(self.stack), "title", [], fields)
                if tag == "li" and "jobbox-location" in classes:
                    self.capture = (len(self.stack), "_place", [], fields)
                return
            if self.host == "indatalabs.com":
                if tag == "h3" and "open-positions__card-title" in classes:
                    self.capture = (len(self.stack), "title", [], fields)
                if tag == "p" and "open-positions__card-meta" in classes:
                    self.capture = (len(self.stack), "jobLocation", [], fields)
            if self.host == "www.teamwork.com" and tag == "td" and "opportunities-table-row__location" in classes:
                self.capture = (len(self.stack), "jobLocation", [], fields)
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
        if (self.host == "www.itransition.com" and tag == "a" and "vacancy-link" in classes
                and re.fullmatch(r"/careers/[a-z0-9-]+", attrs.get("href") or "")):
            self.listing = (len(self.stack), attrs, {"url": attrs["href"], "jobLocation": []})
            return
        if self.host == "www.zycus.com" and tag == "li" and "jobbox-item" in classes:
            self.listing = (len(self.stack), attrs, {})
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
            if card and self.host in {"indatalabs.com", "www.teamwork.com"}:
                if not self.listing or self.listing[2].get("url"):
                    return
                if self.host == "indatalabs.com" and not self.listing[2].get("title"):
                    return
            if explicit or named or card:
                location = self.listing[1].get("data-location") if self.listing else ""
                self.capture = (len(self.stack), "anchor", [], {
                    "url": attrs["href"], "title": attrs.get("data-job-title") or attrs.get("data-label"),
                    "jobLocation": attrs.get("data-job-location") or attrs.get("data-portal-location") or location,
                    "_anchor": True,
                    "_label": attrs.get("aria-label") or "",
                    "_classes": classes, "_role": attrs.get("data-framer-name") == "Role",
                    "_title_slug": named[1].lower() if named and not explicit else "",
                    "_card": bool(card), "_metadata": attrs.get("tabindex") == "-1",
                })
                if card and self.host in {"indatalabs.com", "www.teamwork.com"}:
                    self.capture[3].update(self.listing[2])

    def handle_data(self, data):
        if self.capture and (self.capture[1] in {"ld", "next"} or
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
                if key == "next":
                    script = "".join(chunks).strip()
                    if script.startswith("self.__next_f.push(") and script.endswith(")"):
                        try:
                            data = json.loads(script[len("self.__next_f.push("):-1])
                        except (ValueError, RecursionError):
                            data = None
                        if isinstance(data, list) and len(data) == 2 and data[0] == 1 and isinstance(data[1], str):
                            self.next_data.append(data[1])
                elif key == "ld":
                    try:
                        blob = json.loads("".join(chunks))
                    except (ValueError, RecursionError):
                        blob = None
                    for item in _linked(blob):
                        self._add(item)
                    if self.host == "www.nowfloats.com":
                        for item in _nowfloats(blob):
                            self._add(item)
                elif key == "_city":
                    record["jobLocation"].append(_text(" ".join(chunks)))
                elif key == "_place":
                    record["jobLocation"] = re.sub(r"^Location\s*:\s*", "", _text(" ".join(chunks)), flags=re.I)
                elif key == "anchor" and record["_card"]:
                    if _card_fields(self.host, record, chunks):
                        if self.host in {"careers-hyland.icims.com", "www.teamwork.com"} and self.listing:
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
                if self.host in {"www.itransition.com", "www.zycus.com"} and self.listing[2].get("title"):
                    self._add(self.listing[2])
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
            if (host == "zycus.talismatic.com" and crawl_pages._host(page) == "www.zycus.com"
                    and _key(company) == "zycus" and re.fullmatch(_ZYCUS_JOB, parts.path)):
                return url
            if (host == "careers.teamviewer.com" and crawl_pages._host(page) == "www.teamviewer.com"
                    and _key(company) == "teamviewer" and re.fullmatch(_TEAMVIEWER, parts.path)):
                return url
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
    if host in india_cards.EMPLOYERS:
        return india_cards.extract(html, url, company, slug)
    if host in enterprise_cards.EMPLOYERS:
        return enterprise_cards.extract(html, url, company, slug)
    if slug in company_cards.TARGETS:
        return company_cards.extract(html, url, company, slug)
    if slug == "atlassian" or slug in product_cards.TARGETS:
        return product_cards.extract(html, url, company, slug)
    if host in alternate_cards.EMPLOYERS:
        # Jobvite serves multiple employers. The parser verifies the tenant,
        # employer, URL and slug together before reading any rows.
        return alternate_cards.extract(html, url, company, slug)
    if host in _EMPLOYERS and _key(company) != _key(_EMPLOYERS[host]):
        return []
    if host == "careers.talview.com":
        from . import career_cards
        return career_cards.extract(html, url, company, slug)
    if host == "careers.jio.com":
        from . import jio
        return jio.extract(html, url, company, slug)
    if host in observed_cards.EMPLOYERS:
        return observed_cards.extract(html, url, company, slug)
    if host in regional_cards.EMPLOYERS:
        return _build(regional_cards.records(html, url, company), url, company, slug)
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
    if parser.next_data:
        for item in _published_jobs(host, "".join(parser.next_data)):
            parser._add(item)
    return _build(parser.rows, url, company, slug, parser.role_ids)


def _build(rows, url, company, slug, role_ids=()):
    results = {}
    for row in rows:
        if "_role_id" in row and (not isinstance(row["_role_id"], str) or row["_role_id"] not in role_ids):
            continue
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


def _check_details(rows, base):
    # Employer indexes can still list roles whose detail pages have disappeared.
    # The latest check wins, including a later successful read of the same URL.
    from .verified_pages import _cache
    latest = _cache(base)
    return [row for row in rows if latest.get(row.url, {}).get("state") not in ("Gone", "Restricted")]


def jobs(url, company, slug) -> list[JobPosting]:
    """Fetch the single registered page through the robots-aware, DNS-pinned transport."""
    from . import employer_details

    if config.hosted():
        raise ListingError("Static listing checks run only in the local workspace.")
    if find_spec("protego") is None:
        raise ListingError("Static listing checks require the optional Protego dependency.")
    if slug in employer_details.TARGETS:
        return _check_details(employer_details.jobs(url, company, slug), config.ROOT / "private/company-review")
    if employer_rss.supports(url):
        return _check_details(employer_rss.jobs(url, company, slug), config.ROOT / "private/company-review")
    page = crawl_pages.Page(slug, company, url, "", "", "")
    address = crawl_pages._resolve(crawl_pages._host(url))
    html = asyncio.run(crawl_pages._fetch(page, address))
    rows = extract(html, url, company, slug)
    if not rows and slug not in product_cards.TARGETS:
        raise ListingError("No verified listings found. The page or listing format needs review.")
    host = crawl_pages._host(url)
    if host in observed_cards.EMPLOYERS:
        rows = observed_cards.eligible(rows, config.ROOT / "private/company-review")
    elif host in _EMPLOYERS or slug == "atlassian" or slug in product_cards.TARGETS:
        rows = _check_details(rows, config.ROOT / "private/company-review")
    return rows
