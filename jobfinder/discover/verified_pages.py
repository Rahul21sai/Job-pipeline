"""Verify direct job-detail links found on indexed employer pages, locally only.

The collector consumes published leads. It does not search the web, submit forms,
run scripts, follow redirects, or write to the job database.
"""
from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from contextlib import contextmanager
import csv
from datetime import datetime, timezone
import gzip
from hashlib import sha256
from html.parser import HTMLParser
import json
import os
import re
import time
from urllib.parse import urlsplit

from tools.review_company_sources import Review, _safe_url, related
from .. import config, source_watch
from ..page_index import clean, _cell, _safe_link
from . import crawl_pages, listing_leads
from .base import canonical_job_url, html_to_text
from .page_feed import current_receipts, deadline as posting_deadline

# Only manually reconciled shared company labels. These names describe the
# actual employer, not an inferred office, subsidiary, or country location.
_ALIASES = {
    "Luxoft / Luxoft (a DXC company) / Luxoft (part of DXC)": "Luxoft",
    "Deliveroo / Deliveroo Tech": "Deliveroo",
    "Plaid / Plaid India": "Plaid",
    "Slack / Slack Technologies": "Slack",
    "Wise / Wise Platform": "Wise",
    "Appnovation / Appnovation Technologies": "Appnovation",
    "RapidOps / Rapidops Solutions": "RapidOps",
    "Scaler / Scaler Academy": "Scaler",
}
_CSV_STATES = {"Potential openings", "Page indexed"}
_DAY = 86400
_MAX_AGE = _DAY
_BLOCKED = re.compile(r"robots|401|403|429|rate limited|restricted|public addresses", re.I)


def _rows(path):
    with path.open(encoding="utf8") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(row, dict):
                yield row


def _when(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.timestamp() if stamp.tzinfo else 0
    except (TypeError, ValueError, OverflowError, OSError):
        return 0


def _current(stamp, now):
    return -300 <= now - _when(stamp) < _MAX_AGE


def _fallback_names(reviewed):
    """Use individual pages only when every reviewed board has a current negative result."""
    if not reviewed:
        return set()
    from .. import coverage
    try:
        now = time.time()
        negative = {r["id"] for r in coverage.status()["targets"]
                    if r.get("state") in ("failed", "empty") and r.get("jobs") == 0
                    and _current(r.get("checked_at"), now)}
        return {name for name, record in reviewed.items()
                if not record.get("review_flags") and isinstance(record.get("targets"), list)
                and record["targets"] and set(record["targets"]) <= negative}
    except (AttributeError, KeyError, OSError, TypeError, ValueError, RuntimeError):
        # A missing coverage snapshot is not evidence that a board is empty.
        return set()


def _stopped(stop):
    return stop is not None and (stop() if callable(stop) else stop.is_set())


@contextmanager
def _reservation(base):
    """Process-safe nonblocking file lock released even on an interrupted run."""
    with (base / "verification.lock").open("a+b") as f:
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def _individual_link(source, url):
    try:
        return (not source_watch._manual(url) and _safe_url(url, url) == url
                and listing_leads._href(source, crawl_pages._host(source), url) == url)
    except ValueError:
        return False


def _rendered_rows(path, approved, blocked):
    """A browser can discover a link, but cannot attest to its safety, owner or vacancy."""
    if not path.is_file():
        return
    now = time.time()
    seen = Counter()
    for row in _rows(path):
        owner, source, url = row.get("company"), row.get("source_url"), row.get("url")
        stamp = row.get("checked_at")
        if (not all(isinstance(v, str) and v for v in (owner, source, url, stamp))
                or not _current(stamp, now) or not _safe_link(source)
                or source_watch._manual(source) or not _safe_link(url)
                or not _individual_link(source, url)):
            continue
        names = sorted(approved.get(_safe_url(source, source), ()))
        if not names:
            continue
        combined = " / ".join(names)
        # A label from the rendered file cannot choose one organization on a shared domain.
        company = _ALIASES.get(combined, combined if len(names) == 1 else "")
        if (not company or company == "Modis (Global)"
                or (owner != combined and owner not in names)):
            continue
        title = listing_leads._title(row.get("title"), structured=row.get("kind") == "structured")
        if not title or seen[source] >= listing_leads._MAX_RESULTS:
            continue
        seen[source] += 1
        yield dict(company=company, names=names, source_url=source, url=url, title=title,
                   checked_at=stamp, location=listing_leads._location(row.get("location")),
                   safe=True, portal=False, rendered=True,
                   source_restricted=blocked.get(urlsplit(source).hostname, 0) > now)


def _static_detail_names(reviewed):
    # These employer indexes can lag a closed detail page. Keep the independent
    # detail checker active so a later read can clear a Gone or Restricted result.
    from . import extra_registry, static_jobs
    return {board.company for board in extra_registry.load()
            if board.provider == "static" and not reviewed.get(board.company, {}).get("review_flags")
            and board.key in (reviewed.get(board.company, {}).get("targets") or ())
            and static_jobs._EMPLOYERS.get(urlsplit(board.url).hostname) == board.company}


def _supplementary_sources(base, reviewed):
    """Keep direct pages for capped regional boards and independently verified additions."""
    from . import extra_registry
    regional = {board.company for board in extra_registry.load()
                if board.provider == "smartrecruiters" and board.include_global
                and not reviewed.get(board.company, {}).get("review_flags")
                and board.key in (reviewed.get(board.company, {}).get("targets") or ())}
    extra = source_watch._read(base / "improved-sites.json")
    pages = set()
    if isinstance(extra, dict):
        pages = {(name, url) for name, urls in extra.items()
                 if name in reviewed and not reviewed[name].get("review_flags") and isinstance(urls, list)
                 for url in urls if isinstance(url, str)}
    return regional, pages


def _inventory(base):
    with (base.parent / "company-search-coverage.csv").open(encoding="utf-8-sig", newline="") as f:
        register = {r["company"]: r for r in csv.DictReader(f)}
    # Refresh ownership from the actual published pages, even if the optional
    # coverage CSV still describes the previous scan.
    connected = {k for k, row in register.items() if row["coverage"] == "Connected"}
    reviewed = {}
    if (base / "companies.jsonl").exists():
        for record in _rows(base / "companies.jsonl"):
            if record.get("company") and record.get("state"):
                if record["state"] == "Connected":
                    connected.add(record["company"])
                    reviewed[record["company"]] = record
                else:
                    connected.discard(record["company"])
                    reviewed.pop(record["company"], None)
    fallback = _fallback_names(reviewed)
    regional, additions = _supplementary_sources(base, reviewed)
    skip = connected - fallback - _static_detail_names(reviewed) - regional
    companies = {k: row for k, row in register.items() if k not in connected and row["coverage"] in _CSV_STATES}
    owners = defaultdict(set)
    portals = defaultdict(set)
    for name, row in register.items():
        if name in skip:
            continue
        for seed in [row["primary_link"], *row["alternate_links"].split("|")]:
            if seed.strip():
                owners[seed.strip()].add(name)
    approved = defaultdict(set)
    for seed, labels in source_watch.inventory().items():
        for name, kind, flags in labels:
            if name not in skip or (kind != "portal" and not flags and (name, seed) in additions):
                (portals if kind == "portal" else owners)[seed].add(name)
                if kind != "portal" and not flags and not source_watch._manual(seed):
                    key = _safe_url(seed, seed)
                    if key:
                        approved[key].add(name)
    # An approved extra careers page may contain no text until the browser renders it.
    # Also accept a captured hiring page reached from an approved seed, one hop only.
    rendered_sources = {url: set(names) for url, names in approved.items()}
    now = time.time()
    provenance = defaultdict(set)
    aggregators = defaultdict(set)
    blocked = {}
    for row in _rows(base / "live.jsonl"):
        for step in row.get("trail", []):
            url = step["url"]
            if step.get("file"):
                provenance[url].update(owners[row["seed"]])
                aggregators[url].update(portals[row["seed"]])
                if step.get("state") == "Read" and _current(row.get("checked_at"), now):
                    names = approved.get(_safe_url(row["seed"], row["seed"]))
                    if names and (key := _safe_url(url, url)):
                        rendered_sources.setdefault(key, set()).update(names)
            if _BLOCKED.search(step.get("state", "")):
                host = urlsplit(url).hostname
                blocked[host] = max(blocked.get(host, 0), _when(row["checked_at"]) + _DAY, row.get("retry_at", 0))
    sources = {}
    by_company = defaultdict(list)
    for row in _rows(base / "search-pages.jsonl"):
        names = provenance[row["url"]].intersection([row["company"], *row["company"].split(" / ")])
        if names:
            sources[row["url"]] = row["company"]
            for name in names:
                companies.setdefault(name, {**register.get(name, {}), "board_fallback": name in fallback})
                by_company[name].append((row["url"], row["checked_at"]))
        elif row["company"] in aggregators[row["url"]]:
            sources[row["url"]] = row["company"]
            by_company[row["company"]].append((row["url"], row["checked_at"]))
    leads = {}
    for row in _rows(base / "search-leads.jsonl"):
        source, owner, url = row["source_url"], row["company"], row["url"]
        if owner != sources.get(source):
            continue
        names = sorted(provenance[source].intersection([owner, *owner.split(" / ")]))
        portal = not names and owner in aggregators[source]
        if not names and not portal:
            continue
        employer = _ALIASES.get(owner, owner if portal or names == [owner] else "")
        # Experis advertises roles for clients and is not evidence of hiring
        # by Modis, despite the supplied company link pointing to that site.
        if employer == "Modis (Global)":
            employer = ""
        safe = _individual_link(source, url)
        if portal:
            # Topic indexes and sign-in-only listings are not individual roles.
            if (urlsplit(source).hostname != urlsplit(url).hostname
                    or owner in {"Virtual Vocations", "Michael Page India"}
                    or (owner == "Randstad India" and not re.search(r"_\w+\d+/?$", urlsplit(url).path))):
                continue
        leads[url] = {**row, "company": employer, "names": names, "safe": safe, "portal": portal,
                      "board_fallback": bool(fallback.intersection(names))}
    rendered = base / "rendered-leads.jsonl"
    if not rendered.is_file():
        return companies, by_company, leads, blocked
    # Give a current, independently indexed link precedence over browser duplicates.
    existing = {canonical_job_url(url) for url, lead in leads.items()
                if lead["safe"] and lead["company"] and _current(lead.get("checked_at"), now)}
    indexed = {(name, url) for name, items in by_company.items() for url, _ in items}
    for lead in _rendered_rows(rendered, rendered_sources, blocked):
        key = canonical_job_url(lead["url"])
        if key in existing:
            continue
        existing.add(key)
        lead["board_fallback"] = bool(fallback.intersection(lead["names"]))
        leads[lead["url"]] = lead
        for name in lead["names"]:
            companies.setdefault(name, {**register.get(name, {}), "board_fallback": name in fallback})
            source = lead["source_url"]
            if (name, source) not in indexed:
                by_company[name].append((source, lead["checked_at"]))
                indexed.add((name, source))
    return companies, by_company, leads, blocked


def _path(base, url):
    return base / "detail-pages" / (sha256(url.encode()).hexdigest() + ".html.gz")


def _cache(base):
    path = base / "detail-log.jsonl"
    return {row["url"]: row for row in _rows(path)} if path.exists() else {}


def _write_cache(path, rows):
    temp = path.with_suffix(".new")
    with temp.open("w", encoding="utf8") as stream:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False), file=stream)
    source_watch._replace(temp, path)


async def _fetch(base, inventory, stop=None, progress=None):
    _, _, leads, deadlines = inventory
    cache = _cache(base)
    log = base / "detail-log.jsonl"
    (base / "detail-pages").mkdir(parents=True, exist_ok=True)
    for url, row in cache.items():
        host = urlsplit(url).hostname
        if row.get("retry_at"):
            deadlines[host] = max(deadlines.get(host, 0), row["retry_at"])
    queues = defaultdict(list)
    now = time.time()
    for url, lead in leads.items():
        host = urlsplit(url).hostname
        if (not lead["company"] or not lead["safe"] or lead.get("source_restricted")
                or not _current(lead["checked_at"], now)):
            continue
        previous = cache.get(url, {})
        next_check = previous.get("next_check", 0)
        if previous.get("state") == "Read":
            if not _current(previous.get("checked_at"), now):
                next_check = 0
            elif not lead["portal"]:
                next_check = min(next_check, _when(previous.get("checked_at")) + 3600)
        if deadlines.get(host, 0) > now or next_check > now:
            continue
        queues[host].append(url)
    for host, queue in queues.items():
        queue.sort(key=lambda url: (url in cache, url not in cache and not leads[url].get("rendered"),
                                    _when(cache.get(url, {}).get("checked_at")),
                                    not listing_leads._PRIORITY.search(leads[url]["title"])))
    _write_cache(log, cache.values())

    def save(row, html):
        dest = _path(base, row["url"])
        temp = dest.with_suffix(".tmp")
        temp.write_bytes(gzip.compress(html.encode("utf8"), compresslevel=1))
        source_watch._replace(temp, dest)

    client = Review(on_read=save, concurrency=7)
    updates = 0
    with log.open("a", encoding="utf8") as output:
        async def worker(host, urls):
            nonlocal updates
            # The Speedrun portfolio can publish 200 current job links on one
            # page. Finish that bounded set serially, respecting publisher delays.
            limit = 300
            if all(leads[u]["portal"] for u in urls):
                limit = 200 if host == "speedrun-talent-network.com" else 32
            for url in urls[:limit]:
                if _stopped(stop):
                    return
                retry = 0
                try:
                    response = await client._one(url)
                    state = response["state"]
                except Exception as exc:
                    # Do not persist response body, query parameters or exception details.
                    message = str(exc)
                    if _BLOCKED.search(message):
                        state = "Restricted"
                        retry = max(time.time() + _DAY, client.retry_at.get(host, 0))
                    elif re.search(r"\b(?:404|410)\b", message):
                        state = "Gone"
                    else:
                        state = "Unavailable"
                ttl = _DAY if state in ("Restricted", "Gone") else (
                    6 * 3600 if state == "Read" and leads[url]["portal"] else 3600)
                record = dict(url=url, checked_at=source_watch._stamp(), state=state,
                              next_check=time.time() + ttl, retry_at=retry)
                print(json.dumps(record), file=output, flush=True)
                cache[url] = record
                updates += 1
                if progress and updates % 50 == 0:
                    progress(cache)
                if retry:
                    deadlines[host] = retry
                    return

        await asyncio.gather(*(worker(host, queue) for host, queue in queues.items()))
    return cache


_CLOSED = re.compile(
    r"(?:position|opening|vacancy|role|job|requisition) (?:is |has been |was )?(?:closed|filled|expired|"
    r"no longer (?:available|accepting|open))|(?:no longer accepting|not accepting) applications|"
    r"applications (?:have )?closed|page not found|(?:this )?job (?:is )?not found", re.I)
_BODY = re.compile(r"\b(?:responsibilit(?:y|ies)|what you(?:'|’)?ll|what you will|qualifications?|requirements?|"
                   r"must have|your role|about (?:the|this) (?:job|role|position)|your profile|"
                   r"who you are|experience (?:in|with|of|required)|years? (?:of )?experience|"
                   r"skills required|job description|key skills|what we.re looking for)\b", re.I)
_APPLY = re.compile(r"\b(?:apply(?: now| here| for (?:this )?(?:job|role|position))?|submit application)\b", re.I)


def _words(text):
    return " ".join(re.findall(r"[^\W_]+", text.casefold())) if isinstance(text, str) else ""


def _title_matches(title, candidate):
    left, right = _words(title), _words(candidate)
    if not left or not right:
        return False
    # Permit a suffix such as the job ID or city but never accept "Developer"
    # as a match for "Senior Java Developer".
    if left == right:
        return True
    if len(left) <= 8 or not right.startswith(left + " ") or len(right) > len(left) + 45:
        return False
    # A different seniority or job family on a recycled URL is not a suffix.
    tail = right[len(left):].strip()
    return not re.search(r"\b(?:i{1,3}|iv|[1-4]|senior|junior|staff|intern|internship|"
                         r"director|manager|lead|principal|trainee|architect)\b", tail)


def _tenant_matches(lead):
    """An external ATS with no employer field must still identify the tenant."""
    dest = urlsplit(lead["url"])
    host = dest.hostname or ""
    if not any(host == ats or host.endswith("." + ats) for ats in listing_leads._ATS):
        return True
    if host == urlsplit(lead["source_url"]).hostname:
        return True
    tenant = {host.split(".")[0], *dest.path.strip("/").lower().split("/")[:2]}
    name = _words(lead["company"])
    return name.replace(" ", "") in tenant or bool(name and name.split()[0] in tenant)


def _same_employer(expected, actual):
    if not actual:
        return True
    left, right = _words(expected), _words(actual)
    if not right:
        return False
    if (left, right) == ("luxoft", "dxc luxoft"):
        return True
    return left == right or (right.startswith(left + " ") and bool(re.fullmatch(
        r"(?:(?:communications?|technologies|pvt|private|inc|llc|corp|ltd|limited|plc) ?)+",
        right[len(left) + 1:])))


def _teamviewer_posting(lead, job):
    """Match the legal entity only on TeamViewer's own numbered job pages."""
    if (lead["company"] != "TeamViewer" or
            lead["source_url"] != "https://www.teamviewer.com/apac/global/company/careers/"):
        return False
    match = re.fullmatch(r"https://careers\.teamviewer\.com/jobs/([0-9]+)-[A-Za-z0-9-]+", lead["url"])
    org, ident = job.get("hiringOrganization"), job.get("identifier")
    name = "TeamViewer Germany GmbH"
    return bool(match and isinstance(org, dict) and isinstance(ident, dict)
                and org.get("@type") == "Organization" and org.get("name") == name
                and org.get("sameAs") == "https://careers.teamviewer.com"
                and ident.get("@type") == "PropertyValue" and ident.get("name") == name
                and ident.get("value") == match[1])


class _Detail(HTMLParser):
    def __init__(self):
        super().__init__()
        self.schema = []
        self.skip = ""
        self.headings = []
        self.controls = []
        self.body = []
        self.heading = self.action = None
        self.form = self.upload = self.ld = False
        self.micro_count = 0
        self.scopes = []
        self.dates = {}
        self.addresses = []

    def _microdata(self, tag, attrs):
        """Keep employer JobPosting fields separate from the site's other addresses."""
        prop = attrs.get("itemprop")
        if (attrs.get("itemtype") or "").rstrip("/") in (
                "http://schema.org/JobPosting", "https://schema.org/JobPosting"):
            self.micro_count += 1
            self.scopes = [(tag, "job")]
        elif self.scopes:
            scope = self.scopes[-1][1]
            if tag == "meta":
                value = clean(attrs.get("content") or "")
                if scope == "job" and prop in {"datePosted", "validThrough"}:
                    # Conflicting or malformed deadlines cannot certify an active role.
                    if self.dates.setdefault(prop, value) != value:
                        self.dates[prop] = "conflicting dates"
                elif scope == "address" and prop in {
                        "addressLocality", "addressRegion", "addressCountry", "streetAddress"}:
                    self.addresses[-1][prop] = value
            elif tag not in {"area", "base", "br", "col", "embed", "hr", "img", "input",
                             "link", "param", "source", "track", "wbr"}:
                if scope == "job" and prop == "jobLocation":
                    scope = "location"
                elif scope == "location" and prop == "address":
                    scope = "address"
                    self.addresses.append({})
                elif "itemscope" in attrs:
                    scope = ""
                self.scopes.append((tag, scope))

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        attrs = dict(attrs)
        if self.scopes or "itemtype" in attrs:
            self._microdata(tag, attrs)
        if tag in {"script", "style", "svg", "noscript", "template", "iframe", "footer", "nav"}:
            self.skip = tag
            self.ld = tag == "script" and (attrs.get("type") or "").lower().strip() == "application/ld+json"
        elif tag in ("h1", "h2", "title"):
            self.heading = (tag, [])
        elif (tag in ("a", "button") and "disabled" not in attrs and attrs.get("aria-disabled") != "true"
              and (tag == "button" or (attrs.get("href") or "").strip().lower().startswith(
                  ("https://", "/", "#", "mailto:", "./", "../")))):
            self.action = (tag, [attrs.get("aria-label") or ""])
        elif tag == "form":
            self.form = True
        elif tag == "input":
            if attrs.get("type") == "file":
                self.upload = True
            if attrs.get("type") == "submit" and "disabled" not in attrs:
                self.controls.append(attrs.get("value") or "")

    def handle_data(self, data):
        if self.skip:
            if self.ld and len(self.schema) < 20:
                from .static_jobs import _linked
                try:
                    self.schema.extend(_linked(json.loads(data)))
                except (ValueError, RecursionError):
                    pass
            return
        if self.heading:
            self.heading[1].append(data)
        if self.action:
            self.action[1].append(data)
        if data.strip() and len(self.body) < 20000:
            self.body.append(data)

    def handle_endtag(self, tag):
        if self.scopes and self.scopes[-1][0] == tag:
            self.scopes.pop()
        if self.skip:
            if tag == self.skip:
                self.skip = ""
                self.ld = False
            return
        if self.heading and self.heading[0] == tag:
            self.headings.append(clean(" ".join(self.heading[1])))
            self.heading = None
        if self.action and self.action[0] == tag:
            self.controls.append(clean(" ".join(self.action[1])))
            self.action = None


def _micro_date(value):
    """SuccessFactors publishes UTC dates in Java's Date.toString format."""
    if " UTC " in value:
        return datetime.strptime(value, "%a %b %d %H:%M:%S UTC %Y").replace(tzinfo=timezone.utc).isoformat()
    return value


def _micro_location(addresses):
    places = []
    for address in addresses[:6]:
        city = address.get("addressLocality", "")
        region = address.get("addressRegion", "")
        country = address.get("addressCountry", "")
        if region and city.endswith(", " + region):
            region = ""
        if country == "IN":
            country = "India"
        # Some sites publish only streetAddress, e.g. "Pune, IN".
        place = ", ".join(filter(None, (city, region, country))) or address.get("streetAddress")
        if place and place not in places:
            places.append(place)
    return "; ".join(places)[:230]


def _location(job):
    from .static_jobs import _address, _list
    locations = [_address(item) for item in _list(job.get("jobLocation"))[:6]]
    if job.get("jobLocationType") == "TELECOMMUTE":
        locations.append("Remote")
    return clean("; ".join(dict.fromkeys(filter(None, locations))))[:230]


def _visible_place(company, text, title=""):
    """Read explicit location labels in the verified role, never infer from its source."""
    if company in {"Mahindra & Mahindra", "Vodafone Idea"}:
        # This template separates city, facility/region and country. A bare
        # "IN" after a town in an unrelated listing can also mean Indiana.
        place = re.search(r"\bLocation:\s*([\w .&()/\-]{2,65},\s*[\w .&()/\-]{1,65}),\s*IN\s+"
                          r"(?:Company|Function):", text[:1500])
        if place:
            return place[1].strip() + ", India"
    if company == "Opendoor" and title:
        place = re.search(re.escape(title) + r"\s+([\w ,.'·()/-]{2,150}?) · "
                          r"(?:Salaried|Hourly), (?:full|part)-time · Posted\b", text[:700], re.I)
        if place and not re.fullmatch(r"\d+ locations?", place[1], re.I):
            return place[1].strip()
    rules = {
        "Incedo Inc": r"\b\d{1,2}/\d{1,2}/\d{4}\s+([\w ,.-]{2,75}?)\s+Company Overview\b",
        "Avaamo": r"· ([\w ,.-]{2,70}) · (?:Full|Part)[- ]time",
        "Kissflow": r"Work Location:\s*([\w &,.-]{2,80}?)\s+Apply",
        "SuperOps": r"Location\s+([\w ,.-]{2,80}?)\s+Nature of job",
        "GlobalLogic": r"Location:\s*([\w ,.-]{2,80}?) (?:Designation|Experience|Job Function)",
    }
    match = re.search(rules[company], text[:950], re.I) if company in rules else None
    return match[1].strip() if match else ""


def _job(lead, html, stamp):
    """Require one matching JobPosting or an employer's titled role with a real application control."""
    if not lead.get("company") or not lead.get("safe"):
        return None
    parser = _Detail()
    parser.feed(html)
    parser.close()
    body = clean(" ".join(parser.body))[:120000]
    title, company = lead["title"], lead["company"]
    if company == "Vantage Circle" and re.search(
            r"\bOpen to current Vantage Circle employees only\b", body[:3500], re.I):
        return None
    if _CLOSED.search(body[:3500]) or len(parser.schema) > 1 or parser.micro_count > 1:
        return None
    row = dict(company=company, title=title, url=lead["url"], source_url=lead["source_url"],
               checked_at=stamp, posted_at="", valid_through="", location=lead.get("location", ""))
    if parser.micro_count:
        try:
            posted = _micro_date(parser.dates.get("datePosted", ""))
            deadline = _micro_date(parser.dates.get("validThrough", ""))
            if posted and datetime.fromisoformat(posted).date() > datetime.now(timezone.utc).date():
                return None
            if deadline and posting_deadline(deadline).timestamp() <= time.time():
                return None
        except (ValueError, OverflowError):
            return None
        row.update(posted_at=posted[:10], valid_through=deadline,
                   location=_micro_location(parser.addresses) or row["location"])
    if parser.schema:
        job = parser.schema[0]
        if not _title_matches(title, job.get("title")):
            return None
        link = job.get("url")
        if link is not None and (not isinstance(link, str) or canonical_job_url(link) != canonical_job_url(lead["url"])):
            return None
        org = job.get("hiringOrganization")
        actual = org.get("name", "") if isinstance(org, dict) else org
        if not actual and not _tenant_matches(lead):
            return None
        if lead.get("portal"):
            if (not isinstance(actual, str) or not 2 <= len(actual) <= 135
                    or not _words(actual) or re.search(r"[<>{}@]|https?://", actual, re.I)
                    or re.search(r"\b(?:confidential|anonymous|undisclosed|not disclosed|our client)\b", actual, re.I)
                    or _words(company).split()[0] in _words(actual).split()):
                return None
            row["company"] = clean(actual)
        elif not _same_employer(company, actual) and not _teamviewer_posting(lead, job):
            if not (company == "Slack" and _words(actual) == "100 salesforce inc" and
                    "slack" in _words(title).split() and urlsplit(lead["url"]).path.startswith("/Slack/")):
                return None
            row["company"] = "Salesforce"
        posted = job.get("datePosted") or row["posted_at"]
        deadline = job.get("validThrough") or row["valid_through"]
        if not isinstance(posted, str) or not isinstance(deadline, str):
            return None
        try:
            if deadline and row["valid_through"]:
                deadline = min(deadline, row["valid_through"], key=posting_deadline)
            if deadline and posting_deadline(deadline).timestamp() <= time.time():
                return None
            if posted and datetime.fromisoformat(posted).date() > datetime.now(timezone.utc).date():
                return None
        except (ValueError, TypeError, OverflowError):
            return None
        description = job.get("description")
        if not isinstance(description, str):
            return None
        description = clean(html_to_text(description))
        if len(description) < 180 or _CLOSED.search(description[:2500]):
            return None
        row.update(evidence="JobPosting", title=clean(job["title"])[:240], description=description[:12000],
                   location=_location(job) or _visible_place(company, body, row["title"]) or row["location"],
                   posted_at=posted[:10], valid_through=deadline)
    else:
        if lead.get("portal") or not _tenant_matches(lead) or not any(_title_matches(title, h) for h in parser.headings):
            return None
        apply = any(_APPLY.search(text) for text in parser.controls if len(text) < 110)
        if not apply and not (parser.form and parser.upload and _APPLY.search(body)):
            return None
        start = body.lower().find(title.lower())
        if start < 0:
            return None
        # Drop site navigation and text after the job itself. Never fetch an
        # application form or copy any form-field values into the description.
        description = re.split(r"\b(?:related job openings|similar jobs|apply for this job|"
                               r"submit your application|other open positions)\b", body[start:],
                               maxsplit=1, flags=re.I)[0]
        if len(description) < 350 or not _BODY.search(description[:7000]) or _CLOSED.search(description):
            return None
        row.update(evidence="Role and application control", description=description[:12000],
                   location=_visible_place(company, description) or row["location"])
    return row


_FIELDS = ["company", "state", "pages", "leads", "checked", "verified", "restricted",
           "remaining", "checked_at", "detail"]


def _write_csv(path, rows):
    temp = path.with_suffix(".new")
    with temp.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _cell(v) for k, v in row.items()})
    source_watch._replace(temp, path)


def _timeout_receipts(base, leads, cache, now):
    """A listing-page timeout supplies no new evidence about an individual job.

    Reuse only the unchanged, unexpired detail receipt for a still-approved
    source. Never renew its observation time or override a current verdict.
    """
    if not (base / "live.jsonl").is_file() or not (base / "verified-jobs.jsonl").is_file():
        return {}
    owners = source_watch.inventory()
    timeouts = {"TimeoutError", "ConnectTimeout", "ReadTimeout", "PoolTimeout"}
    failed = defaultdict(set)
    successful = set()
    for row in _rows(base / "live.jsonl"):
        seed = row.get("seed")
        if seed not in owners or not _current(row.get("checked_at"), now):
            continue
        trail = row.get("trail", [])
        for step in trail:
            url = step.get("url", "")
            if step.get("state") not in timeouts:
                successful.add(url)
                continue
            # A whole-seed failure can also hide previously followed career pages.
            if len(trail) == 1 and url.rstrip("/") == seed.rstrip("/"):
                failed[None].add(seed)
            failed[url].add(seed)
    if not failed:
        return {}
    seen = {canonical_job_url(url) for url in leads}
    retained = {}
    for key, (job, _) in current_receipts(base).items():
        source = job["source_url"]
        detail = cache.get(job["url"], {})
        if (key in seen or source in successful or source_watch._manual(source)
                or detail.get("state") != "Read" or detail.get("checked_at") != job["checked_at"]):
            continue
        labels = job.get("employer_labels")
        if not isinstance(labels, list) or not all(isinstance(name, str) for name in labels):
            continue
        for seed in failed.get(source, set()) | failed.get(None, set()):
            if not related(source, seed):
                continue
            approved = {name for name, kind, flags in owners[seed] if kind != "portal" and not flags}
            portal = any(kind == "portal" and not flags for _, kind, flags in owners[seed])
            if (labels and set(labels) <= approved) or (not labels and portal):
                retained[key] = job
                break
    return retained


def _publish(base, inventory, cache, stop=None):
    companies, indexed, leads, cooldown = inventory
    counts = defaultdict(Counter)
    last = {}
    jobs = {}
    now = time.time()
    reasons = defaultdict(Counter)
    verdicts = base / "detail-verdicts.jsonl"
    old = {r["url"]: r for r in _rows(verdicts)} if verdicts.exists() else {}
    results = []
    for url, lead in leads.items():
        if _stopped(stop):
            return None
        state = cache.get(url, {})
        stamp = state.get("checked_at", "")
        host = urlsplit(url).hostname
        finished = restricted = False
        job = None
        if not lead["company"]:
            reason = "Identity review"
        elif not lead["safe"]:
            reason = "Unsafe or unsupported link"
        elif not _current(lead["checked_at"], now):
            reason = "Listing needs refresh"
        elif lead.get("source_restricted") and not (old.get(url, {}).get("job") and _current(stamp, now)):
            # A source cooldown forbids new checks. An independently verified current
            # detail can still be shown until its own evidence or deadline expires.
            reason = "Restricted"
            restricted = True
        elif stamp and _current(stamp, now):
            finished = True
            reason = state["state"]
            restricted = reason == "Restricted"
            if reason == "Read":
                reason = "Unconfirmed details"
                # Recheck the legal entity on cached TeamViewer details without another request.
                version = 6 if lead["company"] == "TeamViewer" else 5
                fingerprint = [version, stamp, lead["company"], lead["title"], lead["source_url"],
                               lead.get("location", ""), lead.get("portal", False)]
                prior = old.get(url, {})
                if fingerprint == prior.get("fingerprint"):
                    job = prior["job"]
                else:
                    try:
                        with gzip.open(_path(base, url), "rt", encoding="utf8") as f:
                            html = f.read(crawl_pages._MAX_HTML + 1)
                        if len(html) <= crawl_pages._MAX_HTML:
                            job = _job(lead, html, stamp)
                    except (ValueError, OSError, EOFError, TypeError, KeyError,
                            RecursionError, AssertionError, OverflowError):
                        reason = "Unreadable details"
                if job and job.get("valid_through"):
                    try:
                        if posting_deadline(job["valid_through"]).timestamp() <= now:
                            job = None
                    except (TypeError, ValueError, OverflowError):
                        job = None
                results.append(dict(url=url, fingerprint=fingerprint, job=job))
                if job:
                    # Carry only the labels proven by this employer page. A
                    # portal's name is never a candidate employer alias.
                    labels = [] if lead.get("portal") else sorted(set(lead["names"]))
                    saved = dict(job, board_fallback=lead.get("board_fallback", False), employer_labels=labels)
                    if lead.get("rendered"):
                        saved["rendered"] = True
                    jobs[canonical_job_url(url)] = saved
                    reason = "Verified"
        elif cooldown.get(host, 0) > now:
            reason = "Cooldown"
            restricted = True
        else:
            reason = "Pending"
        for name in lead["names"] or [lead["company"]]:
            counts[name].update(leads=1, checked=int(finished), verified=int(bool(job)),
                                restricted=int(restricted), remaining=int(reason == "Pending"))
            reasons[name][reason] += 1
            last[name] = max(last.get(name, ""), stamp)
    rows = []
    portals = {lead["company"] for lead in leads.values() if lead.get("portal")}
    portal_rows = []
    for company in sorted(set(companies) | portals):
        pages = indexed[company]
        count = counts[company]
        state = ("Verified" if count["verified"] else "Pending" if count["remaining"] else
                 "Restricted" if count["restricted"] else "Identity review" if reasons[company]["Identity review"]
                 else "Unconfirmed" if count["leads"] else "No direct links" if pages else "Review source")
        detail = ", ".join(f"{k} {v}" for k, v in sorted(reasons[company].items()))
        if companies.get(company, {}).get("board_fallback"):
            detail = "Individual page fallback. " + (detail or "No direct posting links captured.")
        target = portal_rows if company in portals else rows
        target.append(dict(company=company, state=state, pages=len(pages),
                         **{key: count[key] for key in ("leads", "checked", "verified", "restricted", "remaining")},
                         checked_at=last.get(company) or max((p[1] for p in pages), default=""),
                         detail=detail or "No direct posting captured. This does not establish zero openings."))
    if _stopped(stop):
        return None
    retained = _timeout_receipts(base, leads, cache, now)
    jobs.update(retained)
    _write_cache(verdicts, results)
    _write_cache(base / "verified-jobs.jsonl", jobs.values())
    _write_csv(base.parent / "page-verification.csv", rows)
    _write_csv(base.parent / "portal-verification.csv", portal_rows)
    return dict(companies=len(rows), leads=len(leads), verified=len(jobs), retained=len(retained),
                rendered_leads=sum(bool(lead.get("rendered")) for lead in leads.values()),
                rendered_verified=sum(bool(job.get("rendered")) for job in jobs.values()),
                employers=len({j["company"] for j in jobs.values()}), states=dict(Counter(r["state"] for r in rows)))


def refresh(stop=None):
    """Synchronous local hook, after source publication. Resume from a per-link ledger."""
    if config.hosted() or _stopped(stop):
        return None
    base = source_watch.root()
    if not (base.parent / "company-search-coverage.csv").exists():
        return None
    with _reservation(base) as acquired:
        if not acquired:
            return None
        inventory = _inventory(base)
        if not inventory[0]:
            return None
        cache = asyncio.run(_fetch(base, inventory, stop))
        return _publish(base, inventory, cache, stop)
