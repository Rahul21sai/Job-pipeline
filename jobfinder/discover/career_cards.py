"""Talview publishes shareable job dialogs inside its careers page."""
from __future__ import annotations

from hashlib import sha256
from html.parser import HTMLParser
import re

from .base import JobPosting, canonical_job_url

_PAGE = "https://careers.talview.com/"
_ROLE = re.compile(r"\?role=([a-z0-9]+(?:-[a-z0-9]+)+)")
_CLOSED = re.compile(r"\b(?:position|job|role) (?:is |has been )?(?:closed|filled|expired)|"
                     r"\bno longer (?:available|accepting applications)|applications (?:have )?closed", re.I)


def _text(parts):
    return " ".join(" ".join(parts).split())


class _Talview(HTMLParser):
    """Join role links to their own dialog, heading, metadata and application control."""

    def __init__(self):
        super().__init__()
        self.links = {}
        self.panels = {}
        self.ambiguous = set()
        self.current = None
        self.skip = ""
        self.field = ""
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        if tag in {"script", "style", "noscript", "template", "svg"}:
            self.skip = tag
            return
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "dialog":
            key = attrs.get("id") or ""
            if self.current is not None:
                self.ambiguous.add(self.current["key"])
                self.ambiguous.add(key)
            self.current = dict(key=key, title=[], meta=[], body=[], actions=[])
            self.field = ""
            return
        if tag == "a" and "hidden" not in attrs and attrs.get("aria-disabled") != "true":
            href = attrs.get("href") or ""
            title, step = attrs.get("data-role"), attrs.get("data-step")
            if not title or len(title) > 200 or not re.fullmatch(r"[0-9]{1,12}", step or ""):
                return
            if self.current is None and "view" in classes and len(href) < 200:
                match = _ROLE.fullmatch(href)
                if match:
                    key = match[1]
                    if self.links.setdefault(key, (title, step)) != (title, step):
                        self.ambiguous.add(key)
            elif (self.current and "apply" in classes and "disabled" not in attrs and
                  href == f"https://cx.talview.com/public-assessment?step_id={step}&tid=288"):
                self.current["actions"].append((title, step))
        if self.current is None:
            return
        if self.field:
            if tag == self.field:
                self.depth += 1
            if self.field == "ul" and tag == "li":
                self.current["meta"].append([])
        elif ((tag == "h2" and attrs.get("id") == self.current["key"] + "-title")
              or (tag == "ul" and "jd-meta" in classes)
              or (tag == "div" and "jd-body" in classes)):
            self.field, self.depth = tag, 1

    def handle_data(self, data):
        if self.current is None or self.skip or not self.field:
            return
        if self.field == "ul":
            if self.current["meta"]:
                self.current["meta"][-1].append(data)
        else:
            self.current["title" if self.field == "h2" else "body"].append(data)

    def handle_endtag(self, tag):
        if self.skip:
            if self.skip == tag:
                self.skip = ""
            return
        if self.current is None:
            return
        if tag == self.field:
            self.depth -= 1
            if not self.depth:
                self.field = ""
        if tag == "dialog":
            key = self.current["key"]
            if key in self.panels or self.field:
                self.ambiguous.add(key)
            self.panels[key] = self.current
            self.current = None
            self.field = ""


def extract(html, url, company, slug) -> list[JobPosting]:
    """Use the public role URL. Do not follow or publish the assessment link."""
    if company != "Talview" or url != _PAGE or not isinstance(html, str) or len(html) > 2_097_152:
        return []
    page = _Talview()
    page.feed(html)
    page.close()
    jobs = []
    for key, (title, step) in page.links.items():
        panel = page.panels.get(key)
        if not panel or key in page.ambiguous or panel["actions"] != [(title, step)]:
            continue
        if _text(panel["title"]) != title or not title.isprintable() or len(title) < 3:
            continue
        body = _text(panel["body"])
        if len(body) < 180 or _CLOSED.search(body):
            continue
        meta = [_text(parts) for parts in panel["meta"]]
        location = meta[1][:180] if len(meta) > 1 else ""
        employment = next((s for s in meta[2:] if re.fullmatch(
            r"(?:full[- ]time|part[- ]time|contract|(?:\d+-month )?internship)", s, re.I)), "")
        link = _PAGE + "?role=" + key
        jobs.append(JobPosting(
            source="static:" + slug, company=company, title=title, url=link, location=location,
            board_posting_id=sha256(canonical_job_url(link).encode()).hexdigest()[:32],
            description=("\n".join(filter(None, (" · ".join(meta), body))))[:12000],
            employment_type=employment,
        ))
    return jobs
