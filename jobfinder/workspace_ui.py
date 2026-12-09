"""One local navigation component, rendered without a CDN or client-side router."""

from html import escape
from pathlib import Path

_UI = Path(__file__).with_name("ui")
STYLE = (_UI / "workspace.css").read_text(encoding="utf-8")
_NAV = (_UI / "workspace.html").read_text(encoding="utf-8")


def navigation(active: str) -> str:
    """Each link has one stable key. The catalog updates its current feed in-place."""
    html = _NAV.replace('data-page="' + escape(active) + '"', 'aria-current="page"', 1)
    return html.replace("<!-- PAGE -->", escape(active))


def workspace(markup: str, active: str) -> str:
    """Call on a trusted page template before substituting user-supplied data."""
    return (markup.replace("</head>", f"<style>{STYLE}</style></head>", 1)
            .replace("<!-- WORKSPACE -->", navigation(active), 1))
