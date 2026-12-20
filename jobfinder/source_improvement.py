"""Bounded local review of employer-published alternatives after hourly scans."""
from __future__ import annotations

import asyncio
from collections import Counter
from contextlib import closing
import json
import sqlite3
from threading import Event
import time

from tools import review_company_sources as review
from . import config, coverage, coverage_outcomes, rendered_sources
from . import source_candidates as candidates, source_watch as watch
from .discover import ats_boards, base, extra_boards, extra_registry, listing_leads

_BATCH = 16
_INTERVAL = 3600


def _load(path, expected):
    # Never overwrite a broken registry or a concurrent partial edit.
    values = json.loads(path.read_text(encoding="utf8")) if path.is_file() else expected()
    if not isinstance(values, expected):
        raise ValueError("Unexpected registry shape")
    return values


def _record_page(company, url):
    path = watch.root() / "improved-sites.json"
    sites = _load(path, dict)
    pages = sites.setdefault(company, [])
    if url not in pages:
        pages.append(url)
        watch._write(path, sites)


def _board(row, known):
    key = candidates._board(row["url"])
    if not key or row["board_id"] != key or candidates._key(key) in known:
        return "held", "Unknown, excluded or already registered board"
    provider, slug = key.split(":", 1)
    entry = dict(company=row["company"], provider=provider, slug=slug,
                 evidence=[row["source_url"], row["url"]])
    board = extra_registry.reviewed_board(entry)
    if not board:
        return "review", "Confirm the employer name and board tenant"
    limited = False
    try:
        postings = board.fetch()
    except ats_boards.UnsupportedBoard:
        return "held", "Unsupported board"
    except extra_boards.DetailLimit as exc:
        if provider != "smartrecruiters" or not exc.postings:
            return "retry", "Detail budget reached without verified postings"
        postings, limited = exc.postings, True
    if not isinstance(postings, list):
        return "retry", "Unexpected board response"
    if not postings:
        return "empty", "No postings returned"
    # The adapter may fill in company from configuration. Require the returned
    # public link itself to prove tenant and posting ID, on every active row.
    active = 0
    for job in postings:
        if not coverage._usable(job):
            return "review", "Malformed posting"
        if job.source_expires_at is not None and job.source_expires_at <= time.time():
            continue
        if (job.source.casefold() != key.casefold() or job.company != board.company
                or not job.url.startswith("https://") or not job.board_posting_id
                or base.employer_url_id(job.url) != (key.casefold(), str(job.board_posting_id))):
            return "review", "Confirm public job links and posting IDs"
        active += 1
    if not active:
        return "empty", "No unexpired postings"
    path = watch.root() / "improved-boards.json"
    entries = _load(path, list)
    if entry not in entries:
        entries.append(entry)
        watch._write(path, entries)
    known.add(candidates._key(key))
    if limited:
        return "connected", f"Partial board check. {active} postings verified. More details due"
    return "connected", f"{active} board postings checked. Awaiting collection"


async def _check(row, owners, known, reviewer, bodies):
    source, url, seed = row["source_url"], row["url"], row["seed"]
    if (not rendered_sources._allowed(seed, row["company"], owners)
            or not candidates._fresh(row["checked_at"], time.time())
            or not review.related(seed, source) or watch._manual(source)
            or watch._manual(url) or not review._safe_url(source, url)):
        return "held", "Missing current, unambiguous employer evidence"
    if row["kind"] == "board":
        # Some synchronous adapters launch their own event loop. Keep each
        # verification sequential while leaving the review loop unblocked.
        return await asyncio.to_thread(_board, row, known)
    if (row["kind"] != "page" or not review.related(seed, url) or not candidates._page(url)
            or candidates._url(source, url) != url or url in owners):
        return "held", "Outside the original career site or already registered"
    # A product page and its parent employer may have different paths on the
    # same site. A unique seed does not establish ownership of the hiring page.
    if any(name != row["company"] and kind != "portal"
           for link, entries in owners.items() if review.related(link, url)
           for name, kind, _ in entries):
        return "review", "Multiple company records share this hiring domain"
    result = await reviewer._one(url)
    if result.get("state") != "Read":
        return "review", "Review destination before following a redirect"
    leads = listing_leads.extract(bodies.pop(url, ""), url)
    if not any(review.related(seed, lead["url"]) and not watch._manual(lead["url"])
               for lead in leads):
        return "empty", "No direct employer job links"
    _record_page(row["company"], url)
    return "connected", "Added for hourly detail verification"


def _priority():
    path = config.ROOT / "private/coverage-outcomes/latest.csv"
    gaps = {row["Company"]: row["Outcome"] for row in coverage_outcomes._csv(path)
            if row["Jobs seen in 24h"] == "0"}

    def score(row):
        name = row["company"]
        # Prioritize an exact board or direct job links over navigation alone.
        exact = row["board_id"].partition(":")[2].casefold() == name.casefold()
        return (not exact, not row["individual_links"], gaps.get(name) != "Regressed", name not in gaps)
    return score


async def _batch(stop):
    owners = watch.inventory()
    known, _ = candidates._registered(watch.root())
    bodies = {}
    def capture(entry, html):
        bodies[entry["url"]] = html
    reviewer = review.Review(on_read=capture, concurrency=1)
    results = Counter()
    for row in candidates.due(limit=_BATCH, priority=_priority()):
        if stop.is_set():
            break  # Interrupted claims become available again when the lease expires.
        try:
            state, reason = await _check(row, owners, known, reviewer, bodies)
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (404, 410):
                state, reason = "review", "Confirm the replacement for an unavailable public link"
            elif status in (401, 403, 429) or candidates._RESTRICTED.search(str(exc)):
                state, reason = "held", "Access restriction or rate limit"
            else:
                state, reason = "retry", "Temporary verification failure"
        candidates.record(row["id"], state, reason=reason)
        results[state] += 1
    return dict(results)


def _scheduled():
    uri = config.DB_PATH.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
        if not db.execute("SELECT 1 FROM collection_schedules WHERE source='boards' AND enabled=1").fetchone():
            return None
        return db.execute("SELECT coalesce(max(id),0) FROM workbench_runs WHERE finished IS NOT NULL"
                          " AND successful>0").fetchone()[0]


def _run(stop):
    folder = watch.root()
    path = folder / "improvement-status.json"
    state = _load(path, dict)
    sweep = _scheduled()
    if sweep is None:
        return {}
    if sweep and state.get("measured") != sweep:
        outcome = coverage_outcomes.record(sweep_id=f"scan:{sweep}", timeout=180)
        if outcome:
            state.update(measured=sweep, matched=outcome["matched"], unmatched=outcome["unmatched"])
            watch._write(path, state)
    if stop.is_set() or time.time() < state.get("next_review", 0):
        return state
    # live.jsonl is replaced atomically after a full pass. Evidence is further
    # restricted to the last 24h, even when a new sweep is still in progress.
    if not (folder / "live.jsonl").is_file():
        return state
    state.update(started_at=watch._stamp(), next_review=int(time.time()) + _INTERVAL,
                 state="reviewing")
    watch._write(path, state)
    try:
        summary = candidates.refresh()
        verified = asyncio.run(_batch(stop)) if not stop.is_set() else {}
        state.update(state="interrupted" if stop.is_set() else "complete",
                     candidates=summary.get("current", 0), results=verified)
    except Exception:
        state.update(state="deferred")
        raise
    finally:
        state.update(finished_at=watch._stamp())
        watch._write(path, state)
    return state


def tick(stop=None):
    """Share a separate local lock across collector processes without locking the jobs DB."""
    folder = watch.root()
    if (not coverage_outcomes._local() or not (folder / "enabled").is_file()
            or not (folder / "improve-enabled").is_file()):
        return {}
    with closing(sqlite3.connect(folder / "improvement.lock", timeout=0)) as lock, lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            return {}
        return _run(stop or Event())


if __name__ == "__main__":
    print(json.dumps(tick()))
