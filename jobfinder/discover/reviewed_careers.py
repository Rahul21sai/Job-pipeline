"""Small public boards with a stable employer ID, exact detail URLs and visible roles."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from html.parser import HTMLParser
import json
import re
from urllib.parse import urljoin
from xml.etree.ElementTree import Element, SubElement

import httpx

from .. import config, watch
from . import enterprise_cards, extra_boards
from .base import JobPosting

_EPAM = "https://careers.epam.com/en/vacancy/"
_REQUISITIONS = (
    "blts0ecqfv0tmxb9wso_en",
    "senior-full-stack-engineer-java-and-react-bltfddla5788gx1a89v_en",
    "lead-data-software-engineer-python-blt1hdqvgfkbj2jb30l_en",
    "bltx0hrh59v5q87stlq",
    "python-software-engineer-web-bltmzn6dr8ah8wv73li_en",
    "blt4aa36d4f6889d808",
    "senior-software-engineer-java-fs-angular-17-bltty9dtmnv1f1bd6i5_en",
    "lead-forward-deployed-engineer-gcp-bltzanggbbsul4qstgh_en",
    "bltug1hr79m8492g116",
    "blt3c95b5bb35a02a25",
    "senior-python-software-engineer-bltljema9bw9lcxp0me_en",
    "software-engineer-java-full-stack-reactjs-blt26ms27isi9x39gka_en",
    "lead-senior-ai-native-engineer-python-bltlqny0i6watpft9iw_en",
)
TARGETS = {
    "epam": ("EPAM Systems", _EPAM + _REQUISITIONS[0]),
    "cgi": ("CGI", "https://cgi.njoyn.com/CORP/xweb/xweb.asp?page=JobListing&CLID=21001&lang=1"),
    "mtoag": ("MTOAG Technologies", "https://www.mtoag.com/career.htm"),
    "teamgantt": ("TeamGantt", "https://www.teamgantt.com/who-we-are/careers"),
    "openxcell": ("OpenXcell", "https://www.openxcell.com/company/career-and-culture"),
}
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_INACTIVE = re.compile(r"\b(?:position (?:is )?filled|(?:job|position|applications?) (?:are |is )?closed|"
                       r"no longer (?:hiring|open|available|"
                       r"accepting)|position has been filled|talent pool|talent community|application expired)\b", re.I)
_CGI = re.compile(r"xweb\.asp\?NTKN=c&clid=21001&Page=JobDetails&Jobid=(J\d{4}-\d{4})&BRID=(\d{5,10})&lang=1")
_MTOAG = re.compile(r"/career_post/([a-z0-9]+(?:-[a-z0-9]+)+)/?")


class _Page(HTMLParser):
    """Collect visible HTML only. JSON-LD is isolated from visible text."""

    def __init__(self, html):
        super().__init__()
        self.root = Element("document")
        self.stack = [self.root]
        self.nodes = 0
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.nodes += 1
        if self.nodes > 65000 or len(self.stack) > 180:
            raise ValueError("Employer HTML exceeds the review budget")
        a = {k: v or "" for k, v in attrs}
        parent = self.stack[-1]
        hidden = (parent.get("_skip") or tag in {"template", "style", "noscript", "svg"}
                  or (tag == "script" and a.get("type") != "application/ld+json")
                  or any(k in a for k in ("hidden", "disabled", "inert"))
                  or {"hidden", "d-none"}.intersection(a.get("class", "").split())
                  or a.get("aria-hidden") == "true" or a.get("aria-disabled") == "true"
                  or len(a) != len(attrs)
                  or re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", a.get("style", ""), re.I))
        node = Element(tag, {"_skip": "1"}) if hidden else SubElement(parent, tag, a)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        parent = self.stack[-1]
        if not parent.get("_skip") and data.strip():
            if len(parent):
                parent[-1].tail = (parent[-1].tail or "") + data
            else:
                parent.text = (parent.text or "") + data


def _text(node):
    return " ".join(" ".join(node.itertext()).split()) if node is not None else ""


def _post(slug, key, link, title, location, posted=""):
    return JobPosting(source="static:" + slug, company=TARGETS[slug][0], board_posting_id=key,
                      title=title, url=link, location=location, posted_at=posted, description_is_summary=True)


def _cgi(root, base):
    if _text(root.find(".//title")) != "Careers | CGI.com":
        return
    for tr in root.iter("tr"):
        cols = tr.findall("td")
        if len(cols) != 5 or cols[4].get("name") != "CountryCell":
            continue
        anchor = cols[0].find("a")
        raw = anchor.get("href", "") if anchor is not None else ""
        match = _CGI.fullmatch(raw)
        if not match or _text(anchor) != match[1]:
            continue
        title, city, country = (_text(cols[i]) for i in (1, 3, 4))
        if title and country and not _INACTIVE.search(_text(tr)):
            yield _post("cgi", match[1], urljoin(base, raw), title, ", ".join(filter(None, (city, country))))


def _mtoag(root, base):
    if not any("mtoag" in _text(t).lower() for t in root.iter("title")):
        return
    for box in root.iter("div"):
        headings = box.findall("h3")
        if len(headings) != 1:
            continue
        links = [a for a in box.iter("a") if _MTOAG.fullmatch(a.get("href", "")) and _text(a) == "View More"]
        if len(links) != 1:
            continue
        path = links[0].get("href")
        title = re.sub(r"^We['’]re Hiring\s*\|\s*", "", _text(headings[0]), flags=re.I)
        content = _text(box)
        place = re.search(r"\bLocation\s+(.{2,65}?)\s+(?:Employment Type|View More)\b", content)
        if not place or "Experience" not in content or _INACTIVE.search(content):
            continue
        key = _MTOAG.fullmatch(path)[1]
        # The project coordinator card duplicates its title in the location field.
        location = place[1] if place[1].casefold() != title.casefold() else ""
        yield _post("mtoag", key, urljoin(base, path), title, location)


def _current_advert(root, base, slug):
    if slug == "teamgantt":
        path = "/who-we-are/careers/senior-manager-customer-success-growth"
        title = "Senior Manager, Customer Success & Growth"
        if any(a.get("href") == path and _text(a).startswith(title + " (OPEN") for a in root.iter("a")):
            return urljoin(base, path)
    if slug == "openxcell":
        path = "./career-and-culture/director-of-product-management"
        if any(a.get("href") == path and _text(a) == "View" for a in root.iter("a")):
            return urljoin(base, path)
    return ""


def _detail(root, slug, url):
    title = _text(root.find(".//title"))
    text = _text(root.find(".//body"))
    if _INACTIVE.search(text):
        return
    if slug == "teamgantt":
        name = "Senior Manager, Customer Success & Growth"
        if (_text(root.find(".//h1")) == name and "TeamGantt" in title and "Remote (US)" in text
                and any(a.get("href", "").startswith("mailto:candidates@teamgantt.com?subject=")
                        and _text(a).lower() == "apply now" for a in root.iter("a"))):
            yield _post(slug, url.rsplit("/", 1)[1], url, name, "Remote (US)")
    elif slug == "openxcell":
        name = "Director of Product Management"
        if (title == name + " | Careers | OpenXcell" and name + " Remote Full-Time United States" in text
                and any(re.fullmatch(r"https://forms\.gle/[\w-]+", a.get("href", ""))
                        and _text(a) == "Apply Now" for a in root.iter("a"))):
            yield _post(slug, url.rsplit("/", 1)[1], url, name, "Remote (United States)")


def extract(html, url, company, slug, detail=None):
    if TARGETS.get(slug) != (company, url):
        return []
    root = _Page(html).root
    if slug == "cgi":
        rows = _cgi(root, url)
    elif slug == "mtoag":
        rows = _mtoag(root, url)
    else:
        expected = _current_advert(root, url, slug)
        if not expected or not detail:
            return []
        rows = _detail(_Page(detail).root, slug, expected)
    valid, conflicts = {}, set()
    for job in rows:
        key = job.board_posting_id
        if not 3 <= len(job.title) <= 175 or _INACTIVE.search(job.title):
            continue
        if key in valid and valid[key] != job:
            conflicts.add(key)
        valid[key] = job
    return [job for key, job in valid.items() if key not in conflicts]



def _epam(html, url):
    key = re.search(r"(blt[a-z0-9]{16})(?:_en)?$", url)
    if not key or not url.startswith(_EPAM):
        return None
    page = _Page(html).root
    posts = []
    for block in page.findall('.//script[@type="application/ld+json"]'):
        try:
            item = json.loads(block.text or "")
        except (ValueError, RecursionError):
            continue
        if isinstance(item, dict) and item.get("@type") == "JobPosting":
            posts.append(item)
    if len(posts) != 1:
        return None
    item = posts[0]
    org = item.get("hiringOrganization")
    ident = item.get("identifier")
    title = item.get("title")
    if (not isinstance(org, dict) or org.get("name") != "EPAM Systems"
            or not isinstance(ident, dict) or ident.get("value") != key[1]
            or not isinstance(title, str) or not 3 <= len(title) <= 200
            or _text(page.find(".//h1")) != title or _INACTIVE.search(title)
            or not any(_text(btn).lower() == "apply" for btn in page.iter("button"))):
        return None
    try:
        start = date.fromisoformat(item["datePosted"])
        end = datetime.fromisoformat(item["validThrough"])
    except (KeyError, TypeError, ValueError):
        return None
    now = datetime.now(timezone.utc)
    if start > now.date() or (end if end.tzinfo else end.replace(tzinfo=timezone.utc)) <= now:
        return None
    remote = item.get("jobLocationType") == "TELECOMMUTE"
    places = item.get("applicantLocationRequirements" if remote else "jobLocation")
    if not isinstance(places, list) or not places:
        return None
    countries = []
    for place in places:
        if not isinstance(place, dict):
            return None
        address = place.get("address")
        country = (place.get("name") if remote and place.get("@type") == "Country"
                   else address.get("addressCountry") if isinstance(address, dict) else "")
        if country not in ("India", "USA"):
            return None
        if country not in countries:
            countries.append(country)
    location = ("Remote - " if remote else "") + ", ".join(countries)
    return _post("epam", key[1], url, title, location, start.isoformat())


async def _epam_batch(read):
    rows = []
    for path in _REQUISITIONS:
        url = _EPAM + path
        try:
            role = _epam(await read(url), url)
        except (watch.WatchError, httpx.HTTPError) as exc:
            if str(exc) in {"Unexpected HTTP status 404.", "Unexpected HTTP status 410."}:
                continue
            if not rows:
                raise
            raise extra_boards.DetailLimit("EPAM detail verification interrupted.", rows) from exc
        if role:
            rows.append(role)
    return rows


async def _check(url, company, slug):
    read = await enterprise_cards._reader(url)
    if slug == "epam":
        return await _epam_batch(read)
    html = await read(url)
    detail = None
    if slug in {"teamgantt", "openxcell"}:
        dest = _current_advert(_Page(html).root, url, slug)
        if not dest:
            return []
        detail = await read(dest)
    jobs = extract(html, url, company, slug, detail)
    if not jobs:
        raise watch.WatchError("The employer page returned no verifiable job cards.")
    return jobs


def jobs(url, company, slug):
    if config.hosted() or TARGETS.get(slug) != (company, url):
        raise watch.WatchError("Unapproved career page.")
    from .static_jobs import _check_details

    base = config.ROOT / "private/company-review"
    try:
        rows = asyncio.run(asyncio.wait_for(_check(url, company, slug), 90))
    except extra_boards.DetailLimit as exc:
        raise extra_boards.DetailLimit(str(exc), _check_details(exc.postings, base)) from exc
    return _check_details(rows, base)
