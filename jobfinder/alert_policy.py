"""The personal rule shared by For you and phone alerts.

The catalog keeps every posting. For you shows those this rule does not exclude.
An alert additionally needs a location the saved preferences clearly support.
"""
from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

from . import config, eligibility
from .eligibility import Eligibility


def stated_minimum(title, description):
    """Experience named in the title or the description, when it is unambiguous."""
    years, _, review = eligibility._experience_requirements(description or "")
    title_years, _, _ = eligibility._experience_requirements(title)
    found = [value for value in (years, title_years) if value is not None]
    return None if review or not found else max(found)


def judge(posting, profile, *, today=None, summary_minimum=...) -> tuple[Eligibility, list[str]]:
    """The eligibility verdict and every reason that excludes the posting.

    A shortened description cannot prove a requirement, so only the minimum
    read from that summary counts. A caller with a source-specific reading
    passes it as `summary_minimum`, where None means no clear minimum.
    """
    cfg = config.ELIGIBILITY
    summary = bool(getattr(posting, "description_is_summary", False))
    text = getattr(posting, "description", "") or ""
    view = _View(posting, "" if summary else text)
    verdict = eligibility.assess(view, profile, cfg, today=today)
    if verdict.bucket == "rejected":
        checks = eligibility.explain(verdict.reasons)
        return verdict, [check["text"] for check in checks if check["kind"] == "fail"]
    if summary:
        minimum = stated_minimum(view.title, text) if summary_minimum is ... else summary_minimum
        years = eligibility.candidate_yoe(profile, cfg, today)
        if minimum is not None and years is not None and minimum > years:
            return verdict, [f"The source summary states a minimum of {minimum:g} years, "
                             "above the experience in your profile"]
    return verdict, []


class _View:
    """The fields the eligibility rules read, with the description that counts."""

    def __init__(self, posting, description):
        self.title = posting.title
        self.location = posting.location or ""
        self.workplace_type = getattr(posting, "workplace_type", "") or ""
        self.employment_type = getattr(posting, "employment_type", "") or ""
        self.description = description


def allows(posting, profile) -> bool:
    """Unclear locations wait for review. Unstated experience alone does not."""
    _, excluded = judge(posting, profile)
    if excluded or eligibility._location_ok(posting, profile)[0] != eligibility._OK:
        return False
    # A shortened description cannot qualify a job, but what it does say can exclude one.
    return eligibility.assess(posting, profile, config.ELIGIBILITY).bucket != "rejected"


def ruled_out(row, profile_for_check, *, today=None):
    """Recheck an assessed employer vacancy before using the saved decision.

    A newer profile or rule can invalidate a positive verdict. An unassessed
    manual capture remains available for the applicant's own review.
    """
    if row.get("eligibility") == "rejected":
        return True
    if not row.get("assessed_at") or not (row.get("fingerprint") or "").startswith("board:"):
        return False
    _, exclusions = judge(SimpleNamespace(**row), profile_for_check(), today=today)
    return bool(exclusions)


def revision(profile) -> str:
    """Identify the preferences behind a decision, so a later change is noticed."""
    values = (profile.target_titles, profile.avoid_titles, profile.locations,
              profile.years_experience_start, profile.custom_search, config.ELIGIBILITY)
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()


def for_snapshot(board, company, raw, profile):
    """Screen the same complete posting that the catalog will assess."""
    from .priority_prepare import _posting

    def screen(ident, observation):
        title, _, url, _, deadline = observation
        try:
            posting = _posting(board, company, raw[ident],
                               {"title": title, "url": url, "deadline": deadline})
        except (TypeError, ValueError, KeyError, AttributeError):
            return False  # Unreadable evidence waits for review. Never guess from the title.
        return allows(posting, profile)

    return screen
