"""Workspace screen for device-local connector setup."""

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from .workspace_ui import workspace

router = APIRouter()
_UI = Path(__file__).with_name("ui")


@router.get("/settings/connections", response_class=HTMLResponse, include_in_schema=False)
def account_connections() -> HTMLResponse:
    template = (_UI / "provider_setup.html").read_text(encoding="utf-8")
    page = workspace(template, "setup")
    for marker, name in (("/* SETUP_STYLE */", "provider_setup.css"),
                         ("/* SETUP_SCRIPT */", "provider_setup.js")):
        page = page.replace(marker, (_UI / name).read_text(encoding="utf-8"))
    return HTMLResponse(page, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
