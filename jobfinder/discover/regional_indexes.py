"""Public employer listings for RoleTrail's reviewed source inventory."""
from __future__ import annotations

import asyncio
from collections import Counter
from datetime import datetime
import re
from urllib.parse import quote, urljoin

import httpx

from .. import config, watch
from . import enterprise_cards, extra_boards, static_jobs
from .base import JobPosting, html_to_text
from .reviewed_careers import _Page, _text

TARGETS = {
    "arya-ai": ("Arya.ai", "https://arya.ai/careers"),
    "concetto-labs": ("Concetto Labs", "https://www.concettolabs.com/careers"),
    "aye-finance": ("Aye Finance", "https://www.ayefin.com/careers/join-us"),
    "appstrail": ("Appstrail Technology", "https://www.appstrail.com/careers"),
    "dmart": ("DMart", "https://careers.dmartindia.com/search/"),
    "ey-gds": ("EY (Ernst & Young) Global Services",
               "https://careers.ey.com/ey/search/?q=GDS&locationsearch=India"),
    "finoit": ("Finoit", "https://www.finoit.com/careers/"),
    "excellent-webworld": ("Excellent WebWorld", "https://www.excellentwebworld.com/career/"),
    "flipspaces": ("Flipspaces", "https://flipspaces-design-labs-inc.careerplug.com/jobs"),
}
_CLOSED = re.compile(r"\b(?:no longer (?:available|accepting|open)|not accepting applications|"
                     r"(?:job|position|role|posting|applications?) (?:is |are |has been )?"
                     r"(?:closed|filled|expired|unavailable)|talent community|general application|"
                     r"0 vacancies|no vacancies)\b", re.I)


def _has(node, cls):
    return cls in node.get("class", "").split()


def _one(nodes):
    values = list(nodes)
    return values[0] if len(values) == 1 else None


def _fragment(url, title, section=""):
    return url + "#" + section + ":~:text=" + quote(title, safe="").replace("-", "%2D")


def _sap(root, slug, url):
    ey = slug == "ey-gds"
    prefix = "/ey/job/" if ey else r"/(?:ASL/)?job/"
    route = re.compile(prefix + r"(?:[\w.,&()+-]|%[0-9A-Fa-f]{2})+/([0-9]{6,14})/")
    for card in root.iter("tr" if ey else "li"):
        if not _has(card, "data-row" if ey else "job-tile") or _CLOSED.search(_text(card)):
            continue
        links = {(_text(a), a.get("href", "")) for a in card.iter("a") if _has(a, "jobTitle-link")}
        if len(links) != 1:
            continue
        title, path = links.pop()
        match = route.fullmatch(path)
        if not match or re.search(r"(?i)%(?:2f|5c|2e|00|0d|0a|25|23|3f)", path):
            continue
        key = match.group(1)
        posted = ""
        if ey:
            location = _one(_text(x) for x in card.iter() if _has(x, "jobLocation"))
            location = re.sub(r"\s+\+\d+ more(?:…|\.\.\.)?$", "", location or "")
            if not (location and re.search(r"\bGDS\b", title, re.I) and
                    re.search(r", (?:IN|India)(?:, \d{6})?$", location)):
                continue
            location = re.sub(r", IN(?=, \d{6}$|$)", ", India", location)
        else:
            location = _one(_text(x) for x in card.iter() if x.get("id") ==
                            f"job-{key}-desktop-section-location-value")
            raw = _one(_text(x) for x in card.iter() if x.get("id") ==
                       f"job-{key}-desktop-section-date-value")
            if raw:
                try:
                    posted = datetime.strptime(raw, "%d %b %Y").date().isoformat()
                except ValueError:
                    pass
        if location:
            yield dict(title=title, url=urljoin(url, path), board_posting_id=key, location=location,
                       posted_at=posted,
                       description_is_summary=True)


def _inline(root, slug, url):
    finoit = slug == "finoit"
    records = []
    for card in root.iter("div"):
        if not _has(card, "toggle" if finoit else "android-developer"):
            continue
        if _CLOSED.search(_text(card)):
            continue
        if finoit:
            heading = _one(card.findall("./h3"))
            if heading is None or not any(btn.get("app-data") == "career-modal" and _text(btn) == "Apply"
                                          for btn in card.iter("button")):
                continue
            title = _text(heading)
            body = _one(x for x in card.iter("div") if _has(x, "dang-inner-html"))
            location = "Remote" if "(work from home)" in title.lower() else ""
            section = ""
        else:
            info = _one(x for x in card.iter("div") if _has(x, "vacancy-description"))
            if info is None or not any(x.get("data-bs-target") == "#apply-for-job-popup"
                                       and _text(x) == "Apply Now" for x in card.iter()):
                continue
            heading = _one(info.findall("./h3"))
            link = _one(a for a in info.iter("a") if a.get("data-bs-toggle") == "collapse")
            if heading is None or link is None:
                continue
            title = _text(heading)
            section = link.get("aria-controls", "")
            if not re.fullmatch("[a-z0-9-]{3,100}", section) or link.get("href") != "#" + section:
                continue
            location = _one(_text(x) for x in info.iter("p") if any(_has(s, "career-location")
                                                                     for s in x.iter("span")))
            body = _one(x for x in card.iter("div") if x.get("id") == section and _has(x, "collapse"))
        if body is None or len(_text(body)) < 90 or not title:
            continue
        records.append(dict(title=title, location=location or "", url=_fragment(url, title, section),
                            description=_text(body)[:6000], board_posting_id=section or title))
    counts = Counter(row["title"].casefold() for row in records)
    yield from (row for row in records if counts[row["title"].casefold()] == 1)


def _more(root, slug, url):
    for card in root.iter("a" if slug == "appstrail" else "div"):
        section = ""
        location = ""
        if slug == "concetto-labs":
            if not _has(card, "accordion-item") or not any(
                x.get("href") == "#career-inquiry-form" and _text(x).lower() == "apply now"
                for x in card.iter("a")
            ):
                continue
            title = _one(_text(x) for x in card.iter("span") if _has(x, "new-primary-gradient-title"))
            body = _one(x for x in card.iter("div") if _has(x, "accordion-content"))
            if body is None or not re.search(r"\bPosition\s+0*[1-9]\d*\b", _text(card)):
                continue
            section = body.get("id", "")
            if not re.fullmatch(r"accordian-\d{1,6}", section):
                continue
            desc = _text(body)
        elif slug == "appstrail":
            if (not _has(card, "career_item") or card.get("href") != "/contact" or
                    not any(_text(x) == "Apply Now" for x in card.iter("div"))):
                continue
            title = _one(_text(x) for x in card.iter("div") if _has(x, "text-size-medium"))
            details = [_text(x) for x in card.iter("div") if _has(x, "career19_detail-wrapper")]
            if details and not re.search("experience", details[0], re.I):
                location = details[0]
            desc = _text(_one(card.iter("p")))
            if re.search(r"sed auctor|lorem ipsum|dolor sit amet|consectetur adipiscing", desc, re.I):
                continue
        elif slug == "aye-finance":
            if not _has(card, "rounded-[28px]") or not {"View Details", "Apply Now"}.issubset(
                {_text(x) for x in card.iter("button")}
            ):
                continue
            title = _text(_one(card.iter("h3")))
            fields = [_text(x) for x in card.iter("span")]
            if len(fields) != 3 or fields[1].lower() not in {"full-time", "part-time", "contract"}:
                continue
            location = fields[2]
            desc = html_to_text(_text(_one(card.findall("./p"))))
        elif slug == "arya-ai":
            if not _has(card, "flex-vertical-32") or not any(
                re.fullmatch(r"https://wellfound\.com/jobs/\d{5,10}-[a-z0-9-]+", a.get("href", ""))
                and _text(a).lower() == "apply now" for a in card.iter("a")
            ):
                continue
            title = _one(_text(x) for x in card.iter("h3") if _has(x, "car_h3"))
            desc = _text(card).partition("Apply now")[2].strip()
        else:
            continue
        if title and len(desc) >= 90 and not _CLOSED.search(_text(card)):
            yield dict(title=title, location=location, url=_fragment(url, title, section),
                       board_posting_id=title, description=desc[:6000])


def _flipspaces(root, url):
    if _text(root.find(".//title")) != "Flipspaces Design Labs Inc":
        return
    for a in root.findall(".//div[@id='job_table']//a"):
        path = a.get("href", "")
        m = re.fullmatch(r"/jobs/([0-9]{5,12})", path)
        if not m or _CLOSED.search(_text(a)):
            continue
        title = _one(_text(x) for x in a.iter("span") if _has(x, "name"))
        label = a.get("aria-label", "")
        if not title or not label.startswith(title + " in "):
            continue
        location = label[len(title) + 4:].strip()
        if location and any(_has(x, "job-location") for x in a.iter()):
            yield dict(title=title, url=urljoin(url, path), board_posting_id=m.group(1),
                       location=location, description_is_summary=True)


def parse(html, slug):
    return _extract(_Page(html).root, slug)


def _extract(root, slug):
    company, url = TARGETS[slug]
    if slug in {"dmart", "ey-gds"}:
        rows = _sap(root, slug, url)
    elif slug == "flipspaces":
        rows = _flipspaces(root, url)
    elif slug in {"finoit", "excellent-webworld"}:
        rows = _inline(root, slug, url)
    else:
        rows = list(_more(root, slug, url))
        counts = Counter(x["board_posting_id"].casefold() for x in rows)
        rows = [x for x in rows if counts[x["board_posting_id"].casefold()] == 1]
    results = {}
    conflicts = set()
    for row in rows:
        key = row["board_posting_id"]
        if (not 3 <= len(row["title"]) <= 220 or not row["title"].isprintable()
                or _CLOSED.search(row["title"]) or static_jobs._GENERIC.fullmatch(row["title"])):
            continue
        if key in results and results[key].title != row["title"]:
            conflicts.add(key)
        results[key] = JobPosting(source="static:" + slug, company=company, **row)
    return [job for key, job in results.items() if key not in conflicts]


# Time-bound each hourly check independently of the employer's total page count.
_PAGE_LIMITS = {"dmart": 14, "ey-gds": 5}
_DMART_QUERY = "?q=&sortColumn=referencedate&sortDirection=desc"


def _dmart_total(root, html):
    # DMart's public "More Search Results" button appends HTML tiles via GET.
    # Match the reviewed configuration but never execute scripts or accept a URL from them.
    label = _text(root.find(".//span[@id='tile-search-results-label']"))
    match = re.fullmatch(r"Showing 1 to 25 of ([0-9]{2,7}) Jobs", label)
    if not match or int(match.group(1)) <= 25:
        return 0
    button = root.find(".//button[@id='tile-more-results']")
    if (_text(button) != "More Search Results"
            or not re.search(r'apiEndpoint:\s*"tile-search-results"', html)
            or not re.search(r'searchQuery:\s*"' + re.escape(_DMART_QUERY) + '"', html)
            or not re.search(r'jobRecordsPerPage:\s*parseInt\("25"\)', html)):
        raise watch.WatchError("DMart pagination controls changed.")
    return int(match.group(1))


def _dmart_next(root, total, page):
    if not total:
        return None
    rows = [x.get("data-row-index") for x in root.iter("li") if _has(x, "job-tile")]
    stop = min(total, page * 25)
    if rows != [str(i) for i in range((page - 1) * 25 + 1, stop + 1)]:
        raise watch.WatchError("Unexpected DMart search range.")
    if stop < total:
        return "https://careers.dmartindia.com/tile-search-results/" + _DMART_QUERY + f"&startrow={stop}"
    return None


def _ey_next(root, page):
    # Follow only the employer's actual, visible link for the next 25 rows.
    query = "?q=GDS&locationsearch=India&startrow=" + str(page * 25)
    if any(a.get("href") == query and a.get("title") == f"Page {page + 1}"
           and _text(a) == str(page + 1) for a in root.iter("a")):
        return urljoin(TARGETS["ey-gds"][1], query)
    return None


async def _collect(url, slug, results):
    read = await enterprise_cards._reader(url)
    limit = _PAGE_LIMITS.get(slug, 1)
    total = 0
    rejected = set()
    for page in range(1, limit + 1):
        html = await read(url)
        root = _Page(html).root
        if slug == "dmart" and page > 1:
            url = _dmart_next(root, total, page)
        cards = _extract(root, slug)
        if not cards:
            raise watch.WatchError("No verified employer listings. The page or job format may have changed.")
        before = len(results)
        for job in cards:
            key = job.board_posting_id
            if key in results and results[key].title != job.title:
                rejected.add(key)
                results.pop(key)
            if key not in rejected:
                results[key] = job
        if len(results) <= before:
            raise watch.WatchError("Employer pagination repeated jobs or produced conflicting results.")
        if slug == "ey-gds":
            url = _ey_next(root, page)
        elif slug == "dmart" and page == 1:
            total = _dmart_total(root, html)
            url = _dmart_next(root, total, page)
        elif slug != "dmart":
            return
        if not url:
            return
    raise watch.WatchError("Public search page budget reached.")


def jobs(url, company, slug):
    if config.hosted() or TARGETS.get(slug) != (company, url):
        raise watch.WatchError("Unreviewed public employer index.")
    results = {}
    interrupted = None
    try:
        asyncio.run(asyncio.wait_for(_collect(url, slug, results), 70))
    except (watch.WatchError, httpx.HTTPError, TimeoutError, ValueError) as exc:
        if not results:
            if isinstance(exc, ValueError):
                raise watch.WatchError("Employer page layout needs review.") from exc
            raise
        interrupted = exc
    rows = static_jobs._check_details(list(results.values()), config.ROOT / "private/company-review")
    if not rows:
        raise watch.WatchError("No verified employer listings remain after checking detail availability.")
    if interrupted:
        raise extra_boards.DetailLimit("Employer pagination incomplete.", rows) from interrupted
    return rows
