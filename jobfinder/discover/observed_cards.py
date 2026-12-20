"""Parse reviewed employer cards from one supplied page without following links."""
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
import re
from urllib.parse import urljoin, urlsplit
from xml.etree.ElementTree import Element, SubElement

from . import crawl_pages
from .base import JobPosting, canonical_job_url


_PAGES = {
    "https://www.wishfin.com/career-list": "Wishfin",
    "https://www.peppersquare.com/open-roles": "Pepper Square",
    "https://diceus.com/careers/": "Diceus",
    "https://www.agora.io/en/careers/": "Agora",
    "https://www.zetwerk.com/careers/": "Zetwerk",
    "https://www.scaler.com/careers": "Scaler",
}
EMPLOYERS = {urlsplit(url).hostname: name for url, name in _PAGES.items()}
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_CLOSED = re.compile(r"\b(?:closed|expired|filled|no longer available|no longer accepting|"
                     r"applications? ended|talent pool|general application|coming soon)\b", re.I)
_HIDDEN = re.compile(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", re.I)
_TITLE = re.compile(r"apply(?: now)?|careers?|open positions|view details|learn more|all jobs", re.I)


def _start(company, tag, attrs):
    classes = attrs.get("class", "").split()
    if company == "Agora":
        return tag == "li" and "data-job-id" in attrs
    if company == "Diceus":
        return tag == "li" and "vacancies-item" in classes
    if company == "Zetwerk":
        return tag == "div" and "job-listing" in classes
    prefix = {"Wishfin": "https://www.wishfin.com/career-detail/",
              "Pepper Square": "/open-roles/", "Scaler": "/careers/"}[company]
    return tag == "a" and attrs.get("href", "").startswith(prefix)


class _Cards(HTMLParser):
    """Keep only complete, visible, non-nested cards. Never join adjacent vacancies."""

    def __init__(self, company):
        super().__init__()
        self.company = company
        self.stack = []
        self.cards = []
        self.bad = False
        self.nodes = 0

    def handle_starttag(self, tag, attrs):
        self.nodes += 1
        if self.nodes > 50000 or len(self.stack) > 160 or len(self.cards) > crawl_pages._MAX_ROWS:
            raise ValueError("Employer page exceeds card parser limits")
        if tag in _VOID:
            return
        a = {key: value or "" for key, value in attrs}
        parent = self.stack[-1][1] if self.stack else None
        hidden = (self.stack and self.stack[-1][2] or tag in {"script", "style", "noscript", "template", "svg"}
                  or "hidden" in a or "disabled" in a or a.get("aria-hidden") == "true"
                  or a.get("aria-disabled") == "true" or _HIDDEN.search(a.get("style", ""))
                  or {"hidden", "disabled", "tw:sr-only"}.intersection(a.get("class", "").split()))
        node = None
        if not hidden:
            start = _start(self.company, tag, a)
            if parent is not None:
                self.bad |= start or len(a) != len(attrs)
                node = SubElement(parent, tag, a)
            elif start:
                self.bad = len(a) != len(attrs)
                node = Element(tag, a)
        self.stack.append((tag, node, bool(hidden)))

    def handle_data(self, text):
        node = self.stack[-1][1] if self.stack else None
        if node is not None:
            if len(node):
                node[-1].tail = (node[-1].tail or "") + text
            else:
                node.text = (node.text or "") + text

    def handle_endtag(self, tag):
        if not any(t == tag for t, _, _ in self.stack):
            return
        while self.stack:
            current, node, _ = self.stack.pop()
            if node is not None:
                self.bad |= current != tag
                if not self.bad and (not self.stack or self.stack[-1][1] is None):
                    self.cards.append(node)
            if current == tag:
                break


def _one(card, tag, cls=None):
    elements = [e for e in card.iter(tag) if not cls or cls in e.get("class", "").split()]
    if len(elements) != 1:
        raise ValueError("Missing or ambiguous card field")
    return elements[0]


def _text(elem):
    return " ".join(" ".join(elem.itertext()).split())


def _fields(card, company, today):
    posted = location = ""
    if _CLOSED.search(_text(card)):
        return
    if company == "Diceus":
        info = _one(card, "a", "vacancies-info")
        href = info.get("href", "")
        title = _text(_one(info, "span", "vacancies-title"))
        date = datetime.strptime(_text(_one(info, "span", "vacancies-date")), "%d/%m/%Y").date()
        # Their featured list retains older entries from prior years alongside current roles.
        if not 0 <= (today - date).days <= 30 or not re.fullmatch(r"https://diceus\.com/[a-z0-9-]+/", href):
            return
        links = [(a.get("href"), _text(a)) for a in card.iter("a") if a is not info]
        if links != [(href, "View details"), (href + "#contact-us", "Apply for this job")]:
            return
        posted = date.isoformat()
    else:
        link = _one(card, "a")
        href = link.get("href", "")
        if company == "Wishfin":
            body = _one(card, "div", "job-card")
            title, location = _text(_one(body, "h3")), _text(_one(body, "p"))
            if not re.fullmatch(r"https://www\.wishfin\.com/career-detail/[a-z0-9]+(?:-[a-z0-9]+)+-?", href):
                return
            if re.sub("[^a-z0-9]+", "-", title.lower()).strip("-") != href.rstrip("-").split("/")[-1]:
                return
        elif company == "Pepper Square":
            body = _one(card, "article")
            title = _text(_one(body, "h2"))
            meta = [_text(s) for s in body.iter("span") if "whitespace-nowrap" in s.get("class", "").split()]
            if (not re.fullmatch(r"/open-roles/[a-zA-Z0-9]+(?:-[a-z0-9]+)*", href)
                    or card.get("aria-label") != "View " + title or len(meta) != 3
                    or meta[0] not in {"Onsite", "Hybrid", "Remote"} or not meta[2].endswith(" yrs")):
                return
            location = meta[1]
        elif company == "Agora":
            key = card.get("data-job-id", "")
            title = _text(link)
            places = json.loads(card.get("data-job-locations", ""))
            if (not re.fullmatch(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", key)
                    or href != "https://ats.rippling.com/agora/jobs/" + key
                    or link.get("data-link-variant") != "card-title" or title != card.get("data-job-title")
                    or not isinstance(places, list) or not all(isinstance(p, str) and p.strip() for p in places)):
                return
            location = "; ".join(places)
        elif company == "Zetwerk":
            title, location = _text(_one(card, "h3", "job-title")), _text(_one(card, "p", "job-location"))
            if (card.get("data-department") != "Zetwerk Corporate" or location != card.get("data-location")
                    or _text(link) != "Apply Now" or not re.fullmatch(
                        r"https://zetwerk\.sensehq\.com/careers/jobs/[0-9]{5,10}", href)):
                return
        else:
            title = _text(_one(card, "h3", "opening__blocks__heading"))
            meta = [_text(p) for p in card.iter("p") if "opening__blocks__desc" in p.get("class", "").split()]
            if (not re.fullmatch(r"/careers/[a-z0-9]+(?:-[a-z0-9]+)+", href) or len(meta) != 2
                    or not re.fullmatch(r"Posted (?:today|yesterday|(?:[1-9]|[12]\d|30) days? ago)", meta[0])):
                return
            _, location, _ = meta[1].split(" - ")
        if not location:
            return
    if (3 <= len(title) <= 200 and title.isprintable() and not _TITLE.fullmatch(title)
            and len(location) <= 500 and location.isprintable()):
        return href, title, location, posted


def extract(html, url, company, slug) -> list[JobPosting]:
    if (_PAGES.get(url) != company or company not in EMPLOYERS.values()
            or not isinstance(html, str) or len(html.encode("utf8")) > crawl_pages._MAX_HTML):
        return []
    parser = _Cards(company)
    try:
        parser.feed(html)
        parser.close()
    except (ValueError, AssertionError):
        return []
    if len(parser.cards) > crawl_pages._MAX_ROWS:
        return []
    today = datetime.now(timezone.utc).date()
    found, conflict = {}, set()
    for card in parser.cards:
        try:
            fields = _fields(card, company, today)
        except (ValueError, RecursionError):
            continue
        if not fields:
            continue
        href, title, location, posted = fields
        link = urljoin(url, href)
        key = sha256(canonical_job_url(link).encode()).hexdigest()[:32]
        job = JobPosting(source="static:" + slug, company=company, title=title, url=link,
                         location=location, posted_at=posted, board_posting_id=key, description_is_summary=True)
        if found.setdefault(key, job) != job:
            conflict.add(key)
    return [job for key, job in found.items() if key not in conflict]


def eligible(rows, base):
    """A listing cannot overrule a negative check of its individual detail page."""
    from .page_feed import deadline
    from .verified_pages import _cache, _current, _rows

    if not rows:
        return []
    now = datetime.now(timezone.utc)
    latest = _cache(base)
    verdicts = base / "detail-verdicts.jsonl"
    urls = {row.url for row in rows}
    verdict = {v["url"]: v for v in _rows(verdicts) if v.get("url") in urls} if verdicts.is_file() else {}
    result = []
    for row in rows:
        check = latest.get(row.url, {})
        if row.url in latest and check.get("state") != "Read":
            continue
        # These two boards previously linked unavailable or restricted details.
        if row.company in {"Zetwerk", "Scaler"} and not _current(check.get("checked_at"), now.timestamp()):
            continue
        if row.url in verdict:
            detail = verdict[row.url].get("job")
            if (not isinstance(detail, dict) or detail.get("title") != row.title
                    or detail.get("company") != row.company or detail.get("url") != row.url):
                continue
            try:
                if detail.get("valid_through") and deadline(detail["valid_through"]) <= now:
                    continue
            except (ValueError, TypeError, OverflowError):
                continue
        result.append(row)
    return result
