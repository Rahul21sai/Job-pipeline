"""Private V1 source health, manual refresh and resource directory."""

import csv
from datetime import datetime
import json
import re
import sqlite3
import threading

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from . import collection, config, coverage, coverage_ui, resource_library


def _local():
    if config.hosted():
        raise HTTPException(404, "Local workspace only.")


router = APIRouter(dependencies=[Depends(_local)], include_in_schema=False)
_lock = threading.Lock()
_pending = False
_error = ""


def _openings_data(request: Request, q: str = "", scope: str = "all", employer: str = "", offset: int = 0,
                   india: bool = False, posted_days: int = 0, early: bool = False):
    from . import employer_jobs
    if (len(q)>160 or len(employer)>220 or scope not in {"all","boards","companies","details","feeds","pilot"}
            or posted_days not in (0, 1, 7, 20)):
        raise HTTPException(422,"Invalid openings filter.")
    try:
        preview = (request.url.path == "/openings"
                   or request.headers.get("X-RoleTrail-Preview") == "1")
        return employer_jobs.search(q, scope, employer, offset, india, posted_days, early,
                                    preview=preview)
    except (OSError, sqlite3.Error):
        return None


@router.get("/openings", response_class=HTMLResponse)
def openings(data=Depends(_openings_data)):
    return HTMLResponse(coverage_ui.openings_page(data), headers={"Cache-Control": "private, no-store"})


@router.get("/api/openings")
def recent_jobs(data=Depends(_openings_data)):
    if data is None:
        raise HTTPException(503, "Local listings are being refreshed. Retry in a moment.",
                            headers={"Retry-After": "3", "Cache-Control": "private, no-store"})
    return JSONResponse(data, headers={"Cache-Control": "private, no-store"})


@router.get("/search", response_class=HTMLResponse)
def all_sources():
    return coverage_ui.search_page()


@router.get("/api/search")
def search_all(q: str = "", kind: str = "all", offset: int = 0):
    from . import universal_search
    if len(q) > 200 or kind not in universal_search.GROUPS:
        raise HTTPException(422, "Choose a search category and a query of up to 200 characters.")
    results = universal_search.search(q=q, kind=kind, offset=max(0, offset))
    return JSONResponse(results, headers={"Cache-Control": "private, no-store"})


@router.get("/api/search/status")
def search_status():
    return JSONResponse(search_status_data(), headers={"Cache-Control": "private, no-store"})


def search_status_data():
    from . import source_watch
    background = next(s for s in collection.status()["schedules"] if s["source"] == "boards")
    report = source_watch.status()
    report["enabled"] = (source_watch.root() / "enabled").is_file()
    report["interval_minutes"] = (background["interval_minutes"] if background["enabled"]
                                  and report["enabled"] else None)
    return report


def _original_groups(registry):
    """The first index is a baseline. A later board connection must keep its original group."""
    labels = {"Connected": "Connected", "Page indexed": "Searchable pages",
              "Potential openings": "Searchable pages", "Access limited": "Unresolved",
              "Manual research": "Unresolved", "Needs review": "Unresolved",
              "Review identity": "Unresolved", "Board review": "Unresolved",
              "Unchecked": "Unresolved"}
    try:
        path = config.ROOT / "private/company-search-coverage.csv"
        with path.open(encoding="utf-8-sig", newline="") as stream:
            groups = {}
            for row in csv.DictReader(stream):
                if row["company"] in groups:
                    return {}
                groups[row["company"]] = labels[row["coverage"]]
    except (OSError, csv.Error, KeyError, UnicodeError):
        return {}
    return groups if groups.keys() == registry.keys() else {}


def _company_matches():
    """Count records with a recent job, independently of board status or site readability."""
    from . import employer_jobs
    try:
        registry, postings, counts = employer_jobs.snapshot()
    except (OSError, sqlite3.Error, ValueError):
        return None  # A busy catalog must not turn every company into a false negative.
    if not registry:
        return None
    original = _original_groups(registry)
    latest = {}
    for job, names in postings:
        # The catalog writes last_seen as UTC ISO 8601.
        for name in names:
            latest[name] = max(latest.get(name, ""), job.get("last_seen") or "")

    def summarize(label, names):
        matched = sum(counts.get(name, 0) > 0 for name in names)
        return dict(group=label, total=len(names), matched=matched, unmatched=len(names) - matched,
                    last_seen=max((latest.get(name, "") for name in names), default="") or None)

    def breakdown(names):
        rows = [summarize("Total", names)]
        if original:
            for label in ("Connected", "Searchable pages", "Unresolved"):
                rows.append(summarize(label, [name for name in names if original[name] == label]))
        return rows

    careers = [name for name, row in registry.items() if row.get("category") == "careers_link"]
    return {"all": breakdown(registry), "careers": breakdown(careers)}


def _outcomes():
    """Publish only the last completed comparison, never its private report or run ID."""
    from . import coverage_outcomes

    data = coverage_outcomes.latest()
    fields = ("companies", "matched", "recovered", "regressed")
    if not isinstance(data, dict) or any(type(data.get(k)) is not int or data[k] < 0 for k in fields):
        return None
    try:
        checked = datetime.fromisoformat(data.get("checked_at"))
    except (TypeError, ValueError):
        return None
    if (not checked.tzinfo or not data["companies"] or data["matched"] > data["companies"]
            or data["recovered"] > data["matched"]
            or data["regressed"] > data["companies"] - data["matched"]):
        return None
    gaps = data.get("gap_reasons")
    candidates = [(reason, count) for reason, count in (gaps.items() if isinstance(gaps, dict) else ())
                  if isinstance(reason, str) and re.fullmatch(r"[a-zA-Z ]{1,80}", reason)
                  and type(count) is int and 0 < count <= data["companies"] - data["matched"]]
    top = sorted(candidates, key=lambda pair: (-pair[1], pair[0]))[:3]
    return {**{k: data[k] for k in fields}, "checked_at": checked.isoformat(),
            "compared": type(data.get("previous_matched")) is int,
            "top_gaps": [{"reason": reason, "count": count} for reason, count in top]}


@router.get("/coverage", response_class=HTMLResponse)
def health():
    return coverage_ui.page()


@router.get("/api/coverage")
def status(request: Request):
    report = coverage.status()
    workers = getattr(request.app.state, "local_workers", None)
    if workers:
        try:
            report["workers"] = workers()
        except (OSError, sqlite3.Error):
            report["workers"] = {}
    report["page_checks"] = search_status_data()
    report["company_matches"] = _company_matches()
    report["outcomes"] = _outcomes()
    baseline = coverage._path().with_name("coverage-baseline.json")
    if baseline.is_file() and config.DB_PATH == config.ROOT / "data/jobfinder.db":
        try:
            snapshot = json.loads(baseline.read_text(encoding="utf-8"))
            original = {row["id"] for row in snapshot["targets"]}
        except (OSError, ValueError, KeyError, TypeError):
            original = set()
        if original:
            for row in report["targets"]:
                row["original"] = row["id"] in original
    schedule = next(s for s in collection.status()["schedules"] if s["source"] == "boards")
    with _lock:
        return {
            **report,
            "running": _pending or report["running"],
            "error": _error,
            "interval_minutes": schedule["interval_minutes"] if schedule["enabled"] else None,
            "next_run_at": schedule["next_run_at"],
        }


def _refresh():
    global _pending, _error
    problem = ""
    try:
        coverage.scan()
    except coverage.Busy:
        # A scheduled check can acquire the shared database reservation first.
        problem = "Another check is using the workspace. Refresh after it finishes."
    except Exception:
        problem = "The check stopped early. Showing the last saved results. Try again."
    finally:
        with _lock:
            _pending, _error = False, problem


@router.post("/api/coverage")
def refresh(request: Request):
    global _pending, _error
    if request.headers.get("x-roletrail") != "local":
        raise HTTPException(403, "Use Source health in this workspace.")
    with _lock:
        if _pending or coverage.running():
            return JSONResponse({"running": True, "error": "A check is already running."}, 409)
        _pending, _error = True, ""
        try:
            threading.Thread(target=_refresh, name="roletrail-coverage", daemon=True).start()
        except RuntimeError:
            _pending = False
            raise HTTPException(503, "Unable to start the source check.") from None
    return JSONResponse({"running": True}, 202)


@router.get("/resources", response_class=HTMLResponse)
def resources():
    return resource_library.page()


@router.get("/api/resources")
def browse(group: str = "portals", q: str = "", offset: int = 0, category: str = ""):
    if group not in resource_library.SECTIONS:
        raise HTTPException(404, "Unknown resource group.")
    return resource_library.browse(group, q, offset, category)
