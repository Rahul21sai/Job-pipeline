"""Wayfair's careers sitemap and Traveloka's public, linked application cards."""
from __future__ import annotations

from datetime import datetime, timezone
from html.parser import HTMLParser
import json
import re
from urllib.parse import unquote

from .base import JobPosting, html_to_text


INDEX = "https://www.wayfair.com/careers/sitemapfile1.xml"
# Prefer the reviewed Bangalore posting for the single recurring check only
# while Wayfair still includes its exact URL in the live sitemap.
_BANGALORE = "https://www.wayfair.com/careers/job/software-engineer-iii---global-supplier-tech/2-20740"
_LINK = re.compile(r"https://www\.wayfair\.com/careers/job/([A-Za-z0-9%-]{2,220})/2-([1-9][0-9]{3,8})")
_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_CLOSED = re.compile(r"\b(?:(?:position|job|role|posting) (?:is |has been )?(?:closed|filled|expired)|"
                     r"no longer (?:available|accepting)|not accepting applications|talent pool)\b", re.I)
TRAVEL = "https://careers.traveloka.com/jobs"
_TRAVEL_ROLE = re.compile(r"/jobs/(mj[0-9]{6})-[a-z0-9-]{2,160}")
_APPLY = re.compile(r"https://hire-r1\.mokahr\.com/social-recruitment/traveloka/100008526#/job/"
                    r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}/apply")
# The index is client-rendered. These reviewed search results are starting points,
# never a source of listing data. Related roles come from the live pages.
_STARTS = (
    "mj000424-software-engineer-customer-care", "mj000425-software-engineer-flight-tdm",
    "mj000423-software-reverse-engineer", "mj000346-software-backend-engineer-central",
    "mj000477-senior-backend-engineer-ai", "mj000395-corporate-it-engineer",
    "mj000418-devsecops-engineer", "mj000330-senior-developer-platform-engineer",
    "mj000472-machine-learning-engineer",
    "mj000453-software-development-engineer-in", "mj000132-backend-software-engineer-flight",
    "mj000063-flight-software-engineer", "mj000229-senior-machine-learning-engineer",
    "mj000335-senior-backend-engineer", "mj000298-product-manager",
)


def links(root):
    if root.tag != _NS + "urlset" or len(root) > 10000:
        return []
    result = {}
    for item in root.findall(_NS + "url"):
        url = item.findtext(_NS + "loc", "")
        route = _LINK.fullmatch(url)
        if not route or not re.fullmatch(r"[\w ,&'()+-]+", unquote(route[1])):
            continue
        if result.setdefault(route[2], url) != url:
            return []
    return sorted(result.values(), key=lambda u: (
        u != _BANGALORE,
        not re.search(r"software|machine-learning|data-engineer|applied-scientist", u),
        -int(u.rsplit("-", 1)[1])))


class _Card(HTMLParser):
    def __init__(self, ident):
        super().__init__()
        self.ident = ident
        self.stack = []
        self.canonicals = []
        self.visible = []
        self.apply = []
        self.related = []
        self.fields = {k: [] for k in ("title", "h1", "dl", "button", "ld")}

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        field = self.stack[-1][1] if self.stack else ""
        if (field == "skip" or len(a) != len(attrs) or tag in {"template", "svg", "style", "noscript"}
                or any(k in a for k in ("hidden", "disabled"))
                or any(a.get(k, "").lower() == "true" for k in ("aria-hidden", "aria-disabled"))
                or re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", a.get("style", ""), re.I)
                or set(a.get("class", "").split()) & {"hidden", "disabled", "d-none"}):
            field = "skip"
        elif tag == "link" and a.get("rel") == "canonical":
            self.canonicals.append(a.get("href"))
        elif tag == "a" and self.ident.startswith("mj"):
            href = a.get("href", "")
            if _APPLY.fullmatch(href):
                self.apply.append([])
                field = "apply"
            elif _TRAVEL_ROLE.fullmatch(href):
                self.related.append("https://careers.traveloka.com" + href)
        elif tag in {"title", "h1", "dl", "script", "button"}:
            field = tag
            if tag == "script":
                field = "ld" if a.get("type") == "application/ld+json" and "src" not in a else "skip"
            if tag == "button" and (a.get("name") != self.ident or a.get("type") != "button"):
                field = "skip"
            if field != "skip":
                self.fields[field].append([])
        if tag not in _VOID:
            if len(self.stack) > 180:
                raise ValueError("Excessive page nesting")
            self.stack.append((tag, field))

    def handle_data(self, data):
        if not self.stack:
            return
        field = self.stack[-1][1]
        if self.ident.startswith("mj") and field not in {"ld", "skip", "title"} and data.strip():
            self.visible.append(" ".join(data.split()))
        if field == "apply" and data.strip():
            self.apply[-1].append(data.strip())
        if field in self.fields:
            self.fields[field][-1].append(data)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def text(self, key):
        return [" ".join(" ".join(parts).split()) for parts in self.fields[key]]


def travel_starts(hour):
    others = _STARTS[1:]
    offset = (hour * 3) % len(others)
    starts = (_STARTS[0],) + (others[offset:] + others[:offset])[:3]
    return [TRAVEL + "/" + s for s in starts]


def travel_detail(html, url):
    if not url.startswith(TRAVEL + "/") or not isinstance(html, str) or len(html) > 4_000_000:
        return None, []
    match = _TRAVEL_ROLE.fullmatch(url.removeprefix("https://careers.traveloka.com"))
    if not match:
        return None, []
    ident = match[1]
    card = _Card(ident)
    try:
        card.feed(html)
        card.close()
        title, = card.text("title")
        fields = card.visible
        if (not 3 <= len(title) <= 240 or title not in card.text("h1")
                or card.apply != [["Apply Now"]] or fields.count("Job Posting Date") != 1):
            return None, []
        start = fields.index("Job Posting Date")
        # Require the exact visible label order. Do not derive metadata from page slugs.
        if (start == 0 or fields[start - 1] != title
                or fields[start:start + 8:2] != ["Job Posting Date", "Job Type", "Team", "Location"]
                or fields[start + 8] != "Apply Now" or "Job Description" not in card.text("h1")):
            return None, []
        posted = datetime.strptime(fields[start + 1], "%Y.%m.%d").date()
        place, kind = fields[start + 7], fields[start + 3]
        content = fields.index("Job Description", start + 9) + 1
        end = fields.index("Similar Jobs", content) if "Similar Jobs" in fields[content:] else len(fields)
        desc = " ".join(fields[content:end])
        if (posted > datetime.now(timezone.utc).date() or len(desc) < 100
                or not 2 <= len(place) <= 250 or not 2 <= len(kind) <= 70
                or re.findall(r"Job ID:\s*(MJ[0-9]{6})\b", desc) != [ident.upper()]
                or "Traveloka" not in desc or _CLOSED.search(title + " " + desc)):
            return None, []
        job = JobPosting(source="static:traveloka", company="Traveloka", title=title, location=place,
                         posted_at=posted.isoformat(), employment_type=kind, url=url,
                         board_posting_id=ident, requisition_id=ident.upper(), description=desc[:12000],
                         description_is_summary=len(desc) > 12000)
        return job, card.related[:4]
    except (IndexError, TypeError, ValueError, RecursionError):
        return None, []


def detail(html, url):
    route = _LINK.fullmatch(url)
    if not route or not isinstance(html, str) or len(html) > 4_000_000:
        return None
    ident = route[2]
    card = _Card(ident)
    try:
        card.feed(html)
        card.close()
        jobs = [obj for parts in card.fields["ld"] if isinstance(obj := json.loads("".join(parts)), dict)
                and obj.get("@type") == "JobPosting"]
        if len(jobs) != 1:
            return None
        job = jobs[0]
        title = " ".join(job["title"].split())
        description = html_to_text(job["description"])
        org = job["hiringOrganization"]
        if (card.canonicals != [url] or card.text("button") != ["Apply"]
                or card.text("h1") != [title] or card.text("title") != [title + " | Wayfair"]
                or not re.search(r"\bRequisition ID:\s*" + ident + r"\b", " ".join(card.text("dl")))
                or job["url"] != f"https://wayfair.avature.net/en_US/careers?folderId={ident}"
                or org.get("name") != "Wayfair" or org.get("sameAs") != "https://www.wayfair.com/careers"
                or not 3 <= len(title) <= 240 or len(description) < 100
                or _CLOSED.search(title + " " + description)):
            return None
        address = job["jobLocation"]["address"]
        city, country = address["addressLocality"].strip(), address["addressCountry"].strip()
        region = address.get("addressRegion", "").strip()
        location = ", ".join(filter(None, (city, region, country)))
        now = datetime.now(timezone.utc)
        posted = datetime.fromisoformat(job["datePosted"])
        if not city or not country or len(location) > 240 or posted.date() > now.date():
            return None
        expires = None
        if job.get("validThrough"):
            until = datetime.fromisoformat(job["validThrough"])
            expires = int((until if until.tzinfo else until.replace(tzinfo=timezone.utc)).timestamp())
            if expires <= now.timestamp():
                return None
        return JobPosting(source="static:wayfair", company="Wayfair", title=title, url=url,
                          board_posting_id=ident, requisition_id=ident, location=location,
                          description=description[:12000], description_is_summary=len(description) > 12000,
                          posted_at=posted.date().isoformat(), source_expires_at=expires)
    except (ValueError, TypeError, AttributeError, KeyError, OverflowError, RecursionError):
        return None
