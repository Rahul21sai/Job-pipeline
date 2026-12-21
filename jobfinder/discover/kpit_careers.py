"""KPIT's public job cards. Read the index only and preserve TalentOjo hash routes."""
from __future__ import annotations

import asyncio
from html.parser import HTMLParser
import re

from .. import config, watch
from . import enterprise_cards
from .base import JobPosting

TARGETS = {"kpit-tech": ("KPIT Technologies", "https://www.kpit.com/job-listing/")}
_LINK = re.compile(r"https://talentojo\.kpit\.com/tojo/app/job-apply/#/Career%20Portal/([1-9][0-9]{3,10})")
_CLOSED = re.compile(r"\b(?:closed|expired|filled|cancelled|unavailable|no longer|not accepting|"
                     r"talent pool|register interest|general application|future opportunities)\b", re.I)
_FIELDS = {"job-loaction": "location", "job-time": "employment", "job-exp": "experience"}


class _Cards(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.records = []

    def handle_starttag(self, tag, attrs):
        attributes = {k: v or "" for k, v in attrs}
        classes = set(attributes.get("class", "").split())
        _, section, card, field = self.stack[-1] if self.stack else ("", "", None, None)
        if len(self.stack) > 180:
            raise ValueError("Excessive KPIT markup nesting.")
        if (section == "skip" or tag in ("script", "style", "template", "noscript", "svg")
                or "hidden" in attributes or "disabled" in attributes or "inert" in attributes
                or any(attributes.get(k, "").lower() == "true" for k in ("aria-hidden", "aria-disabled"))
                or classes & {"hidden", "disabled", "d-none", "invisible"}
                or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", attributes.get("style", ""), re.I)):
            section, card, field = "skip", None, None
        elif tag == "div" and "job-list-div" in classes:
            section = "list"
        elif section == "list" and tag == "div" and "job-div" in classes:
            section = "container"
        elif tag == "div" and {"search_job_box", "grid_view_search"} <= classes:
            if card is not None:
                card["invalid"] = True
            if section == "container":
                section, card = "box", {"text": [], "urls": []}
                self.records.append(card)
            else:
                section, card, field = "skip", None, None
        elif card is not None:
            name = ""
            if tag == "div" and "search_left_data" in classes:
                section = "info"
            elif tag == "div" and "search_data_right_btn" in classes:
                section = "apply"
            elif section == "info" and tag == "h3":
                name = "title"
            elif section == "info" and tag == "span":
                name = next((_FIELDS[c] for c in _FIELDS if c in classes), "")
            elif tag == "p" and "skills-txt" in classes:
                name = "skills"
            elif tag == "a":
                if (section != "apply" or attributes.get("id") != "apply-job-kpit"
                        or not {"job-apply", "talentojo-button"} <= classes or len(attributes) != len(attrs)):
                    card["invalid"] = True
                card["urls"].append(attributes.get("href", ""))
                name = "action"
            if name:
                if name in card:
                    card["invalid"] = True
                field = card[name] = []
        if tag not in enterprise_cards._VOID:
            self.stack.append((tag, section, card, field))

    def handle_data(self, raw):
        if self.stack and raw.strip():
            _, _, card, field = self.stack[-1]
            if card is not None:
                card["text"].append(raw)
                if field is not None:
                    field.append(raw)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                if self.stack[i][2] is not None and (i == 0 or self.stack[i-1][2] is None):
                    self.stack[i][2]["complete"] = True
                del self.stack[i:]
                break


def extract(html, url, company, slug):
    if TARGETS.get(slug) != (company, url):
        return []
    parser = _Cards()
    parser.feed(html)
    parser.close()
    accepted, invalid = {}, set()
    for record in parser.records:
        links = record["urls"]
        ids = [match[1] for link in links if (match := _LINK.fullmatch(link))]
        if not ids:
            continue
        fields = {k: " ".join(" ".join(v).split()) for k, v in record.items() if isinstance(v, list)}
        title, location = fields.get("title", ""), fields.get("location", "")
        if (len(links) != 1 or record.get("invalid") or not record.get("complete")
                or not 3 <= len(title) <= 180 or not 2 <= len(location) <= 160
                or fields.get("action") != "Apply" or _CLOSED.search(fields["text"])):
            invalid.update(ids)
            continue
        ident = ids[0]
        summary = "\n".join(filter(None, (fields.get("experience"), fields.get("skills"))))
        job = JobPosting(source="static:" + slug, company=company, board_posting_id=ident, title=title,
                         location=re.sub(r",\s*", ", ", location), url=links[0], description=summary,
                         description_is_summary=True, employment_type=fields.get("employment", ""))
        if accepted.setdefault(ident, job) != job:
            invalid.add(ident)
    return [item for ident, item in accepted.items() if ident not in invalid]


async def _collect(url, company, slug):
    read = await enterprise_cards._reader(url)
    jobs = extract(await read(url), url, company, slug)
    if not jobs:
        raise watch.WatchError("No verified KPIT job cards.")
    return jobs


def jobs(url, company, slug):
    if config.hosted() or TARGETS.get(slug) != (company, url):
        raise watch.WatchError("Unapproved KPIT careers source.")
    return asyncio.run(asyncio.wait_for(_collect(url, company, slug), timeout=40))
