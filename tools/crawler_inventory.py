"""Join the original employer register to local observations without fetching pages.

Run with python -m tools.crawler_inventory. Queue entries are public pages
for further review, not permission to skip DNS, robots or redirect checks.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
import time
from urllib.parse import unquote, urlsplit

from jobfinder import config, page_index, source_watch as watch
from jobfinder.discover.base import canonical_job_url
from jobfinder.employer_jobs import PILOT_FILE
from tools import review_company_sources as review

_LIMITED = re.compile(r"robots|401|403|429|rate limited|restricted|public addresses", re.I)
_PRIVATE = re.compile(r"(?i)@|(?:^|[?&])(?:access_token|token|auth|code|secret|password|session|"
                      r"signature|key|api_key|email|phone|contact|x-amz-signature)=")
_NON_LISTING = re.compile(
    r"(?:^|/)(?:cookie(?:settings|s)?|(?:data-)?privacy|emailpersonalinfo|account|sign[-_]?in|"
    r"sign[-_]?up|log[-_]?in|log[-_]?out|contact|subscribe|unsubscribe|register|terms|consent|"
    r"apply|auth|profile|(?:forgot-|reset-)?password)(?:$|[/._-])", re.I)


def _csv(path):
    if not path.is_file():
        return
    with path.open(encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def _jsonl(path):
    if path.is_file():
        with path.open(encoding="utf8") as f:
            for line in f:
                if line.strip():
                    row = json.loads(line)
                    if isinstance(row, dict):
                        yield row


def _public(url):
    """Require an absolute public HTTPS URL. DNS is checked again by the crawler."""
    try:
        review.pages._host(url)
        return bool(review._safe_url(url, url) and not _PRIVATE.search(unquote(url))
                    and not watch._manual(url))
    except (TypeError, ValueError):
        return False


def _joined(values):
    return " | ".join(dict.fromkeys(v for v in values if v))


def _cooldowns(live):
    hosts = set()
    for record in live.values():
        for step in record["trail"]:
            if _LIMITED.search(step["state"]):
                try:
                    if "429" in step["state"] or watch._cooldown(record):
                        hosts.add(urlsplit(step["url"]).hostname)
                except (KeyError, ValueError, TypeError):
                    hosts.add(urlsplit(record["seed"]).hostname)
    return hosts


def _timestamp(value):
    try:
        timestamp = datetime.fromisoformat(value)
        return timestamp.timestamp() if timestamp.tzinfo else 0
    except (ValueError, TypeError, OSError, OverflowError):
        return 0


def _rendered(folder, owners, now):
    leads, verified, last = defaultdict(set), defaultdict(set), defaultdict(str)
    for filename, target in (("rendered-leads.jsonl", leads), ("verified-jobs.jsonl", verified)):
        for row in _jsonl(folder / filename):
            stamp = row.get("checked_at")
            if not -300 <= now - _timestamp(stamp) < 86400:
                continue
            key = canonical_job_url(row.get("url"))
            if not key:
                continue
            if target is verified:
                labels = row.get("employer_labels") if row.get("rendered") is True else None
                if not isinstance(labels, list):
                    continue
            else:
                labels = [row.get("company")]
                source = row.get("source_url", "")
                if not isinstance(source, str) or owners.get(source.rstrip("/")) != set(labels):
                    continue
            for name in labels:
                if isinstance(name, str):
                    target[name].add(key)
                    if _timestamp(stamp) > _timestamp(last[name]):
                        last[name] = stamp
    return leads, verified, last


def _candidates(name, flags, seed, record, folder, blocked, now):
    if flags or name == "Modis (Global)":
        return [], "Identity review"
    if not _public(seed):
        return [], "Manual or unsafe seed"
    if not record:
        return [], "No watcher receipt"
    if record.get("deferred") or urlsplit(seed).hostname in blocked:
        if any("public addresses" in p["state"] for p in record["trail"]):
            return [], "Public address validation failed"
        return [], "Access cooldown"
    if review.board(seed):
        return [], "ATS handoff"
    if _NON_LISTING.search(unquote(urlsplit(seed).path)):
        return [], "Non-listing page"
    if not -300 <= now - _timestamp(record.get("checked_at")) < 86400:
        return [], "Stale or undated receipt"
    matches = []
    reason = "No readable page"
    for step in record["trail"]:
        if step["state"] != "Read":
            continue
        url = step["url"]
        if (not _public(url) or not review.related(seed, url) or review.board(url)
                or urlsplit(url).hostname in blocked or _NON_LISTING.search(unquote(urlsplit(url).path))):
            reason = "Page or destination needs review"
            continue
        filename = sha256(url.encode()).hexdigest() + ".html.gz"
        path = folder / "live-pages" / filename
        if step.get("file") != filename or not path.is_file():
            reason = "Capture missing or mismatched"
            continue
        if not -300 <= now - path.stat().st_mtime < 86400:
            reason = "Stale capture"
            continue
        matches.append(url)
    return matches, reason


def build():
    """Return the current inventory and eligible captures. Without a pilot, all labels are considered."""
    if config.hosted():
        raise RuntimeError("Crawler inventory is local only.")
    now = time.time()
    folder = watch.root()
    private = folder.parent
    companies = review.sources()
    register = {r["company"]: r for r in companies}
    pilot = {r["Company"] for r in _csv(private / PILOT_FILE) if r["Review step"].startswith("Compare")}
    if (not register or len(register) != len(companies) or not pilot.issubset(register)
            or ((private / PILOT_FILE).exists() and not pilot)):
        raise ValueError("Check the company register and the pilot company labels")
    inventory = watch.inventory()
    live = {r["seed"]: r for r in watch.records(folder / "live.jsonl")}
    blocked = _cooldowns(live)
    seeds = defaultdict(dict)
    owners = defaultdict(set)
    for seed, labels in inventory.items():
        for company, kind, _ in labels:
            if company not in register or kind == "portal":
                continue
            seeds[company][seed] = kind
            owners[seed.rstrip("/")].add(company)
            for step in live.get(seed, {}).get("trail", []):
                if step.get("file"):
                    owners[step["url"].rstrip("/")].add(company)
    reviewed = {r["company"]: r for r in _jsonl(folder / "companies.jsonl")}
    boards = {t["id"]: t for t in watch._read(private / "coverage.json").get("targets", [])}
    checks = {r["company"]: r for r in _csv(private / "page-verification.csv")}
    openings_file = private / "employer-openings.csv"
    openings = {r["Company"]: r for r in _csv(openings_file)}
    snapshot = (datetime.fromtimestamp(openings_file.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
                if openings_file.is_file() else "")
    rendered, verified, rendered_at = _rendered(folder, owners, now)
    pages = {r["url"] for r in _jsonl(folder / "search-pages.jsonl")}
    leads = Counter(r["source_url"] for r in _jsonl(folder / "search-leads.jsonl"))
    queue, rows = {}, []
    for name, source in register.items():
        flags = source["review_flags"]
        supplied = review.supplied(source)
        added = [url for url in seeds[name] if url not in supplied]
        checks_for_name = checks.get(name, {})
        opening = openings.get(name, {})
        targets = list(dict.fromkeys(reviewed.get(name, {}).get("targets", [])))
        board_info = [boards[k] for k in targets if k in boards]
        observed, captures, notes, queued = [], set(), [], set()
        for seed, kind in seeds[name].items():
            record = live.get(seed)
            if record:
                observed.append(record)
                captures.update(p["url"] for p in record["trail"] if p.get("file"))
            if name in pilot:
                continue
            urls, reason = _candidates(name, flags, seed, record, folder, blocked, now)
            if not urls:
                notes.append(reason)
            for url in urls:
                key = url.rstrip("/")
                if owners[key] != {name} or owners[seed.rstrip("/")] != {name}:
                    notes.append("Shared destination")
                    continue
                queued.add(key)
                item = dict(company=name, url=url, seed=seed, kind=kind, cohort="remaining",
                            file=sha256(url.encode()).hexdigest() + ".html.gz",
                            checked_at=record["checked_at"], state="Read")
                if key not in queue or item["checked_at"] > queue[key]["checked_at"]:
                    queue[key] = item
        disposition = ("Pilot" if name in pilot else "Queued" if queued else "Held")
        rows.append(dict(
            company=name, cohort="pilot" if name in pilot else "remaining", disposition=disposition,
            queued_pages=len(queued), reason=("" if disposition != "Held" else
                                             _joined(notes) or "No listed destination"),
            supplied_urls=_joined(u for u in supplied if _public(u)),
            reviewed_alternatives=_joined(u for u in added if _public(u)), identity_flags=flags,
            supplied_count=len(supplied), alternate_count=len(added), observed_seeds=len(observed),
            watcher_state=_joined(page_index.result(r["trail"]) for r in observed),
            watcher_detail=_joined(p["state"] for r in observed for p in r["trail"]),
            last_check_utc=max((r["checked_at"] for r in observed), default=""),
            deferred_seeds=sum(bool(r.get("deferred")) for r in observed),
            read_pages=len(captures), indexed_pages=len(captures & pages),
            posting_links=sum(leads[url] for url in captures),
            rendered_leads_24h=len(rendered[name]), rendered_verified_24h=len(verified[name]),
            rendered_check_utc=rendered_at[name],
            verification=checks_for_name.get("state", "Not in verification report"),
            details_checked=checks_for_name.get("checked", ""), verified_openings=checks_for_name.get("verified", ""),
            verification_utc=checks_for_name.get("checked_at", ""),
            board_ids=_joined(targets), board_states=_joined(
                f"{key}={boards.get(key, {}).get('state', 'no receipt')}" for key in targets),
            board_jobs=sum(t["jobs"] for t in board_info) if board_info else "",
            board_india=sum(t["india"] for t in board_info) if board_info else "",
            board_check_utc=max((t.get("checked_at") or "" for t in board_info), default=""),
            openings_24h_snapshot=opening.get("Jobs seen in 24h", ""),
            last_seen_utc=opening.get("Last seen UTC", ""), openings_file_utc=snapshot))
    connected = {r["company"] for r in rows if r["board_ids"]}
    ordered = sorted(queue.values(), key=lambda r: (
        r["company"] in connected, not bool(review._CAREER.search(r["url"])),
        r["kind"] != "careers_link", r["company"].casefold(), r["url"]))
    return rows, ordered


def write_report():
    """Refresh the two local files and return the same (inventory, queue) as build()."""
    rows, queue = build()
    private = watch.root().parent
    private.mkdir(exist_ok=True)
    with (private / "crawler-inventory.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows({k: page_index._cell(v) for k, v in row.items()} for row in rows)
    with (private / "crawler-remaining.jsonl").open("w", encoding="utf8") as f:
        for item in queue:
            print(json.dumps(item, ensure_ascii=False), file=f)
    return rows, queue


def main():
    rows, queue = write_report()
    print(len(rows), "companies", dict(Counter(r["disposition"] for r in rows)), len(queue), "queue pages")


if __name__ == "__main__":
    main()
