"""Candidate profile: who we are tailoring for and what counts as a good job.

Search preferences can override the starter title and location lists. Local
jobfinder.yml and the private master résumé provide the other profile inputs.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from . import config, latex
from .hosted_access import is_hosted


@dataclass
class Profile:
    author: str = config.DEFAULT_AUTHOR
    master_tex_path: str = config.DEFAULT_MASTER_TEX
    target_titles: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)
    avoid_titles: list[str] = field(default_factory=list)
    keyword_allowlist: set[str] = field(default_factory=set)
    sources: list[str] = field(default_factory=list)

    _master_tex: str | None = None
    years_experience_start: str | None = None
    custom_search: bool = False

    @property
    def master_tex(self) -> str:
        if self._master_tex is None:
            if is_hosted():
                from . import hosted_state

                saved = hosted_state.read("master_resume_tex")
                if not isinstance(saved, str) or not saved.strip():
                    raise FileNotFoundError("No LaTeX master has been saved in this workspace.")
                self._master_tex = saved
                return saved
            path = Path(self.master_tex_path)
            if not path.exists():
                raise FileNotFoundError(
                    f"Master resume not found at {path}. Put it there or pass "
                    f"--resume."
                )
            self._master_tex = path.read_text(encoding="utf-8")
        return self._master_tex

    @property
    def section_budgets(self) -> dict[str, int]:
        return latex.section_budgets(self.master_tex)


DEFAULT_TARGET_TITLES = [
    "Software Engineer", "Software Development Engineer", "Software Developer",
    "SDE", "SWE", "Member of Technical Staff",
    "Backend Engineer", "Backend Developer", "Full Stack Engineer",
    "Full Stack Developer",
    "Applied AI Engineer", "Applied AI Developer", "AI Engineer", "AI Developer",
    "AI Research Engineer", "AI Researcher",
    "Machine Learning Engineer", "Machine Learning Scientist",
    "Machine Learning Researcher", "ML Engineer", "ML Scientist", "MLOps Engineer",
    "Deep Learning Engineer", "Agentic AI Engineer", "Agentic AI Developer",
    "AI Agent Engineer", "AI Agent Developer",
    "LLM Engineer", "LLM Developer", "LLM Research Engineer",
    "Generative AI Engineer", "GenAI Engineer", "Applied Scientist",
]

# Lives in config.py, which is the documented home for anything tunable, and is
# aliased here because this is where it is consumed and where it has always been
# imported from. The rationale for the QA terms is on the config.py definition.
DEFAULT_AVOID_TITLES = config.DEFAULT_AVOID_TITLES

# Both spellings are useful search terms on employer boards. India qualifies
# remote work in this city-specific search, not additional on-site locations.
DEFAULT_LOCATIONS = ["Bengaluru", "Bangalore", "India", "Remote"]

# A target title needs a role noun, or at least two words. Bare "Platform" or
# "AI" would match half the postings on any board.
ROLE_NOUNS = ("engineer", "developer", "scientist", "programmer", "architect",
              "sde", "swe", "analyst", "specialist")


def _is_usable_title(text: str) -> bool:
    if not text:
        return False
    lowered = text.lower()
    if any(noun in lowered for noun in ROLE_NOUNS):
        return True
    return len(text.split()) >= 2


def _skills_from_master(master_tex: str) -> list[str]:
    """Pull the skills out of the Technical Skills table in the master."""
    sections = latex.split_sections(master_tex)
    raw = next((body for name, body in sections.items()
                if "skill" in name.lower()), "")
    if not raw:
        return []
    text = latex.tex_to_text(raw, body_only=False)
    skills: list[str] = []
    for line in text.split("\n"):
        # Rows look like "Languages: Java, Python, JavaScript"
        payload = line.split(":", 1)[1] if ":" in line else line
        for item in payload.split(","):
            item = item.strip(" .;")
            # Drop parenthetical expansions: "SQL (querying and reporting)"
            item = item.split("(")[0].strip()
            if 1 < len(item) < 40:
                skills.append(item)
    seen: set[str] = set()
    return [s for s in skills if not (s.lower() in seen or seen.add(s.lower()))]


def _load_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        import yaml
    except ImportError:
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def search_preferences_path() -> Path:
    return config.ROOT / "private" / "search-profile.json"


def read_search_preferences(path: Path) -> dict:
    if is_hosted():
        from . import hosted_state

        data = hosted_state.read("search_preferences", {})
    else:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
    if not isinstance(data, dict):
        raise ValueError("Search preferences must be an object.")
    for key in ("target_titles", "skills", "locations"):
        if key in data and (not isinstance(data[key], list)
                            or any(not isinstance(item, str) for item in data[key])):
            raise ValueError("Search preferences must contain lists of text.")
    if data.get("years_experience_start") is not None and not isinstance(
            data["years_experience_start"], str):
        raise ValueError("The professional start date must be text.")
    return data


def save_hosted_preferences(edits: dict) -> None:
    from . import hosted_state

    hosted_state.write("search_preferences", edits, merge=True)


def _text_list(data: dict, key: str) -> list[str]:
    items = data.get(key)
    return [item for item in items if isinstance(item, str)] if isinstance(items, list) else []


def _search_fields(local: dict, saved: dict) -> dict:
    return {
        "target_titles": _dedupe(saved.get("target_titles") or [
            title for title in _text_list(local, "target_titles") if _is_usable_title(title)
        ] or DEFAULT_TARGET_TITLES),
        "skills": _dedupe(saved.get("skills", _text_list(local, "skills"))),
        "locations": _dedupe(saved.get("locations", _text_list(local, "locations")
                                      + DEFAULT_LOCATIONS)),
        "years_experience_start": saved.get("years_experience_start"),
    }


def search_settings(path: Path) -> tuple[dict, bool]:
    """The editable inputs, without author, résumé data, credentials or paths."""
    local = _load_yaml(config.ROOT / "jobfinder.yml")
    saved = read_search_preferences(path)
    configured = bool(saved.get("target_titles") or saved.get("locations")
                      or _text_list(local, "target_titles") or _text_list(local, "locations"))
    return _search_fields(local, saved), configured


def load_profile(master_tex_path: str | None = None, author: str | None = None,
                 *, preferences_path: Path | None = None) -> Profile:
    profile = Profile(
        author=author or config.DEFAULT_AUTHOR,
        master_tex_path=master_tex_path or config.DEFAULT_MASTER_TEX,
    )

    local_path = config.ROOT / "jobfinder.yml"
    local = _load_yaml(local_path)
    if local:
        profile.sources.append(str(local_path))
        if not author and isinstance(local.get("author"), str) and local["author"]:
            profile.author = local["author"]
        if not master_tex_path and isinstance(local.get("master_tex"), str) and local["master_tex"]:
            profile.master_tex_path = str(config.ROOT / local["master_tex"])
        profile.avoid_titles = _text_list(local, "avoid_titles")
        profile.keyword_allowlist = {k.lower() for k in _text_list(local, "keyword_allowlist")}

    preferences_path = preferences_path or search_preferences_path()
    try:
        saved = read_search_preferences(preferences_path)
    except (OSError, ValueError):
        raise ValueError("Could not read local search preferences. Check private/search-profile.json.") from None
    if saved:
        profile.sources.append(str(preferences_path))
    fields = _search_fields(local, saved)
    profile.target_titles = fields["target_titles"]
    profile.skills = fields["skills"]
    profile.locations = fields["locations"]
    profile.years_experience_start = fields["years_experience_start"]
    profile.custom_search = bool(saved.get("target_titles") and saved.get("locations"))

    # Skills come from the master resume, which is the only source that cannot
    # disagree with what is actually being submitted.
    try:
        profile.skills += _skills_from_master(profile.master_tex)
        profile.sources.append(profile.master_tex_path)
    except FileNotFoundError:
        pass

    profile.avoid_titles = _dedupe(profile.avoid_titles or DEFAULT_AVOID_TITLES)
    profile.skills = _dedupe(profile.skills)
    return profile


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = item.strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(item.strip())
    return out
