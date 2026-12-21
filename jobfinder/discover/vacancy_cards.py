"""Reviewed employer indexes with vacancy-level links or inline application cards.

Text fragments go to the employer's visible role, never to an application form.
A browser can ignore the text directive, so the dashboard identifies these links.
"""
from __future__ import annotations

import asyncio
from collections import Counter
from datetime import date, datetime, timezone
import json
import re
from types import SimpleNamespace
from urllib.parse import parse_qs, quote, urlsplit

import httpx

from .. import config, watch
from . import enterprise_cards
from .base import JobPosting
from .reviewed_careers import _INACTIVE, _Page, _text

TARGETS = {
    "tcs": ("Tata Consultancy Services", "https://www.tcs.com/careers/peru"),
    "hyperverge": ("HyperVerge", "https://hyperverge.co/careers/"),
    "zetwerk": ("Zetwerk", "https://www.zetwerk.com/careers/"),
    "pepperfry": ("Pepperfry", "https://www.pepperfry.com/pages/careers.html"),
    "bluepi": ("BluePi Consulting", "https://www.bluepiit.com/careers/open-roles"),
    "sourcefuse": ("SourceFuse", "https://www.sourcefuse.com/careers/?location=India"),
    "sourcefuse-uk": ("SourceFuse", "https://www.sourcefuse.com/careers/?location=UK"),
    "appinventiv": ("AppInventiv", "https://appinventiv.com/career/"),
    "brainvire": ("Brainvire Infotech", "https://www.brainvire.com/careers/"),
    "trucksuvidha": ("TruckSuvidha", "https://trucksuvidha.com/Career.aspx"),
    "weboccult": ("WebOccult Technologies", "https://weboccult.com/career/"),
    "fyllo": ("Fyllo", "https://www.fyllo.in/careers"),
    "pixelcrayons": ("PixelCrayons", "https://www.pixelcrayons.com/company/careers/"),
    "zerodha": ("Zerodha", "https://careers.zerodha.com/"),
    "cashkaro": ("Cashkaro", "https://cashkaro.com/page/careers"),
    "easemytrip": ("EaseMyTrip", "https://www.easemytrip.com/careernew.html"),
}
_ZETWERK = re.compile(r"https://zetwerk\.sensehq\.com/careers/jobs/([1-9]\d{3,8})")
_PEPPERFRY = re.compile(r"https://trendsys\.darwinbox\.in/ms/candidate/careers/(a[0-9a-f]{13})")
_CLOSED = re.compile(r"\b(no longer accepting|closed|filled|expired|inactive|apply later|"
                     r"no (?:current )?(?:vacancies|openings)|talent pool)\b", re.I)


def _nodes(root, tag, cls):
    return [x for x in root.iter(tag) if cls in x.get("class", "").split()]


def _field(root, tag, cls):
    nodes = _nodes(root, tag, cls)
    return _text(nodes[0]) if len(nodes) == 1 else ""


def _job(slug, title, place, *, key="", link="", anchor="", posted=""):
    company, page = TARGETS[slug]
    title = " ".join(title.split())
    if (not 3 <= len(title) <= 150 or _CLOSED.search(title) or _INACTIVE.search(title)
            or not re.search(r"[A-Za-z]", title) or len(place) > 300):
        return None
    if not link:
        directive = quote(title, safe="").replace("-", "%2D")
        link = page + "#" + anchor + ":~:text=" + directive
    return JobPosting(source="static:" + slug, company=company, board_posting_id=key or title,
                      title=title, url=link, location=place, posted_at=posted, description_is_summary=True)


def _direct(root, slug):
    if slug == "zetwerk":
        # Sister companies use the same tenant. Only reviewed business units qualify.
        for card in _nodes(root, "div", "job-listing"):
            if card.get("data-department") not in {
                "Zetwerk Corporate", "Energy Transition", "Energy & Resources",
                "General Fabrication Business", "North America Business",
            }:
                continue
            title = _field(card, "h3", "job-title")
            location = _field(card, "p", "job-location")
            if location and location == card.get("data-location"):
                yield from _linked(card, slug, title, location, "Apply Now", _ZETWERK)
    if slug == "pepperfry":
        for card in _nodes(root, "div", "crpg-opn-listitem"):
            title = _field(card, "span", "crpg-opn-listitem-ttl")
            location = _field(card, "span", "crpg-opn-listitem-location")
            if title and location:
                yield from _linked(card, slug, title, location, "View Job Description", _PEPPERFRY)


def _linked(card, slug, title, place, action, pattern):
    links = [a.get("href", "") for a in card.iter("a") if _text(a) == action]
    if len(links) == 1 and (match := pattern.fullmatch(links[0])) and not _CLOSED.search(_text(card)):
        yield _job(slug, title, place, link=links[0], key=match[1])


def _featured(root, slug):
    # Read the employer's own cards. Only the human visitor follows these links.
    if slug == "tcs":
        if _text(root.find(".//title")) != "TCS Peru Careers":
            return
        for section in root.findall(".//div[@data-dl-title='Featured Jobs']"):
            for a in section.findall(".//div[@role='listitem']/a"):
                raw = a.get("href", "").removesuffix("%20")
                if "industry-links" in a.get("class", "").split():
                    yield _external(slug, raw, _text(a), "Peru")
        return
    if _text(root.find(".//title")) != "HyperVerge Career Opportunity":
        return
    # The same role can occur in several department tabs on this page.
    seen = set()
    for card in _nodes(root, "div", "job-col"):
        title = _field(card, "p", "job-title")
        locations = [_text(s) for s in card.findall("./div/div/p/span")]
        anchors = [a for a in card.iter("a") if _text(a) == "Apply Now"]
        if not title or len(anchors) != 1 or len(locations) != 2 or not all(locations):
            continue
        href = anchors[0].get("href", "").partition("?")[0]
        record = (title, locations[0], href)
        if record in seen:
            continue
        seen.add(record)
        if re.fullmatch(r"https://docs\.google\.com/forms/d/e/[A-Za-z0-9_-]{30,100}/viewform", href):
            yield _job(slug, title, locations[0])
        else:
            yield _external(slug, href, title, locations[0])


def _external(slug, href, title, location):
    match = re.fullmatch(r"https://www\.linkedin\.com/jobs/view/(\d{9,12})/?", href)
    if match:
        return _job(slug, title, location, key=match[1], link=href)


def _bluepi(root, slug):
    for box in _nodes(root, "details", "role"):
        anchor = box.get("id", "")
        summary = box.find("summary")
        if summary is None or not re.fullmatch(r"[a-z][a-z0-9-]{1,60}", anchor):
            continue
        if (re.fullmatch(r"Open · [1-9]\d* positions?", _field(summary, "span", "status"))
                and _field(summary, "p", "role-summary")
                and any(_text(a) == "Apply for this role" and
                        a.get("href", "").startswith(("mailto:", "/cdn-cgi/l/email-protection#"))
                        for a in box.iter("a"))):
            yield _job(slug, _text(summary.find(".//h3")), "", key=anchor, anchor=anchor)


def _sourcefuse(root, slug):
    for item in _nodes(root, "div", "sf-jobs__item"):
        title = _field(item, "span", "sf-jobs__title-text")
        meta = [_text(e) for e in _nodes(item, "span", "sf-jobs__meta-text")]
        if not title or not meta or not any(re.search(r"\b[1-9]\d* positions?\b", s, re.I) for s in meta):
            continue
        if any(btn.get("data-job-title") == title and _text(btn) == "Apply Now"
               for btn in _nodes(item, "button", "sf-jobs__apply")):
            yield _job(slug, title, meta[0])


class _ModalPage(_Page):
    """A named Bootstrap dialog starts collapsed. Its visible trigger is checked separately."""

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        key = data.get("data-job-id") or ""
        if (tag == "div" and data.get("role") == "dialog" and re.fullmatch(r"\d+", key)
                and data.get("id") == "JobModal" + key):
            attrs = [(k, v) for k, v in attrs if k != "aria-hidden"]
        super().handle_starttag(tag, attrs)


def _appinventiv(root, slug):
    dialogs = {i.get("id"): i for i in _nodes(root, "div", "job_modal")}
    for item in _nodes(root, "li", "jobpos"):
        key = item.get("data-id", "")
        target = "#JobModal" + key
        dialog = dialogs.get(target[1:])
        if (not re.fullmatch(r"\d+", key) or dialog is None or dialog.get("data-job-id") != key
                or not any(a.get("data-target") == target for a in item.iter("a"))):
            continue
        title, location = _field(item, "span", "pos-name"), _field(item, "span", "location")
        for apply in _nodes(dialog, "div", "careersubmit"):
            if (apply.get("data-job-id") == key and " ".join(apply.get("data-text", "").split()) == title
                    and _text(apply.find("button")) == "Apply Now" and location):
                yield _job(slug, title, location, key=key)
                break


def _brainvire(root, slug):
    today = datetime.now(timezone.utc).date()
    dates = {}
    for script in root.iter("script"):
        try:
            raw = json.loads(script.text or "")
        except ValueError:
            continue
        for job in raw.get("@graph", []) if isinstance(raw, dict) else []:
            if not isinstance(job, dict) or job.get("@type") != "JobPosting":
                continue
            try:
                start = date.fromisoformat(job["datePosted"][:10])
                end = date.fromisoformat(job["validThrough"][:10]) if job.get("validThrough") else today
                if start <= today <= end and "brainvire" in job["hiringOrganization"]["name"].lower():
                    dates[job["title"]] = start.isoformat()
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
    for box in _nodes(root, "div", "role"):
        h = box.find(".//h3")
        title = (h.text or "").strip() if h is not None else ""
        info = {(x.text or "").strip(): _text(x.find("b")) for x in box.iter("span")}
        if (title in dates and info.get("Location") and re.fullmatch("[1-9][0-9]*", info.get("Openings", ""))
                and any(a.get("data-ms") == "Application: " + title and _text(a).lower() == "apply now"
                        for a in box.iter("a"))):
            yield _job(slug, title, info["Location"], posted=dates[title])


def _truck(root, slug):
    for card in _nodes(root, "div", "Profile"):
        fields = _nodes(card, "div", "location")
        btn = card.find(".//a")
        if (len(fields) == 2 and re.fullmatch(r"[1-9]\d*", _text(fields[0]))
                and _text(fields[1]) and btn is not None and _text(btn) == "Apply Now"
                and re.fullmatch(r"cphContent_rptJobOpening_lnk\w+_\d+", btn.get("id", ""))
                and btn.get("href", "").startswith("javascript:__doPostBack(")):
            yield _job(slug, _text(card.find(".//h2")), _text(fields[1]))


def _weboccult(root, slug):
    for box in _nodes(root, "div", "opening-box"):
        title = _text(box.find(".//h3"))
        place = next((_text(s)[10:] for s in box.iter("span") if _text(s).startswith("Location: ")), "")
        button = box.find(".//button")
        if (title and place and re.search(r"Number of Vacancies: [1-9]\d*\b", _text(box))
                and button is not None and _text(button) == "Apply Now"
                and button.get("onclick", "").endswith("= '" + title + "';")
                and len(_field(box, "div", "opening-desc")) >= 60):
            yield _job(slug, title, place)


def _fyllo(root, slug):
    for box in root.iter("div"):
        key = box.get("id", "")
        if not re.fullmatch(r"job-[-a-z0-9]{3,90}", key):
            continue
        spans = list(box.iter("span"))
        if (spans and len(_text(box.find(".//p"))) > 40 and
                {"Share Job", "Apply Now"} <= {_text(b) for b in box.iter("button")}):
            yield _job(slug, _text(box.find(".//h3")), _text(spans[0]), key=key, anchor=key)


def _pixel(root, slug):
    for li in root.iter("li"):
        title = _text(li.find(".//h3"))
        fields = _text(li.find(".//p")).split(" · ")
        if not title or len(fields) != 3 or not fields[1]:
            continue
        for a in li.iter("a"):
            uri = urlsplit(a.get("href", ""))
            if (uri.scheme == "mailto" and uri.path.endswith("@pixelcrayons.com")
                    and _text(a) == "Apply for this role"
                    and parse_qs(uri.query).get("subject") == ["Application: " + title]):
                yield _job(slug, title, fields[1])


def _cashkaro(root, slug):
    for box in _nodes(root, "div", "jcard"):
        title = _field(box, "div", "jcard-title")
        meta = next(iter(_nodes(box, "div", "jcard-meta")), None)
        places = [_text(e) for e in meta.iter("span")] if meta is not None else []
        place = next((s for s in places if s.lower() == box.get("data-loc")), "")
        if (len(places) >= 3 and place and "bankkaro" not in title.lower()
                and len(_field(box, "div", "jcard-body")) > 130
                and any(a.get("href", "").startswith("https://forms.office.com/r/") and
                        _text(a).startswith("Apply Now") for a in _nodes(box, "a", "btn-apply"))):
            yield _job(slug, title, place)


def _easemytrip(root, slug):
    for section in _nodes(root, "div", "toggle"):
        title = _field(section, "span", "title-name")
        if (title and "Job Description:" in _text(section) and len(_text(section)) > 155
                and any(a.get("onclick") == "OpenPopup('" + title + "')" and _text(a) == "Apply Now"
                        for a in section.iter("a"))):
            yield _job(slug, title, "")


def _zerodha(response, slug):
    if not isinstance(response, dict) or response.get("success") is not True:
        return
    items = response.get("data")
    if not isinstance(items, list) or response.get("count") != len(items):
        return
    for row in items:
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str)
                                                for k in ("job_title", "name", "location", "description")):
            continue
        key, title = row["name"], row["job_title"].strip()
        if (not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)+", key) or not row["location"].strip()
                or "peakst8" in (title + row["description"]).lower() or len(row["description"]) < 100
                or _INACTIVE.search(row["description"]) or _CLOSED.search(title)):
            continue
        yield _job(slug, title, row["location"], key=key)


_PARSERS = {
    "tcs": _featured, "hyperverge": _featured,
    "zetwerk": _direct, "pepperfry": _direct, "bluepi": _bluepi, "sourcefuse": _sourcefuse,
    "appinventiv": _appinventiv, "brainvire": _brainvire, "trucksuvidha": _truck,
    "weboccult": _weboccult, "fyllo": _fyllo, "pixelcrayons": _pixel, "zerodha": _zerodha,
    "cashkaro": _cashkaro, "easemytrip": _easemytrip,
}


def extract(payload, slug):
    name = slug.partition("-")[0]
    if name == "zerodha":
        root = payload
    else:
        root = (_ModalPage if name == "appinventiv" else _Page)(payload).root
        if name not in _text(root.find(".//title")).lower().replace(" ", ""):
            return []
    items = [j for j in _PARSERS[name](root, slug) if j]
    # Don't guess which location or posting to use for an ambiguous link.
    ids = Counter(j.board_posting_id for j in items)
    urls = Counter(j.url for j in items)
    return [j for j in items if ids[j.board_posting_id] == urls[j.url] == 1]


async def _read(slug, url):
    if slug != "zerodha":
        read = await enterprise_cards._reader(url)
        return await read(url)
    from .. import crawl_browser as cb

    endpoint = url + "api/jobs"
    host = cb._host(endpoint)
    async with httpx.AsyncClient(timeout=8, trust_env=False, follow_redirects=False) as client:
        assets = cb._Assets(client, host, await cb._address(host))
        await assets.prepare(endpoint)
        body, _ = await assets.resource(SimpleNamespace(resource_type="fetch", url=endpoint, method="GET"))
        return json.loads(body)


def jobs(url, company, slug):
    if config.hosted() or TARGETS.get(slug) != (company, url):
        raise watch.WatchError("Unapproved career page.")
    from .static_jobs import _check_details

    result = extract(asyncio.run(asyncio.wait_for(_read(slug, url), 55)), slug)
    if not result:
        raise watch.WatchError("No current vacancy cards could be verified on the employer page.")
    return _check_details(result, config.ROOT / "private/company-review")
