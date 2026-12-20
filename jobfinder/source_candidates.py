"""Local review queue for employer-published hiring pages and ATS links.

Refresh only after the watcher publishes live.jsonl. A claim is evidence for
independent verification, never approval to fetch a URL or add a board.
"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from contextlib import closing, contextmanager
from datetime import datetime
import gzip
from hashlib import sha256
from itertools import islice
import json
import re
import sqlite3
import time
from urllib.parse import urlsplit
import zlib

from tools import review_company_sources as review
from . import config, source_watch as watch
from .discover import board_registry, crawl_pages, extra_registry, listing_leads, oracle_hcm, workday
from .discover.rendered_candidates import _PROVIDERS, _clean, _hints, _supported

_DAY = 86400
_LEASE = 900
_LIMIT = 4000
_HTML_BATCH = 96
_LIKELY = re.compile(r"career|jobs?|opening|positions|opportunities|vacancies|join-us|work-with-us|"
                     r"hiring|greenhouse\.io|lever\.co|ashbyhq\.com|workable\.com|oraclecloud\.com|"
                     r"recruitee\.com|smartrecruiters\.com|keka\.com|zohorecruit\.|bamboohr\.com|"
                     r"darwinbox\.in|breezy\.hr", re.I)
_TERMINAL = {"connected", "review", "held"}
_RESTRICTED = re.compile(r"robots|restricted|manual access|access limited|public addresses|"
                         r"rate limit|401|403|429|held|blocked|shared|ambiguous|identity", re.I)
_CAREERS = re.compile(r"/(?:careers?|jobs|job-(?:search|listings|openings)|openings|"
                      r"(?:open|current|all|available)-(?:roles|jobs|positions|openings|opportunities)|"
                      r"positions|opportunities|vacancies|join-us|work-with-us|hiring)"
                      r"(?:\.(?:html?|aspx))?/?$", re.I)
_SKIP = re.compile(r"/(?:blog|news|press|events?|stories|about-us/team|teams|categories|community|"
                   r"articles?|contact|privacy|legal|login|register|apply|alerts?|subscribe|"
                   r"share|redirect|go|track|tracking|referral|assets?|wp-json|\d+)(?:/|$)", re.I)


def _stamp(value):
    try:
        date = datetime.fromisoformat(value)
        return date.timestamp() if date.tzinfo else 0
    except (TypeError, ValueError, OverflowError, OSError):
        return 0


def _fresh(value, now):
    return -300 <= now - _stamp(value) < _DAY


def _lines(path):
    if not path.is_file():
        return
    with path.open(encoding="utf8", errors="replace") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(row, dict):
                yield row


def _url(base, raw):
    if not isinstance(raw, str) or "#" in raw:
        return ""
    url = _clean(base, raw)
    if not url or review._org_host(urlsplit(url).hostname) in {"quikr.com", "unstop.com",
                                                               "himalayas.app", "internshala.com"}:
        return ""
    # The Greenhouse board embed carries the tenant name in its sole query.
    if "?" in url and not re.fullmatch(
            r"https://boards(?:\.eu)?\.greenhouse\.io/embed/[\w./-]+\?for=[\w.-]+", url):
        return ""
    return url


def _board(url):
    if not url:
        return ""
    india = re.fullmatch(r"https://([a-z0-9-]+)\.zohorecruit\.in/jobs/[Cc]areers(?:/[\w/-]+)?/?", url)
    if india:
        return "zoho-in:" + india[1] if india[1] not in review._RESERVED else ""
    key = review.board(url)
    if key.lower() == "smartrecruiters:oneclick-ui" or not _supported(key, url):
        return ""
    return key


def _key(board_id):
    family, _, rest = board_id.lower().partition(":")
    tenant = rest.split(":")[0]
    if family == "oracle":
        tenant = tenant.split(".")[0]
    return family + ":" + tenant


def _registered(base):
    boards, pages = set(), set()
    for provider, slugs in board_registry.load().items():
        for slug in (*slugs, *getattr(config, provider.upper() + "_BOARDS", ())):
            boards.add(_key(provider + ":" + slug))
    boards.update("workday:" + tenant.lower() for tenant, *_ in workday.SEEDS)
    boards.update("oracle:" + host.split(".")[0] for host, *_ in oracle_hcm.SEEDS)
    for entry in extra_registry.load():
        boards.add(_key(entry.key))
        if entry.url:
            pages.add(entry.url.rstrip("/"))
    decisions = watch._read(base / "decisions.json")
    if isinstance(decisions, dict):
        boards.update(_key(k) for k in decisions)
    return boards, pages


def _eligible(base, owners, now):
    denied = set()
    labels = defaultdict(set)
    for row in _lines(base / "companies.jsonl"):
        if isinstance(row.get("company"), str) and (
                row.get("review_flags") or _RESTRICTED.search(str(row.get("state")))):
            denied.add(row.get("company"))
    for seed, entries in owners.items():
        clean = _url(seed, seed)
        if not clean:
            continue
        for name, category, flags in entries:
            labels[clean.rstrip("/")].add(name if category != "portal" and not flags else None)
            if flags:
                denied.add(name)

    latest = {}
    for receipt in watch.records(base / "live.jsonl"):
        seed = receipt["seed"]
        if (isinstance(seed, str) and seed in owners and isinstance(receipt.get("trail"), list)
                and _stamp(receipt.get("checked_at")) >= _stamp(latest.get(seed, {}).get("checked_at"))):
            latest[seed] = receipt

    blocked, captures = set(), {}
    for seed, receipt in latest.items():
        stamp = receipt.get("checked_at")
        current = _fresh(stamp, now)
        retry = receipt.get("retry_at", 0)
        cooling = isinstance(retry, (int, float)) and retry > now
        if not current and not cooling:
            continue
        origin = _url(seed, seed)
        names = labels.get(origin.rstrip("/"), set())
        company = next(iter(names)) if len(names) == 1 else None
        for step in receipt["trail"]:
            if not isinstance(step, dict):
                continue
            url = _url(origin, step.get("url"))
            if not url:
                continue
            if cooling or _RESTRICTED.search(str(step.get("state"))):
                blocked.add(urlsplit(url).hostname)
                continue
            if (not current or not company or company in denied or not origin
                    or not review.related(origin, url) or step.get("state") != "Read"):
                continue
            filename = sha256(url.encode()).hexdigest() + ".html.gz"
            if step.get("file") != filename:
                continue
            labels[url.rstrip("/")].add(company)
            links = step.get("links")
            boards = step.get("boards")
            captures[(company, seed, url)] = (filename, stamp, links[:20] if isinstance(links, list) else [],
                                               tuple(boards)[:100] if isinstance(boards, dict) else ())
    return {key: value for key, value in captures.items()
            if labels[key[2].rstrip("/")] == {key[0]} and
            all(urlsplit(url).hostname not in blocked for url in key[1:])}, blocked


def _captured(path):
    try:
        with gzip.open(path, "rb") as stream:
            raw = stream.read(crawl_pages._MAX_HTML + 1)
        return raw.decode("utf8") if len(raw) <= crawl_pages._MAX_HTML else ""
    except (OSError, EOFError, UnicodeError, zlib.error):
        return ""


def _proofs(base, captures, known, now):
    """Join worker links to approved captures. Never use a worker-supplied seed."""
    # Reuse the watcher's extracted links for every page, plus Crawl4AI's published
    # links. Rotate the additional HTML pass across large inventories each hour.
    folder = base / "live-pages"
    if not folder.is_dir() or folder.is_symlink():
        return
    def rotate(keys, limit):
        start = (int(now // 3600) * limit) % max(1, len(keys))
        return (keys[start:] + keys[:start])[:limit]

    # A board hint only prioritizes the original capture. Always require a literal
    # link or embed for proof, even if a watcher already identified the tenant.
    keys = sorted(captures)
    hinted = [key for key in keys if any(board.partition(":")[0] in _PROVIDERS
                                        and _key(board) not in known for board in captures[key][3])]
    batch = set(rotate(hinted, _HTML_BATCH // 3))
    batch.update(rotate([key for key in keys if key not in batch], _HTML_BATCH - len(batch)))
    present = set()
    for key, (filename, stamp, links, _) in captures.items():
        path = folder / filename
        try:
            if path.is_symlink() or not path.is_file() or not -300 <= now - path.stat().st_mtime < _DAY:
                continue
        except OSError:
            continue
        present.add(key)
        if links:
            yield key, stamp, "live", filename, links
        if key not in batch:
            continue
        body = _captured(path)
        if not body:
            continue
        attrs = (m[1] for m in islice(review._ATTR.finditer(body), 3000))
        yield key, stamp, "live", filename, (*attrs, *islice(_hints(body), 300))

    authorized = {}
    for row in _lines(base / "crawl-results.jsonl"):
        key = (row.get("company"), row.get("seed"), row.get("url"))
        stamp = row.get("checked_at")
        if (all(isinstance(v, str) for v in key) and key in present and row.get("state") == "Read"
                and row.get("file") == captures[key][0] and _fresh(stamp, now)):
            authorized[(key[0], key[2], stamp)] = key
    for method in ("crawl-css", "crawl-browser"):
        for row in _lines(base / (method + ".jsonl")):
            lookup = (row.get("company"), row.get("url"), row.get("checked_at"))
            if not all(isinstance(v, str) for v in lookup):
                continue
            key = authorized.get(lookup)
            items = row.get("items")
            if key and row.get("state") == "extracted" and isinstance(items, list):
                yield key, lookup[2], method, captures[key][0], (
                    item.get("href") for item in items[:3000] if isinstance(item, dict))


def _page(url):
    parts = urlsplit(url)
    path = parts.path
    if path == "/" and parts.hostname.startswith(("jobs.", "careers.")):
        return True
    return (_CAREERS.search(path) and "//" not in path and not _SKIP.search(path) and
            re.fullmatch(r"/[\w/-]*(?:\.(?:html?|aspx))?", path, re.ASCII))


def _identity(company, kind, url, board):
    key = _key(board) if board else url.rstrip("/")
    return sha256("\0".join([company, kind, key]).encode()).hexdigest()[:32]


def _discover(base, now):
    owners = watch.inventory()
    known, pages = _registered(base)
    pages.update(_url(seed, seed).rstrip("/") for seed in owners)
    captures, blocked = _eligible(base, owners, now)
    found, claimants = {}, defaultdict(set)
    for (company, seed, source), stamp, method, filename, links in _proofs(base, captures, known, now):
        linked, jobs = {}, set()
        host = urlsplit(source).hostname
        inspect_roles = source.rstrip("/") not in pages and _page(source)
        seen = set()
        for raw in links:
            if (not isinstance(raw, str) or len(raw) > 2048 or raw in seen
                    or (not inspect_roles and not _LIKELY.search(raw))):
                continue
            seen.add(raw)
            if (not inspect_roles and raw.startswith("/") and not raw.startswith("//")
                    and not _CAREERS.search(raw)):
                continue
            url = _url(source, raw)
            if not url or urlsplit(url).hostname in blocked:
                continue
            board = _board(url)
            if board:
                if _key(board) not in known:
                    linked.setdefault(_key(board), (url, board))
            elif (inspect_roles or _page(url)) and review.related(source, url):
                if url.rstrip("/") in pages:
                    continue
                if listing_leads._href(source, host, url):
                    if inspect_roles:
                        jobs.add(url)
                elif _page(url):
                    linked.setdefault(url.rstrip("/"), (url, ""))
        if jobs:
            linked[source.rstrip("/")] = (source, "")
        for target, (url, board) in linked.items():
            claimants[target].add(company)
            kind = "board" if board else "page"
            ident = _identity(company, kind, url, board)
            count = len(jobs) if url == source else 0
            prior = found.get(ident)
            if prior and (prior["individual_links"], prior["checked_at"]) >= (count, stamp):
                continue
            found[ident] = dict(id=ident, kind=kind, company=company, seed=seed,
                                source_url=source, url=url, board_id=board,
                                checked_at=stamp, individual_links=count,
                                proof={"method": method, "file": filename})
    return {ident: row for ident, row in found.items()
            if len(claimants[_key(row["board_id"]) if row["board_id"] else row["url"].rstrip("/")]) == 1}


@contextmanager
def _queue():
    base = watch.root()
    base.mkdir(parents=True, exist_ok=True)
    path = base / "source-candidates.json"
    with closing(sqlite3.connect(base / "source-candidates.lock", timeout=5)) as lock, lock:
        lock.execute("BEGIN IMMEDIATE")
        items = json.loads(path.read_text(encoding="utf8")) if path.exists() else {}
        if not isinstance(items, dict):
            raise ValueError("Invalid source queue.")
        yield items
        watch._write(path, items)


def _rank(row):
    return (row.get("last_attempt", 0), not row["individual_links"], row["kind"] != "board",
            -row["individual_links"], row["id"])


def refresh(*, now=None):
    """Reconcile current evidence. New captures never reset a verifier's decision."""
    if config.hosted():
        return {}
    now = time.time() if now is None else now
    observed = _discover(watch.root(), now)
    with _queue() as items:
        for key, row in list(items.items()):
            row["current"] = False
            if key not in observed and now - _stamp(row["checked_at"]) > 30 * _DAY:
                del items[key]
        for key, row in observed.items():
            previous = items.setdefault(key, dict(state="queued", attempts=0, last_attempt=0,
                                                  next_check=0, reason=""))
            previous.update(row, current=True)
        if len(items) > _LIMIT:
            keep = sorted(items.values(), key=lambda row: (not row["current"], _rank(row)))[:_LIMIT]
            items.clear()
            items.update((row["id"], row) for row in keep)
        return dict(current=sum(row["current"] for row in items.values()), total=len(items),
                    states=dict(Counter(r["state"] for r in items.values() if r["current"])))


def due(limit=20, *, now=None, priority=None):
    """Claim up to 100 candidates, oldest attempt first, rotating across employers."""
    if config.hosted() or limit <= 0:
        return []
    now = time.time() if now is None else now
    with _queue() as items:
        by_company = defaultdict(deque)
        latest_attempt = defaultdict(float)
        for row in sorted(items.values(), key=_rank):
            latest_attempt[row["company"]] = max(latest_attempt[row["company"]], row["last_attempt"])
            if row["state"] == "checking" and row["next_check"] <= now and row["attempts"] >= 4:
                row.update(state="review", reason="Repeated incomplete verification attempts.")
            if (row["current"] and row["state"] not in _TERMINAL and row["next_check"] <= now
                    and _fresh(row["checked_at"], now)):
                by_company[row["company"]].append(row)
        ready = []
        def order(name):
            # A fresh business priority breaks ties only. Previously skipped
            # employers always take precedence over the last batch.
            return latest_attempt[name], priority(by_company[name][0]) if priority else 0
        groups = deque(by_company[key] for key in sorted(by_company, key=order))
        while groups and len(ready) < min(limit, 100):
            group = groups.popleft()
            row = group.popleft()
            row.update(state="checking", next_check=now + _LEASE, last_attempt=now,
                       attempts=row["attempts"] + 1)
            ready.append(dict(row))
            if group:
                groups.append(group)
        return ready


def record(candidate_id, state, *, reason="", now=None):
    """Store only a short verifier status. Never persist a response body or credentials."""
    if config.hosted():
        return False
    if state not in _TERMINAL | {"empty", "retry"}:
        raise ValueError("Unknown source verification state.")
    now = time.time() if now is None else now
    with _queue() as items:
        row = items.get(candidate_id)
        if not row or row["state"] != "checking":
            return False
        if state == "retry" and row["attempts"] >= 4:
            state = "review"
        delay = _DAY if state == "empty" else min(_DAY, 1800 * 2 ** min(row["attempts"] - 1, 5))
        if state == "empty":
            row["attempts"] = 0
        reason = " ".join(str(reason).split())[:240]
        if re.search(r"https?://|token|password|authorization|secret|cookie|api.?key|@", reason, re.I):
            reason = "Review required."
        row.update(state=state, reason=reason, next_check=0 if state in _TERMINAL else now + delay)
        return True
