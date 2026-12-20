"""The JobPosting record and the HTML-to-text extractor every source shares."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .. import config


class ProfileSearchError(RuntimeError):
    def __init__(self, postings, successful, failed):
        super().__init__(f"{failed} role query(s) failed")
        self.postings = postings
        self.successful = successful


def search_titles(profile, search, where, *, report_failures=False):
    location = where or (profile.locations[0] if profile.locations else "")
    postings = []
    successful = failed = 0
    for title in profile.target_titles:
        try:
            postings.extend(search(title, location))
        except Exception:
            failed += 1
        else:
            successful += 1
    if failed and report_failures:
        raise ProfileSearchError(postings, successful, failed)
    return postings


@dataclass
class JobPosting:
    source: str
    company: str
    title: str
    location: str = ""
    url: str = ""
    description: str = ""
    posted_at: str = ""
    fit_score: float | None = None
    fit_reasons: list[str] = field(default_factory=list)
    # The employer's own requisition id, when the source exposes one: Workday's
    # bulletFields, Oracle's Id, AMD's req_id. Referral ranking scores an exact
    # req match highest — that is the whole point of the feature — so without
    # this it can only guess from the apply URL's last path segment.
    #
    req_id: str = ""
    # The requisition number to show a person. Employers reuse one across
    # several postings, so it never identifies or merges jobs.
    requisition_id: str = ""
    # Separate Greenhouse's first publication from its historically stored update date.
    first_published: str = ""
    annual_base_min: float | None = None
    annual_base_currency: str = ""
    workplace_type: str = ""

    board_posting_id: str = ""
    source_expires_at: int | None = None
    description_is_summary: bool = False
    employment_type: str = ""
    catalog_only: bool = False
    department: str = ""

    @property
    def legacy_fingerprint(self) -> str:
        parts = [_normalise_key(self.company), _normalise_key(self.title),
                 _normalise_key(self.location)]
        return hashlib.sha256("|".join(parts).encode()).hexdigest()[:20]

    @property
    def fingerprint(self) -> str:
        if self.source == "jobsinblr" and re.fullmatch(r"[0-9]+", self.board_posting_id or ""):
            return "jobsinblr:" + self.board_posting_id
        # A tenant query and the general Himalayas search can yield the same GUID.
        feed = "himalayas" if self.source.startswith("himalayas:") else self.source
        if feed in {"himalayas", "remotive", "remoteok", "weworkremotely"} and self.board_posting_id:
            return feed + ":" + hashlib.sha256(self.board_posting_id.encode()).hexdigest()[:32]
        identity = employer_identity(self.source, self.url,
                                     self.board_posting_id or self.req_id)
        if not identity and self.source in {"clanx", "earlyapply"} and self.board_posting_id:
            return self.source + ":" + hashlib.sha256(self.board_posting_id.encode()).hexdigest()[:32]
        if not identity and self.source == "unstop":
            identity = unstop_identity(self.url, self.board_posting_id)
        if not identity and self.source.startswith(("page:", "static:")) and self.board_posting_id:
            # Stable listing IDs from an owner-approved career page. A page is
            # discovery evidence, never the authority for an overlapping ATS job.
            key = self.source + "\0" + self.board_posting_id
            return "page:" + hashlib.sha256(key.encode()).hexdigest()[:32]
        return identity or self.legacy_fingerprint


def canonical_job_url(url):
    """Remove known marketing parameters only. Job IDs in the query survive."""
    try:
        p = urlsplit((url or "").strip())
        if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
            return ""
        host = p.hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        if p.port and p.port != (443 if p.scheme == "https" else 80):
            host += f":{p.port}"
        query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
                 if not k.lower().startswith("utm_") and k.lower() not in
                 ("fbclid", "gclid", "gh_src", "lever-source")]
        # A homepage or bare careers index cannot identify one requisition.
        path = p.path.rstrip("/")
        # Lever appends /apply to an individual job's UUID. A generic Apply
        # page still lacks a usable identity and must remain excluded.
        if host in ("jobs.lever.co", "jobs.eu.lever.co") and re.fullmatch(
                r"/[\w.-]+/[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}/apply", path):
            path = path.removesuffix("/apply")
        # Some boards route jobs through a fragment. Ordinary "#apply" is an
        # anchor, but "#/jobs/123" may be the only unique part of the link.
        fragment = p.fragment if re.search(r"[/?=0-9]", p.fragment) else ""
        # iCIMS uses a literal /job suffix even for the individual posting.
        # Require its employer host, numeric opening ID and slug before accepting it.
        icims_post = host.endswith(".icims.com") and re.fullmatch(r"/jobs/[0-9]+/[^/]+/job", path)
        if not icims_post and not fragment and not query and path.rsplit("/", 1)[-1].lower() in (
                "", "jobs", "job", "careers", "career", "apply", "search"):
            return ""
        return urlunsplit((p.scheme, host, path, urlencode(sorted(query)), fragment))
    except (TypeError, ValueError):
        return ""


def from_employer(source):
    family, _, token = (source or "").lower().partition(":")
    return bool((family in ("greenhouse", "lever", "ashby", "oracle", "workday", "goldman",
                            "smartrecruiters", "workable", "recruitee", "breezy", "bamboohr",
                            "keka", "zoho", "zoho-in", "darwinbox")
                 and token) or family in ("amazon", "apple", "amd", "atlassian"))


def employer_url_id(url):
    """Return the tenant scope and posting ID actually present in a public job link."""
    canonical = canonical_job_url(url)
    p = urlsplit(canonical)
    host, path = p.netloc, p.path
    scope, ident = "", ""
    if host in ("amazon.jobs", "www.amazon.jobs"):
        m = re.search(r"/jobs/(\d+)(?:/|$)", path)
        if m:
            scope, ident = "amazon", m[1]
    elif host in ("boards.greenhouse.io", "boards.eu.greenhouse.io", "job-boards.greenhouse.io",
                  "job-boards.eu.greenhouse.io"):
        m = re.fullmatch(r"/([\w.-]+)/jobs/(\d+)", path)
        if m:
            scope, ident = f"greenhouse:{m[1].lower()}", m[2]
    elif host.endswith(".zohorecruit.com"):
        m = re.fullmatch(r"/jobs/Careers/([0-9]+)/[^/]+", path)
        if m and re.fullmatch(r"[a-z0-9-]+\.zohorecruit\.com", host):
            scope, ident = f"zoho:{host.split('.')[0]}", m[1]
    elif host.endswith(".zohorecruit.in"):
        m = re.fullmatch(r"/jobs/[Cc]areers/([0-9]+)/[^/]+", path)
        if m and re.fullmatch(r"[a-z0-9-]+\.zohorecruit\.in", host):
            scope, ident = f"zoho-in:{host.split('.')[0]}", m[1]
    elif host.endswith(".breezy.hr"):
        m = re.fullmatch(r"/p/([a-fA-F0-9]+)(?:-[^/]+)?", path)
        if m and re.fullmatch(r"[a-z0-9-]+\.breezy\.hr", host):
            scope, ident = f"breezy:{host.split('.')[0]}", m[1]
    elif host.endswith(".bamboohr.com"):
        m = re.fullmatch(r"/careers/([0-9]+)", path)
        if m and re.fullmatch(r"[a-z0-9-]+\.bamboohr\.com", host):
            scope, ident = f"bamboohr:{host.split('.')[0]}", m[1]
    elif host.endswith(".darwinbox.in"):
        m = re.fullmatch(r"/ms/candidatev2/main/careers/jobDetails/(a[0-9a-f]{13})", path)
        if m and re.fullmatch(r"[a-z0-9-]+\.darwinbox\.in", host):
            scope, ident = f"darwinbox:{host.split('.')[0]}", m[1]
    elif host.endswith(".keka.com"):
        m = re.fullmatch(r"/careers/jobdetails/([0-9]+)", path)
        if m and re.fullmatch(r"[a-z0-9-]+\.keka\.com", host):
            scope, ident = f"keka:{host.split('.')[0]}", m[1]
    elif host == "jobs.smartrecruiters.com":
        m = re.fullmatch(r"/([a-zA-Z0-9_.-]+)/([0-9]+)(?:-[^/]+)?", path)
        if m:
            scope, ident = f"smartrecruiters:{m[1].lower()}", m[2]
    elif host == "apply.workable.com":
        m = re.fullmatch(r"/([a-zA-Z0-9_.-]+)/j/([a-zA-Z0-9_-]+)", path)
        if m:
            scope, ident = f"workable:{m[1].lower()}", m[2]
    elif host in ("jobs.lever.co", "jobs.eu.lever.co", "jobs.ashbyhq.com"):
        # Ashby tenants can contain spaces. Only decode that exact separator,
        # never encoded slashes or arbitrary escaped path characters.
        ashby = host == "jobs.ashbyhq.com"
        tenant = r"[\w.-]+(?:%20[\w.-]+)*" if ashby else r"[\w.-]+"
        suffix = r"(?:/application|/apply)?" if ashby else r"(?:/apply)?"
        m = re.fullmatch(rf"/({tenant})/([a-zA-Z0-9-]+){suffix}", path)
        if m:
            platform = "ashby" if ashby else "lever"
            scope, ident = f"{platform}:{m[1].lower().replace('%20', ' ')}", m[2]
    return scope, ident


def employer_identity(source, url, posting_id=""):
    """Prefer public portal identity over title, employer spelling or location."""
    scope, ident = employer_url_id(url)
    source = (source or "").lower()
    if posting_id and from_employer(source):
        # An explicit ID from the employer is strongest even when two upstream
        # records accidentally carry the same generic or stale link.
        scope, ident = source, str(posting_id).strip()
    if not ident:
        return ""
    return "board:" + hashlib.sha256((scope + "\0" + ident).encode()).hexdigest()[:32]


def posting_url_alias(url):
    """Proof for promoting historical rows, including changed Amazon URL slugs."""
    return employer_identity("", url) or canonical_job_url(url)


def unstop_identity(url, posting_id=""):
    """Keep publisher IDs separate from employer requisitions and shared index pages."""
    value = str(posting_id or "").strip()
    if re.fullmatch(r"[1-9][0-9]*", value):
        return "unstop:" + value
    parsed = urlsplit(canonical_job_url(url))
    if parsed.netloc not in {"unstop.com", "www.unstop.com"}:
        return ""
    match = re.fullmatch(r"/(?:jobs/(?:[^/]+-)?|j/)([1-9][0-9]*)", parsed.path)
    if match:
        return "unstop:" + match[1]
    if re.fullmatch(r"/(?:jobs|j)/[^/]+", parsed.path):
        return "unstop:url:" + hashlib.sha256(parsed.geturl().encode()).hexdigest()[:32]
    return ""


_WS = re.compile(r"\s+")
_NOISE = re.compile(r"\b(inc|llc|llp|ltd|limited|pvt|private|corp|corporation|"
                    r"co|company|plc|gmbh|ag|sa|bv|nv|technologies|technology|"
                    r"labs|india|group|holdings|solutions|services|systems)\b")
# Runs of two or more single letters, left behind when punctuation is stripped:
# "J.P. Morgan" -> "j p morgan" -> "jp morgan", matching "JP Morgan".
_INITIALS = re.compile(r"\b(?:[a-z] )+[a-z]\b")


def _normalise_key(text: str) -> str:
    text = (text or "").lower()
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    text = _WS.sub(" ", text).strip()
    text = _INITIALS.sub(lambda m: m.group().replace(" ", ""), text)
    text = _NOISE.sub(" ", text)
    return _WS.sub(" ", text).strip()


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "nav", "footer", "header", "noscript", "svg",
            "form", "iframe", "aside"}
    BREAK = {"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
             "section", "article"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.chunks: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip_depth += 1
        elif tag in self.BREAK:
            self.chunks.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif tag in self.BREAK:
            self.chunks.append("\n")

    def handle_data(self, data):
        if not self._skip_depth and data.strip():
            self.chunks.append(data)


def html_to_text(html: str, limit: int = 12000) -> str:
    """Readable text from a job page. Capped to keep the token bill sane."""
    parser = _TextExtractor()
    try:
        parser.feed(html)
    except Exception:
        pass
    text = "".join(parser.chunks)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()[:limit]


def fetch(url: str, timeout: int | None = None, *, allow_redirects: bool = True) -> str:
    import requests

    response = requests.get(
        url, timeout=timeout or config.DISCOVER_TIMEOUT, allow_redirects=allow_redirects,
        headers={"User-Agent": config.USER_AGENT,
                 "Accept": "text/html,application/json;q=0.9,*/*;q=0.8"},
    )
    response.raise_for_status()
    if not allow_redirects and 300 <= response.status_code < 400:
        raise requests.HTTPError("Unexpected redirect", response=response)
    return response.text


def dedupe(postings: list[JobPosting]) -> list[JobPosting]:
    """Collapse the same posting seen through multiple sources, preferring the
    authoritative source and complete description."""
    def richness(item):
        text = item.description or ""
        return (bool(text.strip()) and not item.description_is_summary, len(text))

    best: dict[str, JobPosting] = {}
    for posting in postings:
        key = posting.fingerprint
        incumbent = best.get(key)
        if incumbent is not None and key.startswith("board:") and (
                from_employer(incumbent.source) != from_employer(posting.source)):
            if from_employer(posting.source):
                best[key] = posting
            continue
        if incumbent is None or richness(posting) > richness(incumbent):
            if incumbent is not None and not posting.url:
                posting.url = incumbent.url
            best[key] = posting
    return list(best.values())
