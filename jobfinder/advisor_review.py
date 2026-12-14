"""Offline screening and résumé evidence for one saved role."""

from __future__ import annotations

from dataclasses import dataclass
import re
from datetime import date, datetime, timedelta, timezone
from typing import Annotated

from pydantic import BaseModel, Field

from . import config, eligibility, market, scoring, tailor
from .discover.base import JobPosting

ZONE_NAME = "Asia/Kolkata"
# India uses UTC+05:30 year-round. This also works on Windows without tzdata.
ZONE = timezone(timedelta(hours=5, minutes=30), ZONE_NAME)
RECENT_DAYS = 7
INACTIVE = {"archived", "closed", "expired", "withdrawn", "delisted"}
GENERIC_HEADINGS = {
    "about", "benefits", "company", "experience", "minimum", "preferred",
    "qualifications", "requirements", "responsibilities", "skills", "years",
}


class ResumeComparison(BaseModel):
    resume_before: str | None = Field(default=None, max_length=100_000)
    resume_after: str | None = Field(default=None, max_length=100_000)
    keywords: list[Annotated[str, Field(max_length=100)]] | None = Field(
        default=None, max_length=30
    )


@dataclass(frozen=True, slots=True)
class Screening:
    info: dict
    freshness: dict
    gate: eligibility.Eligibility
    decision: str


def timestamp(value):
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=timezone.utc)
    except (AttributeError, TypeError, ValueError):
        return None


def local_date(value):
    if not value:
        return None
    if len(value) == 10:
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    stamp = timestamp(value)
    return stamp.astimezone(ZONE).date() if stamp else None


def freshness(*, first, last, published, today, source_date=None, date_kind=None):
    first_day = local_date(first)
    last_day = local_date(last)
    published_day = local_date(published)
    age = (today - last_day).days if last_day and last_day <= today else None
    if age is None:
        state = "unknown"
    elif age == 0:
        state = "today"
    elif age <= RECENT_DAYS:
        state = "recent"
    else:
        state = "stale"
    return {
        "first_observed": first if first_day else None,
        "last_observed": last if last_day else None,
        "employer_published": published if published_day else None,
        "first_observed_today": first_day == today,
        "employer_published_today": published_day == today,
        "source_date": source_date if local_date(source_date) else None,
        "source_date_kind": date_kind if local_date(source_date) else None,
        "days_since_last_observed": age,
        "observation_status": state,
    }


def posting_from_row(row):
    return JobPosting(
        source=row["source"],
        company=row["company"],
        title=row["title"],
        location=row["location"] or "",
        url=row["url"] or "",
        description="" if row["description_is_summary"] else row["description"] or "",
        description_is_summary=bool(row["description_is_summary"]),
        posted_at=row["posted_at"] or "",
        first_published=row["first_published"] or "",
        annual_base_min=row["annual_base_min"],
        annual_base_currency=row["annual_base_currency"] or "",
        workplace_type=row["workplace_type"] or "",
        employment_type=row["employment_type"] or "",
    )


def posting_freshness(row, market_info, today):
    published = market_info["posted_at"] if market_info["source_kind"] == "official" else ""
    return freshness(
        first=row["first_seen"],
        last=row["last_seen"],
        published=published,
        today=today,
        source_date=market_info["source_date"],
        date_kind=market_info["date_kind"],
    )


def inactive(row, now):
    expiry = row["source_expires_at"]
    return row["delisted_at"] is not None or row["status"] in INACTIVE or (
        isinstance(expiry, (int, float)) and expiry <= now.timestamp()
    )


def require_current_job(job, job_id):
    if job is None:
        raise ValueError(f"no job with id {job_id}")
    now = datetime.now(timezone.utc)
    if inactive(job, now):
        raise ValueError("This saved posting is closed or past its stated deadline.")
    facts = freshness(first=job["first_seen"], last=job["last_seen"], published=None,
                      today=now.astimezone(ZONE).date())
    if facts["observation_status"] in {"stale", "unknown"}:
        raise ValueError(
            "The saved posting needs a fresh check. Open it on the employer site "
            "and paste the current job description."
        )


def role_alignment(job, profile):
    return eligibility.matches_target_title(job.title, profile)


def _terms(items):
    seen = set()
    result = []
    for item in items:
        term = " ".join(item.split())
        key = scoring._normalise(term)
        if term and key not in seen:
            result.append(term)
            seen.add(key)
    return result


def _check(label, status, detail):
    return {"label": label, "status": status, "detail": detail}


def _experience_check(gate, profile, today):
    required = gate.required_min_years
    candidate = eligibility.candidate_yoe(profile, config.ELIGIBILITY, today)
    if required is None:
        return _check("Experience", "review", "The saved description gives no clear minimum.")
    if gate.degree_substitutable and (candidate is None or candidate < required):
        return _check(
            "Experience", "review", f"The posting allows a qualifying degree instead of {required:g} years. Confirm the degree requirement."
        )
    if required == 0:
        return _check("Experience", "pass", "The posting states no minimum professional experience.")
    if candidate is None:
        return _check(
            "Experience", "review", f"The posting requires {required:g} years. Set your qualifying employment start date to compare."
        )
    status = "pass" if candidate >= required else "fail"
    shown = int(candidate * 10) / 10
    return _check(
        "Experience", status,
        f"The posting requires {required:g} years. Your configured start date gives about {shown:.1f} years.",
    )


def _pay_review(row, posting, evidence):
    url = market.public_link(posting.url)
    records = evidence["salaries"].get((market._name(posting.company), url), ())
    declared = []
    if posting.source.partition(":")[0].lower() == "ashby" and url:
        floor, currency = row["annual_base_min"], row["annual_base_currency"]
        if market._amount(floor) and re.fullmatch(r"[A-Z]{3}", currency or ""):
            declared.append((floor, currency, url))
    declared.extend(
        (record["lower_bound"], record["currency"], record["source_url"])
        for record in records
        if re.fullmatch(r"[A-Z]{3}", record["currency"])
    )
    if not declared:
        return (
            {"annual_base_min": None, "currency": None, "target": None, "source_url": None},
            _check("Pay", "review", "No comparable annual base minimum is available."),
        )
    if len({currency for _, currency, _ in declared}) > 1:
        return (
            {"annual_base_min": None, "currency": None, "target": None, "source_url": None},
            _check("Pay", "review", "The pay sources use different currencies. Confirm the applicable range."),
        )
    floor, currency, source_url = min(declared, key=lambda entry: entry[0])
    target = evidence["thresholds"].get(currency)
    detail = f"Published annual base starts at {currency} {floor:,.0f}."
    status = "info"
    if target:
        status = "pass" if floor >= target else "review"
        comparison = "meets" if floor >= target else "is below"
        detail += f" The minimum {comparison} your {currency} {target:,.0f} target."
    return (
        {"annual_base_min": floor, "currency": currency, "target": target, "source_url": source_url},
        _check("Pay", status, detail),
    )


def _availability_check(row, job, facts, now):
    if inactive(row, now):
        return _check("Freshness", "fail", "The saved posting is marked inactive or has passed its stated deadline.")
    if not market.public_link(job.url):
        return _check("Freshness", "review", "A usable posting link is missing. Find the role on the employer's career site.")
    if facts["observation_status"] == "unknown":
        return _check("Freshness", "review", "The last local observation date is unknown. Reopen the employer posting.")
    if facts["observation_status"] == "stale":
        return _check(
            "Freshness", "review",
            f"Last observed {facts['days_since_last_observed']} days ago. Confirm the role is still accepting applications.",
        )
    detail = "The listing was observed recently."
    if facts["employer_published"] is None:
        detail += " The employer's publication date is unknown."
    return _check("Freshness", "info", detail)


def screen(row, job, profile, now, *, aligned=None, info=None, facts=None):
    today = now.astimezone(ZONE).date()
    info = info or market.segment(job)
    facts = facts or posting_freshness(row, info, today)
    gate = eligibility.assess(job, profile, config.ELIGIBILITY, today=today)
    if aligned is None:
        aligned = role_alignment(job, profile)
    if not aligned or gate.bucket == "rejected" or inactive(row, now):
        decision = "skip"
    elif (
        gate.bucket != "eligible"
        or not market.public_link(job.url)
        or facts["observation_status"] in {"unknown", "stale"}
        or info["source_kind"] != "official"
    ):
        decision = "verify"
    else:
        decision = "apply"
    return Screening(info, facts, gate, decision)


def _coverage_version(text, keywords):
    if text is None or not text.strip() or not keywords:
        return None
    percentage, matched, missing = scoring.ats_coverage(text, keywords)
    return {
        "percentage": percentage,
        "matched": matched,
        "missing": missing,
    }


def _resume_coverage(job, matched_skills, comparison):
    if not comparison or not any(
        text and text.strip() for text in (comparison.resume_before, comparison.resume_after)
    ):
        return None
    supplied = _terms(comparison.keywords or ())
    extracted = [
        term for term in tailor._fallback_keywords(job.description, limit=20)
        if term.casefold() not in GENERIC_HEADINGS
    ][:12]
    jd_terms = _terms([*matched_skills, *extracted])
    keywords = supplied or jd_terms
    before = _coverage_version(comparison.resume_before, keywords)
    after = _coverage_version(comparison.resume_after, keywords)
    delta = None
    added, removed = [], []
    if before is not None and after is not None:
        delta = round(100 * (len(after["matched"]) - len(before["matched"])) / len(keywords), 1)
        added = [word for word in after["matched"] if word in before["missing"]]
        removed = [word for word in before["matched"] if word in after["missing"]]
    return {
        "keywords": keywords,
        "source": "supplied" if supplied else ("description" if keywords else "unavailable"),
        "before": before,
        "after": after,
        "delta": delta,
        "added": added,
        "removed": removed,
    }


def _gap_prompts(checks, skills, coverage):
    prompts = [check["detail"] for check in checks if check["status"] == "review"]
    if skills:
        first = ", ".join(skills[:3])
        prompts.append(
            f"Which project shows what you did with {first}? Identify your contribution and an outcome you can verify."
        )
    if coverage and coverage["added"]:
        added = ", ".join(coverage["added"][:4])
        prompts.append(f"What existing work supports the newly visible terms {added}? Keep only terms your experience supports.")
    if coverage:
        version = coverage["after"] or coverage["before"]
        if version and version["missing"]:
            missing = ", ".join(version["missing"][:4])
            prompts.append(f"Can you support {missing} with a concrete example from your existing work?")
    return prompts


def job_review(row, profile, evidence, now, comparison=None, *, screening=None):
    job = posting_from_row(row)
    today = now.astimezone(ZONE).date()
    aligned = role_alignment(job, profile)
    screening = screening or screen(row, job, profile, now, aligned=aligned)
    info, facts, gate, decision = screening.info, screening.freshness, screening.gate, screening.decision
    score, score_reasons = scoring.fit_score(job, profile)
    description = scoring._normalise(job.description)
    skill_matches = _terms(
        skill for skill in profile.skills if scoring._contains_literal(description, skill)
    )
    gate_checks = eligibility.explain(gate.reasons)
    summary = [chip["text"] for chip in gate_checks if chip["kind"] != "pass"]
    if eligibility.is_qa_title(job.title):
        role_check = _check("Role direction", "fail", "The title describes QA or testing work.")
    elif aligned:
        role_check = _check("Role direction", "pass", "The title matches your target roles.")
    else:
        role_check = _check("Role direction", "fail", "The title falls outside your configured target roles.")

    location_status, location_detail = eligibility._location_ok(job, profile)
    location_check = _check(
        "Location", {"ok": "pass", "unknown": "review", "fail": "fail"}[location_status],
        f"{info['market_label']}. {location_detail[:1].upper()}{location_detail[1:]}.",
    )
    experience_check = _experience_check(gate, profile, today)
    pay, pay_check = _pay_review(row, job, evidence)
    available_check = _availability_check(row, job, facts, now)
    is_active = available_check["status"] != "fail"
    if skill_matches:
        skills_check = _check("Skills", "info", f"The description names {', '.join(skill_matches[:8])} from your profile.")
    elif job.description_is_summary:
        skills_check = _check("Skills", "review", "Open the full employer description to check skills and requirements.")
    elif not job.description.strip():
        skills_check = _check("Skills", "review", "Get the full job description to check skills.")
    elif not profile.skills:
        skills_check = _check("Skills", "review", "Add skills from your actual work to your local profile to check overlap.")
    else:
        skills_check = _check("Skills", "review", "No configured profile skill appears verbatim in the saved description.")
    checks = [role_check, location_check, experience_check]
    checks.extend(
        _check(
            "Seniority" if chip["topic"] == "seniority" else "Contract",
            chip["kind"] if chip["kind"] != "unsure" else "review", chip["text"],
        )
        for chip in gate_checks
        if chip["topic"] in {"seniority", "contract"}
    )
    checks.extend([skills_check, pay_check, available_check])
    if info["source_kind"] != "official":
        source_check = _check("Source", "review", "Check the original employer posting to confirm this listing.")
        checks.append(source_check)
        if decision == "verify":
            summary.append(source_check["detail"])
    if available_check["status"] in {"review", "fail"}:
        summary.insert(0, available_check["detail"])
    if experience_check["status"] == "review" and gate.bucket == "eligible":
        summary.append(experience_check["detail"])
    if not aligned:
        summary.insert(0, role_check["detail"])
    reasons = list(dict.fromkeys([*summary, *score_reasons]))
    job_id = row["id"]
    coverage = _resume_coverage(job, skill_matches, comparison)
    return {
        "job": {
            "id": job_id, "company": job.company, "title": job.title,
            "location": job.location, "url": market.public_link(job.url), "score": score,
            "eligibility": gate.bucket, "recommendation": decision, "reasons": reasons,
            "source": job.source, "source_kind": info["source_kind"], "status": row["status"],
            "is_active": is_active,
            "source_label": info["source_label"], "source_url": market.public_link(info.get("source_url")),
            "market": info["market"], "market_label": info["market_label"],
            "freshness": facts, "pay": pay, "has_description": bool(job.description.strip()),
            "description_is_summary": job.description_is_summary,
            "review_url": f"/advisor?job_id={job_id}",
            "review_api_url": f"/api/advisor/jobs/{job_id}",
            "workbench_url": f"/workbench?job_id={job_id}#tailor" if is_active else None,
        },
        "evaluation": {
            "decision": decision, "score": score, "reasons": reasons, "checks": checks,
            "skills": {"matched": skill_matches, "profile_available": bool(profile.skills)},
            "experience": {"minimum_years": gate.required_min_years},
            "gap_prompts": _gap_prompts(checks, skill_matches, coverage),
        },
        "resume_coverage": coverage,
    }
