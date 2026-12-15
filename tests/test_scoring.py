"""Fit scoring. The location rules matter most: they decide whether the top of
`jf find` is worth reading."""
from dataclasses import dataclass, field

import pytest

from jobfinder import scoring
from jobfinder.scoring import fit_score


@dataclass
class FakeJob:
    title: str = "Software Engineer"
    description: str = "Java, Python, REST APIs, AWS"
    location: str = "Bengaluru, India"


@dataclass
class FakeProfile:
    target_titles: list = field(default_factory=lambda: [
        "Software Engineer", "Backend Engineer", "AI Engineer"])
    skills: list = field(default_factory=lambda: [
        "Java", "Python", "REST APIs", "AWS", "MongoDB"])
    locations: list = field(default_factory=lambda: [
        "Bengaluru", "Bangalore", "Hyderabad", "India", "Remote"])
    avoid_titles: list = field(default_factory=lambda: [
        "sales", "manager", "staff", "principal"])


@pytest.fixture
def profile():
    return FakeProfile()


@pytest.mark.parametrize("phrase,text,expected", [
    ("Go", "Google", False), ("C++", "use C++", True),
    ("Backend Engineer", "engineers building backend services", True),
    ("Backend Engineer", "engineers building frontends", False),
    ("REST API design", "designed REST APIs", True),
    ("office", "oﬃce", True),
])
def test_literal_prefilter_preserves_boundaries_and_multiword_fallback(phrase, text, expected):
    assert scoring._contains_phrase(scoring._normalise(text), phrase) is expected


class TestRemoteRegionDetection:
    @pytest.mark.parametrize("location,expected", [
        ("remote", ""),
        ("fully remote", ""),
        ("remote - anywhere", ""),
        ("remote (flexible)", ""),
        ("remote - united states", "united states"),
        ("remote, canada", "canada"),
        ("remote - us", "us"),
        ("remote, bangalore", "bangalore"),
    ])
    def test_region_extraction(self, location, expected):
        assert scoring._remote_region(location) == expected


class TestLocationScoring:
    """A Bengaluru-based candidate cannot take "Remote - United States". Scoring
    it as generic remote floats ineligible roles to the top of the list."""

    def score(self, profile, location):
        return scoring.fit_score(FakeJob(location=location), profile)

    def test_india_beats_us_remote(self, profile):
        india, _ = self.score(profile, "Bengaluru, India")
        us_remote, _ = self.score(profile, "Remote - United States")
        assert india > us_remote, "US-only remote must not outrank Bengaluru"

    def test_india_remote_beats_us_remote(self, profile):
        india, _ = self.score(profile, "Remote - India")
        us_remote, _ = self.score(profile, "Remote - United States")
        assert india > us_remote

    def test_region_locked_remote_is_penalised_with_a_reason(self, profile):
        _, reasons = self.score(profile, "Remote - United States")
        assert any("not eligible" in r for r in reasons)

    def test_unrestricted_remote_beats_region_locked(self, profile):
        bare, _ = self.score(profile, "Remote")
        locked, _ = self.score(profile, "Remote - Canada")
        assert bare > locked

    def test_bangalore_remote_counts_as_a_location_match(self, profile):
        _, reasons = self.score(profile, "Remote, Bangalore")
        assert any("location matches" in r for r in reasons)

    def test_foreign_onsite_is_penalised(self, profile):
        _, reasons = self.score(profile, "Seattle, WA")
        assert any("outside targets" in r for r in reasons)


class TestTitleAndSeniority:
    def test_matching_title_scores_well(self, profile):
        score, _ = scoring.fit_score(FakeJob(), profile)
        assert score >= 75

    def test_staff_level_is_rejected(self, profile):
        score, reasons = scoring.fit_score(
            FakeJob(title="Staff Engineer",
                    description="15+ years of experience required"), profile)
        assert score < 30
        assert any("senior/staff" in r for r in reasons)

    def test_new_grad_signal_boosts(self, profile):
        with_grad, _ = scoring.fit_score(
            FakeJob(description="Java, Python. New grads welcome."), profile)
        without, _ = scoring.fit_score(FakeJob(description="Java, Python."),
                                       profile)
        assert with_grad > without

    def test_avoided_title_is_penalised(self, profile):
        score, reasons = scoring.fit_score(
            FakeJob(title="Sales Development Representative",
                    description="Cold calling, CRM, quota attainment"), profile)
        assert score < 30
        assert any("avoided term" in r for r in reasons)

    def test_unrelated_title_scores_low(self, profile):
        score, _ = scoring.fit_score(FakeJob(title="Dental Hygienist",
                                             description="teeth"), profile)
        assert score < 40

    def test_fit_keeps_flexible_multiword_skill_matching(self, profile):
        profile.skills = ["REST API design"]
        _, reasons = scoring.fit_score(FakeJob(description="Designed REST APIs"), profile)
        assert "1 profile skills present: REST API design" in reasons

    def test_missing_description_is_noted_not_penalised(self, profile):
        """Greenhouse boards are fetched without ?content=true for speed, so a
        missing description is a property of the source, not the job."""
        with_desc, _ = scoring.fit_score(FakeJob(description="Java Python"),
                                        profile)
        without, reasons = scoring.fit_score(FakeJob(description=""), profile)
        assert any("title-only" in r for r in reasons)
        # Losing the skill-overlap bonus is expected; an extra penalty is not.
        assert without >= with_desc - 25

    def test_score_is_always_in_range(self, profile):
        for job in (FakeJob(),
                    FakeJob(title="Staff Sales Manager",
                            description="20+ years", location="Mars"),
                    FakeJob(description="")):
            score, _ = scoring.fit_score(job, profile)
            assert 0.0 <= score <= 100.0


class TestAtsCoverage:
    RESUME = "Built Java REST APIs on AWS with MongoDB and PostgreSQL."

    def test_all_present(self):
        coverage, _, missing = scoring.ats_coverage(
            self.RESUME, ["Java", "REST APIs", "AWS"])
        assert coverage == 100.0 and missing == []

    def test_partial(self):
        coverage, _, _ = scoring.ats_coverage(self.RESUME, ["Java", "Rust"])
        assert coverage == 50.0

    def test_empty_keyword_list(self):
        assert scoring.ats_coverage(self.RESUME, []) == (0.0, [], [])

    def test_word_boundaries_are_respected(self):
        """"Go" must not match "Google"."""
        coverage, _, _ = scoring.ats_coverage("We use Google Cloud", ["Go"])
        assert coverage == 0.0

    def test_multiword_phrase_requires_contiguous_words(self):
        keywords = ["REST API design", "REST APIs", "data pipeline"]
        assert scoring.ats_coverage(
            "Designed REST APIs for a data\n pipeline.", keywords
        ) == (66.7, ["REST APIs", "data pipeline"], ["REST API design"])

    def test_symbol_suffixes_distinguish_programming_languages(self):
        keywords = ["C", "C++", "C#"]
        assert scoring.ats_coverage("Uses C++ and C#.", keywords) == (
            66.7, ["C++", "C#"], ["C"]
        )
        assert scoring.ats_coverage("Uses C++17 and C#Script.", keywords) == (
            0.0, [], keywords
        )

    def test_case_insensitive(self):
        coverage, _, _ = scoring.ats_coverage("built JAVA services", ["java"])
        assert coverage == 100.0


# ── QA-steering regression (Req Radar Task 5) ────────────────────────────────
# `jf find` ranked "Associate Software Engineer - Test Automation" at fit 87,
# above every real SWE role, because avoid_titles lacked "test automation" while
# JUNIOR_SIGNALS matched "associate" for +12.


class _P:
    target_titles = ["Software Engineer", "Backend Engineer", "AI Engineer"]
    skills = ["Java", "Python", "SQLite", "REST APIs"]
    locations = ["Bangalore", "Bengaluru", "Hyderabad", "India", "Remote"]
    avoid_titles = ["test automation", "sdet", "test engineer",
                    "quality engineer", "quality assurance",
                    "release engineer", "automation engineer",
                    "automation platform", "qa analyst"]


class _J:
    def __init__(self, title, location="India - Hyderabad", description=""):
        self.title, self.location, self.description = title, location, description


def test_qa_titles_are_penalised():
    qa = fit_score(_J("Associate Software Engineer - Test Automation"), _P())[0]
    swe = fit_score(_J("Associate Software Engineer", "Bengaluru, India"), _P())[0]
    assert qa < swe, f"QA {qa} should rank below plain SWE {swe}"


def test_associate_bonus_is_suppressed_when_title_is_qa():
    # The +12 early-career bonus and the QA title together are the failure.
    reasons = fit_score(_J("Associate Software Engineer - Test Automation"),
                        _P())[1]
    assert not any("early-career friendly" in r for r in reasons)


def test_associate_bonus_still_applies_to_a_real_early_career_swe():
    reasons = fit_score(_J("Associate Software Engineer", "Bengaluru, India"),
                        _P())[1]
    assert any("early-career friendly" in r for r in reasons)


def test_release_engineer_is_penalised():
    assert fit_score(_J("Software Engineer - Release Engineer"), _P())[0] < \
           fit_score(_J("Software Engineer", "Bengaluru, India"), _P())[0]


def test_shipped_default_avoid_titles_carries_the_qa_terms():
    """Not in the plan's Step 1, added because nothing else pins it.

    The tests above hand fit_score a fake profile that already lists the QA
    terms, so they prove the scoring guard but not the config fix. The live
    defect was the *default* list: without this the tool could regress to
    "qa analyst" only and every test above would still pass.
    """
    from jobfinder import config, profile
    for term in ("test automation", "sdet", "test engineer", "quality engineer",
                 "quality assurance", "release engineer", "automation engineer",
                 "automation platform"):
        assert term in config.DEFAULT_AVOID_TITLES
    # profile.py is the consumer; the two must not drift apart.
    assert profile.DEFAULT_AVOID_TITLES == config.DEFAULT_AVOID_TITLES
