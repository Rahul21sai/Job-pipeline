"""ProofHub lists separate vacancies on one page with a shared application form."""
from __future__ import annotations

import asyncio
import hashlib
import re
from urllib.parse import quote

from .. import config, watch
from . import enterprise_cards
from .base import JobPosting
from .reviewed_careers import _INACTIVE, _Page, _text

TARGETS = {"proofhub": ("Proofhub", "https://www.proofhub.com/about/careers")}
_COMPANY, _URL = TARGETS["proofhub"]
_APPLY = _URL + "/apply-now"
_ROLE = re.compile(r".{3,125} \(\s*\d+(?:-\d+|\+)? years?\)", re.I)


def _proofhub(html):
    root = _Page(html).root
    if (_text(root.find(".//h1")) != "Together at ProofHub"
            or "Open Opportunities" not in _text(root) or _INACTIVE.search(_text(root))):
        return []
    roles = {}
    for card in root.findall(".//div[@class='accordion-item shadow-sm']"):
        label = _text(card.find(".//button"))
        department, _, location = label.partition(" Openings for ")
        if not department or not location:
            continue
        for link in card.findall(".//div[@class='accordion-body']//a"):
            if link.get("href") not in (_APPLY, _APPLY + "/"):
                continue
            title = _text(link)
            if not _ROLE.fullmatch(title):
                continue
            url = _URL + "#:~:text=" + quote(title, safe="").replace("-", "%2D")
            key = hashlib.sha256(title.casefold().encode()).hexdigest()[:32]
            role = JobPosting(source="static:proofhub", company=_COMPANY, title=title,
                              location=location, board_posting_id=key, url=url,
                              description=f"{department}. Shared application form. Specify the role when applying.",
                              description_is_summary=True)
            roles[key] = role if key not in roles or role == roles[key] else None
    return [r for r in roles.values() if r]


def _name(value):
    return (value.casefold().replace("s/w engineer", "software engineer")
            .replace("technical lead", "tech lead")
            .replace("customer success executive", "customer success")
            .replace("community bulding", "community building"))


def _choices(html):
    page = _Page(html).root
    if _text(page.find(".//h1")) != "Explore Your Potential" or _INACTIVE.search(_text(page)):
        return set()
    # Forminator initially hides this form until its JavaScript initializes. Only
    # confirm its field structure, never collect values, fill or submit anything.
    for form in re.finditer(r'<form\b[^>]*\bforminator-custom-form\b[^>]*>(.*?)</form>', html, re.S | re.I):
        fields = _Page(form[1]).root
        labels = {_text(label).rstrip(' *') for label in fields.iter("label")}
        if ({"Applying for?", "Relevant experience", "Attach your resume"} <= labels
                and fields.find(".//input[@type='file']") is not None
                and any(_text(btn) == "Send Message" and "disabled" not in btn.attrib
                        for btn in fields.iter("button"))):
            return {_name(_text(o)) for o in fields.findall(".//select/option")
                    if "disabled" not in o.attrib}
    return set()


async def _check():
    read = await enterprise_cards._reader(_URL)
    rows = _proofhub(await read(_URL))
    choices = _choices(await read(_APPLY)) if rows else set()
    rows = [r for r in rows if _name(f"{r.title} - {r.location}") in choices]
    if not rows:
        raise watch.WatchError("No confirmed ProofHub listings or application form.")
    return rows


def jobs(url, company, slug):
    if config.hosted() or TARGETS.get(slug) != (company, url):
        raise watch.WatchError("Unapproved career page.")
    from .static_jobs import _check_details

    rows = asyncio.run(asyncio.wait_for(_check(), 85))
    return _check_details(rows, config.ROOT / "private/company-review")
