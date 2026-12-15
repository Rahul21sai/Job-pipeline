"""A one-day job index for all registered employers. Public catalog reads only."""
from collections import Counter, defaultdict
from contextlib import closing
import csv
from datetime import date, datetime, timedelta, timezone
import re
import sqlite3
from threading import Lock
import time

from . import config, market
from .discover.base import canonical_job_url
from .discover.page_feed import current_receipts
from .discover.verified_pages import _rows

_lock = Lock()
_cache = {}
DAY = 86400
LIMIT = 30
_INDIA = timezone(timedelta(hours=5, minutes=30))
_EARLY = re.compile(
    r"\b(?:intern(?:ship)?|fresher[s]?|new grad(?:uate)?|graduate trainee|trainee|"
    r"apprentice(?:ship)?|junior|jr|entry[- ]level|early career[s]?|"
    r"(?:developer|engineer|sde|swe)[ -]?(?:i|1))\b", re.I)
_POOL = re.compile(
    r"\b(?:talent (?:pools?|community|network)|(?:general|open|spontaneous|speculative|"
    r"unsolicited) applications?|future opportunities|register your interest|"
    r"submit your (?:cv|resume)|expressions? of interest)\b", re.I)


def _label(name):
    return re.sub(r"\s+", " ", (name or "").casefold().strip())


def _review(base):
    path = base / "companies.jsonl"
    if not path.is_file():
        return {}
    return {r["company"]: r for r in _rows(path) if isinstance(r.get("company"), str)
            and isinstance(r.get("targets"), list) and all(isinstance(k, str) for k in r["targets"])}


def _owners(item, registry, now):
    """Attach reviewed aliases only while this exact posting is current."""
    try:
        checked = datetime.fromisoformat(item["checked_at"])
        labels = item["employer_labels"]
        if (not isinstance(labels, list) or checked.tzinfo is None
                or not -300 <= now - checked.timestamp() < DAY):
            return set()
        return {n for n in labels if isinstance(n, str) and n in registry}
    except (KeyError, TypeError, ValueError, OverflowError):
        return set()


def _same_posting(job, receipt):
    # A reused URL can point to another role or another recruitment cycle.
    if not receipt or any(_label(job[k]) != _label(receipt[k]) for k in ("company", "title")):
        return False
    for key in ("location", "posted_at"):
        left, right = job[key], receipt.get(key)
        if left and right and (_label(left) != _label(right) if key == "location" else left[:10] != right[:10]):
            return False
    return True


def _index():
    db = config.DB_PATH
    base = config.ROOT / "private/company-review"
    registry = _review(base)
    by_board, names = defaultdict(set), defaultdict(set)
    for name, row in registry.items():
        for key in row["targets"]:
            by_board[key.casefold()].add(name)
        if not row.get("review_flags"):
            names[_label(name)].add(name)
    # Do not join on partial brand names or unreviewed aliases.
    verified = current_receipts(base)
    now = time.time()
    postings, counts, seen = [], Counter(), set()
    if db.is_file():
        with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)) as conn:
            conn.row_factory = sqlite3.Row
            tables = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
            if "market_catalog" not in tables:
                return registry, postings, counts
            query = """SELECT c.source,c.company,c.title,c.location,c.url,c.posted_at,c.last_seen,
                c.first_seen,c.fingerprint FROM market_catalog c
                WHERE c.delisted_at IS NULL AND c.fingerprint NOT LIKE 'historical:%'
                AND datetime(c.last_seen) > datetime('now','-24 hours')
                AND datetime(c.last_seen) <= datetime('now','+5 minutes')
                AND (c.source_expires_at IS NULL OR c.source_expires_at>CAST(strftime('%s','now') AS INTEGER))"""
            if "jobs" in tables:
                query += """ AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.fingerprint=c.fingerprint AND
                      (j.delisted_at IS NOT NULL OR j.status IN ('archived','closed','expired','withdrawn')))"""
            query += " ORDER BY c.first_seen DESC, c.id DESC"
            for row in conn.execute(query):
                source = row["source"]
                provider = source.partition(":")[0]
                if (provider not in market._OFFICIAL | market._DISCOVERY or not row["company"]
                        or not row["title"] or _POOL.search(row["title"])):
                    continue
                url = canonical_job_url(row["url"])
                if not url.startswith("https://") or url in seen or not market.public_link(url):
                    continue
                receipt = verified[url][0] if url in verified else None
                same = _same_posting(row, receipt)
                if source == "page:verified" and not same:
                    continue
                seen.add(url)
                matches = by_board.get(source.casefold()) or names.get(_label(row["company"])) or set()
                if same:
                    matches = matches | _owners(receipt, registry, now)
                counts.update(matches)
                postings.append((dict(row), matches))
    return registry, postings, counts


def invalidate():
    """Force the next reader to see postings committed after a page snapshot."""
    with _lock:
        _cache.clear()


def snapshot():
    if config.hosted() or config.DB_PATH != config.ROOT / "data/jobfinder.db":
        return {}, [], Counter()
    with _lock:
        path = config.ROOT / "private/company-review/verified-jobs.jsonl"
        revision = path.stat().st_mtime_ns if path.is_file() else None
        if (_cache.get("root") != config.ROOT or _cache.get("revision") != revision
                or _cache.get("expires", 0) < time.monotonic()):
            _cache.update(root=config.ROOT, revision=revision, result=_index(), expires=time.monotonic()+90)
        return _cache["result"]


def _recent_date(value, today, days):
    if not days:
        return True
    try:
        return 0 <= (today - date.fromisoformat(value[:10])).days < days
    except (TypeError, ValueError):
        return False


def search(q="", scope="all", employer="", offset=0, india=False, posted_days=0, early=False):
    registry, postings, counts = snapshot()
    today = datetime.now(_INDIA).date()
    terms = _label(q).replace("bangalore","bengaluru").split()
    if scope not in ("all","companies","details","feeds","boards"):
        raise ValueError("Unknown scope")
    chosen = []
    groups = Counter()
    for job, names in postings:
        source = job["source"]
        if employer and employer not in names:
            continue
        if early and not _EARLY.search(job["title"]):
            continue
        if posted_days and not _recent_date(job.get("posted_at"), today, posted_days):
            continue
        if india and market.market_area(job['location']) not in ('india','remote_india'):
            continue
        if terms:
            text = _label(" ".join([job["company"],job["title"],job["location"] or "",source,*sorted(names)])).replace("bangalore","bengaluru")
            if any(term not in text for term in terms):
                continue
        method = ("details" if source == "page:verified" else
                  "boards" if source.partition(":")[0] in market._OFFICIAL else "feeds")
        groups["all"] += 1
        groups[method] += 1
        if names:
            groups["companies"] += 1
        if scope in ("all",method) or (scope=="companies" and names):
            chosen.append(job)
    offset = min(max(0,offset), max(len(chosen)-1,0)) // LIMIT * LIMIT
    results = []
    for job in chosen[offset:offset+LIMIT]:
        row = {k:v for k,v in job.items() if k!="fingerprint"}
        row["source"] = {"page:verified":"Verified job page", "earlyapply":"EarlyApply",
                         "clanx":"ClanX"}.get(job["source"],job["source"])
        results.append(row)
    return dict(items=results, count=len(chosen), groups=dict(groups), offset=offset, limit=LIMIT,
                employers=len(registry), with_jobs=len(counts))


def export_status():
    """Save a private per-employer summary for review or Notion tracking."""
    registry, postings, counts = snapshot()
    if not registry:
        return
    from .page_index import _cell
    path = config.ROOT / "private" / "employer-openings.csv"
    pages = {}
    verification = path.with_name("page-verification.csv")
    if verification.is_file():
        with verification.open(encoding="utf-8-sig",newline="") as f:
            pages = {r["company"]:r for r in csv.DictReader(f)}
    examples = {}
    for job, matches in postings:
        for name in matches:
            examples.setdefault(name, job)
    with path.with_suffix(".new").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Company","Jobs seen in 24h","Example role","Posting","Last seen UTC",
                         "Boards","Page verification","Source URL","Review note"])
        for name, info in registry.items():
            job = examples.get(name,{})
            page = pages.get(name,{})
            writer.writerow([_cell(v) for v in (name, counts[name], job.get("title",""), job.get("url",""),
                job.get("last_seen","")," | ".join(info["targets"]), page.get("state",""), info["url"],
                page.get("detail") or info["note"])])
    path.with_suffix(".new").replace(path)
