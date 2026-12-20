"""Read reviewed Avature RSS listings from the employer's public job search."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from importlib.util import find_spec
import re
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx

from .. import config, watch
from . import crawl_pages
from .base import JobPosting

# Exact URLs advertised by the employers. A different portal or query needs
# its own review. The two Deloitte portals share a brand but not a job ID space.
_FEEDS = {
    "https://jobs.slalom.com/en_US/careersmarketplace/SearchJobs/feed/":
        ("Slalom Consulting", "slalom", "careersmarketplace"),
    "https://usijobs.deloitte.com/en_US/careersUSI/SearchJobs/feed/?jobRecordsPerPage=10&":
        ("Deloitte", "deloitte-usi", "careersUSI"),
    "https://apply.deloitte.com/en_US/careers/SearchJobs/feed/?jobRecordsPerPage=10&":
        ("Deloitte", "deloitte-us", "careers"),
}
_XML_TYPES = ("application/rss+xml", "application/xml", "text/xml")
_LIMIT = 256_000


def supports(url: str) -> bool:
    return url in _FEEDS


def _portal(url, company, slug):
    record = _FEEDS.get(url)
    if not record or record[:2] != (company, slug):
        raise watch.WatchError("Employer feed has no matching approved source.")
    return record[2]


async def _read_feed(url, address):
    """Use the same pinned address, certificate name and policy as the page reader."""
    from protego import Protego

    host = crawl_pages._host(url)
    agent = crawl_pages._AGENT
    rules = await crawl_pages._get(f"https://{host}/robots.txt", address, robots=True)
    policy = Protego.parse(rules)
    if not policy.can_fetch(url, agent):
        raise watch.WatchError("Employer disallows this feed in robots.txt.")
    delay = policy.crawl_delay(agent) or 0
    rate = policy.request_rate(agent)
    if rate:
        if rate.start_time or rate.end_time or rate.requests < 1:
            raise watch.WatchError("Employer feed request window needs review.")
        delay = max(delay, rate.seconds / rate.requests)
    if delay > 15:
        raise watch.WatchError("Employer crawl delay exceeds the worker budget.")
    if delay:
        await asyncio.sleep(delay)

    target = httpx.URL(url).copy_with(host=address)
    headers = {"Host": host, "User-Agent": agent + "/1.0", "Accept-Encoding": "identity",
               "Accept": ", ".join(_XML_TYPES)}
    async with httpx.AsyncClient(timeout=6, trust_env=False, follow_redirects=False,
                                 verify=crawl_pages._tls()) as client:
        async with client.stream("GET", target, headers=headers,
                                 extensions={"sni_hostname": host}) as response:
            if response.status_code == 429:
                raise watch.Limited(response.headers.get("Retry-After"))
            if response.status_code != 200:
                raise watch.WatchError(f"Unexpected employer feed status {response.status_code}.")
            mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
            if (mime not in _XML_TYPES or
                    response.headers.get("content-encoding", "identity").lower() != "identity"):
                raise watch.WatchError("Unexpected employer feed format or encoding.")
            body = bytearray()
            async for chunk in response.aiter_raw(8192):
                if len(body) + len(chunk) > _LIMIT:
                    raise watch.WatchError("Employer feed exceeds the size limit.")
                body.extend(chunk)
            return body.decode("utf-8-sig")


def extract(xml: str, url: str, company: str, slug: str) -> list[JobPosting]:
    """Accept a single known channel with same-origin, individually numbered jobs."""
    portal = _portal(url, company, slug)
    if (not isinstance(xml, str) or len(xml.encode("utf-8")) > _LIMIT or "\x00" in xml
            or re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", xml, re.I)):
        raise watch.WatchError("Unsupported employer feed XML.")
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise watch.WatchError("Malformed employer feed XML.") from exc
    origin = "https://" + urlsplit(url).netloc
    base = f"{origin}/en_US/{portal}"
    channels = root.findall("channel")
    if (root.tag != "rss" or len(channels) != 1 or channels[0].findtext("title") != portal
            or channels[0].findtext("link") != base):
        raise watch.WatchError("Unexpected employer feed channel.")
    items = channels[0].findall("item")
    if len(items) > crawl_pages._MAX_ROWS:
        raise watch.WatchError("Employer feed exceeds the listing limit.")
    path = re.compile(re.escape(f"{origin}/{portal}/JobDetail/") + r"([A-Za-z0-9-]{1,300})/([0-9]{2,12})")
    rows = {}
    today = datetime.now(timezone.utc).date()
    for item in items:
        link = item.findtext("link", "").strip()
        match = path.fullmatch(link)
        title = " ".join(item.findtext("title", "").split())
        if (not match or item.findtext("guid") != link or not 2 <= len(title) <= 300
                or not title.isprintable() or "<" in title or ">" in title):
            continue
        try:
            published = parsedate_to_datetime(item.findtext("pubDate", "")).date()
        except (TypeError, ValueError, OverflowError):
            continue
        if published > today:
            continue
        name, code = match.groups()
        # The original RSS links redirect to this locale on the same host.
        # Avoid a network request for each redirect. Never follow other links.
        # These feeds omit location. A portal or a team name alone is not
        # sufficient evidence for assigning the job to a country.
        rows[code] = JobPosting(
            source="static:" + slug, company=company, title=title,
            url=f"{base}/JobDetail/{name}/{code}", board_posting_id=code,
            posted_at=published.isoformat(), description_is_summary=True,
        )
    if items and not rows:
        raise watch.WatchError("Employer feed returned no recognizable job links.")
    return list(rows.values())


def jobs(url: str, company: str, slug: str) -> list[JobPosting]:
    _portal(url, company, slug)
    if config.hosted() or find_spec("protego") is None:
        raise watch.WatchError("Employer feeds require the local worker with Protego.")
    address = crawl_pages._resolve(crawl_pages._host(url))
    xml = asyncio.run(asyncio.wait_for(_read_feed(url, address), timeout=30))
    return extract(xml, url, company, slug)
