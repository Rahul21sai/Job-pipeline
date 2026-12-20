"""Reviewed India employer pages. Extract only the supplied HTML, without following links."""
from datetime import date, datetime, time, timedelta, timezone
from html.parser import HTMLParser
import json
import re
from urllib.parse import urlsplit

from .alternate_cards import _CLOSED, _VOID, _inactive
from .base import JobPosting, html_to_text
from .india_boards import _ZohoPage

# A board can belong to a group with several independent employers. Only
# reviewed detail IDs and their named hiring entities may be attributed here.
_ZOHO = {
    "qure-ai": ("Qure.ai", "https://career.qure.ai/jobs/Careers", "Qure.ai"),
    "netweb-software": ("NetWeb Software", "https://recruit.netweb.biz/jobs/Careers", "Jobs at NetWeb Software"),
}
_ABC = {
    "ABG111830": ("Data Engineer", "Aditya Birla Capital Limited"),
    "ABG110166": ("Tech Product Manager", "Tech Product Manager at Aditya Birla Capital"),
    "ABG108322": ("Chief Manager", "Aditya Birla Capital (ABC) is the holding company"),
    "ABG110903": ("Data Scientist", "Aditya Birla Capital Limited"),
    "ABG111943": ("Senior Data Scientist", "Aditya Birla Capital Limited"),
}
_BURST = ("dc-dev-183", "ladm-dm-003", "ler-jv-006", "ler-pyt-001")
_ABG_ROOT = "https://careers.adityabirla.com/job-search/job-details/"
_BURST_ROOT = "https://www.qburst.com/en-in/company/career/openings/job-details/"
SOURCES = {
    "jar": ("Jar", "https://www.myjar.app/careers"),
    **{slug: (name, url) for slug, (name, url, _) in _ZOHO.items()},
    **{"abc-" + code.lower(): ("Aditya Birla Capital", _ABG_ROOT + code) for code in _ABC},
    **{"qburst-" + code: ("Qburst Technologies", _BURST_ROOT + code + "/") for code in _BURST},
}
EMPLOYERS = {urlsplit(url).hostname: name for name, url in SOURCES.values()}
_INDIA = timezone(timedelta(hours=5, minutes=30))
_JAR_LINK = re.compile(r"https://changejar\.applytojob\.com/apply/(job_[0-9]{14}_[A-Z0-9]{16})")


def _text(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def _zoho(html, url, slug):
    parser = _ZohoPage()
    parser.feed(html)
    parser.close()
    if (parser.board_url != url or len(parser.jobs) != 1
            or f"<title>{_ZOHO[slug][2]}</title>" not in html):
        return
    rows = json.loads(parser.jobs[0])
    if not isinstance(rows, list) or len(rows) > 300:
        return
    for item in rows:
        if (not isinstance(item, dict) or item.get("Publish") is not True
                or item.get("Is_Locked") is not False):
            continue
        code = _text(item.get("id"))
        title = _text(item.get("Posting_Title"))
        if not re.fullmatch("[0-9]{12,22}", code) or not title or _CLOSED.search(title):
            continue
        try:
            posted = date.fromisoformat(item.get("Date_Opened"))
        except (TypeError, ValueError):
            continue
        if posted > datetime.now(_INDIA).date():
            continue
        place = [_text(item.get(k)) for k in ("City", "Country")]
        remote = item.get("Remote_Job") is True
        yield JobPosting(
            source="static:" + slug, company=SOURCES[slug][0], title=title,
            url=f"{url}/{code}", board_posting_id=code, posted_at=posted.isoformat(),
            location=", ".join(filter(None, place)) or ("Remote" if remote else ""),
            workplace_type="remote" if remote else "",
            description=html_to_text(_text(item.get("Job_Description")), limit=6000),
            description_is_summary=True,
        )


class _Jar(HTMLParser):
    """Bind the employer's visible job title to the JazzHR link inside that card."""

    def __init__(self):
        super().__init__()
        self.stack = []
        self.skip = 0
        self.start = self.title_level = None
        self.rows = []

    def handle_starttag(self, tag, attrs):
        if tag in _VOID:
            return
        fields = dict(attrs)
        self.stack.append(tag)
        depth = len(self.stack)
        if self.skip or _inactive(tag, fields):
            self.skip = self.skip or depth
            return
        classes = (fields.get("class") or "").split()
        if tag == "div" and "job-item" in classes and fields.get("data-department"):
            self.start = depth
            self.title, self.words, self.links = [], [], []
        elif self.start and tag == "div" and "font-frank" in classes:
            self.title_level = depth
        elif self.start and tag == "a":
            self.links.append(fields.get("href") or "")

    def handle_data(self, text):
        if not self.skip and self.start:
            self.words.append(text)
            if self.title_level:
                self.title.append(text)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1] != tag:
            return
        depth = len(self.stack)
        self.stack.pop()
        if self.skip:
            if self.skip == depth:
                self.skip = 0
            return
        if self.title_level == depth:
            self.title_level = None
        if self.start == depth:
            self.start = None
            title = _text("".join(self.title))
            text = _text(" ".join(self.words))
            match = _JAR_LINK.fullmatch(self.links[0]) if len(self.links) == 1 else None
            if match and 2 <= len(title) <= 180 and not _CLOSED.search(text):
                self.rows.append(JobPosting(
                    source="static:jar", company="Jar", title=title, url=match[0],
                    location="Bengaluru" if "• Bengaluru" in text else "",
                    board_posting_id=match[1], description_is_summary=True,
                ))


def _job_detail(html, url, company, slug):
    if slug.startswith("abc-"):
        code = slug[4:].upper()
        title, evidence = _ABC[code]
        text = _text(html_to_text(html, limit=80000))
        location = re.search(r"Location\s*:\s*(India .{2,120}?)\s+Organization\s*:\s*Financial Services", text)
        if (not location or f"<h1>{title}</h1>" not in html or evidence not in text
                or f'href="https://abgcareers.peoplestrong.com/job/detail/{code}">Apply to Job' not in html
                or _CLOSED.search(text)):
            return []
        description = text.partition("Job Description:")[2].partition("Important")[0].strip()
        if len(description) < 80:
            return []
        return [JobPosting(
            source="static:" + slug, company=company, board_posting_id=code, requisition_id=code,
            title=title, location=location[1], url=url, description=description[:6000],
            description_is_summary=True,
        )]

    scripts = re.findall(r'<script\b[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S)
    for script in scripts:
        tree = json.loads(script)
        for job in tree.get("@graph", []) if isinstance(tree, dict) else ():
            if not isinstance(job, dict) or job.get("@type") != "JobPosting":
                continue
            title = _text(job.get("title"))
            org = job["hiringOrganization"]
            locations = job["jobLocation"]
            if not isinstance(locations, list):
                locations = [locations]
            places = [_text(loc["name"]) for loc in locations]
            if (job.get("url") != url or job.get("@id") != url + "#jobposting"
                    or org["name"] != "QBurst" or org["@id"] != "https://www.qburst.com/#organization"
                    or not 1 <= len(places) <= 16 or not all(place.startswith("India - ") for place in places)
                    or not title or _CLOSED.search(title)):
                continue
            visible = _text(html_to_text(html, limit=80000))
            if f"Apply For {title}" not in visible or _CLOSED.search(visible):
                continue
            posted = date.fromisoformat(job["datePosted"][:10])
            expiry = None
            today = datetime.now(_INDIA).date()
            if "validThrough" in job:
                until = date.fromisoformat(job["validThrough"][:10])
                if until < today:
                    continue
                expiry = int(datetime.combine(until, time.max, _INDIA).timestamp())
            if posted <= today:
                return [JobPosting(
                    source="static:" + slug, company=company, title=title, url=url,
                    location="; ".join(dict.fromkeys(places))[:500], board_posting_id=slug[7:],
                    posted_at=posted.isoformat(),
                    source_expires_at=expiry, description=html_to_text(job["description"], limit=6000),
                    description_is_summary=True,
                )]
    return []


def extract(html, url, company, slug) -> list[JobPosting]:
    if SOURCES.get(slug) != (company, url):
        return []
    try:
        if slug in _ZOHO:
            rows = list(_zoho(html, url, slug))
        elif slug == "jar":
            if "<title>Careers At Jar - Join The Leading Gold Savings App In India</title>" not in html:
                return []
            parser = _Jar()
            parser.feed(html)
            parser.close()
            rows = parser.rows
        else:
            return _job_detail(html, url, company, slug)
    except (KeyError, TypeError, AttributeError, RecursionError, OverflowError, ValueError):
        return []
    unique = {r.board_posting_id: r for r in rows}
    return rows if len(unique) == len(rows) <= 300 else []
