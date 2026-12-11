"""Edit the search preferences used by this local RoleTrail installation."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import date
from html import escape
from pathlib import Path
from string import Template
from tempfile import NamedTemporaryFile
from threading import Lock

from fastapi import APIRouter, Form
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from .workspace_ui import workspace
from . import config
from .hosted_access import is_hosted
from .profile import (load_profile, read_search_preferences, search_preferences_path,
                      search_settings, save_hosted_preferences)

_LOCK = Lock()
_PAGE = Template(workspace(Path(__file__).with_name("ui").joinpath("profile.html").read_text(encoding="utf-8"), "profile"))
_FIELDS = ("target_titles", "skills", "locations", "years_experience_start")


def _list_value(value: str, label: str, *, required: bool = False) -> list[str]:
    if len(value) > 5000:
        raise ValueError(f"{label} can contain up to 5,000 characters.")
    seen = set()
    result = []
    for line in value.splitlines():
        item = line.strip()
        key = item.casefold()
        if not item or key in seen:
            continue
        if len(item) > 100 or not any(character.isalnum() for character in item):
            raise ValueError(f"Use meaningful {label.lower()} up to 100 characters each.")
        seen.add(key)
        result.append(item)
    if required and not result:
        raise ValueError(f"Enter at least one item in {label.lower()}.")
    if len(result) > 60:
        raise ValueError(f"Enter up to 60 items in {label.lower()}.")
    return result


def _start_date(value: str) -> str:
    if not value:
        return ""
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ValueError("Enter a valid professional start date.") from None
    if parsed.isoformat() != value or parsed > date.today():
        raise ValueError("Enter a professional start date in YYYY-MM-DD format on or before today.")
    return value


def _save(path: Path, data: dict) -> None:
    if is_hosted():
        save_hosted_preferences(data)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                prefix=".search-profile-", delete=False) as temp:
            temp_path = Path(temp.name)
            json.dump(data, temp, ensure_ascii=False, indent=2)
            temp.write("\n")
            temp.flush()
            os.fsync(temp.fileno())
        temp_path.replace(path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _inputs(fields: dict) -> dict[str, str]:
    return {key: "\n".join(fields[key]) if isinstance(fields[key], list) else fields[key] or ""
            for key in _FIELDS}


def _render(fields: dict[str, str], *, message: str = "", code: int = 200,
            editable: bool = True) -> HTMLResponse:
    env_date = config.ELIGIBILITY.get("years_experience_start")
    env_controls_date = bool(env_date)
    note = ("RoleTrail uses the date set by JF_EXPERIENCE_START in your environment."
            if env_controls_date else
            "Use the date you started qualifying professional work. Leave it blank if unknown.")
    values = {key: escape(fields.get(key, "")) for key in _FIELDS}
    if env_controls_date:
        try:
            values["years_experience_start"] = _start_date(str(env_date))
        except ValueError:
            values["years_experience_start"] = ""
    details = ""
    if message:
        kind = "alert" if code >= 400 else "status"
        details = f'<p class="notice {kind}" role="{kind}">{escape(message)}</p>'
    markup = _PAGE.substitute(
        values, message=details, disabled="" if editable else "disabled",
        date_disabled="disabled" if env_controls_date else "",
        date_note=note, today=date.today().isoformat(),
    )
    return HTMLResponse(markup, status_code=code, headers={"Cache-Control": "no-store"})


def build_profile_router(profile_path: Path | None = None) -> APIRouter:
    router = APIRouter()

    def path() -> Path:
        return profile_path or search_preferences_path()

    def render_saved(message: str = "", code: int = 200) -> HTMLResponse:
        try:
            settings, _ = search_settings(path())
        except (OSError, ValueError, sqlite3.Error):
            return _render({}, message="RoleTrail could not read your saved search preferences. "
                           + ("Try again after storage is available." if is_hosted() else
                              "Check private/search-profile.json and reload this page."),
                           code=409, editable=False)
        return _render(_inputs(settings), message=message, code=code)

    @router.get("/api/profile")
    def profile_status():
        try:
            _, configured = search_settings(path())
        except (OSError, ValueError, sqlite3.Error):
            return JSONResponse({"detail": "Could not load search preferences."}, 409)
        return JSONResponse({"configured": configured}, headers={"Cache-Control": "no-store"})

    @router.get("/profile", response_class=HTMLResponse)
    def profile_page(saved: bool = False):
        return render_saved("Search preferences saved." if saved else "")

    @router.post("/profile", response_class=HTMLResponse)
    def save_profile(target_titles: str = Form(""), skills: str = Form(""),
                     locations: str = Form(""), years_experience_start: str = Form("")):
        fields = dict(zip(_FIELDS, (target_titles, skills, locations, years_experience_start)))
        try:
            edits = {
                "target_titles": _list_value(target_titles, "Target roles", required=True),
                "skills": _list_value(skills, "Skills"),
                "locations": _list_value(locations, "Locations", required=True),
            }
            if not config.ELIGIBILITY.get("years_experience_start"):
                edits["years_experience_start"] = _start_date(years_experience_start)
        except ValueError as exc:
            return _render(fields, message=str(exc), code=422)
        with _LOCK:
            try:
                if is_hosted():
                    save_hosted_preferences(edits)
                else:
                    current = read_search_preferences(path())
                    _save(path(), current | edits)
            except (OSError, ValueError, sqlite3.Error):
                return _render(fields, message="Could not save your search preferences. "
                               + ("Try again after storage is available." if is_hosted() else
                                  "Check your local profile file and permissions, then try again."),
                               code=409)
        return RedirectResponse("/profile?saved=true", status_code=303)

    @router.post("/profile/recheck", response_class=HTMLResponse)
    def recheck_profile():
        from jf import ScanInProgress, regate_stored

        with _LOCK:
            try:
                read_search_preferences(path())
                result = regate_stored(load_profile(preferences_path=path()), require_idle=True)
            except ScanInProgress:
                return render_saved("A source scan is in progress. Try again after it finishes.", 409)
            except (OSError, ValueError, sqlite3.Error):
                return render_saved("Could not recheck saved jobs. Try again shortly.", 409)
        count = sum(result.after.values())
        noun = "job" if count == 1 else "jobs"
        message = f"Rechecked {count:,} saved {noun}." if count else "There are no saved jobs to recheck."
        if result.skipped:
            message += f" {result.skipped:,} changed during the recheck."
        return render_saved(message)

    return router
