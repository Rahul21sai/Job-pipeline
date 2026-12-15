"""Build private source state from public registers on first local activation."""
import csv
import json

from tools import reconcile_sources
from tools.review_company_sources import sources
from . import config, coverage


def ensure_registry(base):
    """Resolve known board identities offline. Never replace an owner's existing review."""
    path = base / "companies.jsonl"
    if path.is_file() and path.stat().st_size:
        return
    targets = coverage.status()["targets"]
    rows = list(reconcile_sources.reconcile(sources(), [], targets))
    if not targets or not rows:
        raise ValueError("Employer targets and the public company register are required.")
    tmp = path.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf8") as file:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False), file=file)
    tmp.replace(path)


def ensure_baseline(base):
    """Snapshot the first complete index for the research tools and later cohort comparisons."""
    path = base.parent / "company-search-coverage.csv"
    if path.exists() and path.stat().st_size:
        return
    from .source_watch import additional_sites

    with (base.parent / "all-source-checks.csv").open(encoding="utf-8-sig", newline="") as f:
        receipts = {r["seed"]: r for r in csv.DictReader(f)}
    extras = {}
    for name, url, kind in additional_sites():
        if kind == "careers_link":
            extras.setdefault(name, []).append(url)
    result = []
    for row in reconcile_sources.read_lines(base / "companies.jsonl"):
        name = row["company"]
        urls = [row["url"], *row["alternate_urls"].split("|"), *extras.get(name, [])]
        evidence = [receipts[u] for u in dict.fromkeys(urls) if u in receipts]
        status = row["state"]
        if status != "Connected":
            if any(int(r["posting_links"]) for r in evidence):
                status = "Potential openings"
            elif any(int(r["pages"]) for r in evidence):
                status = "Page indexed"
            elif any(r["state"] == "restricted" for r in evidence):
                status = "Access limited"
            elif status == "Unchecked":
                status = "Needs review"
        result.append(dict(company=name, originally_supplied_as=row["category"], coverage=status,
                           primary_link=row["url"], alternate_links=row["alternate_urls"],
                           connected_boards=" | ".join(row["targets"]), identity_flags=row["review_flags"],
                           page_details=" | ".join(dict.fromkeys(r["detail"] for r in evidence)),
                           page_checked_utc=max((r["checked_at"] for r in evidence), default=""),
                           notes=row["note"]))
    if not result or not receipts:
        raise ValueError("A completed employer index is required for page verification.")
    reconcile_sources.write_csv(path, result)


def enable(base):
    if (config.hosted() or config.DB_PATH != config.ROOT / "data/jobfinder.db"
            or base != config.ROOT / "private/company-review"):
        raise ValueError("Source monitoring is available only in the owner's local workspace.")
    base.mkdir(parents=True, exist_ok=True)
    ensure_registry(base)
    (base / "enabled").touch(exist_ok=True)
