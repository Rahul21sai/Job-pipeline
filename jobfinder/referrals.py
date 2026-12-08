"""Rank locally supplied referral contacts for one requisition.

Contacts come from gitignored CSVs under data/referrals. This module performs
in-memory matching and has no database or network dependency. Ranking prefers
the same requisition, then team, then engineering function at the same employer.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path

# Tier scores. Floats, because callers format and compare these as scores
# alongside JobPosting.fit_score.
SAME_REQ = 100.0
SAME_TEAM = 70.0
SAME_COMPANY_ENGINEERING = 40.0
SAME_COMPANY = 10.0

FIELDS = ("name", "company", "team", "function", "source", "req_id")


@dataclass
class Contact:
    """One hand-exported referral contact. Never persisted - see module docstring."""
    name: str
    company: str
    team: str = ""
    function: str = ""
    source: str = ""
    req_id: str = ""


_WS = re.compile(r"\s+")
# Legal-suffix and geography noise, so "Stripe" matches "Stripe Inc" and
# "Stripe Payments India Private Limited". Same idea as
# jobfinder/discover/base.py::_normalise_key, reimplemented here rather than
# imported: that module pulls in the HTTP layer and the shared config, and this
# one must stay stdlib-only so it has no way to transmit a contact record.
_COMPANY_NOISE = re.compile(
    r"\b(inc|llc|llp|ltd|limited|pvt|private|corp|corporation|co|company|plc|"
    r"gmbh|ag|sa|bv|nv|technologies|technology|labs|india|group|holdings|"
    r"solutions|services|systems)\b")
# Runs of two or more single letters, left behind when punctuation is stripped:
# "J.P. Morgan" -> "j p morgan" -> "jpmorgan", matching "JP Morgan".
_INITIALS = re.compile(r"\b(?:[a-z] )+[a-z]\b")

# Generic role words, stripped before team/title overlap. Without this, every
# contact on an engineering team would "match" every engineering req on the
# word "engineering" and tier 2 would collapse into tier 3.
# Note this is a DIFFERENT list from _COMPANY_NOISE on purpose: "systems" is
# noise in a company name but signal in a team name ("Internal Systems",
# "Distributed Systems"), so the company normaliser must not touch titles.
_GENERIC_TOKENS = frozenset({
    "and", "the", "for", "with", "our", "new",
    "engineer", "engineers", "engineering", "software", "developer",
    "developers", "development", "dev", "programmer", "coder",
    "team", "teams", "org", "group", "division", "department", "unit",
    "technology", "technologies", "tech", "technical",
    "senior", "junior", "staff", "principal", "lead", "manager", "director",
    "intern", "internship", "graduate", "grad", "associate", "trainee",
    "full", "time", "part", "contract", "remote", "hybrid", "onsite",
    "india", "bengaluru", "bangalore", "hyderabad", "pune", "chennai",
    "noida", "gurgaon", "gurugram", "mumbai", "delhi",
})


def _company_key(text: str) -> str:
    """Normalise a company name for matching. See _COMPANY_NOISE."""
    text = (text or "").lower()
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    text = _WS.sub(" ", text).strip()
    text = _INITIALS.sub(lambda m: m.group().replace(" ", ""), text)
    text = _COMPANY_NOISE.sub(" ", text)
    return _WS.sub(" ", text).strip()


def _tokens(text: str) -> set[str]:
    """Distinctive lowercase word tokens, for team-against-title overlap."""
    words = re.split(r"[^a-z0-9]+", (text or "").lower())
    return {w for w in words if len(w) >= 3 and w not in _GENERIC_TOKENS}


def _req_key(text: str) -> str:
    """Fold a requisition id to a comparison key: 'REF-088653W' -> 'ref088653w'."""
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def field(job, name: str, default: str = "") -> str:
    """Read `name` off a job whether it is an object or a mapping.

    Load-bearing, not defensive politeness. Jobs reach this module from two
    places with two different access styles: `JobPosting` is a dataclass
    (attributes), and `store.get_job` returns a `sqlite3.Row` (subscript only,
    no attribute access at all). A bare `getattr` silently yields "" for every
    Row, so the company filter matches nothing and `jf referrals` reports "no
    contacts" against a CSV that plainly has them - which is exactly what it
    did before this existed.
    """
    try:
        value = job[name]
    except (TypeError, KeyError, IndexError):
        value = getattr(job, name, default)
    return value if value is not None else default


def _job_req_id(job) -> str:
    """The job's requisition id.

    Prefer the employer's own id from `JobPosting.req_id`. When the source did
    not expose one, fall back to the last meaningful path segment of the apply
    URL - that is where every ATS in this pipeline puts the req number
    (.../job/REF088653W, .../SWE-99). Without the fallback the highest-value
    tier could not fire for a source that omits the field.
    """
    explicit = _req_key(field(job, "req_id"))
    if explicit:
        return explicit
    url = field(job, "url").split("?")[0].split("#")[0]
    tail = _req_key(url.rstrip("/").rsplit("/", 1)[-1] if "/" in url else "")
    # Length floor: a two-character tail is a page fragment, not a req number,
    # and matching on it would invent referrals that do not exist.
    return tail if len(tail) >= 3 else ""


def load_contacts(dir_path) -> list[Contact]:
    """Read every *.csv in dir_path into Contacts.

    A missing directory returns [] rather than raising: the referral CSVs are
    optional, personal, and gitignored, so on a fresh checkout the directory is
    legitimately absent and that is not an error. Files are read in sorted
    order and rows without a name are skipped.
    """
    directory = Path(dir_path)
    if not directory.is_dir():
        return []

    contacts: list[Contact] = []
    for path in sorted(directory.glob("*.csv")):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        for row in csv.DictReader(text.splitlines()):
            values = {
                field: str(row.get(field) or "").strip() for field in FIELDS
            }
            if not values["name"]:
                continue
            contacts.append(Contact(**values))
    return contacts


def _score(contact: Contact, job, job_req: str,
           title_tokens: set[str]) -> tuple[float, str]:
    """Score one same-company contact. Highest applicable tier wins.

    Every tier states a reason. A ranked list of names with no stated reason is
    not actionable - the reason is what the human acts on, and the contact's
    source (alumni network, former colleague, team page) is the opening line.
    """
    via = f" via {contact.source}" if contact.source else ""
    company = contact.company or field(job, "company")

    if job_req and _req_key(contact.req_id) == job_req:
        return (SAME_REQ,
                f"named on this requisition ({contact.req_id}) at {company}"
                f"{via}")

    shared = sorted(_tokens(contact.team) & title_tokens)
    if shared:
        return (SAME_TEAM,
                f"on team '{contact.team}' at {company} - matches the req "
                f"title on {', '.join(shared)}{via}")

    if (contact.function or "").strip().lower() == "engineering":
        return (SAME_COMPANY_ENGINEERING,
                f"in engineering at {company}"
                f"{f' (team {contact.team})' if contact.team else ''}"
                f" - same company, same function{via}")

    function = (contact.function or "").strip() or "unlisted function"
    return (SAME_COMPANY,
            f"at {company} but in {function}, not the req's team"
            f"{via} - weakest tier, ask for an intro rather than a referral")


def rank(contacts, job, limit: int = 25) -> list[tuple[Contact, float, str]]:
    """Rank contacts against one job. Returns (contact, score, reason).

    Filtered to the job's company - a referral only exists inside the company
    that owns the req, so cross-company contacts are dropped rather than
    scored low. Sorted by score descending, then by name so the ordering is
    stable across runs and independent of CSV row order. Truncated to limit.
    """
    target = _company_key(field(job, "company"))
    if not target:
        return []

    job_req = _job_req_id(job)
    title_tokens = _tokens(field(job, "title"))

    scored: list[tuple[Contact, float, str]] = []
    for contact in contacts or []:
        if _company_key(contact.company) != target:
            continue
        score, reason = _score(contact, job, job_req, title_tokens)
        scored.append((contact, score, reason))

    scored.sort(key=lambda row: (-row[1], row[0].name.lower()))
    return scored[:limit]
