"""RSS / Atom job feeds. Many boards publish one; parsing is stdlib-only."""
from __future__ import annotations

import re
from xml.etree import ElementTree

from .base import JobPosting, fetch, html_to_text

_NS = re.compile(r"\{[^}]+\}")


def _tag(element) -> str:
    return _NS.sub("", element.tag).lower()


def _child_text(entry, *names: str) -> str:
    for child in entry:
        if _tag(child) in names:
            if _tag(child) == "link" and not (child.text or "").strip():
                return child.attrib.get("href", "")
            return (child.text or "").strip()
    return ""


def parse(xml: str, source: str, company_fallback: str = "", *, strict=False) -> list[JobPosting]:
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        if strict:
            raise ValueError("Feed did not return valid XML") from exc
        return []
    if _tag(root) not in ("rss", "feed", "rdf"):
        if strict:
            raise ValueError("Feed did not return RSS or Atom")
        return []

    out: list[JobPosting] = []
    for entry in root.iter():
        if _tag(entry) not in ("item", "entry"):
            continue
        title = _child_text(entry, "title")
        if not title:
            continue
        content = _child_text(entry, "content", "encoded")
        body = content or _child_text(entry, "description", "summary")
        # Feed titles are often "Senior Engineer at Acme (Remote)".
        company = company_fallback
        match = re.search(r"\s+at\s+(.+?)(?:\s*\(|$)", title)
        if match:
            company = match.group(1).strip()
            title = title[: match.start()].strip()
        out.append(JobPosting(
            source=source,
            company=company or "unknown",
            title=title,
            location=_child_text(entry, "location"),
            url=_child_text(entry, "link", "id"),
            description=html_to_text(body) if body else "",
            description_is_summary=bool(body and not content),
            posted_at=_child_text(entry, "pubdate", "published", "updated")[:10],
        ))
    return out


def fetch_feed(url: str, company_fallback: str = "") -> list[JobPosting]:
    return parse(fetch(url), source=f"rss:{url}",
                 company_fallback=company_fallback, strict=True)
