"""Public SuccessFactors tables/tiles and employer-specific vacancy lists.

A result needs a title and an individual detail URL in the same listing.
Selectors are specific to the reviewed hosts, including the employer name.
"""
from __future__ import annotations

from datetime import datetime
from html.parser import HTMLParser
import re
from urllib.parse import urlsplit

SAP = {
    "usjobs.altimetrik.com": "Altimetrik",
    "jobs.atos.net": "Atos",
    "careers.ey.com": "EY",
    "jobs.ltts.com": "L&T Technology Services",
    "careers.ltm.com": "LTIMindtree (LTI / Mindtree merged)",
    "careers.mastek.com": "Mastek",
    "careers-inc.nttdata.com": "NTT DATA Services",
    "careers.tatamotors.com": "Tata Motors",
    "careers.trentlimited.com": "Trent (Westside / Zudio)",
}
EMPLOYERS = {
    **SAP,
    "group.bnpparibas": "BNP Paribas",
    "www.dataart.team": "DataArt",
    "career.intellias.com": "Intellias",
    "www.movate.com": "Movate",
}
_PATHS = {
    "group.bnpparibas": r"/en/careers/job-offer/[\w-]+",
    "www.dataart.team": r"/vacancies/[a-z]{1,8}\d{4,9}",
    "career.intellias.com": r"/vacancy/[\w-]+-\d{4,10}/",
    "www.movate.com": r"/jobs/[a-z0-9-]+/",
}
_JOB = r"/job/(?:[\w.,&()+-]|%[0-9a-fA-F]{2})+/\d{5,14}(?:-[a-z]{2}_[A-Z]{2})?/"
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_CLOSED = re.compile(r"\b(?:applications? (?:are )?closed|(?:role|position|job) (?:is |has been )?"
                     r"(?:closed|filled|expired)|no longer (?:available|accepting applications))\b", re.I)


class _Cards(HTMLParser):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.path = re.compile(_PATHS.get(host, ("/ey" if host == "careers.ey.com" else "") + _JOB))
        self.stack = []
        self.rows = []
        self.row = None

    def _start_card(self, tag, classes):
        if self.host in SAP:
            return (tag == "tr" and "data-row" in classes) or (tag == "li" and "job-tile" in classes)
        if self.host == "www.dataart.team":
            return tag == "div" and "VacancyCard" in classes
        if self.host == "www.movate.com":
            return tag == "div" and "sjb-list-row" in classes
        return tag == "a" and ("card-link" if self.host == "group.bnpparibas" else "card_item") in classes

    def handle_starttag(self, tag, attrs):
        if tag in _VOID:
            return
        a = dict(attrs)
        classes = set((a.get("class") or "").split())
        is_card = self._start_card(tag, classes)
        if is_card:
            self.stack.clear()
            self.row = {"inactive": ("hidden" in a or "hidden" in classes or a.get("aria-hidden") == "true"
                                     or bool(re.search(r"display\s*:\s*none", a.get("style") or "", re.I)))}
        if self.row is None:
            return
        field = ""
        if tag == "a":
            link = a.get("href") or ""
            if link.startswith("https://" + self.host + "/"):
                link = link.removeprefix("https://" + self.host)
            if self.path.fullmatch(link) and not re.search(r"(?i)%2f|%5c|%2e|%00|%0[ad]", link):
                if self.host in SAP and "jobTitle-link" in classes:
                    field = "title"
                elif self.host == "www.dataart.team" and "VacancyCard-Link" in classes:
                    field = "title"
                elif self.host == "www.movate.com" and self.stack and self.stack[-1][0] == "h4":
                    field = "title"
                elif not is_card:
                    self.stack.append((tag, ""))
                    return
                if self.row.get("url", link) != link:
                    self.row["ambiguous"] = True
                if field == "title" and "title" in self.row:
                    field = ""
                self.row["url"] = link
        elif self.host in SAP:
            if "jobLocation" in classes or re.fullmatch(
                    r"job-\d+-desktop-section-location-value", a.get("id") or ""):
                field = "jobLocation"
            elif "jobDate" in classes:
                field = "date"
        elif self.host == "www.movate.com":
            if "job-location" in classes:
                field = "jobLocation"
        elif self.host == "group.bnpparibas":
            if tag == "h3" and "title-4" in classes:
                field = "title"
            elif "offer-location" in classes:
                field = "jobLocation"
            elif "offer-type" in classes:
                field = "employmentType"
        elif self.host == "career.intellias.com":
            if "card_title" in classes:
                field = "title"
            elif "location" in classes:
                field = "jobLocation"
        elif "VacancyCard-Cities" in classes:
            field = "cities"
        elif "VacancyCard-Text" in classes:
            field = "description"
        self.stack.append((tag, field))

    def handle_data(self, value):
        if not self.stack or not value.strip():
            return
        if _CLOSED.search(value):
            self.row["inactive"] = True
        field = self.stack[-1][1]
        if not field and len(self.stack) > 1 and self.stack[-1][0] in ("span", "strong", "em", "b"):
            field = self.stack[-2][1]
        if field == "cities":
            self.row.setdefault("jobLocation", []).append(value.strip())
        elif field == "title":
            self.row[field] = (self.row.get(field, "") + " " + value.strip()).strip()
        elif field:
            self.row.setdefault(field, value.strip())

    def handle_endtag(self, tag):
        if self.stack and self.stack[-1][0] == tag:
            self.stack.pop()
            if not self.stack:
                self._finish()
                self.row = None

    def _finish(self):
        row = self.row
        if (row["inactive"] or row.get("ambiguous") or not row.get("title")
                or _CLOSED.search(row["title"]) or not row.get("url")):
            return
        if date := row.pop("date", ""):
            try:
                row["datePosted"] = datetime.strptime(date, "%b %d, %Y").date().isoformat()
            except ValueError:
                pass
        # These boards use a final ISO country code, sometimes before a PIN.
        if self.host in SAP and (location := row.get("jobLocation")):
            row["jobLocation"] = re.sub(r"(^|, )IN(?=, \d{6}$|$)", r"\1India", location)
        self.rows.append(row)


def records(html, url, company):
    host = urlsplit(url).hostname
    if not company or EMPLOYERS.get(host) != company:
        return []
    parser = _Cards(host)
    parser.feed(html)
    parser.close()
    return parser.rows
