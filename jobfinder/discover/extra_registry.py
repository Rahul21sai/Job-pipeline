"""Only explicitly reviewed employer sources join the local discovery inventory.

A company homepage, scraped link or inferred token is not itself approval to
poll. Local additions must also pass the source reviewer's tenant checks.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from .. import config
from . import ats_boards, board_registry, extra_boards, india_boards, oracle_hcm, workday


@dataclass(frozen=True)
class Board:
    provider: str
    slug: str
    company: str
    shard: str = ""
    site: str = ""
    url: str = ""
    additional_sites: tuple[str, ...] = ()
    india_wide: bool = False
    include_global: bool = False
    region: str = "ocs"

    @property
    def key(self):
        if self.provider == "workday":
            return workday.board_key(self.slug, self.shard, self.site, self.company)
        return f"{self.provider}:{self.slug}"

    def fetch(self):
        if self.provider == "himalayas":
            from . import himalayas
            return himalayas.company_jobs(self.slug, self.company, include_global=self.include_global)
        if self.provider == "workday":
            return workday.jobs(self.slug, self.shard, self.site, self.company, configured_board=True)
        if self.provider == "darwinbox":
            from . import darwinbox
            return darwinbox.jobs(self.slug, self.company)
        if self.provider == "oracle":
            roles = oracle_hcm.jobs(f"{self.slug}.fa.{self.region}.oraclecloud.com", self.site,
                                    self.company, limit=100)
            if self.slug == "eihu":
                # The public Oracle board also publishes overseas posts.
                return [role for role in roles if any(
                    place.strip().endswith(", United States")
                    for place in (role.location or "").split(";"))]
            return roles
        if self.provider == "static":
            from . import alternate_hosted, enterprise_cards, globant, hosted_careers, phenom, static_jobs
            from . import kpit_careers, reviewed_careers, vahan_careers
            from . import additional_careers, india_careers, public_job_links
            from . import regional_indexes, vacancy_cards, verified_tenants
            for source in (additional_careers, india_careers, public_job_links,
                           regional_indexes, vacancy_cards, verified_tenants):
                if self.slug in source.TARGETS:
                    return source.jobs(self.url, self.company, self.slug)
            if self.slug in kpit_careers.TARGETS:
                return kpit_careers.jobs(self.url, self.company, self.slug)
            if self.slug in vahan_careers.TARGETS:
                return vahan_careers.jobs(self.url, self.company, self.slug)
            if self.slug in reviewed_careers.TARGETS:
                return reviewed_careers.jobs(self.url, self.company, self.slug)
            if self.slug in enterprise_cards.TARGETS:
                return enterprise_cards.jobs(self.url, self.company, self.slug)
            if self.slug == "globant":
                return globant.jobs(self.url, self.company, self.slug)
            if self.slug in phenom.TARGETS:
                return phenom.jobs(self.url, self.company, self.slug)
            if self.slug in alternate_hosted.TARGETS:
                return alternate_hosted.jobs(self.url, self.company, self.slug)
            if self.slug in hosted_careers.TARGETS:
                return hosted_careers.jobs(self.url, self.company, self.slug)
            return static_jobs.jobs(self.url, self.company, self.slug)
        if self.provider == "zoho":
            return india_boards.zoho(self.slug, self.company)
        if self.provider == "zoho-in":
            return india_boards.zoho_in(self.slug, self.company)
        if self.provider == "smartrecruiters" and self.include_global:
            return extra_boards.smartrecruiters(self.slug, self.company, global_fallback=True)
        source = ats_boards if self.provider in board_registry.PLATFORMS else extra_boards
        return source.adapter(self.provider)(self.slug, self.company)


def _board(raw):
    if not isinstance(raw, dict):
        return None
    def field(key):
        value = raw.get(key)
        return value.strip() if isinstance(value, str) else ""

    provider, slug, company = field("provider").lower(), field("slug"), field("company")
    evidence = raw.get("evidence")
    if not (field("evidence") or (isinstance(evidence, list) and any(
            isinstance(url, str) and url.strip() for url in evidence))):
        return None
    spaced = provider == "ashby" and len(slug) <= 100 and re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_.-]*(?: [A-Za-z0-9][A-Za-z0-9_.-]*)+", slug)
    if not company or not (spaced or re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}", slug)):
        return None
    if provider == "himalayas":
        if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
            return Board(provider, slug, company, include_global=raw.get("include_global") is True)
        return None
    if provider == "darwinbox":
        from . import darwinbox
        target = darwinbox.TARGETS.get(slug)
        if not target or target[0] != company:
            return None
        return Board(provider, slug, company, url=target[1])
    if provider == "oracle":
        site = field("site")
        if slug == "eihu":
            if (slug, field("region"), site, company) != ("eihu", "us8", "CX", "SAIC (USA)"):
                return None
            return Board(provider, slug, company, site=site, region="us8")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", slug) or not re.fullmatch(r"CX_\d+", site):
            return None
        region = raw.get("region", "ocs")
        if region not in ("ocs", "us2", "em2", "ap2"):
            return None
        return Board(provider, slug, company, site=site, region=region)
    if provider == "workday":
        shard, site = field("shard"), field("site")
        if (not re.fullmatch(r"[A-Za-z0-9-]{1,63}", slug)
                or not re.fullmatch(r"wd\d{1,3}", shard)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", site)):
            return None
        more = raw.get("additional_sites", [])
        if not isinstance(more, list) or any(
                not isinstance(s, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", s)
                for s in more):
            return None
        key = workday.board_key(slug, shard, site, company)
        if not key or any(workday.board_key(slug, shard, s, company) != key for s in more):
            return None
        return Board(provider, slug, company, shard=shard, site=site,
                     india_wide=raw.get("india_wide") is True,
                     include_global=raw.get("include_global") is True,
                     additional_sites=tuple(dict.fromkeys(s for s in more if s != site)))
    if provider == "static":
        url = field("url")
        try:
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or not parsed.hostname or parsed.port not in (443, None)
                    or parsed.username is not None or parsed.password is not None
                    or any(ch.isspace() or ord(ch) < 32 or ch == "\\" for ch in url)):
                return None
        except ValueError:
            return None
        return Board(provider, slug, company, url=url)
    if provider in (*board_registry.PLATFORMS, *extra_boards.PLATFORMS, *india_boards.PLATFORMS):
        return Board(provider, slug, company,
                     include_global=provider == "smartrecruiters" and raw.get("include_global") is True)
    return None


def reviewed_board(entry):
    """Permit only exact employer names on supported, non-blocked public boards."""
    board = _board(entry)
    if not board or board.provider not in {
            "greenhouse", "lever", "ashby", "workable", "smartrecruiters", "breezy",
            "bamboohr", "keka", "zoho", "zoho-in"}:
        return None
    def normalized(name):
        return re.sub(r"[- ._]", "", name.casefold())
    if (len(normalized(board.slug)) < 4 or normalized(board.slug) != normalized(board.company)
            or board_registry.board_info(board.provider, board.slug)[1]):
        return None
    return board


def _add_local(raw):
    folder = config.ROOT / "private" / "company-review"
    path = folder / "improved-boards.json"
    if not path.is_file():
        return
    try:
        local = json.loads(path.read_text(encoding="utf8"))
        decisions = folder / "decisions.json"
        denied = json.loads(decisions.read_text(encoding="utf8")) if decisions.exists() else {}
        if isinstance(local, list) and isinstance(denied, dict):
            excluded = {k.casefold() for k in denied}
            for entry in local:
                board = reviewed_board(entry)
                if board and board.key.casefold() not in excluded:
                    raw.append(entry)
    except (ValueError, OSError):
        return


def load(config_module=config):
    """Return new boards only. Preserve case for calls while comparing keys case-insensitively."""
    data = getattr(config_module, "DATA_DIR", None)
    if not data or config.hosted():
        return []
    try:
        raw = json.loads((Path(data) / "targets" / "extra_boards.json").read_text(encoding="utf-8-sig"))
    except (ValueError, OSError):
        return []
    if not isinstance(raw, list):
        return []
    for filename in ("alternate_boards.json", "social_boards.json", "regional_boards.json"):
        try:
            extra = json.loads((Path(data) / "targets" / filename).read_text(encoding="utf-8-sig"))
            if isinstance(extra, list):
                raw.extend(extra)
        except (ValueError, OSError):
            pass
    if config_module is config and config.DB_PATH == config.ROOT / "data" / "jobfinder.db":
        _add_local(raw)
    registry = board_registry.load()
    used = {f"workday:{tenant}".casefold() for tenant, *_ in workday.SEEDS}
    for kind in board_registry.PLATFORMS:
        configured = getattr(config_module, f"{kind.upper()}_BOARDS", ())
        used.update(f"{kind}:{token}".casefold() for token in (*configured, *registry.get(kind, ())))
    selected = []
    for entry in raw:
        board = _board(entry)
        if board and board.provider == "himalayas" and not getattr(config_module, "HIMALAYAS_ENABLED", False):
            continue
        if board and board.key.casefold() not in used:
            used.add(board.key.casefold())
            selected.append(board)
    return selected
