"""Extract unverified links from a single public page, without requests or script execution.

These are search leads, not JobPosting objects. Never invent a posting URL from
an employer name, role title or internal ID, and never follow the links here.
"""
from __future__ import annotations

from collections import deque
from html import unescape
from html.parser import HTMLParser
import json
import re
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit

from .base import canonical_job_url
from . import crawl_pages

_MAX_RESULTS = 300
_ROLE = re.compile(
    r"\b(?:engineers?|sde[ts]?\d*|swe\d*|qa|quality assurance|tester|developers?|programmer|"
    r"analyst|scientist|manager|architect|designer|director|accountant|administrator|lead|"
    r"specialist|consultant|associate|intern(?:ship)?|executive|researcher|representative|"
    r"officer|coordinator|partner|technician|president|recruiter|writer|advisor|strategist|"
    r"producer|supervisor|controller|counsel|operator|head of|vp|auditor|trainee|expert|"
    r"principal|owner|sre|marketer|editor|receptionist|assistant|contractor|founder)\b", re.I)
_PRIORITY = re.compile(r"\b(?:qa|sde[ts]?\d*|swe\d*|software|developer|java|aem|ai|ml|llm|"
                       r"machine learning|quality assurance|test automation|full[ -]?stack|"
                       r"back[ -]?end|front[ -]?end|data engineer)\b", re.I)
_REJECT = re.compile(
    r"^(?:(?:we|you|our|explore|discover|join|find|what|how|meet|read|browse|search|see|view|"
    r"apply|learn|click|looking|show|more|all|know|open|current|available|follow|sign|share|be)\b|"
    r"(?:full|part)[ -]?time$)|\b(?:careers?|jobs|openings?|opportunities|vacancies|positions|"
    r"newsletter|privacy|testimonials?|job alerts?|press releases?|cookies?|experience:)\b|[{}<>!?]", re.I)
_PATH = re.compile(r"/(?:jobs?|job[-_]?details?|job[-_]?openings?|openings?|positions?|vacanc(?:y|ies)|"
                   r"roles?|careers?|requisitions?|posting[s]?)/", re.I)
_ATS = ("ashbyhq.com", "greenhouse.io", "lever.co", "myworkdayjobs.com", "rippling.com",
        "smartrecruiters.com", "icims.com", "darwinbox.in", "darwinbox.com", "bamboohr.com",
        "workable.com", "breezy.hr", "sensehq.com", "recruitee.com", "teamtailor.com",
        "freshteam.com", "jobvite.com", "successfactors.com", "applytojob.com", "pinpointhq.com",
        "oraclecloud.com", "jobs.personio.com", "jobs.personio.de", "talent500.co")
_JOB_PARAM = re.compile(r"(?:gh_jid|job(?:_?id|_?code|_?number)?|req(?:uisition)?_?id|posting_?id)", re.I)
_SKIP = {"nav", "footer", "svg", "noscript", "template", "style"}
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())


def _text(value):
    return " ".join(unescape(value).split()) if isinstance(value, str) and len(value) <= 500 else ""


def _title(value, *, structured=False):
    value = re.sub(r"\s+(?:[|–—-]\s*)?(?:learn more|apply now|view details|see role)$", "", _text(value), flags=re.I)
    if value.lower() in ("internship", "engineering & qa", "quality assurance"):
        return ""
    if (2 <= len(value) <= 150 and len(value.split()) <= 19 and value.isprintable()
            and not _REJECT.search(value) and not value.endswith(".")
            and (structured or _ROLE.search(value)) and not value.isdigit()):
        return value
    return ""


def _href(page, origin, raw):
    """Accept a direct posting on this employer's site or a recognized ATS."""
    if not isinstance(raw, str) or len(raw) > 2048:
        return ""
    raw = unescape(raw.strip())
    if not raw or raw.startswith(("#", "///")) or re.search(r"[\x00-\x20\\\x7f]", raw):
        return ""
    try:
        link = urljoin(page, raw).split("#", 1)[0]
        host = crawl_pages._host(link)
        parts = urlsplit(link)
        query = parse_qsl(parts.query, max_num_fields=35)
    except ValueError:
        return ""
    employer = re.sub(r"^(?:www|jobs?|careers?)\.", "", origin)
    ats = any(host == domain or host.endswith("." + domain) for domain in _ATS)
    if not (host == origin or ats or ("." in employer and employer not in
            {"co.in", "co.uk", "com.au", "github.io", "webflow.io", "vercel.app", "notion.site"} and
            (host == employer or host.endswith("." + employer)))):
        return ""
    if any(re.search(r"^redirect[_-]?(?:url|uri)?$|^url$|token|password|signature|^next$|returnurl|"
                     r"^(?:auth|secret|session|email|key)$", k, re.I)
           or "://" in unquote(v) or unquote(v).startswith("//") for k, v in query):
        return ""
    path = unquote(parts.path).lower().rstrip("/")
    if re.search(r"[\x00-\x1f\\?#]|\.(?:pdf|zip|exe|js|png|jpg|docx?)$|"
                 r"/(?:blogs?|story|stories|articles?|news|top-roles|categories|teams|departments|go)/|"
                 r"\+zwqxj\d+|/internship-at-|-(?:program|programmes?)$", path):
        return ""
    leaf = path.rsplit("/", 1)[-1]
    if leaf in ("apply", "application", "job") and "/" in path:
        leaf = path.rsplit("/", 2)[-2]
    has_id = any(_JOB_PARAM.fullmatch(k) and re.fullmatch(r"[\w-]*\d[\w-]*", v) for k, v in query)
    slug = leaf.replace("-", " ").replace("_", " ")
    # Some careers-only domains use the actual role slug at their root.
    standalone = (host.startswith(("careers.", "jobs.")) and path == "/" + leaf
                  or host == "careers.dotsquares.com" and path == "/services/" + leaf)
    if not has_id and not ((_PATH.search(path) or ats or standalone)
                           and (leaf.isdigit() or re.search(r"\d{3}|[0-9a-f]{8}-", leaf)
                                or (_ROLE.search(slug) and " " in slug))):
        return ""
    canonical = canonical_job_url(link)
    if not canonical or canonical == canonical_job_url(page):
        return ""
    return link


def _location(value, depth=0):
    if depth > 4:
        return ""
    if isinstance(value, list):
        return " · ".join(filter(None, (_location(x, depth+1) for x in value[:4])))[:150]
    if isinstance(value, dict):
        if "address" in value:
            return _location(value["address"], depth+1)
        return _location(value.get("name"), depth+1) or ", ".join(filter(None, (
            _location(value.get(k), depth+1) for k in ("addressLocality", "addressRegion", "addressCountry", "city", "country")
        )))[:150]
    text = _text(value)
    return text if (len(text) <= 150 and text.isprintable() and
                    not re.search(r"[<>{}]|^(?:apply|view|learn|see)\b", text, re.I)) else ""


def _payloads(script):
    """Decode JSON and JSON literals in hydration scripts, never evaluate JS."""
    lower = script.lower()
    if not any(k in lower for k in ("title", "jobposting", "hostedurl", "joburl", "applyurl",
                                    "absolute_url", "external_link")):
        return
    # Limit failed decodes too. Malformed or truncated JSON can be expensive.
    decoder = json.JSONDecoder()
    pending = [script]
    attempts = 0
    while pending and attempts < 32:
        text = pending.pop()
        end = 0
        for start in re.finditer(r'\{\s*"|\[\s*[\[{"\d]', text):
            if start.start() < end:
                continue
            attempts += 1
            if attempts > 32:
                break
            try:
                value, end = decoder.raw_decode(text, start.start())
            except (ValueError, RecursionError):
                continue
            yield value
            # Next.js flight data stores additional JSON inside a string.
            if isinstance(value, list) and len(value) == 2 and value[0] == 1 and isinstance(value[1], str):
                pending.append(value[1])


def _records(script):
    budget = 30000
    for root in _payloads(script):
        stack = [root]
        while stack and budget > 0:
            item = stack.pop()
            budget -= 1
            if isinstance(item, list):
                stack.extend(reversed(item[:2000]))
            elif isinstance(item, dict):
                stack.extend(v for v in item.values() if isinstance(v, (dict, list)))
                fields = {k.lower().replace("_", ""): v for k, v in item.items()}
                if fields.get("islisted") is False or fields.get("active") is False:
                    continue
                structured = fields.get("@type") in ("JobPosting", "https://schema.org/JobPosting")
                title = next((fields[k] for k in ("jobtitle", "postingtitle", "title", "text", "name")
                              if isinstance(fields.get(k), str)), "")
                if not _title(title, structured=structured):
                    continue
                location = next((fields[k] for k in ("joblocation", "location", "locationname",
                                 "locations", "city") if fields.get(k)), "")
                for k in ("joburl", "postingurl", "absoluteurl", "hostedurl", "externalpath",
                          "externallink", "canonicalurl", "url", "href", "link", "applyurl", "applicationurl"):
                    if isinstance(fields.get(k), str):
                        yield title, fields[k], _location(location), "structured" if structured else "embedded"
                        break


class _Links(HTMLParser):
    def __init__(self, page, origin):
        super().__init__()
        self.page, self.origin = page, origin
        self.rows = {}
        self.stack = []
        self.recent = deque(maxlen=8)
        self.anchor = None

    def add(self, title, href, location, kind):
        title = _title(title, structured=kind == "structured")
        if not title or len(self.rows) >= 3000:
            return
        url = _href(self.page, self.origin, href)
        if not url:
            return
        key = canonical_job_url(url).removesuffix("?tab=apply")
        prior = self.rows.get(key)
        if prior and (prior["location"] or not location) and not prior["url"].endswith("?tab=apply"):
            return
        self.rows[key] = dict(title=title, url=url, location=_location(location) or (prior or {}).get("location", ""),
                              kind=kind)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        marker = (attrs.get("class") or "") + " " + (attrs.get("itemprop") or "")
        parent = self.stack[-1][1] if self.stack else ""
        if tag in _SKIP or parent == "skip":
            mode = "skip"
        elif tag == "script":
            mode = "script"
        elif re.search(r"location|(?:^|[-_ ])city\b", marker, re.I):
            mode = "location"
        elif tag in ("h2", "h3", "h4", "h5", "h6") or re.search(r"title|job-name", marker, re.I):
            mode = "title"
        else:
            mode = parent
        if tag not in _VOID:
            self.stack.append((tag, mode))
        if mode in ("skip", "script"):
            return
        if tag in ("li", "tr", "article") or re.search(r"\b(?:job|opening|position)[-_](?:card|row|item)\b", marker):
            self.recent.clear()
        if tag == "a" or (tag == "button" and attrs.get("data-url")):
            href = attrs.get("href") or attrs.get("data-url")
            self.anchor = (tag, href, [], attrs.get("aria-label") or attrs.get("title"))

    def handle_data(self, data):
        mode = self.stack[-1][1] if self.stack else ""
        if mode == "script":
            for record in _records(data):
                self.add(*record)
        elif mode != "skip" and (text := _text(data)):
            if self.anchor:
                if len(self.anchor[2]) < 16:
                    self.anchor[2].append((mode, text))
            else:
                self.recent.append((mode, text))

    def handle_endtag(self, tag):
        if self.anchor and tag == self.anchor[0]:
            _, href, chunks, label = self.anchor
            self.anchor = None
            context = chunks + list(reversed(self.recent))
            place = next((s for mode, s in context if mode == "location"), "")
            # Prefer a title inside the link, then the heading of a nearby card
            # for buttons such as "Apply now" or "View details".
            candidates = [s for mode, s in chunks if mode == "title"]
            candidates += [s for mode, s in chunks if mode != "location"] + [label]
            candidates += [s for mode, s in reversed(self.recent) if mode == "title"]
            candidates += [s for mode, s in reversed(self.recent) if mode != "location"]
            title = next((s for s in candidates if _title(s)), "")
            self.add(title, href, place, "link")
        for i in range(len(self.stack)-1, max(-1, len(self.stack)-32), -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break


def extract(html: str, url: str) -> list[dict[str, str]]:
    """Return up to 300 direct links, prioritizing technical titles on big pages."""
    if not isinstance(html, str) or not html or len(html) > crawl_pages._MAX_HTML or not isinstance(url, str):
        return []
    # Most reviewed employer pages contain only navigation and marketing. Skip
    # DOM tokenization when there is no recognizable job link or posting data.
    lower = html.lower()
    if not (url.startswith(("https://jobs.", "https://careers.")) or
            re.search(r"/(?:jobs?|job[-_]?details?|job[-_]?openings?|openings?|positions?|"
                      r"vacanc(?:y|ies)|roles?|careers?|requisitions?|postings?)/[\w%]", lower)
            or any(token in lower for token in (
                "jobposting", "jobid", "job_id", "gh_jid", "job=", "requisitionid", "postingid",
                "reqid", "joburl", "applyurl", "absolute_url", "external_link", *_ATS))):
        return []
    try:
        parser = _Links(url, crawl_pages._host(url))
        parser.feed(html)
        parser.close()
    except (ValueError, AssertionError, RecursionError):
        return []
    rows = list(parser.rows.values())
    if len(rows) > _MAX_RESULTS:
        rows.sort(key=lambda row: not _PRIORITY.search(row["title"]))
    return rows[:_MAX_RESULTS]
