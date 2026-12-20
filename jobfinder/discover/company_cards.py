"""Reviewed public company indexes with explicit, role-specific links."""
from html.parser import HTMLParser
import re

from .base import JobPosting

TARGETS = {
    "hike": ("Hike", "https://careers.hikeapp.com/jobs"),
    "aufait": ("Aufait Technologies", "https://aufaittechnologies.com/careers/"),
}


class _Cards(HTMLParser):
    def __init__(self, slug):
        super().__init__()
        self.slug = slug
        self.frames = []
        self.current = None
        self.rows = {}
        self.conflicts = set()

    def handle_starttag(self, tag, attrs):
        if tag in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
                   "param", "source", "track", "wbr"}:
            return
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        field = self.frames[-1][1] if self.frames else None
        href = a.get("href") or ""
        if (field == "skip" or tag in ("script", "style", "template", "noscript", "svg")
                or "hidden" in a or a.get("aria-hidden") == "true"):
            field = "skip"
        elif self.current is None:
            if self.slug == "aufait" and tag == "a" and "lifecycle-card" in classes:
                match = re.fullmatch(r"https://aufaittechnologies\.com/job/([a-z0-9-]{3,120})/", href)
                if match:
                    self.begin(match[1], href)
            if self.slug == "hike" and tag == "div" and "public-job-card" in classes:
                self.begin("", "")
        elif self.slug == "aufait":
            if tag == "h4" and "card-title-text" in classes:
                field = "title"
            elif tag == "p" and "card-desc-text" in classes:
                field = "location"
        elif tag == "a":
            match = re.fullmatch(r"/jobs/(JOB-[A-Z0-9]{8})", href)
            if match and not self.current["url"]:
                self.current["id"] = match[1]
                self.current["url"] = "https://careers.hikeapp.com" + href
                field = "title"
            elif self.current["id"] and href == "/jobs/" + self.current["id"] + "/apply":
                field = "apply"
        elif tag == "div" and "meta" in classes:
            field = "meta"
        elif tag == "span" and field == "meta" and "meta-dot" not in classes:
            field = "location"
            self.current["location"] = ""
        self.frames.append((tag, field))

    def begin(self, ident, url):
        self.current = dict(depth=len(self.frames), id=ident, url=url, title="", location="", apply="")

    def handle_data(self, data):
        if self.current and self.frames and self.frames[-1][1] in ("title", "location", "apply"):
            self.current[self.frames[-1][1]] += data

    def handle_endtag(self, tag):
        for i in range(len(self.frames)-1, -1, -1):
            if self.frames[i][0] == tag:
                del self.frames[i:]
                break
        if self.current is None or len(self.frames) > self.current["depth"]:
            return
        row, self.current = self.current, None
        title = " ".join(row["title"].split())
        location = " ".join(row["location"].split())
        if self.slug == "aufait":
            location = re.sub(r" - (?:Full|Part) time$", "", location, flags=re.I)
        elif row["apply"].strip() != "Apply" or location != "India":
            return
        key = row["id"]
        if (not key or not 3 <= len(title) <= 180 or not 2 <= len(location) <= 140
                or re.search(r"\b(?:expired|closed|talent pool|no longer available)\b", title, re.I)):
            return
        job = JobPosting(source="static:" + self.slug, company=TARGETS[self.slug][0], title=title,
                         url=row["url"], board_posting_id=key, location=location, description_is_summary=True)
        if self.rows.setdefault(key, job) != job:
            self.conflicts.add(key)


def extract(html, url, company, slug):
    if TARGETS.get(slug) != (company, url):
        return []
    parser = _Cards(slug)
    parser.feed(html)
    parser.close()
    return [job for key, job in parser.rows.items() if key not in parser.conflicts]
