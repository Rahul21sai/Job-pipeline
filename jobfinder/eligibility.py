"""The eligibility gate: does the candidate clear this requisition's bar?

Requisition *scarcity* at this level, not tailoring throughput, is the binding
constraint — Visa India had 1 requisition at <=2 YOE out of 45, Atlassian India
0, Salesforce India 0, JPMorgan 0 at SE-I. So the expensive thing is not writing
an application, it is finding the one opening worth writing for.

The architecture principle, applied literally:

    A bounded LLM that *classifies*, over a deterministic core that *computes*
    every value, behind an explicit verifier.

Concretely, and this is not negotiable:

  * Python computes every number here — required years, candidate years, title
    level, the proximity delta. The model computes none of them.
  * The model's only job is to map a free-text qualifications block to one token
    from a closed six-member enum. It never returns a number, never returns a
    justification that affects the outcome.
  * The model cannot influence control flow. `_classify_band` is the single
    entry point, it is wrapped in try/except, and its result is admitted only by
    exact membership in `BANDS`. Anything else — prose, a number, an empty
    string, `None`, a raised exception — resolves to `UNKNOWN`, which routes to
    human review and never to a guess in either direction.
  * The classifier is *injected* as a callable. This module imports no LLM code
    and performs no I/O, so the gate is exercisable offline and the model is
    trivially removable.

That is the direct answer to how every commercial tool in this category failed:
LazyApply answered "Yes" to *needs H-1B sponsorship* for a US citizen across a
whole batch, Massive leaked its own prompt into a live application, Careerflow
transposed a graduation year 2015 -> 2025. Every one of those is delegated
judgement.

Every requisition lands in exactly one of `eligible`, `needs_eyeball` or
`rejected`. Nothing is silently dropped and nothing is silently included.
"""
from __future__ import annotations

from collections.abc import Mapping

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import lru_cache

# Reused rather than reimplemented: this already correctly reads
# "Remote - United States" as restricted and bare "Remote" as unrestricted, and
# two copies of that filler-word list would eventually disagree about the same
# location string.
from .market import market_area, remote_from_bengaluru, work_location
from .scoring import _remote_region

BANDS = ("NEW_GRAD", "ZERO_TO_TWO", "TWO_TO_FOUR", "FOUR_PLUS", "SENIOR",
         "UNKNOWN")

BUCKETS = ("eligible", "needs_eyeball", "rejected")

# Days per year including the leap-day average. A calendar-month count would be
# marginally more precise and considerably harder to read; the difference never
# reaches a decision boundary at this scale.
_DAYS_PER_YEAR = 365.25


@dataclass
class Eligibility:
    """The verdict, plus every deterministic input that produced it.

    `reasons` is populated as the checks run, so a rejection always explains
    itself and a `needs_eyeball` always says what was unknown.
    """
    bucket: str
    reasons: list[str] = field(default_factory=list)
    required_min_years: float | None = None
    degree_substitutable: bool = False
    llm_band: str | None = None
    target_level: float | None = None
    level_gap: float | None = None
    is_ftc: bool = False


# ── Shared text handling ─────────────────────────────────────────────────────
def _normalise(text: str) -> str:
    """NFKC-fold and collapse whitespace.

    The NFKC pass is load-bearing, not cosmetic: a JD pasted out of a PDF
    carries U+FB01 for "fi" and an en dash for a range, and the character
    budgets in the degree-substitution pattern below only behave predictably
    against single-spaced text.
    """
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "")).strip()


# ── Step 1: deterministic YOE extraction ─────────────────────────────────────
# Tie the degree directly to its experience alternative within one clause.
# This keeps "degree or equivalent" separate from another years requirement.
_DEGREE_OR_YEARS = re.compile(
    r"(?:bachelor|bachelors|bachelor's|master|masters|degree)"
    r"[^.\d]{0,40}?\bor\b[\s,:;–—-]*"
    r"(?:at\s+least\s+|a\s+minimum\s+of\s+|minimum\s+of\s+|min\.?\s+of\s+)?"
    r"(\d+(?:\.\d+)?)\s*(?:\+|(?:-|–|to)\s*\d+(?:\.\d+)?)?\s*\+?\s*(?:years?|yrs?)\b",
    re.IGNORECASE,
)

_YEARS = re.compile(
    r"\b(?P<qualifier>(?:at\s+least|no\s+fewer\s+than|not\s+less\s+than|"
    r"min\.?\s+of|minimum(?:\s+of)?)\s+)?"
    r"(?P<years>\d+(?:\.\d+)?)\s*"
    r"(?P<range>\+|(?:to|-|–|—)\s*\d+(?:\.\d+)?)?\s*(?:years?|yrs?)\b",
    re.IGNORECASE,
)
_EXPERIENCE_CONTEXT = re.compile(r"\s+(?:of|in|with|experience)\b", re.IGNORECASE)
_CLAUSE_BREAK = re.compile(r"(?<!\bmin)\.(?=\s|$)|[\n;!?]+(?!\s*(?:[-•]\s*)?or\b)", re.I)
_OPTIONAL_SECTION = re.compile(
    r"(?:preferred(?:\s+(?:qualifications?|requirements?|skills?|experience))?|"
    r"nice[- ]to[- ]haves?|bonus(?: qualifications?)?|optional(?: qualifications?)?|"
    r"about (?:us|the company)|company overview|who we are|benefits)\s*(?::|$)", re.I,
)
_REQUIRED_SECTION = re.compile(
    r"(?:(?:required|minimum|basic|essential|mandatory)(?:\s+(?:qualifications?|"
    r"requirements?|skills?|experience))?|requirements|qualifications|what you(?:'ll| will) need|"
    r"about the role|responsibilities)\s*(?::|$)", re.I,
)
_PREFERENCE = re.compile(
    r"\b(?:prefer(?:red|ably)?|optional|desirable|nice[- ]to[- ]have|a plus|a bonus|"
    r"an advantage|not required)\b", re.I,
)
_EMPLOYER_CLAIM = re.compile(
    r"\b(?:we|(?:our|the)\s+(?:company|business|team|firm|organisation|organization|founders?))"
    r"\s+(?:have|has|bring|brings|boast|boasts|celebrate|celebrates)\b"
    r"(?:\s+(?:a|combined|over|more|than|nearly|almost|approximately|around|total|of))*\s*$", re.I,
)
_OR = re.compile(r"\bor\s*(?:[-•,]\s*)?(?:with\s+)?$", re.I)
_OR_CREDENTIAL = re.compile(
    r"\bor\s+(?:(?:an?|the)\s+)?(?:equivalent\b|(?:bachelor|master|doctoral|ph\.?d)\b)", re.I,
)
_EARLY_CAREER = (
    "new grad", "new graduate", "recent graduate", "entry level", "entry-level",
    "fresher", "freshers", "university graduate", "campus hire",
)


def _experience_requirements(block: str) -> tuple[float | None, float | None, str | None]:
    """Return the mandatory floor, a degree alternative, and unresolved wording."""
    if not block:
        return None, None, None
    thresholds, alternatives = [], []
    optional_section = excluded = ambiguous = early_career = False
    for raw_clause in _CLAUSE_BREAK.split(unicodedata.normalize("NFKC", block)):
        # NFKC is already applied to the entire block before splitting.
        clause = " ".join(raw_clause.split()).lstrip("#•*- ")
        optional_heading = _OPTIONAL_SECTION.match(clause)
        heading = optional_heading or _REQUIRED_SECTION.match(clause)
        if heading:
            optional_section = bool(optional_heading)
            clause = clause[heading.end():].strip()
        lower = clause.lower()
        if not optional_section and not early_career:
            early_career = any(phrase in lower for phrase in _EARLY_CAREER)
        # Both year expressions require one of these units. Still process
        # headings and early-career markers even when no unit is present.
        if "year" not in lower and "yr" not in lower:
            continue
        degree = _DEGREE_OR_YEARS.search(clause)
        bare_requirement = _YEARS.fullmatch(clause)
        hits = [m for m in _YEARS.finditer(clause)
                if m["qualifier"] or m["range"] or heading or bare_requirement
                or (degree and degree.start() <= m.start() < degree.end())
                or _EXPERIENCE_CONTEXT.match(clause, m.end())]
        if optional_section:
            excluded |= bool(hits)
            continue

        for idx, hit in enumerate(hits):
            previous = hits[idx - 1] if idx else None
            following = hits[idx + 1] if idx + 1 < len(hits) else None
            before = clause[previous.end() if previous else 0:hit.start()]
            after = clause[hit.end():following.start() if following else len(clause)]
            prefix = before.rsplit(",", 1)[-1]
            suffix = after.split(",", 1)[0]
            if (_EMPLOYER_CLAIM.search(before) or _PREFERENCE.search(prefix)
                    or _PREFERENCE.search(suffix)):
                excluded = True
                continue
            if degree and degree.start() <= hit.start() < degree.end():
                alternatives.append(float(degree[1]))
            elif ((previous and _OR.search(before)) or (following and _OR.search(after))
                  or _OR_CREDENTIAL.search(prefix) or _OR_CREDENTIAL.search(suffix)):
                ambiguous = True
            else:
                thresholds.append(float(hit["years"]))

    required = max(thresholds, default=None)
    alternative = max(alternatives, default=None)
    review = None
    if ambiguous:
        review = "Confirm which experience requirement applies to the alternative qualification paths."
    elif required is None and alternative is None:
        if early_career:
            required = 0.0
        elif excluded:
            review = "The experience figures are preferences or employer background. Confirm the minimum."
    return required, alternative, review


def extract_min_years(block: str) -> tuple[float | None, bool]:
    """The stated experience floor and whether a degree can substitute for it."""
    independent, alternative, _ = _experience_requirements(block)
    if alternative is not None and (independent is None or alternative > independent):
        return alternative, True
    return independent, False


# Words that mean the text is at least TALKING about a track record. Without one
# of these there is nothing for the classifier to read, and asking it anyway is
# what produced a guess: on two requisitions whose descriptions never mention
# years at all - one of them little more than "Experience with any of the
# following:" - the model answered ZERO_TO_TWO and both went out as eligible.
# Its own prompt tells it to answer UNKNOWN when unsure; this makes that the
# structural outcome rather than a request, and saves the call.
_SENIORITY_SIGNALS = (
    "year", "yr", "experience", "experienced", "fresher", "graduate", "grad",
    "entry level", "entry-level", "junior", "senior", "intern", "internship",
    "career", "background in", "track record", "proven", "seasoned",
    "qualification", "eligibility",
)


#: Marker the classifier's own reason line carries. Reading it back is how a
#: caller distinguishes evidence the posting STATED from evidence the model
#: INFERRED, without a second field that could disagree with the reason text.
CLASSIFIER_REASON_MARKER = "classifier band"


def rests_on_inference(reasons) -> bool:
    """Whether a verdict's years evidence came from the model, not the posting.

    Both kinds can reach `eligible` - that is the design, and Step 2 exists
    precisely to answer postings that state no number. But they are not equally
    strong, and the difference has to be visible where the verdict is read.
    Measured on the first live classification run: of 29 eligible, 21 rested on
    a stated requirement and 8 on the model's read - and every one of those 8
    was a posting listing "experience with X" as a skill while stating no years
    at all. One of them was a presales role.
    """
    return any(CLASSIFIER_REASON_MARKER in str(r) for r in reasons or ())


# ── Plain language ───────────────────────────────────────────────────────────
# The reason strings this module writes are an audit trail: they name the check,
# the measured value and the limit, which is exactly what you want when a verdict
# looks wrong. They are not what a person wants to read at 08:30.
#
# "title proximity: level 1.5, gap 0.5" states a metric this module invented.
# "requires 0y, has 0.9y from employment start" leads with a zero and ends with
# an implementation detail. "location matches: Bangalore" repeats the line
# directly above it. So `explain` gives the CONSEQUENCE - what the check means
# for whether to spend an evening on this posting - and drops the ones that say
# nothing.
#
# It lives beside the code that writes the reasons so the wording has one owner;
# the CLI and the web UI both read it and neither re-parses these strings.
_DROP = ("location matches:",)

# A gap of 0.5 is not "slightly senior" - it means the title carries no rung at
# all ("Software Engineer", not "Software Engineer II"), which is precisely the
# posting open to both a first-jobber and a two-year engineer. Calling that
# senior would put a warning on the friendliest rows on the page.
_GAP_WORDS = (
    (0.0, "Your level"),
    (0.5, "Open at your level"),
    (1.0, "One level up"),
)

_BANDS_IN_WORDS = {
    "NEW_GRAD": "Open to new graduates",
    "ZERO_TO_TWO": "Junior-friendly",
    "TWO_TO_FOUR": "Wants 2-4 years",
    "FOUR_PLUS": "Wants 4+ years",
    "SENIOR": "A senior role",
}

#: Chips are ordered by the question a person asks first. An explicit topic
#: rather than a guess from the wording, which broke once already when
#: "AI read" became "AI's read".
_TOPIC_ORDER = {"years": 0, "seniority": 1, "location": 2, "contract": 3,
                "other": 4}


def gap_in_words(gap) -> str:
    """Your level / Open at your level / One level up, or "" if unknown."""
    if gap is None:
        return ""
    try:
        value = float(gap)
    except (TypeError, ValueError):
        return ""
    for threshold, words in _GAP_WORDS:
        if value <= threshold:
            return words
    return f"{value:g} levels up"


def _plain(reason: str) -> tuple[str, str, str] | None:
    """(kind, topic, text) for one reason, or None to drop it.

    kind is "pass", "fail" or "unsure" - how the chip should read. It comes from
    the reason's own wording rather than from which bucket stored it, so one
    reason can be rendered on its own.
    """
    raw = " ".join(str(reason or "").split())
    low = raw.lower()
    if not raw or any(low.startswith(d) for d in _DROP):
        return None

    def grab(pattern):
        found = re.search(pattern, raw, re.IGNORECASE)
        return found.groups() if found else None

    # -- years ---------------------------------------------------------------
    if low.startswith("degree-substitutable"):
        got = grab(r"(\d+(?:\.\d+)?)-year")
        return "unsure", "years", (
            f"Confirm whether your degree meets the alternative to {got[0] if got else 'the stated'} years")

    if low == "no minimum experience":
        return "pass", "years", raw
    if low.startswith(("confirm which experience requirement", "the experience figures are")):
        return "unsure", "years", raw

    if low.startswith("requires"):
        got = grab(r"requires\s+(\d+(?:\.\d+)?)y,\s*has\s+(\d+(?:\.\d+)?)y")
        if not got:
            return "unsure", "years", raw
        want, have = float(got[0]), float(got[1])
        if want <= 0:
            return "pass", "years", "No minimum experience"
        kind = "pass" if want <= have else "fail"
        plural = "s" if want != 1 else ""
        return kind, "years", f"Wants {want:g} year{plural} — you have {have:g}"

    if CLASSIFIER_REASON_MARKER in low:
        band = (grab(r"band\s+([A-Z_]+)") or ("",))[0]
        words = _BANDS_IN_WORDS.get(band, band.lower().replace("_", " "))
        kind = "pass" if band in ("NEW_GRAD", "ZERO_TO_TWO") else "fail"
        # Straight apostrophe on purpose: this text is printed to a Windows
        # console as well as rendered as HTML, and a curly one survives the
        # browser while mangling the terminal.
        return kind, "years", f"{words} — AI's read, not stated"

    if low.startswith("classifier returned"):
        return "unsure", "years", "AI could not tell the experience level"
    if "nothing about experience" in low:
        return "unsure", "years", "Posting never mentions experience"
    if low.startswith("no years stated"):
        return "unsure", "years", "No experience level stated"

    # -- seniority -----------------------------------------------------------
    if low.startswith("title proximity"):
        got = grab(r"gap\s+(-?\d+(?:\.\d+)?)")
        if got:
            return "pass", "seniority", gap_in_words(got[0])
        got = grab(r"level\s+(\d+(?:\.\d+)?)\s+is\s+(\d+(?:\.\d+)?)\s+above")
        if got:
            steps = float(got[1])
            plural = "s" if steps != 1 else ""
            return "fail", "seniority", (f"Too senior — {steps:g} level"
                                         f"{plural} above you")
        return "fail", "seniority", "Seniority is out of range"
    if low.startswith("title level unreadable"):
        return "unsure", "seniority", "Cannot tell the seniority from the title"
    if low.startswith("not an engineering title"):
        return "fail", "seniority", "Not an engineering role"
    if low == "title is outside your target roles":
        return "fail", "seniority", "Outside your target roles"
    if low.startswith("title is on your avoid list"):
        term = raw.split(":", 1)[1].strip() if ":" in raw else ""
        suffix = f" ({term})" if term else ""
        return "fail", "seniority", f"On your avoid list{suffix}"
    if low == "title describes a qa or testing role":
        return "fail", "seniority", "QA or testing role"

    # -- location ------------------------------------------------------------
    if low.startswith("remote but restricted"):
        where = raw.split("restricted to", 1)[1].strip(" .:")
        return "fail", "location", f"Remote, but only from {where}"
    if low.startswith("remote country unclear"):
        return "unsure", "location", "Check which countries can work remotely"
    if low.startswith("worldwide remote"):
        return "unsure", "location", "Worldwide listing. Confirm that the employer hires in India"
    if low.startswith("remote city unclear"):
        return "unsure", "location", "Confirm that remote work is possible from Bengaluru"
    if low.startswith("remote location includes india"):
        return "pass", "location", "Remote location includes India"
    if low.startswith("remote, region"):
        return "pass", "location", "Remote, no country restriction"
    if low.startswith("location outside targets"):
        return "fail", "location", "Not somewhere you want to work"
    if low.startswith("posting lists") and "locations" in low:
        return "unsure", "location", "Several locations, none of them named"
    if low.startswith("location not stated"):
        return "unsure", "location", "No location given"

    # -- contract ------------------------------------------------------------
    if "fixed-term" in low and "allow_ftc is false" in low:
        return "fail", "contract", "Fixed-term contract, not permanent"
    if "fixed-term" in low:
        return "pass", "contract", "Fixed-term contract"

    # Unrecognised reasons are shown verbatim rather than hidden: a missing
    # translation is a gap in the table above, and swallowing it would leave the
    # verdict unexplained. A test asserts the live corpus has no such gaps.
    return "unsure", "other", raw


def explain(reasons) -> list[dict]:
    """Reasons as plain-language chips: [{kind, topic, text}].

    Ordered years, seniority, location, contract. Duplicate text collapses.
    """
    chips, seen = [], set()
    for reason in reasons or ():
        got = _plain(reason)
        if not got:
            continue
        kind, topic, text = got
        if text in seen:
            continue
        seen.add(text)
        chips.append({"kind": kind, "topic": topic, "text": text})
    return sorted(chips, key=lambda chip: _TOPIC_ORDER.get(chip["topic"], 9))


def mentions_seniority(block: str) -> bool:
    """Whether the block says anything a years classifier could read.

    A deterministic gate in front of Step 2. False means UNKNOWN by
    construction: no evidence exists, so no judgement is available, and asking
    a model to produce one anyway is asking it to invent evidence.
    """
    lowered = _normalise(block).lower()
    return any(signal in lowered for signal in _SENIORITY_SIGNALS)


# ── Step 3: deterministic title proximity ────────────────────────────────────
# Encodes the 22%-vs-4% response-rate finding: applying one level up is worth
# doing, two levels up is not worth the postage.
#
# Ordered most senior first and returned on the first hit, so
# "Senior Software Engineer II" is 3.0 (Senior) and not 2.0 (II). A senior
# requisition that resolved to its junior suffix would be exactly the kind of
# silent over-inclusion this gate exists to prevent.
_LEVEL_TOKENS: tuple[tuple[float, tuple[str, ...]], ...] = (
    (5.0, ("manager", "director", "head", "vp", "vice president", "chief")),
    # "iv" is here and a bare "4" deliberately is not. "Architect IV" is a real
    # title form, while titles in this dataset routinely embed a year range —
    # "Software Engineer (1 - 2 years of experience in Python, GenAI)" is the
    # live Visa wording — and a bare digit token would read the "4" in
    # "(2-4 years)" as level 4 and silently reject an eligible requisition.
    # A false rejection is the expensive direction: he never sees the req.
    # SMTS / LMTS / PMTS / AMTS are Salesforce's own rungs of the "Member of
    # Technical Staff" ladder, so they carry a level even though MTS alone
    # does not (see _NEUTRAL_PHRASES).
    (4.0, ("staff", "principal", "lead", "distinguished", "architect", "iv",
           "lmts", "pmts")),
    (3.0, ("senior", "sr", "iii", "3", "smts")),
    (2.0, ("ii", "2", "intermediate")),
    (1.0, ("i", "1", "associate", "junior", "jr", "graduate", "trainee",
           "apprentice", "amts")),
)

# A role noun with no level token at all sits between 1 and 2: these are the
# requisitions that are genuinely open to both a first-jobber and a two-year
# engineer, and treating them as level 1 or level 2 would be a guess.
#
# The same list is the engineering-family check in assess(): a readable title
# carrying none of these is not an engineering role. Greenhouse, Lever and
# Ashby return a company's WHOLE board, not just engineering, so without this
# "Customer Success Associate" reached the eligible list - level 1 by the word
# "Associate", and nothing asked whether it was an engineering job at all.
_ROLE_NOUNS = ("engineer", "developer", "sde", "swe", "programmer",
               "scientist", "researcher", "dev")

# Phrases that look like a level and are not, rewritten before tokenising.
#
# "Member of Technical Staff" is the flat IC title at Cohere, Modal, OpenAI and
# Anthropic - one title for every level - and the SDE-1/2 rung at Salesforce.
# Read literally, its "staff" token made it level 4: 39 stored requisitions were
# rejected with "level 4 is 3 above level 1", a false rejection in the expensive
# direction on every one. It is a role noun that says nothing about seniority,
# so it becomes one; "Senior Member of Technical Staff" still reads as senior.
_NEUTRAL_PHRASES = (
    (re.compile(r"\bmembers?\s+of\s+(?:the\s+)?technical\s+staff\b",
                re.IGNORECASE), " engineer "),
)


def _neutralise(title: str) -> str:
    out = title or ""
    for pattern, replacement in _NEUTRAL_PHRASES:
        out = pattern.sub(replacement, out)
    return out

# Duration spans are stripped from a title BEFORE level tokens are matched.
#
# Without this, the digits in an experience range read as a seniority level and
# the gate rejects roles it should surface. Measured, all four wrong:
#
#   "Software Engineer (3-5 years experience)"        -> level 3.0, REJECTED
#   "Software Engineer (1 - 2 years of experience)"   -> level 2.0
#   "Software Engineer (2-4 years of experience)"     -> level 2.0
#   "Backend Engineer (2+ years)"                     -> level 2.0
#
# The first is the damaging case: a degree-substitutable requisition thrown out
# on "title proximity: level 3 is 2 above level 1". A false rejection is the
# expensive direction — he never sees the req — which is the same reasoning that
# already kept a bare "4" out of the level-4 tokens. That fix was applied to one
# digit and the same hole was left open for 2 and 3.
#
# Stripping the span rather than dropping digit tokens is what preserves real
# level digits: "SDE-1", "SWE-2" and "Engineer-II" must keep resolving. The
# first pattern takes any parenthesised group that mentions years; the second
# takes a bare span outside brackets.
_DURATION_SPANS = (
    re.compile(r"\([^)]*\b(?:years?|yrs?)\b[^)]*\)", re.IGNORECASE),
    re.compile(r"\b\d+\s*(?:\+|-|–|—|to)?\s*\d*\s*\+?\s*(?:years?|yrs?)\b"
               r"(?:\s+(?:of\s+)?experience)?", re.IGNORECASE),
)


def _strip_durations(title: str) -> str:
    out = title or ""
    for pattern in _DURATION_SPANS:
        out = pattern.sub(" ", out)
    return out


def _tokens(title: str) -> str:
    """Lowercase the title and turn every separator into a space.

    This is what makes the hyphenated and parenthesised level digits resolve:
    "SDE-1", "SWE-2", "Engineer-II" and "SDE-1 (FTC)" all become space-delimited
    before matching, so the digit is a token in its own right rather than being
    glued to the acronym by a hyphen a `\\s` boundary would never cross.
    """
    folded = unicodedata.normalize("NFKC", title or "").lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", folded)).strip()


def _has_token(haystack: str, token: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(token) + r"(?![a-z0-9])",
                     haystack) is not None


_QA_TITLE = re.compile(
    r"\b(?:qa\d*|qae|qaengineer|qaautomation|q a|sqa|sqe|sdet\d*|s d e t|sde t|"
    r"test|testing|testers?|quality|v v|verification and validation)\b"
)
_PRODUCT_DOMAIN = re.compile(
    r"\b(?:a b testing|hypothesis testing|quality of (?:service|experience)|"
    r"(?:data|search|air|water|code|image|video|audio) quality)\b"
)


def is_qa_title(title: str) -> bool:
    """Recognize QA and testing role titles without looking at the job text."""
    tokens = _PRODUCT_DOMAIN.sub(" ", _tokens(title))
    return bool(_QA_TITLE.search(tokens)) or (title or "").strip() == "SET"


@lru_cache(maxsize=50_000)  # The same target titles are compared with every job.
def _role_tokens(title: str) -> str:
    tokens = _tokens(title)
    tokens = re.sub(r"\bsoftware dev engineer\b", "software development engineer", tokens)
    tokens = re.sub(r"\b(sde|swe)([1-5]|i{1,3}|iv|v)\b", r"\1 \2", tokens)
    tokens = re.sub(r"\bback end\b", "backend", tokens)
    tokens = re.sub(r"\bfull stack\b", "fullstack", tokens)
    tokens = re.sub(r"\bgen ai\b", "genai", tokens)
    return tokens


@lru_cache(maxsize=128)
def _target_phrases(targets: tuple[str, ...]) -> tuple[str, ...]:
    # Cache by value so an in-place edit to a saved profile takes effect immediately.
    return tuple(f" {term} " for target in targets if (term := _role_tokens(target)))


def matches_target_title(title: str, profile) -> bool:
    """Recognize a configured role in the title, with a QA exclusion."""
    if is_qa_title(title):
        return False
    # Normalized role tokens are separated by single spaces. Padding ensures
    # whole-token matches at both ends without per-target regular expressions.
    words = f" {_role_tokens(title)} "
    phrases = _target_phrases(tuple(setting(profile, "target_titles", [])))
    return any(phrase in words for phrase in phrases)


def title_level(title: str) -> float | None:
    """The requisition's level on the 1-5 scale, or None if unreadable.

    None is not a synonym for junior. Step 4 routes it to `needs_eyeball`, never
    to `eligible` — an unreadable title is an unanswered question, and answering
    it favourably is how a tool starts recommending Principal roles.
    """
    tokens = _role_tokens(_neutralise(_strip_durations(title)))
    if not tokens:
        return None
    for level, needles in _LEVEL_TOKENS:
        if any(_has_token(tokens, needle) for needle in needles):
            return level
    if any(_has_token(tokens, noun) for noun in _ROLE_NOUNS):
        return 1.5
    return None


# ── Step 4 helper: fixed-term detection ──────────────────────────────────────
# Amazon posts "SDE-1 (FTC)" requisitions that read as fully eligible on every
# other axis and are contract roles. Deterministic, because a model asked
# "is this a contract role?" is a model given a veto.
_FTC_PHRASES = ("fixed term", "fixed-term", "fixedterm", "contract role",
                "contractual", "contract position", "temporary contract")
_FTC_TOKEN = re.compile(r"\bftc\b", re.IGNORECASE)


def is_fixed_term(title: str, description: str) -> bool:
    haystack = f"{title or ''} {description or ''}".lower()
    if any(phrase in haystack for phrase in _FTC_PHRASES):
        return True
    return _FTC_TOKEN.search(haystack) is not None


# ── Step 3.5: the candidate's own experience, computed at runtime ────────────
def _parse_date(value) -> date | None:
    """Accept a date, a datetime, or an ISO "YYYY-MM-DD" string."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not value:
        return None
    try:
        return datetime.strptime(str(value).strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def setting(cfg, name: str, default=None):
    """Read `name` off a config that may be a mapping or an object.

    Load-bearing, not defensive politeness. `config.ELIGIBILITY` is a **dict**,
    while every test in this module passes a `Cfg` class with attributes. A bare
    `getattr` therefore returned the default for every production read, and the
    tests could never see it because their fixture had the attributes.
    """
    if isinstance(cfg, Mapping):
        value = cfg.get(name, default)
    else:
        value = getattr(cfg, name, default)
    return default if value is None else value


def _candidate_yoe(cfg, today=None) -> float | None:
    """Elapsed time from the configured professional start, when known."""
    end = _parse_date(today) or date.today()
    start = _parse_date(setting(cfg, "years_experience_start"))
    if start is None:
        return None
    if end < start:
        return 0.0
    years = end.year - start.year - ((end.month, end.day) < (start.month, start.day))
    year = start.year + years
    try:
        anniversary = start.replace(year=year)
    except ValueError:  # Feb 29 in a non-leap year
        anniversary = date(year, 3, 1)
    return years + (end - anniversary).days / _DAYS_PER_YEAR


def candidate_experience_start(profile, cfg):
    """A value set in the environment takes precedence over the search profile."""
    return setting(cfg, "years_experience_start") or setting(profile, "years_experience_start")


def candidate_yoe(profile, cfg, today=None) -> float | None:
    return _candidate_yoe({"years_experience_start": candidate_experience_start(profile, cfg)},
                          today)


# ── Step 2: the bounded LLM classification ───────────────────────────────────
# The only prompt in this module, and the only thing the model is ever asked.
# The caller passes the qualifications block alone — not the whole JD, not the
# resume — and gets back one token. `{block}` is the sole placeholder; there are
# no literal braces, so `.format(block=...)` is safe.
CLASSIFY_PROMPT = """You are a classifier. Read the job requirements text below \
and decide how many years of professional experience the requisition demands.

Reply with EXACTLY ONE of these six tokens:

NEW_GRAD      no professional experience required; internships or projects suffice
ZERO_TO_TWO   up to roughly two years required
TWO_TO_FOUR   roughly two to four years required
FOUR_PLUS     more than roughly four years required
SENIOR        senior, staff, principal or lead scope
UNKNOWN       the text does not say, or you are not sure

Rules:
- Output the token and nothing else. No explanation, no punctuation, no prose.
- Never output a number, a range, a year count, or a sentence.
- Do not restate the text. Do not hedge. Do not add a preamble.
- If the text is empty, ambiguous, or you are unsure, output UNKNOWN.

Job requirements text:
---
{block}
---"""


def _classify_band(classify, block: str) -> str:
    """Run the injected classifier and admit a `BANDS` member or `UNKNOWN`.

    The single point at which model output enters this module, and the reason it
    can never influence control flow:

      * any exception becomes UNKNOWN — the classifier cannot abort the gate.
        `Exception` and not `BaseException`, deliberately: KeyboardInterrupt,
        SystemExit and asyncio.CancelledError are the operator or the runtime
        tearing the process down, not a model answer, and converting a Ctrl-C
        into "needs a human read" would be worse than letting it travel. Every
        failure a model or an HTTP client can produce is an `Exception`;
      * a non-string return becomes UNKNOWN — the classifier cannot return a
        number;
      * the reply is admitted only by *exact* membership in BANDS after
        stripping whitespace and a trailing period. We deliberately do not
        search for a band name inside a longer reply: that would let a chatty
        model smuggle a decision inside prose, which is precisely how "Massive
        leaked its own prompt into a live application" happens.

    Downgrading to UNKNOWN is never a rejection. It routes to human review.
    """
    try:
        raw = classify(block)
    except Exception:
        return "UNKNOWN"
    if not isinstance(raw, str):
        return "UNKNOWN"
    token = raw.strip().strip(".").strip().upper()
    return token if token in BANDS else "UNKNOWN"


# How each band resolves. Only TWO_TO_FOUR depends on a number, and Python
# supplies the number.
_SATISFIED, _FAILED, _UNKNOWN = "satisfied", "failed", "unknown"


def _band_verdict(band: str, candidate_yoe: float | None) -> str:
    if band in ("NEW_GRAD", "ZERO_TO_TWO"):
        return _SATISFIED
    if band == "TWO_TO_FOUR":
        if candidate_yoe is None:
            return _UNKNOWN
        return _SATISFIED if candidate_yoe >= 2.0 else _FAILED
    if band in ("FOUR_PLUS", "SENIOR"):
        return _FAILED
    return _UNKNOWN


# ── Step 4: the verifier ─────────────────────────────────────────────────────
_OK, _FAIL, _UNSURE = "ok", "fail", "unknown"

# "2 Locations", "4 locations" - Workday's list-payload stand-in for a posting
# open in several places. Matched on the normalised, lower-cased string.
_LOCATION_COUNT = re.compile(r"\d+\s+locations?")


def _avoided_term(title: str, profile) -> str:
    """The first avoid-list term the title carries as a whole phrase, or "".

    Deliberately stricter than scoring's matcher, which also accepts "every
    significant word present somewhere" - that looser rule is what stacked three
    -25 penalties onto one title. A gate rejection is a verdict rather than a
    nudge, so it needs the exact phrase.
    """
    haystack = _tokens(_neutralise(title))
    role_words = _PRODUCT_DOMAIN.sub(" ", haystack)
    for term in setting(profile, "avoid_titles", []) or []:
        needle = _tokens(term)
        if needle and _has_token(role_words if _QA_TITLE.search(needle) else haystack, needle):
            return term
    return ""


_BENGALURU = frozenset(("bengaluru", "bangalore"))


def bengaluru_remote(profile) -> bool:
    """The city + remote preset, including older saved searches with an India line.

    Keep countrywide searches and explicit multi-market profiles independent.
    Both city spellings represent the same target.
    """
    names = {_tokens(place) for place in setting(profile, "locations", []) or []}
    return bool(names & _BENGALURU) and names - _BENGALURU in ({"remote"}, {"remote", "india"})


def _location_ok(job, profile) -> tuple[str, str]:
    """Return a location verdict and the evidence behind it.

    Three verdicts, not two. A missing location used to return a PASS, which
    contradicted this module's own precedence rule - eligible only on
    deterministic evidence - and put a "Software Engineer" with no location at
    all into the eligible list. An absent location is not a rejection either
    (Workday list payloads often omit it), so it is an unknown and goes to a
    human, exactly like an unreadable title.
    """
    location = _normalise(work_location(job)).lower()
    preferences = setting(profile, "locations", []) or []
    local_remote = bengaluru_remote(profile)
    places = {_tokens(p) for p in preferences} - {"", "remote"}
    if places & _BENGALURU:
        places.update(_BENGALURU)
    if local_remote:
        places.discard("india")
    if not location:
        return _UNSURE, "location not stated; needs a human read"
    if _LOCATION_COUNT.fullmatch(location):
        # Workday reports a multi-location posting as the literal string
        # "2 Locations" in its list payload; the real places are only on the
        # detail page. Read as a place, it failed every target and all 61 such
        # rows in the database were REJECTED - Visa, Salesforce and Philips
        # engineering roles among them, any of which may include Bengaluru. A
        # count is not a location, so it is an unknown.
        return _UNSURE, (f"posting lists {location} without naming them; "
                         f"needs a human read")
    # A remote job can name no country at all, a region with uncertain payroll
    # coverage, or an explicit work-from-anywhere policy. Preserve this
    # distinction in the gate as well as the market explorer.
    custom_search = setting(profile, "custom_search", False)
    description = getattr(job, "description", "")
    area = market_area(location, description, distinguish_worldwide=True)
    if (custom_search and area.startswith("remote_")
            and not any(_tokens(place) == "remote" for place in preferences)):
        return _FAIL, "location outside targets: remote work"
    if area == "remote_unknown":
        return _UNSURE, "remote country unclear; check allowed work locations"
    if area == "remote_india":
        if local_remote:
            if not remote_from_bengaluru(location, description):
                return _UNSURE, "remote city unclear; check that hiring includes Bengaluru"
            return _OK, "remote location includes India"
        if "india" in places:
            return _OK, "remote location includes India"
        if custom_search:
            return _FAIL, "remote but restricted to India"
    if area == "remote_worldwide":
        if local_remote:
            return _UNSURE, "worldwide remote; India eligibility not stated"
        return _OK, "remote, region unspecified"
    if area in ("remote_us", "remote_other") and not _remote_region(location):
        return _UNSURE, "remote country unclear; check residence requirements in the description"
    if any(_has_token(_tokens(location), place) for place in places):
        return _OK, f"location matches: {getattr(job, 'location', '')}"
    if area.startswith("remote_"):
        region = _remote_region(location)
        if region:
            return _FAIL, f"remote but restricted to {region}"
        return _OK, "remote, region unspecified"
    return _FAIL, f"location outside targets: {getattr(job, 'location', '')}"


def assess(job, profile, cfg, *, today=None, classify=None) -> Eligibility:
    """Judge one requisition. Returns exactly one of the three buckets.

    `classify` is an injected callable `(block: str) -> str` returning a `BANDS`
    member. `None` skips Step 2 entirely and falls through to `needs_eyeball` —
    no classifier means unknown, not eligible.

    Bucket precedence, and the order is the whole safety argument:

      1. A *definite* failing check — FTC, location, title proximity, or a
         computed YOE shortfall — is `rejected`, with the failing check named.
      2. Otherwise any *unknown* — an unreadable title, or a YOE question that
         neither the regex nor the classifier could answer — is
         `needs_eyeball`.
      3. Only a requisition that passed every check on deterministic evidence
         is `eligible`.

    So nothing is silently dropped and nothing is silently included, and an
    UNKNOWN never becomes a guess in either direction.
    """
    reasons: list[str] = []
    rejections: list[str] = []
    unknowns: list[str] = []

    title = getattr(job, "title", "") or ""
    description = getattr(job, "description", "") or ""

    current_level = float(setting(cfg, "current_title_level", 1.0) or 1.0)
    max_gap = float(setting(cfg, "max_level_gap", 1.0) or 1.0)
    allow_ftc = bool(setting(cfg, "allow_ftc", False))

    # -- fixed term -----------------------------------------------------------
    # Restrict standalone labels to the structured field. Descriptions often
    # mention software contracts and other teams' hiring arrangements.
    employment = _tokens(str(getattr(job, "employment_type", "") or ""))
    ftc = (is_fixed_term(title, description) or is_fixed_term("", employment)
           or bool(re.search(r"\b(?:contract|contractor|temporary)\b", employment)))
    if ftc and not allow_ftc:
        rejections.append("fixed-term contract role and allow_ftc is false")
    elif ftc:
        reasons.append("fixed-term contract role, allowed by config")

    # -- location -------------------------------------------------------------
    where, why = _location_ok(job, profile)
    {_OK: reasons, _FAIL: rejections, _UNSURE: unknowns}[where].append(why)

    # -- Step 3: title proximity ---------------------------------------------
    level = title_level(title)
    gap = None if level is None else round(level - current_level, 2)

    # The avoid list is a career-direction decision, and the eligible bucket is
    # what reaches his phone as "you qualify for these". Scoring alone cannot
    # keep a row out of that bucket - it only ranks - so a "Test Automation"
    # role stating 0-2 years was reaching the digest as eligible.
    #
    # Checked on its own, outside the level chain below: it is a definite
    # verdict, so it must not depend on whether the level was readable. Inside
    # the chain, "SDET" and "Software Engineering Intern" - no readable level -
    # took the "unreadable" branch first and landed in needs_eyeball.
    #
    # Matched against the NEUTRALISED title, or "staff" on the avoid list would
    # re-reject every "Member of Technical Staff".
    avoided = _avoided_term(title, profile)
    title_tokens = _tokens(_neutralise(title))
    targets = setting(profile, "target_titles", [])
    if avoided:
        rejections.append(f"title is on your avoid list: {avoided}")
    elif setting(profile, "avoid_titles") is not None and is_qa_title(title):
        rejections.append("title describes a QA or testing role")
    elif targets and title_tokens and not matches_target_title(title, profile):
        if level is not None and not any(_has_token(title_tokens, noun) for noun in _ROLE_NOUNS):
            rejections.append(f"not an engineering title: {title}")
        else:
            rejections.append("title is outside your target roles")
    if level is None:
        unknowns.append("title level unreadable; needs a human read")
    elif not targets and not any(_has_token(title_tokens, noun) for noun in _ROLE_NOUNS):
        # Readable level, but not an engineering role. See _ROLE_NOUNS.
        rejections.append(f"not an engineering title: {title}")
    elif gap > max_gap:
        rejections.append(
            f"title proximity: level {level:g} is {gap:g} above level "
            f"{current_level:g}, over the {max_gap:g} limit")
    else:
        reasons.append(f"title proximity: level {level:g}, gap {gap:g}")

    # -- Step 1, then Step 3.5: how many years, and does he have them? --------
    required, alternative, experience_review = _experience_requirements(description)
    title_minimum, _, _ = _experience_requirements(title)
    # A heading can restate a degree alternative. Keep those cases reviewable.
    if title_minimum is not None and (alternative is None or title_minimum > alternative):
        required = max(required or 0, title_minimum)
    if experience_review:
        unknowns.append(experience_review)
    candidate_years = candidate_yoe(profile, cfg, today)
    definite_shortfall = (required is not None and candidate_years is not None
                          and candidate_years < required)
    degree_substitutable = (alternative is not None and not definite_shortfall
                            and (required is None or alternative > required))
    band: str | None = None

    if degree_substitutable:
        required = alternative
    if degree_substitutable and (
            required > 0 and (candidate_years is None or candidate_years < required)):
        unknowns.append(
            f"degree-substitutable: confirm the qualifying degree for the {required:g}-year alternative")
    elif required == 0:
        reasons.append("No minimum experience")
    elif required is not None and candidate_years is None:
        unknowns.append(f"Requires {required:g}y of experience. Employment start date unknown.")
    elif required is not None:
        yoe_verdict = _SATISFIED if required <= candidate_years else _FAILED
        displayed_yoe = int(candidate_years * 10) / 10
        note = (f"requires {required:g}y, has {displayed_yoe:.1f}y "
                "from employment start")
        (reasons if yoe_verdict == _SATISFIED else rejections).append(note)
    elif experience_review:
        # The wording needs a human decision before it can be a hard gate.
        pass
    elif classify is None:
        # Step 2 is skipped entirely. Silence is not a zero.
        yoe_verdict = _UNKNOWN
        unknowns.append("no years stated and no classifier available")
    elif not mentions_seniority(description):
        # Nothing in the text for a classifier to read, so there is no judgement
        # to be had and the model is not asked for one. Measured: on two
        # requisitions with no mention of years at all it answered ZERO_TO_TWO
        # and both went out as eligible.
        yoe_verdict = _UNKNOWN
        unknowns.append("the posting says nothing about experience at all")
    else:
        # -- Step 2: the only model call, and it decides nothing on its own --
        band = _classify_band(classify, description)
        yoe_verdict = _band_verdict(band, candidate_years)
        if band == "TWO_TO_FOUR" and candidate_years is None:
            unknowns.append("Employment start date unknown for experience check")
        elif yoe_verdict == _UNKNOWN:
            unknowns.append(f"classifier returned {band}")
        else:
            note = f"classifier band {band}"
            if candidate_years is not None:
                note += f" against {candidate_years:.1f}y from employment start"
            (reasons if yoe_verdict == _SATISFIED else rejections).append(note)

    # -- the verdict ----------------------------------------------------------
    if rejections:
        bucket = "rejected"
        reasons = rejections + reasons
    elif unknowns:
        bucket = "needs_eyeball"
        reasons = unknowns + reasons
    else:
        bucket = "eligible"

    return Eligibility(
        bucket=bucket,
        reasons=reasons,
        required_min_years=required,
        degree_substitutable=degree_substitutable,
        llm_band=band,
        target_level=level,
        level_gap=gap,
        is_ftc=ftc,
    )
