"""Local daily brief. Discovery, tracker and research records remain the sources of truth."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import HTMLResponse

from .workspace_ui import workspace
from . import eligibility, market, private_pack, scoring, store, tracker
from .advisor_review import (
    INACTIVE,
    ZONE,
    ZONE_NAME,
    ResumeComparison,
    freshness,
    inactive,
    job_review,
    local_date,
    posting_freshness,
    posting_from_row,
    role_alignment,
    screen,
    timestamp,
)
from .connections import router as connections_router
from .profile import load_profile

router = APIRouter()
router.include_router(connections_router)
SHORTLIST_SIZE = 12
IMPORTED_OPENINGS_LIMIT = 100
UI = Path(__file__).with_name("ui")


def _rank(row, screening, score):
    facts = screening.freshness
    info = screening.info
    return (
        facts["observation_status"] in {"today", "recent"},
        info["source_kind"] == "official",
        facts["employer_published_today"],
        facts["first_observed_today"],
        info["market"] in {"india", "remote_india"},
        screening.gate.bucket == "eligible",
        score,
        "high_pay" in info["company_tag_keys"],
        -(facts["days_since_last_observed"] or 0),
        -row["id"],
    )


def _job_priorities(conn, profile, evidence, now):
    today = now.astimezone(ZONE).date()
    grouped = {"apply": [], "verify": []}
    newly_observed = published_today = 0
    for row in conn.execute(
        """SELECT j.*, EXISTS(
             SELECT 1 FROM applications a WHERE a.job_id=j.id
             AND (a.outcome<>'prepared' OR a.applied_at IS NOT NULL)
           ) AS already_submitted
           FROM jobs j"""
    ):
        if inactive(row, now):
            continue
        posting = posting_from_row(row)
        if not role_alignment(posting, profile):
            continue
        info = market.segment(posting, evidence=evidence)
        facts = posting_freshness(row, info, today)
        newly_observed += facts["first_observed_today"]
        published_today += facts["employer_published_today"]
        if row["already_submitted"] or row["status"] == "applied":
            continue
        if eligibility._location_ok(posting, profile)[0] == "fail":
            continue
        screening = screen(row, posting, profile, now, aligned=True, info=info, facts=facts)
        if screening.decision in grouped:
            score = row["fit_score"]
            if score is None or posting.description_is_summary:
                score, _ = scoring.fit_score(posting, profile)
            grouped[screening.decision].append((_rank(row, screening, score), row, screening))
    priorities = []
    for jobs in grouped.values():
        ranking = sorted(jobs, key=lambda entry: entry[0], reverse=True)[:SHORTLIST_SIZE]
        priorities.extend(
            job_review(row, profile, evidence, now, screening=screening)["job"]
            for _, row, screening in ranking
        )
    for rank, job in enumerate(priorities, start=1):
        job["rank"] = rank
    return priorities, {
        "priorities": len(grouped["apply"]) + len(grouped["verify"]),
        "apply": len(grouped["apply"]),
        "verify": len(grouped["verify"]),
        "newly_observed": newly_observed,
        "employer_published_today": published_today,
    }


def _followups(conn, tables, today):
    due = []
    if "tracker_details" in tables:
        pipeline = tracker.dashboard(conn, today=today.isoformat())
        due_ids = set(pipeline["due"])
        rows = pipeline["rows"]
        due.extend(
            {
                "id": row["id"], "company": row["company"], "role": row["role"],
                "due_on": row["follow_up"], "url": f"/tracker?id={row['id']}",
                "posting_url": market.public_link(row["job_url"]), "kind": "application",
            }
            for row in rows if row["id"] in due_ids
        )
        counts = pipeline["counts"]
    else:
        rows = conn.execute("SELECT outcome, applied_at, first_response_at FROM applications").fetchall()
        sent = [row for row in rows if row["applied_at"] or row["outcome"] != "prepared"]
        counts = {
            "prepared": len(rows) - len(sent), "sent": len(sent),
            "replies": sum(bool(row["first_response_at"]) for row in sent), "due": 0,
        }
    counts["interview"] = sum(row["outcome"] == "interview" for row in rows)
    if "outreach_log" in tables:
        outreach = conn.execute(
            """SELECT o.id,o.company,o.role,o.due,o.channel,j.url FROM outreach_log o
               LEFT JOIN jobs j ON j.id=o.job_id
               WHERE o.due<=? AND o.state IN ('Drafted','Sent by me')""",
            (today.isoformat(),),
        )
        due.extend(
            {
                "id": row["id"], "company": row["company"], "role": row["role"],
                "due_on": row["due"], "url": "/outreach",
                "posting_url": market.public_link(row["url"]),
                "channel": row["channel"], "kind": "outreach",
            }
            for row in outreach
        )
    due.sort(key=lambda row: (row["due_on"], row["kind"], row["id"]))
    return due, counts


def _scan_receipt(row, today):
    if row is None:
        return None
    return {**dict(row), "checked_today": local_date(row["finished"]) == today}


def _scan_health(conn, tables, now):
    today = now.astimezone(ZONE).date()
    recent = []
    success = None
    if "workbench_runs" in tables:
        recent = [
            _scan_receipt(row, today)
            for row in conn.execute("SELECT * FROM workbench_runs ORDER BY id DESC LIMIT 5")
        ]
        success = _scan_receipt(conn.execute(
            """SELECT * FROM workbench_runs WHERE finished IS NOT NULL
               AND scan_state IN ('ok','partial') AND successful>0
               ORDER BY id DESC LIMIT 1"""
        ).fetchone(), today)
    latest = recent[0] if recent else None
    status = latest["scan_state"] if latest else "not_run"
    started = timestamp(latest["started"]) if latest else None
    return {
        "status": status, "latest": latest, "recent": recent, "last_success": success,
        "stale": not (success and success["checked_today"]),
        "interrupted": bool(status == "running" and started and now - started >= timedelta(hours=2)),
    }


def _imported_research(conn, tables, today, profile):
    leads = []
    lead_count = 0
    if "research_employers" in tables:
        lead_count = conn.execute("SELECT COUNT(*) FROM research_employers").fetchone()[0]
        leads = [
            {
                "id": row["id"], "company": row["name"], "title": row["name"],
                "url": market.public_link(row["link"]), "kind": "company",
                "source": row["provenance"],
            }
            for row in conn.execute(
                """SELECT id,name,link,provenance FROM research_employers
                   ORDER BY (link=''),id DESC LIMIT ?""",
                (SHORTLIST_SIZE,),
            )
        ]
    openings = []
    if {"private_opening_evidence", "research_signals"} <= tables:
        imported = []
        for row in conn.execute(
            """SELECT e.*, s.url, s.reviewed FROM private_opening_evidence e
               JOIN research_signals s ON s.id=e.signal_id
               ORDER BY s.reviewed, e.last_observed DESC, e.signal_id DESC, e.role_key"""
        ):
            if not eligibility.matches_target_title(row["title"], profile):
                continue
            details = json.loads(row["evidence"])
            priority = re.match(r"\s*(?:P\s*)?([1-6])\b", details.get("review_priority", ""), re.I)
            imported.append((row, details, int(priority[1]) if priority else 7))
        # Prefer an unreviewed, recently observed opening. A shared page can
        # supply several requisitions with different import priorities.
        imported.sort(key=lambda entry: entry[2])
        imported.sort(
            key=lambda entry: (not entry[0]["reviewed"], entry[0]["last_observed"]),
            reverse=True,
        )
        for row, details, _ in imported[:IMPORTED_OPENINGS_LIMIT]:
            fragment = details.get("job_fragment")
            url = f"{row['url']}#{fragment}" if fragment else row["url"]
            openings.append(
                {
                    "id": row["signal_id"], "role_key": row["role_key"], "company": row["company"],
                    "title": row["title"], "url": market.public_link(url),
                    "location": row["location"], "posting_id": row["posting_id"],
                    "reviewed": bool(row["reviewed"]), "source": "Imported opening snapshot",
                    "freshness": freshness(
                        first=row["first_observed"], last=row["last_observed"],
                        published=details.get("employer_posted_at"), today=today,
                        source_date=details.get("source_modified_at"), date_kind="source modified",
                    ),
                    "publication_date_basis": details.get("publication_date_basis"),
                    "requirements": details.get("requirements"),
                    "eligibility_review": details.get("eligibility_review"),
                    "review_priority": details.get("review_priority"),
                    "advertised_compensation": details.get("advertised_compensation"),
                }
            )
    else:
        imported = []
    return {
        "lead_count": lead_count, "checked_opening_count": len(imported),
        "leads": leads, "checked_openings": openings,
    }


def build_brief(conn, profile, now):
    today = now.astimezone(ZONE).date()
    tables = private_pack.tables(conn)
    priorities, summary = _job_priorities(conn, profile, market.load_evidence(), now)
    followups, pipeline = _followups(conn, tables, today)
    imported = _imported_research(conn, tables, today, profile)
    return {
        "date": today.isoformat(), "timezone": ZONE_NAME,
        "summary": {
            **summary, "followups": len(followups),
            "checked_openings": imported["checked_opening_count"],
            "research_leads": imported["lead_count"],
        },
        "priorities": priorities, "followups": followups, "pipeline": pipeline,
        "scans": _scan_health(conn, tables, now), "private_pack": imported,
    }


@router.get("/api/brief")
def api_brief(response: Response):
    response.headers["Cache-Control"] = "no-store"
    now = datetime.now(timezone.utc)
    profile = load_profile()
    with store.session() as conn:
        return build_brief(conn, profile, now)


@router.get("/advisor", response_class=HTMLResponse)
def advisor_page():
    page = workspace((UI / "advisor.html").read_text(encoding="utf-8"), "advisor")
    style = (UI / "home.css").read_text(encoding="utf-8")
    script = (UI / "advisor.js").read_text(encoding="utf-8")
    return HTMLResponse(
        page.replace("/* SHARED_STYLE */", style).replace("/* ADVISOR_SCRIPT */", script),
        headers={"Cache-Control": "no-store"},
    )


def _review(job_id, response, comparison=None):
    response.headers["Cache-Control"] = "no-store"
    if not 0 < job_id <= 2**63 - 1:
        raise HTTPException(404, "No saved job matches that ID.")
    with store.session() as conn:
        row = store.get_job(conn, job_id)
    if row is None:
        raise HTTPException(404, "No saved job matches that ID.")
    return job_review(row, load_profile(), market.load_evidence(), datetime.now(timezone.utc), comparison)


@router.get("/api/advisor/jobs")
def api_saved_jobs(response: Response, q: str = Query(default="", max_length=180)):
    response.headers["Cache-Control"] = "no-store"
    terms = f"%{q.strip()}%"
    profile = load_profile()
    found = []
    with store.session() as conn:
        for row in conn.execute(
            f"""SELECT id,company,title,location,status FROM jobs
                WHERE {store.active_job_sql()}
                AND (company LIKE ? OR title LIKE ? OR location LIKE ?)
                ORDER BY fit_score DESC NULLS LAST, last_seen DESC, id DESC""",
            (terms, terms, terms),
        ):
            if (row["status"] in INACTIVE
                    or not eligibility.matches_target_title(row["title"], profile)):
                continue
            found.append({key: row[key] for key in ("id", "company", "title", "location")})
            if len(found) == SHORTLIST_SIZE:
                break
    return found


@router.get("/api/advisor/jobs/{job_id}")
def api_review(job_id: int, response: Response):
    return _review(job_id, response)


@router.post("/api/advisor/jobs/{job_id}")
def api_compare(job_id: int, comparison: ResumeComparison, response: Response):
    return _review(job_id, response, comparison)
