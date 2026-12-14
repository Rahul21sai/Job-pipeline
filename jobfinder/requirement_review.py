"""Compare a captured posting to one approved Studio version, without writes or model calls.

This is a reading aid. It cannot change eligibility, grant approval or claim that a
candidate lacks experience just because an approved résumé omits it.
"""

from __future__ import annotations

import re

from . import catalog, eligibility, resume_workspace as studio, scoring, tracker_answers

_MAX_ROWS = 24
_MAX_LINE = 420
_SECTION = re.compile(
    r"^(?:(?P<preferred>preferred|(?:nice|good)[- ]to[- ]haves?|bonus|optional|desirable)"
    r"(?: (?:qualifications?|requirements?|skills?|experience|points))?|"
    r"(?P<required>(?:(?:minimum|required|basic|essential|mandatory|technical|key|core)"
    r"(?: (?:qualifications?|requirements?|skills?|experience))?|requirements?|qualifications?|"
    r"skills|must[- ]haves?|what you(?:['’]ll| will) (?:need|bring)|what we(?:['’]re| are) looking for))|"
    r"(?P<other>about (?:us|the company|the role)|who we are|company overview|responsibilities|"
    r"what you(?:['’]ll| will) do|benefits|perks|compensation|what we offer|how to apply))"
    r"\s*(?::|$)", re.I,
)
_CLAUSE = re.compile(r"[\n;•▪‣]+|(?<=[.!?])\s+|,\s+(?=(?:preferred|required|optional|bonus)\s*:)", re.I)
_REQUIRED = re.compile(r"\b(?:must|require|required|mandatory|essential|need to|at least|minimum)\b", re.I)
_QUALIFICATION = re.compile(
    r"\b(?:experience|proficien(?:cy|t)|knowledge|understanding|familiarity|hands[- ]on|"
    r"bachelor|degree|skilled in|fluency|strong skills)\b", re.I,
)
_DURATION = re.compile(
    r"\b(\d{1,2}(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten)\s*"
    r"(?:\+|(?:to|[-–—])\s*\d{1,2})?\s*[- ]?(?:years?|yrs?)\b", re.I,
)
_NUMBERS = "zero one two three four five six seven eight nine ten".split()
_SKILLS = catalog._SKILLS + (
    "RESTful APIs", "APIs", "Microservices", "Distributed systems",
    "CI/CD", "Machine learning", "Generative AI", "NLP",
)
_ACTION = re.compile(
    r"\b(?:built|led|wrote|shipped|created|used|developed|deployed|engineered|implemented|"
    r"designed|maintained|operated|managed|scaled|ran|supported|integrated|automated|"
    r"trained|evaluated|migrated|delivered|optimized|worked|programmed|experience (?:in|with))\b"
)
_UNCERTAIN = re.compile(
    r"\b(?:no|not|never|without|limited|only|(?<!machine )(?<!deep )learning|tutorials?|studied|courses?|training|"
    r"coursework|classroom|workshops?|planned|planning|exploring|demo|mock|sandbox|"
    r"non[- ]?production|less than|under|up to|almost|nearly|aim to|intend to|would like|"
    r"hope to|prototype|simulated|practice|began studying|familiarizing)\b"
)
_CONTACT = re.compile(
    r"@|https?://|www\.|linkedin\.com|github\.com|\b(?:phone|e-?mail|address|contact)\s*:"
    r"|(?:\d[ +.()-]*){9,}", re.I,
)
# Match a narrow set of simple statements. New constraints stay visible for review.
_FILLER = set("a an in on and of the to at least you have with for minimum required mandatory "
              "preferred optional must need experience using working development building "
              "operating production plus is are skills hands".split())


def _requirements(job):
    """Use captured wording only. Handle headings on separate lines and inline labels."""
    seen = set()
    rows = []
    truncated = False
    for field in ("requirements", "description"):
        source = job.get(field) or ""
        group = "required" if field == "requirements" else None
        if len(source) > 65_000:
            truncated = True
        for raw in _CLAUSE.split(source[:65_000]):
            text = studio._BULLET.sub("", raw.strip().lstrip("#* ").strip())
            heading = _SECTION.match(text)
            if heading:
                group = heading.lastgroup
                text = text[heading.end():].strip()
            if not text or group == "other":
                continue
            if len(text) > _MAX_LINE:
                truncated = True
                continue
            key = scoring._normalise(text).rstrip(".")
            if key in seen or re.match(r"^(?:we(?! require\b)|our|the company|the team)\b", key):
                continue
            if group == "preferred" or eligibility._PREFERENCE.search(text):
                kind = "preferred"
            elif _REQUIRED.search(text):
                kind = "required"
            elif group:
                kind = group
            elif _QUALIFICATION.search(text) or _DURATION.search(text) or (
                len(text.split()) <= 4 and catalog._skills(text, _SKILLS)
            ):
                kind = "required"
            else:
                continue
            if len(rows) == _MAX_ROWS:
                return rows, True
            rows.append((kind, text))
            seen.add(key)
    return rows, truncated


def latest_version(conn, job):
    """Use the same approved or pending version throughout a single job review."""
    if job.get("identity_review"):
        return None
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='resume_versions'").fetchone():
        versions = studio._history(conn, job)
        if versions:
            return studio._get(conn, versions[0]["id"])
    return None


def _version(job, row):
    if job.get("identity_review"):
        return "ambiguous", None, "", "Resolve the employer and posting identity before comparing."
    if row is None:
        return "missing", None, "", "Prepare and approve a résumé for this job to see supporting lines."
    ident = row["id"]
    try:
        changed = studio.posting_changed(job, row)
    except (ValueError, TypeError, AttributeError):
        changed = True
    if changed:
        return "stale", ident, "", "The posting changed. Review a new version in Studio."
    if row["approved_at"]:
        return "ready", ident, row["draft"], "Evidence comes from the latest approved résumé for this job."
    return "unapproved", ident, "", "Review and approve the latest draft to compare its evidence."


def _lines(draft):
    """Keep only relevant quotes. A duration in a separate sentence cannot prove a skill."""
    for number, raw in enumerate(draft.splitlines(), 1):
        clean = scoring._normalise(raw)
        if (len(raw) > _MAX_LINE or _CONTACT.search(clean) or tracker_answers._SECRETS.search(raw)
                or tracker_answers._PROTECTED.search(clean)):
            continue
        for part in _CLAUSE.split(clean):
            skills = set(catalog._skills(part, _SKILLS))
            if skills:
                yield number, raw, part, skills


def _years(text):
    values = [m[1] for m in _DURATION.finditer(text)]
    return [float(value) if value[0].isdigit() else _NUMBERS.index(value) for value in values]


def _assess(text, terms, line, hits):
    if _UNCERTAIN.search(line) or not _ACTION.search(line):
        return "partial", "This line mentions a skill without establishing the requested work."
    if terms - hits:
        return "partial", "This line does not cover every skill in the requirement."
    if re.search(r"\bproduction\b", text) and not re.search(r"\bproduction\b", line):
        return "partial", "Production use is not stated on this line."
    minimum = _years(text)
    if minimum:
        duration = _years(line)
        if len(duration) != 1 or len(minimum) != 1:
            return "partial", "Confirm how long this work lasted."
        if duration[0] < minimum[0]:
            return "partial", "The stated duration falls below the requested minimum. Check other experience."
        # A period attached to Java does not establish time with Kafka,
        # even if both appear in the same résumé line.
        if len(hits) > 1:
            requested = next(part for part in re.split(r"\band\b", text) if _DURATION.search(part))
            reported = next(part for part in re.split(r"\band\b", line) if _DURATION.search(part))
            scoped = set(catalog._skills(requested, _SKILLS))
            if not scoped or scoped != set(catalog._skills(reported, _SKILLS)):
                return "partial", "Confirm which skill the stated duration covers."
            if "production" in requested and "production" not in reported:
                return "partial", "Confirm the duration of production work."
    # An unrecognized constraint, proficiency level or alternative needs human judgment.
    remaining = _DURATION.sub("", text)
    for term in sorted(terms, key=len, reverse=True):
        remaining = remaining.replace(term.lower(), "")
    if set(re.findall(r"\w+", remaining)) - _FILLER:
        return "partial", "The skills appear here. Confirm the remaining conditions in the posting."
    return "supported", "This approved line describes the requested work. Verify the context."


def _match(text, lines):
    text = scoring._normalise(text)
    terms = set(catalog._skills(text, _SKILLS))
    if not terms:
        return "unverified", "Review this requirement directly. It needs more than a skill match.", None, None
    best = None
    for number, raw, line, skills in lines:
        shared = len(terms & skills)
        if not shared:
            continue
        status, reason = _assess(text, terms, line, skills)
        rank = (status == "supported", shared, not _UNCERTAIN.search(line), bool(_ACTION.search(line)))
        if best is None or rank > best[0]:
            best = rank, (status, reason, raw, number)
    if best:
        return best[1]
    return "missing", "No matching work example found in this version. Confirm any missing experience.", None, None


def review(job, latest, *, refresh_required=False):
    """Return private, read-only detail for the full catalog row and its verified aliases."""
    state, version, draft, note = _version(job, latest)
    if refresh_required and state != "ambiguous":
        state, draft, note = "stale", "", "Recheck the employer posting before using résumé evidence."
    requirements, truncated = _requirements(job)
    if job.get("description_is_summary"):
        note += " Only a summary is available. Check the full employer posting."
    if not requirements:
        note += " No clear requirements found in the captured text."
    if truncated:
        note += " Some text was omitted. Check the full posting."
    lines = list(_lines(draft))
    rows = []
    for kind, text in requirements:
        if state == "ready":
            status, reason, evidence, line = _match(text, lines)
        else:
            status, reason, evidence, line = "unverified", "Waiting for a current approved résumé.", None, None
        rows.append(dict(kind=kind, text=text, status=status, reason=reason, evidence=evidence, line=line))
    return dict(state=state, version=version, requirements=rows, note=note, truncated=truncated)
