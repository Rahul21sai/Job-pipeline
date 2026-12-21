"""Recheck public job details from approved JavaScript career portals.

The employer indexes currently need JavaScript. Retain reviewed IDs as seeds,
also picking up new direct links if the public indexes begin exposing them.
Each ID needs independent, current employer evidence on every collection.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
import re
import time
from urllib.parse import urljoin

import httpx

from .. import config, watch
from . import enterprise_cards, extra_boards
from .base import JobPosting, html_to_text
from .page_feed import deadline

# These specific employer details publish active job IDs even when the
# generic search UI has no results. Never infer a division from boilerplate.
_FIXED = {
    "indiamart": ("https://careers.indiamart.com/tele-sales-and-servicing.html",
                  "https://careers.indiamart.com/field-sales-and-servicing.html"),
    "mckinsey-tech": (
        "https://www.mckinsey.com/careers/search-jobs/jobs/dataengineerii-quantumblackaibymckinsey-114115",
        "https://www.mckinsey.com/careers/search-jobs/jobs/dataengineer-quantumblackaibymckinsey-115286",
    ),
    "intuit-mailchimp": ("https://jobs.intuit.com/job/new-york/staff-software-engineer-fe/27595/101619853136",),
}
TARGETS = {
    "indiamart": ("Indiamart", _FIXED["indiamart"][0]),
    "mckinsey-tech": ("McKinsey & Company (Technology Services)", _FIXED["mckinsey-tech"][0]),
    "intuit-mailchimp": ("Mailchimp", _FIXED["intuit-mailchimp"][0]),
    "gnani-ai": ("Gnani.ai", "https://careers.gnani.ai/"),
    "bytedance": ("ByteDance", "https://joinbytedance.com/search"),
    "coinswitch": ("CoinSwitch", "https://recruiterflow.com/CoinSwitch/jobs"),
}
_SEEDS = {
    "gnani-ai": ("L2-Del-Ben-2026-11-20-165", "Sen-Ben-2026-11-16-161",
                 "Sol-Ben-2026-11-18-164", "Sol-Mum-2026-11-16-162",
                 "Sup--2026-11-12-160", "AI--2026-11-17-163", "Gov-Ben-2026-10-12-152"),
    "bytedance": ("7668799020705679669", "7671148355447343365", "7667852388070377733",
                  "7699086930365729029", "7698417877964130613", "7696554354963581189"),
}
_PREFIX = {"gnani-ai": TARGETS["gnani-ai"][1] + "apply/",
           "coinswitch": TARGETS["coinswitch"][1] + "/",
           "bytedance": TARGETS["bytedance"][1] + "/"}
_CODE = {"gnani-ai": re.compile(r"[\w-]{1,45}-20\d\d-\d\d-\d\d-\d{1,9}", re.ASCII),
         "coinswitch": re.compile(r"[1-9][0-9]{1,8}"),
         "bytedance": re.compile(r"[1-9][0-9]{18}")}
_INACTIVE = re.compile(r"\b(?:expired|cancelled|no longer (?:accepting|available|open)|"
                       r"not accepting|(?:role|job|position|applications?|posting|opening) "
                       r"(?:(?:is|are|has been|have been) )?(?:now )?(?:closed|filled|unavailable)|"
                       r"talent pool|open application|job not found)\b", re.I)
_BATCH = 7


def _code(slug, url):
    if slug in _FIXED:
        if url not in _FIXED[slug]:
            return ""
        if slug == "indiamart":
            return "MjIy" if url == _FIXED[slug][0] else "MjIx"
        return url.rsplit("/", 1)[1].rsplit("-", 1)[-1]
    if url.startswith(_PREFIX[slug]):
        code = url[len(_PREFIX[slug]):]
        if _CODE[slug].fullmatch(code):
            return code
    return ""


class _Page(HTMLParser):
    """Use visible text and active controls. No JavaScript is evaluated."""

    def __init__(self, page, slug):
        super().__init__()
        self.slug = slug
        self.stack = []
        self.text = []
        self.links = []
        self.intuit_apply = []
        self.titles = []
        self.scripts = []
        self.schema = []
        self.buttons = []
        self.file = False
        # ByteDance sometimes streams the job under a React Suspense boundary.
        # Recognize only that exact fragment with its two explicit mount calls.
        fragment = '<div hidden id="S:1">'
        if (slug == "bytedance" and page.count(fragment) == 1
                and '<template id="B:0"></template>' in page
                and '<template id="P:1"></template>' in page
                and '$RS("S:1","P:1")</script>' in page
                and '$RC("B:0","S:0")</script>' in page):
            page = page.replace(fragment, '<div id="S:1">')
        self.feed(page)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        _, field, href, form = self.stack[-1] if self.stack else ("", "", "", False)
        if len(self.stack) > 180:
            raise ValueError("Ambiguous or oversized employer detail.")
        # Intuit emits data-job-id twice on both apply links. Accept only
        # that identical repetition, never conflicting IDs or duplicate hrefs.
        if (self.slug == "intuit-mailchimp" and tag == "a" and len(attrs) == len(a) + 1
                and attrs.count(("data-job-id", a.get("data-job-id"))) == 2):
            attrs = list(a.items())
        if len(a) != len(attrs) and tag in ("a", "button", "input"):
            field = "skip"
        # Gnani's branded resume picker hides the native file input.
        if form and field != "skip" and tag == "input" and a.get("type") == "file" and "disabled" not in a:
            self.file = True
        if (field == "skip" or tag in ("template", "noscript", "style", "svg")
                or "hidden" in a or "disabled" in a or a.get("type") == "hidden"
                or any(a.get(k, "").lower() == "true" for k in ("aria-hidden", "aria-disabled"))
                or {"hidden", "d-none", "disabled"}.intersection(a.get("class", "").split())
                or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", a.get("style", ""), re.I)):
            field = "skip"
        elif tag == "script":
            field = "skip" if "src" in a else "script"
            if field == "script" and a.get("type") == "application/ld+json":
                field = "schema"
        elif tag == "title":
            field = "title"
        elif tag == "form":
            form = True
        elif tag == "a":
            href = a.get("href", "")
            self.links.append(href)
            if (self.slug == "intuit-mailchimp" and a.get("data-selector-name") == "job-apply-link"
                    and a.get("data-apply-url") == href and a.get("data-job-organization-id") == "27595"):
                self.intuit_apply.append((a.get("data-job-id"), a.get("data-job-title"), href))
        elif tag == "button":
            if a.get("data-tracking") == "job-apply-button":
                self.buttons.append((href, a.get("tracking-value"), []))
                field = "button"
            elif form and a.get("type") == "submit":
                self.buttons.append(("", "", []))
                field = "button"
        if tag not in enterprise_cards._VOID:
            self.stack.append((tag, field, href, form))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return

    def handle_data(self, raw):
        field = self.stack[-1][1] if self.stack else ""
        if field == "skip" or not raw.strip():
            return
        if field == "script":
            self.scripts.append(raw)
        elif field == "schema":
            self.schema.append(raw)
        elif field == "title":
            self.titles.append(enterprise_cards._clean(raw))
        else:
            text = enterprise_cards._clean(raw)
            self.text.append(text)
            if field == "button":
                self.buttons[-1][2].append(text)


def _gnani(page, row, text):
    jobs = []
    for raw in page.scripts:
        if not raw.startswith("self.__next_f.push(") or not raw.endswith(")"):
            continue
        chunk = json.loads(raw[len("self.__next_f.push("):-1])
        if not isinstance(chunk, list) or len(chunk) != 2 or chunk[0] != 1 or not isinstance(chunk[1], str):
            continue
        for m in re.finditer(r'"job":(?=\{)', chunk[1]):
            jobs.append(json.JSONDecoder().raw_decode(chunk[1], m.end())[0])
    if len(jobs) != 1 or not page.file or page.buttons != [("", "", ["Submit Application"])]:
        return
    job = jobs[0]
    title, code, locations = job.get("title"), job.get("code"), job.get("location")
    if (code != row.board_posting_id or not isinstance(title, str) or not 3 <= len(title) <= 180
            or page.titles != [f"Apply for {title} | Careers at Gnani.ai"]
            or f"Job Description {title} " not in text or f"Applying For {title} " not in text
            or not isinstance(locations, list) or len(locations) > 10
            or not all(isinstance(x, str) and 1 <= len(x) <= 100 for x in locations)
            or type(job.get("vacancies")) is not int or job["vacancies"] < 1
            or job.get("closed") or job.get("isActive") is False or job.get("validThrough")):
        return
    posted = job.get("websitePublishDate")
    if not isinstance(posted, str) or datetime.strptime(posted, "%Y-%m-%d").date() > datetime.now(timezone.utc).date():
        return
    header, marker, detail = text.partition(" Responsibilities ")
    if not marker or (" / ".join(locations) if locations else "Remote") not in header:
        return
    row.title, row.posted_at = title, posted
    row.location = "; ".join(locations) or "Remote"
    row.description = detail.partition(" Submit your application ")[0][:12000]
    return row


def _bytedance(page, row, text):
    code = row.board_posting_id
    apply = f"https://jobs.bytedance.com/en/resume/{code}/apply"
    if (not page.buttons or any(b != (apply, code, ["Apply to this job"]) for b in page.buttons)
            or len(page.titles) != 1 or not 3 <= len(page.titles[0]) <= 180):
        return
    title = page.titles[0]
    match = re.search(re.escape(title) + r" Location\s*: (.{1,100}?) Team\s*: (.{1,100}?) "
                      r"Employment Type\s*: (.{1,60}?) Job Code\s*: ([A-Z0-9]{3,20}) Apply to this job ", text)
    if not match or " Qualifications " not in text or "ByteDance" not in text:
        return
    row.title = title
    row.location, row.department, row.employment_type, row.requisition_id = match.groups()
    row.description = text[match.end():].partition(" Responsibilities ")[2].partition(" Apply to this job")[0][:12000]
    return row


def _assignment(page, prefix):
    matches = [s.strip()[len(prefix):] for s in page.scripts if s.strip().startswith(prefix)]
    if len(matches) != 1:
        raise ValueError("Ambiguous employer job data.")
    result, at = json.JSONDecoder().raw_decode(matches[0])
    if not isinstance(result, dict) or not matches[0][at:].lstrip().startswith(";"):
        raise ValueError("Unexpected employer job data.")
    return result


def _coin_index(page):
    # Recruiterflow repeats the same roles grouped by location and department.
    jobs = {}
    if page.titles != ["Careers at CoinSwitch"]:
        return jobs
    try:
        for department, group in _assignment(page, "window.jobsList = ")["department"]:
            for item in group:
                code = str(item["job_id"])
                title = item["job_name"]
                if (not _CODE["coinswitch"].fullmatch(code) or item["apply_link"] != "CoinSwitch/jobs/" + code
                        or not isinstance(title, str) or not 3 <= len(title) <= 180 or _INACTIVE.search(title)
                        or not isinstance(department, str) or "lemonn" in department.lower()):
                    continue
                info = (title, department)
                if jobs.setdefault(code, info) != info:
                    return {}
    except (ValueError, KeyError, TypeError, RecursionError):
        return {}
    return jobs


def _coin(page, row, text):
    if len(page.schema) != 1:
        return
    data = _assignment(page, "var convertedToJSON = ")
    job = json.loads(page.schema[0])
    ident = row.board_posting_id
    title = job["title"]
    if (not isinstance(title, str) or not 3 <= len(title) <= 180 or _INACTIVE.search(title)
            or page.titles != [f"Apply to {title} at CoinSwitch"]
            or data["company_name"] != "CoinSwitch" or data["company_path"] != "CoinSwitch"
            or str(data["job_id"]) != ident or data["job_name"] != title
            or data["job_visibility_id"] != 1 or 1 not in data["ACTIVE_JOB_VISIBILITY"]
            or data["JOB_VISIBILITY_CLOSED"] == 1 or job["@type"] != "JobPosting" or job["directApply"] is not True
            or job["hiringOrganization"]["name"] != "CoinSwitch" or job["identifier"]["name"] != "CoinSwitch"
            or job["identifier"]["value"] != "db_414f3ee558b6db0cf7f63784ecc6e01d__" + ident
            or job.get("url", row.url) != row.url or not isinstance(job["description"], str)):
        return
    # This tenant also recruits for Lemonn and PeepalCo. Don't relabel their openings.
    body = html_to_text(job["description"]).strip()
    loc = job["jobLocation"]["address"]
    if (not re.match(r"About\s+CoinSwitch\b", body, re.I) or loc["addressCountry"] != "India"
            or not isinstance(loc["addressLocality"], str) or not loc["addressLocality"].strip()):
        return
    row.location = loc["addressLocality"].strip() + ", India"
    row.title, row.description = title, body
    row.posted_at = job["datePosted"]
    now = datetime.now(timezone.utc)
    if datetime.strptime(row.posted_at, "%Y-%m-%d").date() > now.date():
        return
    if "validThrough" in job:
        cutoff = deadline(job["validThrough"])
        if cutoff <= now:
            return
        row.source_expires_at = int(cutoff.timestamp())
    return row


def _indiamart(page, row, text):
    ident = row.board_posting_id
    title = ("Tele" if ident == "MjIy" else "Field") + " Sales and Servicing | B2B Sales"
    apply = "https://imerp.intermesh.net/im-job-application/auth/jobid/"
    if (len(page.titles) != 1 or not page.titles[0].startswith(title + " | IndiaMART InterMESH Ltd")
            or f"{title} Apply Now Job Description :" not in text or "Key Responsibilities" not in text
            or "IndiaMART InterMESH Ltd." not in text or page.text.count("Apply Now") != 2
            or [v for v in page.links if v.startswith(apply)] != [apply + ident] * 2):
        return
    row.title, row.requisition_id = title, ident
    # Neither detail supplies a job location. The company address is not a work site.
    row.description = text.partition("Job Description :")[2].partition("Apply Now")[0].strip()[:12000]
    return row


def _mckinsey(page, row, text):
    if page.titles != ["Jobs | Careers | McKinsey & Company"]:
        return
    details = []
    for raw in page.scripts:
        if '"jobDetails"' not in raw or not raw.lstrip().startswith("{"):
            continue
        parts = json.loads(raw)["props"]["pageProps"]["componentProps"]
        for component in parts.values():
            data = component.get("props", {}) if isinstance(component, dict) else {}
            if isinstance(data, dict) and isinstance(data.get("jobDetails"), dict):
                details.append(data["jobDetails"])
    if len(details) != 1:
        return
    job = details[0]
    code, title, locations = row.board_posting_id, job["title"], job["hiringLocations"]
    if (job["jobID"] != code or job["status"] != "Active" or job["recordTypeName"] != ["Job"]
            or job["interest"] != "Tech & AI" or job["friendlyURL"] != row.url.rsplit("/", 1)[1]
            or job["jobApplyURL"] != "https://mckinsey.avature.net/en_US/careers/ApplicationMethods?folderId=" + code
            or not isinstance(title, str) or not 3 <= len(title) <= 180 or f"{title} {code} " not in text
            or not isinstance(locations, list) or not 1 <= len(locations) <= 10
            or not all(isinstance(x, str) and 1 <= len(x) <= 100 for x in locations)
            or not isinstance(job["whatYouWillDo"], str) or not isinstance(job["yourBackground"], str)):
        return
    row.title, row.requisition_id, row.location = title, code, "; ".join(locations)
    # Job order creation and LinkedIn syndication dates are not posting dates.
    row.description = html_to_text(job["whatYouWillDo"] + "\n" + job["yourBackground"])[:12000]
    return row


def _mailchimp(page, row, text):
    if len(page.schema) != 1:
        return
    job = json.loads(page.schema[0])
    if not isinstance(job, dict) or job.get("@type") != "JobPosting":
        return
    code, title = job["identifier"]["value"], job["title"]
    address = job["jobLocation"][0]["address"]
    location = ", ".join([address["addressLocality"], address["addressRegion"]])
    apply = "https://intuit.avature.net/externalCareers/JobApplication?pipelineId="
    if (job["url"] != row.url or job["hiringOrganization"]["name"] != "Intuit"
            or not isinstance(code, str) or not re.fullmatch(r"[0-9]{4,10}", code)
            or not isinstance(title, str) or not 3 <= len(title) <= 180
            or page.titles != [title + " at Intuit"] or title not in text
            or f"Location {location} Job ID {code} " not in text
            or set(page.intuit_apply) != {(row.board_posting_id, title, apply + code)}
            or "Apply Now" not in text or not isinstance(job["description"], str)):
        return
    body = html_to_text(job["description"])
    if not body.startswith("Intuit Mailchimp ") or "Job Overview Intuit Mailchimp " not in text:
        return
    now = datetime.now(timezone.utc)
    if datetime.strptime(job["datePosted"], "%Y-%m-%d").date() > now.date():
        return
    if "validThrough" in job:
        cutoff = deadline(job["validThrough"])
        if cutoff <= now:
            return
        row.source_expires_at = int(cutoff.timestamp())
    row.title, row.requisition_id, row.location = title, code, location + ", " + address["addressCountry"]
    row.posted_at, row.description = job["datePosted"], body[:12000]
    return row


def extract(html, url, company, slug):
    if slug not in TARGETS or TARGETS[slug][0] != company or not (code := _code(slug, url)):
        return []
    try:
        page = _Page(html, slug)
        text = " ".join(page.text)
        if (_INACTIVE.search(text) or any(re.fullmatch("closed", s, re.I) for s in page.text)
                or any(re.search(r"\bclosed\b", title, re.I) for title in page.titles)):
            return []
        parser = {"gnani-ai": _gnani, "bytedance": _bytedance, "coinswitch": _coin,
                  "mckinsey-tech": _mckinsey, "intuit-mailchimp": _mailchimp, "indiamart": _indiamart}[slug]
        row = parser(page, JobPosting(source="static:" + slug, company=company, url=url,
                                     board_posting_id=code, title="", description_is_summary=True), text)
        return [row] if row and len(row.description) >= 100 else []
    except (ValueError, RecursionError, OverflowError, KeyError, TypeError, IndexError, AttributeError):
        return []


async def _check(url, company, slug, rows):
    read = await enterprise_cards._reader(url)
    if slug in _FIXED:
        links = _FIXED[slug]
        total = len(links)
        index = {}
    else:
        page = _Page(await read(url), slug)
        codes = []
        for href in page.links:
            try:
                code = _code(slug, urljoin(url, href))
            except ValueError:
                continue
            if code:
                codes.append(code)
        index = _coin_index(page) if slug == "coinswitch" else {}
        codes = list(index) if slug == "coinswitch" else list(dict.fromkeys([*codes, *_SEEDS[slug]]))
        if not codes:
            raise watch.WatchError("No reviewed job IDs on employer index.")
        start = int(time.time() // 3600) * _BATCH % len(codes)
        total = len(codes)
        links = [_PREFIX[slug] + code for code in (codes[start:] + codes[:start])[:_BATCH]]
    for link in links:
        try:
            found = extract(await read(link), link, company, slug)
            if index and found:
                code = _code(slug, link)
                if index[code][0] != found[0].title:
                    continue
                found[0].department = index[code][1]
            rows.extend(found)
        except watch.Limited:
            raise
        except watch.WatchError as exc:
            if str(exc) not in {"Unexpected HTTP status 404.", "Unexpected HTTP status 410."}:
                raise
    if not rows:
        raise watch.WatchError("No current employer details verified in this batch.")
    if total > _BATCH or (not index and len(rows) < total):
        raise extra_boards.DetailLimit("Only a subset of public job details was verified.", rows)
    return rows


def jobs(url, company, slug):
    if config.hosted() or TARGETS.get(slug) != (company, url):
        raise watch.WatchError("Unapproved employer job index.")
    rows = []
    try:
        return asyncio.run(asyncio.wait_for(_check(url, company, slug, rows), timeout=130))
    except (watch.WatchError, TimeoutError, httpx.HTTPError) as exc:
        if not rows:
            raise
        reason = ("Employer detail rate limited (HTTP 429)." if isinstance(exc, watch.Limited)
                  else "Employer detail check interrupted.")
        raise extra_boards.DetailLimit(reason, rows) from exc
