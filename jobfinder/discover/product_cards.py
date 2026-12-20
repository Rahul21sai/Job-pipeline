"""Public Google Careers results and Saviant's current opening cards."""
from html.parser import HTMLParser
import re
from urllib.parse import urljoin

from .base import JobPosting

_GOOGLE = "https://www.google.com/about/careers/applications/"
_SAVIANT = "https://www.saviantconsulting.com/current-openings.aspx"
TARGETS = {
    "google-deepmind": ("DeepMind", _GOOGLE + "jobs/results/?q=Google%20DeepMind", "DeepMind"),
    "google-firebase": ("Firebase (Google)", _GOOGLE + "jobs/results/?q=Firebase", "Firebase"),
    "google-looker": ("Looker (Google)", _GOOGLE + "jobs/results/?q=Looker", "Looker"),
    "saviant": ("Saviant Consulting", _SAVIANT, ""),
}


def _clean(value):
    return " ".join(value.split())


class _Cards(HTMLParser):
    def __init__(self, company, slug, product):
        super().__init__()
        self.company, self.slug, self.product = company, slug, product
        self.rows = {}
        self.heading = self.card = self.path = ""
        self.in_heading = False
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style", "template", "noscript"):
            self.hidden += 1
        if self.hidden:
            return
        if tag == ("h3" if self.product else "h4"):
            self.heading = self.card = self.path = ""
            self.in_heading = (tag == "h3" if self.product else
                               tag == "h4" and "job-title" in (attrs.get("class") or "").split())
        if tag != "a":
            return
        path = (attrs.get("href") or "").partition("?")[0]
        if self.product and not self.in_heading:
            self.google_row(path, _clean(attrs.get("aria-label") or ""))
        elif self.in_heading and re.fullmatch(r"/current-openings/[a-z0-9-]{3,120}\.aspx", path):
            self.path = path

    def handle_data(self, text):
        if self.hidden:
            return
        if self.in_heading:
            self.heading = (self.heading + text)[:400]
        elif self.heading and len(self.card) < 1500:
            self.card += " " + text[:1500]

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template", "noscript"):
            self.hidden = max(0, self.hidden - 1)
        if self.hidden or tag != ("h3" if self.product else "h4"):
            return
        self.in_heading = False
        self.heading = _clean(self.heading)
        if not self.product and self.path and 3 <= len(self.heading) <= 150:
            ident = self.path.split("/")[-1][:-5]
            if ident == re.sub(r"[^a-z0-9]+", "-", self.heading.lower()).strip("-"):
                self.add(ident, urljoin(_SAVIANT, self.path), "")

    def google_row(self, path, label):
        match = re.fullmatch(r"jobs/results/([1-9]\d{9,20})-([a-z0-9-]{3,250})", path)
        if not match or label != "Learn more about " + self.heading or len(self.heading) > 250:
            return
        if not (re.search(rf"\b{self.product}\b", self.heading, re.I)
                and self.product.casefold() in match[2].split("-")):
            return
        employers = "(?:Google|DeepMind)" if self.product == "DeepMind" else "Google"
        listing = re.match(rf"^corporate_fare ({employers}) place (.{{2,300}}?) (?:bar_chart|\1 \|)",
                           _clean(self.card))
        if listing:
            location = re.sub(r" ; \+\d+ more", "", listing[2]).replace(" ;", ";")
            self.add(match[1], _GOOGLE + path, location)

    def add(self, ident, url, location):
        if re.search(r"\b(?:closed|expired|talent pool|no longer available)\b", self.heading, re.I):
            return
        self.rows[ident] = JobPosting(
            source="static:" + self.slug, company=self.company, title=self.heading, url=url,
            board_posting_id=ident, location=location, description_is_summary=True)


def extract(html, url, company, slug):
    if slug == "atlassian":
        return _atlassian(html, company, url)
    target = TARGETS.get(slug)
    if not target or target[:2] != (company, url):
        return []
    parser = _Cards(company, slug, target[2])
    parser.feed(html)
    parser.close()
    return list(parser.rows.values())


_ATLASSIAN = "https://www.atlassian.com/company/careers/all-jobs"


class _Gallery(HTMLParser):
    """Only two-cell employer rows with a single numeric careers detail."""
    def __init__(self):
        super().__init__()
        self.rows = {}
        self.blocked = set()
        self.cells = None
        self.open_cell = False
        self.ids = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style", "template", "noscript"):
            self.hidden += 1
        if self.hidden:
            return
        if tag == "tr":
            self.cells, self.ids, self.open_cell = [], [], False
        if self.cells is None:
            return
        if tag == "td":
            self.cells.append("")
            self.open_cell = True
        if tag == "a" and len(self.cells) == 1 and self.open_cell:
            match = re.fullmatch(r"/company/careers/details/([1-9]\d{3,9})", attrs.get("href") or "")
            if match and attrs.get("data-event-container") == "careersGallery":
                self.ids.append(match[1])

    def handle_data(self, data):
        if not self.hidden and self.open_cell and self.cells:
            self.cells[-1] += data

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template", "noscript"):
            self.hidden = max(0, self.hidden - 1)
        if self.hidden:
            return
        if tag == "td":
            self.open_cell = False
        if tag != "tr" or self.cells is None:
            return
        cells, self.cells = self.cells, None
        if len(cells) != 2 or len(self.ids) != 1:
            return
        code = self.ids[0]
        title, location = map(_clean, cells)
        if (not 3 <= len(title) <= 200 or not 2 <= len(location) <= 180
                or re.search(r"\b(?:talent pool|expired|closed|future opportunities)\b", title, re.I)):
            return
        if self.rows.setdefault(code, (title, location)) != (title, location):
            self.blocked.add(code)


def _atlassian(html, company, url):
    if (company, url) != ("Atlassian", _ATLASSIAN):
        return []
    parser = _Gallery()
    parser.feed(html)
    parser.close()
    return [JobPosting(
        source="static:atlassian", company=company, board_posting_id=code, title=title,
        url="https://www.atlassian.com/company/careers/details/" + code, location=location,
        description_is_summary=True)
        for code, (title, location) in parser.rows.items() if code not in parser.blocked]
