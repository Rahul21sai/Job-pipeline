"""Turn recently verified individual job pages into time-limited job records."""
from datetime import datetime, time, timedelta, timezone
import json
from .base import JobPosting, canonical_job_url, dedupe
from . import crawl_pages, listing_leads
from .. import config


def deadline(value):
    """Exclusive cutoff. Only a date without a time gets the whole UTC day."""
    stamp = datetime.fromisoformat(value)
    if len(value) == 10:
        return datetime.combine(stamp.date() + timedelta(days=1), time.min, timezone.utc)
    if stamp.tzinfo is None:
        raise ValueError("An exact application deadline needs a timezone.")
    return stamp.astimezone(timezone.utc)


def current_receipts(root, *, required=False):
    """Use the same evidence, URL and time checks for ingestion and display."""
    path = root / "verified-jobs.jsonl"
    if not required and not path.is_file():
        return {}
    now = datetime.now(timezone.utc)
    latest = {}
    with path.open(encoding="utf8") as stream:
        for line in stream:
            try:
                row = json.loads(line)
                source, raw = row["source_url"], row["url"]
                if (not isinstance(raw, str) or not raw.startswith("https://")
                        or row["evidence"] not in ("JobPosting", "Role and application control")
                        or listing_leads._href(source, crawl_pages._host(source), raw) != raw
                        or not isinstance(row.get("location") or "", str)
                        or not row["title"].strip() or not row["company"].strip()):
                    continue
                link = canonical_job_url(raw)
                checked = datetime.fromisoformat(row["checked_at"])
                if checked.tzinfo is None or checked > now + timedelta(minutes=5):
                    continue
                if link in latest and latest[link][0] > checked:
                    continue
                expiry = checked + timedelta(hours=24)
                if row.get("valid_through"):
                    expiry = min(expiry, deadline(row["valid_through"]))
                if row.get("posted_at"):
                    posted = datetime.fromisoformat(row["posted_at"])
                    if posted.date() > now.date():
                        continue
                latest[link] = checked, row, expiry
            except (TypeError, KeyError, ValueError, OverflowError, AttributeError, RecursionError):
                continue
    return {link: (row, expiry) for link, (_, row, expiry) in latest.items() if expiry > now}


def read_verified():
    root = config.ROOT / "private" / "company-review"
    if config.hosted() or config.DB_PATH != config.ROOT / "data" / "jobfinder.db":
        return []
    jobs = []
    for link, (row, expiry) in current_receipts(root, required=True).items():
        body = row.get("description") or ""
        location = row.get("location") or ""
        if not isinstance(body, str) or not isinstance(location, str):
            continue
        jobs.append(JobPosting(source="page:verified", company=row["company"].strip(),
                               title=row["title"].strip(), url=link, location=location.strip(),
                               description=body.strip(), description_is_summary=len(body.strip()) < 350,
                               posted_at=row.get("posted_at") or "", board_posting_id=link,
                               source_expires_at=int(expiry.timestamp())))
    return dedupe(jobs)
