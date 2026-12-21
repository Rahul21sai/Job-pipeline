"""A one-day job index for all registered employers. Public catalog reads only."""
from collections import Counter, defaultdict
from concurrent.futures import Future
from contextlib import closing
import csv
from datetime import date, datetime, timedelta, timezone
import json
import os
import re
import sqlite3
import tempfile
from functools import lru_cache
from threading import Lock, Thread
import time

from . import config, employer_scopes, market
from .discover import board_registry, extra_registry, workday
from .discover.base import JobPosting, canonical_job_url
from .discover.page_feed import current_receipts

_lock = Lock()
_cache = {}
DAY = 86400
LIMIT = 30
PILOT_FILE = "career-page-review-2026-12-16.csv"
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
    # Minimal local checkouts can run the dashboard without the review CLI.
    from .discover.verified_pages import _rows

    return {r["company"]: r for r in _rows(path) if isinstance(r.get("company"), str)
            and isinstance(r.get("targets"), list) and all(isinstance(k, str) for k in r["targets"])}


def pilot_pages(base):
    path = base.parent / PILOT_FILE
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return {r["Company"]: r["Supplied URL"] for r in csv.DictReader(stream)
                if r.get("Review step", "").startswith("Compare") and r.get("Company") and r.get("Supplied URL")}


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


# These are geographic views of reviewed boards, not aliases for every
# opening at the parent company. Only accept explicit native location labels.
_INDIA_LOCATION = re.compile(
    r"(?:(?:hybrid in |in-office in |remote, )?india|india remote|"
    r"(?:hybrid in |in-office in )?(?:bangalore|bengaluru|gurugram|hyderabad|mumbai)(?:, india)?"
    r"(?: remote| - wfo| - work from office)?)", re.I)
_UK_LOCATION = re.compile(r"(?:london(?:, (?:uk|united kingdom))?|uk|united kingdom)", re.I)
_REGIONAL = {
    "static:simform": ("Simform", "Simform India", "https://www.simform.com",
                       re.compile(r"(?:[\w .()-]+, ){0,2}India", re.I)),
    "static:altimetrik": ("Altimetrik", "Altimetrik India", "https://www.altimetrik.com",
                          re.compile(r"(?:[\w .()-]+, ){0,2}India(?:, \d{6})?", re.I)),
    "workday:browserstack": ("BrowserStack", "BrowserStack India", "https://www.browserstack.com/careers", _INDIA_LOCATION),
    "greenhouse:hackerrank": ("HackerRank", "HackerRank India", "https://www.hackerrank.com/careers", _INDIA_LOCATION),
    "smartrecruiters:Nagarro1": ("Nagarro", "Nagarro India", "https://www.nagarro.com", _INDIA_LOCATION),
    "workday:postman": ("Postman", "Postman India", "https://www.postman.com/company/careers", _INDIA_LOCATION),
    "greenhouse:stripe": ("Stripe", "Stripe India", "https://stripe.com/jobs", _INDIA_LOCATION),
    "ashby:checkout.com": ("Checkout.com", "Checkout UK", "https://www.checkout.com/careers", _UK_LOCATION),
}


# These supplied labels are narrower than the employer. Only the reviewed
# parent tenant can contribute and the card keeps its actual employer name.
_SERVICE_TEAMS = {
    "workday:salesforce": ("Salesforce", "https://salesforce.wd12.myworkdayjobs.com/External_Career_Site/job/",
                           "title", re.compile(r"\b(?:Technical Consulting|Professional Services)\b", re.I),
                           "https://www.salesforce.com", ("Salesforce (Services & Consulting)",)),
    "oracle:iaaviz": ("Icertis", "https://iaaviz.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/",
                      "title", re.compile(r"\b(?:Functional Consultant|Professional Services)\b", re.I),
                      "https://www.icertis.com", ("Icertis (services & consulting)",)),
    "oracle:eeho": ("Oracle", "https://eeho.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_45001/job/",
                    "title", re.compile(r"\b(?:Consulting|Professional Services)\b", re.I),
                    "https://www.oracle.com", ("Oracle (services/consulting)", "Oracle Corporation (Services)")),
}
_TEAMS = {
    "lever:meesho": ("Meesho", "https://jobs.lever.co/meesho/", "department", re.compile(r"^Tech$"),
                     "https://careers.meesho.com", ("Meesho Tech",)),
    "lever:paytm": ("Paytm", "https://jobs.lever.co/paytm/", "department", re.compile(r"^Product$"),
                    "https://paytm.com", ("Paytm (Product side)",)),
    "greenhouse:okta": ("Okta", "https://www.okta.com/company/careers/job-listing/?gh_jid=", "title",
                        re.compile(r"\bAuth0\b", re.I), "https://auth0.com", ("Auth0",)),
    "workday:cisco": ("Cisco", "https://cisco.wd5.myworkdayjobs.com/Cisco_Careers/job/", "title",
                      re.compile(r"(?:^|[-–—]\s*)Splunk(?: Security)?(?:\s*\([^)]*\))?$", re.I),
                      "https://www.splunk.com/en_us/careers.html", ("Splunk",)),
    "workday:salesforce": ("Salesforce", "https://salesforce.wd12.myworkdayjobs.com/External_Career_Site/job/",
                           "title", re.compile(r"(?:^|[-–—]\s*)Tableau(?: Next)?$", re.I),
                           "https://www.tableau.com", ("Tableau", "Tableau Software")),
}


def _team_owners(row, registry, rules=_TEAMS):
    source = row["source"]
    if source not in rules:
        return set()
    parent, prefix, field, match, seed, labels = rules[source]
    if (row["company"] != parent or source not in registry.get(parent, {}).get("targets", ())
            or not (row["url"] or "").startswith(prefix) or not match.search((row[field] or "").strip())):
        return set()
    return {name for name in labels if registry.get(name, {}).get("url") == seed}


def _regional_owner(row, registry):
    rule = _REGIONAL.get(row["source"])
    if rule:
        parent, region, url, locations = rule
        if (row["company"] == parent and row["source"] in registry.get(parent, {}).get("targets", ())
                and registry.get(region, {}).get("url") == url
                and locations.fullmatch((row["location"] or "").strip())):
            return region
    return None


# Both of these portal descriptions name Ciklum and the corresponding role.
# The portal's employer field includes an erroneous "Description" prefix.
_CIKLUM = {
    "https://himalayas.app/companies/description-ciklum/jobs/senior-java-engineer-6087185151":
        "Senior Java Engineer",
    "https://himalayas.app/companies/description-ciklum/jobs/senior-net-engineer-6232718441":
        "Senior .NET Engineer",
}


def _reviewed_owner(row, url, registry, receipt):
    """Attach a reviewed register label, leaving the original listing and source intact."""
    source = row["source"]
    if source == "workday:zoom" and row["company"] == "Zoom":
        # The supplied workbook assigns both zoom.us and careers.zoom.us to Zoom.
        zoom = registry.get("Zoom", {})
        if (zoom.get("url") != "https://careers.zoom.us" or source not in zoom.get("targets", ())
                or zoom.get("review_flags") or not re.fullmatch(
                    r"https://zoom\.wd5\.myworkdayjobs\.com/zoom/job/[^./?#][^/?#]*/[^/?#]+_R\d+(?:-\d+)?", url)):
            return None
        name, supplied = "Zoom Video", "https://zoom.us"
    elif (source == "himalayas" and row["company"] == "Description Ciklum"
          and url in _CIKLUM and _CIKLUM[url] == row["title"]):
        name, supplied = "Ciklum", "https://www.ciklum.com"
    elif (source == "page:verified" and row["company"] == "iLink Digital"
          and registry.get("iLink Digital", {}).get("url") == "https://www.ilink-digital.com"
          and not registry["iLink Digital"].get("review_flags")
          and url == "https://www.ilink-digital.com/careers/jobs/technical-architect"
          and row["title"] == "Technical Architect" and receipt
          and receipt.get("source_url") == "https://www.ilink-digital.com/careers"
          and receipt.get("evidence") == "JobPosting" and receipt.get("employer_labels") == ["iLink Digital"]):
        # This employer's captured careers page uses the legacy domain for its Bellevue office.
        name, supplied = "Ilink Systems", "https://www.ilink-systems.com"
    else:
        return None
    entry = registry.get(name, {})
    if entry.get("url") == supplied and not entry.get("review_flags"):
        return name
    return None


# A sequential rebuild must fit in the LRU. Otherwise the first misses of a
# 36,000-card pass evict the URLs needed later in the same pass.
@lru_cache(maxsize=65536)
def _posting_key(raw):
    # Successive hourly sweeps usually contain the same URLs. Cache only the
    # deterministic URL work, never the posting's evidence or availability.
    url = canonical_job_url(raw)
    return url if url.startswith("https://") and market.public_link(url) else ""


def _himalayas_owner_key(row, url, tenants):
    """A general search and a tenant check can save the same GUID in either order."""
    guid = url.partition("?")[0].partition("#")[0]
    match = re.fullmatch(r"https://himalayas\.app/companies/([a-z0-9-]+)/jobs/[a-zA-Z0-9_-]+", guid)
    if not match:
        return ""
    key = "himalayas:" + match[1]
    if row["source"] not in ("himalayas", key) or tenants.get(key) != row["company"]:
        return ""
    posted = JobPosting(source="himalayas", company=row["company"], title=row["title"],
                        board_posting_id=guid)
    return key if posted.fingerprint == row["fingerprint"] else ""


_SHARED_SF = {
    "workday:salesforce": ("Salesforce", "External_Career_Site"),
    "workday:salesforce.mulesoft": ("MuleSoft", "Mulesoft_Careersite"),
}


def _shared_requisition(job):
    """One Salesforce requisition can have a different public suffix on the MuleSoft site."""
    company, site = _SHARED_SF.get(job["source"], ("", ""))
    if not site or job["company"] != company:
        return None
    prefix = f"https://salesforce.wd12.myworkdayjobs.com/{site}/job/"
    if not (job["url"] or "").startswith(prefix):
        return None
    match = re.fullmatch(r"[^?#]+_(JR\d{5,10})(?:-\d+)?", job["url"][len(prefix):])
    if match and job["location"] and job["title"]:
        return (match[1], _label(job["title"]), _label(job["location"]))
    return None


def _combine_shared(postings, counts):
    """Keep the original job and both verified filters, never count paired URLs twice."""
    paired = {}
    remove = set()
    for index, (job, owners) in enumerate(postings):
        if job["source"] not in _SHARED_SF:
            continue
        key = _shared_requisition(job)
        if not key:
            continue
        first = paired.setdefault(key, index)
        winner, labels = postings[first]
        if winner["source"] == job["source"]:
            continue
        # Prefer the corporate URL, but retain the existing discovery order.
        if job["source"] == "workday:salesforce":
            winner = job
        postings[first] = (winner, labels | owners)
        counts.subtract(labels & owners)
        remove.add(index)
    return [pair for i, pair in enumerate(postings) if i not in remove] if remove else postings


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
    tenants = {b.key: b.company for b in extra_registry.load()}
    for tenant, shard, site, company in workday.SEEDS:
        tenants.setdefault(workday.board_key(tenant, shard, site, company), company)
    # A stale company review must not bring back removed supplemental tenants.
    for platform, tokens in board_registry.load().items():
        for token in tokens:
            key = f"{platform}:{token}"
            if key in employer_scopes._RULES:
                parent, reason = board_registry.board_info(platform, token)
                if not reason:
                    tenants.setdefault(key, parent)
    # Do not join on partial brand names or unreviewed aliases.
    verified = current_receipts(base)
    now = time.time()
    postings, counts, seen = [], Counter(), {}
    if db.is_file():
        with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)) as conn:
            conn.row_factory = sqlite3.Row
            tables = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
            if "market_catalog" not in tables:
                return registry, postings, counts
            # Keep old read-only catalogs browsable before the next collector migration.
            columns = {r[1] for r in conn.execute("PRAGMA table_info(market_catalog)")}
            dept = "c.department" if "department" in columns else "NULL AS department"
            query = f"""SELECT {dept},c.source,c.company,c.title,c.location,c.url,c.posted_at,c.last_seen,
                c.first_seen,c.fingerprint,c.source_expires_at FROM market_catalog c
                WHERE c.delisted_at IS NULL AND c.fingerprint NOT LIKE 'historical:%'
                AND datetime(c.last_seen) > datetime('now','-24 hours')
                AND datetime(c.last_seen) <= datetime('now','+5 minutes')
                AND (c.source_expires_at IS NULL OR c.source_expires_at>CAST(strftime('%s','now') AS INTEGER))"""
            if "jobs" in tables:
                # Read the small exclusion list once. A correlated lookup into
                # jobs for every catalog row is costly on a cold Windows cache.
                query += """ AND c.fingerprint NOT IN (SELECT j.fingerprint FROM jobs j
                      WHERE j.fingerprint IS NOT NULL AND
                      (j.delisted_at IS NOT NULL OR j.status IN ('archived','closed','expired','withdrawn')))"""
            query += " ORDER BY c.first_seen DESC, c.id DESC"
            providers = market._OFFICIAL | market._DISCOVERY
            for row in conn.execute(query):
                source = row["source"]
                provider = source.partition(":")[0]
                if (provider not in providers or not row["company"]
                        or not row["title"] or _POOL.search(row["title"])):
                    continue
                url = _posting_key(row["url"])
                if not url:
                    continue
                receipt = verified[url][0] if url in verified else None
                same = _same_posting(row, receipt)
                if source == "page:verified" and not same:
                    continue
                owner_key = (_himalayas_owner_key(row, url, tenants) if provider == "himalayas"
                             else source.casefold())
                matches = by_board.get(owner_key) or names.get(_label(row["company"])) or set()
                if (owner_key == "himalayas:pythian" and "Pythian" in matches
                        and registry.get("Pythian", {}).get("url") == "https://www.pythian.com"
                        and registry.get("Pythian Group Inc.", {}).get("url") == "https://www.pythian.com"):
                    matches = matches | {"Pythian Group Inc."}
                if source in employer_scopes._RULES and (provider != "himalayas" or owner_key == source):
                    matches = matches | employer_scopes.owners(row, registry, tenants)
                if source in _TEAMS:
                    matches = matches | _team_owners(row, registry)
                if source in _SERVICE_TEAMS:
                    matches = matches | _team_owners(row, registry, _SERVICE_TEAMS)
                region = _regional_owner(row, registry)
                if region:
                    matches = matches | {region}
                if same:
                    matches = matches | _owners(receipt, registry, now)
                reviewed = _reviewed_owner(row, url, registry, receipt if same else None)
                if reviewed:
                    matches = matches | {reviewed}
                if url in seen:
                    # Keep the winning card intact. A second source may prove a
                    # label for the same role, but URLs can also be recycled.
                    index = seen[url]
                    winner, owners = postings[index]
                    if matches - owners and all(_label(winner[k]) == _label(row[k])
                                                for k in ("title", "company", "location", "posted_at")):
                        counts.update(matches - owners)
                        postings[index] = (winner, owners | matches)
                    continue
                seen[url] = len(postings)
                counts.update(matches)
                job = dict(row)
                # A native board wins deduplication even when its card omitted the city.
                if same and not job["location"] and receipt.get("location"):
                    job["location"] = receipt["location"]
                if same and receipt.get("rendered") is True:
                    job["via_crawl4ai"] = True
                postings.append((job, matches))
    return registry, _combine_shared(postings, counts), counts


def invalidate():
    """Force the next reader to see postings committed after a page snapshot."""
    with _lock:
        _cache.clear()


def _revision():
    private = config.ROOT / "private"
    paths = (private / "company-review/verified-jobs.jsonl", private / "coverage.json",
             private / "company-review/companies.jsonl")
    return (config.ROOT, *(p.stat().st_mtime_ns if p.is_file() else None for p in paths))


def _save_sample(identity, result):
    """Keep real cards available on a cold dashboard while the full index warms."""
    registry, postings, _ = result
    if not registry or not postings or config.hosted():
        return
    seen, cards = set(), []
    for job, owners in postings:
        if len(cards) < 150 or not seen.issuperset(owners):
            cards.append((job, sorted(owners)))
            seen.update(owners)
        if len(cards) >= 2000:
            break
    path = identity[0] / "private/openings-preview.json"
    data = dict(revision=[str(identity[0]), *identity[1:]], cards=cards)
    temp = tempfile.NamedTemporaryFile("w", encoding="utf8", dir=path.parent, delete=False)
    try:
        with temp as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(temp.name, path)
    finally:
        if os.path.exists(temp.name):
            os.unlink(temp.name)


def _saved_sample():
    if config.hosted() or config.DB_PATH != config.ROOT / "data/jobfinder.db" or not config.DB_PATH.is_file():
        return None
    path = config.ROOT / "private/openings-preview.json"
    try:
        if not 0 <= time.time() - path.stat().st_mtime <= 3600 or path.stat().st_size > 8_000_000:
            return None
        data = json.loads(path.read_text(encoding="utf8"))
        identity = _revision()
        if data["revision"] != [str(identity[0]), *identity[1:]]:
            return None
        registry = _review(config.ROOT / "private/company-review")
        cards = data["cards"]
        if not isinstance(cards, list) or len(cards) > 2000:
            return None
        # A local archive or withdrawal need not change a source receipt.
        # Check just the saved IDs against the live catalog before displaying them.
        active = set()
        with closing(sqlite3.connect(config.DB_PATH.as_uri() + "?mode=ro", uri=True, timeout=.2)) as conn:
            for start in range(0, len(cards), 400):
                ids = [job["fingerprint"] for job, _ in cards[start:start + 400]]
                marks = ",".join("?" for _ in ids)
                sql = f"""SELECT c.fingerprint FROM market_catalog c LEFT JOIN jobs j
                    ON j.fingerprint = c.fingerprint WHERE c.fingerprint IN ({marks})
                    AND c.delisted_at IS NULL AND j.delisted_at IS NULL
                    AND COALESCE(j.status, '') NOT IN ('archived','closed','expired','withdrawn')
                    AND (c.source_expires_at IS NULL OR c.source_expires_at > unixepoch())"""
                active.update(row[0] for row in conn.execute(sql, ids))
        postings = [(job, set(names) & registry.keys()) for job, names in cards
                    if job["fingerprint"] in active and _posting_key(job["url"])
                    and (job["location"] is None or isinstance(job["location"], str))
                    and all(isinstance(job[k], str) for k in
                            ("company", "title", "source", "last_seen", "first_seen"))]
        if postings:
            return _current((registry, postings, Counter(n for _, names in postings for n in names)))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error):
        pass
    return None


def _build(future, identity):
    """Only one builder per catalog generation. Never hold the mutex during SQLite or URL work."""
    try:
        result = _index()
        if _revision() != identity:
            raise TimeoutError("The catalog changed during the build.")
    except Exception as error:
        with _lock:
            if _cache.get("pending") is future:
                _cache.pop("pending", None)
        future.set_exception(error)
        return
    with _lock:
        publish = _cache.get("pending") is future
        if publish:
            _cache.update(identity=identity, result=result, expires=time.monotonic()+90)
            _cache.pop("pending")
            _cache.pop("active", None)
            _cache.pop("selection", None)
    if not publish:
        future.set_exception(TimeoutError("The catalog was invalidated during the build."))
        return
    # A complete API response need not wait for the optional disk preview.
    future.set_result(result)
    try:
        _save_sample(identity, result)
    except (OSError, ValueError, TypeError, KeyError):
        pass  # A preview is optional. The complete index is already available.


def _request_snapshot(*, preview=False):
    if config.hosted() or config.DB_PATH != config.ROOT / "data/jobfinder.db":
        return ({}, [], Counter()), None
    # A dedicated Windows collector cannot clear the dashboard's in-memory
    # index. Each receipt is atomically replaced after a successful update.
    identity = _revision()
    with _lock:
        remaining = _cache.get("expires", 0) - time.monotonic()
        # The dashboard can explicitly display a marked preview while rebuilding.
        # Never cross a workspace or receipt revision. Other callers wait for fresh data.
        usable = remaining > 0 or (preview and remaining > -900)
        current = _cache.get("result") if _cache.get("identity") == identity and usable else None
        if current is not None and remaining > 30:
            return current, None
        future = _cache.get("pending")
        if future is None or _cache.get("building") != identity:
            future = Future()
            _cache.update(pending=future, building=identity)
            try:
                Thread(target=_build, args=(future, identity), name="roletrail-openings", daemon=True).start()
            except RuntimeError:
                _cache.pop("pending")
                raise
        return current, future


def prewarm():
    if not config.hosted() and config.DB_PATH == config.ROOT / "data/jobfinder.db" and config.DB_PATH.is_file():
        try:
            _request_snapshot()
        except (OSError, RuntimeError):
            pass  # Optional startup optimization. The first reader can retry.


def _current(data):
    """Reuse a visibility pass only until the first closing time or 24-hour cutoff."""
    registry, postings, _ = data
    now = time.time()
    with _lock:
        cached = _cache.get("active") if _cache.get("result") is data else None
    if cached and cached[0] <= now < cached[1]:
        return cached[2]
    next_expiry = float("inf")
    active = None
    for i, entry in enumerate(postings):
        job, _ = entry
        try:
            expires = datetime.fromisoformat(job["last_seen"]).timestamp() + DAY
            if job.get("source_expires_at") is not None:
                expires = min(expires, job["source_expires_at"])
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            expires = now
        if expires <= now:
            if active is None:
                active = postings[:i]
        else:
            next_expiry = min(next_expiry, expires)
            if active is not None:
                active.append(entry)
    result = data if active is None else (registry, active, Counter(n for _, names in active for n in names))
    with _lock:
        if _cache.get("result") is data:
            _cache["active"] = (now, next_expiry, result)
    return result


def snapshot(*, timeout=10):
    current, pending = _request_snapshot()
    return _current(current if current is not None else pending.result(timeout=timeout))


@lru_cache(maxsize=8192)
def _in_india(location):
    return market.market_area(location) in ("india", "remote_india")


@lru_cache(maxsize=8192)
def _early_title(title):
    from .eligibility import title_level
    # A level-I suffix may follow a higher rank such as Principal or Lead.
    if not _EARLY.search(title):
        return False
    level = title_level(title)
    return level is None or level <= 2


def _recent_date(value, today, days):
    if not days:
        return True
    try:
        return 0 <= (today - date.fromisoformat(value[:10])).days < days
    except (TypeError, ValueError):
        return False


def _select(postings, scope, employer, india, posted_days, early, terms, today, pilot):
    # Only the most recent filter selection, shared across offsets. Never
    # cache a preview sample or reuse results across posting generations.
    key = (scope, employer, india, posted_days, early, terms, today, pilot)
    with _lock:
        previous = _cache.get("selection")
    if previous and previous[0] is postings and previous[1] == key:
        return previous[2]
    chosen = []
    groups = Counter()
    for job, names in postings:
        source = job["source"]
        if employer and employer not in names:
            continue
        if early and not _early_title(job["title"]):
            continue
        if posted_days and not _recent_date(job.get("posted_at"), today, posted_days):
            continue
        if india and not _in_india(job["location"] or ""):
            continue
        if terms:
            text = _label(" ".join([job["company"],job["title"],job["location"] or "",source,
                                    "crawl4ai" if job.get("via_crawl4ai") else "", *sorted(names)])).replace("bangalore","bengaluru")
            if any(term not in text for term in terms):
                continue
        method = ("details" if source == "page:verified" else
                  "boards" if source.partition(":")[0] in market._OFFICIAL else "feeds")
        groups["all"] += 1
        groups[method] += 1
        if names:
            groups["companies"] += 1
        in_pilot = bool(pilot and not pilot.isdisjoint(names))
        if in_pilot:
            groups["pilot"] += 1
        if scope in ("all",method) or (scope=="companies" and names) or (scope=="pilot" and in_pilot):
            chosen.append(job)
    with _lock:
        active = _cache.get("active")
        if active and active[2][1] is postings:
            _cache["selection"] = (postings, key, (chosen, groups))
    return chosen, groups


def search(q="", scope="all", employer="", offset=0, india=False, posted_days=0, early=False, *, preview=False):
    if scope not in ("all","companies","details","feeds","boards","pilot"):
        raise ValueError("Unknown scope")
    refreshing = False
    sample = False
    if preview:
        current, pending = _request_snapshot(preview=True)
        if current is None:
            try:
                current = pending.result(timeout=2)
            except (OSError, sqlite3.Error):
                current = _saved_sample()
                if not current or not current[1]:
                    raise
                sample = refreshing = True
        else:
            refreshing = pending is not None
        registry, postings, counts = _current(current)
    else:
        try:
            registry, postings, counts = snapshot()
        except TimeoutError:
            # Give a cold full API request up to 45 seconds in total. Rejoin
            # the shared builder, or its successor if the receipts changed.
            registry, postings, counts = snapshot(timeout=35)
    today = datetime.now(_INDIA).date()
    terms = tuple(_label(q).replace("bangalore","bengaluru").split())
    pilot = (frozenset(pilot_pages(config.ROOT / "private/company-review"))
             if not config.hosted() and config.DB_PATH == config.ROOT / "data/jobfinder.db" else frozenset())
    chosen, groups = _select(postings, scope, employer, india, posted_days, early, terms, today, pilot)
    offset = min(max(0,offset), max(len(chosen)-1,0)) // LIMIT * LIMIT
    results = []
    for job in chosen[offset:offset+LIMIT]:
        row = {k:v for k,v in job.items() if k not in ("fingerprint", "source_expires_at")}
        row["source"] = {"page:verified":"Verified job page", "earlyapply":"EarlyApply",
                         "clanx":"ClanX"}.get(job["source"],job["source"])
        if row.pop("via_crawl4ai", False):
            row["source"] += " · Crawl4AI"
        results.append(row)
    data = dict(items=results, count=len(chosen), groups=dict(groups), offset=offset, limit=LIMIT,
                employers=len(registry), with_jobs=len(counts))
    if refreshing:
        data["refreshing"] = True
    if sample:
        data["sample"] = True
    if pilot:
        data["pilot_size"] = len(pilot)
    return data


def export_status():
    """Save a private per-employer summary for review or Notion tracking."""
    # This background export runs immediately after invalidation. It can wait
    # longer for the shared rebuild than an interactive browser request.
    registry, postings, counts = snapshot(timeout=120)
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
