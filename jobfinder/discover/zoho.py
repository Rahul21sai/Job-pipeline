"""Public-detail verification for Indium's legacy Zoho Recruit listings."""
from __future__ import annotations

from datetime import date, timedelta
from html.parser import HTMLParser
import re

from .ats_boards import BoardError
from .base import JobPosting, html_to_text
from .extra_boards import SearchError

_BOARD = "https://indiumsoft.zohorecruit.com/jobs/Careers"
_LIMIT = 2  # Each detail page is ~1.7 MB. Check only the newest rows per pass.


class _Proof(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = {}

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            attrs = dict(attrs)
            key = attrs.get("property") or attrs.get("name")
            self.tags.setdefault(key, []).append(attrs.get("content") or "")


def _matches(html, job):
    page = _Proof()
    page.feed(html)
    page.close()
    expected = "Indium - " + job.title + " in " + job.location.split(",")[0]
    # In addition to the canonical URL, require an independent requisition ID
    # in Zoho's escaped listing metadata. Never evaluate the client script.
    marker = r"\x22id\x22:\x22" + job.board_posting_id + r"\x22"
    return (page.tags.get("og:url") == [job.url]
            and page.tags.get("twitter:title") == [expected]
            and marker in html
            and not re.search(r"no longer (?:accepting|available)|position (?:is |has been )?closed|"
                              r"job (?:has expired|is closed)", html, re.I))


def indium(rows, company, detail, *, today=None):
    """Require a matching publicly accessible detail for each unflagged role."""
    if company not in ("Indium", "Indium Software"):
        raise BoardError("Unexpected Indium employer.")
    today = today or date.today()
    candidates = {}
    incomplete = False
    for row in rows:
        if not isinstance(row, dict):
            incomplete = True
            continue
        if row.get("Publish", True) is not True or row.get("Is_Locked", False) is not False:
            continue
        try:
            opened = date.fromisoformat(row["Date_Opened"])
        except (ValueError, TypeError, KeyError):
            incomplete = True
            continue
        if not today - timedelta(days=180) <= opened <= today:
            continue
        key, title, city = row.get("id"), row.get("Posting_Title"), row.get("City")
        if not (isinstance(key, str) and re.fullmatch(r"668572[0-9]{12}", key)
                and isinstance(title, str) and title == row.get("Job_Opening_Name")
                and isinstance(city, str) and city.strip() and row.get("Country") == "India"
                and isinstance(row.get("Job_Description"), str) and row["Job_Description"].strip()):
            incomplete = True
            continue
        path = re.sub(r"[^a-zA-Z0-9]+", "-", title).strip("-")
        if not path or re.search(r"\b(?:coderush|hackathon|talent pool)\b", title, re.I):
            continue
        candidates[key] = JobPosting(
            source="zoho:indiumsoft", company=company, board_posting_id=key, title=title,
            location=city + ", India", posted_at=opened.isoformat(),
            description=html_to_text(row["Job_Description"], limit=6000),
            description_is_summary=True, url=f"{_BOARD}/{key}/{path}?source=CareerSite",
            employment_type=row.get("Job_Type") if isinstance(row.get("Job_Type"), str) else "",
        )

    verified = []
    newest = sorted(candidates.values(), key=lambda job: job.posted_at, reverse=True)
    for job in newest[:_LIMIT]:
        if _matches(detail(job.url), job):
            verified.append(job)
        else:
            incomplete = True
    if incomplete or len(newest) > _LIMIT:
        raise SearchError("Indium detail verification incomplete.", verified)
    return verified
