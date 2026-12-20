"""Public Trakstar, Freshteam, Kula and GrowthX cards. Never execute page scripts."""
from __future__ import annotations

import asyncio
from collections import deque
from datetime import date, datetime, timezone
from html.parser import HTMLParser
import json
import re
from urllib.parse import urljoin

from .. import config
from . import crawl_pages, observed_cards, static_jobs
from .base import JobPosting, html_to_text


# The registry name, public Organization name and numeric Kula account must all agree.
_KULA = {
    "rocketlane": ("Rocketlane", "Rocketlane", 1271),
    "growfin": ("Growfin", "Growfin.ai", 1330),
    "clevertap": ("CleverTap", "CleverTap", 1350),
    "cashfree": ("Cashfree", "Cashfree Payments India Private Limited", 1291),
    "plumhq": ("Plum", "Plum Benefits Private Limited", 1297),
    "acko": ("ACKO", "ACKO", 1339),
    "slice": ("Slice", "slice", 1528),
    "digantara": ("Digantara", "Digantara", 1317),
    "simform": ("Simform", "Simform - Product Engineering Company", 1468),
}
TARGETS = {
    **{key: (name, "https://careers.kula.ai/" + key) for key, (name, _, _) in _KULA.items()},
    "loginext": ("LogiNext", "https://loginext.hire.trakstar.com/"),
    "ninjacart": ("Ninjacart", "https://ninjacart.freshteam.com/jobs"),
    "bookmyshow": ("BookMyShow", "https://bookmyshow.hire.trakstar.com/"),
    "whatfix": ("Whatfix", "https://whatfix101.hire.trakstar.com/"),
    "moengage": ("MoEngage", "https://moengage.hire.trakstar.com/"),
    "exotel": ("Exotel", "https://exotel.hire.trakstar.com/"),
    "peppercontent": ("Pepper Content", "https://peppercontent-talent.freshteam.com/jobs"),
    "digitap": ("Digitap", "https://digitap.freshteam.com/jobs"),
    "gonoise": ("Noise", "https://gonoise.freshteam.com/jobs"),
    "housing": ("Housing.com", "https://housing.freshteam.com/jobs"),
    "growthx": ("GrowthX", "https://careers.growthx.club/"),
}
_FRESH_HEADINGS = {
    "peppercontent": "Careers | Pepper Content",
    "digitap": "Exciting Careers at Digitap.ai",
    "gonoise": "Noise",
    "housing": "Housing.com Careers",
}
_FRESH = {"ninjacart", *_FRESH_HEADINGS}
_TRAKSTAR = re.compile(r"/jobs/([a-z0-9]{6,14})/")
_FRESHTEAM = re.compile(r"/jobs/([a-zA-Z0-9_-]{12})/[a-z0-9]+(?:-[a-z0-9]+)*")
_CLOSED = re.compile(r"\b(?:expired|filled|closed|no longer available|no longer accepting|"
                     r"talent pool|general application|future opportunities)\b", re.I)


# Each public destination was checked for its matching title and application button.
# GrowthX's index uses buttons, so never convert a new, unreviewed slug into a URL.
_GROWTHX = {
    "program-director": ("Head of Learning", "head-of-learning-programs"),
    "director-subscription-business": ("Head of Subscription Business", "director-subscription-business"),
    "head-of-agency": ("VP Business Relations", "head-of-agency"),
    "channel-manager-youtube": ("Channel Manager, YouTube", "channel-manager-youtube"),
    "engagement-resurrection": ("Community Manager (Engagement & Retention)", "engagement-resurrection"),
    "head-of-media": ("Head of Media", "head-of-media"),
    "brand-product-marketer": ("Brand & Product Marketer (Acquisition)", "brand-product-marketer"),
    "creator-marketer": ("Creator Marketer (Acquisition)", "creator-marketer"),
    "business-development-agency": ("Business Relations Manager", "business-development-agency"),
    "channel-manager-instagram": ("Channel Managers, Instagram (New IPs)", "channel-manager-instagram"),
    "activation": ("Community Manager (Activation)", "activation"),
    "learning-experience-associate": ("Learning Program Operations", "learning-experience-associate"),
    "ai-native-video-editor": ("AI Native Video Editor", "ai-native-video-editor"),
    "community-events": ("Community & Event Operations", "community-events"),
    "people-lead": ("People Lead", "people-lead"),
    "community-gtm": ("Community & GTM", "community-gtm"),
}


def _next_chunk(data):
    if data.startswith("self.__next_f.push(") and data.endswith(")"):
        part = json.loads(data[len("self.__next_f.push("):-1])
        if isinstance(part, list) and len(part) == 2 and part[0] == 1 and isinstance(part[1], str):
            return part[1]


class _GrowthX(HTMLParser):
    def __init__(self):
        super().__init__()
        self.headers, self.cards, self.payloads = [], [], []
        self.skip = self.field = ""
        self.card = None

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        a = dict(attrs)
        if tag in {"script", "template", "style", "noscript", "svg"}:
            self.skip = tag
        elif tag == "title":
            self.field = tag
        elif tag == "button":
            self.card = None
            if ("rl-card" in (a.get("class") or "").split() and a.get("type") == "button"
                    and "disabled" not in a and "hidden" not in a and a.get("aria-hidden") != "true"
                    and a.get("aria-disabled") != "true" and not observed_cards._HIDDEN.search(a.get("style") or "")):
                self.card = []

    def handle_data(self, data):
        if self.skip == "script":
            try:
                chunk = _next_chunk(data)
                if chunk and '"extraRoles":' in chunk:
                    record = json.loads(chunk.partition(":")[2])
                    if isinstance(record, list) and len(record) == 4 and isinstance(record[3], dict):
                        self.payloads.append(record[3])
            except (ValueError, RecursionError):
                return
        elif not self.skip and data.strip():
            if self.field == "title":
                self.headers.append(static_jobs._text(data))
            elif self.card is not None:
                self.card.append(static_jobs._text(data))

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip:
                self.skip = ""
        elif tag == "title":
            self.field = ""
        elif tag == "button" and self.card is not None:
            self.cards.append(self.card)
            self.card = None

    def postings(self):
        if self.headers != ["Careers at GrowthX"] or len(self.payloads) != 1:
            return
        payload = self.payloads[0]
        rows, hidden = payload.get("extraRoles"), payload.get("hiddenSlugs")
        if not isinstance(rows, list) or not isinstance(hidden, list) or len(rows) > crawl_pages._MAX_ROWS:
            return
        company, url = TARGETS["growthx"]
        for row in rows:
            if not isinstance(row, dict):
                continue
            key = static_jobs._text(row.get("slug"))
            if key not in _GROWTHX or key in hidden:
                continue
            title, path = _GROWTHX[key]
            if row.get("title") != title or row.get("type") not in {"Full Time", "Full-Time"}:
                continue
            team, blurb, location, mode = (static_jobs._text(row.get(k)) for k in
                                           ("team", "blurb", "location", "workMode"))
            if not (team and blurb and location and mode):
                continue
            if key in {"head-of-agency", "business-development-agency"} and team == "Agency":
                team = "Business & Partnerships"
            if sum(len(c) == 7 and c[:3] == [team, title, blurb] and c[3].lower() == "full-time"
                   and c[-2:] == [location + " · " + mode, "View role"] for c in self.cards) != 1:
                continue
            yield JobPosting(source="static:growthx", company=company, title=title, url=url + path,
                             board_posting_id=key, location=location, description=blurb,
                             description_is_summary=True, employment_type="Full-time")


class _Kula(HTMLParser):
    """Join each public Apply Now link with its card title and published JSON entry."""

    def __init__(self, slug):
        super().__init__()
        self.slug = slug
        self.path = re.compile("/" + slug + r"/([1-9]\d{1,11})-[\w-]{2,240}")
        self.canonical = []
        self.labels = []
        self.chunks = []
        self.links = {}
        self.words = deque(maxlen=8)
        self.skip = ""
        self.anchor = None

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        a = dict(attrs)
        if tag in {"script", "style", "noscript", "svg", "template"}:
            self.skip = tag
            self.schema = a.get("type") == "application/ld+json"
        elif tag == "link" and a.get("rel") == "canonical":
            self.canonical.append(a.get("href"))
        elif tag == "a":
            self.anchor = None
            link = a.get("href") or ""
            if (self.path.fullmatch(link) and len(a) == len(attrs)
                    and not {"hidden", "disabled"}.intersection(a)
                    and a.get("aria-disabled") != "true" and a.get("aria-hidden") != "true"
                    and not observed_cards._HIDDEN.search(a.get("style") or "")):
                self.anchor = link, []

    def handle_data(self, data):
        if self.skip == "script":
            try:
                if self.schema:
                    obj = json.loads(data)
                    if isinstance(obj, dict) and obj.get("@type") == "Organization":
                        self.labels.append(obj.get("name"))
                elif chunk := _next_chunk(data):
                    self.chunks.append(chunk)
            except (ValueError, RecursionError):
                return
        elif not self.skip and data.strip():
            if self.anchor:
                self.anchor[1].append(data)
            else:
                self.words.append(static_jobs._text(data))

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip:
                self.skip = ""
        elif tag == "a":
            if self.anchor:
                link, parts = self.anchor
                if static_jobs._text(" ".join(parts)) == "Apply Now":
                    key = int(self.path.fullmatch(link)[1])
                    self.links.setdefault(key, []).append((link, tuple(self.words)))
            self.anchor = None
            self.words.clear()

    def postings(self):
        company, label, account = _KULA[self.slug]
        base = TARGETS[self.slug][1]
        payload = "".join(self.chunks)
        marker = '"jobs":'
        if self.labels != [label] or self.canonical != [base] or payload.count(marker) != 1:
            return
        try:
            rows, _ = json.JSONDecoder().raw_decode(payload.partition(marker)[2].lstrip())
        except (ValueError, RecursionError):
            return
        if not isinstance(rows, list) or len(rows) > crawl_pages._MAX_ROWS:
            return
        now = datetime.now(timezone.utc)
        for row in rows:
            if not isinstance(row, dict) or row.get("account_id") != account:
                continue
            key, body = row.get("id"), row.get("ats_job")
            if (type(key) is not int or len(self.links.get(key, [])) != 1 or not isinstance(body, dict)
                    or row.get("listed") is not True or row.get("on_career_page") is not True
                    or row.get("is_confidential") is not False or row.get("kind") not in ("external", "internal_and_external")):
                continue
            link, words = self.links[key][0]
            title = static_jobs._text(row.get("title"))
            if (not 3 <= len(title) <= 240 or title not in words or not title.isprintable()
                    or _CLOSED.search(" ".join(words)) or static_jobs._GENERIC.fullmatch(title)):
                continue
            try:
                launched = datetime.fromisoformat(row.get("launch_at"))
                expires = datetime.fromisoformat(row["end_at"]) if row.get("end_at") else None
                if launched > now or (expires and expires <= now):
                    continue
            except (TypeError, ValueError, OverflowError):
                continue
            offices = body.get("offices")
            if not isinstance(offices, list):
                continue
            places = [static_jobs._text(o.get("location")) for o in offices if isinstance(o, dict)]
            description = static_jobs._text(body.get("job_description"))
            if description.startswith("$"):
                description = ""  # An unresolved rendering reference is not a description.
            yield JobPosting(
                source="static:" + self.slug, company=company, title=title, url=urljoin(base, link),
                board_posting_id=str(key), location="; ".join(dict.fromkeys(filter(None, places)))[:500],
                description=html_to_text(description)[:12000], description_is_summary=True,
                employment_type=static_jobs._text(body.get("work_type_name"))[:100],
                posted_at=launched.date().isoformat(), source_expires_at=int(expires.timestamp()) if expires else None)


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
            start = tag == ("a" if self.slug in _FRESH_HEADINGS else "li") and "heading" in classes
        if start and self.card is None:
            self.card = dict(depth=len(self.stack), path=a.get("data-href"), links=[], body=[], fields=set())
            if self.slug in _FRESH_HEADINGS:
                self.card.update(label=a.get("data-portal-title"), place=a.get("data-portal-location", ""),
                                 remote=a.get("data-portal-remote-location"))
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
            elif self.slug in _FRESH_HEADINGS:
                if tag == "div":
                    if ("pc-job-title" if self.slug == "peppercontent" else "job-title") in classes:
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
    elif slug in _FRESH_HEADINGS:
        location = static_jobs._text(card.get("place"))
        if slug == "peppercontent":
            if text("action") != "Learn More":
                return
            visible, separator, employment = text("location").rpartition(", ")
        else:
            visible, separator, employment = map(str.strip, text("location").partition("|"))
            if card["remote"] == "true" and visible == "Remote":
                # The ATS routing office may disagree with both the title and workplace.
                location = "Remote"
            elif card["remote"] != "false" or visible == "Remote":
                return
        if (not separator or len(card["links"]) != 1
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
    if slug in _KULA or slug == "growthx":
        parser = _GrowthX() if slug == "growthx" else _Kula(slug)
        parser.feed(html)
        parser.close()
        jobs = list(parser.postings())
        return jobs if len(jobs) == len({job.board_posting_id for job in jobs}) else []
    parser = _Board(slug)
    parser.feed(html)
    parser.close()
    label = {"moengage": "MoEngage Inc", "exotel": "Exotel Techcom Pvt Ltd"}.get(slug, company)
    heading = static_jobs._text(" ".join(parser.head))
    if slug in _FRESH_HEADINGS and heading != _FRESH_HEADINGS[slug]:
        return []
    if slug not in _FRESH and heading != f"{label} jobs | {label} openings | {label} careers":
        return []
    result, conflicts = {}, set()
    for card in parser.rows:
        job = _posting(card, slug)
        if job and result.setdefault(job.board_posting_id, job) != job:
            conflicts.add(job.board_posting_id)
    return [job for key, job in result.items() if key not in conflicts]


def _freshteam_dates(rows, base):
    """Use recent detail evidence only to date an identical, still-listed card."""
    try:
        with (base / "freshteam-dates.json").open("rb") as handle:
            payload = handle.read(1_048_577)
        if len(payload) > 1_048_576:
            return
        data = json.loads(payload)
        checked = date.fromisoformat(data["checked_on"])
        items = data["items"]
        if not isinstance(items, dict) or not 0 <= (datetime.now(timezone.utc).date() - checked).days <= 30:
            return
    except (OSError, KeyError, ValueError, TypeError, RecursionError):
        return
    for job in rows:
        detail = items.get(job.url)
        if job.posted_at or not isinstance(detail, dict):
            continue
        if any(detail.get(k) != getattr(job, k)
               for k in ("company", "source", "title", "location", "board_posting_id")):
            continue
        try:
            posted = date.fromisoformat(detail.get("posted_at"))
        except (TypeError, ValueError):
            continue
        if posted <= checked:
            job.posted_at = posted.isoformat()


def jobs(url, company, slug):
    if config.hosted() or TARGETS.get(slug) != (company, url):
        raise static_jobs.ListingError("Expected a reviewed local employer board.")
    page = crawl_pages.Page(slug, company, url, "", "", "")
    address = crawl_pages._resolve(crawl_pages._host(url))
    html = asyncio.run(crawl_pages._fetch(page, address))
    rows = extract(html, url, company, slug)
    if not rows:
        raise static_jobs.ListingError("No verified listings found on this employer board.")
    base = config.ROOT / "private/company-review"
    rows = observed_cards.eligible(rows, base)
    if slug in _FRESH:
        _freshteam_dates(rows, base)
    return rows
