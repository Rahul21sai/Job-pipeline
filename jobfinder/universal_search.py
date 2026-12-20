"""Search public job listings and local source registers without making any external calls.

Search never builds or migrates a database. The query keeps compact row IDs for
the live catalog and renders descriptions only for the requested result page.
"""
from __future__ import annotations

from array import array
from collections import OrderedDict, defaultdict
from contextlib import closing, nullcontext
from functools import lru_cache
import json
import re
import sqlite3
import threading
import time
from urllib.parse import parse_qs, quote, urlsplit

from . import catalog, config, coverage, market, resource_library as library, store
from .discover import extra_registry, oracle_hcm, workday
from .discover.base import posting_url_alias

GROUPS = {
    "all": "All results", "jobs": "Jobs", "leads": "Unverified leads",
    "pages": "Site text", "boards": "Employer boards", "companies": "Companies",
    "register": "Resource register", "portals": "Other portals", "historical": "Past openings",
    "funding": "Funding news", "checks": "Past board checks",
    "materials": "Source materials", "workflows": "Workflows",
}
LIMIT = library.PAGE_SIZE
_CACHE_LOCK = threading.Lock()
_JOB_CACHE = OrderedDict()
_CONTACT = re.compile(r"(?i)(?:(?<!\S)\S+@[\w.-]+\.[a-z]{2,}|\+?\d(?:[ .()-]*\d){9,15}\b"
                      r"|(?:https?://|mailto:|file:|[A-Za-z]:\\)\S+)")
_SECRET = re.compile(r"(?i)(?:^|[?&#])(?:access_token|auth|token|api_?key|secret|password|"
                     r"session|signature|x-amz-signature|email|phone|contact)=")
_SYNONYMS = {
    "bangalore": ("bangalore", "bengaluru"), "bengaluru": ("bangalore", "bengaluru"),
    "gurgaon": ("gurgaon", "gurugram"), "gurugram": ("gurgaon", "gurugram"),
    "sde": ("sde", "software engineer", "software development engineer"),
    "ml": ("ml", "machine learning"), "ai": ("ai", "artificial intelligence"),
}


def _text(value):
    return value if isinstance(value, str) else ""


def _clean(value, limit=300):
    return " ".join(_CONTACT.sub("", _text(value)).split())[:limit]


def _url(value):
    value = _text(value)
    if (len(value) > 2048 or not market.public_link(value) or not value.startswith("https://")
            or "@" in value or "%40" in value.lower() or _SECRET.search(value)):
        return ""
    netloc = urlsplit(value).netloc.lower()
    if (not library._PUBLIC_DOMAIN.fullmatch(netloc)
            or netloc.endswith((".internal", ".local", ".localhost", ".home.arpa", ".onion", ".localdomain"))):
        return ""
    return value


def _employer_url(source, url):
    """Greenhouse still publishes two employers' canonical links over HTTP."""
    if url.startswith("https://"):
        return url
    if not url.startswith("http://"):
        return ""
    secure = _url("https://" + url[7:])
    parsed = urlsplit(secure)
    host = {"greenhouse:squarespace": "www.squarespace.com", "greenhouse:circleci": "www.circleci.com"}
    ids = parse_qs(parsed.query).get("gh_jid", [])
    if parsed.netloc == host.get(source) and len(ids) == 1 and ids[0].isdigit():
        return secure
    return ""


def _item(kind, name, category, note="", url="", action="", href="", reference="", links=()):
    url = _url(url)
    alternates = list(dict.fromkeys(u for link in links if (u := _url(link)) and u != url))
    return dict(kind=kind, name=_clean(name, 220), category=_clean(category, 100), note=_clean(note, 450),
                url=url, action=action, href=href, reference=_clean(reference), links=alternates)


class _Query:
    def __init__(self, value):
        self.raw = " ".join(_text(value)[:200].casefold().split())
        self.terms = tuple(dict.fromkeys(self.raw.split()))
        self.matches = []
        for term in self.terms:
            alternatives = _SYNONYMS.get(term, (term,))
            if len(term) <= 2 and term.isalnum():
                pattern = re.compile(re.escape(term) + r"\b")
                def match(s, words=alternatives, pat=pattern):
                    # Use a literal prefix first so short terms don't scan every
                    # character with an expensive regex lookbehind.
                    if any(word in s for word in words[1:]):
                        return True
                    return any(not m.start() or not s[m.start()-1].isalnum() for m in pat.finditer(s))
                self.matches.append(match)
            elif len(alternatives) == 1:
                self.matches.append(lambda s, word=term: word in s)
            else:
                self.matches.append(lambda s, words=alternatives: any(w in s for w in words))

    def rank(self, name, summary="", detail=""):
        """Title or company hits outrank matches buried in the posting text."""
        if not self.terms:
            return 1
        name = _text(name).casefold()
        if self.raw == name:
            return 5
        if self.raw in name and all(check(name) for check in self.matches):
            return 4
        main = name + " " + _text(summary).casefold()
        remaining = [check for check in self.matches if not check(main)]
        if not remaining:
            return 3
        if not detail:
            return 0
        detail = _text(detail).casefold()
        return 1 if all(check(detail) for check in remaining) else 0

    def excerpt(self, text):
        text = _clean(text, len(_text(text)))
        lower = text.casefold()
        position = lower.find(self.raw)
        if position < 0:
            position = min((i for term in self.terms for w in _SYNONYMS.get(term, (term,))
                            if (i := lower.find(w)) >= 0), default=0)
        start = max(0, position - 75)
        return ("…" if start else "") + text[start:start + 230]


def _review_file(file):
    try:
        return (config.ROOT / "private/company-review" / file).open("rb")
    except OSError:
        return nullcontext(None)


def _read_lines(src):
    offset = 0
    for line in src or ():
        start, offset = offset, offset + len(line)
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if isinstance(row, dict):
            yield start, row


def _board_urls():
    urls = {"amazon": "https://www.amazon.jobs/", "amd": "https://careers.amd.com/",
            "apple": "https://jobs.apple.com/", "atlassian": "https://www.atlassian.com/company/careers",
            "goldman:Goldman Sachs": "https://higher.gs.com/"}
    for host, site, company in oracle_hcm.SEEDS:
        urls[f"oracle:{company}"] = f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/jobs"
    for tenant, shard, site, _ in workday.SEEDS:
        urls[f"workday:{tenant}"] = f"https://{tenant}.{shard}.myworkdayjobs.com/{site}"
    for b in extra_registry.load():
        if b.provider == "workday":
            urls[b.key] = f"https://{b.slug}.{b.shard}.myworkdayjobs.com/{b.site}"
        elif b.provider == "oracle":
            urls[b.key] = (f"https://{b.slug}.fa.{b.region}.oraclecloud.com"
                           f"/hcmUI/CandidateExperience/en/sites/{b.site}/jobs")
        elif b.provider in ("static", "darwinbox"):
            urls[b.key] = b.url
        elif b.provider == "zoho-in":
            from .discover import india_boards
            urls[b.key] = f"https://{india_boards._host(b.slug, b.provider)}{india_boards._path(b.slug, b.provider)}"
    return urls


def _board_items():
    templates = {
        "ashby": "https://jobs.ashbyhq.com/{}", "lever": "https://jobs.lever.co/{}",
        "greenhouse": "https://job-boards.greenhouse.io/{}", "workable": "https://apply.workable.com/{}/",
        "smartrecruiters": "https://careers.smartrecruiters.com/{}", "recruitee": "https://{}.recruitee.com/",
        "zoho": "https://{}.zohorecruit.com/jobs/Careers", "bamboohr": "https://{}.bamboohr.com/careers",
        "breezy": "https://{}.breezy.hr/", "keka": "https://{}.keka.com/careers",
    }
    urls = _board_urls()
    for row in coverage.status()["targets"]:
        if row["state"] == "unsupported":
            continue
        key = row["id"]
        provider, _, slug = key.partition(":")
        url = urls.get(key) or templates.get(provider, "").format(quote(slug, safe=""))
        yield _item("boards", row["company"], "Employer board", library._board_summary(row), url,
                    "Source health", "/coverage?q=" + quote(key, safe=""), row["checked_at"] or "")


def _resources():
    """Preserve all seven historical registers and add only distinct portal links."""
    seen = set()
    sections = {"register": "register", "companies": "companies", "materials": "materials",
                "workflows": "workflows", "evidence": "historical", "portals": "portals"}
    for section, default in sections.items():
        for raw in library._items(section):
            kind = default
            row = raw.copy()
            if section == "companies" and urlsplit(row["href"]).path == "/search":
                # The directory can offer a universal-search shortcut. Here
                # the company's public site is already the relevant action.
                row.update(action="", href="")
            if section == "evidence":
                kind = {"Funding news": "funding", "Past check": "checks"}.get(row["category"], default)
                row["category"] = "Historical · " + row["category"]
            if section in ("register", "portals"):
                if section == "portals" and row["category"] in ("Needs credentials", "Optional feed"):
                    row["note"] = "Optional job search provider. Review the connection in Sources."
                link = _url(row["url"]).rstrip("/").casefold()
                if section == "portals" and link and link in seen:
                    continue
                if link:
                    seen.add(link)
            yield _item(kind, **row)


def _stamp(file):
    try:
        info = file.stat()
        return file, info.st_size, info.st_mtime_ns
    except OSError:
        return file, None, None


def _reference_version():
    root = config.ROOT
    paths = [*sorted((root / "resources").glob("*.csv")),
             *sorted((root / "data" / "targets").glob("*.json")),
             root / "private/company-review/companies.jsonl", root / "private/all-source-checks.csv", coverage._path()]
    return root, config.DB_PATH, config.HIMALAYAS_ENABLED, tuple(map(_stamp, paths))


@lru_cache(maxsize=1)
def _references(version):
    """Cache public reference cards, invalidating on register or audit changes."""
    return _aliases(), tuple(_resources()) + tuple(_board_items())


def _aliases():
    result = defaultdict(str)
    for row in library._csv("companies"):
        names = [row["company"], *(row.get("aliases") or "").split("|")]
        for name in names:
            if name.strip():
                result[name.strip().casefold()] = " ".join(names)
    return result


_UUID = re.compile(r"(?i)(?<![0-9a-f])[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}(?![0-9a-f])")
_POSITION = re.compile(r"/(?:jobs?|careers?|position|details)/(\d{5,})(?=$|/|-)", re.I)


def _posting_key(company, url):
    """Match a mirrored employer page only with a stable ID for the same employer.

    Titles, locations and slugs alone can be shared by distinct openings.
    """
    if not company:
        return None
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    name = company.strip().casefold()
    path = parsed.path.rstrip("/")
    params = parse_qs(parsed.query)
    for key in ("gh_jid", "ashby_jid", "jobID", "jobId"):
        ids = params.get(key, [])
        if len(ids) == 1 and (_UUID.fullmatch(ids[0]) or re.fullmatch(r"\d{5,}", ids[0])):
            return name, ids[0].lower()
    if parsed.hostname == "apply.workable.com":
        code = re.search(r"/j/([A-Za-z0-9]{8,})$", path)
        return (name, "workable:" + code[1]) if code else None
    uid = _UUID.search(path)
    if uid:
        return name, uid[0].lower()
    position = _POSITION.search(path) or re.search(r"/careers/[^/]+-(\d{7,})$", path)
    return (name, position[1]) if position else None


def _leads(src):
    by_link = {}
    positions = set()
    for _, row in _read_lines(src):
        link = _url(row.get("url"))
        title = _clean(row.get("title"))
        if not link or not title:
            continue
        key = posting_url_alias(link)
        if not key or key in by_link:
            continue
        company = _clean(row.get("company"))
        position = _posting_key(company, link)
        if position:
            if position in positions:
                continue
            positions.add(position)
        location = _clean(row.get("location"))
        detail = " · ".join(filter(None, (location, _clean(row.get("kind")))))
        by_link[key] = _item("leads", title, "Unverified lead · " + company, detail, link,
                             "Research inbox", "/leads#signals", _text(row.get("checked_at"))[:10],
                             links=[row.get("source_url")])
    return by_link


@lru_cache(maxsize=1)
def _lead_cards(snapshot):
    # Public lead cards do not depend on the query. Each search removes its
    # own matches to saved jobs from a shallow copy of the lookup table.
    with _review_file("search-leads.jsonl") as source:
        return _leads(source)


def _open():
    if not config.DB_PATH.is_file():
        return nullcontext(None)
    try:
        conn = sqlite3.connect(config.DB_PATH.resolve().as_uri() + "?mode=ro", uri=True, timeout=.4)
        conn.row_factory = sqlite3.Row
        # Allow SQLite to read through the OS file cache, without deserializing
        # jobs or duplicating the catalog in a Python in-memory index.
        conn.execute("PRAGMA mmap_size=134217728")
        conn.execute("BEGIN")
        return closing(conn)
    except sqlite3.Error:
        return nullcontext(None)


def _job_index(conn, query, aliases, leads):
    """Rank in SQLite and retain only row IDs. Negative IDs denote catalog-only records."""
    tables = {table: {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
              for table in ("jobs", "market_catalog")}

    def relevance(company, title, location, mode, employment, source, req, description):
        provider = _text(source).partition(":")[0].lower()
        summary = " ".join(map(str, filter(None, (company, aliases.get(_text(company).casefold()), location,
                                         mode, employment, provider, market._PUBLISHERS.get(provider, ("",))[0], req))))
        return query.rank(title, summary, description)

    conn.create_function("rt_relevance", 8, relevance)
    conn.create_function("rt_employer_url", 2, _employer_url)
    # Restrict the search surface to discovery feeds. Personal applications,
    # notes, imported research, résumé data and mailbox rows stay out of scope.
    providers = sorted(market._OFFICIAL | market._DISCOVERY)
    args = ",".join("?" for _ in providers)
    matches = array("q")
    mirrored = {}
    for alias, lead in leads.items():
        company = lead["category"].partition(" · ")[2]
        if position := _posting_key(company, lead["url"]):
            mirrored[position] = alias
    employers = {name for name, _ in mirrored}
    total = 0
    parts = []
    for table, fields in tables.items():
        if not {"id", "source", "url", "title", "company"} <= fields:
            continue

        def col(name, fallback="NULL"):
            return "j." + name if name in fields else fallback

        provider_key = "lower(substr(j.source,1,instr(j.source||':',':')-1))"
        tests = [f"{provider_key} IN ({args})",
                 "j.title<>''", "j.company<>''",
                 "(j.url LIKE 'https://%' OR (j.url LIKE 'http://%' AND rt_employer_url(j.source,j.url)<>''))"]
        if table == "jobs" and {"fingerprint", "source_expires_at", "status",
                                "identity_url", "delisted_at"} <= fields:
            tests.append(store.active_job_sql("j"))
        else:
            now = "CAST(strftime('%s','now') AS INTEGER)"
            tests.extend([f"({col('source_expires_at')} IS NULL OR {col('source_expires_at')}>{now})",
                          f"{col('delisted_at')} IS NULL",
                          f"coalesce({col('status')},'') NOT IN ('archived','closed','expired','withdrawn')",
                          f"coalesce({col('fingerprint')},'') NOT LIKE 'historical:%'"])
        if table == "market_catalog" and "fingerprint" in fields and "fingerprint" in tables["jobs"]:
            # A closed personal copy must not reappear through its catalog twin.
            tests.append("j.id IN (SELECT c.id FROM market_catalog c WHERE NOT EXISTS "
                         "(SELECT 1 FROM jobs p WHERE p.fingerprint=c.fingerprint))")
        rank = ("rt_relevance(j.company,j.title," + ",".join(col(f) for f in (
            "location", "workplace_type", "employment_type", "source", "req_id", "description")) + ")"
            if query.terms else "1")
        if query.raw in market._PUBLISHERS:
            # A portal's own source key is a precise filter. Avoid including
            # unrelated listings that happen to mention it in the description.
            rank = f"{provider_key} = ?"
        key = "j.id" if table == "jobs" else "-j.id"
        alias = f"coalesce(nullif({col('identity_url')},''),'raw:'||j.url)" if leads else "NULL"
        mirror = "j.company,j.url" if mirrored else "NULL AS company,NULL AS url"
        parts.append(f"SELECT {key} AS key, {rank} AS score, {alias} AS alias, "
                     f"{mirror},{col('fit_score')} AS fit, {col('last_seen')} AS recent FROM {table} j "
                     "WHERE " + " AND ".join(tests))
    if parts:
        sql = " UNION ALL ".join(parts) + " ORDER BY score DESC, fit DESC, recent DESC, key DESC"
        parameters = ([query.raw] + providers) if query.raw in market._PUBLISHERS else providers
        for row in conn.execute(sql, parameters * len(parts)):
            total += 1
            if row["score"]:
                matches.append(row["key"])
            if leads and row["alias"]:
                alias = row["alias"]
                if alias.startswith("raw:"):
                    alias = posting_url_alias(alias[4:])
                if alias.startswith("http://"):
                    alias = posting_url_alias("https://" + alias[7:])
                if not leads.pop(alias, None) and mirrored and row["company"].casefold() in employers:
                    position = _posting_key(row["company"], row["url"])
                    leads.pop(mirrored.get(position), None)
    return total, matches


def _ranked_ids(conn, query, aliases, leads, version):
    """Reuse the ID ordering for tabs and pagination. Cache no job content.

    The WAL changes even when the main DB hasn't checkpointed. Also bound
    staleness for time-based expiry without a corresponding database write.
    """
    db = config.DB_PATH
    key = (query.raw, version, _stamp(db), _stamp(db.with_name(db.name + "-wal")),
           _stamp(config.ROOT / "private/company-review/search-leads.jsonl"))
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _JOB_CACHE.get(key)
        if cached and now < cached[0]:
            _JOB_CACHE.move_to_end(key)
            _, result, duplicates = cached
            for link in duplicates:
                leads.pop(link, None)
            return result
    before = set(leads)
    result = _job_index(conn, query, aliases, leads)
    with _CACHE_LOCK:
        _JOB_CACHE[key] = (now + 60, result, before.difference(leads))
        if len(_JOB_CACHE) > 6:
            _JOB_CACHE.popitem(last=False)
    return result


def _job(conn, key, query):
    table = "jobs" if key > 0 else "market_catalog"
    fields = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    include = sorted(fields.intersection({"fingerprint", "company", "title", "location", "source", "url",
                                          "description", "workplace_type", "employment_type", "last_seen"}))
    job = dict(conn.execute(f"SELECT {','.join(include)} FROM {table} WHERE id=?", (abs(key),)).fetchone())
    summary = " · ".join(dict.fromkeys(_clean(job.get(k)) for k in (
        "location", "workplace_type", "employment_type") if job.get(k)))
    if query.terms and job.get("description") and any(
            check(job["description"].casefold()) for check in query.matches):
        summary += (" · " if summary else "") + query.excerpt(job["description"])
    source = _text(job["source"]).partition(":")[0].lower()
    provider, publisher_link = market._PUBLISHERS.get(source, (source.title(), ""))
    date = _text(job.get("last_seen"))[:10]
    reference = provider + (" · Last seen " + date if date else "")
    fp = job.get("fingerprint")
    href = "/jobs?view=all&job=" + quote(catalog._catalog_id(fp), safe="") if fp else "/jobs?view=all"
    return _item("jobs", job["title"], "Job · " + job["company"], summary, _employer_url(job["source"], job["url"]),
                 "View job", href, reference, links=[publisher_link])


def _page_results(src, query, aliases):
    """Only keep offsets. Rendering a site snippet is deferred to the selected page."""
    for offset, row in _read_lines(src):
        url = _url(row.get("url"))
        title = _clean(row.get("title"))
        company = _clean(row.get("company"))
        text = _text(row.get("text"))
        if not url or not (company or title):
            continue
        summary = " ".join([company, aliases.get(company.casefold(), ""), url])
        yield query.rank(title, summary, text), offset


def _page_item(src, offset, query):
    src.seek(offset)
    row = json.loads(src.readline())
    company = _clean(row.get("company"))
    return _item("pages", _clean(row.get("title")) or company, "Page match · " + company,
                 query.excerpt(row.get("text")), row.get("url"), reference=_text(row.get("checked_at"))[:10])


def _slice(counts, start, kind):
    """Mix top results from each category before continuing in group order."""
    if kind != "all":
        return [(kind, i) for i in range(start, min(start + LIMIT, counts[kind]))]
    preview = {"jobs": 14, "leads": 6, "companies": 3, "boards": 2,
               "pages": 2, "register": 2, "portals": 1}
    blocks = [(k, 0, min(counts[k], n)) for k, n in preview.items()]
    blocks += [(k, min(preview.get(k, 0), counts[k]), counts[k]) for k in GROUPS if k != "all"]
    slots = []
    for group, begin, end in blocks:
        skip = min(start, end - begin)
        start -= skip
        begin += skip
        slots.extend((group, i) for i in range(begin, min(end, begin + LIMIT - len(slots))))
        if len(slots) == LIMIT:
            break
    return slots


def search(q="", kind="all", offset=0):
    """Search all groups with filter counts computed before applying the selected tab."""
    if config.hosted():
        raise RuntimeError("Search is available in the local workspace only.")
    if kind not in GROUPS:
        raise ValueError("Choose a search group.")
    query = _Query(q)
    version = _reference_version()
    aliases, references = _references(version)
    snapshot = _stamp(config.ROOT / "private/company-review/search-leads.jsonl")
    leads = _lead_cards(snapshot).copy()
    totals = dict.fromkeys(GROUPS, 0)
    rows = defaultdict(list)
    with _open() as conn, _review_file("search-pages.jsonl") as pages:
        job_ids = ()
        if conn is not None:
            try:
                totals["jobs"], job_ids = _ranked_ids(conn, query, aliases, leads, version)
            except sqlite3.Error:
                pass
        for source in (references, leads.values()):
            for row in source:
                group = row["kind"]
                totals[group] += 1
                summary = " ".join([row["category"], row["reference"], row["url"], *row["links"]])
                if group in ("leads", "boards", "companies"):
                    company = row["category"].partition(" · ")[2] if group == "leads" else row["name"]
                    summary += " " + aliases.get(company.casefold(), "")
                rank = query.rank(row["name"], summary, row["note"])
                if rank:
                    rows[group].append((rank, row))
        for rank, position in _page_results(pages, query, aliases):
            totals["pages"] += 1
            if rank:
                rows["pages"].append((rank, position))

        categories = {k: len(rows[k]) for k in GROUPS}
        categories["jobs"] = len(job_ids)
        categories["all"] = sum(categories.values())
        totals["all"] = sum(totals.values())
        count = categories[kind]
        offset = min(max(0, int(offset)), max(0, count - 1))
        offset -= offset % LIMIT
        for choices in rows.values():
            choices.sort(key=lambda value: -value[0])
        items = []
        for group, i in _slice(categories, offset, kind):
            if group == "jobs":
                items.append(_job(conn, job_ids[i], query))
            elif group == "pages":
                items.append(_page_item(pages, rows[group][i][1], query))
            else:
                items.append(rows[group][i][1])
    return dict(items=items, total=totals[kind], count=count, offset=offset,
                limit=LIMIT, groups=GROUPS, categories=categories)
