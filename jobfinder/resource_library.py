"""Browse the original source register offline without putting leads in the jobs feed."""

from collections import Counter
import csv
import json
from pathlib import Path
import re
from urllib.parse import quote, urlsplit

from . import config, market, source_catalog
from .discover import adzuna, board_registry, careerjet, review_sources
from .workspace_ui import workspace


SECTIONS = {
    "portals": "Portals",
    "careers": "Careers pages",
    "companies": "Companies",
    "register": "References",
    "evidence": "Historical records",
    "workflows": "Workflows",
    "materials": "Source material",
}
PAGE_SIZE = 30
_PUBLIC_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def page():
    ui = Path(__file__).with_name("ui")
    markup = (ui / "resources.html").read_text(encoding="utf-8")
    return workspace(markup.replace("/* LOGIC */", (ui / "resources.js").read_text(encoding="utf-8")),
                     "resources")


def _csv(name):
    path = config.ROOT / "resources" / (name + ".csv")
    if path.is_file():
        with path.open(encoding="utf-8-sig", newline="") as source:
            yield from csv.DictReader(source)


def _item(name, category, note, url="", action="", href="", reference="", links=()):
    def safe(link):
        if not market.public_link(link) or not link.startswith("https://"):
            return ""
        host = urlsplit(link).netloc.lower()
        if not _PUBLIC_DOMAIN.fullmatch(host) or host.endswith((".internal", ".local", ".localhost", ".home.arpa")):
            return ""
        return link

    return dict(name=name, category=category, note=note, url=safe(url),
                action=action, href=href, reference=reference,
                links=[safe(link) for link in links if safe(link)])


def _portals():
    from .discover import extra_registry
    from .resource_feeds import portal_feeds
    feeds = {k: name for k, name, _ in portal_feeds()}
    for key, url in (("earlyapply", "https://earlyapply.site/"), ("clanx", "https://jobs.clanx.ai/"),
                     ("weworkremotely", "https://weworkremotely.com/"),
                     ("remoteok", "https://remoteok.com/"), ("remotive", "https://remotive.com/")):
        if key in feeds:
            frequency = "Every six hours" if key == "remotive" else "With each employer scan"
            yield _item(feeds[key], "Search feed", frequency + ". Verify remote eligibility on the posting.",
                        url, "Search listings", "/search?kind=jobs&q=" + quote(key))
    connected = {b.company: b.key for b in extra_registry.load()}
    yield _item("Unstop", "Search feed", "Software and AI engineering searches.",
                "https://unstop.com/jobs", "Check results", "/coverage")
    if not config.HIMALAYAS_ENABLED:
        yield _item("Himalayas", "Optional feed", "Set JF_HIMALAYAS_ENABLED=1 locally to enable.",
                    "https://himalayas.app/jobs/countries/india")
    else:
        yield _item("Himalayas", "Search feed", "Remote roles open to India or worldwide.",
                    "https://himalayas.app/jobs/countries/india", "Check results", "/coverage")
    for name, adapter, env in (("Adzuna", adzuna, "ADZUNA_APP_ID and ADZUNA_APP_KEY"),
                               ("Careerjet", careerjet, "CAREERJET_API_KEY")):
        enabled = adapter.configured()
        note = ("Included in scheduled discovery. Check its receipt in Sources." if enabled
                else f"Set {env} in your private .env to use this provider.")
        yield _item(name, "Configured API" if enabled else "Needs credentials", note,
                    action="View sources", href="/connections")
    for source in source_catalog.discovery_sources():
        if source["id"] == "himalayas":
            continue
        is_blr = source["id"] == "jobsinblr"
        if is_blr and "jobsinblr" in feeds:
            yield _item(source["name"], "Search feed", "Public software engineering listings. Experience varies by posting.",
                        source["url"], "Search listings", "/search?kind=jobs&q=jobsinblr")
            continue
        yield _item(source["name"], "Saved page" if is_blr else "Manual research",
                    source["how_to_use"], source["url"],
                    "Preview import" if is_blr else "Research inbox",
                    "/jobs/import" if is_blr else "/leads#signals", source["kind"])
    for url, name in review_sources.BOARDS.items():
        provider = urlsplit(url).hostname.split(".")[-2]
        if name in connected:
            yield _item(name, "Connected", "Included in employer collection.", url,
                        "Source health", "/coverage?q=" + quote(connected[name]), provider)
            continue
        yield _item(name, "CSV review", "Review a permitted export with the source pilot before importing.",
                    url, reference=provider)
    for name, url in (("GoGetJob", "https://gogetjob.fit/"),
                      ("Hiring Right Now", "https://hiringrightnow.com/"),
                      ("Rozgar Jobs", "https://www.rozgarjobs.in/")):
        yield _item(name, "Product reference", "Review the portal manually. No automatic collection.", url)


def _checks():
    path = config.ROOT / "private" / "career-links.jsonl"
    try:
        checks = {}
        with path.open(encoding="utf-8") as source:
            for line in source:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if (isinstance(row, dict)
                        and all(isinstance(row.get(k), str) for k in ("company", "url", "state"))
                        and isinstance(row.get("boards"), list)
                        and all(isinstance(item, str) for item in row["boards"])
                        and (row.get("checked_at") is None or isinstance(row["checked_at"], str))):
                    checks[row["company"], row["url"]] = row
        return checks
    except (OSError, UnicodeError):
        return {}


def _board_summary(target):
    state, count = target["state"], target["jobs"]
    if state in ("failed", "unchecked"):
        detail = "Check failed" if state == "failed" else "Awaiting first check"
    elif state == "empty":
        detail = "No matches in the last check"
    else:
        detail = f"{count:,} {'job' if count == 1 else 'jobs'}, {target['india']:,} in India"
        if state == "partial":
            detail += " (partial)"
    return f"{target['id']} — {detail}"


def _reviews():
    """Join the reviewed employer identities with the latest board and website receipts."""
    if config.hosted() or config.DB_PATH != config.ROOT / "data" / "jobfinder.db":
        return {}
    path = config.ROOT / "private" / "company-review" / "companies.jsonl"
    if not path.is_file():
        return {}
    from . import coverage, employer_jobs, source_watch
    targets = {t["id"]: t for t in coverage.status()["targets"] if t["state"] != "unsupported"}
    extras = {}
    for company, url, _ in source_watch.additional_sites():
        extras.setdefault(company, []).append(url)
    counts = employer_jobs.snapshot()[2]
    sites = {}
    snapshot = path.parent.parent / "all-source-checks.csv"
    if snapshot.is_file():
        try:
            with snapshot.open(encoding="utf-8-sig", newline="") as f:
                for receipt in csv.DictReader(f):
                    if receipt.get("seed") and receipt.get("state") == "read":
                        sites[receipt["seed"]] = receipt
        except (csv.Error, OSError, UnicodeError):
            pass
    result = {}
    try:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if (not isinstance(r, dict) or not isinstance(r.get("targets"), list)
                        or not all(isinstance(r.get(k), str) for k in
                                   ("company", "url", "checked_at", "note", "state"))):
                    continue
                active = [targets[key] for key in r["targets"] if isinstance(key, str) and key in targets]
                if active:
                    r["note"] = " · ".join(_board_summary(t) for t in active)
                    if r.get("review_flags"):
                        r["note"] += ". Check shared or alternate links separately."
                    r["filter"] = active[0]["id"] if len(active) == 1 else r["company"]
                elif r["state"] == "Connected":
                    r.update(state="Needs review", note="This employer feed is no longer active.")
                else:
                    pages = [sites[u] for u in (r["url"], *str(r.get("alternate_urls", "")).split("|"),
                                                *extras.get(r["company"], ()))
                             if u in sites and (sites[u].get("pages", "0") != "0"
                                                or sites[u].get("posting_links", "0") != "0")]
                    if pages:
                        links = any(p.get("posting_links", "0") != "0" for p in pages)
                        reason = ("A public page contains potential job links. Check the employer and posting."
                                  if links else "Website text is searchable. No direct feed is verified.")
                        if r.get("review_flags"):
                            reason += " Check shared or alternate domains before relying on this match."
                        r.update(state="Potential openings" if links else "Page indexed", note=reason,
                                 checked_at=max(p["checked_at"] for p in pages))
                r["additional"] = extras.get(r["company"], [])
                total = counts.get(r["company"], 0)
                if total:
                    r["note"] = f"{total:,} job links seen in the past 24 hours. " + r["note"]
                    if not active:
                        r["state"] = "Recent jobs"
                result[r["company"], r["url"]] = r
    except (OSError, UnicodeError):
        return {}
    return result


def _companies(careers):
    reviews = _reviews()
    checks = _checks() if careers and not reviews else {}
    configured = {f"{r.get('ats')}:{r.get('slug')}".lower()
                  for r in board_registry._entries(None, "verified")} if careers else set()
    for row in _csv("companies"):
        name, url = row["company"], row["lead_url"]
        kind = row["source_categories"]
        if careers and kind != "careers_link":
            continue
        review = reviews.get((name, url))
        check = review or checks.get((name, url), {})
        flags = row["review_flags"].replace("|", ", ").replace("_", " ")
        category = {"careers_link": "Careers page", "organization_link": "Website",
                    "board_link": "Board link"}.get(kind, "Research")
        note = "Confirm the employer and opening before applying."
        if flags:
            category = "Review identity"
            note = "Check the employer first. " + flags.capitalize() + "."
        if review:
            category, note = review["state"], review["note"]
        elif careers and not flags:
            category = "Unchecked"
            if check:
                state = check["state"]
                boards = check["boards"]
                if boards:
                    active = any(key.lower() in configured for key in boards)
                    category = "Connected" if active else "Board link"
                    note = ", ".join(boards)
                elif state == "No board link":
                    category = "Manual research"
                    note = "No supported board link found in the static page. Check it manually."
                elif state == "Review identity":
                    category = state
                else:
                    category = "Needs review"
                    note = state
        reference = row["aliases"].replace("|", " · ")
        if check.get("checked_at"):
            reference = "Link checked " + check["checked_at"][:10]
            if row["aliases"]:
                reference += " · " + row["aliases"].replace("|", " · ")
        linked = category == "Connected"
        href = "/coverage" + ("?q=" + quote(check["filter"]) if check.get("filter") else "")
        action = "Source health" if linked else "Search all sources"
        if not linked:
            href = "/search?q=" + quote(name)
        yield _item(name, category, note, url, action if linked or review else "",
                    href if linked or review else "", reference,
                    list(dict.fromkeys([*row["alternate_urls"].split("|"), *check.get("additional", [])])))


def register_sources():
    """Attach reviewed destinations without overwriting links in the supplied register."""
    resolved = {}
    for filename in ("agency_sites.json", "resource_employers.json"):
        path = config.ROOT / "data" / "targets" / filename
        if path.is_file():
            resolved.update(json.loads(path.read_text(encoding="utf-8-sig")))
    for row in _csv("resources"):
        if not row["url"] and row["resource"] in resolved:
            row["url"] = resolved[row["resource"]]
            row["evidence"] += " · Public site added during review"
        yield row


def _items(group):
    if group == "portals":
        yield from _portals()
    elif group in {"companies", "careers"}:
        yield from _companies(group == "careers")
    elif group == "register":
        for r in register_sources():
            yield _item(r["resource"], r["category"], r["use"], r["url"],
                        reference=" · ".join([r["source_ref"], r["workflow"], r["evidence"]]))
    elif group == "evidence":
        for r in _csv("historical-openings"):
            yield _item(r["company"], "Past opening", r["title"] + " · " + r["location"],
                        r["official_url"], "Research inbox", "/leads#signals",
                        r["source_seen_at"][:10] + " · " + r["requisition_or_posting_id"])
        for r in _csv("funding-signals"):
            yield _item(r["organization"], "Funding news", r["event_hint"], r["article_url"],
                        reference=r["publisher_date"] + " · " + r["publisher"])
        for r in _csv("board-checks"):
            yield _item(r["source"], "Past check", r["snapshot_status"], r["endpoint"],
                        reference=r["checked_at_utc"][:10] + " · " + r["provider"])
    elif group == "materials":
        for r in _csv("source-materials"):
            yield _item(r["material"], "Source material", r["scope"], reference=r["source_ref"])
    elif group == "workflows":
        for r in _csv("workflows"):
            yield _item(r["workflow"], r["area"], " ".join([r["trigger"], r["setup_or_proposal"],
                        r["result"], r["recovery"]]), reference=" · ".join(filter(None, [
                            r["id"], r["status"], r["related_ids"], r["code_path"], r["spec_section"]])))


def browse(group, q="", offset=0, category=""):
    items = list(_items(group))
    categories = Counter(item["category"] for item in items)
    query = q.strip()[:200].casefold()
    rows = [item for item in items if (not category or item["category"] == category)
            and (not query or query in " ".join(str(v) for v in item.values()).casefold())]
    offset = max(0, min(offset, max(0, len(rows) - 1)))
    offset -= offset % PAGE_SIZE
    return dict(groups=SECTIONS, categories=dict(sorted(categories.items())), total=len(items),
                count=len(rows), offset=offset, items=rows[offset:offset + PAGE_SIZE], limit=PAGE_SIZE)
