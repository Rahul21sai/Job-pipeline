"""Local web UI over the same core.

Every route calls the same functions the CLI does: tailor.run, store, scoring.
The UI is a skin, never a fork. Nothing here reimplements pipeline logic.

Run with:  python jf.py serve
"""
from __future__ import annotations

import asyncio
import json
import hmac
import re
import threading
from contextlib import asynccontextmanager
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from . import (collection, compiler, config, eligibility, llm, market, notify, referrals,
               store, tailor, workbench)
from .advisor import router as advisor_router
from .advisor_review import require_current_job as _require_current_job
from .agent_cycle import router as agent_cycle_router
from .agent_screen import router as agent_screen_router
from .agent_team import router as agent_team_router
from .approvals import router as approvals_router
from .work_inbox import router as work_inbox_router
from .autofill import router as autofill_router
from .first_visit import router as first_visit_router
from .portal import router as portal_router
from .autofill_screen import router as autofill_screen_router
from .browser_assistant import router as browser_assistant_router
from .blr_import import router as blr_import_router
from .catalog import router as catalog_router
from .company_compare import router as company_compare_router
from .collection_web import router as collection_router
from .coverage_web import router as coverage_router
from .connector_setup import callback as gmail_callback, gmail_return, router as connector_setup_router
from .resume_workspace import router as resume_router
from .schedule_ui import router as schedule_screen_router
from .monitor_ui import router as monitor_router
from .setup_web import router as setup_screen_router
from .discover import details
from .intake_web import router as intake_web_router
from .leads import router as leads_router
from .market_web import router as market_router
from .onboarding import build_profile_router
from .profile import load_profile, search_preferences_path, search_settings
from .source_status import router as source_status_router
from .workflow_agent import router as workflow_agent_router
from .workspace_ui import workspace
from .tracker_web import router as tracker_router

@asynccontextmanager
async def lifespan(_app):
    if config.hosted():
        yield  # Hosted work is awaited by requests and the daily Vercel cron.
        return
    from . import employer_jobs
    employer_jobs.prewarm()
    if getattr(_app.state, "local_workers", None):
        # The Windows supervisor owns a dedicated collector, even during UI restarts.
        yield
        return
    worker = collection.start_worker()
    try:
        yield
    finally:
        await asyncio.to_thread(collection.stop_worker, worker)


app = FastAPI(title="RoleTrail", lifespan=lifespan)
app.include_router(workflow_agent_router)
app.include_router(agent_screen_router)
app.include_router(agent_cycle_router)
app.include_router(agent_team_router)
app.include_router(approvals_router)
app.include_router(work_inbox_router)
app.include_router(autofill_router)
app.include_router(first_visit_router)
app.include_router(portal_router)
app.include_router(autofill_screen_router)
app.include_router(browser_assistant_router)
app.include_router(collection_router)
app.include_router(coverage_router)
app.include_router(schedule_screen_router)
app.include_router(monitor_router)
app.include_router(connector_setup_router)
app.include_router(setup_screen_router)
app.include_router(resume_router)
app.include_router(advisor_router)
app.include_router(blr_import_router)
app.include_router(catalog_router)
app.include_router(company_compare_router)
app.include_router(intake_web_router)
app.include_router(leads_router)
app.include_router(market_router)
app.include_router(source_status_router)
app.include_router(build_profile_router())
app.include_router(tracker_router)


@app.get("/assets/fonts/{font}", include_in_schema=False)
def workspace_font(font: str):
    if font not in {"inter.woff2", "geist-mono.woff2"}:
        raise HTTPException(status_code=404)
    return FileResponse(Path(__file__).parent / "ui" / "fonts" / font, media_type="font/woff2",
                        headers={"Cache-Control": "private, max-age=604800"})


_AUTHORITY = re.compile(r"(?:[a-z0-9.-]+|\[[a-f0-9:]+\])(?::[0-9]{1,5})?", re.I | re.ASCII)


def _request_origin(request: Request) -> str | None:
    hosts = request.headers.getlist("host")
    scheme = request.scope["scheme"]
    if len(hosts) != 1 or scheme not in {"http", "https"}:
        return None
    authority = hosts[0].lower()
    if not _AUTHORITY.fullmatch(authority):
        return None
    try:
        url = urlsplit(f"{scheme}://{authority}")
        host, port = url.hostname, url.port
    except ValueError:
        return None

    # Browsers omit the default port in Origin, even if a proxy includes it in Host.
    netloc = f"[{host}]" if ":" in host else host
    default_port = 443 if scheme == "https" else 80
    origin = f"{scheme}://{netloc}" if port in {None, default_port} else f"{scheme}://{netloc}:{port}"
    if host == "localhost":
        return origin
    try:
        if ip_address(host).is_loopback:
            return origin
    except ValueError:
        pass

    # An authenticated HTTPS proxy must preserve Host and supply the real scheme.
    proxy_origins = config.env("JF_ALLOWED_ORIGINS").split(",")
    allowed = {value.strip().lower() for value in proxy_origins}
    if config.hosted():
        from .hosted_auth import allowed_origins

        allowed = allowed_origins()
    if scheme == "https" and origin in allowed:
        return origin
    return None


@app.middleware("http")
async def private_workspace(request: Request, call_next):
    """Reject untrusted host names and cross-origin requests before accessing data."""
    expected = _request_origin(request)
    origins = request.headers.getlist("origin")
    fetch_sites = request.headers.getlist("sec-fetch-site")
    google_return = expected is not None and gmail_return(request)
    top_level_return = (
        google_return and fetch_sites == ["cross-site"]
        and request.headers.getlist("sec-fetch-mode") == ["navigate"]
        and request.headers.getlist("sec-fetch-dest") == ["document"]
    )
    if expected is None:
        response = JSONResponse({"detail": "Unrecognized RoleTrail host."}, 400)
    elif ((origins and origins != [expected])
          or (fetch_sites and fetch_sites not in (["none"], ["same-origin"])
              and not top_level_return)):
        response = JSONResponse({"detail": "Open RoleTrail directly to access this workspace."}, 403)
    else:
        response = None
        if config.hosted():
            from . import hosted_auth

            response = hosted_auth.authorize(request, expected)
            if response is None:
                missing = [key for key in ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN")
                           if not config.env(key)]
                if missing:
                    response = JSONResponse(
                        {"detail": "Hosted storage is not configured. No local fallback is used."},
                        503)
        if response is None:
            response = gmail_callback(request) if google_return else await call_next(request)

    if request.url.path.startswith("/assets/fonts/") and response.status_code == 200:
        response.headers["Cache-Control"] = "private, max-age=604800"
    else:
        response.headers["Cache-Control"] = "no-store"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"  # Workbench embeds its own PDF preview.
    return response


# Long-running work (a find sweep, a tailor) is pushed to a thread so the page
# stays responsive; progress is polled from /api/task.
_TASKS: dict[str, dict] = {}
_LOCK = threading.Lock()


def _set_task(name: str, **fields) -> None:
    if config.hosted():
        from . import hosted_tasks

        hosted_tasks.update(name, **fields)
        return
    with _LOCK:
        _TASKS.setdefault(name, {})
        _TASKS[name].update(fields)


def _get_task(name: str) -> dict:
    if config.hosted():
        from . import hosted_tasks

        return hosted_tasks.read(name)
    with _LOCK:
        return dict(_TASKS.get(name, {"state": "idle"}))


# ── API ──────────────────────────────────────────────────────────────────────
@app.get("/api/health")
def api_health():
    with store.session() as conn:
        conn.execute("SELECT 1").fetchone()
    return {"status": "ready", "storage": "libsql" if config.hosted() else "sqlite",
            "collection": "daily_cron_and_manual" if config.hosted() else "local_worker"}


@app.get("/api/status")
def api_status():
    engine = compiler.find_engine()
    provider, spec = llm.resolve_provider(None)
    key_ok, key_msg = llm.check_key(provider)
    with store.session() as conn:
        jobs = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        apps = conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
        sent = sum(int(r["sent"] or 0) for r in store.channel_funnel(conn))
    if config.hosted():
        from .hosted_collection import BOARDS

        board_count = len(BOARDS)
    else:
        from .source_status import employer_count

        board_count = employer_count()
    return {
        "engine": engine.kind if engine else None,
        "provider": provider,
        "model": spec["model"],
        "key_ok": key_ok,
        "key_message": key_msg,
        "jobs": jobs,
        "applications": apps,
        "sent": sent,
        "boards": board_count,
    }


@app.get("/api/gate")
def api_gate(limit: int = 60):
    """Every bucket in one call, plus the counts the verdict line needs.

    One request rather than three because the page's whole first screen is a
    single statement about the morning, and assembling it from three in-flight
    responses would make it flicker between wrong answers.
    """
    preferences, _ = search_settings(search_preferences_path())

    def matches_title(title):
        return eligibility.matches_target_title(title, preferences)

    def rows(bucket):
        out = []
        for row in store.list_by_eligibility(conn, bucket, limit, title_filter=matches_title):
            try:
                why = json.loads(row["eligibility_reasons"] or "[]")
            except (json.JSONDecodeError, TypeError):
                why = []
            out.append({
                "id": row["id"], "company": row["company"],
                "title": row["title"], "location": row["location"] or "",
                "url": market.public_link(row["url"]), "source": row["source"],
                "fit": round(row["fit_score"] or 0),
                "status": row["status"],
                # `reasons` is the audit trail, kept so a wrong verdict can be
                # traced. `checks` is what the page shows: the same facts as
                # plain-English consequences. The translation lives in
                # eligibility.explain so the CLI and this page cannot drift.
                "reasons": why,
                "checks": eligibility.explain(why),
                "seniority": eligibility.gap_in_words(_gap_from(why)),
                # Whether the years evidence came from the posting or from the
                # model. Both reach `eligible`; they are not equally strong.
                "inferred": eligibility.rests_on_inference(why),
            })
        return out

    with store.session() as conn:
        counts = dict.fromkeys(eligibility.BUCKETS, 0)
        for bucket, title, count in conn.execute(
            f"""SELECT eligibility,
                       CASE WHEN eligibility <> 'rejected' THEN title END AS role_title,
                       COUNT(*) FROM jobs
                WHERE eligibility IN ('eligible', 'needs_eyeball', 'rejected')
                AND {store.active_job_sql()} AND {store.verified_eligibility_sql()}
                GROUP BY eligibility, role_title"""
        ):
            if bucket == "rejected" or matches_title(title):
                counts[bucket] += count
        counts["ungated"] = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE " + _BUCKET_SQL["ungated"] + " AND "
            + store.active_job_sql()
        ).fetchone()[0]
        return {"counts": counts,
                "eligible": rows("eligible"),
                "needs_eyeball": rows("needs_eyeball")}


def _gap_from(reasons) -> float | None:
    """The level gap as a number, read back out of the gate's own reason text.

    The gate records "title proximity: level 1.5, gap 0.5" as prose because that
    is the audit trail. Re-deriving the number here would mean two places
    computing the same thing and eventually disagreeing, so it is parsed back
    out instead.

    Returns the raw number. It used to return a pre-formatted "+0.5", which the
    page then printed verbatim in the row gutter - the single most prominent
    element on a row, and undecodable: half a level is not something anyone has
    an intuition for. eligibility.gap_in_words turns it into words.
    """
    import re
    for reason in reasons:
        match = re.search(r"gap\s+(-?[0-9.]+)", str(reason))
        if match:
            try:
                return float(match.group(1))
            except ValueError:
                return None
    return None


@app.get("/api/referrals/{job_id}")
def api_referrals(job_id: int):
    with store.session() as conn:
        job = store.get_job(conn, job_id)
    if job is None:
        raise HTTPException(404, "no such job")
    contacts = referrals.load_contacts(config.DATA_DIR / "referrals")
    ranked = referrals.rank(contacts, job)
    return {
        "company": job["company"], "title": job["title"],
        "have_contacts": bool(contacts),
        "contacts": [{"name": c.name, "score": score, "why": why,
                      "source": c.source} for c, score, why in ranked],
    }


def _rate(part, whole) -> float | None:
    """A percentage, or None when nothing was sent through that channel.

    Derived here rather than in the browser for the same reason every other
    number in this system is: 0 of 0 is not 0%, and the whole point of the
    channel view is a 36x gap between two rates, so they are computed once,
    next to the counts they come from.
    """
    part, whole = int(part or 0), int(whole or 0)
    return None if not whole else round(part * 100 / whole, 1)


# Escalating doubt: a sub-hour reply is a form-answer knockout, days means a
# human read it, silence means queue filtering.
_LATENCY_ORDER = ("knockout", "human", "silence")


@app.get("/api/channels")
def api_channels():
    """Conversion per channel, plus what the response latency implies.

    All three latency buckets are returned even at zero. A bucket that vanishes
    reads as missing data, whereas "0 knockouts" is itself a finding - it says
    the form answers are not what is ending these applications.
    """
    with store.session() as conn:
        funnel = [dict(r) for r in store.channel_funnel(conn)]
        seen = {str(r["bucket"]): r["n"]
                for r in store.response_latency_buckets(conn)}
    for row in funnel:
        row["reply_rate"] = _rate(row.get("responded"), row.get("sent"))
        row["interview_rate"] = _rate(row.get("interviews"), row.get("sent"))
    return {
        "funnel": funnel,
        "latency": [{"bucket": b, "n": int(seen.get(b, 0))}
                    for b in _LATENCY_ORDER],
        "sent": sum(int(r.get("sent") or 0) for r in funnel),
    }


@app.get("/api/digest")
def api_digest():
    from datetime import date
    with store.session() as conn:
        eligible = [dict(r) for r in store.list_by_eligibility(
            conn, "eligible", 200)]
        eyeball = [dict(r) for r in store.list_by_eligibility(
            conn, "needs_eyeball", 300)]
    return {"text": notify.format_digest(eligible, eyeball,
                                         when=date.today().isoformat()),
            "can_send": notify.configured(config)}


@app.post("/api/digest/send")
def api_digest_send():
    payload = api_digest()
    if not payload["can_send"]:
        raise HTTPException(400, "TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set")
    return {"sent": notify.send(payload["text"], config)}


# The gate's own bucket names, as SQL. 'ungated' is not a bucket the gate
# writes - it is the absence of one, which is a different thing from rejected
# and has to stay visibly different or unassessed rows look ruled out.
_BUCKET_SQL = {
    "eligible": "eligibility = 'eligible' AND " + store.verified_eligibility_sql(),
    "needs_eyeball": "eligibility = 'needs_eyeball'",
    "rejected": "eligibility = 'rejected'",
    "ungated": "(eligibility IS NULL OR NOT " + store.verified_eligibility_sql() + ")",
}

# Deliberately the same ordering as store.list_jobs: the filtered board and the
# CLI's list must not disagree about which requisition is first.
_JOBS_ORDER = " ORDER BY fit_score DESC NULLS LAST, last_seen DESC LIMIT ?"


def _jobs_where(min_score: float, bucket: str, q: str) -> tuple[str, list]:
    where, params = ["fit_score >= ?", store.active_job_sql()], [min_score]
    if bucket in _BUCKET_SQL:
        where.append(_BUCKET_SQL[bucket])
    if q:
        where.append("(company LIKE ? OR title LIKE ? OR location LIKE ?)")
        params += [f"%{q}%"] * 3
    return " AND ".join(where), params


def _ruled_out_on(reasons) -> str | None:
    """Which check a requisition failed first, from the gate's own reason text.

    The gate puts its rejections at the front of the reason list, so reasons[0]
    of a rejected row *is* the first failing check. That ordering is the only
    reliable signal available: a years note reads identically whether it passed
    or failed ("requires 0y, has 0.0y"), so anything past the first entry
    cannot be classified without re-running the gate - which is the one thing
    this file must never do.
    """
    first = str((reasons or [""])[0]).lower()
    if first.startswith("fixed-term"):
        return "contract type"
    if first.startswith("location") or first.startswith("remote but"):
        return "location"
    if "over the" in first and first.startswith("title proximity"):
        return "level"
    if first.startswith("requires ") or first.startswith("classifier band"):
        return "years"
    return None


@app.get("/api/jobs/counts")
def api_jobs_counts(min_score: float = 55.0, q: str = ""):
    """How many rows sit in each bucket under the current text and fit filter.

    The bucket selector carries these numbers rather than a separate chart,
    because the census *is* the finding: 7,296 ruled out against 83 waiting and
    0 eligible is the shape of the market at this level, and a filter you have
    to try one option at a time to discover buries it.
    """
    clause, params = _jobs_where(min_score, "", q.strip())
    with store.session() as conn:
        buckets = {
            name: conn.execute(
                f"SELECT COUNT(*) FROM jobs WHERE {clause} AND {sql}",
                params).fetchone()[0]
            for name, sql in _BUCKET_SQL.items()
        }
        total = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE " + store.active_job_sql()
        ).fetchone()[0]
    return {"buckets": buckets, "matched": sum(buckets.values()),
            "total": total}


@app.get("/api/jobs")
def api_jobs(limit: int = 40, min_score: float = 55.0, bucket: str = "",
             q: str = ""):
    """The whole board, filtered, with the gate's verdict on every row.

    Narrowing happens in SQL, not in Python: there are 7,379 rows, so filtering
    a page after the LIMIT would hand back a page of the wrong requisitions.
    """
    clause, params = _jobs_where(min_score, bucket, q.strip())
    with store.session() as conn:
        rows = conn.execute("SELECT *, " + store.verified_eligibility_sql() +
                            " AS verified_eligibility FROM jobs WHERE " + clause + _JOBS_ORDER,
                            [*params, limit]).fetchall()
    out = []
    for r in rows:
        try:
            gate_reasons = json.loads(r["eligibility_reasons"] or "[]")
        except (json.JSONDecodeError, TypeError):
            gate_reasons = []
        out.append(
            {"id": r["id"], "score": r["fit_score"], "company": r["company"],
             "title": r["title"], "location": r["location"], "url": market.public_link(r["url"]),
             "source": market.field(r, "source").split(":")[0], "status": r["status"],
             "reasons": json.loads(r["fit_reasons"]) if r["fit_reasons"] else [],
             "eligibility": r["eligibility"] if r["verified_eligibility"] else None,
             "ruled_out_on": (_ruled_out_on(gate_reasons)
                              if r["eligibility"] == "rejected" else None),
             "why": gate_reasons[0] if gate_reasons else "",
             "has_description": bool((r["description"] or "").strip()
                                     and not r["description_is_summary"])})
    return out


@app.get("/api/applications")
def api_applications(limit: int = 60):
    with store.session() as conn:
        rows = store.list_applications(conn, limit=limit)
    return [
        {"id": r["id"], "company": r["company"], "role": r["role"],
         "coverage": r["ats_coverage"], "pages": r["page_count"],
         "outcome": r["outcome"], "created": (r["created_at"] or "")[:10],
         "pdf": _generated_pdf(r["pdf_path"]) is not None, "url": market.public_link(r["job_url"]),
         # channel and applied_at are what make the funnel readable; a row with
         # no applied_at is a PDF on disk, not an application, and the pipeline
         # has to say so rather than quietly counting it as sent.
         "channel": r["channel"] or "",
         "applied": (r["applied_at"] or "")[:10],
         "response_kind": r["response_kind"] or "",
         "keywords": json.loads(r["keywords"]) if r["keywords"] else [],
         "guards": json.loads(r["guard_report"]) if r["guard_report"] else []}
        for r in rows
    ]


@app.get("/api/keywords")
def api_keywords(limit: int = 40):
    profile = load_profile()
    have = " ".join(profile.skills).lower()
    with store.session() as conn:
        rows = store.keyword_frequency(conn, limit=limit)
        outcomes = [dict(r) for r in store.coverage_by_outcome(conn)]
    return {"keywords": [{"keyword": k, "count": n, "on_cv": k in have}
                         for k, n in rows],
            "coverage_by_outcome": outcomes}


@app.post("/api/outcome")
def api_outcome(application_id: int = Form(...), outcome: str = Form(...)):
    if outcome not in store.OUTCOMES:
        raise HTTPException(400, f"outcome must be one of {store.OUTCOMES}")
    with store.session() as conn:
        store.set_outcome(conn, application_id, outcome)
    return {"ok": True}


@app.get("/api/task/{name}")
def api_task(name: str):
    return _get_task(name)


def _generated_pdf(stored_path: str | None) -> Path | str | None:
    if config.hosted():
        from .hosted_files import is_artifact_ref

        return stored_path if is_artifact_ref(stored_path) else None
    if stored_path:
        try:
            path = Path(stored_path).resolve(strict=True)
            if (path.is_relative_to(config.OUTPUT_DIR.resolve())
                    and path.suffix.lower() == ".pdf" and path.is_file()):
                return path
        except (OSError, RuntimeError, ValueError):
            pass
    return None


@app.get("/api/pdf/{application_id}")
def api_pdf(application_id: int):
    with store.session() as conn:
        row = conn.execute("SELECT pdf_path FROM applications WHERE id = ?",
                           (application_id,)).fetchone()
    path = _generated_pdf(row["pdf_path"]) if row else None
    if path is None:
        raise HTTPException(404, "no PDF for that application")
    if isinstance(path, str):
        from .hosted_files import ArtifactError, read_artifact

        try:
            artifact = read_artifact(path)
        except FileNotFoundError:
            raise HTTPException(404, "no PDF for that application") from None
        except ArtifactError:
            raise HTTPException(503, "The saved PDF could not be retrieved. Try again.") from None
        return Response(artifact.data, media_type="application/pdf",
                        headers={"Content-Disposition": 'inline; filename="resume.pdf"'})
    return FileResponse(path, media_type="application/pdf")


async def _hosted_find():
    from . import hosted_collection, hosted_tasks

    busy = {"started": False, "completed": False, "scan_state": "busy",
            "error": "A search is already running."}
    owner = await asyncio.to_thread(hosted_tasks.claim, "find", notes=[], found=0, unique=0, new=0)
    if owner is None:
        return JSONResponse(busy, 409)
    with hosted_tasks.owner_scope(owner):
        try:
            result = await asyncio.to_thread(hosted_collection.run_scan)
            await asyncio.to_thread(_set_task, "find", **result)
        except Exception:
            await asyncio.to_thread(_set_task, "find", state="error",
                                    error="The source scan could not finish. Review source coverage and retry.")
            return JSONResponse({"completed": False, "scan_state": "failed",
                                 "error": "The source scan could not finish."}, 503)

    # A board outage or lost lease returns a receipt instead of raising.
    # Expose only the summary. Source diagnostics stay in the task record.
    state = result.get("scan_state", "failed")
    summary = {key: result[key] for key in ("run_id", "successful", "failures", "new") if key in result}
    summary["scan_state"] = state
    if state == "busy":
        return JSONResponse({**summary, **busy}, 409)
    if result.get("state") != "done" or state not in {"ok", "partial"}:
        return JSONResponse({**summary, "started": True, "completed": False,
                             "error": "The source scan could not finish. Review source coverage and retry."}, 503)
    return {**summary, "started": True, "completed": True}


@app.get("/api/cron/collect")
async def cron_collect(request: Request):
    secret = config.env("CRON_SECRET")
    supplied = request.headers.get("authorization", "")
    if (not config.hosted() or len(secret) < 32
            or not hmac.compare_digest(supplied, "Bearer " + secret)):
        raise HTTPException(401, "Unauthorized")
    return await _hosted_find()


@app.post("/api/find")
async def api_find(min_score: float = Form(55.0)):
    if config.hosted():
        return await _hosted_find()
    # The selector filters the saved board. The shared sweep assesses every posting.
    run_id = await asyncio.to_thread(workbench.reserve_scan)
    if run_id is None:
        return JSONResponse({"error": "a search is already running"}, 409)
    _set_task("find", state="running", notes=[], found=0, unique=0, new=0, error="")

    def work():
        try:
            from jf import _sweep

            result = _sweep(load_profile(), classify=False, fetch_jds=False, verbose=False,
                            write_batch_size=250)
            state, successful, failures = workbench.source_coverage(result)
            workbench.finish_scan(run_id, state, len(result.postings), result.new_count,
                                  successful, failures)
            _set_task("find", state="done", notes=result.notes, found=result.found_count,
                      unique=len(result.postings), new=result.new_count)
        except Exception as exc:  # noqa: BLE001 - surfaced to the UI
            try:
                workbench.finish_scan(run_id, "failed", 0, 0, 0, 0)
            finally:
                _set_task("find", state="error", error=f"{type(exc).__name__}: {exc}")

    threading.Thread(target=work, daemon=True).start()
    return {"started": True}


@app.post("/api/tailor")
async def api_tailor(job_id: int = Form(None), company: str = Form(None),
                     role: str = Form(None), jd_text: str = Form(None),
                     skip_compile: bool = Form(False),
                     allow_new_claims: bool = Form(False)):
    if config.hosted():
        return JSONResponse({
            "error": "Use Résumé Studio for hosted résumé drafts and PDF downloads. "
                     "Legacy LaTeX tailoring requires a configured local compiler and model.",
            "href": "/resume", "setup_required": True,
        }, 422)
    with _LOCK:
        if _TASKS.get("tailor", {}).get("state") == "running":
            return JSONResponse({"error": "a tailoring run is already going"}, 409)
        _TASKS["tailor"] = {"state": "running", "label": f"{role} at {company}"}

    def work():
        try:
            profile = load_profile()
            jd = jd_text or ""
            resolved_company, resolved_role = company, role
            if job_id:
                with store.session() as conn:
                    job = store.get_job(conn, job_id)
                _require_current_job(job, job_id)
                resolved_company = company or job["company"]
                resolved_role = role or job["title"]
                try:
                    jd, location = details.saved_description(job)
                except Exception as exc:  # noqa: BLE001 - retrieval can fail offline
                    raise ValueError(
                        "The full job description could not be retrieved. "
                        "Open the job at the employer and paste its current description."
                    ) from exc
                if not jd and job["description_is_summary"]:
                    raise ValueError(
                        "Only a job summary is available. Paste the full employer description."
                    )
                with store.session() as conn:
                    current = store.get_job(conn, job_id)
                    _require_current_job(current, job_id)
                    unchanged = (
                        current["description"], current["description_is_summary"], current["url"]
                    ) == (job["description"], job["description_is_summary"], job["url"])
                    if unchanged and len(jd) >= 200 and (
                        jd != job["description"] or location != (job["location"] or "")
                    ):
                        store.set_job_details(conn, job_id, jd, location)
            if len(jd) < 200:
                raise ValueError("not enough job description text to tailor "
                                 f"against ({len(jd)} chars)")

            result = tailor.run(profile, jd, resolved_company, resolved_role,
                                skip_compile=skip_compile,
                                allow_new_claims=allow_new_claims, quiet=True)
            with store.session() as conn:
                app_id = store.record_application(
                    conn, job_id=job_id, company=result.company,
                    role=result.role, pdf_path=result.pdf_path,
                    tex_path=result.tex_path, subject=result.subject,
                    keywords=result.keywords, ats_coverage=result.coverage,
                    page_count=result.page_count,
                    guard_report=result.guard_report,
                    provider=result.provider, model=result.model,
                    input_tokens=result.input_tokens,
                    output_tokens=result.output_tokens)
            _set_task("tailor", state="done", application_id=app_id,
                      coverage=result.coverage, pages=result.page_count,
                      subject=result.subject, keywords=result.keywords,
                      missing=result.missing_keywords,
                      changes=result.changes_summary,
                      guards=result.guard_report,
                      pdf=bool(result.pdf_path), tex=result.tex_path)
        except tailor.TailorAborted as exc:
            _set_task("tailor", state="blocked", error=str(exc),
                      guards=exc.guard_report, tex=exc.tex_path)
        except Exception as exc:  # noqa: BLE001
            _set_task("tailor", state="error",
                      error=f"{type(exc).__name__}: {exc}")

    threading.Thread(target=work, daemon=True).start()
    return {"started": True}


# ── Page ─────────────────────────────────────────────────────────────────────
@app.get("/status", response_class=HTMLResponse)
def status_doc():
    """The written status document, served so it is readable from a phone too."""
    path = config.ROOT / "docs" / "status.html"
    if not path.exists():
        raise HTTPException(404, "docs/status.html is not in this checkout")
    return HTMLResponse(workspace(path.read_text(encoding="utf-8"), "status"))


@app.get("/", response_class=HTMLResponse)
def index():
    return HTMLResponse(_OVERVIEW)


@app.get("/workbench", response_class=HTMLResponse)
def workbench_page():
    if config.hosted():
        return HTMLResponse(workspace('''<!doctype html><html lang="en"><head>
            <meta name="viewport" content="width=device-width,initial-scale=1">
            <title>Résumé workspace · RoleTrail</title></head><body>
            <main style="max-width:720px;margin:48px auto;padding:24px;font:16px/1.6 system-ui">
            <h1>Build your résumé in Résumé Studio</h1>
            <p>Upload or paste your résumé, prepare a draft for a saved job, review the changes,
            and download an approved PDF.</p><p><a href="/resume">Open Résumé Studio</a></p>
            <p>The legacy LaTeX workflow runs locally with your compiler and model settings.</p>
            </main></body></html>''', "resume"))
    return HTMLResponse(workspace(_PAGE, "tailor"))


def _overview_html():
    ui = Path(__file__).with_name("ui")
    page = (
        (ui / "home.html").read_text(encoding="utf-8")
        .replace("/* HOME_STYLE */", (ui / "home.css").read_text(encoding="utf-8"))
        .replace("/* HOME_SCRIPT */", (ui / "home.js").read_text(encoding="utf-8"))
    )
    if not config.hosted():
        page = (page.replace('class="global-search" action="/jobs"', 'class="global-search" action="/search"')
                    .replace("Search all jobs and companies", "Search jobs, leads and resources"))
    return page


_OVERVIEW = workspace(_overview_html(), "home")

_PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Workbench · RoleTrail</title>
<style>
  :root{
    --field:#fafafa;
    --surface:#fff;
    --ink:#16181d;
    --navy:#101828;
    --muted:#60646c;
    --rule:#e6e7eb;
    --rule-soft:#e6e7eb;
    --control:#cfd2d8;
    --signal:#06785e; /* Eligible jobs only. */
    --pending:#836728;
    --stop:#a4243b;
    --sans:"Instrument Sans","Segoe UI",system-ui,sans-serif;
    --mono:ui-monospace,Consolas,monospace;
  }
  *{box-sizing:border-box}
  html{-webkit-text-size-adjust:100%}
  body{margin:0;background:var(--field);color:var(--ink);
       font:400 14px/1.5 var(--sans);-webkit-font-smoothing:antialiased}
  /* --mono is for numerals. It is not on .meta as a whole any more: that put
     the words "engine", "model", "via" and the model name itself in a
     typewriter face, which is exactly the label-in-mono the design rules out.
     Only the counts wear it. And td.num rather than .num, because a bare .num
     also caught <th class="num"> and set every numeric column *heading* in the
     typewriter face. */
  td.num,.n,code{font-family:var(--mono);
       font-variant-numeric:tabular-nums}

  header,.tab-bar{background:var(--surface);border-bottom:1px solid var(--rule)}
  .site-nav,.tab-row{max-width:1160px;margin:auto;padding:8px 24px}
  .site-nav{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
  .site-nav a{display:inline-block;padding:6px 9px;color:var(--muted);
              text-decoration:none;border-radius:6px}
  .site-nav a:hover,.site-nav a[aria-current="page"]{color:var(--navy);background:var(--rt-soft)}
  .site-nav strong{margin-right:12px;font-size:1.15rem;letter-spacing:-.04em}
  .site-nav strong a{padding-left:0;color:var(--navy)}
  .tab-row{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
  .meta{font-size:12px;color:var(--muted);display:flex;gap:8px 14px;flex-wrap:wrap}
  .meta b{color:var(--ink);font-weight:600}
  .meta span.bad,.meta span.bad b{color:var(--stop)}

  nav{display:flex;gap:4px;flex-wrap:wrap}
  nav button{background:none;border:0;border-radius:6px;color:var(--muted);
             padding:7px 10px;cursor:pointer;font:inherit;font-size:13px;white-space:nowrap}
  nav button:hover,nav button.on{background:var(--rt-active);color:var(--navy)}
  nav button.on{font-weight:650}
  nav button b{font-weight:inherit}
  nav .tight{display:none}

  main{padding:0 24px 48px;max-width:1160px;margin:auto}
  section{display:none} section.on{display:block}

  /* The hero is a sentence, not a big number in a gradient box. What a person
     wants at 08:30 is to be told whether today holds anything. */
  .verdict{padding:27px 0 22px;border-bottom:1px solid var(--rule-soft)}
  .verdict p{margin:0;font-size:clamp(1.6rem,4.2vw,2.35rem);font-weight:700;
             line-height:1.18;letter-spacing:-.02em;max-width:26ch}
  .verdict p.has{color:var(--signal)}
  .verdict .under{margin-top:14px;font-size:14px;color:var(--muted);
                  max-width:58ch;font-weight:400;letter-spacing:0}
  .verdict .under b{font-family:var(--mono);font-variant-numeric:tabular-nums;
                    color:var(--ink);font-weight:500}
  .acts{display:flex;gap:8px;flex-wrap:wrap;margin-top:22px}
  .act{display:inline-flex;align-items:center;min-height:36px;
       font:inherit;font-size:13px;font-weight:600;padding:7px 12px;cursor:pointer;
       border:1px solid var(--control);background:var(--surface);
       color:var(--navy);border-radius:8px;text-decoration:none}
  .act:hover{background:var(--rt-soft)}
  .act:disabled{opacity:.55;cursor:default}
  .act.primary{background:var(--navy);border-color:var(--navy);color:var(--rt-action-text)}
  .act.primary:hover{background:var(--rt-action-hover)}

  .group{margin-top:34px}
  .group > h2{margin:0 0 2px;font-size:15px;font-weight:600;
              letter-spacing:-.005em}
  .group > .note{margin:0 0 14px;font-size:13.5px;color:var(--muted);
                 max-width:64ch}

  /* Rows, not cards. No shadows, no uniform radius. The left rule carries the
     verdict; the chips carry the reasoning. Two columns: who the job is, and
     what you can do about it. The third column - a 3.4rem gutter printing the
     level gap as "+0.5 level" - is gone. It was the most prominent element on
     every row and the least readable thing on the page: half a level is not a
     quantity anyone has an intuition for, and it cost the title 3.4rem of
     width on a phone to say it. The same fact is now the first chip, in
     words. */
  .req{display:grid;grid-template-columns:1fr auto;gap:0 20px;
       align-items:start;padding:14px 16px 14px 0;
       border-bottom:1px solid var(--rule-soft);
       border-left:2px solid var(--rule)}
  .req:first-of-type{border-top:1px solid var(--rule-soft)}
  .g-eligible .req{border-left-color:var(--signal)}
  .g-eyeball  .req{border-left-color:var(--pending)}
  .req:hover{background:var(--surface)}

  .req .who{min-width:0}
  .req .co{font-weight:600;font-size:14px}
  .req .ti{font-size:15px;margin-top:1px;overflow-wrap:anywhere}
  .req .lo{font-size:13px;color:var(--muted);margin-top:3px}

  /* One chip per check, each stating a consequence rather than naming the
     check: "Wants 2 years - you have 0.9", not "requires 2y, has 0.9y from
     employment start". Wording comes from eligibility.explain so the page and
     the CLI cannot drift.

     Colour here is deliberately sparse. A chip that PASSED is neutral: the row
     is already in a group headed "You match these", and the left rule is
     already pine, so painting four of five chips green would spend the one
     colour that means "a job exists" on restating the heading. Colour is kept
     for the two states that want something from the reader - unsure (nobody
     can tell) and fail (ruled out) - which is also why the glyph, not the
     colour, is what distinguishes them for anyone who cannot see the
     difference. */
  /* No pill, no tint, no border. The first build gave each chip a --field
     background, which is the page background, so the pill was invisible until
     you hovered - and the tinted variants then made some chips pills and
     others not. Measured on 2026-09-30, plain coloured text scores BETTER than
     the tints did: unsure 4.71 against --field and 5.10 on a hovered row,
     versus 4.65 on the #F6EFDE tint it replaced. So the tints bought nothing
     and cost two literals that could drift. A glyph carries the state for
     anyone who cannot see the colour difference. */
  .chips{display:flex;flex-wrap:wrap;gap:3px 14px;margin-top:7px}
  .chip{font-size:12.5px;line-height:1.55;color:var(--muted)}
  .chip::before{font-family:var(--mono);margin-right:5px}
  .chip.pass::before{content:"\2713"}
  .chip.unsure::before{content:"?"}
  .chip.fail::before{content:"\00D7"}
  .chip.unsure{color:var(--pending)}
  .chip.fail{color:var(--stop)}

  .req .side{grid-column:2;grid-row:1;display:flex;gap:6px;align-items:center;
             flex-wrap:wrap;justify-content:flex-end}
  /* The primary action on a row. It is a link, not a button, because it
     navigates - but it is the one thing on the row worth doing first, so it
     gets weight the two secondary buttons do not. */
  a.go{font-size:13px;font-weight:500;color:var(--ink);text-decoration:none;
       border:1px solid var(--ink);padding:3px 10px;border-radius:6px;
       white-space:nowrap}
  a.go:hover{background:var(--ink);color:var(--rt-action-text)}
  .go.off{font-size:13px;color:var(--muted);border:1px dashed var(--rule);
          padding:3px 10px;border-radius:6px}
  a.open{font-size:13px;color:var(--ink);text-decoration:none;
          border-bottom:1px solid var(--rule)}
  a.open:hover{border-bottom-color:var(--ink)}
  button.mini{font:inherit;font-size:12.5px;background:none;cursor:pointer;
              border:1px solid var(--rule);color:var(--muted);padding:3px 9px;
              border-radius:6px;white-space:nowrap}
  button.mini:hover{color:var(--ink);border-color:var(--ink)}
  .refs{grid-column:1/-1;margin:10px 0 2px;padding:12px 14px;
        background:var(--surface);border:1px solid var(--rule-soft);
        font-size:13px}
  .refs table{margin:0}
  pre.digest{font:12.5px/1.6 var(--mono);white-space:pre-wrap;margin:0;
             padding:16px;background:var(--surface);
             border:1px solid var(--rule-soft);overflow-x:auto}

  table{width:100%;border-collapse:collapse;font-size:13.5px}
  th{text-align:left;color:var(--muted);font-weight:500;font-size:13px;
     padding:8px 10px 8px 0;border-bottom:1px solid var(--rule);
     white-space:nowrap}
  td{padding:9px 10px 9px 0;border-bottom:1px solid var(--rule-soft);
     vertical-align:top}
  tr:hover td{background:var(--surface)}
  /* width:1% collapses a numeric column to its content so the text columns
     absorb the slack, instead of six equal columns spreading a count half a
     screen away from the header above it. */
  td.num,th.num{text-align:right;padding-right:14px;width:1%;
                white-space:nowrap}
  .empty{color:var(--muted);padding:18px 0}
  label{display:block;font-size:13px;color:var(--muted);margin:10px 0 4px}
  input,textarea,select{font:inherit;font-size:14px;width:100%;
    padding:8px 10px;background:var(--surface);border:1px solid var(--control);
    color:var(--ink);border-radius:8px}
  /* Focus is the one place --signal is not the accent: a focus ring is chrome,
     and spending pine on it would put green on the page every time a field is
     clicked. --ink reads as strongly and means nothing about eligibility. */
  input:focus,textarea:focus,select:focus{outline:2px solid var(--ink);
    outline-offset:1px;border-color:var(--ink)}
  textarea{min-height:190px;resize:vertical;line-height:1.5}
  .row{display:flex;gap:14px;flex-wrap:wrap;align-items:flex-end}
  .row > *{flex:1 1 200px}
  h3{font-size:14px;font-weight:600;margin:26px 0 8px}

  :focus-visible{outline:2px solid var(--ink);outline-offset:2px}
  @media (prefers-reduced-motion:reduce){
    *{transition:none !important;animation:none !important}}
  @media (max-width:620px){
    main,.site-nav,.tab-row{padding-left:14px;padding-right:14px}
    .site-nav{gap:3px}
    .site-nav strong{width:100%}
    .verdict{padding:30px 0 26px}
    nav .full{display:none}
    nav .tight{display:inline}
    /* One column on a phone: the actions drop under the job rather than
       competing with the title for a 375px line. */
    .req{grid-template-columns:1fr;gap:0;padding-right:0}
    .req .side{grid-column:1;grid-row:auto;justify-content:flex-start;
               margin-top:10px}
    .refs{grid-column:1/-1}
  }

  /* ── the other four tabs ─────────────────────────────────────────────
     Same grammar as the gate: a heading, a one-line reason the block exists,
     then rows separated by hairlines. No cards - a bordered box here would
     read as a second hierarchy competing with the requisition rows on Today,
     and none of this content is more important than those. */
  .lede{margin:22px 0 0;font-size:14.5px;color:var(--muted);max-width:74ch}
  .lede b{color:var(--ink);font-weight:500}
  .block{margin-top:34px}
  .block > h2{margin:0 0 2px;font-size:15px;font-weight:600;
              letter-spacing:-.005em}
  .block > .note{margin:0 0 12px;font-size:13.5px;color:var(--muted);
                 max-width:74ch}
  .block > .note b{color:var(--ink);font-weight:500}
  /* A requested keyword that is not on the CV is the actionable half of the
     market table, so absence is what gets the weight. Not ochre and not red:
     those two mean "waiting on an eyeball" and "a guard failed". */
  td.absent{color:var(--ink);font-weight:500}
  .split{display:grid;grid-template-columns:1fr 1fr;gap:34px}
  .page-title{margin:24px 0 0;color:var(--navy);font-size:clamp(1.75rem,4vw,2.45rem);
              font-weight:700;letter-spacing:-.045em;line-height:1.1}
  .page-title+.lede{margin-top:6px}
  .form,.result-panel{padding:16px;background:var(--surface);border:1px solid var(--rule);
                     border-radius:8px;min-width:0}
  .form{max-width:760px;margin-top:18px}
  .form .note,.result-panel .note{color:var(--muted);font-size:13px;margin:4px 0 8px}
  .form .row>label:not(.ck){min-width:0}
  .form label:not(.ck){font-weight:600;color:var(--ink)}
  .form label>input:not([type="checkbox"]){display:block;margin-top:4px}
  .form .tailor-options{display:grid;gap:8px;margin-top:12px}
  .tailor-options .ck{align-items:baseline}
  .form .acts{align-items:center;margin-top:14px}
  #tailorOut{margin-top:16px;gap:12px;align-items:start}
  #tailorOut h2{font-size:15px;margin:0;color:var(--navy)}
  .muted{color:var(--muted);font-size:13px}
  code{font-size:12.5px;background:var(--surface);padding:1px 5px;
       overflow-wrap:anywhere}

  /* An empty table is the normal state of most of this tool, so an empty state
     has to teach what will appear and how to make it appear - never apologise
     and never read as an error. */
  .none{margin:0;padding:16px 0 2px;border-top:1px solid var(--rule-soft);
        font-size:13.5px;color:var(--muted);max-width:74ch}
  .none b{color:var(--ink);font-weight:500}
  .none p{margin:0 0 8px} .none p:last-child{margin:0}

  /* Dense tables scroll sideways rather than collapsing into pseudo-cards at
     375px: a scrollbar is honest about there being more columns, where a
     restacked row silently changes what you are comparing. */
  .tw{overflow-x:auto;margin-top:2px}
  .tw.wide table{min-width:640px}
  /* A summary table stops at a readable measure. Stretched to 1160px its rate
     columns end up a hand's width from the row they describe. */
  .tw.tight{max-width:640px}
  .filters{display:flex;gap:14px;flex-wrap:wrap;align-items:flex-end;
           margin-top:18px;padding-bottom:16px;
           border-bottom:1px solid var(--rule-soft)}
  .filters label{margin:0}
  .f-q{flex:1 1 230px} .f-sel{flex:0 1 250px} .f-num{flex:0 0 92px}
  .tally{margin:14px 0 0;font-size:13px;color:var(--muted)}
  .tally b{font-family:var(--mono);font-variant-numeric:tabular-nums;
           color:var(--ink);font-weight:500}

  /* The verdict column. Pine only ever lands on the word "eligible". */
  td.v{white-space:nowrap}
  td.acts-cell{white-space:nowrap;text-align:right;padding-right:0}
  td.acts-cell a.open{margin-right:8px}
  td.v-eligible{color:var(--signal);font-weight:500}
  td.v-eyeball{color:var(--pending)}
  td.v-rejected,td.v-ungated{color:var(--muted)}

  .kv{display:grid;grid-template-columns:8.5rem 1fr;gap:9px 16px;
      font-size:13.5px;margin:0}
  .kv dt{color:var(--muted)}
  .kv dd{margin:0;overflow-wrap:anywhere}
  .log{font:12px/1.6 var(--mono);color:var(--muted);white-space:pre-wrap;
       max-height:260px;overflow:auto;background:var(--surface);
       border:1px solid var(--rule-soft);padding:10px}

  /* Guard verdicts. Six run on every tailoring pass and the useful reading is
     "which of these stopped me", so they are rows with the verdict word first,
     not pills you have to hover to decode. A pass is deliberately quiet: it is
     the expected case, it carries no colour, and it must not be pine. */
  .verdicts{margin:0;border-bottom:1px solid var(--rule-soft)}
  .guard{display:grid;grid-template-columns:5.2rem 1fr;gap:0 16px;
         padding:9px 0 9px 12px;border-top:1px solid var(--rule-soft);
         border-left:2px solid transparent}
  .guard .mark{font-size:13px;color:var(--muted)}
  .guard .gname{font-size:14px}
  .guard ul{grid-column:2;margin:5px 0 1px;padding-left:16px;font-size:13px;
            color:var(--muted)}
  .guard li{margin:2px 0;overflow-wrap:anywhere}
  .guard li b{color:var(--ink);font-weight:500}
  .guard.warn{border-left-color:var(--pending)}
  .guard.warn .mark{color:var(--pending)}
  .guard.fail{border-left-color:var(--stop)}
  .guard.fail .mark{color:var(--stop);font-weight:500}
  .headline{margin:0 0 14px;font-size:17px;font-weight:400;line-height:1.35;
            max-width:46ch;letter-spacing:-.01em}
  .headline.bad{color:var(--stop)}
  .ck{display:flex;align-items:center;gap:8px;margin:0;font-size:13px;
      color:var(--ink);flex:0 1 auto}
  .ck input{width:auto;flex:0 0 auto}
  #pdfWrap{margin-top:8px}
  #pdfWrap iframe{width:100%;height:min(72vh,860px);border:1px solid var(--rule);
                  display:block}
  @media (max-width:820px){.split{grid-template-columns:1fr;gap:0}}
</style></head><body>
<!-- WORKSPACE -->
<div class="tab-bar"><div class="tab-row">
  <nav>
    <button data-tab="gate" class="on">Today</button>
    <button data-tab="jobs"><b class="full">All jobs</b><b class="tight">All</b></button>
    <button data-tab="tailor"><b class="full">Make a resume</b><b class="tight">Resume</b></button>
    <button data-tab="pipeline"><b class="full">What I sent</b><b class="tight">Sent</b></button>
    <button data-tab="market"><b class="full">Skills in demand</b><b class="tight">Skills</b></button>
  </nav>
  <div class="meta" id="status">Loading&hellip;</div>
</div></div>
<main>
  <section id="gate" class="on">
    <div class="verdict">
      <p id="vLine">Reading the board&hellip;</p>
      <div class="under" id="vUnder"></div>
      <div class="acts">
        <button class="act primary" id="bScan">Scan for new postings</button>
        <button class="act" id="bDigest">Show the daily brief</button>
        <button class="act" id="bSend" disabled>Send to Telegram</button>
      </div>
      <div id="digestBox" style="display:none;margin-top:18px"></div>
    </div>
    <div id="gEligible" class="group g-eligible"></div>
    <div id="gEyeball" class="group g-eyeball"></div>
  </section>

  <section id="jobs">
    <p class="lede">Every job found so far, <b>including the ones ruled
      out</b>. Today only shows what you match; this is where you check that
      call for yourself, or look up a company by name. Best fit first.</p>
    <div class="filters">
      <label class="f-sel" for="jBucket">Show me
        <select id="jBucket"></select></label>
      <label class="f-q" for="jQ">Company, title or location
        <input id="jQ" type="search" autocomplete="off"></label>
      <label class="f-num" for="minScore">Fit score at least
        <input type="number" id="minScore" value="0" min="0" max="100"></label>
      <button class="act" id="findBtn">Search the boards again</button>
      <span class="muted" id="findState"></span>
    </div>
    <p class="tally" id="jTally">Reading the board&hellip;</p>
    <div id="boardBox"></div>
    <p class="tally" id="jMore"></p>
    <div class="block" id="findNotes" style="display:none">
      <h2>What each source returned</h2>
      <p class="note">One board failing must not abort a sweep, so every
        adapter reports for itself.</p>
      <div class="log" id="findLog"></div>
    </div>
  </section>

  <section id="tailor" aria-labelledby="tailor-title">
    <h1 class="page-title" id="tailor-title">Resume workbench</h1>
    <p class="lede">Tailor a copy of your master resume to a job description. Review six checks and the PDF before you send it.</p>
    <div class="block form">
      <h2>Job description</h2>
      <div id="tSelection" hidden>
        <p class="note" id="tSelectedTitle"></p>
        <button class="act" id="tClear" type="button">Use a pasted job description</button>
      </div>
      <div id="tPaste">
        <div class="row">
          <label for="tCompany">Company<input id="tCompany"></label>
          <label for="tRole">Role<input id="tRole"></label>
        </div>
        <label for="tJd">Responsibilities and requirements</label>
        <textarea id="tJd"></textarea>
      </div>
      <div class="tailor-options">
        <label class="ck"><input type="checkbox" id="tSkip">
          Write the LaTeX source only</label>
        <label class="ck"><input type="checkbox" id="tAllow">
          Allow claims that are not on my master resume</label>
      </div>
      <div class="acts">
        <button class="act primary" id="tailorBtn">Build my resume</button>
        <span class="muted" id="tailorState" role="status"></span>
      </div>
    </div>
    <div class="split" id="tailorOut" style="display:none">
      <div class="result-panel" id="tailorBody"></div>
      <div class="result-panel">
        <h2>Compiled PDF</h2>
        <div id="pdfWrap"></div>
      </div>
    </div>
  </section>

  <section id="pipeline">
    <p><a class="act" href="/tracker">Record submissions, follow-ups and export to Excel</a></p>
    <p class="lede">What went out, how it got there, and what came back. The
      channel column is the one worth reading: it is the difference between
      <b>6.4%</b> and <b>0.18%</b>.</p>
    <div class="block">
      <h2>Which of your channels is working</h2>
      <p class="note">Your own conversion, not a benchmark. For reference,
        measured across 38 million applications: a warm referral converts at
        6.4% application to offer, being sourced at 1.5%, and a cold apply or
        LinkedIn Easy Apply at 0.18%. That is a 36-fold spread, which is why
        this table is read weekly &mdash; a dead channel should be killed in
        week two, not week eight.</p>
      <div id="funnelBox"></div>
    </div>
    <div class="block">
      <h2>What actually rejected you</h2>
      <p class="note">How long the first reply took names the mechanism, which
        is more use than knowing you were rejected. A diagnostic, not a score.</p>
      <div id="latencyBox"></div>
    </div>
    <div class="block">
      <h2>Every application, prepared or sent</h2>
      <p class="note">Saved postings and prepared resumes stay out of the sent count until
        you record a submission. Earlier records can lack a submission date.</p>
      <div id="appsBox"></div>
    </div>
  </section>

  <section id="market">
    <p class="lede">The skills these job descriptions keep asking for, counted
      across every one you have built a resume against. Use it to decide what
      to learn next, and what to put nearer the top of your master resume.</p>
    <div class="split">
      <div>
        <div class="block">
          <h2>What comes up most</h2>
          <p class="note" id="kwNote">How many job descriptions named each
            skill.</p>
          <div id="kwBox"></div>
        </div>
      </div>
      <div>
        <div class="block">
          <h2>Does matching more skills get replies?</h2>
          <p class="note">Your own applications, grouped by what came back.
            Read this one cautiously: it says nothing useful until enough
            applications have outcomes to compare, which is why it shows plain
            counts instead of claiming a correlation.</p>
          <div id="outBox"></div>
        </div>
      </div>
    </div>
  </section>
</main>
<script>
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"]/g,
  c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const get = async u => (await fetch(u)).json();
const post = async (u, d) => {
  const b = new FormData();
  for (const [k, v] of Object.entries(d)) b.append(k, v);
  return (await fetch(u, {method:'POST', body:b})).json();
};

const tabs = [...document.querySelectorAll('nav button')];
function showTab(name) {
  const tab = tabs.find(x => x.dataset.tab === name) || tabs[0];
  tabs.forEach(x => {
    x.classList.toggle('on', x === tab);
    x.setAttribute('aria-pressed', String(x === tab));
  });
  document.querySelectorAll('section').forEach(s =>
    s.classList.toggle('on', s.id === tab.dataset.tab));
}
tabs.forEach(button => button.onclick = () => {
  history.replaceState(null, '', '#' + button.dataset.tab);
  showTab(button.dataset.tab);
});
window.addEventListener('hashchange', () => showTab(location.hash.slice(1)));
showTab(location.hash.slice(1));
const workbenchParams = new URLSearchParams(location.search);
$('#jQ').value = workbenchParams.get('q') || '';

const num = v => Number(v || 0).toLocaleString();
const isHimalayas = source => String(source || '').split(':', 1)[0] === 'himalayas';
const sourceCredit = source => isHimalayas(source)
  ? '<a href="https://himalayas.app/" target="_blank" rel="noopener">Himalayas</a>'
  : esc(source);

async function status(){
  const s = await get('/api/status');
  // This bar used to read: "engine pdflatex - model claude-sonnet-5 via ica -
  // key set - 14,813 requisitions - 0 applications - 28 boards". Four of those
  // six facts are only worth knowing when they are WRONG, and "key set" is a
  // line of text whose entire content is that nothing is the matter. So the
  // healthy state is three plain counts; the machinery appears only when it is
  // broken, which is the only time anyone would look for it. Nothing is lost -
  // the selected model and PDF engine are still on hover.
  const faults = [];
  if (!s.key_ok)
    faults.push('<span class="bad">no API key &mdash; '
              + '<b>add ICA_API_KEY to .env</b></span>');
  if (!s.engine)
    faults.push('<span class="bad">no LaTeX engine &mdash; '
              + '<b>resumes cannot build</b></span>');

  const bar = $('#status');
  bar.title = `model ${s.model} via ${s.provider}`
            + ` · pdf engine ${s.engine || 'none'}`;
  bar.innerHTML =
    `<span><b class="n">${num(s.jobs)}</b> jobs tracked</span>`
  + `<span><b class="n">${num(s.boards)}</b> configured employer targets</span>`
  + `<span><b class="n">${num(s.sent)}</b> applications sent</span>`
  + faults.join('');
}

// ── the board ───────────────────────────────────────────────────────────────
// 7,379 rows, 98.9% of them ruled out. What makes that usable is the gate's
// verdict on every row and a selector that states the census before you touch
// it, so the shape of the market is visible without trying each filter.
const BUCKETS = [['', 'Everything'], ['eligible', 'You match these'],
                 ['needs_eyeball', 'Need a look from you'],
                 ['rejected', 'Ruled out'], ['ungated', 'Not checked yet']];
let jShown = 60;
let boardRequest = 0;

// The verdict column earns its place only when the verdict varies. Filter to
// one bucket and it repeats the same word sixty times, which is the selector's
// job, so it drops out - except under "ruled out", where the interesting part
// is *which* check failed and that does vary.
function verdictHead(bucket){
  if (bucket === 'rejected') return '<th>Why not</th>';
  return bucket ? '' : '<th>Can you apply?</th>';
}

function verdictCell(j, bucket){
  if (bucket === 'rejected')
    return `<td class="v v-rejected">${esc(j.ruled_out_on
      || 'another check')}</td>`;
  if (bucket) return '';
  if (j.eligibility === 'eligible')
    return '<td class="v v-eligible">you match</td>';
  if (j.eligibility === 'needs_eyeball')
    return '<td class="v v-eyeball">needs your look</td>';
  if (j.eligibility === 'rejected')
    return `<td class="v v-rejected">ruled out${j.ruled_out_on
      ? ' on ' + esc(j.ruled_out_on) : ''}</td>`;
  return '<td class="v v-ungated">not checked yet</td>';
}

async function board(){
  const request = ++boardRequest;
  const min = $('#minScore').value || 0, q = $('#jQ').value.trim();
  const bucket = $('#jBucket').value;
  const qs = `min_score=${encodeURIComponent(min)}&q=${encodeURIComponent(q)}`;
  const [rows, c] = await Promise.all([
    get(`/api/jobs?limit=${jShown}&bucket=${encodeURIComponent(bucket)}&${qs}`),
    get(`/api/jobs/counts?${qs}`)]);
  if (request !== boardRequest) return;

  const matched = Object.assign({'': c.matched}, c.buckets);
  $('#jBucket').innerHTML = BUCKETS.map(([value, label]) =>
    `<option value="${value}"${value === bucket ? ' selected' : ''}>`
    + `${label} (${num(matched[value])})</option>`).join('');

  $('#boardBox').innerHTML = tw(
    '<th class="num">Fit</th><th>Company</th><th>Title</th><th>Location</th>'
    + verdictHead(bucket) + '<th>Source</th><th></th>',
    rows.map(j => `<tr>
      <td class="num">${j.score == null ? '&ndash;' : Math.round(j.score)}</td>
      <td>${esc(j.company)}</td>
      <td>${esc(j.title)}</td>
      <td class="muted">${esc(j.location) || 'not stated'}</td>
      ${verdictCell(j, bucket)}
      <td class="muted">${sourceCredit(j.source)}</td>
      <td class="acts-cell">${j.url ? `<a class="open" href="${esc(j.url)}"
        target="_blank" rel="noopener">Open</a> ` : ''}<button class="mini"
        data-open="${j.id}">Resume</button> <a class="open" href="/tracker?job_id=${j.id}#record">Track</a></td>
    </tr>`).join(''), 'wide');

  const total = matched[bucket];
  $('#jTally').innerHTML = total
    ? `Showing <b>${num(rows.length)}</b> of <b>${num(total)}</b> that match, `
      + `from <b>${num(c.total)}</b> fetched in total.`
    // "Nothing matches" is the wrong first phrase for zero eligible: that is
    // the ordinary state of this market, not a filter that missed.
    : (bucket === 'eligible'
       ? `No eligible matches, out of <b>${num(c.total)}</b> fetched `
         + `in total.`
       : `Nothing matches, out of <b>${num(c.total)}</b> fetched in total.`);
  if (!total)
    // Zero eligible is the ordinary morning, not a failure, and the tab has to
    // say which of the two it is.
    $('#jMore').innerHTML = '<span class="muted">' + (bucket === 'eligible'
      ? 'Change the filter to see openings that still need review.'
      : 'Try a lower fit score, an empty search box, or set "Show me" to '
      + 'everything.') + '</span>';
  else if (rows.length < total)
    $('#jMore').innerHTML = `<button class="mini" data-more="1">Show `
      + `${num(Math.min(200, total - rows.length))} more</button>`;
  else $('#jMore').innerHTML = '';
}

$('#boardBox').onclick = e => {
  const id = e.target.closest('[data-open]');
  if (id) tailorJob(Number(id.dataset.open));
};
$('#jMore').onclick = e => {
  if (e.target.closest('[data-more]')){ jShown += 200; board(); }
};
$('#jBucket').onchange = () => { jShown = 60; board(); };
$('#minScore').onchange = () => { jShown = 60; board(); };
let jTimer;
$('#jQ').oninput = () => {
  clearTimeout(jTimer);
  jTimer = setTimeout(() => { jShown = 60; board(); }, 220);
};

$('#findBtn').onclick = async () => {
  $('#findBtn').disabled = true;
  $('#findState').textContent = 'Reaching every configured board…';
  const result = await post('/api/find', {min_score: $('#minScore').value})
    .catch(() => ({error: 'The scan could not start.'}));
  if (result.error || result.detail) {
    $('#findState').textContent = result.error || result.detail;
    $('#findBtn').disabled = false;
    return;
  }
  poll('find', t => {
    if (t.state === 'running') return;
    $('#findBtn').disabled = false;
    if (t.state === 'error'){
      $('#findState').innerHTML =
        `<span style="color:var(--stop)">${esc(t.error)}</span>`;
      return;
    }
    $('#findState').innerHTML = `<b class="n">${num(t.new)}</b> new, from `
      + `<b class="n">${num(t.unique)}</b> unique in `
      + `<b class="n">${num(t.found)}</b> fetched.`;
    $('#findNotes').style.display = 'block';
    $('#findLog').textContent = (t.notes || []).join('\n');
    board(); status();
  });
};

function poll(name, cb){
  const tick = async () => {
    try {
      const task = await get('/api/task/' + name);
      cb(task);
      if (task.state === 'running') setTimeout(tick, 900);
    } catch {
      cb({state: 'error', error: 'The run status could not be loaded.'});
    }
  };
  tick();
}

function tailorJob(id){
  location.href = '/workbench?job_id=' + encodeURIComponent(id) + '#tailor';
}

let selectedJobId = null;
async function preselectJob(id) {
  if (!id || !/^[1-9]\d*$/.test(id)) return;
  $('#tSelection').hidden = false;
  $('#tPaste').hidden = true;
  $('#tailorBtn').disabled = true;
  $('#tSelectedTitle').textContent = 'Loading your selected opening…';
  try {
    const data = await get('/api/advisor/jobs/' + encodeURIComponent(id));
    if (!data.job) throw new Error('No saved job');
    if (workbenchParams.get('job_id') !== id) return;
    selectedJobId = id;
    $('#tSelectedTitle').textContent = data.job.title + ' · ' + data.job.company;
    $('#tailorBtn').textContent = 'Build résumé from saved posting';
    $('#tailorBtn').disabled = false;
  } catch {
    if (workbenchParams.get('job_id') === id) {
      $('#tSelectedTitle').textContent = 'This saved opening could not be loaded.';
    }
  }
}

$('#tClear').onclick = () => {
  selectedJobId = null;
  workbenchParams.delete('job_id');
  const query = workbenchParams.toString();
  history.replaceState(null, '', '/workbench' + (query ? '?' + query : '') + '#tailor');
  $('#tSelection').hidden = true;
  $('#tPaste').hidden = false;
  $('#tailorBtn').disabled = false;
  $('#tailorBtn').textContent = 'Build my resume';
  $('#tCompany').focus();
};
preselectJob(workbenchParams.get('job_id'));

$('#tailorBtn').onclick = () => runTailor(selectedJobId ? {job_id: selectedJobId} : {
  company: $('#tCompany').value, role: $('#tRole').value,
  jd_text: $('#tJd').value});

// The fabrication guard reports "new term not in master: Kubernetes". The term
// after the colon is the only part you can act on, so that is the part set in
// ink; the rest of the sentence stays muted.
const flagged = p => {
  const s = esc(p), at = s.lastIndexOf(': ');
  return at < 0 ? s : s.slice(0, at + 2) + '<b>' + s.slice(at + 2) + '</b>';
};

// `label` is the guard's name in words and comes from guards.IN_WORDS, so this
// page and `jf tailor` cannot describe the same check differently. `name` is the
// fallback: rows stored before label existed do not carry it.
const gname = g => esc(g.label || g.name || 'check');

// One row per check, verdict word first. Six run on every pass and the reading
// you want is "which of these stopped me", which a row of pills cannot give
// you without hovering each one. A pass carries no colour: it is the expected
// case, and it must never be pine - pine means a job exists.
function guardRows(list){
  return '<div class="verdicts">' + (list || []).map(g => {
    const state = g.passed ? '' : (g.blocking ? 'fail' : 'warn');
    const mark = g.passed ? 'passed' : (g.blocking ? 'blocked' : 'warned');
    const detail = (g.problems || []).concat(g.notes || []);
    return `<div class="guard ${state}">
      <div class="mark">${mark}</div>
      <div class="gname">${gname(g)}</div>
      ${detail.length ? '<ul>' + detail.map(p =>
        `<li>${flagged(p)}</li>`).join('') + '</ul>' : ''}
    </div>`;
  }).join('') + '</div>';
}

function tailorHeadline(t){
  const guards = t.guards || [];
  const blocked = guards.filter(g => !g.passed && g.blocking);
  const warned = guards.filter(g => !g.passed && !g.blocking);
  if (t.state === 'error')
    return '<p class="headline bad">That run stopped before it could check '
         + 'anything.</p>';
  if (blocked.length)
    return `<p class="headline bad">Not safe to send &mdash; failed on `
      + `${blocked.map(gname).join(' and ')}.</p>`;
  if (warned.length)
    return `<p class="headline">Resume written, with `
      + `${warned.length === 1 ? 'one thing' : warned.length + ' things'} `
      + `worth reading before you send it.</p>`;
  return `<p class="headline">Resume written, and all `
    + `${guards.length} checks passed.</p>`;
}

async function runTailor(extra){
  const body = Object.assign({
    skip_compile: $('#tSkip').checked, allow_new_claims: $('#tAllow').checked
  }, extra);
  $('#tailorBtn').disabled = true;
  $('#tailorState').textContent =
    'Reading the job, rewriting, checking, then building the PDF…';
  $('#tailorOut').style.display = 'none';
  const r = await post('/api/tailor', body).catch(() => ({error: 'The run could not start.'}));
  if (r.error || r.detail) {
    $('#tailorState').textContent = r.error || r.detail;
    $('#tailorBtn').disabled = false; return;
  }
  poll('tailor', t => {
    if (t.state === 'running') return;
    $('#tailorBtn').disabled = false;
    $('#tailorState').textContent = '';
    $('#tailorOut').style.display = 'grid';

    if (t.state === 'blocked' || t.state === 'error') {
      $('#pdfWrap').innerHTML = '<p class="none">The run stopped before the '
        + 'compile, so there is no PDF from it.</p>';
      $('#tailorBody').innerHTML = tailorHeadline(t)
        + (t.guards && t.guards.length ? guardRows(t.guards) : '')
        + `<div class="none">`
        + `<p>${esc(t.error)}</p>`
        + (t.tex ? `<p>The tailored source is on disk at <code>${esc(t.tex)}`
                   + `</code>, so nothing is lost.</p>` : '')
        + `<p>If every flagged claim is one you could defend in an interview, `
        + `tick <b>allow claims that are not on the master</b> and run it `
        + `again. If not, the guard is right.</p></div>`;
      return;
    }

    const missing = t.missing || [];
    $('#tailorBody').innerHTML = tailorHeadline(t) + `<dl class="kv">
      <dt>Subject</dt><dd>${esc(t.subject)}</dd>
      <dt>Keyword coverage</dt><dd><span class="n">${t.coverage ?? 0}%</span>`
      + (missing.length
         ? ` <span class="muted">of the terms the job description asked for. `
           + `Not present: ${esc(missing.join(', '))}.</span>`
         : ` <span class="muted">of the terms the job description asked `
           + `for.</span>`)
      + `</dd>
      <dt>Pages</dt><dd class="n">${t.pages ?? '–'}</dd>
      <dt>Keywords used</dt><dd class="muted">${esc(
        (t.keywords || []).join(', '))}</dd>
      <dt>What changed</dt><dd class="muted">${esc(t.changes)}</dd>
      <dt>Written to</dt><dd class="muted"><code>${esc(t.tex)}</code></dd>
      </dl>` + guardRows(t.guards);

    $('#pdfWrap').innerHTML = (t.pdf && t.application_id)
      ? `<iframe src="/api/pdf/${t.application_id}#view=FitH"
                 title="The compiled resume"></iframe>`
      : '<p class="none">The .tex was written without compiling, so there is '
        + 'no PDF. Untick <b>write the .tex only</b> to get one.</p>';
    pipeline(); status();
  });
}

const OUTCOMES = ['prepared','applied','screen','interview','offer','rejected',
                  'ghosted','withdrawn'];

// ── the pipeline ────────────────────────────────────────────────────────────
// Channel is the most decision-relevant number the tool holds and it had no UI
// at all. Spelled out rather than left as the stored slug, because "referral"
// against "cold_apply" is a 36x difference and a slug does not say so.
const CHANNEL_NAMES = {
  referral: 'Warm referral', recruiter_inbound: 'A recruiter found you',
  hiring_manager_email: 'Emailed the hiring manager',
  careers_page: 'Company careers page', cold_apply: 'Cold apply',
  job_board: 'Job board', internal: 'Internal move',
  contest: 'Contest or hackathon', unknown: 'Channel not recorded'};
const CHANNEL_SLUGS = 'referral, recruiter_inbound, hiring_manager_email, '
  + 'careers_page, cold_apply, job_board, internal, contest';

// Labelled so nobody needs a legend: the bucket name and what it implies sit in
// the same row. Under an hour is a form-answer knockout, days is a human, and
// silence is the queue.
const LATENCY_ROWS = [
  ['knockout', 'Under an hour',
   'An ATS form answer ruled you out. A field value, not the resume.'],
  ['human', 'An hour to several days', 'A person read it.'],
  ['silence', 'No reply at all', 'Filtered in the queue, unread.']];

const pct = v => v == null ? '&ndash;' : v.toFixed(1) + '%';
const tw = (head, body, cls = 'tight') =>
  `<div class="tw ${cls}"><table><thead><tr>${head}`
  + `</tr></thead><tbody>${body}</tbody></table></div>`;

async function channels(){
  const d = await get('/api/channels');

  $('#funnelBox').innerHTML = d.funnel.length
    ? tw('<th>Channel</th><th class="num">Sent</th><th class="num">Replied</th>'
       + '<th class="num">Reply rate</th><th class="num">Interviews</th>'
       + '<th class="num">Interview rate</th>',
      d.funnel.map(r => `<tr>
        <td>${esc(CHANNEL_NAMES[r.channel] || r.channel)}</td>
        <td class="num">${num(r.sent)}</td>
        <td class="num">${num(r.responded)}</td>
        <td class="num">${pct(r.reply_rate)}</td>
        <td class="num">${num(r.interviews)}</td>
        <td class="num">${pct(r.interview_rate)}</td></tr>`).join(''))
    : `<div class="none">
        <p>Nothing has been sent yet, so there is no funnel to read. Once one
        application is marked as sent, this becomes one row per channel: how
        many went out, how many drew a reply, how many reached an interview,
        and both rates.</p>
        <p>Mark one as sent with
        <code>jf apply &lt;id&gt; --mark-applied --channel referral</code>.
        The channels it accepts are
        <b>${CHANNEL_SLUGS}</b>.</p></div>`;

  $('#latencyBox').innerHTML = d.sent
    // All three buckets, including the zeros: no knockouts at all is itself a
    // finding, and a row that disappears reads as missing data.
    ? tw('<th>Time to first reply</th><th class="num">Applications</th>'
       + '<th>What that tells you</th>',
      LATENCY_ROWS.map(([key, label, meaning]) => {
        const row = d.latency.find(x => x.bucket === key) || {n: 0};
        return `<tr><td>${label}</td><td class="num">${num(row.n)}</td>
          <td class="muted">${meaning}</td></tr>`;
      }).join(''))
    : `<div class="none">
        <p>Nothing sent, so there is nothing to time. Time to first reply names
        the mechanism that rejected you: under an hour is an ATS form answer,
        days means a person read it, and silence is the queue. That turns
        &ldquo;I am being ghosted&rdquo; into &ldquo;this channel knocks me out
        on a form field&rdquo;.</p>
        <p>Record a reply with <code>jf respond &lt;app-id&gt; human</code>, or
        <code>knockout</code>, or <code>silence</code>. Which of the three it
        counts as is worked out from the timestamps, not from the word you
        typed, so if the two disagree you will see it.</p></div>`;
}

async function pipeline(){
  const rows = await get('/api/applications');
  // The guard column that used to live here is gone. Six grey markers on every
  // row said nothing you could act on months after the fact; guard verdicts
  // matter at the moment of tailoring, which is where they now are.
  $('#appsBox').innerHTML = rows.length
    ? tw('<th>Sent</th><th>Company</th><th>Role</th><th>Channel</th>'
       + '<th class="num">Coverage</th><th>Outcome</th><th></th>',
      rows.map(a => `<tr>
        <td class="${a.applied ? 'n' : 'muted'}">${a.applied
          ? esc(a.applied) : 'not sent'}</td>
        <td>${esc(a.company)}</td>
        <td>${a.url ? `<a class="open" href="${esc(a.url)}" target="_blank"
          rel="noopener">${esc(a.role)}</a>` : esc(a.role)}</td>
        <td class="muted">${a.channel
          ? esc(CHANNEL_NAMES[a.channel] || a.channel) : 'not recorded'}</td>
        <td class="num">${a.coverage != null ? a.coverage + '%' : '&ndash;'}</td>
        <td><a href="/tracker?id=${a.id}#record">${esc(a.outcome)}</a></td>
        <td>${a.pdf ? `<a class="open" href="/api/pdf/${a.id}"
          target="_blank">PDF</a>` : ''}</td></tr>`).join(''), 'wide')
    : `<div class="none">
        <p>Nothing prepared yet. <code>jf apply &lt;job-id&gt;</code> writes a
        tailored PDF and records it here; add
        <code>--mark-applied --channel &lt;name&gt;</code> when you actually
        submit it. Tailoring from this page records a prepared row too.</p>
        </div>`;
  channels();
}

// ── the market ──────────────────────────────────────────────────────────────
// Missing is the column worth reading, so absence is what carries the weight.
// Never a match percentage: no third party can compute one, so the tool reports
// the terms and stops there.
async function market(){
  const m = await get('/api/keywords');
  const absent = m.keywords.filter(k => !k.on_cv).length;
  if (m.keywords.length)
    $('#kwNote').innerHTML = `Ordered by how many job descriptions named the `
      + `term. <b class="n">${absent}</b> of the <b class="n">`
      + `${m.keywords.length}</b> most-requested are not on the CV, which is `
      + `the part worth acting on.`;

  $('#kwBox').innerHTML = m.keywords.length
    ? tw('<th class="num">Job descriptions</th><th>Keyword</th>'
       + '<th>On the CV</th>',
      m.keywords.map(k => `<tr><td class="num">${num(k.count)}</td>
        <td>${esc(k.keyword)}</td>
        <td class="${k.on_cv ? 'muted' : 'absent'}">${k.on_cv
          ? 'yes' : 'missing'}</td></tr>`).join(''))
    : `<div class="none"><p>Nothing tailored yet. Every run records the
        keywords it pulled out of that job description, and this counts them
        across all of them, so the list gets more useful the longer it runs.
        Tailor one job and it starts filling in.</p></div>`;

  $('#outBox').innerHTML = m.coverage_by_outcome.length
    ? tw('<th>Outcome</th><th class="num">Applications</th>'
       + '<th class="num">Mean coverage</th>',
      m.coverage_by_outcome.map(o => `<tr><td>${esc(o.outcome)}</td>
        <td class="num">${num(o.n)}</td>
        <td class="num">${o.avg_cov == null ? '&ndash;' : o.avg_cov + '%'}</td>
        </tr>`).join(''))
    : `<div class="none"><p>No coverage recorded against an outcome yet. This
        needs applications with outcomes on them, which is the slowest data in
        the tool to accumulate and the last thing to become readable.</p></div>`;
}


// ── the gate ────────────────────────────────────────────────────────────────
// The verdict sentence is the whole point of the first screen. Zero eligible is
// the normal case - Visa India had one requisition at this level out of 45 - so
// an empty board has to read as the instrument working, never as a failure.
function verdictLine(c){
  // "requisition" is the word an applicant tracking system uses. A person
  // says "job". The counts also say what each number MEANS for the reader
  // rather than naming the check that produced it.
  const n = c.eligible;
  if (!c.eligible && !c.needs_eyeball && !c.rejected)
    return ['Nothing scanned yet.',
            'Press Scan for new jobs and this page fills in.'];
  if (n === 0)
    return ['No jobs match you today.',
            `<b>${c.needs_eyeball}</b> need a quick look from you, and `
          + `<b>${c.rejected.toLocaleString()}</b> were ruled out — wrong `
          + `seniority, wrong place, or asking for more years than you have.`];
  return [n === 1 ? 'One job matches you.' : `${n} jobs match you.`,
          `<b>${c.needs_eyeball}</b> more need a quick look. `
        + `Openings at your level are rare and close fast, so start today.`];
}

function reqRow(r, showWhy){
  // There is no gutter any more. It printed the raw level gap - "+0.5 level" -
  // which was the most prominent element on a row and could not be decoded:
  // half a level is not something anyone has an intuition for. The chips below
  // say the same thing in words, so the column went rather than being
  // translated into a second copy of the same fact.
  //
  // Chips also replace the raw reason bullets. Same facts, stated as
  // consequences: "Wants 2 years - you have 0.9" instead of "requires 2y, has
  // 0.9y from employment start". The wording comes from eligibility.explain, so
  // this page and the CLI cannot drift apart.
  //
  // They are shown on EVERY row now, not only eligible ones. In the
  // needs-a-look group they are the whole point of the row: they name which
  // check could not be read.
  const chips = (r.checks || []).length
    ? `<div class="chips">${r.checks.map(c =>
        `<span class="chip ${c.kind}">${esc(c.text)}</span>`).join('')}</div>`
    : '';
  const open = r.url
    ? `<a class="go" href="${esc(r.url)}" target="_blank"
          rel="noopener">Open posting</a>`
    : '<span class="go off">No link given</span>';
  return `<div class="req" data-id="${r.id}">
    <div class="who">
      <div class="co">${esc(r.company)}</div>
      <div class="ti">${esc(r.title)}</div>
      <div class="lo">${esc(r.location) || 'Location not given'}
        ${isHimalayas(r.source) ? ' · ' + sourceCredit(r.source) : ''}</div>
      ${chips}
    </div>
    <div class="side">
      ${open}
      <button class="mini" data-ref="${r.id}">Find a referral</button>
      <button class="mini" data-tailor="${r.id}">Tailor my resume</button>
      <a class="open" href="/tracker?job_id=${r.id}#record">Track this job</a>
    </div>
  </div>`;
}

function group(el, rows, heading, note, showWhy){
  if (!rows.length){ el.innerHTML = ''; return; }
  el.innerHTML = `<h2>${heading}</h2><p class="note">${note}</p>`
               + rows.map(r => reqRow(r, showWhy)).join('');
}

async function gate(){
  const d = await get('/api/gate');
  const [line, under] = verdictLine(d.counts);
  const v = $('#vLine');
  v.innerHTML = line;
  v.classList.toggle('has', d.counts.eligible > 0);
  $('#vUnder').innerHTML = under;

  group($('#gEligible'), d.eligible, 'You match these',
        'Each one asks for no more experience than you have, is close to your '
      + 'level, and is somewhere you want to work. The tags on each row say '
      + 'why.', true);
  group($('#gEyeball'), d.needs_eyeball, 'Need a quick look from you',
        'These are the right level and the right place, but the posting does '
      + 'not say how much experience it wants — so nothing was assumed either '
      + 'way. Thirty seconds on the posting will tell you.', false);

  document.querySelectorAll('[data-ref]').forEach(b =>
    b.onclick = () => showRefs(b));
  document.querySelectorAll('[data-tailor]').forEach(b =>
    b.onclick = () => tailorJob(Number(b.dataset.tailor)));
}

async function showRefs(btn){
  const row = btn.closest('.req');
  const existing = row.querySelector('.refs');
  if (existing){ existing.remove(); btn.textContent = 'Who can refer me'; return; }
  btn.textContent = 'Hide referrals';
  const d = await get('/api/referrals/' + btn.dataset.ref);
  const box = document.createElement('div');
  box.className = 'refs';
  if (!d.have_contacts){
    box.innerHTML = 'No contacts loaded yet. Drop a CSV in '
      + '<code>data/referrals/</code> with columns '
      + '<code>name,company,team,function,source,req_id</code>. '
      + 'It stays on this machine and never reaches the database.';
  } else if (!d.contacts.length){
    box.innerHTML = `Nobody at ${esc(d.company)} in your contacts yet.`;
  } else {
    box.innerHTML = '<table><tbody>' + d.contacts.map(c =>
      `<tr><td class="num">${Math.round(c.score)}</td>
       <td><b>${esc(c.name)}</b></td><td>${esc(c.why)}</td></tr>`).join('')
      + '</tbody></table>';
  }
  row.appendChild(box);
}

$('#bDigest').onclick = async () => {
  const box = $('#digestBox'), d = await get('/api/digest');
  box.style.display = 'block';
  box.innerHTML = '<pre class="digest">' + esc(d.text) + '</pre>';
  $('#bSend').disabled = !d.can_send;
  if (!d.can_send) $('#bSend').title =
    'Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env';
};

$('#bSend').onclick = async () => {
  $('#bSend').disabled = true;
  const r = await fetch('/api/digest/send', {method:'POST'});
  $('#bSend').textContent = r.ok ? 'Sent' : 'Send failed';
};

$('#bScan').onclick = async () => {
  const b = $('#bScan');
  b.disabled = true; b.textContent = 'Scanning…';
  const result = await post('/api/find', {min_score: 50})
    .catch(() => ({error: 'The scan could not start.'}));
  if (result.error || result.detail) {
    b.disabled = false;
    b.textContent = 'Scan for new postings';
    $('#vUnder').textContent = result.error || result.detail;
    return;
  }
  poll('find', t => {
    if (t.state === 'running') return;
    b.disabled = false;
    b.textContent = 'Scan for new postings';
    if (t.state === 'error') $('#vUnder').textContent = t.error;
    else { gate(); board(); status(); }
  });
};

status(); gate(); board(); pipeline(); market();
</script></body></html>
"""
