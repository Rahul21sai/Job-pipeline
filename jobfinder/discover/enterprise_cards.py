"""Employer-published SuccessFactors indexes and explicit Indian careers cards."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
import re
import time
from urllib.parse import unquote, urljoin
from xml.etree import ElementTree
import zlib

import httpx

from .. import config, watch
from . import crawl_pages, extra_boards, rotating_cards
from .base import JobPosting
from .page_feed import deadline

_SAP = {
    "wipro": ("Wipro", "careers.wipro.com", "Wipro Limited", "en_US"),
    "fujitsu": ("Fujitsu", "www.jobs.global.fujitsu.com", "FUJITSU LIMITED", "en_US"),
    "colgate-palmolive": ("Colgate-Palmolive", "jobs.colgate.com", "Colgate-Palmolive Company", "en_GB"),
}
TARGETS = {key: (name, f"https://{host}/sitemap.xml") for key, (name, host, _, _) in _SAP.items()}
_QA_BASE = "https://qapitol.ai"
_QA_PATH = re.compile(r"/careers/[a-z0-9-]{2,150}-jd[0-9]{3,6}")
TARGETS["qapitol-qa"] = "Qapitol QA", _QA_BASE + "/careers"
EMPLOYERS = {host: name for name, host, _, _ in _SAP.values()}
EMPLOYERS.update({"codewave.com": "Codewave Technologies", "www.godrejcp.com": "Godrej Consumer Products"})
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_CLOSED = re.compile(r"\b(?:no longer (?:available|accepting|open)|not accepting applications|"
                     r"(?:job|posting|role|position|applications?) (?:is |has been |are |has )?"
                     r"(?:closed|expired|filled|unavailable)|talent pool|general application)\b", re.I)
_INDIA = re.compile(r"\b(?:Bengaluru|Bangalore|Pune|Chennai|Hyderabad|Mumbai|Noida|Gurugram|Gurgaon|"
                    r"Kolkata|Kochi|Chandigarh|Coimbatore|Delhi|Indore|Jaipur|Ahmedabad|India)\b", re.I)
_TECH = re.compile(r"developer|software|data-engineer|machine-learning|(?:^|-)AI-|cloud|full-stack", re.I)


def _clean(text):
    return " ".join(text.split())


class _View(HTMLParser):
    """Collect visible SAP fields, card text and links, never execute inline scripts."""

    def __init__(self):
        super().__init__()
        self.stack = []
        self.records = []
        self.titles = []
        self.canonical = []
        self.applications = []
        self.ids = []
        self.data = []
        self.candidates = []
        self.form = False
        self.submit = []

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        _, record, field = self.stack[-1] if self.stack else ("", None, "")
        classes = set(a.get("class", "").split())
        if tag == "a" and len(a) == len(attrs):
            candidate = a.get("href", "").partition("?")[0]
            if _GCPL_ROUTE.fullmatch(candidate):
                self.candidates.append(candidate)
        if (field == "skip" or tag in {"template", "noscript", "svg", "style"} or "hidden" in a
                or "disabled" in a or any(a.get(k, "").lower() == "true" for k in ("aria-hidden", "aria-disabled"))
                or classes & {"hidden", "disabled", "d-none"} or
                re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", a.get("style", ""), re.I)):
            field = "skip"
        elif tag == "script":
            field = "script" if "src" not in a else "skip"
            if field == "script" and a.get("id") == "careers-data" and a.get("type") == "application/json":
                field = "data"
        elif tag == "title":
            field = "title"
        elif tag == "a" and _QA_PATH.fullmatch(a.get("href", "")) and len(a) == len(attrs):
            record = {"qapitol": a["href"], "text": []}
            self.records.append(record)
        elif tag == "form" and record is None:
            self.form = True
            field = "form"
        elif field == "form" and tag == "button" and a.get("type") == "submit":
            field = "submit"
        elif tag == "link" and a.get("rel") == "canonical":
            self.canonical.append(a.get("href", ""))
        elif tag == "a" and "unify-apply-now" in classes:
            if len(attrs) != len(a):
                raise ValueError("Ambiguous application link")
            self.applications.append(a.get("href"))
        elif (("jobDisplayShell" in classes and a.get("itemtype") in
               ("http://schema.org/JobPosting", "https://schema.org/JobPosting"))
              or (tag == "details" and "job-row" in classes and a.get("data-job-id"))):
            record = {"id": a.get("data-job-id"), "text": [], "links": [], "labels": [], "apply": [],
                      "titles": [], "descriptions": []}
            self.records.append(record)
            field = ""
        elif record is not None and not record.get("qapitol"):
            if tag == "a":
                if len(attrs) != len(a):
                    raise ValueError("Ambiguous link")
                record["links"].append(a)
            elif tag == "button" and a.get("id") == "unifyApplyNowTopButton":
                field = "apply"
            elif a.get("itemprop") == "title":
                field = "titles"
            elif a.get("itemprop") == "description":
                field = "descriptions"
            elif tag == "span" and "joblayouttoken-label" in classes:
                field = "labels"
            elif tag == "span" and "rtltextaligneligible" in classes and not field:
                field = "labels"
        if tag not in _VOID:
            if len(self.stack) > 180:
                raise ValueError("Excessive nesting")
            self.stack.append((tag, record, field))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, raw):
        if not self.stack or not raw.strip():
            return
        _, record, field = self.stack[-1]
        if field == "skip":
            return
        if field == "script":
            self.ids.extend(re.findall(r"\bjobID\s*:\s*([0-9]+)\s*,", raw))
        elif field == "data":
            self.data.append(raw)
        elif field == "title":
            self.titles.append(_clean(raw))
        elif field == "submit":
            self.submit.append(_clean(raw))
        elif record is not None:
            record["text"].append(_clean(raw))
            if field:
                record[field].append(_clean(raw))


def _route(url, slug, *, index=False):
    _, host, _, locale = _SAP[slug]
    route = re.fullmatch(r"https://" + re.escape(host) + r"/job/([A-Za-z0-9_%&'.,()+-]{1,640})/"
                         r"([1-9][0-9]{3,12})" + ("" if index else "-" + locale) + r"/?", url)
    if (route and unquote(route[1]) not in {".", ".."}
            and re.fullmatch(r"[\w&'.,()+ （）・-]+", unquote(route[1]))):
        return route
    return None


def _sap_detail(view, url, company, slug):
    _, _, brand, locale = _SAP[slug]
    path = _route(url, slug)
    if not path or len(view.records) != 1 or len(view.canonical) != 1:
        return []
    ident = path[2]
    canonical = _route(view.canonical[0], slug)
    row = view.records[0]
    title = " ".join(row["titles"])
    body = " ".join(row["text"])
    description = " ".join(row["descriptions"])
    if (not canonical or canonical[2] != ident or not 3 <= len(title) <= 240 or len(description) < 100
            or view.titles != [f"{title} Job Details | {brand}"] or _CLOSED.search(body)):
        return []
    values = row["labels"]
    def label(key):
        if values.count(key) != 1 or values[-1] == key:
            return ""
        return values[values.index(key) + 1]
    def date_field(key):
        value = label(key)
        fmt = "%m/%d/" if locale == "en_US" else "%d/%m/"
        return datetime.strptime(value, fmt + ("%y" if len(value.rsplit("/", 1)[-1]) == 2 else "%Y")).date()

    opened = date_field("Posting Start Date:")
    end = min((date_field(key) for key in ("Posting End Date:", "Closing Date:") if key in values),
              default=None)
    expires = int(deadline(end.isoformat()).timestamp()) if end else None
    now = datetime.now(timezone.utc)
    if opened > now.date() or (expires is not None and expires <= now.timestamp()):
        return []
    if slug == "wipro":
        if (view.ids != [ident] or "Apply now" not in row["apply"]
                or not any(a.get("id") == "applyOption--manual" for a in row["links"])):
            return []
        place = ", ".join(filter(None, [label("City:"), label("State/Province:")]))
    else:
        if not view.applications or set(view.applications) != {f"/talentcommunity/apply/{ident}/?locale={locale}"}:
            return []
        if slug == "fujitsu":
            if label("Req Id:") != ident:
                return []
            place = label("Job Location:")
        else:
            loc = re.search(r"Job Number\s*#" + ident + r"\s*-\s*([^#]{3,175}?, India)\b", body)
            place = loc[1] if loc else ""
    if not _INDIA.search(place):
        return []
    return [JobPosting(source="static:" + slug, company=company, title=title, url=url, location=place,
                       board_posting_id=ident, req_id=ident, requisition_id=ident, posted_at=opened.isoformat(),
                       source_expires_at=expires, description=description[:12000],
                       description_is_summary=len(description) > 12000)]


def _cards(view, company, slug):
    if (len(view.data) != 1 or view.canonical != ["https://codewave.com/careers"]
            or len(view.titles) != 1 or not view.titles[0].startswith("Careers at Codewave")):
        return []
    jobs = json.loads(view.data[0])["jobs"]
    if not isinstance(jobs, list) or not 0 < len(jobs) <= 100:
        return []
    entries = {str(j["id"]): j for j in jobs}
    if len(entries) != len(jobs):
        return []
    found = {}
    for row in view.records:
        text = " ".join(row["text"])
        if _CLOSED.search(text):
            continue
        ident = row["id"]
        if ident not in entries or not re.fullmatch("[1-9][0-9]{3,8}", ident):
            continue
        job = entries[ident]
        url = f"https://codewave.com/apply?job_id={ident}"
        title, place = _clean(job["title"]), _clean(job["city"] + ", " + job["country"])
        if (job["apply"] != url or job["country"] != "India" or title not in text
                or "Apply for this role" not in text or not any(
                    a.get("href") == "/apply" and a.get("data-apply-job") == ident and
                    a.get("data-apply-title") == title and a.get("data-apply-location") == place
                    for a in row["links"])):
            continue
        description = "\n".join(_clean(block["text"]) for block in job["blocks"] if block.get("text"))
        if len(description) < 100 or _CLOSED.search(description):
            continue
        if not 3 <= len(title) <= 240 or not 2 <= len(place) <= 180:
            continue
        posting = JobPosting(source="static:" + slug, company=company, title=title, url=url,
                             location=place, board_posting_id=ident, description=description[:12000],
                             description_is_summary=len(description) > 12000)
        if found.setdefault(ident, posting) != posting:
            return []
    return list(found.values())


def extract(html, url, company, slug):
    if not isinstance(html, str) or len(html) > crawl_pages._MAX_HTML:
        return []
    if slug in _SAP:
        if _SAP[slug][0] != company or not _route(url, slug):
            return []
    elif (slug, company, url) != ("codewave", "Codewave Technologies", "https://codewave.com/careers"):
        return []
    page = _View()
    try:
        page.feed(html)
        page.close()
        if slug in _SAP:
            return _sap_detail(page, url, company, slug)
        return _cards(page, company, slug)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError):
        return []


_MAX_INDEX = extra_boards.MAX_BYTES
_GOOGLE = "{http://base.google.com/ns/1.0}"
_GODREJ = "https://careers.godrejindustries.com"
_GCPL_ROUTE = re.compile(re.escape(_GODREJ) + r"/in/en/job/(GGXGGZINP[0-9]{5,9}ENIN)/[\w-]{2,200}")
TARGETS["godrej-consumer"] = "Godrej Consumer Products", "https://www.godrejcp.com/careers"
TARGETS["wayfair"] = "Wayfair", rotating_cards.INDEX
TARGETS["traveloka"] = "Traveloka", rotating_cards.TRAVEL


def _xml(text):
    if (not isinstance(text, str) or len(text.encode()) > _MAX_INDEX or "\x00" in text
            or re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.I)):
        raise watch.WatchError("Unsupported employer index.")
    try:
        return ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise watch.WatchError("Malformed employer XML.") from exc


def _colgate(xml):
    from html import unescape
    from .base import html_to_text

    root = _xml(xml)
    if (root.tag != "rss" or len(root.findall("channel")) != 1
            or root.findtext("channel/title") != "Careers at Colgate"):
        raise watch.WatchError("Unexpected Colgate feed.")
    found = {}
    for row in root.findall("channel/item"):
        link = row.findtext("link", "")
        route = _route(link, "colgate-palmolive", index=True)
        place = row.findtext(_GOOGLE + "location", "")
        title = row.findtext("title", "")
        suffix = f" ({place})"
        if (not route or route[2] != row.findtext("guid") or route[2] != row.findtext(_GOOGLE + "id")
                or row.findtext(_GOOGLE + "employer") != "Colgate-Palmolive"
                or not re.fullmatch(r".{1,174}, [A-Z]{2}", place) or not title.endswith(suffix)):
            continue
        title = _clean(title.removesuffix(suffix))
        desc = html_to_text(unescape(row.findtext("description", "")))
        try:
            expiry = datetime.strptime(row.findtext(_GOOGLE + "expiration_date", ""), "%Y-%m-%d").date()
            expires = int(deadline(expiry.isoformat()).timestamp())
        except (ValueError, OverflowError):
            continue
        if (expires <= time.time() or not 3 <= len(title) <= 220 or len(desc) < 120
                or _CLOSED.search(title + " " + desc) or re.search(r"\bevergreen\b", title, re.I)):
            continue
        job = JobPosting(source="static:colgate-palmolive", company="Colgate-Palmolive",
                         title=title, url=link, location=place[:-2] + "India" if place.endswith(", IN") else place,
                         description=desc[:12000], description_is_summary=len(desc) > 12000,
                         board_posting_id=route[2], source_expires_at=expires)
        if found.setdefault(route[2], job) != job:
            raise watch.WatchError("Conflicting Colgate posting identifiers.")
    if not found:
        raise watch.WatchError("No current jobs in the Colgate feed.")
    return sorted(found.values(), key=lambda job: not job.location.endswith(", India"))


def _sitemap(xml, slug):
    root = _xml(xml)
    ns = "{http://www.google.com/schemas/sitemap/0.9}"
    if root.tag != ns + "urlset" or len(root) > 25000:
        raise watch.WatchError("Unexpected SuccessFactors sitemap.")
    links = {}
    for row in root.findall(ns + "url"):
        url = row.findtext(ns + "loc", "")
        path = _route(url, slug, index=True)
        if not path or not _INDIA.search(unquote(path[1])):
            continue
        if links.setdefault(path[2], url) != url:
            raise watch.WatchError("Conflicting job links in the sitemap.")
    if not links:
        raise watch.WatchError("No Indian detail links in the sitemap.")
    return sorted(links.values(), key=lambda u: (not _TECH.search(u), -int(u.rstrip("/").rsplit("/", 1)[-1])))


def _godrej(page, url):
    from .phenom import _block, _places
    from .base import html_to_text

    match = _GCPL_ROUTE.fullmatch(url)
    block = _block(page, "jobDetail")
    job = block.get("data", {}).get("job")
    if (not match or block.get("hits") != 1 or not isinstance(job, dict)
            or job.get("jobSeqNo") != match[1] or job.get("companyCode") != "GCPL"
            or job.get("company_name") != "GODREJ CONSUMER PRODUCTS LIMITED"
            or job.get("siteType") != "external" or not isinstance(job.get("jobVisibility"), list)
            or "external" not in job["jobVisibility"]
            or job.get("country") != "India" or job.get("effectiveStatus") is False
            or any(job.get(k) for k in ("isExpired", "isClosed", "isJobExpired", "isJobClosed"))
            or any(str(job[k]).lower() not in {"open", "active", "a", "posted"} for k in
                   ("postingStatus", "atsStatus", "jobStatus", "positionStatus") if job.get(k))):
        return None
    try:
        opened = datetime.fromisoformat(job["postedDate"])
        deadlines = [datetime.fromisoformat(job[k]) for k in
                     ("expiryDate", "postingEndDate", "closingDate", "expirationDate") if job.get(k)]
        if opened > datetime.now(timezone.utc) or any(t <= datetime.now(timezone.utc) for t in deadlines):
            return None
        title, desc, place = _clean(job["title"]), html_to_text(job["description"]), _places(job)
    except (TypeError, KeyError, ValueError, AttributeError):
        return None
    if not 3 <= len(title) <= 230 or not place or len(desc) < 120 or _CLOSED.search(title + " " + desc):
        return None
    return JobPosting(source="static:godrej-consumer", company="Godrej Consumer Products", title=title,
                      url=url, location=place, description=desc[:12000], description_is_summary=len(desc) > 12000,
                      board_posting_id=match[1], posted_at=opened.date().isoformat(),
                      source_expires_at=int(min(deadlines).timestamp()) if deadlines else None)


async def _xml_body(response):
    # A single uncompressed Colgate reply is several megabytes. Bound both
    # the wire size and each inflate operation, including malformed streams.
    encoding = response.headers.get("content-encoding", "identity").lower()
    if encoding not in ("identity", "gzip"):
        raise watch.WatchError("Unsupported employer feed encoding.")
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else None
    wire = 0
    body = bytearray()
    try:
        async for chunk in response.aiter_raw(65536):
            wire += len(chunk)
            if wire > _MAX_INDEX:
                raise watch.WatchError("Employer sitemap exceeds the size limit.")
            data = decoder.decompress(chunk, 1 + _MAX_INDEX - len(body)) if decoder else chunk
            if len(body) + len(data) > _MAX_INDEX:
                raise watch.WatchError("Employer sitemap exceeds the size limit.")
            body.extend(data)
        if decoder and (not decoder.eof or decoder.unused_data or decoder.unconsumed_tail):
            raise watch.WatchError("Invalid compressed employer feed.")
        return body.decode("utf-8-sig")
    except (zlib.error, UnicodeDecodeError) as exc:
        raise watch.WatchError("Invalid employer feed encoding.") from exc


def _qa_links(page):
    view = _View()
    view.feed(page)
    view.close()
    rows = {}
    for card in view.records:
        if not card.get("qapitol") or not card["text"] or _CLOSED.search(" ".join(card["text"])):
            continue
        title = card["text"][0]
        url = _QA_BASE + card["qapitol"]
        if rows.setdefault(url, title) != title:
            raise watch.WatchError("Conflicting Qapitol role names.")
    return rows


def _qa_detail(html, url, title):
    """Require a matching published job, public employer, form and application control."""
    from . import verified_pages

    if not url.startswith(_QA_BASE) or not _QA_PATH.fullmatch(url.removeprefix(_QA_BASE)):
        return None
    view = _View()
    view.feed(html)
    view.close()
    if not view.form or view.submit.count("Submit application") != 1:
        return None
    detail = verified_pages._Detail()
    detail.feed(html)
    detail.close()
    # The branded picker hides the native file input. The application form and
    # its submit button must still be visible and separate from the newsletter.
    if not detail.upload or len(detail.schema) != 1 or title not in detail.headings:
        return None
    job = detail.schema[0]
    employer, ident = job.get("hiringOrganization"), job.get("identifier")
    code = url.rsplit("/", 1)[-1]
    if (not isinstance(employer, dict) or employer.get("name") != "Qapitol"
            or employer.get("sameAs") != _QA_BASE or not isinstance(ident, dict)
            or ident.get("name") != "Qapitol" or ident.get("value") != code
            or job.get("url") != url or job.get("title") != title or job.get("directApply") is not True
            or _CLOSED.search(title)):
        return None
    lead = dict(company="Qapitol", url=url, source_url=TARGETS["qapitol-qa"][1], safe=True, title=title)
    row = verified_pages._job(lead, html, datetime.now(timezone.utc).isoformat())
    if not row or not row["location"] or not row["posted_at"] or row["evidence"] != "JobPosting":
        return None
    return JobPosting(source="static:qapitol-qa", company="Qapitol QA", title=title,
                      board_posting_id=code, url=url, location=row["location"], posted_at=row["posted_at"],
                      source_expires_at=int(deadline(row["valid_through"]).timestamp()) if row["valid_through"] else None,
                      description=row["description"], description_is_summary=len(row["description"]) >= 12000)


async def _read_xml(url, address):
    host = crawl_pages._host(url)
    target = httpx.URL(url).copy_with(host=address)
    headers = {"Host": host, "User-Agent": crawl_pages._AGENT + "/1.0", "Accept-Encoding": "gzip, identity",
               "Accept": "application/xml, text/xml, application/rss+xml"}
    async with httpx.AsyncClient(timeout=8, trust_env=False, follow_redirects=False,
                                 verify=crawl_pages._tls()) as client:
        async with client.stream("GET", target, headers=headers,
                                 extensions={"sni_hostname": host}) as response:
            if response.status_code == 429:
                raise watch.Limited(response.headers.get("Retry-After"))
            mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
            if response.status_code != 200 or mime not in headers["Accept"].split(", "):
                raise watch.WatchError("Unexpected employer sitemap response.")
            return await _xml_body(response)


async def _reader(origin):
    from protego import Protego

    host = crawl_pages._host(origin)
    address = await asyncio.to_thread(crawl_pages._resolve, host)
    agent = crawl_pages._AGENT
    rules = await crawl_pages._get("https://" + host + "/robots.txt", address, robots=True)
    policy = Protego.parse(rules)
    delay = max(1, policy.crawl_delay(agent) or 0)
    rate = policy.request_rate(agent)
    if rate:
        if rate.start_time or rate.end_time or rate.requests < 1:
            raise watch.WatchError("Employer request window needs review.")
        delay = max(delay, rate.seconds / rate.requests)
    if delay > 15:
        raise watch.WatchError("Employer crawl delay exceeds budget.")

    async def read(url, *, xml=False):
        if crawl_pages._host(url) != host or not policy.can_fetch(url, agent):
            raise watch.WatchError("Employer policy disallows this page.")
        await asyncio.sleep(delay)
        return await (_read_xml(url, address) if xml else crawl_pages._get(url, address))

    return read


async def _check(url, company, slug, results):
    read = await _reader(url)
    if slug == "traveloka":
        links = rotating_cards.travel_starts(int(time.time() // 3600))
    elif slug == "wayfair":
        links = rotating_cards.links(_xml(await read(url, xml=True)))
    elif slug == "qapitol-qa":
        titles = _qa_links(await read(url))
        links = list(titles)
    elif slug == "godrej-consumer":
        # Next.js streams its carousel in a hidden fragment. Use the hrefs only
        # as candidates. Every role needs a separate public GCPL detail record.
        page = await read(url)
        view = _View()
        view.feed(page)
        view.close()
        links = list(dict.fromkeys(view.candidates))
        read = await _reader(_GODREJ)
    else:
        xml = await read(url, xml=True)
        if slug == "colgate-palmolive":
            return _colgate(xml)
        links = _sitemap(xml, slug)
    if not links:
        raise watch.WatchError("No individual employer job links.")
    size = {"qapitol-qa": 10, "wayfair": 18}.get(slug, 6)
    start = int(time.time() // 3600) * (size - 1) % max(1, len(links) - 1)
    batch = links[:1] + (links[1 + start:] + links[1:1 + start])[:size - 1]
    if slug == "traveloka":
        batch = links.copy()
        server_errors = 0
    for link in batch:
        try:
            if slug == "traveloka":
                row, related = rotating_cards.travel_detail(await read(link), link)
                if row and all(job.board_posting_id != row.board_posting_id for job in results):
                    results.append(row)
                    for other in related:
                        if len(batch) < 12 and other not in batch:
                            batch.append(other)
                continue
            if slug == "wayfair":
                row = rotating_cards.detail(await read(link), link)
                if row:
                    results.append(row)
                continue
            if slug == "qapitol-qa":
                row = _qa_detail(await read(link), link, titles[link])
                if row:
                    results.append(row)
                continue
            if slug == "godrej-consumer":
                row = _godrej(await read(link), link)
                if row:
                    results.append(row)
                continue
            try:
                await read(link)
            except crawl_pages.PageRedirect as change:
                dest = urljoin(link, change.location)
                path = _route(dest, slug)
                if not path or unquote(path[1]) != unquote(_route(link, slug, index=True)[1]):
                    continue
                page = await read(dest)
                results.extend(extract(page, dest, company, slug))
        except watch.Limited:
            raise
        except httpx.TimeoutException:
            continue
        except watch.WatchError as exc:
            # An old Traveloka link can return 500 while newer listings work.
            # Never retry that URL here or continue through a site-wide failure.
            if slug == "traveloka" and str(exc) == "Unexpected HTTP status 500." and server_errors < 1:
                server_errors += 1
                continue
            if str(exc) not in {"Unexpected HTTP status 404.", "Unexpected HTTP status 410."}:
                raise
    if not results:
        raise watch.WatchError("No current employer details verified in this batch.")
    if slug == "traveloka" or len(results) < len(links):
        raise extra_boards.DetailLimit("Rotating through employer job details.", results)
    return results


def jobs(url, company, slug):
    if config.hosted() or TARGETS.get(slug) != (company, url):
        raise watch.WatchError("Unapproved enterprise career source.")
    results = []
    try:
        return asyncio.run(asyncio.wait_for(_check(url, company, slug, results), timeout=160))
    except (watch.WatchError, TimeoutError, httpx.HTTPError) as exc:
        if not results:
            raise
        reason = ("Enterprise source rate limited (HTTP 429)." if isinstance(exc, watch.Limited)
                  else "Enterprise detail check interrupted.")
        raise extra_boards.DetailLimit(reason, results) from exc
