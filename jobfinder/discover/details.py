"""Rate-limited description requests for postings that pass the cheap gate."""
from __future__ import annotations

import time
from urllib.parse import urlsplit

from requests import HTTPError

from ..market import public_link
from . import base, goldman, oracle_hcm, workday

REQUEST_DELAY = 0.5
PER_HOST_LIMIT = 20
STRUCTURED = {"workday", "oracle", "goldman"}
PUBLIC_JOB_HOSTS = {
    "greenhouse": {"boards.greenhouse.io", "boards.eu.greenhouse.io", "job-boards.greenhouse.io",
                   "job-boards.eu.greenhouse.io"},
    "lever": {"jobs.lever.co", "jobs.eu.lever.co"},
    "ashby": {"jobs.ashbyhq.com"},
    "amazon": {"amazon.jobs", "www.amazon.jobs"},
    "apple": {"jobs.apple.com"},
    "amd": {"careers.amd.com"},
    "atlassian": {"atlassian.com", "www.atlassian.com"},
}


class DetailFetcher:
    def __init__(self):
        self._attempts: dict[str, int] = {}
        self._last_start: dict[str, float] = {}

    def fetch(self, posting: base.JobPosting) -> tuple[str, str]:
        if not public_link(posting.url):
            return "", ""
        family = posting.source.partition(":")[0]
        if family == "himalayas":
            # The full text, when available, comes from the search API.
            return "", ""
        if family == "workday":
            url = workday.detail_url(posting)
        elif family == "oracle":
            url = oracle_hcm.detail_url_for(posting)
        elif family == "goldman":
            url = goldman.detail_url_for(posting)
        elif family in PUBLIC_JOB_HOSTS:
            parsed = urlsplit(posting.url)
            if parsed.scheme != "https" or parsed.netloc.lower() not in PUBLIC_JOB_HOSTS[family]:
                return "", ""
            url = posting.url
        else:
            # RSS, manual leads and aggregators can supply arbitrary URLs.
            return "", ""
        if not url:
            return "", ""
        host = urlsplit(url).hostname
        count = self._attempts.get(host, 0)
        if count >= PER_HOST_LIMIT:
            return "", ""
        if host in self._last_start:
            remaining = self._last_start[host] + REQUEST_DELAY - time.monotonic()
            if remaining > 0:
                time.sleep(remaining)
        self._attempts[host] = count + 1
        self._last_start[host] = time.monotonic()
        try:
            raw = base.fetch(url, allow_redirects=False)
        except HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 429:
                self._attempts[host] = PER_HOST_LIMIT
            raise
        if family == "workday":
            return workday.read_detail(raw, posting)
        if family in STRUCTURED:
            return oracle_hcm.read_detail(raw), ""
        return base.html_to_text(raw), ""


def saved_description(row) -> tuple[str, str]:
    """Read saved tailoring text and reuse the ATS detail route when needed."""
    summary = "description_is_summary" in row.keys() and row["description_is_summary"]
    description = "" if summary else row["description"] or ""
    location = row["location"] or ""
    family = row["source"].partition(":")[0]
    if len(description) >= 400 or not row["url"] or family == "himalayas":
        return description, location
    posting = base.JobPosting(source=row["source"], company=row["company"], title=row["title"],
                              location=location, url=row["url"])
    fetched, named_location = DetailFetcher().fetch(posting)
    if family not in STRUCTURED and len(fetched) < 400:
        return description, location
    return fetched or description, named_location or location
