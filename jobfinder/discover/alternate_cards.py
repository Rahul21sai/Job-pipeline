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
    "www.testmuai.com": "TestMu AI",
    "inshorts.zohorecruit.com": "Inshorts",
    "indusnet.freshteam.com": "Indus Net Technologies",
    "www.crestdata.ai": "Crest Data Systems",
    "sentinel.homelane.com": "Homelane",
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


def _inactive(tag, attrs, *, allow_schema=False):
    if (tag in {"template", "style", "noscript"} or (tag == "script" and not allow_schema)
            or {"hidden", "inert", "disabled"} & attrs.keys()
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


_CREST = {
    "forward-deployment-engineer": ("AI Forward Deployed Engineer (FDE)", "Remote"),
    "sse-tl-fullstack-developer": ("SSE Fullstack Developer", "Ahmedabad/Pune"),
}


def _crest(html, url, company, slug):
    key = slug.removeprefix("crestdata-")
    if key not in _CREST or slug != "crestdata-" + key or url != f"https://www.crestdata.ai/jobs/{key}/":
        return []
    title, city = _CREST[key]
    if (f'<link rel="canonical" href="{url}"' not in html or " - Crest Data</title>" not in html
            or not re.search(r"<h1\b[^>]*>\s*" + re.escape(title) + r"\s*</h1>", html)
            or not re.search(r'<form action="/jobs/' + key + r'/#wpcf7-[\w-]+" method="post"', html)):
        return []
    visible = " ".join(html_to_text(html, limit=45000).split())
    body, apply, _ = visible.partition("Apply now")
    match = re.search(re.escape(title + " " + city) + r" No\. Of Positions : [1-9]\d* Location : "
                      + re.escape(city) + r" (Experience\s*:.{100,})", body)
    if not apply or not match or _CLOSED.search(body):
        return []
    return [JobPosting(
        source="static:" + slug, board_posting_id=key, company=company, title=title,
        url=url, location=city, description=match[1][:6000], description_is_summary=True,
    )]


class _IndusNet(HTMLParser):
    """Join the title, description and location only on an identical Freshteam path."""

    def __init__(self):
        super().__init__()
        self.stack = []
        self.brand = []
        self.rows = {}
        self.conflicts = set()

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        field, path = self.stack[-1][1:] if self.stack else ("", "")
        if field == "skip" or _inactive(tag, a):
            field = "skip"
        elif tag == "meta" and a.get("property") == "og:title":
            self.brand.append(a.get("content"))
        elif tag == "ul" and a.get("class") == "job-list":
            field = "list"
        elif field == "list" and tag == "li" and a.get("class") == "heading":
            field = "job"
        elif tag == "a" and field == "job":
            path = a.get("href", "")
            key = re.fullmatch(r"/jobs/([A-Za-z0-9_-]{12})/[\w-]+", path)
            if key and a.get("class") in {"job-title", "location-info", "job-desc text"}:
                field = a["class"]
                row = self.rows.setdefault(key[1], {"path": path})
                if field in row or path != row["path"]:
                    self.conflicts.add(key[1])
                row[field] = []
                path = key[1]
        if tag not in _VOID:
            self.stack.append((tag, field, path))

    def handle_endtag(self, tag):
        if self.stack and self.stack[-1][0] == tag:
            self.stack.pop()

    def handle_data(self, data):
        if self.stack:
            _, field, key = self.stack[-1]
            if field in {"job-title", "location-info", "job-desc text"} and data.strip():
                self.rows[key][field].append(" ".join(data.split()))


def _indusnet(html, url, company, slug):
    if (url, slug) != ("https://indusnet.freshteam.com/jobs", "indus-net"):
        return []
    page = _IndusNet()
    page.feed(html)
    page.close()
    if page.brand != ["Careers - Indus Net Technologies Ltd"] or len(page.rows) > 150:
        return []
    jobs = []
    for key, row in page.rows.items():
        title = " ".join(row.get("job-title", []))
        places = row.get("location-info", [])
        description = " ".join(row.get("job-desc text", []))
        if (key in page.conflicts or not 3 <= len(title) <= 200 or len(places) != 2
                or _CLOSED.search(" ".join((title, description, *places)))):
            continue
        jobs.append(JobPosting(
            source="static:indus-net", company=company, title=title, board_posting_id=key,
            url="https://indusnet.freshteam.com" + row["path"], location=places[0],
            employment_type=places[1], description=description[:2000], description_is_summary=True,
        ))
    return jobs


class _Inshorts(HTMLParser):
    """Read the original Zoho widget. Preserve public links exactly as published."""

    _widget = "348389000000127129"

    def __init__(self):
        super().__init__()
        self.stack = []
        self.title = []
        self.row = None
        self.rows = {}
        self.rejected = set()

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        parent = self.stack[-1][1] if self.stack else ""
        field = parent
        if parent == "skip" or _inactive(tag, a):
            field = "skip"
        elif tag == "title":
            field = "title"
        elif tag == "table" and a.get("id") == "zr-joblist-container":
            field = "table"
        elif tag == "tr" and parent == "table":
            key = a.get("data-rowid", "")
            if (a.get("class") == "jobDetailRow" and re.fullmatch(r"348389[0-9]{12}", key)
                    and a.get("data-wid") == self._widget and a.get("id") == "zr-joblist-detail_" + key):
                field = "row"
                self.row = {"key": key, "cells": [], "links": [], "apply": False}
        elif tag == "td" and parent == "row" and self.row:
            self.row["cells"].append([])
            field = "cell"
        elif tag == "a" and parent == "cell" and self.row:
            if len(self.row["cells"]) == 1 and a.get("class") == "jobdetail":
                self.row["links"].append(a.get("href", ""))
        elif tag == "input" and parent == "cell" and self.row and len(self.row["cells"]) == 5:
            self.row["apply"] = (a.get("id") == "zr-list-smart-applybtn"
                                 and a.get("type") == "button" and a.get("value") == "Apply Now")
        if tag not in _VOID:
            self.stack.append((tag, field))

    def handle_data(self, data):
        field = self.stack[-1][1] if self.stack else ""
        if field == "title":
            self.title.append(data)
        elif field == "cell" and self.row:
            self.row["cells"][-1].append(data)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1][0] != tag:
            return
        _, field = self.stack.pop()
        if tag != "tr" or field != "row" or not self.row:
            return
        row, self.row = self.row, None
        key = row["key"]
        fields = tuple(_text(parts) for parts in row["cells"])
        href = row["links"][0] if len(row["links"]) == 1 else ""
        pattern = (r"/recruit/PortalDetail\.na\?iframe=true&digest=[A-Za-z0-9.@_-]{20,150}"
                   rf"&jobid={key}&widgetid={self._widget}&embedsource=CareerSite")
        if (not re.fullmatch(pattern, href) or not row["apply"]
                or len(fields) != 5 or not 3 <= len(fields[0]) <= 200
                or fields[1] != "Full time" or fields[2] != "Noida" or not fields[3]
                or _CLOSED.search(" ".join(fields)) or key in self.rejected
                or self.rows.get(key, (href, fields)) != (href, fields)):
            self.rows.pop(key, None)
            self.rejected.add(key)
            return
        self.rows[key] = href, fields


def _inshorts(html, url, company, slug):
    if (url, slug) != ("https://inshorts.zohorecruit.com/careers", "inshorts"):
        return []
    page = _Inshorts()
    page.feed(html)
    page.close()
    if _text(page.title) != "Inshorts - Careers" or len(page.rows) > 150:
        return []
    return [JobPosting(
        source="static:inshorts", company=company, board_posting_id=key,
        title=title, employment_type=kind, location=city, description=summary[:3000],
        description_is_summary=True, url="https://inshorts.zohorecruit.com" + href,
    ) for key, (href, (title, kind, city, summary, _)) in page.rows.items()]


class _TestMuPage(HTMLParser):
    """Only the server-rendered job page has both a schema and a live apply button."""

    def __init__(self):
        super().__init__()
        self.stack = []
        self.scripts = []
        self.title, self.heading, self.text = [], [], []
        self.buttons = []
        self.canonical = []

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        parent = self.stack[-1][1] if self.stack else ""
        if parent == "skip" or _inactive(tag, a, allow_schema=True):
            field = "skip"
        elif tag == "script":
            field = "skip"
            if a.get("type") == "application/ld+json" and "src" not in a:
                self.scripts.append([])
                field = "schema"
        elif tag == "button":
            self.buttons.append((a.get("data-nova-apply"), a.get("data-nova-title"), []))
            field = "button"
        else:
            if tag == "link" and a.get("rel") == "canonical":
                self.canonical.append(a.get("href"))
            field = tag if tag in ("title", "h1") else parent
        if tag not in _VOID:
            self.stack.append((tag, field))

    def handle_endtag(self, tag):
        if self.stack and self.stack[-1][0] == tag:
            self.stack.pop()

    def handle_data(self, data):
        field = self.stack[-1][1] if self.stack else ""
        if field == "schema":
            self.scripts[-1].append(data)
        elif field != "skip":
            self.text.append(data)
            if field == "button":
                self.buttons[-1][2].append(data)
            elif field == "title":
                self.title.append(data)
            elif field == "h1":
                self.heading.append(data)


def _testmu(html, url, company, slug):
    match = re.fullmatch(r"https://www\.testmuai\.com/career/jobdetails/(LT-\d{4})/", url)
    if not match or slug != "testmuai-" + match[1].lower():
        return []
    code = match[1]
    page = _TestMuPage()
    page.feed(html)
    page.close()
    brand = "TestMu AI (Formerly LambdaTest)"
    title = _text(page.heading)
    status = " ".join(" ".join(page.text).split())
    if (not 3 <= len(title) <= 200 or _CLOSED.search(title)
            or _text(page.title) != f"{title} | Careers at {brand}"
            or page.canonical not in ([url], [f"https://www.testmuai.com/career/jobdetails/?id={code}"])
            or not any(token == code and name == title and _text(label) == "Apply for this role"
                       for token, name, label in page.buttons)
            or re.search(r"\b(?:applications?|job|role|position|opening) (?:is |has been |are )?"
                         r"(?:closed|expired|filled|unavailable|removed)|no longer (?:available|open|accepting)"
                         r"|not accepting applications|openings 0\b", status, re.I)):
        return []
    try:
        items = [json.loads("".join(script)) for script in page.scripts]
        job, = [j for j in items if isinstance(j, dict) and j.get("@type") == "JobPosting"]
        org, ident = job["hiringOrganization"], job["identifier"]
        if (org["name"] != brand or org["sameAs"] != "https://www.testmuai.com"
                or ident["name"] != brand or ident["value"] != code or job["title"] != title
                or job.get("validThrough") or not isinstance(job["description"], str)):
            return []
        posted = datetime.fromisoformat(job["datePosted"].replace("Z", "+00:00"))
        if not posted.tzinfo or posted > datetime.now(timezone.utc):
            return []
        cities = [loc["address"]["addressLocality"] for loc in job["jobLocation"]]
        if not cities or any(not isinstance(c, str) or not c.strip() or len(c) > 120 for c in cities):
            return []
        description = html_to_text(job["description"], limit=12001)
        if len(description) < 60:
            return []
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return []
    return [JobPosting(
        source="static:" + slug, company=company, title=title, location="; ".join(dict.fromkeys(cities)),
        url=url, board_posting_id=code, req_id=code, requisition_id=code, posted_at=posted.date().isoformat(),
        description=description[:12000], description_is_summary=len(description) > 12000,
        employment_type=job.get("employmentType") if isinstance(job.get("employmentType"), str) else "",
    )]


class _HomeLane(HTMLParser):
    """Only an individual, visible HomeLane role with a location marker qualifies."""

    def __init__(self):
        super().__init__()
        self.head = []
        self.stack = []
        self.card = None
        self.rows = {}
        self.rejected = set()

    def handle_starttag(self, tag, attrs):
        if tag in _VOID:
            return
        a = dict(attrs)
        field = self.stack[-1][1] if self.stack else ""
        classes = (a.get("class") or "").split()
        # The icon itself is decorative (aria-hidden), but identifies the location span.
        if (tag == "svg" and "lucide-map-pin" in classes and field == "span"
                and self.card and self.stack[-1][0] == "span"):
            self.stack[-1] = ("span", "place")
        if field == "skip" or _inactive(tag, a) or tag == "svg":
            field = "skip"
        elif tag == "title":
            field = "head"
        elif tag == "a":
            match = re.fullmatch(r"/jobs/(HL_[1-9][0-9]{0,7})", a.get("href") or "")
            if self.card:
                self.card["bad"] = True
            elif match and len(a) == len(attrs):
                self.card = dict(code=match[1], depth=len(self.stack), body=[], place=[])
        elif self.card:
            if tag == "article":
                self.card["article"] = True
            elif tag == "h3" and self.card.get("article"):
                if "title" in self.card:
                    self.card["bad"] = True
                field = "title"
                self.card["title"] = []
            elif tag == "span" and field not in ("title", "place"):
                field = "span"
        if self.card and {"closed", "expired", "job-closed", "job-expired"}.intersection(classes):
            self.card["bad"] = True
        self.stack.append((tag, field))

    def handle_data(self, data):
        field = self.stack[-1][1] if self.stack else ""
        if field == "head":
            self.head.append(data)
        if self.card and field != "skip":
            self.card["body"].append(data)
            if field in ("title", "place"):
                self.card[field].append(data)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1][0] != tag:
            return
        self.stack.pop()
        if tag != "a" or not self.card or self.card["depth"] != len(self.stack):
            return
        c, self.card = self.card, None
        code, title, place = c["code"], _text(c.get("title", [])), _text(c["place"])
        if (c.get("bad") or _CLOSED.search(_text(c["body"])) or _CLOSED.search(title)
                or not 3 <= len(title) <= 220 or not 2 <= len(place) <= 180
                or title.lower() in {"apply now", "apply", "view job", "view role", "see details"}
                or self.rows.setdefault(code, (title, place)) != (title, place)):
            self.rejected.add(code)


def _homelane(html, url, company, slug):
    if (url, slug) != ("https://sentinel.homelane.com/jobs", "homelane"):
        return []
    parser = _HomeLane()
    parser.feed(html)
    parser.close()
    if not _text(parser.head).startswith("Open Positions at HomeLane | ") or len(parser.rows) > 500:
        return []
    return [JobPosting(source="static:" + slug, company=company, title=title, location=place,
                       url=url + "/" + code, board_posting_id=code, description_is_summary=True)
            for code, (title, place) in parser.rows.items() if code not in parser.rejected]


def extract(html: str, url: str, company: str, slug: str) -> list[JobPosting]:
    host = urlsplit(url).hostname
    tenant, heading = _JOBVITE.get((url, company, slug), ("", ""))
    if not tenant and (not company or EMPLOYERS.get(host) != company):
        return []
    if host == "www.fibe.in":
        return _fibe(html, url, company, slug)
    if host == "www.testmuai.com":
        return _testmu(html, url, company, slug)
    if host == "inshorts.zohorecruit.com":
        return _inshorts(html, url, company, slug)
    if host == "indusnet.freshteam.com":
        return _indusnet(html, url, company, slug)
    if host == "www.crestdata.ai":
        return _crest(html, url, company, slug)
    if host == "sentinel.homelane.com":
        return _homelane(html, url, company, slug)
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
