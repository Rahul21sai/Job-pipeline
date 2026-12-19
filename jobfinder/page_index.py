"""Build a searchable, local snapshot of public hiring pages and unverified links."""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
import gzip
from html.parser import HTMLParser
import json
import re
import time

from . import market
from .discover.base import canonical_job_url
from .source_watch import _manual, _stamp, _write, inventory, records, root
from tools.review_company_sources import _safe_url


_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.\w+\b")
_PHONE = re.compile(r"(?<!\w)\+?(?:\d[\s()\-\.]*){9,15}(?!\w)")


def clean(raw):
    text = " ".join(str(raw or "").split())
    return _PHONE.sub(" ", _EMAIL.sub(" ", text)).strip()


class Visible(HTMLParser):
    skip = {"script", "style", "svg", "template", "noscript", "iframe", "canvas"}

    def __init__(self):
        super().__init__()
        self.excluded = []
        self.headline = False
        self.title = []
        self.body = []
        self.chars = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.skip:
            self.excluded.append(tag)
        elif tag == "title" and not self.excluded:
            self.headline = True

    def handle_endtag(self, tag):
        if self.excluded and self.excluded[-1] == tag:
            self.excluded.pop()
        if tag == "title":
            self.headline = False

    def handle_data(self, data):
        if not self.excluded and data.strip() and self.chars < 150_000:
            self.chars += len(data)
            (self.title if self.headline else self.body).append(data)


def visible(html):
    parser = Visible()
    parser.feed(html)
    parser.close()
    return clean(" ".join(parser.title))[:200], clean(" ".join(parser.body))[:120_000]


def result(trail):
    if any(p.get("file") for p in trail):
        return "read"
    if any(p["state"] == "Board link" for p in trail):
        return "board"
    if any(p["state"] in ("Manual access", "Restricted or malformed link") for p in trail):
        return "manual"
    if any(any(term in p["state"] for term in ("Robots", "403", "401", "Rate limited"))
           for p in trail):
        return "restricted"
    return "unavailable"


def _safe_link(link):
    return (isinstance(link, str) and not _EMAIL.search(link) and "%40" not in link.lower()
            and _safe_url(link, link) and market.public_link(link))


def _cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def publish(stop=None):
    from .discover.listing_leads import extract

    base = root()
    seeds = inventory()
    connected = set()
    if (base / "companies.jsonl").is_file():
        with (base / "companies.jsonl").open(encoding="utf8") as stream:
            connected = {r["company"] for r in map(json.loads, stream) if r["state"] == "Connected"}
    outcome = Counter()
    attempts = Counter()
    owners, page_info = defaultdict(set), {}
    receipts = []
    labels, read_labels, lead_labels = set(), set(), set()
    for row in records(base / "live.jsonl"):
        seed = row["seed"]
        if seed not in seeds:
            continue
        names = {name for name, _, _ in seeds[seed]}
        companies = {name for name, kind, _ in seeds[seed] if kind not in ("portal", "startup")}
        labels.update(companies)
        if _manual(seed):
            attempts["manual"] += 1
            row["trail"] = [{"state": "Manual access", "url": seed}]
        elif row.get("deferred"):
            attempts["deferred"] += 1
        else:
            attempts["checked"] += 1
        state = result(row["trail"])
        outcome[state] += 1
        if state == "read":
            read_labels.update(companies)
        urls = []
        for page in row["trail"]:
            if not re.fullmatch("[a-f0-9]{64}[.]html[.]gz", page.get("file", "")):
                continue
            if _manual(page["url"]) or not _safe_link(page["url"]):
                continue
            owners[page["url"]].update(names)
            page_info[page["url"]] = (page["file"], row["checked_at"])
            urls.append(page["url"])
        receipts.append(dict(names=" | ".join(sorted(names)), seed=seed, state=state, checked_at=row["checked_at"],
                             detail=" | ".join(dict.fromkeys(p["state"] for p in row["trail"])),
                             deferred=bool(row.get("deferred")), urls=urls))

    seen = set()
    searchable = set()
    discovered = Counter()
    indexed = errors = 0
    leads_out = base / "search-leads.jsonl"
    pages_out = base / "search-pages.jsonl"
    with (leads_out.with_suffix(".tmp")).open("w", encoding="utf8") as leads, (
            pages_out.with_suffix(".tmp")).open("w", encoding="utf8") as pages:
        for url, (file, checked) in sorted(page_info.items()):
            if stop and stop.is_set():
                return None
            owner = " / ".join(sorted(owners[url]))
            try:
                with gzip.open(base / "live-pages" / file, "rt", encoding="utf8") as stream:
                    html = stream.read(2 * 1024 * 1024)
                title, text = visible(html)
            except (OSError, ValueError, EOFError, AssertionError, RecursionError):
                errors += 1
                continue
            if text:
                searchable.add(url)
                print(json.dumps(dict(company=owner, url=url, title=title or owner, text=text,
                                      checked_at=checked), ensure_ascii=False), file=pages)
                indexed += 1
            try:
                found = extract(html, url)
            except (ValueError, KeyError, TypeError, AttributeError, AssertionError, RecursionError, OverflowError):
                errors += 1
                continue
            for lead in found[:300]:
                link, title = lead.get("url"), clean(lead.get("title"))
                if not title or not _safe_link(link):
                    continue
                key = canonical_job_url(link)
                if not key or key in seen:
                    continue
                seen.add(key)
                discovered[url] += 1
                lead_labels.update(owners[url])
                print(json.dumps(dict(company=owner, title=title[:240], url=link,
                                      location=clean(lead.get("location"))[:200], source_url=url,
                                      kind=lead.get("kind", "link"), checked_at=checked),
                                 ensure_ascii=False), file=leads)

    export = base.parent / "all-source-checks.csv"
    with export.with_suffix(".tmp").open("w", encoding="utf-8-sig", newline="") as stream:
        fields = ["names", "seed", "state", "checked_at", "detail", "deferred", "pages", "posting_links"]
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in receipts:
            urls = row.pop("urls")
            row.update(pages=len(searchable.intersection(urls)), posting_links=sum(discovered[u] for u in set(urls)))
            writer.writerow({key: _cell(v) for key, v in row.items()})
    if len(receipts) != len(seeds) or not receipts or {r["seed"] for r in receipts} != set(seeds):
        raise ValueError("Incomplete link review. Keep the previous search index.")
    searchable_labels = {name for u in searchable for name in owners[u] if name in labels}
    for path in (pages_out, leads_out, export):
        # Windows can deny atomic replacement during a simultaneous read.
        # Give active searches time to finish without repeating a network pass.
        for attempt in range(61):
            try:
                path.with_suffix(".tmp").replace(path)
                break
            except PermissionError:
                if attempt == 60:
                    raise
                if stop and stop.is_set():
                    return None
                time.sleep(0.5)
    report = dict(state="complete", finished_at=_stamp(), total=len(receipts), results=dict(outcome),
                  attempts=dict(attempts),
                  companies=len(labels), connected=len(labels & connected), read_companies=len(read_labels),
                  additional_read=len(read_labels - connected), additional_searchable=len(searchable_labels - connected),
                  additional_leads=len((lead_labels & labels) - connected),
                  leads=len(seen), pages=indexed, errors=errors)
    _write(base / "watch-report.json", report)
    return report
