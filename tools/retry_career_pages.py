"""Opt-in single retry of transient public employer page failures.

Use python -m tools.retry_career_pages. This refreshes only page receipts,
the local search snapshot and the crawler inventory. No detail or ATS scan.
"""
from __future__ import annotations

import asyncio
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import urlsplit

from jobfinder import config, page_index, source_watch
from tools import crawler_inventory, review_company_sources as review


_DENIED = re.compile(r"robots|401|403|429|rate limited|restricted|manual access|forbidden|denied", re.I)
_TRANSIENT = {
    "Employer DNS lookup timed out.", "Employer DNS lookup failed.",
    "Employer must resolve exclusively to public addresses.",
    "ConnectError", "ReadTimeout", "ConnectTimeout", "TimeoutError", "WriteTimeout", "PoolTimeout",
}


def _blocked(records):
    hosts = set()
    for record in records.values():
        for step in record["trail"]:
            if _DENIED.search(step["state"]) or record.get("retry_at", 0) > time.time():
                hosts.add(urlsplit(step["url"]).hostname)
    return hosts


def retryable(seed, row, inventory, blocked):
    if not any(kind not in ("portal", "startup") for _, kind, _ in inventory.get(seed, [])):
        return False
    if not crawler_inventory._public(seed) or review.board(seed):
        return False
    if crawler_inventory._NON_LISTING.search(urlsplit(seed).path):
        return False
    # Never replace a working capture because a later follow-up failed.
    if not row["trail"] or row["trail"][-1]["state"] not in _TRANSIENT:
        return False
    return all(not step.get("file") and step["state"] in _TRANSIENT | {"Redirect"}
               and crawler_inventory._public(step["url"]) and urlsplit(step["url"]).hostname not in blocked
               for step in row["trail"])


async def retry(records, inventory):
    blocked = _blocked(records)
    client = review.Review(on_read=source_watch._save_html, concurrency=6)
    # Also prevent a newly observed redirect from reaching an origin held by
    # a different seed. Review still validates public DNS and robots per host.
    for host in blocked:
        client.cooldown[host] = float("inf")
    queue = [s for s, row in records.items() if retryable(s, row, inventory, blocked)]
    fresh = {}
    print("Transient employer seeds", len(queue), flush=True)

    async def worker():
        while queue:
            seed = queue.pop()
            if not retryable(seed, records[seed], inventory, blocked):
                continue
            trail = await client.inspect(seed)
            result = dict(seed=seed, trail=trail, checked_at=source_watch._stamp(),
                          retry_at=max((client.retry_at.get(urlsplit(p["url"]).hostname, 0)
                                        for p in trail), default=0))
            for host in _blocked({seed: result}):
                blocked.add(host)
                client.cooldown[host] = float("inf")
            fresh[seed] = result
            if len(fresh) % 50 == 0:
                print("Completed", len(fresh), "remaining", len(queue), flush=True)

    await asyncio.gather(*(worker() for _ in range(6)))
    return fresh


def _replace(path, original, rows):
    file = tempfile.NamedTemporaryFile("w", encoding="utf8", dir=path.parent, delete=False)
    temp = Path(file.name)
    try:
        with file:
            for row in rows:
                print(json.dumps(row, ensure_ascii=False), file=file)
        if sha256(path.read_bytes()).digest() != original:
            raise RuntimeError("Watcher receipts changed during recovery. Preserved the newer file.")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def main():
    if config.hosted() or not config.is_owner_database(config.DB_PATH):
        raise SystemExit("Use only the local owner workspace.")
    with source_watch.reservation() as acquired:
        if not acquired:
            print("Watcher already running. Skipping retry.")
            return
        folder = source_watch.root()
        path = folder / "live.jsonl"
        original = sha256(path.read_bytes()).digest()
        inventory = source_watch.inventory()
        rows = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line.strip()]
        records = {r["seed"]: r for r in rows}
        if len(rows) != len(records) or set(records) != set(inventory):
            raise RuntimeError("Live receipts and the active watch inventory differ. Run a full watch instead.")
        fresh = asyncio.run(retry(records, inventory))
        if not fresh:
            print("No eligible retries.")
            return
        if set(source_watch.inventory()) != set(inventory):
            raise RuntimeError("Watch inventory changed. Preserved original receipts.")
        _replace(path, original, (fresh.get(seed, row) for seed, row in records.items()))
        print("Recovered results", dict(Counter(page_index.result(r["trail"]) for r in fresh.values())), flush=True)
        report = source_watch._publish()
        print("Published", report, flush=True)
        _, queue = crawler_inventory.write_report()
        print("Remaining queue pages", len(queue), flush=True)


if __name__ == "__main__":
    main()
