"""Local operator view of collector schedules and recent receipts."""

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from . import config
from .workspace_ui import workspace

router = APIRouter()
_UI = Path(__file__).with_name("ui")


@router.get("/collection", response_class=HTMLResponse, include_in_schema=False)
def collection_screen():
    if config.hosted():
        page = workspace((_UI / "hosted_collection.html").read_text(encoding="utf-8"), "collection")
        for marker, asset in (("/* SHARED */", "connections.css"), ("/* LOGIC */", "hosted_collection.js")):
            page = page.replace(marker, (_UI / asset).read_text(encoding="utf-8"))
        return page
    page = workspace((_UI / "collection.html").read_text(encoding="utf-8"), "collection")
    for marker, asset in (("/* SHARED */", "connections.css"), ("/* LOGIC */", "collection.js")):
        page = page.replace(marker, (_UI / asset).read_text(encoding="utf-8"))
    return page
