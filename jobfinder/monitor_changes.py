"""Durable diffs between complete public snapshots. No network during observation."""

import hashlib
import html
import json
import re

from . import watch
from .discover.base import canonical_job_url

_CITY = re.compile(r"\b(?:bengaluru|bangalore|blr)\b", re.I)
_TECH = re.compile(
    r"\b(?:software|developer|programmer|sde\d*|sre|sdet|swe|qa|quality assurance|"
    r"data|ai|ml|mlops|machine learning|llm|genai|artificial intelligence|"
    r"devops|cloud|platform|systems?|infrastructure|site reliability|network|"
    r"cybersecurity|security engineer|it|database|embedded|firmware|hardware|"
    r"semiconductor|vlsi|chip design|robotics|automation|test engineer|"
    r"full[ -]?stack|front[ -]?end|back[ -]?end|web|android|ios|mobile|"
    r"ui|ux|product designer|technical product|solutions? architect|"
    r"python|java|golang|javascript|react|kubernetes|sap|salesforce developer)\b", re.I)
_NON_TECH = re.compile(r"\b(?:sales|marketing|recruiter|recruiting|talent acquisition|"
                       r"data entry|account executive|business development)\b", re.I)


def bengaluru_tech(title, location, _preferences=None):
    """A broad, explicit city/title filter. No claim of personal eligibility."""
    return bool(_CITY.search(location) and _TECH.search(title) and not _NON_TECH.search(title))


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS monitor_options(
            id INTEGER PRIMARY KEY CHECK(id=1), scope TEXT, change_alerts INTEGER,
            collection INTEGER, applications INTEGER);
        CREATE TABLE IF NOT EXISTS monitor_history(
            board TEXT, ident TEXT, missing INTEGER, digest TEXT,
            PRIMARY KEY(board,ident));
        CREATE TABLE IF NOT EXISTS monitor_events(
            id INTEGER PRIMARY KEY, board TEXT, ident TEXT, detected INTEGER, kind TEXT,
            title TEXT, detail TEXT, url TEXT, status TEXT, due INTEGER,
            attempts INTEGER DEFAULT 0, accepted INTEGER);
        CREATE INDEX IF NOT EXISTS monitor_change_queue ON monitor_events(status,due);
        CREATE INDEX IF NOT EXISTS monitor_change_job ON monitor_events(board,ident,id);
        CREATE INDEX IF NOT EXISTS monitor_change_time ON monitor_events(board,detected);
    """)


def _flat(value):
    return " ".join(value.split()).casefold()


def _digest(raw):
    if isinstance(raw, dict):
        value = (raw.get("content") or raw.get("descriptionPlain")
                 or raw.get("descriptionHtml") or raw.get("description"))
    else:
        value = getattr(raw, "description", None)
    if not isinstance(value, str) or not value.strip():
        return None
    plain = _flat(re.sub("<[^<>]*>", " ", html.unescape(value)))
    return hashlib.sha256(plain.encode("utf-8", "replace")).hexdigest() if plain else None


def _difference(old, new, digest):
    differences = {}
    for name in ("title", "location"):
        if _flat(old[name]) != _flat(new[name]):
            differences[name] = [old[name], new[name]]
    if old["deadline"] != new["deadline"]:
        differences["deadline"] = [old["deadline"], new["deadline"]]
    if (canonical_job_url(old["url"]) or old["url"]) != (canonical_job_url(new["url"]) or new["url"]):
        differences["url"] = [old["url"], new["url"]]
    if digest and old["digest"] and digest != old["digest"]:
        differences["description"] = [old["digest"], digest]
    return differences


def _record(db, old, now, kind, detail, title, url, notify):
    # Do not send a change before its original alert, or release preview changes later.
    key = old["board"], old["ident"]
    db.execute("""UPDATE monitor_events SET status='superseded'
                  WHERE board=? AND ident=? AND status='pending'""", key)
    send = notify and old["state"] == "sent"
    db.execute("""INSERT INTO monitor_events
        (board,ident,detected,kind,title,detail,url,status,due) VALUES(?,?,?,?,?,?,?,?,?)""",
        (*key, now, kind, title, json.dumps(detail), url, "pending" if send else "local", now))


def observe(db, board, rows, now, baseline, match, raw, notify):
    """Called inside the same transaction as the incoming priority snapshot."""
    if baseline:
        db.execute("DELETE FROM monitor_history WHERE board=?", (board,))
        db.execute("UPDATE monitor_events SET status='superseded' WHERE board=? AND status='pending'",
                   (board,))
    old_rows = {} if baseline else {
        row["ident"]: row for row in db.execute("""
            SELECT p.*,h.digest,coalesce(h.missing,0) missing
            FROM priority_posts p LEFT JOIN monitor_history h USING(board,ident)
            WHERE p.board=? AND (p.live=1 OR h.ident IS NOT NULL)""", (board,))}
    history = []
    for ident, (title, location, url, _, deadline) in rows.items():
        old = old_rows.pop(ident, None)
        live = deadline is None or deadline > now
        prior_match = bool(old and match(old["title"], old["location"]))
        if not prior_match and not match(title, location):
            continue
        digest = _digest((raw or {}).get(ident, {}))
        # Missing text is not evidence of an edit. Keep the last comparable
        # hash so a later complete description can still be checked.
        if digest is None and old:
            digest = old["digest"]
        if not old or old["missing"] or old["digest"] != digest:
            history.append((board, ident, 0, digest))
        if not old:
            continue  # New appearances use the existing priority queue and receipts.
        new = dict(title=title, location=location, url=url, deadline=deadline)
        detail = _difference(old, new, digest)
        if live and (old["missing"] == 2 or (old["deadline"] is not None and old["deadline"] <= now
                                               and not old["live"])):
            kind = "relisted"
        elif not live and old["live"]:
            kind = "deadline passed"
            detail["deadline"] = [old["deadline"], deadline]
        elif live and detail:
            kind = "edited"
        else:
            continue
        _record(db, old, now, kind, detail, title, url, notify)
    for ident, old in old_rows.items():
        if old["missing"] == 2 or not match(old["title"], old["location"]):
            continue
        if old["live"]:
            history.append((board, ident, 1, old["digest"]))
        elif old["missing"] == 1:
            history.append((board, ident, 2, old["digest"]))
            _record(db, old, now, "no longer listed", {}, old["title"], old["url"], notify)
    db.executemany("INSERT OR REPLACE INTO monitor_history VALUES(?,?,?,?)", history)


def reserve(db, now):
    """Call under BEGIN IMMEDIATE, after checking primary queue and chat cooldown."""
    db.execute("UPDATE monitor_events SET status='expired' WHERE status='pending' AND detected<?",
               (now-watch.DAY,))
    row = db.execute("""
        SELECT e.*,s.company FROM monitor_events e
        JOIN monitor_sources s ON s.board=e.board AND s.enabled=1
        JOIN priority_boards b ON b.board=e.board
        JOIN priority_posts p ON p.board=e.board AND p.ident=e.ident
        JOIN monitor_options o ON o.id=1 AND o.change_alerts=1
        WHERE e.status='pending' AND e.due<=? AND e.detected>=?
          AND b.last_ok BETWEEN ?-max(600,2*s.seconds) AND ? AND e.detected<=?
          AND (p.live=1)=(e.kind IN ('edited','relisted'))
          AND NOT EXISTS (SELECT 1 FROM monitor_events a
              WHERE a.board=e.board AND a.ident=e.ident
              AND (a.status='uncertain' OR a.accepted>?))
        ORDER BY e.id LIMIT 1""", (now, now-watch.DAY, now, now, now, now-300)).fetchone()
    if row:
        db.execute("UPDATE monitor_events SET status='uncertain',attempts=attempts+1 WHERE id=?",
                   (row["id"],))
    return row


def text(event):
    lines = [f"{event['kind'].capitalize()} · {event['company']}", event["title"],
             f"Detected: {watch._stamp(event['detected'])}"]
    if event["kind"] == "no longer listed":
        lines.append("Absent in two complete checks. Confirm with the employer.")
    for name, (a, b) in json.loads(event["detail"]).items():
        if name == "description":
            lines.append("Job description changed.")
        elif name == "url":
            lines.append("Posting link changed.")
        else:
            if name == "deadline":
                a, b = [watch._stamp(v) if v else None for v in (a,b)]
            lines.append(f"{name.capitalize()}: {a or 'Unknown'} → {b or 'Unknown'}")
    return "\n".join([*lines, event["url"]])


def resolve(db, event_id, accepted, now):
    with db:
        changed = db.execute("""UPDATE monitor_events SET status=?,accepted=?
            WHERE id=? AND status='uncertain'""",
            ("sent" if accepted else "dismissed", now if accepted else None, event_id)).rowcount
        if not changed:
            raise ValueError("No unconfirmed change with this ID.")
