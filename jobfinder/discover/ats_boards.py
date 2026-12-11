"""Public ATS board endpoints: Greenhouse, Lever, Ashby.

These are documented, unauthenticated, JSON, and intended for public
consumption — no login, no scraping, no ToS problem, no ban risk.

JPMorgan, Goldman Sachs, Visa and Apple are covered by separate adapters.
"""
from __future__ import annotations

import json
import math
import re
from datetime import date

from .. import config
from .base import JobPosting, fetch, html_to_text

GREENHOUSE_URL = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs"
LEVER_URL = "https://api.lever.co/v0/postings/{token}?mode=json"
ASHBY_URL = ("https://api.ashbyhq.com/posting-api/job-board/{token}"
             "?includeCompensation=true")


class BoardError(RuntimeError):
    pass


def _json(url: str):
    try:
        return json.loads(fetch(url))
    except json.JSONDecodeError as exc:
        raise BoardError(f"{url} did not return JSON") from exc


def _jobs(payload, board: str, key: str | None = None) -> list[dict]:
    if key is not None:
        payload = payload.get(key) if isinstance(payload, dict) else None
    if not isinstance(payload, list) or any(not isinstance(job, dict) for job in payload):
        raise BoardError(f"{board} did not return a list of job records")
    return payload


def _clean(raw: str | None) -> str:
    if not raw:
        return ""
    # Greenhouse returns HTML-escaped HTML; Lever returns HTML.
    text = raw.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    return html_to_text(text)


def _iso_day(value):
    try:
        day = str(value)[:10]
        return date.fromisoformat(day).isoformat() if len(day) == 10 else ""
    except ValueError:
        return ""


def _annual_floor(comp):
    """Lowest published salary across all annual tiers in a single currency."""
    if not isinstance(comp, dict):
        return None, ""
    tiers = comp.get("compensationTiers")
    if tiers is None or tiers == []:
        tiers = [{"components": comp.get("summaryComponents")}]
    if not isinstance(tiers, list):
        return None, ""
    floors, units = [], set()
    for tier in tiers:
        items = tier.get("components") if isinstance(tier, dict) else None
        if not isinstance(items, list):
            return None, ""
        salary = [r for r in items if isinstance(r, dict) and r.get("compensationType") == "Salary"]
        if not salary:
            return None, ""
        for item in salary:
            amount, unit = item.get("minValue"), item.get("currencyCode")
            if (type(amount) not in (float, int) or not math.isfinite(amount) or amount <= 0
                or not isinstance(unit, str) or not re.fullmatch("[A-Z]{3}", unit)
                or item.get("interval") != "1 YEAR"):
                return None, ""
            floors.append(amount)
            units.add(unit)
    return (min(floors), units.pop()) if len(units) == 1 else (None, "")


def greenhouse(token: str, company: str | None = None,
               with_content: bool = False, *, get_json=None) -> list[JobPosting]:
    """Postings from a Greenhouse board.

    with_content=False by default. Adding ?content=true returns the full JD HTML
    for every posting, which across ~20 boards means 7,000 descriptions, a
    three-minute fetch and a 48MB database — to score a list where all that is
    needed is the title and location. `jf apply` re-fetches the full JD from the
    posting URL for the one job actually being applied to.
    """
    url = GREENHOUSE_URL.format(token=token)
    if with_content:
        url += "?content=true"
    payload = (get_json or _json)(url)
    out: list[JobPosting] = []
    for job in _jobs(payload, "Greenhouse", "jobs"):
        location = (job.get("location") or {}).get("name", "")
        out.append(JobPosting(
            source=f"greenhouse:{token}",
            board_posting_id=str(job.get("id") or ""),
            company=company or config.company_name(token),
            title=job.get("title", ""),
            location=location,
            url=job.get("absolute_url", ""),
            description=_clean(job.get("content")),
            posted_at=(job.get("updated_at") or "")[:10],
            first_published=_iso_day(job.get("first_published")),
        ))
    return out


def lever(token: str, company: str | None = None, *, get_json=None) -> list[JobPosting]:
    payload = (get_json or _json)(LEVER_URL.format(token=token))
    out: list[JobPosting] = []
    for job in _jobs(payload, "Lever"):
        categories = job.get("categories") or {}
        out.append(JobPosting(
            source=f"lever:{token}",
            board_posting_id=str(job.get("id") or ""),
            company=company or config.company_name(token),
            title=job.get("text", ""),
            location=categories.get("location", ""),
            employment_type=categories.get("commitment") or "",
            workplace_type=job.get("workplaceType") or "",
            url=job.get("hostedUrl", ""),
            description=_clean(job.get("descriptionPlain")
                               or job.get("description")),
        ))
    return out


def ashby(token: str, company: str | None = None, *, get_json=None) -> list[JobPosting]:
    payload = (get_json or _json)(ASHBY_URL.format(token=token))
    out: list[JobPosting] = []
    for job in _jobs(payload, "Ashby", "jobs"):
        if job.get("isListed") is False:
            continue
        low, currency = _annual_floor(job.get("compensation"))
        loc = job.get("location") or ""
        workplace = job.get("workplaceType")
        out.append(JobPosting(
            source=f"ashby:{token}",
            board_posting_id=str(job.get("id") or ""),
            company=company or config.company_name(token),
            title=job.get("title", ""),
            location=loc,
            employment_type=job.get("employmentType") or "",
            workplace_type=workplace if workplace in ("Remote", "Hybrid", "OnSite") else "",
            annual_base_min=low, annual_base_currency=currency,
            url=job.get("jobUrl", ""),
            description=_clean(job.get("descriptionPlain")
                               or job.get("descriptionHtml")),
            posted_at=(job.get("publishedAt") or "")[:10],
        ))
    return out


BOARD_KINDS = ("greenhouse", "lever", "ashby")


def adapter(kind: str):
    """Resolve a board adapter by name at call time.

    Deliberately not a dict of function objects: a dict captured at import time
    freezes the references, which makes the adapters unpatchable in tests and
    silently ignores any later override.
    """
    if kind not in BOARD_KINDS:
        return None
    return globals().get(kind)


def probe(kind: str, token: str) -> tuple[bool, str]:
    """Check whether a board token is real, without ingesting anything."""
    fn = adapter(kind)
    if fn is None:
        return False, f"unknown board type {kind!r}"
    try:
        postings = fn(token)
    except Exception as exc:  # noqa: BLE001 - reported, not raised
        return False, f"{type(exc).__name__}: {exc}"
    return True, f"{len(postings)} posting(s)"
