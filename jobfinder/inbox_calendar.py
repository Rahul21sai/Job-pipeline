"""Read explicitly confirmed interview times and produce private calendar copies."""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_CALENDAR_BYTES = 100_000
INTERVIEW = re.compile(r"\binterviews?\b", re.I)
CALENDAR_EVENTS = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events.owned"


class InboxProblem(ValueError):
    """Safe to report without exposing inbox content or connection secrets."""


@dataclass(frozen=True)
class Interview:
    uid: str
    start: datetime
    end: datetime

    @property
    def selection(self):
        raw = f"{self.uid}/{self.start.isoformat()}/{self.end.isoformat()}"
        return hashlib.sha256(raw.encode()).hexdigest()[:24]


@dataclass(frozen=True)
class CalendarNotice:
    uid: str
    sequence: int
    interview: Interview | None


def _timestamp(parameters, value):
    match = re.fullmatch(r"([0-9]{8}T[0-9]{6})(Z?)", value.upper())
    if not match:
        raise ValueError
    date = datetime.strptime(match[1], "%Y%m%dT%H%M%S")
    fields = parameters.split(";") if parameters else []
    for i, field in enumerate(fields):
        if field.upper() == "VALUE=DATE-TIME":
            del fields[i]
            break
    parameters = ";".join(fields)
    if match[2] and not parameters:
        return date.replace(tzinfo=timezone.utc)
    tzid = re.fullmatch(r'TZID=(?:"([A-Za-z0-9_+./-]{1,100})"|([A-Za-z0-9_+./-]{1,100}))', parameters, re.I)
    if match[2] or not tzid:
        raise ValueError
    name = tzid[1] or tzid[2]
    if name.startswith("/") or ".." in name:
        raise ValueError
    zone = ZoneInfo(name)
    local = date.replace(tzinfo=zone)
    if local.utcoffset() != local.replace(fold=1).utcoffset():
        raise ValueError
    return local.astimezone(timezone.utc)


def _event(method, properties):
    unsupported = method not in {"", "PUBLISH", "REQUEST", "CANCEL"}
    one = {}
    for key, parameters, value in properties:
        if key in {"RRULE", "RDATE", "EXDATE", "EXRULE", "RECURRENCE-ID", "DURATION"}:
            unsupported = True
        if key not in {"STATUS", "SUMMARY", "UID", "DTSTART", "DTEND", "SEQUENCE"}:
            continue
        if key in one:
            if key in {"UID", "SEQUENCE"} and one[key] != (parameters, value):
                return None
            unsupported = True
            continue
        one[key] = (parameters, value)
    parameters, uid = one.get("UID", ("", ""))
    if parameters or not uid or len(uid) > 1024:
        return None
    parameters, value = one.get("SEQUENCE", ("", "0"))
    if parameters or not re.fullmatch(r"[0-9]{1,10}", value):
        return None
    sequence = int(value)
    if not re.fullmatch(r"[0-9a-f]{64}@roletrail\.invalid", uid):
        uid = f"{hashlib.sha256(uid.encode()).hexdigest()}@roletrail.invalid"
    # A newer revision with a known identity supersedes older times even when
    # its schedule cannot be interpreted safely.
    unavailable = CalendarNotice(uid, sequence, None)
    if unsupported or method == "CANCEL":
        return unavailable
    status_key, status = one.get("STATUS", ("", ""))
    status = status.upper() if not status_key else ""
    if status != "CONFIRMED" or not INTERVIEW.search(one.get("SUMMARY", ("", ""))[1]):
        return unavailable
    try:
        start = _timestamp(*one["DTSTART"])
        end = _timestamp(*one["DTEND"])
    except (KeyError, ValueError, OverflowError, ZoneInfoNotFoundError):
        return unavailable
    if end <= start:
        return unavailable
    return CalendarNotice(uid, sequence, Interview(uid, start, end))


def parse_calendar(body, mime_method=None):
    if len(body) > MAX_CALENDAR_BYTES:
        return ()
    try:
        unfolded = re.sub(r"(?:\r\n|\r|\n)[ \t]", "", body.decode("utf-8-sig"))
    except UnicodeDecodeError:
        return ()
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", unfolded):
        return ()
    lines = re.split(r"\r\n|\r|\n", unfolded.strip("\r\n"))
    if len(lines) < 2 or lines[0].upper() != "BEGIN:VCALENDAR" or lines[-1].upper() != "END:VCALENDAR":
        return ()
    stack = ["VCALENDAR"]
    method, events, event = None, [], []
    for line in lines[1:-1]:
        head, separator, value = line.partition(":")
        if not separator:
            return ()
        name, _, parameters = head.partition(";")
        name, component = name.upper(), value.upper()
        if name == "BEGIN" and not parameters:
            if not re.fullmatch(r"[A-Z][A-Z0-9-]{0,39}", component) or len(stack) >= 8:
                return ()
            stack.append(component)
        elif name == "END" and not parameters:
            if len(stack) <= 1 or component != stack[-1]:
                return ()
            if stack == ["VCALENDAR", "VEVENT"]:
                events.append(event)
                event = []
            stack.pop()
        elif stack == ["VCALENDAR"] and name == "METHOD":
            if method is not None or parameters:
                return ()
            method = value.upper()
        elif stack == ["VCALENDAR", "VEVENT"]:
            event.append((name, parameters, value))
    if stack != ["VCALENDAR"]:
        return ()
    calendar_method = method or ""
    if mime_method:
        declared = mime_method.upper()
        calendar_method = declared if calendar_method in {"", declared} else None
    return tuple(item for props in events if (item := _event(calendar_method, props)) is not None)


def from_message(raw):
    """Extract the safe calendar subset after the caller validates the mail size."""
    message = BytesParser(policy=policy.default).parsebytes(raw)
    pending = [message]
    notices = []
    while pending:
        part = pending.pop()
        if part.get_content_maintype() == "message":
            continue
        if part.is_multipart():
            pending.extend(reversed(list(part.iter_parts())))
            continue
        filename = part.get_filename() or ""
        if part.get_content_type() == "text/calendar" or filename.lower().endswith(".ics"):
            method = part.get_param("method")
            notices.extend(parse_calendar(part.get_payload(decode=True) or b"", str(method or "")))
    return notices


def resolve(notices):
    """Prefer the latest visible revision and suppress unavailable or conflicting dates."""
    latest = {}
    for notice in notices:
        old = latest.get(notice.uid)
        if old is None or notice.sequence > old[0]:
            latest[notice.uid] = (notice.sequence, {notice.interview})
        elif notice.sequence == old[0]:
            old[1].add(notice.interview)
    return tuple(next(iter(items)) for _, items in latest.values() if len(items) == 1 and None not in items)


def select(items, selection):
    matches = {item for item in items if item.selection == selection}
    if len(matches) != 1:
        raise InboxProblem("That interview selection is unavailable. Preview the source again.")
    return matches.pop()


def export(item, path, now=None):
    """Write one fresh 0600 .ics containing only the time range and a generic title."""
    if path.suffix.lower() != ".ics":
        raise InboxProblem("Choose a new file ending in .ics.")
    fmt = "%Y%m%dT%H%M%SZ"
    lines = (
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//RoleTrail//Private Interview//EN",
        "BEGIN:VEVENT", f"UID:{item.uid}", "SUMMARY:Interview", "CLASS:PRIVATE", "STATUS:CONFIRMED",
        f"DTSTAMP:{(now or datetime.now(timezone.utc)).strftime(fmt)}",
        f"DTSTART:{item.start.strftime(fmt)}", f"DTEND:{item.end.strftime(fmt)}",
        "END:VEVENT", "END:VCALENDAR", "",
    )
    # Fold the generated ASCII UID property at the iCalendar 75-octet limit.
    data = "\r\n".join(line if len(line) <= 75 else line[:75] + "\r\n " + line[75:] for line in lines)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as file:
            file.write(data.encode("ascii"))
    except OSError:
        raise InboxProblem("Could not create the calendar file. Choose a new writable path.") from None


def _same_time(endpoint, expected):
    if not isinstance(endpoint, dict) or not isinstance(endpoint.get("dateTime"), str):
        return False
    try:
        timestamp = datetime.fromisoformat(endpoint["dateTime"])
    except ValueError:
        return False
    return timestamp.tzinfo is not None and timestamp == expected


def import_primary(http, item, access_token):
    """Import one redacted event; recognize a previous copy before attempting a write."""
    headers = {"Authorization": f"Bearer {access_token}"}
    existing = http(
        "Google Calendar", "GET", CALENDAR_EVENTS, headers=headers,
        params={"iCalUID": item.uid, "maxResults": 10, "showDeleted": "false"},
    )
    events = existing.get("items", [])
    if not isinstance(events, list):
        raise InboxProblem("Google Calendar returned an unexpected list response.")
    if events or existing.get("nextPageToken"):
        if len(events) == 1 and isinstance(events[0], dict):
            event = events[0]
            if _same_time(event.get("start"), item.start) and _same_time(event.get("end"), item.end):
                return False
        raise InboxProblem("A copy with this event ID already exists. Review it in Google Calendar.")
    record = {
        "iCalUID": item.uid,
        "summary": "Interview",
        "visibility": "private",
        "start": {"dateTime": item.start.isoformat()},
        "end": {"dateTime": item.end.isoformat()},
        "reminders": {"useDefault": False},
    }
    http("Google Calendar", "POST", CALENDAR_EVENTS + "/import", headers=headers, json=record)
    return True
