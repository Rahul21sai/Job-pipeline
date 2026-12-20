"""Local, read-only coverage measurement after a completed collection sweep."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
from urllib.parse import parse_qsl, urlencode, urlsplit

from . import config, coverage, employer_jobs, source_watch
from .page_index import _cell, _safe_link

_HISTORY = 336  # One week of two completed sweeps per hour.
_BOARD_STATES = {"jobs", "partial", "empty", "failed", "unchecked", "unsupported"}
_PAGE_STATES = {"Verified", "Pending", "Restricted", "Identity review", "Unconfirmed",
                "No direct links", "Review source"}
_REGISTRY_STATES = {"Manual research", "Needs review", "Access limited", "Review identity", "Board review"}
_FILE = "coverage-outcomes"


def _local():
    return (not config.hosted() and config.DB_PATH == config.ROOT / "data/jobfinder.db"
            and config.DB_PATH.is_file())


def latest():
    """Read the small published summary without loading the catalog."""
    if not _local():
        return {}
    try:
        data = json.loads((config.ROOT / "private" / _FILE / "latest.json").read_text(encoding="utf8"))
        return data if isinstance(data, dict) and "matched" in data else {}
    except (OSError, ValueError):
        return {}


def _csv(path):
    if path.is_file():
        with path.open(encoding="utf-8-sig", newline="") as f:
            yield from csv.DictReader(f)


def _baseline(path, registry):
    """Use an existing export only if all labels and nonnegative counts agree on scope."""
    try:
        counts = {row["Company"]: int(row["Jobs seen in 24h"]) for row in _csv(path)}
        if counts.keys() == registry.keys() and all(n >= 0 for n in counts.values()):
            return counts
    except (OSError, csv.Error, KeyError, TypeError, ValueError):
        pass
    return {}


def _posting(url):
    # Only publish job identifiers, never arbitrary query strings or contact details.
    try:
        p = urlsplit(url)
        if p.netloc == "job-boards.greenhouse.io" and re.fullmatch(
                r"https://job-boards\.greenhouse\.io/embed/job_app\?for=[\w-]+&token=\d+", url):
            return url
        if (not p.fragment and _safe_link(url)
                and all(key.lower() in {"gh_jid", "job", "jobid", "job_id", "id", "requisitionid"}
                        and re.fullmatch(r"[\w.-]{1,100}", value)
                        for key, value in parse_qsl(p.query, keep_blank_values=True))):
            return url
    except (ValueError, TypeError):
        pass
    return ""


def _state(row, allowed, now):
    state = row.get("state")
    if state not in allowed:
        return ""
    stamp = row.get("checked_at")
    if stamp:
        try:
            checked = datetime.fromisoformat(stamp)
            if checked.tzinfo is None or not -300 <= (now - checked).total_seconds() < employer_jobs.DAY:
                return "Stale"
        except (TypeError, ValueError, OverflowError):
            return "Stale"
    return state


def _gap(states, page, registry_state):
    if page == "Verified" or "jobs" in states:
        return "Source returned jobs but none are visible"
    if "partial" in states:
        return "Board check incomplete"
    if "failed" in states:
        return "Board check failed"
    if page == "Restricted" or registry_state == "Access limited":
        return "Access limited"
    if page == "Pending":
        return "Page verification pending"
    if "unsupported" in states:
        return "Board unsupported"
    if "unchecked" in states:
        return "Board not checked"
    if "Stale" in states or page == "Stale":
        return "Source check needs refreshing"
    if "empty" in states:
        return "Board returned no jobs"
    if page == "Identity review" or registry_state == "Review identity":
        return "Employer identity needs review"
    if page in ("Unconfirmed", "No direct links"):
        return page
    return registry_state if registry_state in _REGISTRY_STATES else "Review source"


def _outcome(before, after):
    if before is None:
        return "Baseline"
    if before and not after:
        return "Regressed"
    if after and not before:
        return "Recovered"
    if after != before:
        return "Increased" if after > before else "Decreased"
    return "Unchanged"


def _measure(sweep_id, registry, postings, previous, private):
    # snapshot() already applies the same deduplication and visibility rules as Fresh openings.
    now = datetime.now(timezone.utc)
    counts, examples = Counter(), {}
    matched_jobs = 0
    for job, owners in postings:
        labels = owners & registry.keys()
        if not labels:
            continue
        matched_jobs += 1
        counts.update(labels)
        if all(label in examples for label in labels):
            continue
        url = _posting(job["url"])
        if url:
            for label in labels:
                examples.setdefault(label, (job["title"], url, job["last_seen"]))

    health = {row["id"].casefold(): row for row in coverage.status()["targets"]}
    pages = {r["company"]: _state(r, _PAGE_STATES, now) for r in _csv(private / "page-verification.csv")
             if r.get("company")}
    gaps, changes, records = Counter(), Counter(), []
    for name, company in sorted(registry.items()):
        boards, states = [], set()
        for key in company["targets"]:
            row = health.get(key.casefold(), {})
            state = _state(row, _BOARD_STATES, now) or "unchecked"
            states.add(state)
            board = key if re.fullmatch(r"[\w.-]+:[\w. -]{1,100}", key) else "board"
            boards.append(f"{board} {state}")
        before, after = previous.get(name), counts[name]
        outcome = _outcome(before, after)
        changes[outcome] += 1
        page = pages.get(name, "")
        gap = "" if after else _gap(states, page, company.get("state"))
        if gap:
            gaps[gap] += 1
        title, url, seen = examples.get(name, ("", "", ""))
        records.append({"Company": name, "Previous jobs": before, "Jobs seen in 24h": after,
                        "Change": after - before if before is not None else None,
                        "Outcome": outcome, "Gap reason": gap, "Board state": " | ".join(boards),
                        "Page verification": page, "Open in RoleTrail": "http://127.0.0.1:8765/openings?"
                        + urlencode({"employer": name}), "Example role": title, "Posting": url,
                        "Last seen UTC": seen})
    summary = dict(sweep_id=sweep_id, checked_at=now.isoformat(timespec="seconds"),
                   companies=len(registry), matched=len(counts), unmatched=len(registry)-len(counts),
                   jobs=len(postings), matched_jobs=matched_jobs,
                   previous_matched=sum(n > 0 for n in previous.values()) if previous else None,
                   recovered=changes["Recovered"], regressed=changes["Regressed"],
                   increased=changes["Increased"], decreased=changes["Decreased"],
                   gap_reasons=dict(gaps))
    return summary, records


def _publish(path, text):
    f = tempfile.NamedTemporaryFile("w", encoding="utf8", newline="", dir=path.parent, delete=False)
    temp = Path(f.name)
    try:
        with f:
            f.write(text)
        source_watch._replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _record(db, folder, sweep_id, timeout):
    # Serialize the independent board and page workers. Keep a compact idempotency
    # key after the public trend rolls off, without retaining old per-company reports.
    db.execute("BEGIN IMMEDIATE")
    db.execute("CREATE TABLE IF NOT EXISTS seen (digest BLOB PRIMARY KEY) WITHOUT ROWID")
    db.execute("CREATE TABLE IF NOT EXISTS prior (id INTEGER PRIMARY KEY, counts TEXT, trend TEXT)")
    digest = hashlib.sha256(sweep_id.encode()).digest()
    if not db.execute("INSERT OR IGNORE INTO seen VALUES (?)", (digest,)).rowcount:
        return latest()
    registry, postings, _ = employer_jobs.snapshot(timeout=timeout)
    if not registry:
        raise ValueError("Missing employer register")
    prior = db.execute("SELECT counts,trend FROM prior WHERE id=1").fetchone()
    if prior:
        previous, trend = map(json.loads, prior)
    else:
        previous = _baseline(folder.parent / "employer-openings.csv", registry)
        trend = []
    summary, records = _measure(sweep_id, registry, postings, previous, folder.parent)
    trend = [*trend, summary][-_HISTORY:]
    counts = {r["Company"]: r["Jobs seen in 24h"] for r in records}
    log = json.dumps(trend, ensure_ascii=False)
    db.execute("INSERT OR REPLACE INTO prior VALUES(1,?,?)", (json.dumps(counts), log))
    data = io.StringIO(newline="")
    writer = csv.DictWriter(data, fieldnames=list(records[0]))
    writer.writeheader()
    for row in records:
        writer.writerow({k: _cell(v) for k, v in row.items()})
    _publish(folder / "latest.csv", "\ufeff" + data.getvalue())
    _publish(folder / "trend.json", log)
    _publish(folder / "latest.json", json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def record(*, sweep_id, timeout=60):
    """Compare the full local dashboard to the prior completed sweep, without requesting a scan.

    Use a stable per-run ID such as board:137 or page:138. A replay returns the
    latest summary. Missing data or a transient read failure leaves the sweep retryable.
    """
    if (not _local() or type(sweep_id) not in (str, int)
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9:_.+-]{0,95}", str(sweep_id))):
        return {}
    folder = config.ROOT / "private" / _FILE
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(folder / "state.db", timeout=2)) as db, db:
            return _record(db, folder, str(sweep_id), timeout)
    except (OSError, sqlite3.Error, csv.Error, ValueError, RuntimeError):
        return {}
