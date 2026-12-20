"""Unverified evidence from an already rendered employer page.

Never fetch URLs, execute page scripts, create JobPostings or alter the registry.
Every URL still needs an independent ownership and vacancy check.
"""
from __future__ import annotations

from itertools import islice
import re
from urllib.parse import parse_qsl, unquote, urlsplit

from tools import review_company_sources as review
from .. import source_watch
from . import board_registry, crawl_pages, darwinbox, extra_boards, india_boards, listing_leads
from .base import canonical_job_url

_PROVIDERS = {*board_registry.PLATFORMS, *extra_boards.PLATFORMS, *india_boards.PLATFORMS,
              "workday", "oracle", "darwinbox"}
_MAX_LINKS = 3000
_MAX_BOARDS = 100
_PRIVATE = re.compile(r"token|secret|passw|session|auth|signature|credential|email|redirect|"
                      r"return|callback|key|(?:^|[_.-])(?:next|code|url|uri|target|sig)$", re.I)
_IGNORE = re.compile(r"/(?:login|logout|auth|signin|sign-in|register|account|page|search|"
                     r"job-search|job-list|locations?|filters?)(?:/|$)|"
                     r"\.(?:svg|gif|webp|jpeg|mp4|css|json|xml|csv|xlsx?|pptx?)$", re.I)


def _clean(base, raw):
    if (not isinstance(raw, str) or not 0 < len(raw) <= 2048 or raw.startswith(("#", "///"))
            or re.search(r"[\x00-\x20\\\x7f]", raw)):
        return ""
    url = review._safe_url(base, raw)
    if not url or source_watch._manual(url):
        return ""
    parts = urlsplit(url)
    path = unquote(parts.path)
    if (re.search(r"[\x00-\x1f\\?#@]|%[\da-fA-F]{2}|(?:^|/)\.\.?(?:/|$)", path)
            or _IGNORE.search(path)):
        return ""
    try:
        query = parse_qsl(parts.query, keep_blank_values=True, max_num_fields=35)
    except ValueError:
        return ""
    for key, value in query:
        if (_PRIVATE.search(key) or not re.fullmatch(r"[A-Za-z0-9_.-]+", key)
                or re.search(r"[:/\\@#?&=\x00-\x1f]|%[\da-fA-F]{2}", value)):
            return ""
    return url


def _hints(html):
    # Include board widgets and escaped URLs in hydration data. Never interpret scripts.
    normalized = html.replace(r"\/", "/").replace(r"\u002F", "/").replace(r"\u002f", "/")
    for match in review._EMBED.finditer(normalized):
        if (match.start() and normalized[match.start() - 1] in "\"'"
                and match.end() < len(normalized) and normalized[match.end()] in "\"'"):
            yield match[0]


def _supported(key, url):
    provider, _, slug = key.partition(":")
    if provider == "darwinbox":
        return slug in darwinbox.TARGETS
    if provider == "oracle":
        return (re.fullmatch(r"[a-z0-9-]+\.fa\.(?:ocs|em2|us2|ap2)", slug)
                and re.search(r"/sites/CX_\d+(?:/|$)", urlsplit(url).path))
    if provider == "workday":
        return bool(re.fullmatch(r"[a-z0-9-]+:wd\d{1,3}:[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", slug))
    return provider in _PROVIDERS and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", slug))


def extract(page_url, html="", links=()):
    """Return same-site job URLs and supported board IDs mapped to their evidence URL."""
    result = {"leads": [], "boards": {}}
    page = _clean(page_url, page_url)
    if not page:
        return result
    host = crawl_pages._host(page)
    if (not isinstance(html, str) or len(html) > crawl_pages._MAX_HTML
            or len(html.encode("utf8", "replace")) > crawl_pages._MAX_HTML):
        html = ""
    if not isinstance(links, (list, tuple)):
        links = ()
    seen = set()

    def consider(raw, board_only=False):
        url = _clean(page, raw)
        if not url:
            return
        key = review.board(url)
        if key:
            if len(result["boards"]) < _MAX_BOARDS and _supported(key, url):
                result["boards"].setdefault(key, url)
            return
        if board_only or len(seen) >= listing_leads._MAX_RESULTS or not review.related(page, url):
            return
        if listing_leads._href(page, host, url) != url:
            return
        identity = canonical_job_url(url)
        if identity and identity not in seen:
            seen.add(identity)
            result["leads"].append(url)

    for row in listing_leads.extract(html, page):
        consider(row["url"])
    for link in links[:_MAX_LINKS]:
        consider(link)
    for match in islice(review._ATTR.finditer(html), _MAX_LINKS):
        consider(match[1], board_only=match[0].lower().startswith("src"))
    for link in islice(_hints(html), _MAX_LINKS):
        consider(link, board_only=True)
    return result
