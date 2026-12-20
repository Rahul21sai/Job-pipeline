"""Isolated local Crawl4AI process. The dashboard never imports the browser stack."""
from __future__ import annotations

import asyncio
from datetime import datetime
import gzip
from hashlib import sha256
from html import escape
from itertools import islice
import json
import os
from pathlib import Path
import re
import sys
import time
import traceback

_LIMIT = 2 * 1024 * 1024
# The parent discards all stdout/stderr. Report a bounded failure class
# through the exit code, never paths, request data or exception strings.
FAILURES = {
    60: ImportError, 61: PermissionError, 62: FileNotFoundError, 63: TimeoutError,
    64: OSError, 65: MemoryError, 66: RuntimeError, 67: ValueError, 68: Exception,
}
_SCHEMA = {
    "name": "public careers",
    "baseSelector": "a[href]",
    "baseFields": [
        {"name": "link", "type": "attribute", "attribute": "href"},
        {"name": "title", "type": "text"},
        {"name": "location", "type": "attribute", "attribute": "data-place"},
    ],
    "fields": [],
}
_ACTION = re.compile(r"^(?:apply|learn more|view|read more|details|more info|see role|job detail)", re.I)
_TITLE = re.compile(r"job[-_ ]?title|posting[-_ ]?title|opening[-_ ]?title|position[-_ ]?title", re.I)
_LOCATION = re.compile("location|workplace|job-city", re.I)


def extract(strategy, url, html):
    """Normalize card attributes and nested buttons before CSS field extraction."""
    from lxml import html as dom

    tree = dom.fromstring(html)
    markup = []
    for element in tree.xpath("//a[@href]|//*[@data-href or @data-job-url or @data-apply-url]")[:1800]:
        href = next((element.get(k) for k in ("data-job-url", "data-apply-url", "data-href", "href")
                     if element.get(k)), "")
        if not href or len(href) > 2048 or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        title = " ".join((element.get("aria-label") or element.text_content() or element.get("title") or "").split())
        place = ""
        # Resolve generic apply labels only against a single adjacent job card.
        if not title or _ACTION.search(title) or len(title) > 100:
            for parent in [element, *islice(element.iterancestors(), 2)]:
                children = list(islice(parent.iterdescendants(), 90))
                if len(children) >= 90:
                    break
                heads = [n for n in children if n.tag in ("h2","h3","h4","h5") or _TITLE.search(n.get("class") or "")]
                if len(heads) == 1:
                    title = " ".join(heads[0].text_content().split())
                    places = [n for n in children if _LOCATION.search(n.get("class") or "")]
                    if len(places) == 1:
                        place = " ".join(places[0].text_content().split())[:150]
                    break
        if title and len(title) <= 350:
            markup.append(f'<a href="{escape(href)}" data-place="{escape(place)}">{escape(title)}</a>')
    return strategy.extract(url, "<div>" + "".join(markup) + "</div>")


def _load(base, row):
    name = sha256(row["url"].encode()).hexdigest() + ".html.gz"
    path = base / "live-pages" / name
    if row.get("file") != name or abs(path.stat().st_mtime - datetime.fromisoformat(row["checked_at"]).timestamp()) > 1:
        raise ValueError("Capture changed")
    with gzip.open(path, "rb") as handle:
        html = handle.read(_LIMIT + 1)
    if not html or len(html) > _LIMIT:
        raise ValueError("Invalid capture")
    return html.decode("utf8")


async def run(base, strategy, browser=None, *, deadline=None):
    mode = "browser" if browser else "css"
    rows = [json.loads(line) for line in (base / "crawl-input.jsonl").read_text(encoding="utf8").splitlines()]
    out = base / ("crawl-" + mode + ".jsonl")
    previous = {}
    if out.is_file():
        with out.open(encoding="utf8") as saved:
            for line in saved:
                try:
                    result = json.loads(line)
                    key = (result["company"], result["url"], result["checked_at"])
                    if result["state"] == "extracted" and isinstance(result["items"], list):
                        previous[key] = result
                except (ValueError, KeyError, TypeError):
                    continue
    # Restore completed rows before spending the render budget on retries.
    # Each one still has to pass _load's capture and timestamp checks.
    rows.sort(key=lambda row: (row["company"], row["url"], row.get("checked_at")) not in previous)
    attempt = os.environ.get("ROLETRAIL_CRAWL_ATTEMPT")
    if attempt:
        if not re.fullmatch(r"[a-f0-9]{32}", attempt):
            raise ValueError("Invalid worker identifier")
        out = out.with_suffix(f".{attempt}.pending")
    start = time.monotonic()
    with out.open("w", encoding="utf8") as stream:
        for row in rows:
            if row["state"] != "Read" or (browser and not row.get("render")):
                continue
            # Stop between pages, while the parent can still merge completed
            # rows. Always restore validated checkpoints before taking a break.
            if (deadline is not None and time.monotonic() >= deadline
                    and (row["company"], row["url"], row["checked_at"]) not in previous):
                raise TimeoutError("Crawl4AI extraction budget exhausted")
            result = dict(company=row["company"], url=row["url"], checked_at=row["checked_at"], items=[])
            try:
                raw = _load(base, row)
                cached = previous.pop((row["company"], row["url"], row["checked_at"]), None)
                if cached is not None:
                    print(json.dumps(cached, ensure_ascii=False), file=stream, flush=True)
                    continue
                if browser:
                    if time.monotonic() - start > 1200:
                        break
                    raw = await browser.render(row["url"], raw)
                    if not raw or len(raw) > _LIMIT:
                        raise ValueError("Invalid DOM")
                items = extract(strategy, row["url"], raw)
                result.update(state="extracted", items=[
                    {"title": i.get("title", ""), "href": i["link"], "location": i.get("location") or ""}
                    for i in items if i.get("link") and i.get("title")
                ])
            except Exception as exc:
                result.update(state=type(exc).__name__)
                result["line"] = traceback.extract_tb(exc.__traceback__)[-1].lineno
            print(json.dumps(result, ensure_ascii=False), file=stream, flush=True)


def strategy():
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    from crawl4ai.extraction_strategy import JsonCssExtractionStrategy

    instance = JsonCssExtractionStrategy(_SCHEMA, verbose=False)
    sample = extract(instance, "https://example.org/", '<a href="/jobs/21">Software Engineer</a>')
    if not sample or sample[0].get("link") != "/jobs/21" or sample[0].get("title") != "Software Engineer":
        raise RuntimeError("Crawl4AI extraction unavailable")
    return instance


async def main():
    base = Path(__file__).resolve().parents[1] / "private/company-review"
    css = strategy()
    if sys.argv[1:] == ["browser"]:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from crawl_browser import Browser
        async with Browser() as browser:
            await run(base, css, browser)
    elif sys.argv[1:] == ["css"]:
        deadline = os.environ.get("ROLETRAIL_CSS_DEADLINE")
        await run(base, css, deadline=float(deadline) if deadline else None)
    else:
        raise ValueError("Select css or browser")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:
        raise SystemExit(next(code for code, kind in FAILURES.items() if isinstance(exc, kind))) from None
