"""Careerjet Search API v4 — the widest free India-wide net.

5,721 hits for "software engineer" in Bengaluru, which is an order of magnitude
more reach than any single ATS board. Careerjet publishes this as an affiliate
API and issues keys on request, so there is no ToS ambiguity and no ban risk.

**v4, not v1.** Both endpoints exist. v1 is plaintext HTTP only — it does not
serve TLS on :443 — and it returns 403 unless the request carries a `Referer`
header naming the affiliate site. v4 is HTTPS and authenticates properly, so v1
is not used at all.

**Authentication is HTTP Basic with the API key as the USERNAME and an EMPTY
password** (`requests.get(..., auth=(key, ""))`). This is unusual enough to be
worth stating: passing the key as the password, or as a bearer token, or as a
query parameter all return 401, which reads like a bad key rather than a bad
scheme.

The key comes from the environment (`CAREERJET_API_KEY`). `configured()` is
False when it is unset and the caller must **skip** this source rather than
treat it as a failure — an unconfigured optional source is not an error. This
mirrors `adzuna.configured()`.

Like Adzuna, the search response carries a truncated description. That is
enough for fit scoring; `jf apply` re-fetches the posting URL when it needs the
full text to tailor against.
"""
from __future__ import annotations

import json
import os
import urllib.parse

import requests

from .. import config
from .base import JobPosting, html_to_text

QUERY_URL = "https://search.api.careerjet.net/v4/query"
ENV_KEY = "CAREERJET_API_KEY"

# en_IN keeps results on careerjet.co.in and returns Indian salary/currency
# formatting. The locale is what scopes the search to India, not the location
# string: "Software Engineer India" against a global locale returns Indiana.
LOCALE_CODE = "en_IN"


class BoardError(RuntimeError):
    pass


def configured() -> bool:
    """True when CAREERJET_API_KEY is present.

    The caller skips this source when False. Deliberately not a raise: an
    optional source with no key is a configuration state, not a failure.
    """
    return bool(os.environ.get(ENV_KEY))


def _get(url: str, key: str) -> str:
    """One authenticated GET. Returns the raw body.

    HTTP Basic, key as username, empty password. Separated out so tests can
    stub the transport without stubbing the auth scheme away with it.
    """
    response = requests.get(
        url,
        auth=(key, ""),
        timeout=config.DISCOVER_TIMEOUT,
        headers={"User-Agent": config.USER_AGENT,
                 "Accept": "application/json"},
    )
    response.raise_for_status()
    return response.text


def _location(raw) -> str:
    """v4 sends `locations` as a string; be tolerant of a list of objects."""
    if isinstance(raw, str):
        return raw
    if isinstance(raw, list):
        parts = []
        for item in raw:
            if isinstance(item, dict):
                parts.append(str(item.get("name") or item.get("location") or ""))
            elif item:
                parts.append(str(item))
        return ", ".join(p for p in parts if p)
    return ""


def search(keywords: str, location: str = "Bengaluru", page: int = 1,
           pagesize: int = 25) -> list[JobPosting]:
    """One page of Careerjet results, newest first.

    Raises BoardError when the key is missing or when the response carries no
    `jobs` key at all. A response with no `jobs` key is not an empty board: it
    is a changed contract or a rejected request that happened to answer 200,
    and swallowing it as `[]` would silently shrink coverage with no error.
    """
    key = os.environ.get(ENV_KEY)
    if not key:
        raise BoardError(
            f"{ENV_KEY} is not set. Request a free affiliate key from "
            "careerjet.com/partners/api and add it to .env — or call "
            "careerjet.configured() first and skip this source."
        )

    params = {
        "keywords": keywords,
        "locale_code": LOCALE_CODE,
        "pagesize": pagesize,
        "page": page,
        "sort": "date",
    }
    if location:
        params["location"] = location
    url = f"{QUERY_URL}?{urllib.parse.urlencode(params)}"

    try:
        payload = json.loads(_get(url, key))
    except json.JSONDecodeError as exc:
        raise BoardError("Careerjet did not return JSON") from exc

    if not isinstance(payload, dict) or "jobs" not in payload:
        raise BoardError(
            "Careerjet response carried no 'jobs' key "
            f"(keys: {sorted(payload)[:8] if isinstance(payload, dict) else type(payload).__name__}). "
            "Treated as no data, not as an empty board."
        )

    out: list[JobPosting] = []
    for job in payload.get("jobs") or []:
        out.append(JobPosting(
            source="careerjet",
            company=job.get("company", "") or "",
            title=job.get("title", "") or "",
            location=_location(job.get("locations")),
            url=job.get("url", "") or "",
            # Careerjet marks up query terms with <b>; strip to plain text.
            description=html_to_text(job.get("description") or ""),
            posted_at=(job.get("date") or "")[:10],
        ))
    return out


def search_profile(profile, per_title: int = 15,
                   where: str | None = None) -> list[JobPosting]:
    """One query per target title, mirroring `adzuna.search_profile`.

    A single failing title never costs the whole source.
    """
    location = where or (profile.locations[0] if profile.locations else "")
    out: list[JobPosting] = []
    for title in profile.target_titles:
        try:
            out += search(title, location, pagesize=per_title)
        except Exception:  # noqa: BLE001 - one bad title is not a dead source
            continue
    return out
