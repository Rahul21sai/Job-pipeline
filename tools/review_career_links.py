"""Inspect unambiguous public careers links for explicit ATS destinations.

Run from the repo root with python -m tools.review_career_links. Requires
Protego from requirements-crawler.txt. Allows one rechecked same-host redirect,
never changes the board registry and never treats a link as a vacancy.
"""
from __future__ import annotations

import asyncio
from collections import Counter
import csv
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urljoin, urlsplit

from jobfinder import config, watch
from jobfinder.discover import crawl_pages

_BOARD_HOSTS = {
    "boards.greenhouse.io": "greenhouse",
    "job-boards.greenhouse.io": "greenhouse",
    "jobs.lever.co": "lever",
    "jobs.ashbyhq.com": "ashby",
}


class BoardLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.boards = set()

    def handle_starttag(self, tag, attrs):
        if tag not in {"a", "iframe", "script"}:
            return
        url = dict(attrs).get("href" if tag == "a" else "src") or ""
        try:
            link = urlsplit(url)
        except ValueError:
            return
        platform = _BOARD_HOSTS.get(link.netloc.lower())
        if not platform or link.scheme != "https":
            return
        slug = link.path.lstrip("/").split("/")[0]
        if platform == "greenhouse" and slug == "embed":
            slug = parse_qs(link.query).get("for", [""])[0]
        if slug not in {"embed", "jobs", "apply"} and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", slug):
            self.boards.add(platform + ":" + slug)


async def inspect_page(url):
    try:
        host = crawl_pages._host(url)
        address = await asyncio.to_thread(crawl_pages._resolve, host)
        page = crawl_pages.Page("review", "", url, "", "", "")
        links = BoardLinks()
        try:
            html = await crawl_pages._fetch(page, address)
        except crawl_pages.PageRedirect as move:
            destination = urljoin(url, move.location)
            if not move.location or destination == url:
                raise
            # Treat a redirect to a known ATS as evidence. Never visit it here.
            links.handle_starttag("a", [("href", destination)])
            if links.boards:
                return "Board link", sorted(links.boards)
            if crawl_pages._host(destination) != host:
                raise
            # Fetch robots again, including rate controls, before a changed path.
            await asyncio.sleep(1)
            page = crawl_pages.Page("review", "", destination, "", "", "")
            html = await crawl_pages._fetch(page, address)
        links.feed(html)
        return ("Board link" if links.boards else "No board link"), sorted(links.boards)
    except watch.Limited:
        return "Rate limited", []
    except watch.WatchError as exc:
        return str(exc)[:110], []
    except Exception as exc:
        return "Check failed · " + type(exc).__name__, []


async def review(rows, output: Path):
    gate = asyncio.Semaphore(10)
    counts = Counter()
    hosts = Counter(urlsplit(row["lead_url"]).hostname for row in rows)

    async def check(row):
        url = row["lead_url"]
        stamp = None
        if row["review_flags"] or hosts[urlsplit(url).hostname] != 1:
            state, boards = "Review identity", []
        else:
            async with gate:
                state, boards = await inspect_page(url)
                stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        counts[state] += 1
        return dict(company=row["company"], url=url, state=state, boards=boards, checked_at=stamp)

    temp = output.with_suffix(".tmp")
    # Resume an interrupted review without contacting already checked sites twice.
    completed = {}
    if temp.is_file():
        for line in temp.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
                completed[item["company"], item["url"]] = item
            except (ValueError, KeyError, TypeError):
                continue
    pending = []
    with temp.open("w", encoding="utf-8") as stream:
        for row in rows:
            item = completed.get((row["company"], row["lead_url"]))
            if item is None:
                pending.append(check(row))
            else:
                print(json.dumps(item), file=stream, flush=True)
                counts[item["state"]] += 1
        for i, task in enumerate(asyncio.as_completed(pending), len(rows) - len(pending) + 1):
            result = await task
            print(json.dumps(result), file=stream, flush=True)
            if i % 50 == 0:
                print(i, counts.most_common(4), flush=True)
    temp.replace(output)
    print(counts)


def main():
    if config.hosted():
        raise SystemExit("Run this review in a local workspace.")
    from importlib.util import find_spec
    if not find_spec("protego"):
        raise SystemExit("Install the Protego version in requirements-crawler.txt for this review.")
    with (config.ROOT / "resources/companies.csv").open(encoding="utf-8-sig", newline="") as source:
        rows = [r for r in csv.DictReader(source) if r["source_categories"] == "careers_link"]
    output = config.ROOT / "private/career-links.jsonl"
    output.parent.mkdir(exist_ok=True)
    asyncio.run(review(rows, output))


if __name__ == "__main__":
    main()
