"""Adzuna search API — the breadth source, with real India coverage.

Free app_id/app_key from developer.adzuna.com. Documented and rate-limited by
the provider, so no ToS ambiguity.

Adzuna returns a truncated description in search results. That is enough for
fit scoring, but not enough to tailor against, so `jf apply` re-fetches the
posting URL when the stored description is too short.
"""
from __future__ import annotations

import json
import os
import urllib.parse

from .. import config
from .base import JobPosting, fetch, search_titles

SEARCH_URL = ("https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
              "?app_id={app_id}&app_key={app_key}&{query}")


class AdzunaError(RuntimeError):
    pass


def configured() -> bool:
    return bool(os.environ.get("ADZUNA_APP_ID")
                and os.environ.get("ADZUNA_APP_KEY"))


def search(what: str, where: str = "", results_per_page: int = 25,
           page: int = 1, max_days_old: int | None = 30) -> list[JobPosting]:
    if not configured():
        raise AdzunaError(
            "ADZUNA_APP_ID / ADZUNA_APP_KEY are not set. Get a free pair at "
            "developer.adzuna.com and add them to .env"
        )

    params = {"what": what, "results_per_page": results_per_page,
              "content-type": "application/json"}
    if where:
        params["where"] = where
    if max_days_old:
        params["max_days_old"] = max_days_old

    url = SEARCH_URL.format(
        country=config.ADZUNA_COUNTRY, page=page,
        app_id=os.environ["ADZUNA_APP_ID"],
        app_key=os.environ["ADZUNA_APP_KEY"],
        query=urllib.parse.urlencode(params),
    )
    try:
        payload = json.loads(fetch(url))
    except json.JSONDecodeError as exc:
        raise AdzunaError("Adzuna did not return JSON") from exc

    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        raise AdzunaError("Adzuna did not return a list of job records")

    out: list[JobPosting] = []
    for job in results:
        out.append(JobPosting(
            source="adzuna",
            company=((job.get("company") or {}).get("display_name") or ""),
            title=job.get("title", ""),
            location=((job.get("location") or {}).get("display_name") or ""),
            url=job.get("redirect_url", ""),
            # Truncated by the API; tailoring re-fetches from the URL.
            description=job.get("description", ""),
            description_is_summary=True,
            posted_at=(job.get("created") or "")[:10],
        ))
    return out


def search_profile(profile, per_title: int = 15, where: str | None = None, *,
                   report_failures=False) -> list[JobPosting]:
    """One query per target title, against the profile's primary location."""
    return search_titles(profile, lambda title, place: search(title, place, results_per_page=per_title),
                         where, report_failures=report_failures)
