"""Local source health screen. Reading the page never starts a scan."""

from pathlib import Path

from .workspace_ui import workspace

_UI = Path(__file__).with_name("ui")


def openings_page():
    markup = ((_UI / "openings.html").read_text(encoding="utf-8")
              .replace("/* STYLE */", (_UI / "search.css").read_text(encoding="utf-8"))
              .replace("/* SCRIPT */", (_UI / "openings.js").read_text(encoding="utf-8")))
    return workspace(markup, "openings")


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
