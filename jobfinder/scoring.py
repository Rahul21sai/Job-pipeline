"""Deterministic scoring. No API calls, so it is free to run on every posting.

  ats_coverage  how much of the JD's vocabulary the tailored resume actually
                carries. The master prompt had no feedback signal at all, so
                there was no way to know whether tailoring did anything.
  fit_score     how well a discovered posting matches the profile, used to rank
                `jf find` output before spending tokens on it.
"""
from __future__ import annotations

import re
import unicodedata

# Keyword phrases are matched on word boundaries so "Go" does not match
# "Google" and "R" does not match every word containing r.
_WORD = re.compile(r"[A-Za-z0-9+#.]+")


def _normalise(text: str) -> str:
    """Lowercase, collapse whitespace, and decompose typographic ligatures.

    The NFKC pass is load-bearing, not cosmetic. LaTeX renders "fi" and "fl" as
    the single glyphs U+FB01 and U+FB02, so text extracted from the compiled PDF
    contains "Certiﬁed", "workﬂows" and "classiﬁes". Without normalising, those
    words are present in the resume yet score as missing, and the coverage
    number is silently understated.
    """
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text).lower())


def _contains_phrase(haystack: str, phrase: str) -> bool:
    # Both sides go through _normalise: a JD pasted from a PDF can itself carry
    # ligatures, so normalising only the resume would still miss.
    phrase = _normalise(phrase).strip()
    if not phrase:
        return False
    pattern = r"(?<![A-Za-z0-9])" + re.escape(phrase) + r"(?![A-Za-z0-9])"
    # A literal must occur before a boundary check can match. Most skills are
    # absent from any one full job description, especially in broad scans.
    if phrase in haystack and re.search(pattern, haystack):
        return True
    # Multi-word phrases also count if every significant word is present, so
    # "REST API design" matches a resume saying "designed REST APIs".
    words = [w for w in _WORD.findall(phrase) if len(w) > 2]
    if len(words) > 1:
        return all(
            w in haystack and re.search(
                r"(?<![A-Za-z0-9])" + re.escape(w) + r"[a-z]{0,3}(?![A-Za-z0-9])", haystack)
            for w in words
        )
    return False


def _contains_literal(haystack: str, phrase: str) -> bool:
    """Match a contiguous phrase in normalized text, including symbols in names."""
    phrase = _normalise(phrase).strip()
    if not phrase:
        return False
    pattern = r"(?<![\w+#])" + re.escape(phrase) + r"(?![\w+#])"
    return bool(re.search(pattern, haystack))


def ats_coverage(resume_text: str,
                 keywords: list[str]) -> tuple[float, list[str], list[str]]:
    """(percentage, matched, missing) for literal JD keywords in the resume text.

    Run against text extracted from the compiled PDF, not the .tex source — the
    goal is what a parser actually sees.
    """
    if not keywords:
        return 0.0, [], []
    haystack = _normalise(resume_text)
    keywords = list(keywords)
    matched, missing = [], []
    for keyword in keywords:
        (matched if _contains_literal(haystack, keyword) else missing).append(keyword)
    return round(100.0 * len(matched) / len(keywords), 1), matched, missing


# ── Job fit ──────────────────────────────────────────────────────────────────
# Signals that the posting is out of range for an early-career candidate.
SENIORITY_BLOCKERS = (
    "staff engineer", "principal engineer", "distinguished engineer",
    "engineering manager", "director of engineering", "vp of engineering",
    "head of engineering", "architect iv", "10+ years", "12+ years",
    "15+ years", "8+ years", "7+ years",
)
SENIORITY_STRETCH = ("senior ", "sr. ", "sr ", "lead ", "5+ years", "6+ years")
JUNIOR_SIGNALS = (
    "new grad", "graduate", "entry level", "entry-level", "junior",
    "associate", "0-2 years", "1-3 years", "2+ years", "fresher",
    "early career", "university grad",
)

# Tokens that mark a title as QA/test/release-automation work. Used only to
# withhold the JUNIOR_SIGNALS bonus, never to add a penalty of their own — the
# penalty is profile.avoid_titles' -25, which carries the same terms.
#
# Why the bonus has to be withheld rather than just outweighed: "Associate
# Software Engineer - Test Automation" is a genuine early-career role, so
# "associate" is a true signal, and it is the *combination* of a true
# early-career signal with QA content that made a role in the career direction
# being left rank level with the best real SWE role in `jf find`. Either signal
# alone is fine, so neither alone is what gets suppressed: a plain "Associate
# Software Engineer" with no QA token keeps its +12.
QA_TOKENS = ("test automation", "sdet", "test engineer", "quality engineer",
             "quality assurance", "release engineer", "automation engineer",
             "automation platform", "qa ")

# Noise words that appear alongside "remote" without naming a region.
_REMOTE_FILLER = {"remote", "remotely", "fully", "hybrid", "onsite", "office",
                  "optional", "friendly", "first", "or", "and", "any",
                  "anywhere", "flexible", "distributed", "global", "worldwide",
                  "multiple", "locations", "various", "other", "eligible"}


def _remote_region(location: str) -> str:
    """The region a remote posting is restricted to, or "" if unrestricted.

    "Remote - United States" -> "united states";  "Remote" -> "".
    """
    stripped = re.sub(r"[^a-z ]+", " ", location)
    words = [w for w in stripped.split()
             if w not in _REMOTE_FILLER and len(w) > 1]
    return " ".join(words).strip()


def fit_score(job, profile) -> tuple[float, list[str]]:
    """0-100 with the reasons. Cheap heuristics only; the LLM is not involved.

    profile needs: target_titles, skills, locations, avoid_titles.
    """
    haystack = _normalise(f"{job.title} {job.description or ''}")
    title = _normalise(job.title)
    reasons: list[str] = []
    score = 40.0  # neutral starting point

    # Title match against the target roles carries the most weight.
    title_hits = [t for t in profile.target_titles
                  if _contains_phrase(title, t)]
    if title_hits:
        score += 22
        reasons.append(f"title matches target: {title_hits[0]}")
    elif any(_contains_phrase(haystack, t) for t in profile.target_titles):
        score += 8
        reasons.append("target role named in the description")
    else:
        score -= 12
        reasons.append("title does not match any target role")

    # Skill overlap.
    hits = [s for s in profile.skills if _contains_phrase(haystack, s)]
    if profile.skills:
        ratio = len(hits) / len(profile.skills)
        score += min(24.0, ratio * 60)
        if hits:
            reasons.append(f"{len(hits)} profile skills present: "
                           f"{', '.join(hits[:6])}"
                           + (" ..." if len(hits) > 6 else ""))

    # Seniority.
    if any(b in haystack for b in SENIORITY_BLOCKERS):
        score -= 30
        reasons.append("posting reads as senior/staff level")
    elif any(s in title for s in SENIORITY_STRETCH):
        score -= 10
        reasons.append("title suggests a stretch on seniority")
    # The title is padded so the "qa " token also catches a title that *ends* in
    # QA ("Associate Software Engineer, QA"); unpadded it only matches mid-title.
    junior = any(j in haystack for j in JUNIOR_SIGNALS)
    qa_flavoured = any(tok in f"{title} " for tok in QA_TOKENS)
    if junior and not qa_flavoured:
        score += 12
        reasons.append("explicitly early-career friendly")
    elif junior:
        # Said out loud rather than silently dropping 12 points, so the ranking
        # stays explicable from the reasons alone.
        reasons.append("early-career bonus withheld: the title is also "
                       "QA/test-automation")

    # Location. "Remote" is not automatically good: "Remote - United States"
    # is a hard no for a Bengaluru-based candidate, and scoring it as generic
    # remote floats ineligible roles to the top of the list.
    location = _normalise(job.location or "")
    if profile.locations:
        # "Remote" is excluded from the place-match test even though it appears
        # in profile.locations. Otherwise "Remote - United States" matches on
        # the word "remote" and scores as an eligible location, which is the
        # exact failure this block exists to prevent.
        places = [loc for loc in profile.locations
                  if loc.strip().lower() != "remote"]
        eligible = any(_contains_phrase(location, loc) for loc in places)
        if eligible:
            score += 10
            reasons.append(f"location matches: {job.location}")
        elif "remote" in location:
            region = _remote_region(location)
            if region:
                score -= 22
                reasons.append(f"remote but restricted to {region} — "
                               f"likely not eligible")
            else:
                score += 4
                reasons.append("remote, region unspecified")
        elif location:
            score -= 14
            reasons.append(f"location outside targets: {job.location}")
        elif "remote" in haystack:
            score += 2
            reasons.append("description mentions remote")

    for avoid in profile.avoid_titles:
        if _contains_phrase(title, avoid):
            score -= 25
            reasons.append(f"title contains avoided term: {avoid}")

    if not (job.description or "").strip():
        # Informational only, not a penalty. Greenhouse boards are fetched
        # without ?content=true for speed, so a missing description is a
        # property of the source, not of the job — penalising it would push
        # every Greenhouse posting below every Lever one for no real reason.
        reasons.append("title-only match; the JD is fetched when you apply")

    return round(max(0.0, min(100.0, score)), 1), reasons
