"""Employer-specific public career cards. All parsing is offline."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from html.parser import HTMLParser
import json
import re
from urllib.parse import urlsplit

from .base import JobPosting, html_to_text

EMPLOYERS = {
    "www.thegatewaycorp.com": "Gateway Group",
    "jobs.jobvite.com": None,  # Shared host. Only the exact tenant tuples below are approved.
    "www.aegissofttech.com": "Aegis Soft Tech",
    "www.fibe.in": "Fibe",
}
_GATEWAY = ("https://www.thegatewaycorp.com/careers", "gateway-group")
_JOBVITE = {
    ("https://jobs.jobvite.com/ness/jobs/", "Ness Digital Engineering", "ness-digital"):
        ("ness", "Ness Digital Engineering Careers"),
    ("https://jobs.jobvite.com/nutanix", "Nutanix", "nutanix"):
        ("nutanix", "Nutanix Careers"),
    ("https://jobs.jobvite.com/zones/jobs", "Zones", "zones"):
        ("zones", "Zones LLC. Careers"),
}
_AEGIS = {
    "snowflake": "Snowflake Developers", "apache-spark": "Apache Spark Developers",
    "dotnet": "ASP.NET Developers", "big-data": "Big Data Developers",
    "dynamics-365": "Dynamics 365 Developers", "seo": "SEO Executives",
}


def _text(parts):
    return " ".join("".join(parts).split()).replace(" ,", ",")


_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_INACTIVE = frozenset("hidden is-hidden d-none invisible disabled is-disabled template".split())


def _inactive(tag, attrs):
    if (tag in {"template", "script", "style", "noscript"} or {"hidden", "inert", "disabled"} & attrs.keys()
            or any((attrs.get(key) or "").strip().lower() == "true" for key in ("aria-hidden", "aria-disabled"))
            or _INACTIVE.intersection((attrs.get("class") or "").lower().split())):
        return True
    return bool(re.search(r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse))\b",
                          attrs.get("style") or "", re.I))


class _Cards(HTMLParser):
    """Keep each title and location within its own job link or table row."""

    def __init__(self, tenant):
        super().__init__()
        self.gateway = not tenant
        self.path = re.compile(rf"/{re.escape(tenant)}/job/([A-Za-z0-9]{{8}})"
                               if tenant else r"/jobs/([0-9]{3,10})")
        self.name_cell = False
        self.rows = {}
        self.rejected = set()
        self.skipped = []
        self.row = None
        self.field = None
        self.heading = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.skipped or _inactive(tag, a):
            if tag not in _VOID:
                self.skipped.append(tag)
            return
        classes = (a.get("class") or "").split()
        closed = any(c.lower() in {"closed", "expired", "job-closed", "job-expired"} for c in classes)
        if tag == "title":
            self.field = self.heading
        if self.gateway:
            if tag == "a":
                self.row = None
                if "rolecard" in classes:
                    self.row = {"href": a.get("href"), "title": [], "city": [a.get("data-loc") or ""], "text": []}
            elif tag == "div" and self.row and "t" in classes:
                self.field = self.row["title"]
        elif tag == "tr":
            self.row = {"title": [], "city": [], "req": [], "text": []}
        elif self.row and tag == "td":
            self.field = self.row["city"] if "jv-job-list-location" in classes else None
            if "jv-job-list-req" in classes:
                self.field = self.row["req"]
            self.name_cell = "jv-job-list-name" in classes
        elif self.row and tag == "a" and self.name_cell:
            if "href" in self.row:
                self.row = None
                return
            self.row["href"] = a.get("href")
            self.field = self.row["title"]
        if self.row and closed:
            self.row["text"].append("Closed")

    def handle_data(self, data):
        if self.skipped:
            return
        if self.row:
            self.row["text"].append(data)
        if self.field is not None:
            self.field.append(data)

    def handle_endtag(self, tag):
        if self.skipped:
            if self.skipped[-1] == tag:
                self.skipped.pop()
            return
        if tag in ("title", "td", "tr", "div", "a"):
            self.field = None
        if tag in ("td", "tr"):
            self.name_cell = False
        if tag == ("a" if self.gateway else "tr") and self.row:
            row, self.row = self.row, None
            path = row.get("href") or ""
            match = self.path.fullmatch(path)
            if not match or match[1] in self.rejected:
                return
            code = match[1]
            title, city = _text(row["title"]), _text(row["city"])
            status = " ".join(" ".join(row["text"]).split())
            if (not 2 <= len(title) <= 220 or len(city) > 180
                    or title.lower() in ("apply", "apply now", "view role", "view job")
                    or _CLOSED.search(status) or _CLOSED.search(title)):
                self.rejected.add(code)
                self.rows.pop(code, None)
                return
            req = _text(row.get("req", []))
            entry = (path, title, city, req)
            if code in self.rows and self.rows[code] != entry:
                self.rejected.add(code)
                self.rows.pop(code)
                return
            self.rows[code] = entry


_FIBE = {
    "software-engineer": "Software Engineer",
    "qa-lead-automation-and-manual-testing": "QA Lead (Automation and Manual Testing)",
}
_CLOSED = re.compile(
    r"\b(?:closed|expired|no longer (?:available|open|accepting|hiring)|"
    r"(?:role|position|job) (?:is |has been )?(?:filled|unavailable|removed)|"
    r"not accepting (?:new )?applications|applications? (?:have )?ended)\b", re.I,
)


def _fibe(html, url, company, slug):
    key = slug.removeprefix("fibe-")
    title = _FIBE.get(key)
    if not title or slug != "fibe-" + key or url != f"https://www.fibe.in/careers/{key}/":
        return []
    # Fibe also advertises loans on its job pages. A generic Apply button or
    # a Pune mailing address in the footer is not evidence of an opening.
    if (not re.search(r"<title>\s*Fibe \(formerly EarlySalary\) Careers\s*</title>", html)
            or not re.search(r'<link\s+rel="canonical"\s+href="' + re.escape(url) + '"', html)
            or not re.search(r"<h1\b[^>]*>\s*" + re.escape(title) + r"\s*</h1>", html)
            or not re.search(r'<input\b[^>]*id="dropzone-file"[^>]*type="file"', html)):
        return []
    text = " ".join(html_to_text(html, limit=100000).split())
    body, application, controls = text.partition("Apply for this Job")
    if (_CLOSED.search(text) or not application or "Upload Resume" not in controls
            or "Submit & apply" not in controls):
        return []
    description = re.search(
        re.escape(title) + r"\s+Job location\s*:\s*Pune\s+Job Description\s*:\s*(.{60,})$", body)
    if not description or not re.search(r"\bLocation\s*:\s*Pune\b", description[1]):
        return []
    return [JobPosting(
        source="static:" + slug, company=company, title=title, location="Pune",
        url=url, board_posting_id=key, description=description[1].strip()[:6000],
        description_is_summary=True,
    )]


def _aegis(html, url, company, slug):
    # Each reviewed detail URL identifies one explicitly advertised developer
    # or SEO role. Never promote links in the general careers navigation.
    key = slug.removeprefix("aegis-")
    title = _AEGIS.get(key)
    if (not title or slug != "aegis-" + key
            or url != f"https://www.aegissofttech.com/careers/{key}-jobs"):
        return []
    visible = " ".join(html_to_text(html, limit=100000).split())
    if (_CLOSED.search(visible) or f"Job Title: {title} Location:" not in visible or "Apply for job" not in visible
            or "Roles and Responsibilities" not in visible):
        return []
    scripts = re.findall(r"""<script\b[^>]*type=["']application/ld\+json["'][^>]*>(.*?)</script>""",
                         html, re.I | re.S)
    for script in scripts:
        # The live schema has invalid 00.00 salary placeholders. Discard
        # those two amounts without altering dates, job fields or other JSON.
        script = re.sub(r'("(?:minValue|maxValue)"\s*:\s*)00\.00(?=\s*[,}])', r"\1null", script)
        try:
            item = json.loads(script)
            if not isinstance(item, dict) or item.get("@type") != "JobPosting":
                continue
            org = item["hiringOrganization"]
            if (org["name"] != "Aegis Softtech" or org["sameAs"] != url
                    or item["title"] != ("SEO" if key == "seo" else title) + " Jobs"
                    or item["employmentType"] != "FULL_TIME"):
                continue
            address = item["jobLocation"]["address"]
            if address["addressCountry"] != "India" or address["addressLocality"] != "Gujarat":
                continue
            posted = date.fromisoformat(item["datePosted"])
            until = date.fromisoformat(item["validThrough"])
            zone = timezone(timedelta(hours=5, minutes=30))
            if not posted <= datetime.now(zone).date() <= until:
                continue
            expiry = int(datetime.combine(until, time.max, zone).timestamp())
        except (TypeError, ValueError, KeyError, OverflowError, RecursionError):
            continue
        return [JobPosting(
            source="static:" + slug, company=company, title=title, location="Gujarat, India",
            url=url, board_posting_id=key, employment_type="FULL_TIME",
            posted_at=posted.isoformat(), source_expires_at=expiry,
            description=visible.split("Roles and Responsibilities", 1)[1].split("Apply for job", 1)[0].strip()[:3500],
            description_is_summary=True,
        )]
    return []


def extract(html: str, url: str, company: str, slug: str) -> list[JobPosting]:
    host = urlsplit(url).hostname
    tenant, heading = _JOBVITE.get((url, company, slug), ("", ""))
    if not tenant and (not company or EMPLOYERS.get(host) != company):
        return []
    if host == "www.fibe.in":
        return _fibe(html, url, company, slug)
    if host == "www.aegissofttech.com":
        return _aegis(html, url, company, slug)
    if not tenant and (url, slug) != _GATEWAY:
        return []
    parser = _Cards(tenant)
    parser.feed(html)
    parser.close()
    if tenant and _text(parser.heading) != heading:
        return []
    if len(parser.rows) > 300:
        raise ValueError("Employer listing count exceeds the page limit.")
    results = []
    for code, (path, title, city, req) in parser.rows.items():
        if re.fullmatch(r"[0-9]+ Locations?", city):
            city = ""
        if not re.fullmatch(r"[0-9]{3,12}", req):
            req = ""
        results.append(JobPosting(
            source="static:" + slug, company=company, title=title, location=city,
            url=f"https://{host}{path}", board_posting_id=code, description_is_summary=True,
            requisition_id=req, req_id=req,
        ))
    return results
