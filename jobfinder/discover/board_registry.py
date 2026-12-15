"""Local registry of public ATS targets.

Formerly monitored targets with a verified mismatch or migration remain visible
in coverage as unsupported. They are never queried or offered for priority watch.
Rejected guesses and unresolved companies stay outside the inventory entirely.
A missing registry leaves the curated boards in config available.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from .. import config

DEFAULT_PATH = config.DATA_DIR / "targets" / "ats_map.json"

# Mirrors ats_boards.BOARD_KINDS. Kept as a literal rather than imported so this
# module depends on nothing but config and the stdlib; an `ats` value outside it
# is skipped, because there is no fetcher that could use the token.
PLATFORMS = ("greenhouse", "lever", "ashby")


def _empty() -> dict[str, list[str]]:
    return {platform: [] for platform in PLATFORMS}


@lru_cache(maxsize=4)
def _read(target: Path, modified_ns: int, size: int) -> dict:
    # All targets in a sweep share one registry. Re-read it when edited.
    payload = json.loads(target.read_text(encoding="utf-8"))
    return payload if isinstance(payload, dict) else {}


def _entries(path: Path | str | None, section: str) -> list[dict]:
    target = Path(path) if path is not None else DEFAULT_PATH
    try:
        stat = target.stat()
        payload = _read(target, stat.st_mtime_ns, stat.st_size)
    except (OSError, ValueError):
        # OSError covers missing file and unreadable file; ValueError covers
        # malformed JSON (JSONDecodeError subclasses it) and bad encoding.
        return []
    entries = payload.get(section)
    if not isinstance(entries, list):
        return []
    return [entry for entry in entries if isinstance(entry, dict)]


def load(path=None) -> dict[str, list[str]]:
    """All configured targets, including those blocked before transport."""
    boards = _empty()
    for entry in _entries(path, "verified") + _entries(path, "unsupported"):
        platform = str(entry.get("ats") or "").strip().lower()
        slug = str(entry.get("slug") or "").strip()
        if platform not in boards or not slug:
            continue
        if slug not in boards[platform]:
            boards[platform].append(slug)
    return boards


def board_info(platform: str, token: str, path=None) -> tuple[str, str]:
    """Return the display name and any reason this target cannot be used."""
    for section in ("unsupported", "verified"):
        for entry in _entries(path, section):
            if (str(entry.get("ats") or "").strip().lower() == platform and
                    str(entry.get("slug") or "").strip().lower() == token.lower()):
                name = str(entry.get("company") or "").strip() or config.company_name(token)
                if section == "unsupported":
                    return name, str(entry.get("reason") or "Employer identity needs review.")
                return name, ""
    return config.company_name(token), ""


def india_boards(path=None) -> dict[str, list[str]]:
    """Verified boards with at least one India role at the time of mapping."""
    boards = _empty()
    for entry in _entries(path, "verified"):
        platform = str(entry.get("ats") or "").strip().lower()
        slug = str(entry.get("slug") or "").strip()
        if platform not in boards or not slug:
            continue
        try:
            india = int(entry.get("india") or 0)
        except (TypeError, ValueError):
            india = 0
        if india > 0 and slug not in boards[platform]:
            boards[platform].append(slug)
    return boards
