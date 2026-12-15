"""Browse captured postings without making a network request or changing application state."""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter, OrderedDict, defaultdict
from concurrent.futures import Future
from datetime import datetime, timezone
from functools import lru_cache, wraps
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, StrictBool

from .workspace_ui import workspace
from . import alert_policy, config, eligibility, market, scoring, store, tracker, vacancy_identity
from .discover.base import html_to_text
from .hosted_access import is_hosted, require_owner
from .profile import load_profile

router = APIRouter()
_UI = Path(__file__).with_name("ui")

ROLE_LABELS = {
    "software": "Software development", "backend": "Backend", "ai_ml": "AI / ML",
    "agentic_ai": "Agentic AI", "qa": "QA / testing", "design": "Design & creative",
    "product": "Product & program", "data": "Data & analytics", "finance": "Finance & accounting",
    "hr": "People & recruiting", "operations": "Operations", "commercial": "Sales & marketing",
    "security": "Security", "infrastructure": "Infrastructure & IT", "support": "Customer support",
    "other": "Other",
}
EXPERIENCE_LABELS = {
    "entry": "0–2 years minimum", "intermediate": "Over 2–4 years minimum",
    "advanced": "Over 4 years minimum", "unknown": "Not stated / unclear",
}
WORK_MODE_LABELS = {
    "remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site", "unknown": "Not stated",
}
FACET_LABELS = {
    "role_family": ROLE_LABELS, "experience": EXPERIENCE_LABELS,
    "work_mode": WORK_MODE_LABELS, "location": market.MARKETS,
}
_ROLE_PATTERNS = {
    "agentic_ai": re.compile(r"\b(?:agentic(?: ai)?|ai agents?|llm agents?|multi[- ]agent)\b"),
    "ai_ml": re.compile(
        r"\b(?:machine learning|deep learning|artificial intelligence|applied scientist|"
        r"generative ai|gen[- ]?ai|llm|nlp|computer vision|mlops|ai/ml|ml/ai)\b|"
        r"\b(?:ai|ml)\s+(?:research(?:er)?|engineer|developer|scientist|specialist|architect)\b|"
        r"\b(?:engineer|developer|scientist)\s*[,–—/-]\s*(?:ai|ml)\b"
    ),
    "backend": re.compile(r"\b(?:back[- ]?end|server[- ]side)\b"),
    "software": re.compile(
        r"\b(?:software|full[- ]?stack|front[- ]?end|sde|swe|programmer|member of technical staff|"
        r"platform engineer|web developer|applications? developer|mobile developer|"
        r"python developer|java developer|javascript developer|ios developer|android developer)\b"
    ),
}
_BROAD_ROLE_PATTERNS = {
    "product": re.compile(r"\b(?:(?:digital )?product (?:manager|management|owner|lead|director)|"
                          r"program manager|programme manager|project manager|scrum master)\b"),
    "design": re.compile(r"\b(?:design(?:er|ers)?|artist|illustrator|creative director|"
                         r"user experience|user researcher|ux|ui designer|game art|animator)\b"),
    "security": re.compile(r"\b(?:cyber[- ]?security|information security|application security|"
                           r"security (?:engineer|ops|operation|analyst|architect|specialist)|"
                           r"security assurance|pen(?:etration)? test(?:er|ing)|appsec)\b"),
    "data": re.compile(r"\b(?:data (?:engineer|scientist|analyst|analytics|architect|steward|quality)|"
                       r"analytics|bi analyst|business intelligence|statistician)\b"),
    "infrastructure": re.compile(r"\b(?:devops|site reliability|sre|infrastructure|"
                                 r"platform engineer|it support|systems? administrator|"
                                 r"cloud engineer|network engineer|it specialist)\b"),
    "finance": re.compile(r"\b(?:financ(?:e|ial)|account(?:ing|ant)|audit(?:or)?|tax|treasury|"
                          r"actuar(?:y|ial)|payroll|controller|bookkeep(?:er|ing))\b"),
    "hr": re.compile(r"\b(?:human resources|hr(?:is|bp)?|people (?:ops|operations|partner)|"
                      r"recruit(?:er|ing|ment)|talent (?:acquisition|partner))\b"),
    "support": re.compile(r"\b(?:customer (?:support|service|success|experience)|"
                           r"support engineer|technical support|help desk|client services)\b"),
    "commercial": re.compile(r"\b(?:sales|marketing|business development|account (?:manager|executive)|"
                              r"partnerships|commercial|growth manager|advertising)\b"),
    "operations": re.compile(r"\b(?:operations|warehouse|logistics|supply chain|procurement|"
                              r"facilities|manufactur(?:ing|e)|fulfil(?:l?ment))\b"),
}

_ROLE_CONTEXT = re.compile(
    r"\b(?:engineer\w*|develop\w*|scientist\w*|research\w*|architect\w*|"
    r"programmer\w*|technical staff|sde|swe|intern\w*)\b"
)
_SKILLS = (
    "Python", "Java", "JavaScript", "TypeScript", "C++", "C#", "Rust", "Golang", "Kotlin",
    "Swift", "Scala", "Ruby", "PHP", "SQL", "HTML", "CSS", "React", "Angular", "Vue.js",
    "Node.js", "Spring Boot", "Django", "FastAPI", "Flask", "REST", "GraphQL", "gRPC",
    "PostgreSQL", "MySQL", "MongoDB", "Redis", "Kafka", "Docker", "Kubernetes", "Terraform",
    "AWS", "Azure", "GCP", "Git", "Linux", "Jenkins", "Selenium", "Playwright", "PyTorch",
    "TensorFlow", "scikit-learn", "Hugging Face", "LangChain", "LangGraph", "LlamaIndex",
    "Retrieval-augmented generation", "RAG", "LLM", "LLMs", "MCP", "Model Context Protocol",
    "Agentic AI", "AI agents", "Tool calling", "Function calling", "Vector search", "Embeddings",
    "OpenAI", "Evals", "MLOps", "Spark", "Airflow", "Excel",
    "Salesforce", "Tableau", "Power BI",
)
_PAY_HEADING = re.compile(r"\b(?:base salary|salary(?: range)?|base pay|pay range|compensation(?: range)?)\b", re.I)
_PAY_AMOUNT = re.compile(
    r"(?:[$€£₹]\s*\d|\b(?:USD|INR|EUR|GBP|CAD|AUD)\s*\d|"
    r"\d[\d,.]*(?:\s*[km])?\s*(?:USD|INR|EUR|GBP|CAD|AUD|LPA)\b)", re.I
)
_SOURCE_LABELS = {
    "greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby", "workday": "Workday",
    "oracle": "Oracle HCM", "goldman": "Goldman Sachs Careers", "amazon": "Amazon Jobs",
    "apple": "Apple Careers", "amd": "AMD Careers", "atlassian": "Atlassian Careers",
    "rss": "RSS feed", "adzuna": "Adzuna", "careerjet": "Careerjet", "unstop": "Unstop",
    "himalayas": "Himalayas", "jobsinblr": "Jobs in BLR", "private_pack": "Private opening import",
    "remotive": "Remotive", "remoteok": "Remote OK", "weworkremotely": "We Work Remotely",
    "clanx": "ClanX", "earlyapply": "EarlyApply",
    "manual": "Manual capture",
}
_STATUS_LABELS = {
    "applied": "Already applied",
    "captured": "Captured · check availability", "closed": "Closed", "expired": "Expired",
    "delisted": "No longer listed · confirm with the employer", "archived": "Archived", "withdrawn": "Withdrawn", "imported": "Imported · check employer",
}
_INACTIVE = {"closed", "expired", "archived", "withdrawn", "delisted"}
_SAFE_ID = re.compile(r"[a-zA-Z0-9_:-]{1,160}\Z")
# Keep this above the number of stored jobs. Each request reads every job in
# order, so a smaller cache evicts each entry just before it is needed again.
_CACHE_LIMIT = 50_000
_CACHE_LOCK = Lock()
_PRESENTATIONS = OrderedDict()
_PROFILE_MATCHES = OrderedDict()


def _catalog_id(fingerprint):
    if _SAFE_ID.fullmatch(fingerprint) and not fingerprint.startswith("opaque-"):
        return fingerprint
    return "opaque-" + hashlib.sha256(fingerprint.encode()).hexdigest()


def _digest(values):
    encoded = json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).digest()


def _cached(cache, key, create):
    # Only derived values are retained. Keys cover all the current inputs,
    # and bookmarks and expiration are applied separately on every request.
    with _CACHE_LOCK:
        if key in cache:
            cache.move_to_end(key)
            return cache[key]
    value = create()
    with _CACHE_LOCK:
        cache[key] = value
        if len(cache) > _CACHE_LIMIT:
            cache.popitem(last=False)
    return value


class Bookmark(BaseModel):
    saved: StrictBool


@router.get("/jobs", response_class=HTMLResponse)
def catalog_page():
    capture = '' if is_hosted() else (
        '<a class="button header-import capture" href="/autofill#capture">'
        '<svg class="icon" aria-hidden="true"><use href="#i-file"/></svg>Capture job</a>')
    return (workspace(_UI.joinpath("catalog.html").read_text(encoding="utf-8"), "jobs")
            .replace("{{CAPTURE}}", capture)
            .replace("{{REVIEW_CSS}}", _UI.joinpath("job_review.css").read_text(encoding="utf-8"))
            .replace("{{CATALOG_CSS}}", _UI.joinpath("catalog.css").read_text(encoding="utf-8"))
            .replace("{{CATALOG_JS}}", _UI.joinpath("catalog.js").read_text(encoding="utf-8"))
            .replace("/* JOB REVIEW */", _UI.joinpath("job_review.js").read_text(encoding="utf-8")))


def role_family(title):
    normalized = scoring._normalise(title)
    # Security testing is a distinct specialty. Software testing belongs in QA.
    if _BROAD_ROLE_PATTERNS["security"].search(normalized):
        return "security"
    if eligibility.is_qa_title(title):
        return "qa"
    normalized = re.sub(r"\b(sde|swe)([1-5]|i{1,3}|iv|v)\b", r"\1 \2", normalized)
    if _ROLE_PATTERNS["agentic_ai"].search(normalized) and (
            _ROLE_CONTEXT.search(normalized) or re.search(r"\b(?:specialist|consultant|lead)\b", normalized)):
        return "agentic_ai"
    if _ROLE_CONTEXT.search(normalized):
        for family in ("ai_ml", "backend"):
            if _ROLE_PATTERNS[family].search(normalized):
                return family
    for family, pattern in _BROAD_ROLE_PATTERNS.items():
        if pattern.search(normalized):
            return family
    if _ROLE_CONTEXT.search(normalized) and _ROLE_PATTERNS["software"].search(normalized):
        return "software"
    return "other"


def _work_mode(row):
    mode = re.sub(r"[^a-z]", "", market.field(row, "workplace_type").lower())
    if mode in {"remote", "hybrid", "onsite"}:
        return mode
    location = market.field(row, "location")
    if re.search(r"\bhybrid\b", location, re.I):
        return "hybrid"
    if re.search(r"\b(?:on[- ]?site|in[- ]office|in[- ]person)\b", location, re.I):
        return "onsite"
    if re.search(r"\b(?:remote|work from home|wfh)\b", location, re.I):
        return "remote"
    return "unknown"


def _status(row, now):
    if row.get("status") in _INACTIVE:
        return row["status"]
    if row.get("delisted_at"):
        return "delisted"
    expiry = row.get("source_expires_at")
    if isinstance(expiry, (float, int)) and expiry <= now:
        return "expired"
    return "imported" if row["source"] in {"private_pack", "jobsinblr"} else "captured"


def _optional_date(value):
    if not isinstance(value, str) or not value:
        return ""
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return ""
    return value


def _experience(row):
    # Analyze title separately. A preceding descriptive heading can otherwise
    # change how the shared parser interprets a standalone experience range.
    title = row["title"]
    description = row.get("requirements") or row.get("description") or ""
    stated, alternative, review = eligibility._experience_requirements(description)
    if row.get("source") == "jobsinblr":
        explicit = re.search(r"^Experience:\s*([^\n]+)", description, re.M)
        if explicit:
            explicit_years, explicit_alternative, explicit_review = eligibility._experience_requirements(explicit[1])
            if explicit_years is not None or explicit_alternative is not None or explicit_review:
                stated, alternative, review = explicit_years, explicit_alternative, explicit_review
    title_years, _, _ = eligibility._experience_requirements(title)
    years = max((v for v in (stated, title_years) if v is not None), default=None)
    if years is None or review:
        evidence = review or (f"{alternative:g} years may be an alternative to a degree"
                              if alternative is not None else "")
        return "unknown", evidence, None
    if years == 0:
        label = "Early-career wording or no minimum experience stated"
    else:
        label = f"At least {years:g} years stated"
    key = "entry" if years <= 2 else "intermediate" if years <= 4 else "advanced"
    return key, label, years


def _pay(row):
    imported = row.get("advertised_compensation", "")
    if imported:
        return imported
    floor, currency = row.get("annual_base_min"), row.get("annual_base_currency") or ""
    if (isinstance(floor, (int, float)) and floor > 0 and math.isfinite(floor)
            and re.fullmatch(r"[A-Z]{3}", currency)):
        amount = f"{floor:,.2f}".rstrip("0").rstrip(".")
        return f"Annual base from {currency} {amount}"
    text = row.get("description") or ""
    for line in text.splitlines():
        normalized = " ".join(line.split())
        if 0 < len(normalized) <= 240 and _PAY_HEADING.search(normalized) and _PAY_AMOUNT.search(normalized):
            return normalized
    return ""


def _company_scope(conn, tables, company):
    if company is None:
        return "", "", ()
    key = vacancy_identity.company_key(company)
    if hasattr(conn, "create_function"):
        conn.create_function("vacancy_company", 1, vacancy_identity.company_key, deterministic=True)
        return " WHERE vacancy_company(company)=?", " WHERE vacancy_company(e.company)=?", (key,)

    # Remote libSQL cannot run a Python SQLite function. Compare the distinct
    # names in Python so Unicode case folding and whitespace match local SQLite.
    # Only matching employers' descriptions and private evidence cross the wire.
    names = """SELECT company FROM jobs UNION SELECT company FROM market_catalog
               UNION SELECT company FROM vacancy_source_history"""
    if "private_opening_evidence" in tables:
        names += " UNION SELECT company FROM private_opening_evidence"
    aliases = [row[0] for row in conn.execute(names) if vacancy_identity.company_key(row[0]) == key]
    predicate = " IN (SELECT value FROM json_each(?))"
    return " WHERE company" + predicate, " WHERE e.company" + predicate, (json.dumps(aliases),)


def _raw_rows(conn, company=None):
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    clause, private_clause, args = _company_scope(conn, tables, company)
    history = defaultdict(list)
    for record in conn.execute("SELECT * FROM vacancy_source_history" + clause, args):
        item = dict(record)
        history[item.pop("fingerprint"), vacancy_identity.company_key(item.pop("company"))].append(item)
    captures = {row["fingerprint"]: dict(row) for row in conn.execute("SELECT * FROM market_catalog" + clause, args)}
    for record in conn.execute("SELECT * FROM jobs" + clause, args):
        job = dict(record)
        fp = job["fingerprint"]
        if fp.startswith("historical:"):
            continue
        if (fp not in captures and job["source"].split(":", 1)[0] in ("manual", "history")
                and not market.public_link(job["url"])):
            continue
        capture = captures.pop(fp, None)
        if capture:
            if not job["description"] and capture["description"]:
                job["description"] = capture["description"]
                job["description_is_summary"] = capture["description_is_summary"]
            for key in ("location", "url", "posted_at", "first_published", "source_expires_at",
                        "workplace_type", "annual_base_min", "annual_base_currency"):
                if not job.get(key) and capture["source"] == job["source"]:
                    job[key] = capture[key]
            if capture["source"] == job["source"]:
                job["req_id"] = job.get("req_id") or capture["req_id"]
                job["employment_type"] = job.get("employment_type") or capture["employment_type"]
                job["requisition_id"] = job["requisition_id"] or capture["requisition_id"]
            job["first_seen"] = min(job["first_seen"], capture["first_seen"])
            job["last_seen"] = max(job["last_seen"], capture["last_seen"])
        job["catalog_id"] = _catalog_id(fp)
        job["job_id"] = job["id"]
        job["source_history"] = history[fp, vacancy_identity.company_key(job["company"])]
        yield job
    for fp, row in captures.items():
        row["catalog_id"] = _catalog_id(fp)
        row["source_history"] = history[fp, vacancy_identity.company_key(row["company"])]
        yield row
    if "private_opening_evidence" in tables:
        for row in conn.execute("""
            SELECT e.*, s.url, s.reviewed FROM private_opening_evidence e
            JOIN research_signals s ON s.id = e.signal_id
        """ + private_clause, args):
            evidence = json.loads(row["evidence"])
            url = row["url"]
            if evidence.get("job_fragment"):
                url += "#" + evidence["job_fragment"]
            yield {
                **evidence, "catalog_id": _catalog_id(f"import:{row['signal_id']}:{row['role_key']}"),
                "source": "private_pack", "title": row["title"], "company": row["company"],
                "location": row["location"], "url": url, "req_id": row["posting_id"],
                "first_seen": row["first_observed"], "last_seen": row["last_observed"],
                "review_status": "Reviewed in research inbox" if row["reviewed"] else "Needs review",
            }


def _rows(conn, company=None):
    return vacancy_identity.project(_raw_rows(conn, company))


def _submitted(conn, candidates=None):
    # Include manually recorded applications without changing their link or receipt.
    submitted = {_catalog_id(key) for key in tracker.submitted_fingerprints(conn)}
    manual = tracker.manual_submissions(conn)
    if manual:
        for job in _rows(conn) if candidates is None else candidates:
            links = manual.get(vacancy_identity.company_key(job["company"]))
            if links and not job["identity_review"] and any(
                    tracker.posting_key(url) in links for url in (job["url"], *job["_cross_urls"]) if url):
                submitted.add(job["catalog_id"])
    return submitted


def vacancy_alias_index(conn):
    return vacancy_identity.AliasIndex(_rows(conn))


def vacancy_aliases(conn, company, url):
    return vacancy_identity.AliasIndex(_rows(conn, company)).lookup(company, url)


def _personalize(row, profile, now):
    title = row["title"]
    if not eligibility.matches_target_title(title, profile):
        reason = "This is a QA or testing role" if eligibility.is_qa_title(title) else "Outside your target titles"
        return False, 0, [reason]
    text = row.get("requirements") or row.get("description") or ""
    is_summary = bool(row.get("description_is_summary"))
    opening = SimpleNamespace(title=title, location=row.get("location") or "", description=text,
                              description_is_summary=is_summary, workplace_type=row.get("workplace_type"),
                              employment_type=row.get("employment_type"))
    verdict, excluded = alert_policy.judge(
        opening, profile, today=now, summary_minimum=_experience(row)[2] if is_summary else None)
    if excluded:
        return False, 0, excluded
    checks = eligibility.explain(verdict.reasons)
    if eligibility.bengaluru_remote(profile):
        # Keep unclear or worldwide locations reviewable in All jobs without
        # promoting them as matches for an India-specific remote search.
        uncertain = [c["text"] for c in checks if c["topic"] == "location" and c["kind"] == "unsure"]
        if uncertain:
            return False, 0, uncertain
    targets = [term for term in profile.target_titles
               if scoring._contains_literal(scoring._normalise(title), term)]
    matches = [f"Target title: {targets[0]}" if targets else "Matches a target title"]
    matches.extend(check["text"] for check in checks if check["topic"] != "seniority"
                   and not (is_summary and check["topic"] == "years"))
    if is_summary:
        matches.append("Check the employer posting for the full experience and skill requirements")
    overlap = _skills(text, tuple(profile.skills))
    if overlap:
        matches.append(f"Your skills mentioned: {', '.join(overlap[:5])}")
    priority = (30 if verdict.bucket == "eligible" and not is_summary else 20) + min(8, len(overlap))
    return True, priority, matches


def _profile_key(profile, now):
    return _digest((profile.target_titles, profile.avoid_titles, profile.locations, profile.skills,
                    profile.years_experience_start, profile.custom_search, config.ELIGIBILITY,
                    now.date().isoformat()))


@lru_cache(maxsize=16)
def _skill_pattern(vocabulary):
    labels = {scoring._normalise(skill).strip(): skill for skill in reversed(vocabulary) if skill.strip()}
    literals = "|".join(re.escape(term) for term in sorted(labels, key=len, reverse=True))
    return labels, re.compile(r"(?<![\w+#])(?:" + literals + r")(?![\w+#])")


def _skills(text, vocabulary=_SKILLS):
    if not text or not vocabulary:
        return []
    labels, pattern = _skill_pattern(vocabulary)
    hits = {result[0] for result in pattern.finditer(scoring._normalise(text))}
    return [labels[key] for key in reversed(labels) if key in hits]


def _presentation(row):
    family = role_family(row["title"])
    description = row.get("description") or ""
    requirements = row.get("requirements") or ""
    assessment_text = requirements or description
    experience, experience_evidence, _ = _experience(row)
    info = market.segment({**row, "description": assessment_text})
    source, _, feed = row["source"].partition(":")
    source_label = _SOURCE_LABELS.get(source, source)
    if feed:
        source_label = f"{source_label} · {feed}"
    posted = _optional_date(info["posted_at"])
    source_date = _optional_date(info["source_date"])
    date_kind = info["date_kind"] if source_date else ""
    if source == "private_pack":
        posted = _optional_date(row.get("employer_posted_at"))
        source_date = _optional_date(row.get("source_modified_at"))
        date_kind = "updated" if source_date else ""
    mode = _work_mode(row)
    job_id = row.get("job_id")
    return {
        "id": row["catalog_id"], "title": row["title"], "company": row["company"],
        "location": row.get("location") or "", "market": info["market"],
        "market_label": info["market_label"], "role_family": family,
        "role_family_label": ROLE_LABELS[family], "experience": experience,
        "experience_label": EXPERIENCE_LABELS[experience], "experience_evidence": experience_evidence,
        "work_mode": mode, "work_mode_label": WORK_MODE_LABELS[mode],
        "pay": _pay(row), "source": row["source"], "source_label": source_label,
        "source_kind": "discovery" if source == "jobsinblr" else info["source_kind"],
        "source_kind_label": "Secondary public job board" if source == "jobsinblr" else info["source_label"],
        "url": market.public_link(row.get("url")),
        "first_seen": _optional_date(row.get("first_seen")),
        "last_seen": _optional_date(row.get("last_seen")), "source_date": source_date,
        "date_kind": date_kind, "posted_at": posted,
        "publication_date_basis": row.get("publication_date_basis", ""),
        "description_is_summary": bool(row.get("description_is_summary")),
        "workbench_url": f"/workbench?job_id={job_id}#tailor" if job_id else "",
        "review_status": row.get("review_status", ""), "eligibility_review": row.get("eligibility_review", ""),
        "employment_type": row.get("employment_type") or "", "posting_id": row.get("req_id") or "",
        "requisition_id": row.get("requisition_id") or "",
    }



def _profile_fit(personal, status):
    # The rank is a categorical match signal, never a probability of hiring.
    if personal is None or status in _INACTIVE or status == "applied":
        return "unavailable"
    if not personal[0]:
        return "outside"
    return "matches" if personal[1] >= 30 else "review"


def _item(row, presentation, status, saved, personal, *, detail=False):
    _, priority, reasons = personal if personal else (False, 0, [])
    return {
        **presentation, "status": status, "status_label": _STATUS_LABELS[status],
        "saved": not saved.isdisjoint(row["alias_ids"]),
        "profile_fit": _profile_fit(personal, status),
        "identity_review": row["identity_review"], "source_count": len({s["source"] for s in row["provenance"]}),
        **({"provenance": row["provenance"], "alias_ids": row["alias_ids"]} if detail else {}), "_priority": priority, "match_reasons": reasons,
        "description": (row.get("description") or "") if detail else "",
        "requirements": (row.get("requirements") or "") if detail else "",
        "_display_text": row.get("requirements") or row.get("description") or "",
        "workbench_url": presentation["workbench_url"] if status not in _INACTIVE else "",
    }


def _public_item(item):
    # These fields are not used for filtering or sorting. Extract them only for
    # the requested page and keep the full text out of the presentation cache.
    text = item["_display_text"]
    plain = html_to_text(text) if re.search(r"</?[a-z][^>]*>", text, re.I) else text
    summary = " ".join(plain.split())
    if len(summary) > 230:
        summary = summary[:231].rsplit(" ", 1)[0] + "…"
    public = {key: value for key, value in item.items() if not key.startswith("_")}
    return {**public, "summary": summary, "skills": _skills(text)[:16]}


def _saved_ids(conn):
    return {row[0] for row in conn.execute("SELECT catalog_id FROM catalog_bookmarks")}


def _profile():
    try:
        return load_profile()
    except (OSError, ValueError):
        raise HTTPException(422, "Could not read the local search profile. Check your profile settings.") from None


def _matches(item, filters, *, except_field=None):
    return all(not value or field == except_field or item[field] == value
               for field, value in filters.items())


def _matches_preset(item, preset, evidence):
    if preset == "ai":
        return item["role_family"] in {"ai_ml", "agentic_ai"}
    if preset in {"sde", "backend"}:
        return item["role_family"] == ("software" if preset == "sde" else "backend")
    if preset == "international_remote":
        # A market label identifies geography, not the candidate's work authorization.
        return item["market"] in {"remote_worldwide", "remote_us", "remote_other"}
    if preset in {"startups", "enterprise"}:
        kind = "startup" if preset == "startups" else "fortune500"
        return kind in market.segment(item, evidence=evidence)["company_tag_keys"]
    return True


def _sort_catalog(items, sort, direction):
    # A stable tie-breaker keeps records fixed across pages. Unknown dates go last
    # in both directions, including on mixed feeds with offsets and date-only values.
    def timestamp(value):
        if not value:
            return float("-inf")
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).timestamp()

    items.sort(key=lambda item: item["id"])
    if sort != "newest":
        items.sort(key=lambda item: timestamp(item["first_seen"]), reverse=True)
    field = {"newest": "first_seen", "posted": "posted_at", "updated": "last_seen"}.get(sort)
    reverse = direction == "desc" if direction else bool(field or sort == "relevance")
    if field:
        items.sort(key=lambda item: timestamp(item[field]), reverse=reverse)
        if not reverse:
            items.sort(key=lambda item: not item[field])
    elif sort == "relevance":
        items.sort(key=lambda item: item["_priority"], reverse=reverse)
    elif sort == "title":
        items.sort(key=lambda item: (item["title"].casefold(), item["company"].casefold()), reverse=reverse)
    else:
        field = {"source": "source_label", "mode": "work_mode_label"}.get(sort, sort)
        items.sort(key=lambda item: item[field].casefold(), reverse=reverse)
        items.sort(key=lambda item: not item[field])


def _one_local_catalog_read(fn):
    """Share concurrent identical reads, without caching stale lists or sharing hosted data."""
    in_flight = {}
    guard, reader = Lock(), Lock()

    @wraps(fn)
    def wrapped(*args, **kwargs):
        if config.hosted():
            return fn(*args, **kwargs)
        key = (config.DB_PATH, args, tuple(sorted(kwargs.items())))
        with guard:
            pending = in_flight.get(key)
            first = pending is None
            if first:
                pending = in_flight[key] = Future()
        if not first:
            return pending.result()
        try:
            # Projecting all employer rows can be expensive. A cancelled browser
            # request does not cancel synchronous work in a FastAPI worker.
            with reader:
                result = fn(*args, **kwargs)
            pending.set_result(result)
            return result
        except BaseException as exc:
            pending.set_exception(exc)
            raise
        finally:
            with guard:
                in_flight.pop(key, None)

    return wrapped


@router.get("/api/catalog/jobs")
@_one_local_catalog_read
def catalog_jobs(
    view: Literal["for_you", "all"] = "for_you",
    q: str = Query("", max_length=150),
    role_family: str = "",
    experience: str = "",
    work_mode: str = "",
    location: str = "",
    sort: Literal["newest", "relevance", "title", "company", "location", "mode", "source",
                  "posted", "updated", "status"] | None = None,
    direction: Literal["asc", "desc"] | None = None,
    preset: Literal["ai", "sde", "backend", "startups", "enterprise", "international_remote"] | None = None,
    explain: bool = False,
    saved: bool = False,
    limit: int = Query(24, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    selections = {"role_family": role_family, "experience": experience, "work_mode": work_mode,
                  "market": location}
    if any(value and value not in FACET_LABELS["location" if field == "market" else field]
           for field, value in selections.items()):
        raise HTTPException(422, "Unknown catalog filter.")
    evidence = market.load_evidence() if preset in {"startups", "enterprise"} else None
    profile = _profile() if view == "for_you" else None
    now = datetime.now(timezone.utc)
    profile_key = _profile_key(profile, now) if profile else None
    timestamp = now.timestamp()
    terms = scoring._normalise(q).split()
    items = []
    counts = {field: Counter() for field in selections}
    with store.session() as conn:
        conn.execute("BEGIN")
        bookmarks = _saved_ids(conn)
        rows = list(_rows(conn))
        submitted = _submitted(conn, rows)
        for row in rows:
            if saved and bookmarks.isdisjoint(row["alias_ids"]):
                continue
            if terms:
                fields = [str(row.get(key) or "") for key in (
                    "title", "company", "location", "description", "requirements", "req_id", "source",
                )]
                for observation in row["provenance"]:
                    fields.extend((observation["source"], observation["posting_id"], observation["url"]))
                searchable = scoring._normalise(" ".join(fields))
                if not all(term in searchable for term in terms):
                    continue
            status = _status(row, timestamp)
            if status not in _INACTIVE and not submitted.isdisjoint(row["alias_ids"]):
                status = "applied"
            if profile and (status in _INACTIVE or status == "applied"):
                continue
            key = _digest(row)
            personal = None
            if profile:
                personal = _cached(_PROFILE_MATCHES, (key, profile_key),
                                   lambda: _personalize(row, profile, now))
                if not personal[0]:
                    continue
            presentation = _cached(_PRESENTATIONS, key, lambda: _presentation(row))
            if preset and not _matches_preset(presentation, preset, evidence):
                continue
            item = _item(row, presentation, status, bookmarks, personal)
            if explain and not profile and status not in _INACTIVE and status != "applied":
                # Defer assessment until after paging to keep All jobs cheap.
                item["_assessment"] = (row, key)
            for field in selections:
                if _matches(item, selections, except_field=field):
                    counts[field][item[field]] += 1
            if _matches(item, selections):
                # Title/company search results lead when sorting by relevance.
                if terms:
                    heading = scoring._normalise(f"{item['title']} {item['company']}")
                    item["_priority"] += sum(term in heading for term in terms) * 100
                items.append(item)
    sort = sort or ("relevance" if view == "for_you" or terms else "newest")
    _sort_catalog(items, sort, direction)
    page = items[offset:offset + limit]
    if explain and not profile:
        try:
            profile = load_profile()
        except (OSError, ValueError):
            profile = None
        profile_key = _profile_key(profile, now) if profile else None
        for item in page:
            assessment = item.pop("_assessment", None)
            if assessment and profile:
                row, key = assessment
                personal = _cached(_PROFILE_MATCHES, (key, profile_key),
                                   lambda: _personalize(row, profile, now))
                item["profile_fit"] = _profile_fit(personal, item["status"])
                item["match_reasons"] = personal[2]
    facets = {}
    for field, labels in FACET_LABELS.items():
        key = "market" if field == "location" else field
        facets[field] = [{"value": value, "label": label, "count": counts[key][value]}
                         for value, label in labels.items()]
    return {"jobs": [_public_item(item) for item in page], "total": len(items), "catalog_total": len(rows),
            "limit": limit, "offset": offset, "facets": facets, "view": view}


def _lookup(conn, job_id):
    if not _SAFE_ID.fullmatch(job_id):
        raise HTTPException(404, "Captured posting was not found.")
    # Projection edges cannot cross employers. Retrieve only the affected
    # company's observations for a detail, bookmark or preparation request.
    company = None
    if imported := re.fullmatch(r"import:(\d{1,19}):([0-9a-f]{64})", job_id):
        if int(imported[1]) >= 2**63 or not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='private_opening_evidence'").fetchone():
            raise HTTPException(404, "Captured posting was not found.")
        record = conn.execute("SELECT company FROM private_opening_evidence WHERE signal_id=? AND role_key=?",
                              (int(imported[1]), imported[2])).fetchone()
    elif not job_id.startswith("opaque-"):
        record = conn.execute("SELECT company FROM jobs WHERE fingerprint=? UNION ALL "
                              "SELECT company FROM market_catalog WHERE fingerprint=? LIMIT 1",
                              (job_id, job_id)).fetchone()
    elif re.fullmatch(r"opaque-[0-9a-f]{64}", job_id):
        record = None  # Legacy fingerprints may contain URLs and must be hashed locally.
    else:
        raise HTTPException(404, "Captured posting was not found.")
    if record:
        company = record[0]
    elif not job_id.startswith("opaque-"):
        raise HTTPException(404, "Captured posting was not found.")
    row = next((item for item in _rows(conn, company) if job_id in item["alias_ids"]), None)
    if row is None:
        raise HTTPException(404, "Captured posting was not found.")
    return row


def _single(row, bookmarks, submitted=frozenset()):
    now = datetime.now(timezone.utc)
    status = _status(row, now.timestamp())
    if status not in _INACTIVE and not submitted.isdisjoint(row["alias_ids"]):
        status = "applied"
    key = _digest(row)
    presentation = _cached(_PRESENTATIONS, key, lambda: _presentation(row))
    personal = None
    if status in _INACTIVE or status == "applied":
        personal = False, 0, [_STATUS_LABELS[status]]
    else:
        try:
            profile = load_profile()
        except (OSError, ValueError):
            profile = None
        if profile is not None:
            personal = _cached(_PROFILE_MATCHES, (key, _profile_key(profile, now)),
                               lambda: _personalize(row, profile, now))
    job = _public_item(_item(row, presentation, status, bookmarks, personal, detail=True))
    job["market_evidence"] = market.segment(row, evidence=market.load_evidence())["proofs"]
    return {"job": job}


@router.get("/api/catalog/jobs/{job_id}")
def catalog_job(job_id: str):
    with store.session() as conn:
        conn.execute("BEGIN")
        row = _lookup(conn, job_id)
        saved = _saved_ids(conn)
        submitted = _submitted(conn, [row])
    return _single(row, saved, submitted)


@router.get("/api/catalog/jobs/{job_id}/review", dependencies=[Depends(require_owner)])
def job_review(job_id: str):
    """Only the owner can read résumé lines and relationship hints for the selected job."""
    from . import job_insights

    with store.session() as conn:
        conn.execute("BEGIN")
        job = _lookup(conn, job_id)
        info = job_insights.insights(conn, job)
    return JSONResponse({"job_id": job["catalog_id"], **info},
                        headers={"Cache-Control": "private, no-store"})


@router.post("/api/catalog/jobs/{job_id}/bookmark")
def set_bookmark(job_id: str, change: Bookmark):
    with store.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _lookup(conn, job_id)
        if change.saved:
            if _saved_ids(conn).isdisjoint(row["alias_ids"]):
                conn.execute("INSERT INTO catalog_bookmarks VALUES (?,?)", (row["catalog_id"], store.now()))
        else:
            conn.executemany("DELETE FROM catalog_bookmarks WHERE catalog_id=?",
                             ((key,) for key in row["alias_ids"]))
        submitted = _submitted(conn, [row])
    return _single(row, {job_id} if change.saved else set(), submitted)
