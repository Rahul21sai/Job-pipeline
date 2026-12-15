"""Local source health screen. Reading the page never starts a scan."""

from html import escape
import json
from pathlib import Path

from .workspace_ui import workspace

_UI = Path(__file__).with_name("ui")


def _opening_card(job):
    """Keep real, escaped posting links usable before a script or API request finishes."""
    from .market import public_link
    url = public_link(job["url"]) or ""
    if not url.startswith("https://"):
        return ""
    link = f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">'
    return (f'<li><div><div class="meta">{escape(job["company"])} · {escape(job["source"])}</div>'
            f'<h3>{link}{escape(job["title"])}</a></h3>'
            f'<p>{escape(job["location"] or "Location not listed")}</p></div>'
            f'<div class="actions">{link}View posting ↗</a></div></li>')


def openings_page(data=None):
    markup = ((_UI / "openings.html").read_text(encoding="utf-8")
              .replace("/* STYLE */", (_UI / "search.css").read_text(encoding="utf-8"))
              .replace("/* SCRIPT */", (_UI / "openings.js").read_text(encoding="utf-8")))
    page = workspace(markup, "openings")
    if data is None:
        return page
    cards = "".join(_opening_card(job) for job in data["items"])
    payload = escape(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    return (page.replace('<main id="finder">', f'<main id="finder" data-initial="{payload}">', 1)
            .replace('<ol id="results"></ol>', f'<ol id="results">{cards}</ol>', 1))


def search_page():
    markup = ((_UI / "search.html").read_text(encoding="utf-8")
              .replace("/* STYLE */", (_UI / "search.css").read_text(encoding="utf-8"))
              .replace("/* SCRIPT */", (_UI / "search.js").read_text(encoding="utf-8")))
    return workspace(markup, "search")


def page() -> str:
    markup = ((_UI / "coverage.html").read_text(encoding="utf-8")
              .replace("/* STYLE */", (_UI / "coverage.css").read_text(encoding="utf-8"))
              .replace("/* SCRIPT */", (_UI / "coverage.js").read_text(encoding="utf-8")))
    return workspace(markup, "coverage")
