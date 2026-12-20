"""Extract the public first page of Jio's Engineering & Technology job list."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import re

from .base import JobPosting

_ORIGIN = "https://careers.jio.com/"
_ENGINEERING = "tBOU2f2ubJIKJJaEorlljoC0jBhJb9cLpWXiiP5HyBU="
URL = (_ORIGIN + "frmfuncwisejob.aspx?func=09Bqkj0vwzk=&desc=" + _ENGINEERING
       + "&flag=/wASbQn4xyQ=")
_FIELD = re.compile(r"MainContent_lstJoblist_(hylUser|Label1|Label2|lblfunctional)_([0-9]{1,2})")
# Preserve the published '+' characters. Form query decoding turns them into spaces.
_VALUE = r"[A-Za-z0-9+/]{20,220}={0,2}"
_DETAIL = re.compile(r"frmjobdescription\.aspx\?JBTITLE=" + _VALUE + "&jbID=" + _VALUE
                     + "&funcCode=" + re.escape(_ENGINEERING))
_IST = timezone(timedelta(hours=5, minutes=30))


class _Jobs(HTMLParser):
    """Join the public display fields by ASP.NET list index, ignoring form state."""

    def __init__(self):
        super().__init__()
        self.rows = {}
        self.active = None

    def handle_starttag(self, tag, attrs):
        self.active = None
        if tag not in ("a", "span"):
            return
        fields = dict(attrs)
        match = _FIELD.fullmatch(fields.get("id") or "")
        if not match:
            return
        key, index = match.groups()
        if (key == "hylUser") != (tag == "a"):
            return
        row = self.rows.setdefault(index, {})
        if key in row:
            row["conflict"] = True
            return
        if tag == "a":
            row["href"] = fields.get("href") or ""
        self.active = row[key] = []

    def handle_data(self, data):
        if self.active is not None:
            self.active.append(data)

    def handle_endtag(self, tag):
        self.active = None


def extract(html: str, url: str, company: str, slug: str) -> list[JobPosting]:
    if (url, company, slug) != (URL, "Jio", "jio"):
        return []
    parser = _Jobs()
    parser.feed(html)
    parser.close()
    today = datetime.now(_IST).date()
    roles = {}
    seen_links = set()
    for row in parser.rows.values():
        if row.get("conflict") or not _DETAIL.fullmatch(row.get("href", "")):
            continue
        title, posted, location, category = (
            " ".join("".join(row.get(key, [])).split())
            for key in ("hylUser", "Label1", "Label2", "lblfunctional")
        )
        match = re.fullmatch(r"([^<>]{2,180}?)\s*\(\s*([0-9]{7,12})\s*\)", title)
        if not match or category != "Engineering & Technology" or not 1 <= len(location) <= 160:
            continue
        try:
            day = datetime.strptime(posted, "%d %b %Y").date()
        except ValueError:
            continue
        if day > today:
            continue
        role, code = match.groups()
        if code in roles or row["href"] in seen_links:
            continue
        seen_links.add(row["href"])
        roles[code] = JobPosting(
            source="static:jio", company="Jio", title=role.strip(), location=location,
            posted_at=day.isoformat(), url=_ORIGIN + row["href"], board_posting_id=code,
            requisition_id=code, req_id=code, description_is_summary=True,
        )
    return list(roles.values())
