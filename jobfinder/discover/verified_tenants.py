"""Employer-published cards. Application destinations are for manual use only."""
from __future__ import annotations

import asyncio
from collections import Counter
import re
from urllib.parse import urlsplit

from .. import config, watch
from . import enterprise_cards, static_jobs
from .base import JobPosting
from .reviewed_careers import _INACTIVE, _Page, _text

TARGETS = {"searce": ("Searce", "https://www.searce.com/join-us")}
_JOB = re.compile(r"/jobs/view/(?:[a-z0-9-]|%E2%80%93){2,160}-at-searce-inc-([1-9]\d{8,11})")


def _searce(root):
    if (_text(root.find(".//title")) != "Searce | AI Outcome Engineering"
            or not any(_text(h).lower() == "open positions" for h in root.iter("h2"))):
        return
    for card in root.iter("article"):
        title = _text(card.find("./div/h3"))
        meta = _text(card.find("./div/p")).split(" | ")
        links = card.findall("./a")
        if (len(links) != 1 or not 3 <= len(title) <= 155 or _INACTIVE.search(_text(card))
                or static_jobs._GENERIC.fullmatch(title) or len(meta) != 2 or not all(meta)
                or links[0].get("aria-label") != "Apply to " + title):
            continue
        # Strip transient referrer and tracking values before persisting the link.
        url = links[0].get("href", "").partition("?")[0]
        if not re.fullmatch(r"https://(?:[a-z]{2}|www)\.linkedin\.com/jobs/view/[^?#]+", url):
            continue
        match = _JOB.fullmatch(urlsplit(url).path)
        if match:
            yield JobPosting(source="static:searce", company="Searce", title=title,
                             location=meta[1], board_posting_id=match[1],
                             url=url, description_is_summary=True)


def extract(html, slug):
    if slug != "searce":
        return []
    rows = list(_searce(_Page(html).root))
    counts = Counter(r.board_posting_id for r in rows)
    return [r for r in rows if counts[r.board_posting_id] == 1]


async def _read(url):
    read = await enterprise_cards._reader(url)
    return await read(url)


def jobs(url, company, slug):
    if config.hosted() or TARGETS.get(slug) != (company, url):
        raise watch.WatchError("Unapproved employer page.")
    rows = extract(asyncio.run(asyncio.wait_for(_read(url), 40)), slug)
    if not rows:
        raise watch.WatchError("No employer job cards could be verified.")
    return static_jobs._check_details(rows, config.ROOT / "private/company-review")
