"""Seed the local catalog from employer boards without starting delivery."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import time

from fastapi import APIRouter, HTTPException, Request

from . import monitor, priority_prepare, watch, workbench
from .hosted_access import is_hosted, require_owner
from .profile import load_profile

router = APIRouter()


def _read_provider(sources):
    """One request at a time per provider. Discard incomplete board snapshots."""
    postings, unavailable = [], []
    for index, source in enumerate(sources):
        if index:
            time.sleep(1)
        raw = {}
        try:
            rows = monitor._fetch(source, raw)
            now = time.time()
            board = [
                priority_prepare._posting(
                    source.board, source.company, raw[ident],
                    {"title": title, "url": url, "deadline": deadline},
                )
                for ident, (title, _, url, _, deadline) in rows.items()
                if deadline is None or deadline > now
            ]
        except watch.Limited:
            unavailable.extend(item.company for item in sources[index:])
            break
        except (watch.WatchError, OSError, ValueError, KeyError, TypeError, AttributeError):
            unavailable.append(source.company)
        else:
            postings.extend(board)
    return postings, unavailable


def _import():
    from jf import _sweep

    owner = load_profile()
    # Fixed public boards only. Never load private monitors, pages or other connectors.
    companies = watch.boards()
    groups = defaultdict(list)
    for key, minutes in monitor.DEFAULT_BOARDS.items():
        source = monitor.Source(key, companies[key], minutes * 60)
        groups[source.platform].append(source)
    postings, unavailable = [], []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for rows, failures in pool.map(_read_provider, groups.values()):
            postings.extend(rows)
            unavailable.extend(failures)

    successful = len(monitor.DEFAULT_BOARDS) - len(unavailable)
    if not successful:
        return dict(state="failed", found=0, new=0, successful=0, unavailable=unavailable)
    result = _sweep(owner, classify=False, fetch_jds=False, verbose=False,
                    source_runner=lambda *_: (postings, []))
    return dict(state="partial" if unavailable else "ok", found=len(result.postings),
                new=result.new_count, successful=successful, unavailable=unavailable)


@router.post("/api/catalog/first-visit", include_in_schema=False)
def import_existing_jobs(request: Request):
    if is_hosted():
        raise HTTPException(404, "The starter import is local only.")
    origin = require_owner(request)
    if request.headers.getlist("origin") != [origin] or request.headers.getlist("x-roletrail") != ["local"]:
        raise HTTPException(403, "Start the import from the local job catalog.")

    run_id = workbench.reserve_scan()
    if run_id is None:
        raise HTTPException(409, "A source scan is already running.")
    try:
        result = _import()
    except Exception:
        workbench.finish_scan(run_id, "failed", 0, 0, 0, 0)
        raise HTTPException(503, "Check search preferences and local storage before retrying.") from None
    workbench.finish_scan(run_id, result["state"], result["found"], result["new"],
                          result["successful"], len(result["unavailable"]))
    return result
