"""Check public hiring pages and ingest individual openings after verification."""
from __future__ import annotations

import asyncio
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
import logging
import sqlite3
from threading import Lock, Thread
import time
from urllib.parse import urlsplit

from . import config
from tools import review_company_sources as review

_lock = Lock()
_thread = None
_log = logging.getLogger(__name__)


def root():
    return config.ROOT / "private" / "company-review"


def _stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _replace(temp, path):
    """A Windows reader can briefly prevent replacing a receipt it has open."""
    for delay in (0.03, 0.08, 0.2, 0.4, 0.8):
        try:
            return temp.replace(path)
        except PermissionError:
            time.sleep(delay)
    return temp.replace(path)


def _write(path, data):
    temp = path.with_suffix(path.suffix + ".new")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
    _replace(temp, path)


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf8"))
    except (ValueError, OSError):
        return {}


def records(path):
    if path.is_file():
        with path.open(encoding="utf8") as stream:
            for line in stream:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict) and record.get("seed") and record.get("trail"):
                    yield record


def inventory():
    seeds = defaultdict(list)
    for r in review.sources():
        for link in review.supplied(r):
            seeds[link].append((r["company"], r["source_categories"], r["review_flags"]))
    for name, url, kind in additional_sites():
        seeds[url].append((name, kind, ""))
    from .resource_library import register_sources
    for r in register_sources():
        if r["category"] in {"Job search", "Portfolio", "Startup search", "Agency", "Employer lead"} and r["url"]:
            seeds[r["url"]].append((r["resource"], "portal", ""))
    return dict(seeds)


def additional_sites():
    # The versioned manifest contains only reviewed public career destinations.
    # Local discovery can add candidates without duplicating the shipped links.
    manifest = _read(config.ROOT / "data/targets/public_career_sites.json")
    groups = [(kind, manifest.get(kind, {})) for kind in ("careers_link", "startup")
              if isinstance(manifest, dict)]
    for filename in ("alternate-sites.json", "additional-sites.json", "startup-sites.json",
                     "recovered-sites.json", "crawl-sites.json"):
        groups.append(("startup" if filename == "startup-sites.json" else "careers_link",
                       _read(root() / filename)))
    seen = set()
    for kind, mapping in groups:
        if not isinstance(mapping, dict):
            continue
        for name, urls in mapping.items():
            if not isinstance(urls, list):
                continue
            for url in urls:
                if isinstance(url, str) and (name, url) not in seen and review._safe_url(url, url):
                    seen.add((name, url))
                    yield name, url, kind


def _save_html(row, html):
    # Keep a single bounded local capture per public URL, never cookies or headers.
    filename = sha256(row["url"].encode()).hexdigest() + ".html.gz"
    target = root() / "live-pages" / filename
    temp = target.with_suffix(".tmp")
    temp.write_bytes(gzip.compress(html.encode(), compresslevel=1))
    _replace(temp, target)
    row["file"] = filename


def _cooldown(row):
    # Do not repeatedly request a page which was blocked or throttled.
    if not row:
        return False
    states = [p["state"] for p in row["trail"]]
    restricted = any(any(s in state for s in ("403", "401", "Robots", "Rate limited",
                                                "Restricted or malformed"))
                     for state in states)
    checked = datetime.fromisoformat(row["checked_at"]).timestamp()
    if not restricted and any("public addresses" in state for state in states):
        # Older receipts combine lookup failures and non-public results. The
        # next check must validate DNS again before making any HTTP request.
        return time.time() < checked + 3600
    return restricted and time.time() < max(checked + 86400, row.get("retry_at", 0))


def _manual(url):
    # These destinations require accounts, saved-page import, or manual research.
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return True
    extra = ("glassdoor.co.in", "indeed.co.in", "jobsinblr.in", "linkedin.com", "naukri.com",
             "indeed.com", "instahyre.com", "glassdoor.com", "uber.com", "cutshort.io",
             "startupsmap.co.in", "ycombinator.com", "wellfound.com", "jobs24x.com",
             "rozgarjobs.in", "theantijobboard.com", "inroad.work", "instagram.com", "x.com",
             "t.co", "hiringrightnow.com", "gogetjob.fit")
    return not host or any(host == x or host.endswith("." + x) for x in extra)


async def scan(stop=None, *, missing_only=False):
    base = root()
    (base / "live-pages").mkdir(exist_ok=True, parents=True)
    inventory_map = inventory()
    out, pending = base / "live.jsonl", base / "pending.jsonl"
    previous = {r["seed"]: r for r in records(out)}
    done = {r["seed"]: r for r in records(pending) if r["seed"] in inventory_map}
    if done and time.time() - pending.stat().st_mtime > 3600:
        done.clear()
    if missing_only:
        for file in ("alternate-observations.jsonl", "indexed-observations.jsonl"):
            for old in records(base / file):
                if old["seed"] in inventory_map and old["seed"] not in previous:
                    previous[old["seed"]] = old
        for seed, old in previous.items():
            if seed in inventory_map:
                done.setdefault(seed, old)
    # Reuse one robots policy and rate limiter per host across aliases and portals.
    fetcher = review.Review(on_read=_save_html, concurrency=9)
    status = dict(started_at=_stamp(), state="running", total=len(inventory_map),
                  checked=len(done), updated_at=_stamp())
    status_file = base / "watch-progress.json"
    if missing_only:
        status["started_at"] = _read(status_file).get("started_at") or status["started_at"]
    _write(status_file, status)

    async def check(seed):
        if stop and stop.is_set():
            return None
        old = previous.get(seed)
        if _manual(seed):
            trail = [dict(url=seed, state="Manual access", boards={}, links=[])]
        elif _cooldown(old):
            return {**old, "deferred": True}
        else:
            trail = await fetcher.inspect(seed)
        return dict(seed=seed, checked_at=_stamp(), trail=trail,
                    retry_at=max((fetcher.retry_at.get(urlsplit(p["url"]).hostname, 0)
                                  for p in trail if p["state"] == "Rate limited"), default=0))

    # A smaller queue avoids unbounded work on shutdown. A single writer supports resume.
    queue = [seed for seed in inventory_map if seed not in done]
    with pending.open("w", encoding="utf8") as output:
        for row in done.values():
            print(json.dumps(row), file=output)
        output.flush()

        async def worker():
            while queue and not (stop and stop.is_set()):
                row = await check(queue.pop())
                if row is None:
                    break
                print(json.dumps(row), file=output, flush=True)
                status.update(checked=status["checked"] + 1, updated_at=_stamp())
                if status["checked"] % 20 == 0:
                    try:
                        _write(status_file, status)
                    except PermissionError:
                        # The durable checkpoint was already flushed. Only the
                        # optional progress display can wait for the next tick.
                        _log.warning("Live page progress update deferred")
        await asyncio.gather(*(worker() for _ in range(18)))
    if status["checked"] != status["total"]:
        status.update(state="paused", updated_at=_stamp())
        _write(status_file, status)
        return False
    _replace(pending, out)
    status.update(state="indexing", updated_at=_stamp())
    _write(status_file, status)
    return True


@contextmanager
def reservation():
    root().mkdir(exist_ok=True, parents=True)
    with closing(sqlite3.connect(root() / "watch-lock.db", timeout=0)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            yield False
            return
        yield True


def status():
    if config.hosted() or config.DB_PATH != config.ROOT / "data" / "jobfinder.db":
        return {}
    base = root()
    last = _read(base / "watch-report.json")
    if not isinstance(last, dict):
        last = {}
    progress = _read(base / "watch-progress.json")
    if isinstance(progress, dict) and progress.get("state") in ("running", "indexing", "failed"):
        last["progress"] = progress
    last["verification"] = _read(base / "verification-report.json")
    last["crawler"] = _read(base / "crawl-status.json")
    return last


def _publish(stop=None):
    from .page_index import publish
    from .source_setup import ensure_baseline, ensure_registry

    ensure_registry(root())
    report = publish(stop=stop)
    if report:
        ensure_baseline(root())
        path = root() / "watch-progress.json"
        progress = _read(path)
        _write(path, {**progress, "state": "complete", "updated_at": _stamp()})
    return report


def verify_and_ingest(stop=None):
    """Recheck job details after publishing fresh pages. Keep the last successful snapshot on failure."""
    from .discover import verified_pages
    dest = root() / "verification-report.json"
    old = _read(dest)
    if stop and stop.is_set():
        return None
    _write(dest, {**old, "state": "checking", "started_at": _stamp()})
    try:
        result = verified_pages.refresh(stop=stop)
        if not result:
            _write(dest, {**old, "state": "deferred"})
            return None
        result.update(state="ready", checked_at=_stamp())
        _write(dest, result)
        if stop and stop.is_set():
            return result
        return _ingest(result)
    except Exception as exc:
        _log.warning("Job page verification stopped (%s)", type(exc).__name__)
        _write(dest, {**old, "state": "failed", "attempted_at": _stamp()})
        return None


def _ingest(result):
    """Caller holds the page reservation, so the verification file cannot change."""
    from . import coverage, employer_jobs
    dest = root() / "verification-report.json"
    try:
        scan_result = coverage.scan(targets=["page:verified"])
        receipt = next(r for r in scan_result["feeds"] if r["id"] == "page:verified")
    except coverage.Busy:
        result.update(state="queued", retry_after=time.time() + 60)
    except sqlite3.OperationalError as exc:
        # The bounded transaction retries were exhausted. The next tick can
        # import the existing local snapshot without fetching the pages again.
        if (getattr(exc, "sqlite_errorcode", 0) & 0xff) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            result.update(state="queued", retry_after=time.time() + 60)
        else:
            _log.warning("Verified job import failed (%s)", type(exc).__name__)
            result.update(state="failed", attempted_at=_stamp())
    except Exception as exc:
        _log.warning("Verified job import failed (%s)", type(exc).__name__)
        result.update(state="failed", attempted_at=_stamp())
    else:
        result.pop("retry_after", None)
        success = receipt["state"] in ("jobs", "empty")
        result.update(state="imported" if success else "failed", imported=receipt["jobs"],
                      new=scan_result["new"], finished_at=_stamp())
    _write(dest, result)
    if result["state"] == "imported":
        employer_jobs.invalidate()
        try:
            employer_jobs.export_status()
            if (root() / "crawl-enabled").is_file():
                from tools.crawler_inventory import write_report
                write_report()
        except (OSError, sqlite3.Error, ValueError, ImportError):
            _log.warning("Employer CSV export deferred")
    return result


def _import_due():
    receipt = _read(root() / "verification-report.json")
    if not isinstance(receipt, dict) or receipt.get("state") not in {"ready", "queued"}:
        return False
    when = receipt.get("retry_after", 0)
    return isinstance(when, (float, int)) and time.time() >= when


def _resume_import(stop):
    # Re-read inside the lock. A later verification may have replaced the waiting snapshot.
    with reservation() as acquired:
        if acquired and not stop.is_set() and _import_due():
            _ingest(_read(root() / "verification-report.json"))


def _run(stop):
    with reservation() as acquired:
        if not acquired:
            return
        try:
            if asyncio.run(scan(stop)) and _publish(stop):
                if not stop.is_set() and (root() / "crawl-enabled").is_file():
                    from .rendered_sources import refresh
                    refresh(stop)
                verify_and_ingest(stop)
        except Exception as exc:
            # Never surface response contents, URLs or query values in diagnostics.
            _log.warning("Public page check stopped (%s)", type(exc).__name__)
            _write(root() / "watch-progress.json", {"state": "failed", "updated_at": _stamp()})


def due(progress, interval, now):
    if not isinstance(progress, dict) or progress.get("state") == "paused":
        return True
    try:
        failed = progress.get("state") == "failed"
        when = datetime.fromisoformat(progress["updated_at" if failed else "started_at"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return True
    return now >= when + (900 if failed else interval * 60)


def schedule(stop, schedule_row):
    """Use the employer interval and publish separate verification receipts."""
    global _thread
    if (not schedule_row["enabled"] or stop.is_set() or config.hosted()
            or config.DB_PATH != config.ROOT / "data" / "jobfinder.db" or not (root() / "enabled").is_file()):
        return
    with _lock:
        if _thread and _thread.is_alive():
            return
        refresh = due(_read(root() / "watch-progress.json"), schedule_row["interval_minutes"], time.time())
        if not refresh and not _import_due():
            return
        _thread = Thread(target=_run if refresh else _resume_import, args=(stop,),
                         name="roletrail-page-watch", daemon=True)
        _thread.start()


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--enable", action="store_true", help="Prepare the public inventory and follow the local Employer boards schedule")
    mode.add_argument("--publish", action="store_true", help="Reindex existing captures offline")
    mode.add_argument("--missing", action="store_true", help="Check newly added URLs and publish the combined index")
    mode.add_argument("--verify", action="store_true", help="Verify individual jobs and save them to the local catalog")
    mode.add_argument("--crawl4ai", action="store_true",
                      help="Enable the local Crawl4AI worker and process the current public captures")
    args = parser.parse_args(argv)
    if config.hosted() or config.DB_PATH != config.ROOT / "data" / "jobfinder.db":
        raise SystemExit("Only the owner's local V1 workspace supports page checks.")
    with reservation() as acquired:
        if not acquired:
            raise SystemExit("A page check is already running.")
        if args.enable:
            from .source_setup import enable
            enable(root())
            print("Public page checks enabled. Enable Employer boards in Schedules to run them.")
        elif args.verify or args.crawl4ai:
            if args.crawl4ai:
                from . import rendered_sources
                if not rendered_sources.runtime().is_file():
                    raise SystemExit("Install requirements-crawler.txt in private/crawl-runtime first.")
                if not (root() / "enabled").is_file() or not (root() / "live.jsonl").is_file():
                    raise SystemExit("Enable the local page watch and finish a scan before using Crawl4AI.")
                (root() / "crawl-enabled").touch()
                summary = rendered_sources.refresh()
                if not summary:
                    raise SystemExit("The optional crawler did not finish. Check Source health.")
                print(json.dumps(summary), flush=True)
            result = verify_and_ingest()
            if not result:
                raise SystemExit("Verification did not complete. Enable the page watch and finish a page scan first.")
            print(json.dumps(result), flush=True)
            if result["state"] != "imported":
                raise SystemExit("Verification has not been imported. Check Source health for the current state.")
        elif args.publish or asyncio.run(scan(missing_only=args.missing)):
            print(json.dumps(_publish()), flush=True)


if __name__ == "__main__":
    main()
