"""Optional, local-only Firecrawl review for public employer pages.

The hourly collector never spends Firecrawl credits. A rendered page produces
research leads only. Activate sources only after an independent identity and
live listing check. Credentials never go in a command, result or log.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
import sqlite3
import time
from urllib.parse import urlsplit

import httpx
from dotenv import dotenv_values

from jobfinder import config, rendered_sources, source_watch
from jobfinder.discover import crawl_pages, rendered_candidates
from tools import crawler_inventory, review_company_sources as review

_API = "https://api.firecrawl.dev/v2"
_MAX_REPLY = 6 * 1024 * 1024


class StopReview(Exception):
    """A non-retryable problem for this run, with a public error message."""


def key(private):
    path = private / "firecrawl.env"
    value = dotenv_values(path, interpolate=False, encoding="utf-8-sig").get("FIRECRAWL_API_KEY") if path.is_file() else ""
    if not value or not value.isascii() or not value.isprintable() or " " in value:
        raise StopReview("Save FIRECRAWL_API_KEY in private/firecrawl.env before using --firecrawl.")
    return value


def _request(client, path, payload=None):
    try:
        with client.stream("GET" if payload is None else "POST", _API + path, json=payload,
                           follow_redirects=False) as response:
            if response.status_code in (401, 402, 403, 429):
                raise StopReview(f"Firecrawl HTTP {response.status_code}. Check the key, credits or rate limit.")
            if response.status_code != 200:
                raise ValueError("Firecrawl did not return a page.")
            body = bytearray()
            for chunk in response.iter_bytes():
                if len(body) + len(chunk) > _MAX_REPLY:
                    raise ValueError("Response too large.")
                body.extend(chunk)
            obj = json.loads(body)
            if obj.get("success") is not True or not isinstance(obj.get("data"), dict):
                raise ValueError("Invalid response.")
            return obj["data"]
    except (httpx.HTTPError, AttributeError, ValueError, RecursionError, TypeError):
        # Exception text could contain headers or an echoed response.
        raise StopReview("Firecrawl request failed. Review the provider dashboard before retrying.") from None


def _credits(client):
    amount = _request(client, "/team/credit-usage").get("remainingCredits")
    if type(amount) is not int or amount <= 0:
        raise StopReview("No available Firecrawl credits could be confirmed.")
    return amount


def _remote(client, url):
    data = _request(client, "/scrape", dict(
        url=url, formats=["rawHtml", "links"], onlyMainContent=False, parsers=[],
        proxy="basic", maxAge=0, storeInCache=False, timeout=30000,
    ))
    meta = data.get("metadata") or {}
    final = meta.get("url") or meta.get("sourceURL")
    if meta.get("statusCode") != 200 or not final or final.rstrip("/") != url.rstrip("/"):
        raise ValueError("Check destination or HTTP status.")
    return rendered_candidates.extract(url, data.get("rawHtml") or "", data.get("links") or ())


def _eligible(row, owners, records, blocked, base):
    if row.get("eligible") is not True:
        return False
    name, url, seed = row["company"], row["url"], row["seed"]
    if (not rendered_sources._allowed(seed, name, owners)
            or not crawler_inventory._public(url) or urlsplit(url).query or urlsplit(url).fragment
            or (url in owners and not rendered_sources._allowed(url, name, owners))):
        return False
    candidates, _ = crawler_inventory._candidates(
        name, "", seed, records.get(seed), base, blocked, time.time())
    return url in candidates


async def _permitted(url, checker):
    try:
        async with asyncio.timeout(25):
            policy, _, delay = await checker._policy(url)
            if not all(policy.can_fetch(url, agent) for agent in (crawl_pages._AGENT, "FirecrawlAgent")):
                return False
            await asyncio.sleep(delay)
        return True
    except Exception:
        return False


def _offline(url, base):
    capture = base / "live-pages" / (sha256(url.encode()).hexdigest() + ".html.gz")
    with gzip.open(capture, "rb") as stream:
        text = stream.read(crawl_pages._MAX_HTML + 1).decode("utf8")
    return rendered_candidates.extract(url, text)


async def run(rows, base, output, *, client=None, limit=0):
    """Re-check approval at execution and checkpoint every paid URL before requesting it."""
    owners = source_watch.inventory()
    records = {r["seed"]: r for file in ("live.jsonl", "pending.jsonl")
               for r in source_watch.records(base / file)}
    blocked = crawler_inventory._cooldowns(records)
    done = {r.get("url") for r in crawler_inventory._jsonl(output)
            if r.get("state") in ("requested", "reviewed")}
    stats = Counter()
    budget = min(limit, _credits(client)) if client is not None else 0
    checker = review.Review(on_read=lambda *_: None, concurrency=1) if client is not None else None
    with output.open("a", encoding="utf8") as dest:
        def record(item, state, **fields):
            row = dict(company=item["company"], url=item["url"], state=state,
                       checked_at=datetime.now(timezone.utc).isoformat(), **fields)
            print(json.dumps(row), file=dest, flush=True)
            stats[state] += 1

        for item in sorted(rows, key=lambda r: r.get("priority", 99)):
            if not _eligible(item, owners, records, blocked, base):
                stats["held"] += 1
                continue
            url = item["url"]
            if url in done:
                stats["already checked"] += 1
                continue
            if client is not None:
                if budget <= 0:
                    stats["deferred"] += 1
                    continue
                if not await _permitted(url, checker):
                    record(item, "policy review")
                    continue
                record(item, "requested")
                budget -= 1
            done.add(url)
            try:
                result = _remote(client, url) if client is not None else _offline(url, base)
            except (ValueError, OSError, AttributeError, TypeError, RecursionError):
                record(item, "review failed")
                continue
            record(item, "reviewed", **result)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firecrawl", action="store_true", help="Use paid requests instead of local captures.")
    parser.add_argument("--limit", type=int, default=0, help="Maximum paid page requests for this run.")
    args = parser.parse_args()
    if config.hosted() or config.DB_PATH != config.ROOT / "data/jobfinder.db":
        parser.error("Use only in the local V1 workspace.")
    if args.firecrawl and args.limit < 1:
        parser.error("Specify a positive --limit before any paid calls.")
    base = source_watch.root()
    folder = base.parent / "firecrawl-review"
    plan = folder / "eligibility.jsonl"
    if not plan.is_file():
        parser.error("Prepare the reviewed eligibility list in private/firecrawl-review first.")
    rows = [json.loads(s) for s in plan.read_text(encoding="utf-8-sig").splitlines() if s.strip()]
    if not args.firecrawl:
        print(dict(asyncio.run(run(rows, base, folder / "offline.jsonl"))))
        return
    from jobfinder import employer_jobs
    try:
        token = key(base.parent)
        with closing(sqlite3.connect(folder / "review-lock.db", timeout=0)) as lock:
            try:
                lock.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError:
                raise StopReview("Unable to reserve the local Firecrawl review. Check for an active run.") from None
            _, _, counts = employer_jobs.snapshot(timeout=180)
            pending = [row for row in rows if not counts.get(row["company"])]
            with httpx.Client(headers={"Authorization": "Bearer " + token},
                              timeout=45, trust_env=False) as client:
                print(dict(asyncio.run(run(pending, base, folder / "firecrawl.jsonl",
                                           client=client, limit=args.limit))))
    except StopReview as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
