"""Opt-in static employer listings. Fetch one page, extract locally, never follow links."""
from __future__ import annotations

import asyncio
from functools import lru_cache
from dataclasses import dataclass
from datetime import date
import hashlib
from importlib.util import find_spec
from ipaddress import ip_address
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import socket
from threading import Thread
from urllib.parse import urljoin, urlsplit

import httpx

from .. import config, watch
from .base import JobPosting, canonical_job_url

_AGENT = "RoleTrail"
_MAX_HTML = 2 * 1024 * 1024
_MAX_ROWS = 300
_BLOCKED = ("localhost", "local", "internal", "home.arpa", "onion", "localdomain",
            "linkedin.com", "lnkd.in", "facebook.com", "instagram.com", "x.com",
            "twitter.com", "t.me", "telegram.org", "whatsapp.com", "reddit.com",
            "naukri.com", "instahyre.com", "indeed.com", "glassdoor.com")
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


@dataclass(frozen=True)
class Page:
    slug: str
    company: str
    url: str
    row: str
    title: str
    link: str
    location: str = ""
    description: str = ""
    posted: str = ""
    deadline: str = ""
    id: str = ""
    total: str = ""
    interval_minutes: int = 30


def _host(url):
    if (not isinstance(url, str) or not url.isascii() or len(url) > 2048
            or re.search(r"[\x00-\x20\x7f\\#]", url)):
        raise ValueError("Expected a public HTTPS employer URL.")
    parts = urlsplit(url)
    host = parts.netloc.lower()
    if (parts.scheme != "https" or len(host) > 253 or not _HOST.fullmatch(host)
            or any(host == name or host.endswith("." + name) for name in _BLOCKED)):
        raise ValueError("Use an employer domain over HTTPS without credentials, ports or fragments.")
    return host


def load_pages(path: Path) -> dict[str, Page]:
    if not path.exists():
        return {}
    if config.hosted() or not path.is_file() or path.stat().st_size > 64_000:
        raise ValueError("Use a small local crawl-pages.json file.")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or set(data) != {"pages"}:
            raise ValueError
        entries = data["pages"]
        if not isinstance(entries, list) or len(entries) > 20:
            raise ValueError
        pages, hosts = {}, set()
        for entry in entries:
            page = Page(**entry)
            for key, value in entry.items():
                if key != "interval_minutes" and (not isinstance(value, str) or not value.strip()
                        or value != value.strip() or not value.isprintable()
                        or (key != "url" and len(value) > 200)):
                    raise ValueError
            host = _host(page.url)
            if (not re.fullmatch("[a-z0-9][a-z0-9-]{0,47}", page.slug)
                    or type(page.interval_minutes) is not int or not 15 <= page.interval_minutes <= 10080
                    or host in hosts or "page:" + page.slug in pages):
                raise ValueError
            hosts.add(host)
            pages["page:" + page.slug] = page
        return pages
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError("Invalid crawl-pages.json. Check selectors, unique slugs/hosts and intervals.") from exc


def check_dependencies():
    if any(find_spec(name) is None for name in ("crawl4ai", "protego")):
        raise watch.WatchError("Install the optional requirements-crawler.txt dependencies.")


def _resolve(host):
    # A timed-out OS resolver must not block the scheduling loop on shutdown.
    result = Queue(maxsize=1)

    def resolve():
        try:
            result.put(socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM))
        except OSError:
            result.put([])

    Thread(target=resolve, daemon=True).start()
    try:
        addresses = [ip_address(answer[4][0]) for answer in result.get(timeout=4)]
    except Empty:
        raise watch.WatchError("Employer DNS lookup timed out.") from None
    if not addresses:
        raise watch.WatchError("Employer DNS lookup failed.")
    if any(not addr.is_global or addr.is_multicast or addr.is_reserved
                            or (addr.version == 6 and (addr.ipv4_mapped or addr.sixtofour or addr.teredo))
                            for addr in addresses):
        raise watch.WatchError("Employer must resolve exclusively to public addresses.")
    return str(min(addresses, key=lambda addr: addr.version))


@lru_cache(maxsize=1)
def _tls():
    # Reuse the verified CA bundle across sites. Each request still has its own
    # cookies, TCP connection, pinned address and certificate hostname check.
    return httpx.create_ssl_context(trust_env=False)


class PageRedirect(watch.WatchError):
    """No automatic redirects. A review tool may inspect the destination."""

    def __init__(self, status, location):
        super().__init__(f"Unexpected HTTP status {status}.")
        self.location = location


async def _get(url, address, *, robots=False, review_redirects=False):
    host = _host(url)
    # Pin the validated IP for both requests. Keep the employer hostname for
    # HTTP routing, TLS SNI and certificate verification. Never reuse cookies.
    target = httpx.URL(url).copy_with(host=address)
    headers = {"Host": host, "User-Agent": _AGENT + "/1.0", "Accept-Encoding": "identity",
               "Accept": "text/plain" if robots else "text/html"}
    limit = 512_000 if robots else _MAX_HTML
    async with httpx.AsyncClient(timeout=6, trust_env=False, follow_redirects=False,
                                 verify=_tls()) as client:
        async with client.stream("GET", target, headers=headers,
                                 extensions={"sni_hostname": host}) as response:
            if response.status_code == 429:
                raise watch.Limited(response.headers.get("Retry-After"))
            if robots and response.status_code in (404, 410):
                return ""
            if (not robots or review_redirects) and response.status_code in {301, 302, 303, 307, 308}:
                raise PageRedirect(response.status_code, response.headers.get("location", ""))
            if response.status_code != 200:
                raise watch.WatchError(f"Unexpected HTTP status {response.status_code}.")
            content_type = response.headers.get("content-type", "").split(";")[0].lower().strip()
            if (content_type != headers["Accept"]
                    or response.headers.get("content-encoding", "identity").lower() != "identity"):
                raise watch.WatchError("Unexpected page format or encoding.")
            data = bytearray()
            async for chunk in response.aiter_raw(8192):
                if len(data) + len(chunk) > limit:
                    raise watch.WatchError("Employer response exceeds the size limit.")
                data.extend(chunk)
            text = data.decode("utf-8-sig")
            if robots and "<html" in text.lower():
                raise watch.WatchError("Malformed robots response.")
            return text


async def _fetch(page, address):
    from protego import Protego

    async with asyncio.timeout(30):
        policy = Protego.parse(await _get(urljoin(page.url, "/robots.txt"), address, robots=True))
        if not policy.can_fetch(page.url, _AGENT):
            raise watch.WatchError("The employer's robots policy disallows this page.")
        delay = policy.crawl_delay(_AGENT) or 0
        rate = policy.request_rate(_AGENT)
        if rate:
            if rate.start_time or rate.end_time or rate.requests < 1:
                raise watch.WatchError("This robots request window needs manual review.")
            delay = max(delay, rate.seconds / rate.requests)
        if delay > 15:
            raise watch.WatchError("The employer's crawl delay exceeds the worker budget.")
        if delay:
            await asyncio.sleep(delay)
        return await _get(page.url, address)


def _extract(page, html):
    # The optional dependency imports LiteLLM even for local CSS extraction.
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    from crawl4ai.extraction_strategy import JsonCssExtractionStrategy

    class ListingStrategy(JsonCssExtractionStrategy):
        def _get_base_elements(self, parsed_html, selector):
            if parsed_html.select_one('[rel~="next"][href]'):
                raise watch.WatchError("Paginated listings require a dedicated adapter.")
            elements = parsed_html.select(selector, limit=_MAX_ROWS + 1)
            if not 1 <= len(elements) <= _MAX_ROWS:
                raise watch.WatchError("Empty or oversized careers listing.")
            if page.total:
                counts = parsed_html.select(page.total, limit=2)
                if len(counts) != 1 or counts[0].get_text(strip=True) != str(len(elements)):
                    raise watch.WatchError("Advertised count differs from extracted rows.")
            return elements

        def _get_elements(self, element, selector):
            matches = element.select(selector, limit=2)
            return matches if len(matches) == 1 else []

        def _get_element_text(self, element):
            return element.get_text(" ", strip=True)

    fields = []
    attributes = {"link": "href", "posted": "datetime", "deadline": "datetime"}
    for name in ("title", "link", "location", "description", "posted", "deadline", "id"):
        if selector := getattr(page, name):
            field = {"name": name, "selector": selector, "type": "text", "default": ""}
            if name in attributes:
                field.update(type="attribute", attribute=attributes[name])
            fields.append(field)
    schema = {"name": page.slug, "baseSelector": page.row, "fields": fields}
    return ListingStrategy(schema, verbose=False).extract(page.url, html)


def _snapshot(page, rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= _MAX_ROWS:
        raise watch.WatchError("No complete list of job records.")
    results, postings, urls = {}, {}, set()
    for row in rows:
        for field in ("title", "link", "location", "description", "posted", "deadline", "id"):
            if not getattr(page, field):
                continue
            value = row.get(field) if isinstance(row, dict) else None
            if (not isinstance(value, str) or not value.strip()
                    or re.search(r"[\x00-\x08\x0b-\x1f\x7f]", value)
                    or len(value) > {"link": 2048, "description": 12000}.get(field, 500)):
                raise watch.WatchError(f"Missing, ambiguous or invalid {field} field.")
        title = " ".join(row["title"].split())
        location = " ".join(row.get("location", "").split())
        href = row["link"]
        if any(char.isspace() for char in href) or "\\" in href or "#" in href:
            raise watch.WatchError("Invalid posting URL.")
        url = urljoin(page.url, href)
        if _host(url) != _host(page.url):
            raise watch.WatchError("Posting links must stay on the employer host.")
        canonical = canonical_job_url(url)
        if not canonical or canonical == canonical_job_url(page.url) or canonical in urls:
            raise watch.WatchError("Expected distinct employer job links.")
        urls.add(canonical)
        code = row.get("id")
        if code and not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", code):
            raise watch.WatchError("Expected one stable posting ID.")
        key = code or hashlib.sha256(canonical.encode()).hexdigest()[:32]
        ident = "id:" + key
        if ident in results:
            raise watch.WatchError("Duplicate posting ID on the employer page.")
        published, deadline = watch._time(row.get("posted")), watch._time(row.get("deadline"))
        posted = row.get("posted", "")
        if posted and published is None:
            # A calendar day without a timezone cannot establish a publication instant.
            if date.fromisoformat(posted).isoformat() != posted:
                raise watch.WatchError("Invalid publication date.")
        if page.deadline and (deadline is None or (published is not None and deadline <= published)):
            raise watch.WatchError("Invalid deadline.")
        results[ident] = (title, location, url, published, deadline)
        postings[ident] = JobPosting(
            source="page:" + page.slug, company=page.company, title=title,
            location=location, url=url, board_posting_id=key, posted_at=posted[:10],
            source_expires_at=deadline, description=row.get("description", ""),
            description_is_summary=True,
        )
    return results, postings


def snapshot(page: Page, *, capture=None):
    """Return only complete, nonempty static lists. Invalid snapshots never update capture."""
    if config.hosted():
        raise watch.WatchError("Static employer collection runs in the local worker only.")
    check_dependencies()
    try:
        address = _resolve(_host(page.url))
        html = asyncio.run(_fetch(page, address))
        if not re.search(r"</html\s*>\s*$", html, re.I):
            raise watch.WatchError("Possibly incomplete HTML page.")
        results, postings = _snapshot(page, _extract(page, html))
    except watch.WatchError:
        raise
    except Exception as exc:
        raise watch.WatchError("Unable to validate the employer page or CSS selectors.") from exc
    if capture is not None:
        capture.update(postings)
    return results
