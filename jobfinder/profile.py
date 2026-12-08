"""Candidate profile: who we are tailoring for and what counts as a good job.

Sources, in priority order:
  1. jobfinder.yml in the project root (if it exists)
  2. The private master .tex for skills
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import config, latex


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

    @property
    def master_tex(self) -> str:
        if self._master_tex is None:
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
    "Software Engineer", "Software Development Engineer", "SDE",
    "Backend Engineer", "Full Stack Engineer", "Full-Stack Developer",
    "AI Engineer", "Machine Learning Engineer", "ML Engineer",
    "Platform Engineer", "Developer", "Applied Scientist",
]

# Lives in config.py, which is the documented home for anything tunable, and is
# aliased here because this is where it is consumed and where it has always been
# imported from. The rationale for the QA terms is on the config.py definition.
DEFAULT_AVOID_TITLES = config.DEFAULT_AVOID_TITLES

DEFAULT_LOCATIONS = ["Bengaluru", "Bangalore", "Hyderabad", "India", "Remote"]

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
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def load_profile(master_tex_path: str | None = None,
                 author: str | None = None) -> Profile:
    profile = Profile(
        author=author or config.DEFAULT_AUTHOR,
        master_tex_path=master_tex_path or config.DEFAULT_MASTER_TEX,
    )

    local = _load_yaml(config.ROOT / "jobfinder.yml")
    if local:
        profile.sources.append(str(config.ROOT / "jobfinder.yml"))
        if not author and local.get("author"):
            profile.author = local["author"]
        if not master_tex_path and local.get("master_tex"):
            profile.master_tex_path = str(config.ROOT / local["master_tex"])
        profile.target_titles += list(local.get("target_titles") or [])
        profile.skills += list(local.get("skills") or [])
        profile.locations += list(local.get("locations") or [])
        profile.avoid_titles += list(local.get("avoid_titles") or [])
        profile.keyword_allowlist |= {
            k.lower() for k in (local.get("keyword_allowlist") or [])
        }

    # Skills come from the master resume, which is the only source that cannot
    # disagree with what is actually being submitted.
    try:
        profile.skills += _skills_from_master(profile.master_tex)
        profile.sources.append(profile.master_tex_path)
    except FileNotFoundError:
        pass

    profile.target_titles = _dedupe(
        [t for t in profile.target_titles if _is_usable_title(t)]
        or DEFAULT_TARGET_TITLES)
    profile.avoid_titles = _dedupe(profile.avoid_titles or DEFAULT_AVOID_TITLES)
    profile.locations = _dedupe(profile.locations + DEFAULT_LOCATIONS)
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
