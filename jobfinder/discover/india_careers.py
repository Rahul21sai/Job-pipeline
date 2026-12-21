"""Small first-party listings with distinct public application or job links."""
from __future__ import annotations

import asyncio
import re
from urllib.parse import parse_qs, quote, urljoin, urlsplit

from .. import config, watch
from . import enterprise_cards, extra_boards
from .base import JobPosting
from .reviewed_careers import _INACTIVE, _Page, _text

TARGETS = {
    "motherson-sap": ("Motherson Technology", "https://www.mothersontechnology.com/sap/"),
    "motherson-embedded": ("Motherson Technology", "https://www.mothersontechnology.com/embedded-engineering-hiring/"),
    "motherson-it": ("Motherson Technology", "https://www.mothersontechnology.com/it-services-hiring/"),
    "policybazaar": ("PolicyBazaar", "https://www.policybazaar.com/careers/"),
    "motherson-mechanical": ("Motherson Technology", "https://www.mothersontechnology.com/mechanical-hiring/"),
    "indifi": ("Indifi", "https://www.indifi.com/careers"),
    "invideo": ("InVideo", "https://careers.invideo.io/"),
    "kreditbee-nurture": ("KreditBee", "https://www.kreditbee.in/careers/nurture"),
}


def _posting(slug, key, title, location, url, summary=""):
    return JobPosting(source="static:" + slug, company=TARGETS[slug][0], title=title,
                      location=location, url=url, board_posting_id=key,
                      description=summary, description_is_summary=True)


def _indifi(root):
    if "careers at indifi" not in _text(root.find(".//title")).lower():
        return []
    rows = {}
    for card in root.iter("div"):
        if "panel-default" not in card.get("class", "").split() or _INACTIVE.search(_text(card)):
            continue
        header = card.find(".//h3")
        if header is None:
            continue
        title = (header.text or "").strip()
        place = _text(header.find("span"))
        links = [a.get("href", "") for a in card.iter("a") if _text(a).lower() == "apply now"]
        if not 3 <= len(title) <= 150 or not place or len(links) != 1:
            continue
        link = links[0]
        if not link.startswith("https://app.hrone.cloud/apply-job?") or "#" in link:
            continue
        fields = parse_qs(urlsplit(link).query, keep_blank_values=True)
        if (fields.get("dc") != ["indifi"] or fields.get("fm") != ["CR"]
                or not all(len(fields.get(k, [])) == 1 and fields[k][0] for k in ("appId", "rqt", "cc", "pid"))):
            continue
        key = fields["pid"][0]
        place = re.sub(r"Gurgram|Gurgaon", "Gurugram", place).replace(",India", ", India")
        # A shared form cannot identify which requisition it belongs to.
        row = _posting("indifi", key, title, place, link, _text(card.find(".//p"))[:650])
        rows[key] = row if key not in rows or row == rows[key] else None
    return [r for r in rows.values() if r]


def _nurture(root):
    # This is a paid training placement. Full-time conversion is conditional.
    text = _text(root)
    if (_text(root.find(".//title")) != "KreditBee Nurture" or _INACTIVE.search(text)
            or "KreditBee Nurture · Software engineering · Bengaluru · 2027" not in text
            or "monthly stipend" not in text or "Apply to Nurture 2027" not in text
            or not any(b.get("type") == "submit" and "disabled" not in b.attrib
                       and _text(b) == "Submit application" for b in root.iter("button"))):
        return []
    return [_posting("kreditbee-nurture", "nurture-2027", "Software Engineering Graduate Program – Nurture 2027",
                     "Bengaluru, India", TARGETS["kreditbee-nurture"][1],
                     "Six-month paid graduate program. A full-time offer depends on performance.")]


async def _invideo(root, read):
    if "invideo careers" not in _text(root.find(".//title")).lower():
        return []
    links = {}
    for a in root.iter("a"):
        path = a.get("href", "")
        title = _text(a.find(".//p"))
        if (re.fullmatch(r"/roles/[a-z0-9-]{2,120}", path)
                and 3 <= len(title) <= 150 and not _INACTIVE.search(_text(a))):
            links[path] = title
    rows = []
    for path, title in list(links.items())[:12]:
        link = urljoin(TARGETS["invideo"][1], path)
        detail = _Page(await read(link)).root
        if (_text(detail.find(".//h1")) != title or _INACTIVE.search(_text(detail))
                or not any(a.get("href") == "/login" and _text(a).startswith("Apply with your agent")
                           for a in detail.iter("a"))):
            continue
        parts = _text(detail.find(".//p")).split(" · ")
        if len(parts) >= 3 and parts[1]:
            rows.append(_posting("invideo", path.split("/")[-1], title, parts[1], link))
    if len(links) > 12:
        raise extra_boards.DetailLimit("Reached InVideo detail limit.", rows)
    return rows


def _inline(root, slug):
    """Require a real role description and a matching application form choice."""
    brand = "Policybazaar" if slug == "policybazaar" else "Motherson Technology Services"
    if brand.lower() not in _text(root.find(".//title")).lower():
        return []

    def normalize(s):
        return re.sub("[^a-z0-9]", "", s.lower())

    choices = {normalize(_text(o)) for o in root.findall(".//form//select/option")
               if "disabled" not in o.attrib}
    results = {}
    selector = (".//ul[@class='ijp']/li" if slug == "policybazaar"
                else ".//div[@class='elementor-accordion-item']")
    for card in root.findall(selector):
        text = _text(card)
        if _INACTIVE.search(text):
            continue
        if slug == "policybazaar":
            if ("Role:" not in text or "Eligibility:" not in text
                    or _text(card.find(".//span[@class='applynow']/a")).lower() != "apply now"):
                continue
            title = _text(card.find(".//p[@class='heading']"))
            location = ""
        else:
            match = re.match(r"^(.{3,140}?) Openings?\s*-\s*(\d+)\b", text)
            place = re.search(r"\bLocations?\s*:\s*(.{2,72}?) Apply Now$", text)
            # The SAP board uses concise skill and experience clauses, even on full listings.
            if slug == "motherson-sap":
                detailed = re.search(r"Skills\s*:\s*.{12,}? Experiences?\s*:\s*\d", text)
            else:
                detailed = len(text) >= 160
            if (not match or not int(match[2]) or not place or not detailed
                    or card.find(".//a[@href='#apply']") is None):
                continue
            title, location = match[1], place[1]
        key = normalize(title)
        if not key or key not in choices:
            continue
        link = TARGETS[slug][1] + "#:~:text=" + quote(title, safe="").replace("-", "%2D")
        row = _posting(slug, key, title, location, link, text[:650])
        results[key] = row if key not in results or row == results[key] else None
    return [r for r in results.values() if r]


async def _check(url, slug):
    read = await enterprise_cards._reader(url)
    root = _Page(await read(url)).root
    if slug == "invideo":
        rows = await _invideo(root, read)
    elif slug == "policybazaar" or slug.startswith("motherson-"):
        rows = _inline(root, slug)
    else:
        rows = _indifi(root) if slug == "indifi" else _nurture(root)
    if not rows:
        raise watch.WatchError("No verified current role on the employer page.")
    return rows


def jobs(url, company, slug):
    if config.hosted() or TARGETS.get(slug) != (company, url):
        raise watch.WatchError("Unapproved career page.")
    from .static_jobs import _check_details

    base = config.ROOT / "private/company-review"
    try:
        rows = asyncio.run(asyncio.wait_for(_check(url, slug), 85))
    except extra_boards.DetailLimit as exc:
        raise extra_boards.DetailLimit(str(exc), _check_details(exc.postings, base)) from exc
    return _check_details(rows, base)
