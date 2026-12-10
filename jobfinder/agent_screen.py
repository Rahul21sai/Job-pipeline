"""RoleTrail's local workflow command screen."""
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from .workspace_ui import workspace

router = APIRouter()
_UI = Path(__file__).with_name("ui")


@router.get("/agent", response_class=HTMLResponse)
def agent_page():
    return (workspace((_UI / "agent.html").read_text(encoding="utf-8"), "agent")
            .replace("{{AGENT_CSS}}", (_UI / "agent.css").read_text(encoding="utf-8"))
            .replace("{{AGENT_JS}}", (_UI / "agent.js").read_text(encoding="utf-8"))
            .replace("{{TEAM_JS}}", (_UI / "agent_team.js").read_text(encoding="utf-8")))
