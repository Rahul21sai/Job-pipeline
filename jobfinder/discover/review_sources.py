"""Review a local CSV of permitted Keka, Zoho Recruit and Workable job observations.

No provider requests or scheduled work. Preview is read-only. --commit adds only
new, unambiguous evidence to the existing private research inbox.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import parse_qsl, urlsplit

from .. import config, database, eligibility, private_pack, store
from ..profile import load_profile
from .base import JobPosting

# A candidate board is an identity constraint for a manual export. It does not
# establish permission to poll the site or eligibility for a particular opening.
BOARDS = {
    "https://metaplore.keka.com/careers": "Metaplore Solutions",
    "https://ihl.keka.com/careers": "India Health Link Pvt Ltd",
    "https://comprinno.keka.com/careers": "Comprinno Technologies Pvt.Ltd",
    "https://popclub.keka.com/careers": "Poptech Growth Private Limited",
    "https://increff.zohorecruit.com/jobs/Careers": "Increff",
    "https://auxoai.zohorecruit.com/jobs/Careers": "AuxoAI Engineering Pvt. Ltd.",
    "https://celworld.zohorecruit.com/jobs/Careers": "Community Empowerment Lab",
    "https://apply.workable.com/mercari-india": "Mercari, Inc. (India)",
    "https://apply.workable.com/prox-works": "Proximity Works",
    "https://apply.workable.com/updraft": "Updraft",
    "https://apply.workable.com/ai-accountant": "AI Accountant",
}
HEADER = (
    "company,title,location,official_url,source_seen_at,posting_id,application_url,requirements"
)
_REQUIRED = set(HEADER.split(",")[:5])
_PATTERNS = {
    "keka": r"/jobdetails/([0-9]{1,25})/?",
    "zohorecruit": r"/([0-9]{1,25})(?:/[A-Za-z0-9_-]{1,250})?/?",
    "workable": r"/j/([A-Z0-9]{6,40})(?:/apply)?/?",
}


def _identity(url):
    if not url or len(url) > 2048 or re.search(r"[\s\\#\x00-\x1f]", url):
        raise ValueError
    parsed = urlsplit(url)
    if parsed.scheme != "https" or any(
        k.lower() != "source" and not k.lower().startswith("utm_")
        for k, _ in parse_qsl(parsed.query, keep_blank_values=True)
    ):
        raise ValueError
    clean = "https://" + parsed.netloc.lower() + parsed.path
    for board in BOARDS:
        if clean.startswith(board + "/"):
            provider = urlsplit(board).hostname.split(".")[-2]
            match = re.fullmatch(_PATTERNS[provider], clean[len(board) :])
            if match:
                return (board, match[1]), clean
    raise ValueError


def _normalize(row, now):
    key, url = _identity(row["official_url"])
    board, posting_id = key
    company = BOARDS[board]
    if " ".join(row["company"].split()).casefold() != company.casefold():
        raise ValueError
    if row.get("posting_id") and row["posting_id"] != posting_id:
        raise ValueError
    if row.get("application_url") and _identity(row["application_url"])[0] != key:
        raise ValueError
    result = dict(
        official_url=url,
        posting_id=posting_id,
        company=company,
        source_seen_at=private_pack.seen_time(row["source_seen_at"]),
    )
    seen = result["source_seen_at"]
    if seen > now.astimezone(timezone.utc).isoformat(timespec="microseconds"):
        raise ValueError
    for field, limit in (("title", 420), ("location", 300), ("requirements", 3000)):
        value = private_pack.text(row.get(field), limit)
        if (field != "requirements" and not value) or value.startswith(("=", "@", "+", "-")):
            raise ValueError
        if "@" in value or "://" in value:
            raise ValueError
        result[field] = value
    return key, result


def _prior(conn, keys):
    """Reduce known public posting URLs to provider, employer tenant and posting ID."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    sources = {
        "jobs": "SELECT url, company, title, first_seen FROM jobs",
        "market_catalog": "SELECT url, company, title, first_seen FROM market_catalog",
        "vacancy_source_history": "SELECT url, company, '', first_seen FROM vacancy_source_history",
        "private_opening_evidence": """SELECT s.url, e.company, e.title, NULL
            FROM private_opening_evidence e JOIN research_signals s ON s.id=e.signal_id""",
    }
    # A previously reviewed social lead should never confer its reviewed flag
    # on new opening evidence. Count the URL as known and leave it untouched.
    sources["research_signals"] = "SELECT url, company, '', NULL FROM research_signals"
    seen, detections = defaultdict(set), {}
    for name, sql in sources.items():
        if name not in tables:
            continue
        for url, company, title, first_seen in conn.execute(sql):
            try:
                key, _ = _identity(url)
            except ValueError:
                continue
            if key in keys:
                seen[key].add((company.casefold(), title.casefold()))
                if first_seen:
                    try:
                        stamp = private_pack.seen_time(first_seen)
                    except ValueError:
                        continue
                    if len(stamp) > 10:
                        detections[key] = min(stamp, detections.get(key, stamp))
    return seen, detections


def review(data, path, *, commit=False, now=None):
    """Return per-record dispositions and a conservative incremental profile estimate."""
    if database.hosted():
        raise ValueError("Use a local workspace.")
    now = now or datetime.now(timezone.utc)
    if len(data) > private_pack.MAX_MEMBER:
        raise ValueError("CSV exceeds limit.")
    parsed = private_pack.rows(data, "review.csv", _REQUIRED)
    if not 1 <= len(parsed) <= 500 or set(parsed[0][1]).difference(HEADER.split(",")):
        raise ValueError("Check header and row count.")

    profile = load_profile()
    decisions = {}
    groups = defaultdict(list)
    for number, row in parsed:
        try:
            key, entry = _normalize(row, now)
        except ValueError:
            decisions[number] = {
                "status": "held",
                "reason": "Check board, identity, fields and date.",
            }
            continue
        groups[key].append((number, entry))

    if commit:
        session = store.session(path)
    elif Path(path).exists():
        session = closing(database.connect(path, read_only=True))
    else:
        session = closing(sqlite3.connect(":memory:"))
    ready = []
    with session as conn:
        conn.execute("BEGIN IMMEDIATE" if commit else "BEGIN")
        prior, detections = _prior(conn, groups)
        for key, records in groups.items():
            number, item = max(records, key=lambda e: e[1]["source_seen_at"])
            company, title = item["company"], item["title"]
            if len(
                {
                    (r["title"].casefold(), r["location"].casefold(), r["requirements"])
                    for _, r in records
                }
            ) > 1 or any(
                (old and old != company.casefold()) or (role and role != title.casefold())
                for old, role in prior.get(key, ())
            ):
                for line, _ in records:
                    decisions[line] = {"status": "held", "reason": "Conflicting posting details."}
                continue
            for line, _ in records:
                if line != number:
                    decisions[line] = {"status": "duplicate", "retained_row": number}
            decision = {
                "status": "known" if key in prior else "new",
                "company": company,
                "title": title,
                "location": item["location"],
                "url": item["official_url"],
                "posting_id": key[1],
                "source_seen_at": item["source_seen_at"],
            }
            decisions[number] = decision
            if key in prior:
                first = min(r["source_seen_at"] for _, r in records)
                if key in detections and len(first) > 10:
                    delta = datetime.fromisoformat(detections[key]) - datetime.fromisoformat(first)
                    decision["pilot_lead_seconds"] = int(delta.total_seconds())
                continue
            job = JobPosting(
                source="manual",
                company=company,
                title=title,
                location=item["location"],
                description=item["requirements"],
            )
            verdict = eligibility.assess(
                job, profile, config.ELIGIBILITY, today=now.date().isoformat()
            )
            decision["profile_check"] = verdict.bucket
            item["eligibility_review"] = (
                "Manual source pilot. Recheck employer and current eligibility."
            )
            ready.append((number, item))
        if commit and ready:
            result = private_pack.opening_rows(conn, ready)
            if result["added"] != len(ready):
                raise ValueError("Import changed during review.")
    counts = Counter(record["status"] for record in decisions.values())
    return {
        "mode": "commit" if commit else "preview",
        "added": len(ready) if commit else 0,
        "counts": {k: counts[k] for k in ("new", "known", "duplicate", "held")},
        "new_passing_profile_only": sum(
            r.get("profile_check") == "eligible" for r in decisions.values()
        ),
        "verification": "Recheck each employer posting. No live checks, alerts or applications.",
        "records": [dict(row=i, **decisions[i]) for i in sorted(decisions)],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--list", action="store_true", help="Show the candidate board directory.")
    inputs.add_argument("--template", action="store_true", help="Print the CSV header.")
    inputs.add_argument("file", nargs="?", type=Path, help="Private UTF-8 CSV to review.")
    parser.add_argument("--db", type=Path, default=config.DB_PATH, help="Local ledger to compare.")
    parser.add_argument("--commit", action="store_true", help="Save new research evidence locally.")
    args = parser.parse_args(argv)
    if args.commit and args.file is None:
        parser.error("A CSV is required to import.")
    if args.template:
        print(HEADER)
        return 0
    if args.list:
        print(json.dumps(BOARDS, indent=2))
        return 0
    try:
        with args.file.open("rb") as source:
            result = review(source.read(private_pack.MAX_MEMBER + 1), args.db, commit=args.commit)
    except (ValueError, OSError, sqlite3.Error):
        parser.error(
            "Check local mode, database, preferences and CSV fields. See docs/source-pilot.md."
        )
    print(json.dumps(result, indent=2))
    return 1 if result["counts"]["held"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
