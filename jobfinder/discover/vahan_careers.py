"""Verify Vahan's own openings against the public application form on each job page."""
from __future__ import annotations

import asyncio
import re
from urllib.parse import urljoin

import httpx

from .. import config, watch
from . import enterprise_cards, extra_boards
from .base import JobPosting
from .reviewed_careers import _Page, _text

_BASE = "https://www.vahan.ai/careers/"
TARGETS = {"vahan-ai": ("Vahan.ai", _BASE)}
_PATH = re.compile(r"/careers/([a-z0-9]+(?:-[a-z0-9]+){1,16})/")
_CLOSED = re.compile(r"\b(?:closed|expired|no longer (?:available|accepting|hiring)|"
                     r"(?:role|position|job) (?:is |has been )?filled|not accepting applications)\b", re.I)
_MAX_DETAILS = 12


def _verified_page(html, url, title):
    root = _Page(html).root
    if ([link.get("href") for link in root.findall('.//link[@rel="canonical"]')] == [url]
            and [_text(t) for t in root.iter("title")] == ["Vahan — " + title]):
        return root
    return None


def _cards(html):
    root = _verified_page(html, _BASE, "Careers")
    if root is None:
        raise watch.WatchError("Unexpected Vahan careers index.")
    cards, conflicts = {}, set()
    for row in root.findall('.//div[@class="job-row"]'):
        links = row.findall('a[@class="job-apply"]')
        if len(links) != 1 or _text(links[0]) != "Apply" or _CLOSED.search(_text(row)):
            continue
        match = _PATH.fullmatch(links[0].get("href", ""))
        title = _text(row.find('p[@class="job-title"]'))
        city, _, kind = _text(row.find('p[@class="job-loc"]')).partition(" · ")
        if (not match or len(match[1]) > 128 or not 3 <= len(title) <= 180
                or not 2 <= len(city) <= 150 or not 2 <= len(kind) <= 40):
            continue
        card = (title, city, kind)
        if cards.setdefault(match[1], card) != card:
            conflicts.add(match[1])
    return {key: card for key, card in cards.items() if key not in conflicts}


def _detail(html, key, card):
    title, city, kind = card
    url = urljoin(_BASE, key + "/")
    root = _verified_page(html, url, title)
    if root is None:
        return None
    department, _, location = _text(root.find('.//p[@class="jr-meta"]')).partition(" · ")
    forms = root.findall('.//form[@id="apply"]')
    if (_text(root.find('.//h1[@class="jr-title"]')).removesuffix(".") != title
            or _text(root.find('.//span[@class="jr-pill"]')) != kind
            or not department or location not in {city, city + ", India"}
            or len(forms) != 1 or _CLOSED.search(_text(root.find(".//body")))):
        return None
    form = forms[0]
    if (form.get("data-slug") != key or form.get("data-role") != title
            or form.find('.//input[@name="email"][@type="email"]') is None
            or form.find('.//input[@name="resumeUrl"][@type="url"]') is None
            or not any(_text(b) == "Submit Application" for b in form.findall('.//button[@type="submit"]'))):
        return None
    body = _text(root.find('.//div[@class="jr-body"]'))
    return JobPosting(source="static:vahan-ai", company="Vahan.ai", board_posting_id=key,
                      title=title, location=location, url=url, employment_type=kind,
                      description=body[:12000], description_is_summary=not body or len(body) > 12000)


async def _check():
    read = await enterprise_cards._reader(_BASE)
    cards = _cards(await read(_BASE))
    jobs = []
    for key, card in list(cards.items())[:_MAX_DETAILS]:
        try:
            job = _detail(await read(urljoin(_BASE, key + "/")), key, card)
        except (watch.WatchError, httpx.HTTPError) as exc:
            if str(exc) in {"Unexpected HTTP status 404.", "Unexpected HTTP status 410."}:
                continue
            if jobs:
                raise extra_boards.DetailLimit("Vahan detail check interrupted.", jobs) from exc
            raise
        if job:
            jobs.append(job)
    if not jobs:
        raise watch.WatchError("No current Vahan application forms could be verified.")
    if len(cards) > _MAX_DETAILS:
        raise extra_boards.DetailLimit("Vahan detail limit reached.", jobs)
    return jobs


def jobs(url, company, slug):
    if config.hosted() or TARGETS.get(slug) != (company, url):
        raise watch.WatchError("Unapproved Vahan career page.")
    return asyncio.run(asyncio.wait_for(_check(), 70))
