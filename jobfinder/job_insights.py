"""Read-only evidence for the private, single-vacancy review.

The monitor's last completed snapshot and the catalog's last sighting have
different meanings. Neither a referral preview nor this read authorizes a send.
"""

from contextlib import closing
import re
import sqlite3
import time
from urllib.parse import urldefrag, urlsplit

from . import autofill, catalog, config, leads, outreach, referrals, requirement_review, tracker_answers, watch
from . import resume_workspace as studio
from .discover.base import canonical_job_url, employer_identity
from .vacancy_identity import company_key

_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
_SENSITIVE = re.compile(
    r"@|https?://|www\.|github\.com|linkedin\.com|(?:\d[\s().+-]*){8}|\b(?:phone|email|address|password|passport|aadhaar)\b",
    re.IGNORECASE,
)


def _official(conn, job):
    """Verify the original employer, public posting ID and native requisition separately."""
    raw, source = job.get("url"), job["source"]
    clean = canonical_job_url(raw)
    parsed = urlsplit(clean)
    if job.get("identity_review") or parsed.scheme != "https" or parsed.query or parsed.fragment:
        return None
    # Greenhouse can list one requisition under several public posting IDs.
    # It belongs in the referral text only, never in posting identity checks.
    native = job.get("requisition_id") if source.startswith("greenhouse:") else ""
    req = (native or job.get("req_id") or "").strip()
    if not _REFERENCE.fullmatch(req) or tracker_answers._SECRETS.search(req):
        req = ""
    posting = leads._posting(raw)
    if posting:
        url, board, pid = posting
        if source == "private_pack":
            # A saved CSV or a matching title cannot establish that a URL was
            # reviewed. Only use an explicit employer confirmation from intake.
            if not autofill._table_exists(conn, "research_catalog_links"):
                return None
            if req == pid and job.get("official_identity_intact") and conn.execute(
                "SELECT 1 FROM research_catalog_links WHERE catalog_id=? AND company=? AND title=?",
                (job["catalog_id"], job["company"], job["title"]),
            ).fetchone():
                return url, "", pid
        elif board == source.lower() and employer_identity(board, "", pid) == job["catalog_id"]:
            if (source == "amazon" or source.startswith("workday:")) and req and req != pid:
                return None
            return url, req, pid
        return None
    if not req or employer_identity(source, "", req) != job["catalog_id"]:
        return None
    # These adapters publish canonical job-specific paths, never a directory.
    family, _, tenant = source.partition(":")
    if family == "oracle":
        from .discover.oracle_hcm import JOB_URL, SEEDS
        if any(host.split(".")[0] == tenant and clean == JOB_URL.format(host=host, site=site, req=req)
               for host, site, _ in SEEDS):
            return clean, req, ""
    if family == "goldman" and clean == f"https://higher.gs.com/roles/{req}":
        return clean, req, ""
    if source == "apple" and clean == f"https://jobs.apple.com/en-in/details/{req}":
        return clean, req, ""
    return None


def _snapshot(job, posting_id):
    """Read only the primary board and its exact ID, never a title match."""
    if (config.hosted() or not posting_id
            or job["source"].partition(":")[0] not in ("greenhouse", "lever", "ashby")):
        return None
    try:
        if not watch.STATE.is_file():
            return None
        uri = watch.STATE.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=0.2)) as db:
            db.row_factory = sqlite3.Row
            # Prefer the board's explicit ID. If the feed omitted it, the
            # URL must match the catalog entry exactly, excluding its fragment.
            row = db.execute("""
                SELECT p.live, p.deadline, p.url, p.title, b.last_ok, s.seconds,
                       s.failures, s.enabled, h.missing, e.kind, e.detected
                  FROM priority_posts p
                  JOIN priority_boards b USING(board)
                  JOIN monitor_sources s USING(board)
                  LEFT JOIN monitor_history h USING(board,ident)
                  LEFT JOIN monitor_events e ON e.id=(
                      SELECT id FROM monitor_events
                       WHERE board=p.board AND ident=p.ident ORDER BY id DESC LIMIT 1)
                 WHERE p.board=? AND p.ident IN (?,?)
                 ORDER BY p.ident LIMIT 1""", (job["source"], "id:" + posting_id,
                                               "url:" + urldefrag(job["url"]).url)).fetchone()
            if (row and row["live"] in (0, 1) and isinstance(row["seconds"], int)
                    and row["seconds"] > 0 and isinstance(row["url"], str)
                    and isinstance(row["title"], str)
                    and (row["deadline"] is None or isinstance(row["deadline"], int))):
                return row
    except (OSError, sqlite3.Error):
        # Locked, absent and pre-monitor stores cannot confirm the listing.
        return None


def _availability(job, official, version):
    now = int(time.time())
    state = catalog._status(job, now)
    observation = _snapshot(job, official[2]) if official else None
    recorded = observation["last_ok"] if observation else None
    checked = recorded if isinstance(recorded, int) and 0 < recorded <= now else None
    detected = observation["detected"] if observation else None
    event = detected if isinstance(detected, int) and 0 < detected <= now else None
    try:
        changed_draft = bool(version and studio.posting_changed(job, version))
    except (TypeError, ValueError, AttributeError):
        # An unreadable version cannot support a quote in an outgoing draft.
        changed_draft = True
    edited = changed_draft
    if event and observation["kind"] in ("edited", "relisted", "no longer listed", "deadline passed"):
        # Monitor timestamps have second resolution. A tie needs a new check.
        edited |= event >= (watch._time(job.get("last_seen")) or 0)
        if version:
            changed_draft |= event >= (watch._time(version["created_at"]) or 0)
            edited |= changed_draft
    if observation and observation["live"]:
        edited |= (canonical_job_url(job["url"]) != canonical_job_url(observation["url"])
                   or company_key(job["title"]) != company_key(observation["title"]))

    def result(status, label, note):
        return {
            "state": status, "label": label, "note": note,
            "checked_at": watch._stamp(checked) if checked else None,
            "event_at": watch._stamp(event) if event else None,
            "source": job["source"] if official else "",
            "review_required": bool(edited or status in ("expired", "unlisted")),
        }

    if state in catalog._INACTIVE:
        return result("expired" if state == "expired" else "unlisted", catalog._STATUS_LABELS[state],
                      "This record is inactive. Open the employer page to check for a new listing.")
    if not official:
        return result("unknown", "Verify the employer", "Confirm the original posting and job ID first.")
    if checked:
        deadline = observation["deadline"]
        if deadline is not None and deadline <= now:
            return result("expired", "Deadline passed", "Check for an extension on the employer page.")
        if observation["failures"]:
            return result("unknown", "Check interrupted",
                          "The latest check failed. The time shown is the last successful board check.")
        if not observation["enabled"] or now - checked > 2 * observation["seconds"]:
            return result("stale", "Check overdue", "The last board check is out of date. Verify the posting.")
        if not observation["live"]:
            if observation["missing"] == 2:
                return result("unlisted", "No longer listed",
                              "Absent from two complete checks. Confirm closure with the employer.")
            return result("unknown", "Could not verify",
                          "Missing from the latest board check. Wait for a second complete check.")
    if edited:
        return result("changed", "Changed since draft" if changed_draft else "Posting changed",
                      "Refresh the listing and review its requirements again.")
    if not checked:
        return result("unknown", "Check availability",
                      "No current monitor check for this job. Open the employer page to confirm.")
    return result("seen", "Seen on employer board",
                  "The board listed this job at the last successful check. Confirm before applying.")


def _contact(conn, job):
    """Suggest one saved relationship. Never expose notes, profiles or contact details."""
    if not autofill._table_exists(conn, "relationship_contacts"):
        return "", ""
    people = []
    for name, company, title in conn.execute(
        "SELECT name, company, title FROM relationship_contacts WHERE stage='Saved'"
    ):
        if company_key(company) != company_key(job["company"]):
            continue
        if not re.fullmatch(r"[^\W\d_]+(?:[ .’'\-][^\W\d_]+)*", name) or len(name) > 64:
            continue
        people.append(referrals.Contact(name, company, team=title))
    ranked = referrals.rank(people, job, limit=1)
    if not ranked:
        return "", ""
    person, score, _ = ranked[0]
    return person.name, ("Saved at this employer with a related title."
                         if score == referrals.SAME_TEAM else "Saved in Relationships at this employer.")


def _achievement(version, job):
    """Use a complete, relevant approved bullet. Never infer an achievement."""
    if not version or not version["approved_at"]:
        return ""
    skills = tuple(catalog._skills(studio._source_jd(studio._snapshot(job))))
    if not skills:
        return ""
    for line in version["draft"].splitlines():
        bullet = studio._BULLET.match(line.strip())
        if not bullet:
            continue
        text = line.strip()[bullet.end():].strip()
        if not 10 <= len(text) <= 260 or _SENSITIVE.search(text):
            continue
        if tracker_answers._PROTECTED.search(text.casefold()) or tracker_answers._SECRETS.search(text):
            continue
        if catalog._skills(text, skills):
            return text
    return ""


def insights(conn, job):
    """Build private decision evidence without creating tables or delivery records."""
    version = requirement_review.latest_version(conn, job)
    official = _official(conn, job)
    availability = _availability(job, official, version)
    previous = outreach.for_vacancy(conn, job)
    prior = f'{previous[0]["channel"]} · {previous[0]["state"]}' if previous else ""
    referral = dict(url="", requisition="", posting_id="", contact="", contact_reason="",
                    achievement="", prior=prior, note="")
    if not official:
        referral["note"] = "Verify the employer posting before preparing a referral."
    elif availability["state"] in ("expired", "unlisted"):
        referral["note"] = "Check for an active opening before asking for a referral."
    elif not catalog._submitted(conn).isdisjoint(job["alias_ids"]):
        referral["note"] = "An application is already recorded for this job."
    else:
        url, req, posting_id = official
        referral.update(url=url, requisition=req, posting_id=posting_id)
        referral["contact"], referral["contact_reason"] = _contact(conn, job)
        if availability["review_required"]:
            referral["note"] = "Review the changed posting before using a résumé example."
        else:
            referral["achievement"] = _achievement(version, job)
            referral["note"] = "Review the employer link and the draft before sharing."
    review = requirement_review.review(job, version, refresh_required=availability["review_required"])
    return {"availability": availability, "referral": referral, "review": review}
