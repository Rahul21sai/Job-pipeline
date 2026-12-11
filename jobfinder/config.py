"""Defaults, paths and environment loading for Job Finder.

Everything tunable lives here so no other module reads os.environ directly.
"""
from __future__ import annotations

import os
from pathlib import Path

from . import connector_vault

# ── Paths ────────────────────────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parent.parent


def hosted() -> bool:
    """Hosting is explicit; a developer checkout always remains local by default."""
    return os.environ.get("JF_HOSTED", "").strip().lower() in {"1", "true", "yes"}


_WRITABLE_ROOT = Path("/tmp/roletrail") if hosted() else ROOT

MASTER_DIR = ROOT / "master"
OUTPUT_DIR = _WRITABLE_ROOT / "output"
DATA_DIR = ROOT / "data"  # Public registry files ship with the immutable application.
JDS_DIR = _WRITABLE_ROOT / "jds"
BIN_DIR = _WRITABLE_ROOT / "bin"
TESTS_DIR = ROOT / "tests"

DB_PATH = _WRITABLE_ROOT / "data" / "jobfinder.db"


def is_owner_database(path: Path) -> bool:
    """Keep checkout credentials paired with that checkout's database."""
    return path.resolve() == DB_PATH.resolve()

#: Names of variables .env replaced because the OS environment already held a
#: *different* value. Names only - never values. `jf doctor` prints these.
ENV_OVERRIDDEN: list[str] = []
_BOOTSTRAPPING = True


def _load_dotenv() -> None:
    """Load .env, and let it win over the OS environment.

    .env is where this tool documents its credentials, so it has to be the value
    that is used. python-dotenv's default is the opposite - it never overrides a
    variable that already exists - and that default failed silently here: an
    ICA_API_KEY set at Windows *User* scope (25 chars, unrecognised by the
    gateway) beat the fresh 38-char key written into .env, so every call
    authenticated with a key nobody had just pasted. From the outside it looks
    exactly like "my new key doesn't work".

    The User-scope variable is left alone rather than reported as something to
    delete: another tool on the machine may read it (Codex CLI's ICA provider
    config is a plausible one), and removing it is not this tool's call.
    """
    if hosted():
        return  # Deployment secrets must never be overridden by checkout files.
    try:
        from dotenv import dotenv_values, load_dotenv
    except ImportError:
        return
    path = ROOT / ".env"
    if not path.exists():
        return
    for key, value in dotenv_values(path).items():
        existing = os.environ.get(key)
        if value and existing is not None and existing != value:
            ENV_OVERRIDDEN.append(key)
    load_dotenv(path, override=True)


_load_dotenv()


def env(key: str, default: str = "") -> str:
    if hosted():
        # Infrastructure is configured by the deployment, not by its own database.
        # Importing the app without provisioned storage must still be possible so
        # middleware can return an honest, closed setup response.
        value = os.environ.get(key)
        if value is not None:
            return value or default
        if (_BOOTSTRAPPING
                or key in {"JF_HOSTED", "JF_ALLOWED_ORIGINS", "JF_AUTH_MODE",
                           "JF_VERCEL_PROTECTION", "JF_CREDENTIALS_KEY"}
                or key.startswith(("TURSO_", "BLOB_", "VERCEL_", "CRON_"))
                or not os.environ.get("TURSO_DATABASE_URL")
                or not os.environ.get("TURSO_AUTH_TOKEN")):
            return default
    managed = connector_vault.setting(key)
    return managed if managed is not None else os.environ.get(key, default) or default


# ── Owner defaults ───────────────────────────────────────────────────────────
DEFAULT_AUTHOR = env("JF_AUTHOR", "Applicant")
DEFAULT_MASTER_TEX = env("JF_MASTER_TEX",
                         str(MASTER_DIR / "resume.tex"))
DEFAULT_OUTPUT = str(OUTPUT_DIR)

# Titles that are not worth surfacing. profile.DEFAULT_AVOID_TITLES is an alias
# for this list; jobfinder.yml's `avoid_titles:` key REPLACES it rather than
# extending it (see profile.load_profile).
#
# The QA terms favor development roles in the default search profile.
DEFAULT_AVOID_TITLES = [
    "sales", "recruiter", "manager", "director", "intern", "principal",
    "staff", "architect", "support engineer", "qa analyst", "data entry",
    "test automation", "sdet", "test engineer", "quality engineer",
    "quality assurance", "release engineer", "automation engineer",
    "automation platform",
]

# ── LLM ──────────────────────────────────────────────────────────────────────
DEFAULT_PROVIDER = env("JF_PROVIDER", "anthropic")
DEFAULT_MAX_TOKENS = 8192

# Two models, matched to two very different jobs.
#
# Tailoring rewrites bullets while leaving every LaTeX command untouched. That
# is where model quality actually shows, so it uses the provider's default.
#
# Eligibility classification returns ONE token from a closed six-member enum.
# Nothing about that needs a frontier model, and on ICA `claude-haiku-4-5` sits
# at cost tier 0x against `claude-sonnet-5` at 1.5x — which matters because the
# ICA budget is 1000 credits/user/week. Volume is small by design (the
# classifier only runs when the regex finds no years, and only for candidates
# that already cleared title proximity and location — ~83 of 7,379 on the live
# database), but 0x makes it free outright.
#
# Empty means "use the provider's default model", so a provider without a cheap
# tier degrades to one model rather than erroring.
CLASSIFY_MODEL = env("JF_CLASSIFY_MODEL", "claude-haiku-4-5")
CLASSIFY_MAX_TOKENS = 16          # one enum token; anything longer is a refusal

# ── Eligibility gate ─────────────────────────────────────────────────────────
# Experience is computed from the configured professional start date at runtime.
ELIGIBILITY = {
    # Set these values to match the role and seniority you are targeting.
    "current_title_level": float(env("JF_TITLE_LEVEL", "1.0")),
    "max_level_gap": float(env("JF_MAX_LEVEL_GAP", "1.0")),
    "years_experience_start": env("JF_EXPERIENCE_START"),
    # Amazon posts SDE-1 (FTC) requisitions that read as fully eligible but are
    # fixed-term contracts.
    "allow_ftc": env("JF_ALLOW_FTC", "").lower() in ("1", "true", "yes"),
}

# ── Notification ─────────────────────────────────────────────────────────────
# An eligible requisition is a rare event — Visa India had 1 of 45 — so the
# alert has to reach a phone in hours, not wait for the next time the tool is
# opened. Telegram over SMTP: nothing to configure, free, instant push.
# Create a bot by messaging @BotFather; get the chat id from
# https://api.telegram.org/bot<token>/getUpdates after sending it one message.
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

# Call 1 sends only the JD, so it is small. Call 2 must echo the whole resume
# back, so it needs headroom above the master's own token count.
METADATA_MAX_TOKENS = 1024
TAILOR_MAX_TOKENS = 8192
# Providers sometimes truncate well below the requested max_tokens: a live ICA
# call with ~3,300 input tokens and max_tokens=8192 stopped after ~900. Call 2
# retries with a doubled budget when the response never reaches
# \end{document}. See tailor.tailor_latex.
TAILOR_ATTEMPTS = 3
TAILOR_MAX_TOKENS_CEILING = 32768
# Re-tailor once, shorter, if the compiled PDF spills onto an extra page.
# A one-page resume that becomes two is a failed submission, and merely
# warning leaves the user to fix by hand the work this tool exists to remove.
PAGE_OVERFLOW_RETRY = True

# Ported from resume_studio.html, where the model choices were shaken out
# against real free-tier rate limits.
PROVIDERS: dict[str, dict] = {
    "anthropic": {
        "model": env("JF_MODEL", "claude-sonnet-5"),
        "api_key_env": "ANTHROPIC_API_KEY",
        "key_prefix": "sk-ant",
        "format": "anthropic",
        "hint": "console.anthropic.com",
    },
    "groq": {
        # Highest TPM (30K) on the free tier as of the last check.
        "model": "meta-llama/llama-4-scout-17b-16e-instruct",
        "api_key_env": "GROQ_API_KEY",
        "key_prefix": "gsk_",
        "format": "openai",
        "base_url": "https://api.groq.com/openai/v1",
        "hint": "console.groq.com (free, no card)",
    },
    "openai": {
        "model": "gpt-4o",
        "api_key_env": "OPENAI_API_KEY",
        "key_prefix": "sk-",
        "format": "openai",
        "base_url": "https://api.openai.com/v1",
        "hint": "platform.openai.com",
    },
    # IBM Consulting Advantage gateway. Reaches Claude models through IBM
    # infrastructure rather than api.anthropic.com.
    "ica": {
        "model": env("ICA_MODEL", "claude-sonnet-5"),
        "api_key_env": "ICA_API_KEY",
        "key_prefix": "",          # format unknown; do not validate
        "format": "ica",
        "base_url": env("ICA_BASE_URL"),
        "hint": "IBM ICA gateway (ICA UI -> Settings -> API Keys -> ICA APIs)",
    },
}

# ── ICA wire format ──────────────────────────────────────────────────────────
# Matches the published "IBM Consulting Advantage — Developer APIs" OAS 3.0
# spec, cross-checked against the live gateway.
#
#   Namespaces  : assistants | agents | digital-workforce | chat-models
#                 (all four share the same request/response shape)
#   Chat route  : POST /{namespace}/chat/completions   — OpenAI-compatible
#   Auth        : Authorization: Bearer <developer API key>
#
# Credential errors are not one status code. Measured against the live gateway:
#
#   empty / malformed key -> 400 {"error":"Invalid icaKey"}
#   unrecognised key      -> 401 {"error":"Unknown icaKey"}
#   real but stale key    -> 401 {"error":"Developer API key has expired"}
#
# That last one matters: ICA developer keys expire, so a setup that worked last
# month can fail with the wiring completely intact. ICA_AUTH_ERROR_MARKERS
# therefore matches on the body text rather than the status code.
ICA_NAMESPACES = ("chat-models", "assistants", "agents", "digital-workforce")
ICA_NAMESPACE = env("ICA_NAMESPACE", "chat-models")
ICA_INVOKE_PATH = env("ICA_INVOKE_PATH", "/chat/completions")
ICA_REQUEST_STYLE = env("ICA_REQUEST_STYLE", "openai")
ICA_AUTH_HEADER = env("ICA_AUTH_HEADER", "Authorization")
ICA_AUTH_PREFIX = env("ICA_AUTH_PREFIX", "Bearer ")
# Set this instead of the header pair if the probe finds the gateway wants the
# credential in the request body.
ICA_AUTH_BODY_FIELD = env("ICA_AUTH_BODY_FIELD", "")
# ICA proxies Claude models that now run with extended thinking ON by default.
# For a transformation workload behind output guards, that reasoning is pure
# cost: measured live on 2026-10-08, claude-sonnet-5 spent an entire 8192-token
# budget thinking and returned EMPTY content (finish_reason "length"), which
# surfaced downstream as an unparseable response. Both "reasoning_effort":
# "minimal" and "thinking": {"type": "disabled"} fixed it in a direct probe
# (clean output, zero reasoning tokens); the former is kept because it fits the
# OpenAI-style body this gateway uses. Set to "low"/"medium"/"high" to allow
# reasoning, or "" to omit the field entirely (back to the gateway default).
ICA_REASONING_EFFORT = env("ICA_REASONING_EFFORT", "minimal")
ICA_TIMEOUT = 300
# Listing endpoints are slow on this gateway — /agents and /chat-models/models
# both exceeded 30s during testing, while /chat-models returned in time.
ICA_LIST_TIMEOUT = 120

# Candidates the probe walks, cheapest discriminator first. A 404 rules out a
# path regardless of auth.
ICA_PATH_CANDIDATES = ("/chat/completions", "", "/invoke", "/{model}/invoke",
                       "/completion", "/{model}/completion", "/{model}",
                       "/completions")
ICA_AUTH_CANDIDATES = (
    ("icaKey", ""),
    ("ica-key", ""),
    ("X-ICA-Key", ""),
    ("ICA-Key", ""),
    ("ica_key", ""),
    ("x-api-key", ""),
    ("apikey", ""),
    ("Authorization", "Bearer "),
    ("Authorization", ""),
    ("Integration-Id", ""),
)
# The credential may belong in the body rather than a header.
ICA_AUTH_BODY_FIELDS = ("icaKey", "ica_key", "api_key", "apikey")
ICA_STYLE_CANDIDATES = ("openai", "anthropic", "prompt")

# Substrings that mean "the route is right, the credential is not". Needed
# because this gateway reports auth failures as 400 rather than 401.
ICA_AUTH_ERROR_MARKERS = ("icakey", "api key", "apikey", "unauthorized",
                          "invalid key", "forbidden", "authentication",
                          "not authorized", "invalid token", "expired",
                          "has expired", "unknown ica")

# ── LaTeX engine ─────────────────────────────────────────────────────────────
# Resolution order. pdflatex comes FIRST despite tectonic being far easier to
# install, and the reason is measured rather than stylistic:
#
#   tectonic is XeTeX-based and emits U+FB01/U+FB02 for fi/fl, so text extracted
#   from its PDFs reads "Certiﬁed" and "workﬂows". Every resume previously
#   submitted via Overleaf (pdflatex) has no ligature glyphs at all. An ATS
#   doing exact matching on extracted text would miss those words, which
#   defeats the purpose of this tool. See guards.check_ats_text_fidelity.
#
# tectonic remains a good fallback — a slightly worse PDF beats no PDF.
ENGINE_ORDER = ("pdflatex", "tectonic", "local_tectonic", "cloud")

# A per-user MiKTeX install does not put itself on PATH for an already-running
# shell, so shutil.which("pdflatex") misses it. Checked after PATH.
PDFLATEX_SEARCH_DIRS = (
    Path(env("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    / "Programs" / "MiKTeX" / "miktex" / "bin" / "x64",
    Path("C:/Program Files/MiKTeX/miktex/bin/x64"),
    Path("C:/Program Files (x86)/MiKTeX/miktex/bin"),
    Path.home() / "AppData" / "Roaming" / "TinyTeX" / "bin" / "windows",
    Path.home() / ".TinyTeX" / "bin" / "windows",
)

TECTONIC_VERSION = "0.17.0"
TECTONIC_URL = (
    "https://github.com/tectonic-typesetting/tectonic/releases/download/"
    f"tectonic%40{TECTONIC_VERSION}/tectonic-{TECTONIC_VERSION}-x86_64-pc-windows-msvc.zip"
)
# Pinned so an unverified binary is never executed. Taken from GitHub's own
# release-asset metadata rather than from the bytes we happened to receive:
# hashing the download and calling that "verified" would only prove the file
# did not change in transit, not that it is the file upstream published.
TECTONIC_SHA256 = "f61ce51f0b0ade1015b7de7ef368541c5424e9756ecbd0d7af97d6d48030845f"
TECTONIC_SIZE = 21060223
TECTONIC_RELEASE_PAGE = (
    "https://github.com/tectonic-typesetting/tectonic/releases/tag/"
    f"tectonic%40{TECTONIC_VERSION}"
)

# Tectonic's first run downloads the TeX package bundle (charter, titlesec,
# tabularx, enumitem). Measured at 3m20s on this machine, so 300s left almost
# no headroom; later runs are fast.
COMPILE_TIMEOUT_FIRST = 600
COMPILE_TIMEOUT = 120

# Opt-in only: this uploads the full resume, phone number included, to a third
# party. Never the default.
CLOUD_COMPILE_URL = "https://texlive.net/cgi-bin/latexcgi"

OVERLEAF_URL = "https://www.overleaf.com/project"

# ── Discovery ────────────────────────────────────────────────────────────────
ADZUNA_COUNTRY = "in"
DISCOVER_TIMEOUT = 20
USER_AGENT = env("JF_USER_AGENT", "Job-Pipeline/0.1")
HIMALAYAS_ENABLED = env("JF_HIMALAYAS_ENABLED").strip().lower() in ("1", "true", "yes")

# Public ATS board endpoints. Every token below was probed live and returned
# real postings — re-check any time with `jf boards`.
#
# Other employer boards use dedicated Workday, Oracle and internal adapters.
GREENHOUSE_BOARDS: list[str] = [
    "databricks", "stripe", "datadog", "mongodb", "cloudflare", "brex",
    "samsara", "elastic", "pinterest", "gitlab", "airbnb", "coinbase",
    "figma", "reddit", "twilio", "robinhood", "asana", "instacart",
    "vercel", "discord", "dropbox", "superapp",
]
LEVER_BOARDS: list[str] = ["veeva", "matchgroup"]
ASHBY_BOARDS: list[str] = ["openai", "ramp", "replit", "linear", "posthog", "parspec"]
RSS_FEEDS: list[str] = []

# Boards are fetched concurrently; ~29 sequential requests is needlessly slow.
DISCOVER_WORKERS = 8

# Board tokens are lowercase slugs, so a posting would otherwise be filed under
# "openai" — which then lands in the PDF title and filename. Title-casing does
# not help ("Openai"), so the display names are explicit.
BOARD_COMPANY_NAMES: dict[str, str] = {
    "openai": "OpenAI", "gitlab": "GitLab", "mongodb": "MongoDB",
    "databricks": "Databricks", "stripe": "Stripe", "datadog": "Datadog",
    "cloudflare": "Cloudflare", "brex": "Brex", "samsara": "Samsara",
    "elastic": "Elastic", "pinterest": "Pinterest", "airbnb": "Airbnb",
    "coinbase": "Coinbase", "figma": "Figma", "reddit": "Reddit",
    "twilio": "Twilio", "robinhood": "Robinhood", "asana": "Asana",
    "instacart": "Instacart", "vercel": "Vercel", "discord": "Discord",
    "dropbox": "Dropbox", "veeva": "Veeva", "matchgroup": "Match Group",
    "ramp": "Ramp", "replit": "Replit", "linear": "Linear",
    "posthog": "PostHog",
}


def company_name(token: str) -> str:
    """Display name for a board token, falling back to the token itself."""
    return BOARD_COMPANY_NAMES.get(token.lower(), token)


_BOOTSTRAPPING = False
