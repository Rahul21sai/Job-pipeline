"""Job descriptions supplied by hand: a file, inline text, or a URL to scrape.

This is the path that always works. Workday and Taleo (JPMorgan, Goldman, Visa,
Apple) have no public job API, so for those companies this is the only path.
"""
from __future__ import annotations

from pathlib import Path

from .base import JobPosting, fetch, html_to_text


def read_jd(jd_file: str | None = None, jd_text: str | None = None,
            jd_url: str | None = None) -> str:
    if jd_text:
        return jd_text.strip()
    if jd_file:
        path = Path(jd_file)
        if not path.exists():
            raise FileNotFoundError(f"Job description file not found: {path}")
        return path.read_text(encoding="utf-8", errors="replace").strip()
    if jd_url:
        return jd_from_url(jd_url)
    raise ValueError("Provide one of --jd, --jd-text or --jd-url")


def jd_from_url(url: str) -> str:
    """Scrape a single posting. Many boards render the description in
    JavaScript, in which case this returns little of use — the error message
    says so rather than silently tailoring against navigation chrome."""
    html = fetch(url)
    text = html_to_text(html)
    if len(text) < 400:
        raise ValueError(
            f"Only {len(text)} characters of text came back from {url}.\n"
            "The page probably renders its description client-side. Copy the "
            "Responsibilities and Requirements sections into a file and use "
            "--jd instead."
        )
    return text


def posting_from_url(url: str, company: str, role: str) -> JobPosting:
    return JobPosting(source="manual", company=company, title=role,
                      url=url, description=jd_from_url(url))
