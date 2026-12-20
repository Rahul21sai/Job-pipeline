"""Check public employer boards and feeds locally, without alerts, models or secondary page fetches."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import time

import httpx
import requests

from . import config, discover, market, store, workbench
from .discover import ats_boards, board_registry, extra_registry, internal_boards, workday
from .discover.base import JobPosting, canonical_job_url, dedupe
from .profile import load_profile


class Busy(RuntimeError):
    """Another process already owns the shared scan reservation."""


def running():
    """Use the same reservation as /api/find, collection and workbench."""
    if config.hosted() or not config.DB_PATH.is_file():
        return False
    try:
        with closing(sqlite3.connect(config.DB_PATH.as_uri() + "?mode=ro", uri=True, timeout=.2)) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='workbench_runs'").fetchone():
                return False
            return workbench.scan_active(conn)
    except sqlite3.Error:
        # Do not advertise an available scan slot when another writer holds the file.
        return True


def _path():
    if config.DB_PATH == config.ROOT / "data" / "jobfinder.db":
        return config.ROOT / "private" / "coverage.json"
    # A replay or test database must never read or replace the owner's report.
    return config.DB_PATH.parent / "private" / f"{config.DB_PATH.stem}-coverage.json"


def _read():
    try:
        value = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _publish(report):
    """Replace the last complete report atomically, even if a scan is interrupted."""
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        json.dump(report, f, ensure_ascii=False, indent=2)
    try:
        # On Windows a concurrent dashboard reader may briefly hold the file.
        # Retry publication alone, never the completed network sweep.
        for attempt in range(5):
            try:
                temp.replace(path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(.05 * 2**attempt)
    finally:
        temp.unlink(missing_ok=True)


def _target(label):
    """One target per board. Place and keyword fan-out never increases board counts."""
    provider, _, token = label.partition(":")
    if provider in ("amazon", "apple", "amd"):
        return provider
    if provider == "workday":
        return f"workday:{token.partition(':')[0]}"
    return label


def _employers(tasks):
    names = {f"workday:{tenant}": company for tenant, _, _, company in workday.SEEDS}
    names.update(amazon="Amazon", apple="Apple", amd="AMD", atlassian="Atlassian")
    names.update({b.key: b.company for b in extra_registry.load()})
    employers = {}
    for label, _ in tasks:
        key = _target(label)
        provider, _, token = key.partition(":")
        if key not in names and provider in board_registry.PLATFORMS:
            employers[key] = board_registry.board_info(provider, token)[0]
        else:
            employers[key] = names.get(key) or token or key
    return employers


def _row(key, company):
    return {"id": key, "provider": key.partition(":")[0], "company": company,
            "state": "unchecked", "jobs": 0, "india": 0, "checked_at": None, "detail": ""}


def _merge(names, saved):
    """Retire removed boards and surface newly configured targets immediately."""
    by_key = {r["id"]: r for r in saved if isinstance(r, dict) and isinstance(r.get("id"), str)}
    rows = []
    for key, company in names.items():
        row = _row(key, company)
        previous = by_key.get(key, {})
        if (previous.get("state") in ("jobs", "empty", "failed", "partial", "unsupported")
                and type(previous.get("jobs")) is int and type(previous.get("india")) is int
                and 0 <= previous["india"] <= previous["jobs"]
                and isinstance(previous.get("checked_at"), str)
                and isinstance(previous.get("detail"), str)):
            for field in ("state", "jobs", "india", "checked_at", "detail"):
                row[field] = previous[field]
        rows.append(row)
    return rows


def status():
    """Read-only. Never open a private account or contact any board on a dashboard request."""
    if config.hosted():
        return {"targets": [], "feeds": [], "started_at": None, "finished_at": None, "running": False}
    from .resource_feeds import feeds

    previous = _read()
    employers = _employers(discover.employer_tasks(None, config, []))
    sources = {key: name for key, name, _ in feeds()}
    result = {key: previous.get(key) for key in ("started_at", "finished_at", "ingested", "unique", "new", "last_refresh")}
    for group, names in (("targets", employers), ("feeds", sources)):
        saved = previous.get(group)
        result[group] = _merge(names, saved if isinstance(saved, list) else [])
    # Identity blocks are configuration decisions, including before the first scan.
    for row in result["targets"]:
        provider, _, token = row["id"].partition(":")
        if provider in board_registry.PLATFORMS:
            reason = board_registry.board_info(provider, token)[1]
            if reason:
                row.update(state="unsupported", jobs=0, india=0, detail=reason)
    return {**result, "running": running()}


def _problem(error):
    """Keep URLs, profile values, remote payloads and credentials out of persisted reports."""
    from . import watch
    from .discover import extra_boards, himalayas, static_jobs
    if isinstance(error, watch.Limited) or isinstance(error.__cause__, watch.Limited):
        return "Rate limited (HTTP 429)."
    if isinstance(error, himalayas.SearchError) and str(error) == "Himalayas company page limit reached":
        return "Company page limit reached. Only the verified portion is shown."
    if isinstance(error, static_jobs.ListingError):
        return str(error)
    if isinstance(error, extra_boards.SearchError):
        if isinstance(error, extra_boards.DetailLimit):
            if re.fullmatch(r"Verified [0-9]+ of [0-9]+ Globant details in this hourly batch\.", str(error)):
                return "Globant checks a rotating batch of individual job pages each hour."
            if str(error) == "Only individually verified employer search results are included.":
                return "Only verified details are shown. Search pages rotate each hour."
        if str(error) == "Reached the SmartRecruiters India page or detail limit":
            return "SmartRecruiters verifies up to 12 new links per check. Remaining links carry over."
        return "Some listings could not be verified. Retrying on the next check."
    if isinstance(error, ats_boards.UnsupportedBoard):
        return str(error)
    if isinstance(error, requests.exceptions.SSLError):
        return "The secure connection failed. Check the system clock and certificate trust."
    if isinstance(error, (requests.exceptions.ProxyError, httpx.ProxyError)):
        return "The proxy connection failed. Check the local network or proxy settings."
    if isinstance(error, (requests.Timeout, TimeoutError, httpx.TimeoutException)):
        return "The source timed out."
    if isinstance(error, (requests.ConnectionError, ConnectionError, httpx.NetworkError)):
        return "Could not connect to the source."
    code = getattr(getattr(error, "response", None), "status_code", None)
    if not code:
        match = re.search(r"\bHTTP ([45]\d\d)\b", str(error))
        code = match[1] if match else None
    if code:
        return f"HTTP {code}." if str(code) != "429" else "Rate limited (HTTP 429)."
    return "The source could not return a valid response."


def recovery_targets(report):
    """A widespread transport outage warrants one delayed pass over failures only."""
    targets = report.get("targets", ())
    transient = {"The source timed out.", "Could not connect to the source.",
                 "HTTP 502.", "HTTP 503.", "HTTP 504."}
    failed = [row["id"] for row in targets
              if row["state"] == "failed" and row["detail"] in transient]
    # Single-board timeouts already have a bounded retry in discovery.
    # Never include throttled, unavailable, partial or identity-blocked boards.
    return failed if len(failed) >= 5 and 4 * len(failed) >= len(targets) else []


def _usable(job):
    return (isinstance(job, JobPosting)
            and all(isinstance(v, str) and v.strip() for v in (job.source, job.company, job.title))
            and isinstance(job.location, str) and isinstance(job.description, str)
            and market.public_link(job.url) and canonical_job_url(job.url)
            and (job.source_expires_at is None or type(job.source_expires_at) is int))


class _Audit:
    """Collect actual outcomes, not counts inferred from a registry or a historical database."""

    def __init__(self, employers, feeds):
        self.started_at = store.now()
        self.employers = employers
        self.feeds = feeds
        self.results = defaultdict(list)

    def observe(self, label, found, error, *, checked_at=None):
        key = label if label in self.feeds else _target(label)
        if key not in self.employers and key not in self.feeds:
            return found, error  # Owner-defined feeds stay outside the public audit.
        valid = []
        rejected = 0
        if not isinstance(found, list):
            found, error = [], ValueError("Invalid source response")
        now = time.time()
        for job in found:
            if not _usable(job):
                rejected += 1
            elif job.source_expires_at is None or job.source_expires_at > now:
                valid.append(job)
        if rejected and not error:
            error = ValueError("Incomplete listings")
        detail = (f"{rejected} incomplete or invalid listings skipped." if rejected
                  else _problem(error) if error else "")
        self.results[key].append((valid, detail, isinstance(error, ats_boards.UnsupportedBoard),
                                  checked_at or store.now()))
        return valid, error

    def _summary(self, key, company):
        row = _row(key, company)
        checks = self.results[key]
        if not checks:
            return row
        postings = dedupe([j for jobs, _, _, _ in checks for j in jobs])
        errors = [detail for _, detail, _, _ in checks if detail]
        if all(unsupported for _, _, unsupported, _ in checks):
            state = "unsupported"
        elif errors:
            state = "partial" if postings or len(errors) < len(checks) else "failed"
        else:
            state = "jobs" if postings else "empty"
        return {**row, "state": state, "jobs": len(postings),
                "india": sum(internal_boards._is_india(j.location) for j in postings),
                "checked_at": max(stamp for _, _, _, stamp in checks),
                "detail": " ".join(dict.fromkeys(errors))}

    def report(self):
        return {"started_at": self.started_at, "finished_at": store.now(),
                "targets": [self._summary(k, v) for k, v in self.employers.items()],
                "feeds": [self._summary(k, v) for k, v in self.feeds.items()]}


def legacy_sources(profile, config_module, verbose=True, *, on_checked=None):
    """Share the existing broad scan, without requesting any additional feeds."""
    if config.hosted():
        return discover.run_sources(profile, config_module, verbose)
    from .resource_feeds import feeds

    sources = {key: name for key, name, _ in feeds()}
    audit = _Audit(_employers(discover.employer_tasks(profile, config_module, [])), sources)
    postings, notes = discover.run_sources(profile, config_module, verbose, observe=audit.observe)
    report = audit.report()
    previous = _read().get("feeds", [])
    # Disabled optional feeds retain their own prior timestamp, never a fresh check.
    report["feeds"] = _merge(sources, (previous if isinstance(previous, list) else []) + [
        row for row in report["feeds"] if row["state"] != "unchecked"])
    if on_checked is not None:
        on_checked(report)
    else:
        try:
            _publish(report)
        except OSError:
            notes.append("Source report failed: The last source check could not be saved.")
    return postings, notes


def _refresh(report, employers):
    """A selected retry cannot make other sources, or the last complete sweep, look newer."""
    saved = _read()
    previous = saved.get("targets")
    saved["targets"] = _merge(employers, (previous if isinstance(previous, list) else []) + report["targets"])
    if report["feeds"]:
        from .resource_feeds import feeds
        old = saved.get("feeds")
        saved["feeds"] = _merge({k: name for k, name, _ in feeds()},
                                (old if isinstance(old, list) else []) + report["feeds"])
    saved["last_refresh"] = {k: report[k] for k in ("started_at", "finished_at", "ingested", "unique", "new")}
    saved["last_refresh"]["targets"] = [r["id"] for r in report["targets"] + report["feeds"]]
    return saved


def scan(*, audit_only=False, targets=None, collection_run=None, page_import=False):
    """Collect only public sources and save through the standard local scoring and eligibility gate."""
    if config.hosted():
        raise RuntimeError("Public coverage scans are local only.")
    from jf import _sweep
    from .resource_feeds import due_feeds, feeds

    profile = load_profile()
    notes = []
    tasks = discover.employer_tasks(profile, config, notes)
    employers = _employers(tasks)
    if targets is None:
        public = due_feeds()
    else:
        requested = set(targets)
        public = due_feeds() if requested.difference(employers) else []
        if not requested or not requested.issubset(set(employers) | {k for k, _, _ in public}):
            raise ValueError("Choose active, due source IDs from Source health.")
        public = [entry for entry in public if entry[0] in requested]
        for key in requested:
            provider, _, token = key.partition(":")
            if provider in board_registry.PLATFORMS and board_registry.board_info(provider, token)[1]:
                raise ValueError(f"{key} is not an active employer board.")
        tasks = [(label, fetch) for label, fetch in tasks if _target(label) in requested]

    run_id = store.retry_busy(lambda: workbench.reserve_scan(collection_run=collection_run,
                                                            page_import=page_import))
    if run_id is None:
        raise Busy("Another source scan is running.")
    state = "failed"
    received = added = healthy = failures = 0
    try:
        audit = _Audit(_employers(tasks), {key: name for key, name, _ in public})
        tasks.extend((key, fetch) for key, _, fetch in public)
        postings, notes = discover.collect_tasks(tasks, config, notes, observe=audit.observe)
        report = audit.report()
        rows = report["targets"] + report["feeds"]
        healthy = sum(r["state"] in ("jobs", "empty") for r in rows)
        failures = sum(r["state"] in ("failed", "partial") for r in rows)
        if audit_only:
            received = len(dedupe(postings))
        elif postings:
            result = _sweep(profile, classify=False, fetch_jds=False, verbose=False,
                            source_runner=lambda *_: (postings, notes), write_batch_size=250)
            received, added = len(result.postings), result.new_count
        report.update(ingested=not audit_only, unique=received, new=added)
        if targets is None:
            old = _read().get("feeds")
            report["feeds"] = _merge({k: name for k, name, _ in feeds()},
                                     (old if isinstance(old, list) else []) + report["feeds"])
        _publish(_refresh(report, employers) if targets is not None else report)
        if healthy or received:
            state = "partial" if failures else "ok"
            if targets is not None:
                state = "targeted_partial" if failures else "targeted"
        return {**report, "running": False}
    finally:
        # Retry only the local receipt. The public source tasks have already run.
        store.retry_busy(lambda: workbench.finish_scan(run_id, state, received, added, healthy, failures))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit-only", action="store_true",
                        help="record source health and a run receipt without importing jobs")
    parser.add_argument("--target", action="append", metavar="ID",
                        help="only refresh this active employer ID, e.g. greenhouse:okta (repeatable)")
    args = parser.parse_args(argv)
    try:
        report = scan(audit_only=args.audit_only, targets=args.target)
    except (Busy, ValueError) as exc:
        print(exc)
        return 2
    if args.target:
        print("Selected source refresh. Last full scan time unchanged.")
    for group in ("targets", "feeds"):
        rows = report[group]
        print(f"{len(rows)} {group}", dict(Counter(r["state"] for r in rows)))
    print(f"{report['unique']} distinct postings, {report['new']} new. Report at {_path()}")
    rows = report["targets"] + report["feeds"]
    if args.target:
        healthy = {r["id"] for r in rows if r["state"] in ("jobs", "partial", "empty")}
        return 0 if set(args.target) <= healthy else 1
    return 0 if any(r["state"] in ("jobs", "partial", "empty") for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
