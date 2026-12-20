"""Local, read-only source inventory and personal alert previews.

The workspace middleware protects these endpoints. No provider transport,
delivery function, database bootstrap or migration runs on a status request.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from . import config, connections, database, eligibility, inbox_sources, mail_digest, store
from .discover import adzuna, board_registry, careerjet, extra_registry, goldman, oracle_hcm, workday
from .profile import search_preferences_path, search_settings

router = APIRouter(prefix="/api/sources", include_in_schema=False)
_EMPLOYERS = "Employer boards"
_FEEDS = "Search feeds"


class _SettingsPresent(Exception):
    """The adapter has passed its local format and permission checks."""


def _offline(*args, **kwargs):
    # Stop at the injected HTTP boundary. No request is ever dispatched.
    raise _SettingsPresent


def _intake_state(adapter, *args):
    """Use the adapters' exact validation, including Gmail file permissions."""
    try:
        adapter(_offline, *args)
    except _SettingsPresent:
        return {"state": "configured"}
    except (inbox_sources.InboxProblem, OSError, ValueError, RuntimeError):
        pass
    return {"state": "needs_setup"}


def _intake():
    return {
        "gmail": _intake_state(inbox_sources.google_access_token,
                               "JOBFINDER_GMAIL_OAUTH_FILE", inbox_sources.GMAIL_SCOPE),
        "x": (_intake_state(inbox_sources.x_signals, "hiring", 10) if config.X_SEARCH_ENABLED
              else {"state": "disabled", "reason": config.X_SEARCH_NOTICE}),
        "instagram": _intake_state(inbox_sources.instagram_signals, "hiring", 1),
        "telegram": _intake_state(inbox_sources.telegram_signals, 1),
        **{name: {"state": "manual"} for name in ("links", "eml", "linkedin", "whatsapp")},
    }


def _boards():
    """Mirror discovery.run_sources by endpoint, excluding query fan-out and watchlists."""
    from collections import Counter

    if database.hosted():
        from .hosted_collection import BOARDS

        counts = Counter(board.kind for board in BOARDS)
        return [{"id": kind, "label": kind.title(), "count": count,
                 "enabled": True, "group": _EMPLOYERS}
                for kind, count in sorted(counts.items())]
    registry = board_registry.load()
    extra = Counter(b.provider for b in extra_registry.load())
    boards = []

    def add(key, label, count, group=_EMPLOYERS):
        boards.append({"id": key, "label": label, "count": count, "enabled": count > 0,
                       "group": group})

    for key in board_registry.PLATFORMS:
        tokens = getattr(config, f"{key.upper()}_BOARDS")
        add(key, key.title(), len(set(tokens).union(registry.get(key, ()))) + extra[key])
    add("workday", "Workday", len(workday.SEEDS) + extra["workday"])
    labels = {"smartrecruiters": "SmartRecruiters", "zoho": "Zoho Recruit",
              "zoho-in": "Zoho Recruit India",
              "bamboohr": "BambooHR", "static": "Employer career pages"}
    for key, count in sorted(extra.items()):
        if key not in (*board_registry.PLATFORMS, "workday") and count:
            add(key, labels.get(key, key.title()), count)
    add("oracle", "Oracle HCM", len(oracle_hcm.SEEDS))
    add("goldman", "Goldman Sachs", len(goldman.SEEDS))
    for label in ("Amazon", "Apple", "AMD", "Atlassian"):
        add(label.lower(), label, 1)
    add("unstop", "Unstop", 1, _FEEDS)
    add("himalayas", "Himalayas", int(config.HIMALAYAS_ENABLED), _FEEDS)
    from .resource_feeds import portal_feeds
    for key, title, _ in portal_feeds():
        add(key, title, 1, _FEEDS)
    add("adzuna", "Adzuna", int(adzuna.configured()), _FEEDS)
    add("careerjet", "Careerjet", int(careerjet.configured()), _FEEDS)
    add("rss", "RSS", len(set(config.RSS_FEEDS)), _FEEDS)
    return boards


def employer_count(boards=None):
    """Use the same inventory for status and Sources, excluding search feeds."""
    return sum(b["count"] for b in (_boards() if boards is None else boards)
               if b["group"] == _EMPLOYERS)


def _receipt(row):
    if row is None:
        return None
    receipt = dict(row)
    receipt["state"] = receipt.pop("scan_state")
    return receipt


def _history(conn):
    """Keep incomplete attempts distinct from the last fully successful scan."""
    tables = connections._tables(conn)
    scan = {"latest": None, "last_success": None, "interrupted": False}
    research = {"total": 0, "pending": 0, "recent": []}
    if "workbench_runs" in tables:
        fields = """SELECT started, finished, scan_state, successful, failures,
                           received, new_count FROM workbench_runs """
        scan["latest"] = latest = _receipt(conn.execute(fields + "ORDER BY id DESC LIMIT 1").fetchone())
        scan["last_success"] = _receipt(conn.execute(fields + """
            WHERE finished IS NOT NULL AND scan_state='ok' AND failures=0 AND successful>0
            ORDER BY id DESC LIMIT 1""").fetchone())
        if latest and latest["state"] == "running":
            try:
                started = datetime.fromisoformat(latest["started"])
                scan["interrupted"] = datetime.now(timezone.utc) - started >= timedelta(hours=2)
            except (ValueError, TypeError):
                scan["interrupted"] = True
    if "research_signals" in tables:
        research["total"], research["pending"] = conn.execute("""
            SELECT COUNT(*), COUNT(*) FILTER (WHERE reviewed=0) FROM research_signals""").fetchone()
        # Custom signal titles, message text and arbitrary stored links stay private.
        rows = conn.execute("""
            SELECT id, url, first_seen FROM research_signals WHERE reviewed=0
            ORDER BY first_seen DESC, id DESC LIMIT 100""")
        for row in rows:
            if signal := inbox_sources.public_link(row["url"]):
                research["recent"].append({
                    "id": row["id"], "first_seen": row["first_seen"],
                    "url": signal.url, "platform": signal.platform, "kind": signal.kind,
                })
                if len(research["recent"]) == 5:
                    break
    return scan, research


@router.get("/overview")
def overview():
    path = Path(config.DB_PATH)
    boards = _boards()
    delivery = connections.connection_status(path)
    unavailable = delivery.pop("history_unavailable", False)
    try:
        connections._local_day(datetime.now(timezone.utc))
        valid_zone = True
    except (mail_digest.MailError, ValueError, OSError):
        valid_zone = False
        for channel in ("email", "whatsapp"):
            if delivery[channel]["state"] != "off":
                delivery[channel]["state"] = "needs_setup"
    scan = {"latest": None, "last_success": None, "interrupted": False}
    research = {"total": 0, "pending": 0, "recent": []}
    try:
        if database.exists(path):
            with closing(connections._open(path)) as conn:
                conn.execute("BEGIN")
                scan, research = _history(conn)
    except (sqlite3.Error, OSError):
        unavailable = True
    return JSONResponse({
        "intake": _intake(), "delivery": delivery, "boards": boards,
        "board_count": employer_count(boards),
        "scan": scan, "research": research, "history_unavailable": unavailable,
        "digest_timezone_valid": valid_zone,
    }, headers=connections.NO_CACHE)


def _preview(path, now):
    """Use the same time windows as WhatsApp, mail and the on-demand Telegram digest."""
    day = connections._local_day(now)
    values = (day, "0", "0", "0")
    email = {"eligible": 0, "review": 0}
    telegram = {"eligible": 0, "review": 0}
    if database.exists(path):
        with closing(connections._open(path)) as conn:
            conn.execute("BEGIN")
            tables = connections._tables(conn)
            values = connections._whatsapp_values(conn, now, day)
            if "jobs" in tables:
                _, rows = mail_digest._snapshot(conn, now, "owner_digest" in tables)
                preferences, _ = search_settings(search_preferences_path())

                def target(title):
                    return eligibility.matches_target_title(title, preferences)

                # Match jf.py digest limits. Each count represents candidates before
                # Telegram truncates the formatted text to its message size.
                for key, bucket, limit in (("eligible", "eligible", 200),
                                           ("review", "needs_eyeball", 300)):
                    email[key] = sum(row["eligibility"] == bucket for row in rows)
                    telegram[key] = len(store.list_by_eligibility(
                        conn, bucket, limit, title_filter=target))
    return {
        "preview_only": True, "day": day, "whatsapp": connections.WHATSAPP_TEMPLATE.format(*values),
        "eligible": int(values[1]), "review": int(values[2]), "follow_ups": int(values[3]),
        "email": email, "telegram": telegram,
    }


@router.get("/digest")
def digest():
    try:
        payload = _preview(Path(config.DB_PATH), datetime.now(timezone.utc))
    except (sqlite3.Error, OSError, ValueError, mail_digest.MailError):
        return JSONResponse({"detail": "Check workspace storage and the digest time zone."},
                            status_code=503, headers=connections.NO_CACHE)
    return JSONResponse(payload, headers=connections.NO_CACHE)
