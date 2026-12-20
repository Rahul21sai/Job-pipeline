"""Bounded discovery and verification of public career.globant.com job details."""
from __future__ import annotations

import asyncio
from html.parser import HTMLParser
from importlib.util import find_spec
import json
import re
import time
from urllib.parse import quote, unquote
from xml.etree import ElementTree

import httpx

from .. import config, watch
from . import crawl_pages, extra_boards
from .base import JobPosting

_DETAIL = re.compile(r"https://career\.globant\.com/job/([\w%-]{1,300})/([1-9][0-9]{3,11})")
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_HIDDEN = re.compile(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", re.I)
_CLOSED = re.compile(
    r"\b(?:no longer (?:available|accepting|open)|not accepting applications|"
    r"(?:job|opening|position|role|vacancy|applications?) (?:is |has been |are )?"
    r"(?:closed|expired|filled|unavailable)|(?:job|posting|role|vacancy) has expired)\b", re.I)
_PUSH = "self.__next_f.push("


class _Page(HTMLParser):
    """Read the visible article separately from the site's serialized job data."""

    def __init__(self):
        super().__init__()
        self.stack = []
        self.fields = {}
        self.article = []
        self.payload = []
        self.brand = False

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        classes = a.get("class", "").split()
        parent = self.stack[-1][1] if self.stack else ""
        if (parent == "skip" or tag in {"template", "noscript", "style", "svg"}
                or "hidden" in a or a.get("aria-hidden", "").lower() == "true"
                or "disabled" in a or a.get("aria-disabled", "").lower() == "true"
                or {"hidden", "disabled", "invisible"} & set(classes) or _HIDDEN.search(a.get("style", ""))):
            field = "skip"
        elif tag == "meta" and a.get("property") == "og:title":
            self.brand = a.get("content", "").endswith("Globant Careers")
            return
        elif tag == "script":
            field = "skip" if "src" in a else "script"
        else:
            field = parent
            if tag in ("title", "article"):
                field = tag
            elif parent == "article":
                if tag == "h3":
                    field = "heading"
                elif tag == "button" and "share-button" != a.get("id"):
                    field = "button"
                elif tag == "span" and "bodySm" in classes:
                    field = "location"
                elif tag == "div" and "html-format" in classes:
                    field = "description"
            if field and field != parent:
                if field in self.fields or len(a) != len(attrs):
                    raise ValueError("Ambiguous job details")
                self.fields[field] = []
        if tag not in _VOID:
            if len(self.stack) >= 160:
                raise ValueError("Excessive page nesting")
            self.stack.append((tag, field))

    def handle_endtag(self, tag):
        if tag not in _VOID:
            if not self.stack or self.stack[-1][0] != tag:
                raise ValueError("Malformed job page")
            self.stack.pop()

    def handle_data(self, data):
        if not self.stack or not data.strip():
            return
        field = self.stack[-1][1]
        if field == "script":
            code = data.strip().removesuffix(";")
            if code.startswith(_PUSH) and code.endswith(")"):
                # Next.js may split the same JSON record across several script tags.
                chunk = json.loads(code[len(_PUSH):-1])
                if isinstance(chunk, list) and len(chunk) == 2 and chunk[0] == 1 and isinstance(chunk[1], str):
                    self.payload.append(chunk[1])
        elif field in self.fields:
            self.fields[field].append(data)
            if field != "title":
                self.article.append(data)

    def text(self, field):
        return " ".join(" ".join(self.fields.get(field, [])).split())


def _record(payload, slug, ident):
    # The page canonical is the homepage. Use the server-rendered route and
    # requisition instead. Only parse JSON, never run the surrounding script.
    route = re.search(r'"c":\["","job","([\w%-]+)","([0-9]+)"\]', payload)
    if (not route or unquote(route[1]) != slug or route[2] != ident
            or payload.count('"jobReqId":') != 1):
        return {}
    start = payload.rfind('"data":{', 0, payload.index('"jobReqId":'))
    if start < 0:
        return {}
    row, _ = json.JSONDecoder().raw_decode(payload, start + len('"data":'))
    return row if row.get("jobReqId") == ident and row.get("status") == "Approved" else {}


def extract(html: str, url: str) -> JobPosting | None:
    """Return a current Globant requisition only when the visible page agrees."""
    match = _DETAIL.fullmatch(url) if isinstance(url, str) else None
    if not match or not isinstance(html, str) or len(html) > 2 * 1024 * 1024:
        return None
    slug, ident = unquote(match[1]), match[2]
    if not re.fullmatch(r"[\w-]+", slug):
        return None
    page = _Page()
    try:
        page.feed(html)
        page.close()
        record = _record("".join(page.payload), slug, ident)
    except (ValueError, RecursionError):
        return None
    title, location, description = map(page.text, ("heading", "location", "description"))
    if (not page.brand or page.stack or page.text("button") != "Apply"
            or re.search(r"\b(?:closed|expired|talent pool|general application)\b", title, re.I)
            or not 3 <= len(title) <= 240 or title != page.text("title") or title != record.get("jobTitle")
            or not 2 <= len(location) <= 220 or location != record.get("location")
            or len(description) < 80 or "Globant" not in description
            or _CLOSED.search(" ".join(" ".join(page.article).split()))):
        return None
    # createdDateTime dates the requisition, not necessarily its publication.
    return JobPosting(source="static:globant", company="Globant", title=title, location=location,
                      url=url, req_id=ident, requisition_id=ident, board_posting_id=ident,
                      description=description[:12000], description_is_summary=len(description) > 12000)


_ORIGIN = "https://career.globant.com"
_SITEMAP = _ORIGIN + "/sitemap.xml"
_MAX_XML = 256_000
_BATCH = 8


def _links(xml: str) -> list[str]:
    """Read one urlset only. Never follow sitemap indexes or external references."""
    if (not isinstance(xml, str) or len(xml.encode("utf-8")) > _MAX_XML or "\x00" in xml
            or re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", xml, re.I)):
        raise watch.WatchError("Unsupported Globant sitemap XML.")
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise watch.WatchError("Malformed Globant sitemap.") from exc
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}" if root.tag.startswith("{") else ""
    if root.tag != ns + "urlset" or len(root) > crawl_pages._MAX_ROWS:
        raise watch.WatchError("Unexpected Globant sitemap format or size.")
    found = {}
    for row in root.findall(ns + "url"):
        locations = row.findall(ns + "loc")
        if len(locations) != 1 or len(locations[0]):
            continue
        match = _DETAIL.fullmatch((locations[0].text or "").strip())
        if not match:
            continue
        slug, ident = unquote(match[1]), match[2]
        if not re.fullmatch(r"[\w-]+", slug):
            continue
        # The sitemap includes Unicode slugs. Convert only validated URL segments.
        url = f"{_ORIGIN}/job/{quote(slug, safe='')}/{ident}"
        if found.setdefault(ident, url) != url:
            raise watch.WatchError("Conflicting Globant requisition links.")
    if not found:
        raise watch.WatchError("No eligible Globant detail links in the sitemap.")
    return [found[i] for i in sorted(found, key=int, reverse=True)]


def _batch(links, hour):
    """Check the two highest IDs plus a rotating window, without storing a cursor."""
    if len(links) <= _BATCH:
        return links
    older = links[2:]
    size = _BATCH - 2
    start = hour * size % len(older)
    return links[:2] + (older[start:] + older[:start])[:size]


async def _xml(address):
    # crawl_pages._get accepts only text/plain and text/html. Keep its IP pin,
    # Host and SNI checks for this single XML resource, without sharing cookies.
    host = crawl_pages._host(_SITEMAP)
    target = httpx.URL(_SITEMAP).copy_with(host=address)
    headers = {"Host": host, "User-Agent": crawl_pages._AGENT + "/1.0",
               "Accept": "application/xml, text/xml", "Accept-Encoding": "identity"}
    async with httpx.AsyncClient(timeout=6, trust_env=False, follow_redirects=False,
                                 verify=crawl_pages._tls()) as client:
        async with client.stream("GET", target, headers=headers,
                                 extensions={"sni_hostname": host}) as response:
            if response.status_code == 429:
                raise watch.Limited(response.headers.get("Retry-After"))
            if response.status_code != 200:
                raise watch.WatchError(f"Unexpected Globant sitemap status {response.status_code}.")
            mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
            if (mime not in {"application/xml", "text/xml"} or
                    response.headers.get("content-encoding", "identity").lower() != "identity"):
                raise watch.WatchError("Unexpected Globant sitemap format or encoding.")
            body = bytearray()
            async for chunk in response.aiter_raw(8192):
                if len(body) + len(chunk) > _MAX_XML:
                    raise watch.WatchError("Globant sitemap exceeds the size limit.")
                body.extend(chunk)
            return body.decode("utf-8-sig")


async def _collect(address):
    from protego import Protego

    agent = crawl_pages._AGENT
    rules = await crawl_pages._get(_ORIGIN + "/robots.txt", address, robots=True)
    policy = Protego.parse(rules)
    if not policy.can_fetch(_SITEMAP, agent):
        raise watch.WatchError("Globant robots policy disallows the sitemap.")
    delay = max(1, policy.crawl_delay(agent) or 0)
    rate = policy.request_rate(agent)
    if rate:
        if rate.start_time or rate.end_time or rate.requests < 1:
            raise watch.WatchError("Globant request window needs review.")
        delay = max(delay, rate.seconds / rate.requests)
    if delay > 15:
        raise watch.WatchError("Globant crawl delay exceeds the worker budget.")
    await asyncio.sleep(delay)
    links = _links(await _xml(address))
    allowed = [url for url in links if policy.can_fetch(url, agent)]
    if not allowed:
        raise watch.WatchError("Globant robots policy disallows the listed jobs.")
    postings = []
    # Read serially. A missing or expired individual vacancy must not erase
    # other verified jobs, but stop immediately on access or rate restrictions.
    try:
        async with asyncio.timeout(60):
            for url in _batch(allowed, int(time.time() // 3600)):
                await asyncio.sleep(delay)
                try:
                    html = await crawl_pages._get(url, address)
                except watch.Limited:
                    raise
                except (httpx.TimeoutException, UnicodeError):
                    continue
                except watch.WatchError as exc:
                    if str(exc) in {"Unexpected HTTP status 404.", "Unexpected HTTP status 410."}:
                        continue
                    raise
                job = extract(html, url)
                if job:
                    postings.append(job)
    except watch.Limited as exc:
        if not postings:
            raise
        raise extra_boards.DetailLimit("Globant rate limited (HTTP 429).", postings) from exc
    except (TimeoutError, httpx.HTTPError, watch.WatchError) as exc:
        if not postings:
            raise
        raise extra_boards.DetailLimit("Globant detail reads interrupted.", postings) from exc
    if not postings:
        raise watch.WatchError("No current Globant requisitions verified in this batch.")
    if len(postings) < len(links):
        raise extra_boards.DetailLimit(
            f"Verified {len(postings)} of {len(links)} Globant details in this hourly batch.", postings)
    return postings


def jobs(url: str, company: str, slug: str) -> list[JobPosting]:
    """Fetch one bounded slice of the approved Globant sitemap on a local worker."""
    if (url, company, slug) != (_SITEMAP, "Globant", "globant"):
        raise watch.WatchError("Unapproved Globant source.")
    if config.hosted() or find_spec("protego") is None:
        raise watch.WatchError("Globant requires a local worker with Protego.")
    address = crawl_pages._resolve(crawl_pages._host(url))
    return asyncio.run(asyncio.wait_for(_collect(address), timeout=90))
