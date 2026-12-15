"""Run the optional Crawl4AI extractor against the public watcher's own captures."""
from __future__ import annotations

import asyncio
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import time

from . import config, source_watch as watch
from .employer_jobs import pilot_pages as _pilot
from .discover import listing_leads
from .discover.crawl_pages import _host
from tools import review_company_sources as review

_log = logging.getLogger(__name__)
MAX_AGE = 86400


def _capture(base, url):
    return base / "live-pages" / (sha256(url.encode()).hexdigest() + ".html.gz")


def _allowed(seed, company, owners):
    rows = owners.get(seed, [])
    return (review._safe_url(seed, seed) and not watch._manual(seed)
            and {name for name, kind, _ in rows if kind != "portal"} == {company}
            and all(not flags for _, _, flags in rows))


def _rows(base, pilot, owners, records, *, first_only=False):
    """Resolve jobs only to a reviewed company, never infer a host from a company label."""
    rows, seen = [], set()
    def add(company, seed, source, cohort, state):
        key = (company, source)
        if key in seen:
            return
        seen.add(key)
        rows.append(dict(company=company, seed=seed, url=source, cohort=cohort, state=state))

    def include(company, seed, cohort):
        if not _allowed(seed, company, owners):
            if cohort == "pilot":
                add(company, seed, seed, cohort, "Review ownership or URL")
            return
        record = records.get(seed, {})
        trail = record.get("trail", [])
        found = False
        for entry in trail:
            url = entry.get("url", "")
            if (entry.get("state") == "Read" and review._safe_url(url, url)
                    and review.related(url, seed) and not watch._manual(url)):
                add(company, seed, url, cohort, "Read")
                found = True
        if not found and cohort == "pilot":
            state = trail[-1]["state"] if trail else "No receipt"
            add(company, seed, seed, cohort, state)

    for company, url in pilot.items():
        include(company, url, "pilot")
    for company, url, _ in watch.additional_sites():
        if company in pilot and url in records:
            include(company, url, "pilot")
    if not first_only:
        from tools import crawler_inventory
        _, queue = crawler_inventory.build()
        rows.extend(queue)
    return rows


async def _recheck(rows, base, records):
    """Retry a transient public lookup once with the same robots and IP checks."""
    checker = review.Review(on_read=watch._save_html, concurrency=4)
    async def check(row):
        if row["cohort"] != "pilot" or not re.search(
                r"DNS|public addresses|ConnectError|Timeout|No receipt", row["state"]):
            return
        seed = row["seed"]
        old = records.get(seed)
        if old and any(re.search("403|401|Robots|Rate limited", p["state"]) for p in old["trail"]):
            return
        trail = await checker.inspect(seed)
        if trail:
            records[seed] = dict(seed=seed, trail=trail, checked_at=watch._stamp())
    await asyncio.gather(*(check(r) for r in rows))


def _write_lines(path, rows):
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf8") as stream:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False), file=stream)
    watch._replace(temp, path)


def prepare(*, first_only=False, retry=False):
    base = watch.root()
    owners, pilot = watch.inventory(), _pilot(base)
    records = {r["seed"]: r for r in watch.records(base / "live.jsonl")}
    if retry:
        asyncio.run(_recheck(_rows(base, pilot, owners, records, first_only=True), base, records))
    rows = _rows(base, pilot, owners, records, first_only=first_only)
    for row in rows:
        path = _capture(base, row["url"])
        if row["state"] != "Read":
            continue
        if not path.is_file() or not -300 <= time.time() - path.stat().st_mtime < MAX_AGE:
            row.update(state="Missing or stale capture")
            continue
        row.update(checked_at=datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
                   file=path.name)
    _write_lines(base / "crawl-input.jsonl", rows)
    return rows


def runtime():
    folder = config.ROOT / "private/crawl-runtime"
    return folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _worker(mode, stop=None):
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "HOME", "USERPROFILE", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "SYSTEMROOT",
        "WINDIR", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "SYSTEMDRIVE", "LANG"
    }}
    env.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", LITELLM_LOCAL_MODEL_COST_MAP="True")
    script = Path(__file__).with_name("crawl_worker.py")
    deadline = time.monotonic() + (1350 if mode == "browser" else 600)
    with subprocess.Popen([str(runtime()), "-I", "-X", "utf8", str(script), mode], cwd=config.ROOT,
                          env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as worker:
        while worker.poll() is None:
            if (stop and stop.is_set()) or time.monotonic() > deadline:
                worker.terminate()
                return False
            time.sleep(0.5)
        return worker.returncode == 0


def _lines(path):
    if path.exists():
        with path.open(encoding="utf8") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(row, dict):
                    yield row


def _leads(row, output):
    source = row["url"]
    origin = _host(source)
    for item in output.get("items", []):
        title = listing_leads._title(item.get("title"))
        if not title:
            continue
        url = listing_leads._href(source, origin, item.get("href"))
        if not url:
            continue
        yield dict(company=row["company"], source_url=source, url=url, title=title,
                   location=listing_leads._location(item.get("location")), checked_at=row["checked_at"],
                   kind="link")


def merge(rows, base, *, browser=True, publish=True):
    """Never take a company name, ownership decision or date from browser output."""
    indexed = {(row["company"], row["url"], row.get("checked_at")): row for row in rows if row.get("file")}
    leads, stats = {}, {}
    for mode in (("css", "browser") if browser else ("css",)):
        for output in _lines(base / ("crawl-" + mode + ".jsonl")):
            key = (output.get("company"), output.get("url"), output.get("checked_at"))
            row = indexed.get(key)
            if row is None:
                continue
            stats.setdefault(key, {})[mode] = output.get("state", "Failed")
            if output.get("state") == "extracted":
                for lead in _leads(row, output):
                    leads.setdefault((lead["company"], lead["url"]), {**lead, "method": mode})
    if not publish:
        return list(leads.values())
    pending = {(company, url) for (company, url, stamp), row in indexed.items()
               if row.get("render") and stats.get((company, url, stamp), {}).get("browser") != "extracted"}
    # Never renew a candidate merely because its browser timed out. The
    # verifier rechecks current ownership, restrictions and the detail itself.
    if pending:
        now = time.time()
        for old in _lines(base / "rendered-leads.jsonl"):
            key = old.get("company"), old.get("source_url")
            try:
                if (old.get("method") == "browser" and key in pending and isinstance(old.get("url"), str)
                        and 0 <= now - datetime.fromisoformat(old["checked_at"]).timestamp() < MAX_AGE):
                    leads.setdefault((key[0], old["url"]), old)
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
    by_url = Counter((r["company"], r["source_url"]) for r in leads.values())
    results = []
    for row in rows:
        key = row["company"], row["url"], row.get("checked_at")
        results.append({**row, **stats.get(key, {}), "leads": by_url[key[:2]]})
    if indexed and not any(s.get("css") == "extracted" for s in stats.values()):
        raise RuntimeError("Crawl4AI batch unavailable")
    _write_lines(base / "crawl-results.jsonl", results)
    _write_lines(base / "rendered-leads.jsonl", leads.values())
    partial = pending or any(stats.get(key, {}).get("css") != "extracted" for key in indexed)
    report = dict(state="partial" if partial else "complete", checked_at=watch._stamp(),
                  companies=len({r["company"] for r in rows}), browser_incomplete=len(pending),
                  pilot=len({r["company"] for r in rows if r["cohort"] == "pilot"}),
                  pages=len(rows), css=sum(s.get("css") == "extracted" for s in stats.values()),
                  browser=sum(s.get("browser") == "extracted" for s in stats.values()),
                  browser_attempted=sum("browser" in s for s in stats.values()), leads=len(leads),
                  employers=len({r["company"] for r in leads.values()}))
    watch._write(base / "crawl-status.json", report)
    return report


def _select(rows, leads, previous=()):
    """Give each uncovered pilot a turn, preferring openings pages to homepages."""
    covered = Counter(lead["company"] for lead in leads)
    history = {(r["company"], r["url"]): r.get("last_render", "") for r in previous}
    options = {}
    for row in rows:
        if row["cohort"] != "pilot" or not row.get("file"):
            continue
        name, url = row["company"], row["url"]
        row["last_render"] = history.get((name, url), "")
        if covered[name] < 2:
            options.setdefault(name, []).append(row)

    def rank(row):
        url = row["url"].lower()
        return (row["last_render"], not re.search(r"jobs|openings|positions|vacancies", url),
                not re.search(r"careers?|hiring|join-us", url))

    for choices in options.values():
        min(choices, key=rank).update(render=True, last_render=watch._stamp())


def refresh(stop=None):
    base = watch.root()
    if not (base / "crawl-enabled").is_file():
        return
    if config.hosted() or config.DB_PATH != config.ROOT / "data/jobfinder.db":
        return
    status = base / "crawl-status.json"
    watch._write(status, dict(state="extracting", started_at=watch._stamp()))
    try:
        rows = prepare()
        if not _worker("css", stop):
            raise RuntimeError("Crawl4AI worker stopped")
        from tools import crawler_inventory
        crawler_inventory.write_report()
        candidates = merge(rows, base, browser=False, publish=False)
        _select(rows, candidates, _lines(base / "crawl-results.jsonl"))
        _write_lines(base / "crawl-input.jsonl", rows)
        use_browser = any(r.get("render") for r in rows)
        if use_browser:
            watch._write(status, dict(state="rendering", pages=len(rows), started_at=watch._stamp()))
            # Merge successful rows even when the worker has a partial exit.
            _worker("browser", stop)
        if stop and stop.is_set():
            return
        return merge(rows, base, browser=use_browser)
    except Exception as exc:
        watch._write(status, dict(state="failed", error=type(exc).__name__, checked_at=watch._stamp()))
        _log.warning("Optional careers crawl failed (%s)", type(exc).__name__)
