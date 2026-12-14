"""Tell an outside service that this monitor still works.

The service warns the owner when the signal stops, so a dead computer is noticed
too. Each signal is an empty HTTPS request. It carries no job or personal data.
"""
from __future__ import annotations

from contextlib import closing
from http.client import HTTPException, HTTPSConnection
import time
from urllib.parse import urlsplit

from . import config, market

KEY = "JF_OUTAGE_URL"
EVERY = 300  # Seconds between signals. Let the service wait at least 15 minutes.
TIMEOUT = 15


def address() -> str:
    """The private check-in URL, or an empty string when the owner has not set one."""
    url = config.env(KEY).strip()
    if not url:
        return ""
    if urlsplit(url).scheme != "https" or not market.public_link(url):
        raise ValueError(f"{KEY} must be one https address from your check-in service.")
    return url


def feeds_current(db, now) -> bool:
    """At least half of the enabled boards succeeded within their usual window.

    One broken employer board must not raise an outage. A lost network must.
    A success dated in the future proves nothing about the present.
    """
    rows = db.execute("""SELECT s.seconds, b.last_ok FROM monitor_sources s
        LEFT JOIN priority_boards b ON b.board=s.board WHERE s.enabled=1""").fetchall()
    current = sum(last is not None and 0 <= now - last <= max(600, 2 * seconds) for seconds, last in rows)
    return bool(rows) and 2 * current >= len(rows)


def signal(url) -> bool:
    """Send one request. Never report the address, because it works like a password."""
    parts = urlsplit(url)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    try:
        with closing(HTTPSConnection(parts.hostname, parts.port, timeout=TIMEOUT)) as conn:
            conn.request("GET", path, headers={"User-Agent": "RoleTrail"})
            return 200 <= conn.getresponse().status < 300
    except (OSError, HTTPException, ValueError):
        return False


def tick() -> str:
    """Run from the monitor loop. Withhold the signal when the feeds are stale."""
    from . import monitor_state

    url = address()
    if not url:
        return "off"
    with closing(monitor_state.connect()) as db:
        now = int(time.time())
        if not feeds_current(db, now):
            result = "withheld"
        else:
            result = "sent" if signal(url) else "failed"
        monitor_state.record_signal(db, now, result)
    return result
