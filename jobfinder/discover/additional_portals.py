"""Public ClanX role links and EarlyApply's published static feed. No detail requests."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
import re
import time
from urllib.parse import parse_qsl, urlsplit

from .. import config, market
from . import crawl_pages
from .ats_boards import BoardError
from .base import JobPosting, canonical_job_url, employer_identity, employer_url_id
from .extra_boards import SearchError, _read, _text

_CLANX = "https://jobs.clanx.ai/"
_EARLY = "https://earlyapply.site/"
_ASSET = "https://jobradar83082780.blob.core.windows.net/$web/jobs.json"
_DAY = 86_400_000
_WORLDWIDE_EMPLOYERS = {
    "Microsoft": "apply.careers.microsoft.com",
    "Meta": "www.metacareers.com",
}


def feeds(due_only=False):
    if config.hosted():
        return []
    return [("clanx", "ClanX · Public openings", clanx),
            ("earlyapply", "EarlyApply · India and global Microsoft and Meta openings", earlyapply)]


def _page(url):
    if config.hosted():
        raise BoardError("Local public-page checks only")
    page = crawl_pages.Page("public", "", url, "", "", "")
    address = crawl_pages._resolve(crawl_pages._host(url))
    return asyncio.run(crawl_pages._fetch(page, address))


class _ClanX(HTMLParser):
    """Visible card text and public /o/ links. Exclude application forms."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.anchor = None
        self.current = None
        self.roles = {}
        self.counts = set()

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "svg", "template", "noscript"):
            self.hidden += 1
        if tag == "a" and not self.hidden:
            match = re.fullmatch(r"/o/([a-z0-9][a-z0-9-]{0,260})/?", dict(attrs).get("href") or "")
            self.anchor = match[1] if match else None

    def handle_endtag(self, tag):
        if tag == "a":
            self.anchor = None
        if tag in ("script", "style", "svg", "template", "noscript"):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        text = " ".join(data.split())
        if self.hidden or not text:
            return
        if match := re.fullmatch(r"([0-9]+) jobs?", text, re.I):
            self.counts.add(int(match[1]))
        elif text.lower() == "view job":
            self.current = None
        elif self.anchor:
            self.current = self.roles.setdefault(self.anchor, [text])
        elif self.current is not None and len(self.current) < 3:
            self.current.append(text)


def clanx():
    parser = _ClanX()
    parser.feed(_page(_CLANX))
    parser.close()
    if not parser.roles and parser.counts != {0}:
        raise BoardError("Missing ClanX opening cards")
    jobs = []
    for slug, fields in parser.roles.items():
        if len(fields) != 3 or len(fields[0]) > 300:
            continue
        title, mode, city = fields
        workplace = {"On-site": "OnSite", "Hybrid": "Hybrid", "Remote": "Remote"}.get(mode, "")
        location = "" if city in {".", "•", "-"} else city
        if not workplace and mode in {"Remote, Hybrid", "Hybrid, Remote"}:
            location = " - ".join(filter(None, (mode, location)))
        jobs.append(JobPosting(source="clanx", company="ClanX", title=title,
                               location=location, workplace_type=workplace,
                               board_posting_id=slug, url=_CLANX + "o/" + slug,
                               description_is_summary=True))
    if len(jobs) != len(parser.roles) or (parser.counts and parser.counts != {len(jobs)}):
        raise SearchError("Could not verify every ClanX card", jobs)
    return jobs


# Only accept known individual employer paths and job IDs. No redirects,
# arbitrary outbound links, login URLs or requests to an employer on its behalf.
_PATHS = {
    "www.google.com": r"/about/careers/applications/jobs/results/(\d+)(?:-[\w%-]+)?",
    "apply.careers.microsoft.com": r"/careers/job/(\d+)",
    "jpmc.fa.oraclecloud.com": r"/hcmUI/CandidateExperience/en/sites/CX_\d+/job/(\d+)",
    "jobs.apple.com": r"/[a-z-]+/details/(\d+)(?:/[\w%-]+)?",
    "higher.gs.com": r"/roles/(\d+)",
    "jobs.uber.com": r"/en/jobs/(\d+)",
    "careers.blackrock.com": r"/en/job/[\w%-]+/[\w%.-]+/\d+/(\d+)",
    "ats.rippling.com": r"/rippling/jobs/([a-f0-9-]+)",
    "morganstanley.eightfold.ai": r"/careers/job/(\d+)",
    "jobs.deel.com": r"/deel/job-details/([a-f0-9-]+)",
    "www.metacareers.com": r"/profile/job_details/(\d+)",
    "explore.jobs.netflix.net": r"/careers/job/(\d+)",
}
_GH_PATHS = {
    "www.okta.com": "/company/careers/job-listing", "www.mongodb.com": "/careers/job",
    "www.rubrik.com": "/company/careers/departments/job.{}", "stripe.com": "/jobs/search",
    "databricks.com": "/company/careers/open-positions/job", "careers.roblox.com": "/jobs/{}",
    "jobs.elastic.co": "/jobs", "www.jamf.com": "/about/careers/jobs",
    "careers.datadoghq.com": "/detail/{}", "www.netradyne.com": "/company/careers",
    "www.coinbase.com": "/careers/positions/{}", "www.phdata.io": "/jobs",
    "careers.airbnb.com": "/positions/{}", "www.samsara.com": "/company/careers/roles/{}",
}


def _job_url(value, ident):
    url = canonical_job_url(market.public_link(value))
    if not url or len(url) > 2048 or not url.isascii() or not ident:
        return ""
    parts = urlsplit(url)
    host, path = parts.netloc, parts.path
    if (parts.scheme != "https" or parts.fragment or ".." in path
            or re.search(r"%(?:2f|5c|2e|25|0[0-9a-f])", path, re.I)):
        return ""
    if parts.query:
        if set(parse_qsl(parts.query, keep_blank_values=True)) != {("gh_jid", ident)}:
            return ""
        if (host in _GH_PATHS and re.fullmatch(r"[0-9]+", ident)
                and _GH_PATHS[host].format(ident) == path):
            return url
    _, posting_id = employer_url_id(url)
    if posting_id:
        return url if posting_id == ident else ""
    if parts.query:
        return ""
    pattern = _PATHS.get(host)
    if re.fullmatch(r"(?:browserstack|postman)\.wd\d+\.myworkdayjobs\.com", host):
        pattern = r"/[\w-]+/job/[^/]+/[^/]+_(JR[0-9]+)"
    if re.fullmatch(r"(?:careers-apac|careers-australia|globalcareers)-atlassian\.icims\.com", host):
        pattern = r"/jobs/(\d+)/[\w.,%-]+/job"
    match = re.fullmatch(pattern, path) if pattern else None
    return url if match and match[1] == ident else ""


def _early_jobs(data, now):
    rows = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(rows, list) or len(rows) > 20_000:
        raise BoardError("Unexpected EarlyApply feed")
    stamp = data.get("now")
    if type(stamp) is not int or not now - _DAY <= stamp <= now + 300_000:
        raise BoardError("EarlyApply snapshot is stale or undated")
    jobs = {}
    broken = False
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("location"), str):
            broken = True
            continue
        place = row["location"].strip()
        # The two reviewed, employer-owned job sites also have international
        # openings. Keep the supplied location and validate the tenant below.
        company = _text(row.get("company"))
        global_host = _WORLDWIDE_EMPLOYERS.get(company)
        if not place or (not global_host and market.market_area(place) not in {"india", "remote_india"}):
            continue
        seen = row.get("lastSeen")
        if type(seen) is not int or seen > stamp + 300_000:
            broken = True
            continue
        if seen < now - _DAY:
            continue
        title, key = (_text(row.get(field)) for field in ("title", "key"))
        if not company or not title or not key or len(key) > 350:
            broken = True
            continue
        if company.casefold() in {"a16z", "yc jobs"}:
            continue  # Portfolio labels are not the hiring company.
        # Some publishers provide only the "company:posting" key. Confirm
        # its suffix against the individual URL without inventing an ID.
        external = row.get("id")
        ident = str(external) if type(external) is int else _text(external)
        link = _job_url(row.get("url"), ident or key.rpartition(":")[2])
        if not link:
            continue  # Exclude unsupported or ambiguous destination types.
        host = urlsplit(link).netloc
        if global_host or host in _WORLDWIDE_EMPLOYERS.values():
            if host != global_host or not ident.isascii() or not ident.isdecimal() or key != f"{company}:{ident}":
                continue
        posted = row.get("postedAt")
        date = ""
        if type(posted) is int and 946684800000 < posted <= stamp and row.get("approx") is False:
            date = datetime.fromtimestamp(posted / 1000, timezone.utc).date().isoformat()
        identity = employer_identity("", link) or link
        jobs.setdefault(identity, JobPosting(
            source="earlyapply", title=title, company=company, location=place, url=link,
            workplace_type="Remote" if row.get("remote") is True else "",
            board_posting_id=key, posted_at=date, description_is_summary=True,
        ))
    if broken:
        raise SearchError("EarlyApply returned malformed records", list(jobs.values()))
    return list(jobs.values())


def earlyapply():
    # Only the exact static asset still explicitly linked from the public page.
    if _ASSET not in _page(_EARLY):
        raise BoardError("EarlyApply no longer publishes the reviewed feed")
    payload = json.loads(_read(_ASSET, time.monotonic() + 80))
    return _early_jobs(payload, int(time.time() * 1000))
