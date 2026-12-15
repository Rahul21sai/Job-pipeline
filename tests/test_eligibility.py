import pytest
from jobfinder import config
from jobfinder.eligibility import (
    assess, title_level, extract_min_years, is_fixed_term, matches_target_title,
    mentions_seniority)


class Job:
    def __init__(self, title, description="", location="Bengaluru, India"):
        self.title, self.description, self.location = title, description, location


class Cfg:
    current_title_level = 1.0
    max_level_gap = 1.0
    years_experience_start = "2025-10-01"
    graduation_year = 2025
    allow_ftc = False


class Profile:
    locations = ["Bangalore", "Bengaluru", "Hyderabad", "India", "Remote"]


CFG, PROF, TODAY = Cfg(), Profile(), "2026-09-27"


def test_target_phrases_follow_in_place_profile_changes_and_whole_tokens():
    profile = {"target_titles": ["Back end Engineer", "SDE", "AI", "   "]}
    assert matches_target_title("Backend Engineer-II", profile)
    assert matches_target_title("Junior SDE1", profile)
    assert matches_target_title("Engineer, ＡＩ", profile)
    assert not matches_target_title("Backend Engineering", profile)
    assert not matches_target_title("Retail Associate", profile)
    assert not matches_target_title("SDE, QA", profile)
    profile["target_titles"][:] = ["Data Scientist"]
    assert matches_target_title("Data Scientist", profile)
    assert not matches_target_title("Backend Engineer-II", profile)


# ---- Step 3: title level ----------------------------------------------------
@pytest.mark.parametrize("title,level", [
    ("Associate Software Engineer", 1.0),
    ("Software Engineer I", 1.0),
    ("Graduate Engineer Trainee", 1.0),
    ("Software Engineer", 1.5),
    ("Backend Developer", 1.5),
    ("Software Engineer II", 2.0),
    ("Intermediate Backend Engineer", 2.0),
    ("Senior Software Engineer", 3.0),
    ("Sr. Software Engineer", 3.0),
    ("Staff Software Engineer", 4.0),
    ("Principal Engineer", 4.0),
    ("Engineering Manager", 5.0),
])
def test_title_level(title, level):
    assert title_level(title) == level


def test_saved_search_keeps_explicit_targets_without_promoting_qa(tmp_path, monkeypatch):
    from jobfinder.profile import load_profile

    monkeypatch.setattr(config, "ROOT", tmp_path)
    path = tmp_path / "my-search.json"
    saved = '{"target_titles": ["Data Scientist", "QA Analyst"]}'
    path.write_text(saved, encoding="utf-8")
    profile = load_profile(str(tmp_path / "missing.tex"), preferences_path=path)
    assert profile.target_titles == ["Data Scientist", "QA Analyst"]
    assert path.read_text(encoding="utf-8") == saved
    for title, expected in [
        ("Junior Data Scientist", "eligible"), ("QA Analyst", "rejected"),
        ("Software Engineer", "rejected"),
    ]:
        assert assess(Job(title, "0-2 years"), profile, CFG, today=TODAY).bucket == expected


# ---- Step 1: YOE extraction -------------------------------------------------
@pytest.mark.parametrize("block,years,degree_sub", [
    ("3+ years of experience", 3.0, False),
    ("2-4 years of relevant experience", 2.0, False),
    ("1+ years of non-internship professional software development", 1.0, False),
    ("Minimum 5 years", 5.0, False),
    ("Minimum 3 days in office per week. Entry level role.", 0.0, False),
    ("Minimum 5 years of professional experience. 1+ years of JavaScript.", 5.0, False),
    ("1+ years of JavaScript. Minimum 5 years of professional experience.", 5.0, False),
    ("At least 1.5 years of professional experience", 1.5, False),
    ("Minimum 2 years of software development. Preferred qualifications: 5 years of Java.",
     2.0, False),
    ("We have 15 years of experience building products. Required Experience: 1+ years in Python.",
     1.0, False),
    ("Required: 1+ year with Java. 5+ years in Python preferred.", 1.0, False),
    ("1+ years of engineering experience. Our company has 20 years of industry leadership.",
     1.0, False),
    ("Preferred Qualifications\n- 5+ years of Java\n- 10 years in cloud\n"
     "Basic Qualifications\n- Minimum 2 years of development", 2.0, False),
    ("Must have 2+ years of development, 5+ years of JVM experience preferred", 2.0, False),
    ("5+ years of professional experience. 2+ years in Python or 3+ years in Java.", 5.0, False),
    ("Required: 1+ years working with Java or Scala and 2+ years of development.", 2.0, False),
    ("Required Experience:\n3 years", 3.0, False),
    ("We have an opening for a candidate with 3 years of development.", 3.0, False),
    ("Our team brings together engineers. We have over 20 years of industry experience.",
     None, False),
    # Review Focus #2 - the exact Visa REF088653W pattern. A naive regex
    # rejects this; the degree satisfies it.
    ("Bachelor's degree, OR 3+ years of relevant work experience", 3.0, True),
    ("Bachelors degree or 2+ years of experience", 2.0, True),
    ("", None, False),
    ("Strong communication skills", None, False),
])
def test_extract_min_years(block, years, degree_sub):
    assert extract_min_years(block) == (years, degree_sub)


@pytest.mark.parametrize("block", [
    "Minimum 2 years of software development. Preferred qualifications: 5 years of Java.",
    "We have 15 years of experience building products. Required Experience: 1+ years in Python.",
    "Required: 1+ year with Java. 5+ years in Python preferred.",
    "1+ years of engineering experience. Our company has 20 years of industry leadership.",
])
def test_preferred_and_employer_years_cannot_reject_candidate(block):
    result = assess(Job("Software Engineer", block), PROF, CFG, today="2028-10-01")
    assert result.bucket == "eligible", result.reasons


@pytest.mark.parametrize("block", [
    "Preferred qualifications: 5 years of Java.",
    "Our company has 20+ years of industry leadership.",
    "5+ years of Java or 3 years of Kotlin.",
    "Master's degree or Bachelor's degree with 3+ years.",
    "3+ years of professional experience or equivalent practical experience.",
])
def test_experience_without_a_clear_mandatory_floor_goes_to_review(block):
    def classify(_):
        pytest.fail("The classifier should not set a hard floor from these clauses")

    result = assess(Job("Software Engineer", block), PROF, CFG, today=TODAY, classify=classify)
    assert result.bucket == "needs_eyeball", result.reasons
    assert result.required_min_years is None


def test_independent_mandatory_floor_can_reject_despite_ambiguous_paths():
    job = Job("Software Engineer", "Minimum 5 years of professional experience. "
              "2 years in Java or 3 years in Python.")
    result = assess(job, PROF, CFG, today="2028-10-01")
    assert result.bucket == "rejected", result.reasons
    assert result.required_min_years == 5.0


# ---- Step 4: the verifier ---------------------------------------------------
def test_visa_unconfirmed_degree_substitution_needs_review():
    job = Job("Software Engineer (1 - 2 years of experience in Python, GenAI)",
              "Basic Qualifications: Bachelor's degree, OR 3+ years of "
              "relevant work experience", "IN - Bengaluru, India")
    r = assess(job, PROF, CFG, today=TODAY)
    assert r.bucket == "needs_eyeball", r.reasons
    assert r.degree_substitutable is True


def test_degree_does_not_waive_a_separate_experience_requirement():
    job = Job("Software Engineer", "Bachelor's degree or 5+ years of relevant work experience. "
              "Minimum 3 years of professional experience.", "Bengaluru, India")
    result = assess(job, PROF, CFG, today=TODAY)
    assert result.bucket == "rejected", result.reasons
    assert result.required_min_years == 3
    assert not result.degree_substitutable


def test_numeric_requirement_still_clears_degree_alternative():
    job = Job("Software Engineer", "Bachelor's degree or 3+ years of relevant work experience.",
              "Bengaluru, India")
    result = assess(job, PROF, CFG, today="2030-09-27")
    assert result.bucket == "eligible", result.reasons


def test_senior_title_is_rejected_on_proximity():
    job = Job("Senior Software Engineer - Backend",
              "1+ years of experience", "Bengaluru, India")
    r = assess(job, PROF, CFG, today=TODAY)
    assert r.bucket == "rejected"
    assert any("proximity" in x for x in r.reasons)


def test_test_automation_role_is_not_special_cased_here():
    # Scoring owns the QA penalty (Task 5). The gate only judges level and YOE,
    # so a QA role at the right level legitimately passes THIS check.
    job = Job("Associate Software Engineer - Test Automation",
              "0-2 years", "India - Hyderabad")
    assert assess(job, PROF, CFG, today=TODAY).bucket == "eligible"


def test_empty_qualifications_goes_to_needs_eyeball():
    # Review Focus #1 - the common case for Workday, whose list payload has no
    # description at all. Must not be silently eligible OR silently rejected.
    r = assess(Job("Software Engineer", ""), PROF, CFG, today=TODAY)
    assert r.bucket == "needs_eyeball"


def test_llm_is_only_consulted_when_regex_finds_nothing():
    calls = []
    def classify(block):
        calls.append(block)
        return "ZERO_TO_TWO"
    job = Job("Software Engineer", "3+ years of experience")
    assess(job, PROF, CFG, today=TODAY, classify=classify)
    assert calls == []          # regex sufficed; no spend


def test_llm_band_used_when_regex_silent():
    job = Job("Software Engineer",
                  "Hands-on experience shipping production services.")
    r = assess(job, PROF, CFG, today=TODAY, classify=lambda b: "ZERO_TO_TWO")
    assert r.bucket == "eligible"
    assert r.llm_band == "ZERO_TO_TWO"


@pytest.mark.parametrize("bad", ["garbage", "", "  ", "ELIGIBLE", None])
def test_out_of_enum_llm_response_becomes_unknown(bad):
    job = Job("Software Engineer",
                  "Hands-on experience shipping production services.")
    r = assess(job, PROF, CFG, today=TODAY, classify=lambda b: bad)
    assert r.llm_band == "UNKNOWN"
    assert r.bucket == "needs_eyeball"


def test_llm_exception_becomes_unknown_not_a_crash():
    def boom(block):
        raise RuntimeError("api down")
    job = Job("Software Engineer",
                  "Hands-on experience shipping production services.")
    r = assess(job, PROF, CFG, today=TODAY, classify=boom)
    assert r.bucket == "needs_eyeball"


@pytest.mark.parametrize("band,expected", [
    ("NEW_GRAD", "eligible"), ("ZERO_TO_TWO", "eligible"),
    ("TWO_TO_FOUR", "rejected"),      # candidate_yoe ~0.9 at TODAY
    ("FOUR_PLUS", "rejected"), ("SENIOR", "rejected"),
])
def test_band_to_bucket(band, expected):
    job = Job("Software Engineer",
                  "Hands-on experience shipping production services.")
    assert assess(job, PROF, CFG, today=TODAY,
                  classify=lambda b: band).bucket == expected


# ---- Step 3.5: clock-dependent, Review Focus #3 -----------------------------
def test_amazon_sde_1_uses_professional_employment_start(monkeypatch):
    from datetime import date

    import jf

    class FixedDate(date):
        @classmethod
        def today(cls):
            return cls.fromisoformat(TODAY)

    monkeypatch.setattr(jf, "date", FixedDate)
    monkeypatch.setattr(config, "ELIGIBILITY", {
        "years_experience_start": CFG.years_experience_start,
        "graduation_year": 2018,
    })
    job = Job("Amazon SDE I",
              "1+ years of non-internship professional software development experience")
    job.source = "amazon"
    out = jf._gate([job], PROF, fetch_jds=False, verbose=False)
    assert len(out["rejected"]) == 1
    assert out["rejected"][0][1].reasons[0] == "requires 1y, has 0.9y from employment start"
    assert assess(job, PROF, CFG, today="2026-09-30").bucket == "rejected"
    assert assess(job, PROF, CFG, today="2026-10-01").bucket == "eligible"


@pytest.mark.parametrize("start", [None, "", "unknown"])
def test_missing_employment_start_keeps_positive_requirements_unknown(start):
    cfg = {"graduation_year": 2018, "years_experience_start": start}
    role = Job("Software Engineer I", "1+ years of professional experience")
    verdict = assess(role, PROF, cfg, today=TODAY)
    assert verdict.bucket == "needs_eyeball"
    assert "Employment start date unknown" in verdict.reasons[0]
    unspecified = Job("Software Engineer I", "Hands-on experience with Python")
    assert assess(unspecified, PROF, cfg, today=TODAY,
                  classify=lambda _: "TWO_TO_FOUR").bucket == "needs_eyeball"


def test_graduate_role_does_not_require_an_employment_start():
    cfg = {"graduation_year": 2026}
    role = Job("Graduate Software Engineer", "Open to recent graduates")
    assert assess(role, PROF, cfg, today=TODAY).bucket == "eligible"
    role.description = "Open to recent graduates with 1 year of professional experience"
    assert assess(role, PROF, cfg, today=TODAY).bucket == "needs_eyeball"


def test_eligibility_widens_as_time_passes():
    # The same requisition that is out of reach today is in reach later. This
    # is why YOE must be computed at runtime and never stored.
    job = Job("Software Engineer", "2+ years of experience")
    assert assess(job, PROF, CFG, today="2026-09-27").bucket == "rejected"
    assert assess(job, PROF, CFG, today="2027-12-01").bucket == "eligible"


# ---- Step 4: FTC and location ----------------------------------------------
@pytest.mark.parametrize("title,desc,flag", [
    ("SDE-1 (FTC)", "", True),
    ("Software Engineer", "This is a fixed-term contract role.", True),
    ("Software Engineer", "This is a full-time role.", False),
])
def test_is_fixed_term(title, desc, flag):
    assert is_fixed_term(title, desc) is flag


def test_ftc_rejected_unless_allowed():
    job = Job("SDE-1 (FTC)", "1+ years")
    assert assess(job, PROF, CFG, today="2026-10-01").bucket == "rejected"

    class Allow(Cfg):
        allow_ftc = True
    assert assess(job, PROF, Allow(), today="2026-10-01").bucket == "eligible"


def test_remote_restricted_to_another_region_is_rejected():
    job = Job("Software Engineer", "0-2 years", "Remote - United States")
    assert assess(job, PROF, CFG, today=TODAY).bucket == "rejected"


def test_every_job_lands_in_exactly_one_bucket():
    jobs = [Job("Software Engineer", "0-2 years"), Job("Senior Engineer", ""),
            Job("", ""), Job("Staff Engineer", "8+ years"),
            Job("SDE I", "Bachelor's degree, OR 3+ years")]
    for j in jobs:
        assert assess(j, PROF, CFG, today=TODAY).bucket in (
            "eligible", "needs_eyeball", "rejected")


@pytest.mark.parametrize("block,years", [
    ("at least 3 years of professional experience", 3.0),
    ("At least 1 year of software development", 1.0),
    ("a minimum of 5 years in backend systems", 5.0),
    ("min. of 2 years of experience", 2.0),
    ("no fewer than 4 years of relevant work", 4.0),
    ("not less than 6 years of Java", 6.0),
])
def test_at_least_n_years_is_answered_deterministically(block, years):
    """These used to fall through to the LLM classifier.

    "at least N years" is probably the second-most-common phrasing after
    "N+ years", and the architecture principle is that Python answers whatever
    Python can answer - a regex verdict is free and reproducible, a model
    verdict is neither.
    """
    assert extract_min_years(block) == (years, False)


def test_at_least_does_not_swallow_a_degree_substitution():
    # Precedence still matters: the degree clause wins, and the degree is what
    # satisfies the bar regardless of the number.
    got = extract_min_years(
        "Bachelor's degree, OR at least 3 years of relevant work experience")
    assert got[1] is True


class TestDurationSpansAreNotLevels:
    """A years-range in the title must not read as a seniority level.

    Found by comparing this gate against career-ops. All four of these were
    wrong, and the third was actively damaging: a degree-substitutable
    requisition was rejected with "title proximity: level 3 is 2 above level 1"
    when the degree satisfies the bar and it should have surfaced. A false
    rejection is the expensive direction - he never sees the req - which is the
    same reasoning that already kept a bare "4" out of the level-4 tokens. That
    guard was applied to one digit and left open for 2 and 3.
    """

    @pytest.mark.parametrize("title", [
        "Software Engineer (1 - 2 years of experience in Python, GenAI)",
        "Software Engineer (2-4 years of experience)",
        "Software Engineer (3-5 years experience)",
        "Backend Engineer (2+ years)",
        "Software Engineer, 3-5 years experience",
        "Developer (5 to 7 yrs)",
    ])
    def test_a_years_range_does_not_set_the_level(self, title):
        assert title_level(title) == 1.5

    @pytest.mark.parametrize("title,level", [
        # Real level digits must survive the strip - that is why the fix removes
        # the duration span rather than dropping digit tokens.
        ("SDE-1 (FTC)", 1.0),
        ("SDE 1", 1.0),
        ("SWE-2", 2.0),
        ("Software Engineer II", 2.0),
        ("Engineer-II (2-4 years)", 2.0),
        ("Senior Software Engineer II", 3.0),
        ("Senior Software Engineer (5+ years)", 3.0),
        ("Architect IV", 4.0),
        ("Staff Engineer (8+ years of experience)", 4.0),
    ])
    def test_real_level_tokens_still_resolve(self, title, level):
        assert title_level(title) == level

    def test_years_in_title_do_not_reject_a_degree_alternative(self):
        class Job:
            title = "Software Engineer (3-5 years experience)"
            description = ("Basic Qualifications: Bachelor's degree, OR 3+ "
                           "years of relevant work experience")
            location = "IN - Bengaluru, India"

        class Cfg:
            current_title_level = 1.0
            max_level_gap = 1.0
            years_experience_start = "2025-10-01"
            graduation_year = 2025
            allow_ftc = False

        class Prof:
            locations = ["Bangalore", "Bengaluru", "Hyderabad", "India", "Remote"]

        got = assess(Job(), Prof(), Cfg(), today="2026-09-27")
        assert got.bucket == "needs_eyeball", got.reasons
        assert got.target_level == 1.5
        assert got.target_level == 1.5


class TestTheRealConfigShape:
    def test_both_config_shapes_compute_the_same_tenure(self, monkeypatch):
        from jobfinder.eligibility import _candidate_yoe

        monkeypatch.setitem(config.ELIGIBILITY, "years_experience_start", CFG.years_experience_start)
        configured = _candidate_yoe(config.ELIGIBILITY, TODAY)
        assert configured > 0.5
        assert configured == _candidate_yoe(CFG, TODAY)

    def test_setting_reads_both_shapes(self):
        from jobfinder.eligibility import setting

        class Obj:
            allow_ftc = True

        assert setting({"allow_ftc": True}, "allow_ftc", False) is True
        assert setting(Obj(), "allow_ftc", False) is True
        assert setting({}, "allow_ftc", False) is False
        assert setting(object(), "allow_ftc", False) is False
        assert setting({"max_level_gap": None}, "max_level_gap", 1.0) == 1.0


class TestOrEquivalentIsNotAnAlternative:
    """Amazon lists the degree and the experience as separate, both-mandatory
    bullets. _normalise erases the bullet boundary, and the old pattern let the
    "or" in "or equivalent" pair with the next bullet's year count - so every
    Amazon SDE-II demanding 3-5 years landed at the top of the eligible list,
    five of the top eight rows. These are the real shapes from the live payload.
    """

    @pytest.mark.parametrize("block,expected", [
        ("- Bachelor's degree in computer science or equivalent\n"
         "- 5+ years of non-internship professional software development "
         "experience", (5.0, False)),
        ("- 3+ years of non-internship professional software development "
         "experience\n- Bachelor's degree or equivalent", (3.0, False)),
        # The residual risk the Task 4 agent flagged, on one line.
        ("Bachelor's degree in CS or equivalent, and 3+ years of experience",
         (3.0, False)),
    ])
    def test_separate_requirements_are_not_a_substitution(self, block,
                                                          expected):
        assert extract_min_years(block) == expected

    @pytest.mark.parametrize("block", [
        "Basic Qualifications: Bachelor's degree, OR 3+ years of relevant work "
        "experience",
        "Bachelors degree or 2+ years of experience",
        "Bachelor's degree, OR at least 3 years of relevant work experience",
        "Bachelor's degree or 3-5 years of experience",
        "Bachelor's degree or equivalent practical experience, or 3+ years",
    ])
    def test_a_real_alternative_still_substitutes(self, block):
        assert extract_min_years(block)[1] is True

    def test_an_amazon_sde_ii_is_rejected_not_eligible(self):
        """The verdict, not just the parse - this is what reached the digest."""
        from jobfinder.profile import load_profile

        class Job:
            title = "Software Development Engineer II"
            description = (
                "- Bachelor's degree in computer science or equivalent\n"
                "- 5+ years of non-internship professional software "
                "development experience\n"
                "- 3+ years of non-internship design or architecture")
            location = "IN, KA, Bengaluru"

        got = assess(Job(), load_profile(), CFG, today="2026-09-29")
        assert got.bucket == "rejected", got.reasons
        assert got.degree_substitutable is False


class TestTheGateAssumesNothingInYourFavour:
    """Four defects found by auditing the live eligible list, all the same
    shape: the gate concluded something in the candidate's favour that it had
    no evidence for. Each case below was a real row in the database.

    These use the shipped profile and config, not a fixture - a fixture with
    the attributes the code expects is exactly what hid the dict-vs-getattr bug.
    """

    @staticmethod
    def _verdict(title, description="0-2 years of experience",
                 location="Bengaluru, India"):
        from jobfinder.profile import load_profile

        class Job:
            pass

        job = Job()
        job.title, job.description, job.location = title, description, location
        return assess(job, load_profile(), config.ELIGIBILITY,
                      today="2026-09-29")

    # -- 1. "Member of Technical Staff" is a role, not a seniority ----------
    @pytest.mark.parametrize("title,level", [
        ("Member of Technical Staff, Multilingual", 1.5),
        ("Member of Technical Staff - Platform Engineering", 1.5),
        ("Associate Member of Technical Staff", 1.0),
        ("Senior Member of Technical Staff", 3.0),
        ("Lead Member of Technical Staff", 4.0),
        ("AMTS", 1.0), ("SMTS - Backend", 3.0), ("LMTS", 4.0),
        ("Staff Software Engineer", 4.0),          # real "staff" still counts
    ])
    def test_mts_levels(self, title, level):
        assert title_level(title) == level

    def test_a_plain_mts_role_is_not_rejected_as_staff(self):
        got = self._verdict("Member of Technical Staff, Agent Code")
        assert got.bucket == "eligible", got.reasons

    # -- 2. A readable level is not proof of an engineering role ------------
    def test_a_non_engineering_title_is_rejected(self):
        got = self._verdict("Customer Success Associate (Denver, CO)",
                            location="Remote")
        assert got.bucket == "rejected"
        assert any("not an engineering title" in r for r in got.reasons)

    @pytest.mark.parametrize("title", [
        "Machine Learning Scientist", "AI Researcher", "Backend Developer", "SDE-1",
        "Back-End Engineer I", "SWEII", "LLM Research Engineer", "AI Agent Engineer",
        "Software Engineer - Backend", "AI/ML Scientist", "Agentic AI Developer",
    ])
    def test_engineering_family_titles_still_pass(self, title):
        assert self._verdict(title).bucket == "eligible"

    @pytest.mark.parametrize("title", [
        "Data Scientist", "Civil Engineer II", "Android Developer", "QA Automation Engineer",
        "Software Development Engineer in Test", "Customer Success Specialist",
    ])
    def test_outside_role_directions_never_pass(self, title):
        assert self._verdict(title).bucket == "rejected"

    # -- 3. No location is an unknown, not a pass ---------------------------
    def test_a_missing_location_goes_to_a_human(self):
        got = self._verdict("Software Engineer", location="")
        assert got.bucket == "needs_eyeball"
        assert any("location not stated" in r for r in got.reasons)

    # -- 4. The avoid list has teeth at the gate -----------------------------
    @pytest.mark.parametrize("title,term", [
        ("Associate Software Engineer - Test Automation", "test automation"),
        ("Software Engineer - Release Engineer", "release engineer"),
        # No readable level - must still be rejected, not sent to a human.
        ("SDET", "sdet"),
        ("Software Engineering Intern", "intern"),
    ])
    def test_avoided_titles_are_rejected_at_the_gate(self, title, term):
        got = self._verdict(title)
        assert got.bucket == "rejected", got.reasons
        assert any(f"avoid list: {term}" in r for r in got.reasons)

    def test_staff_on_the_avoid_list_does_not_reject_mts(self):
        """'staff' is on the shipped avoid list. Matched against the raw title
        it would undo the MTS fix; it must match the neutralised title."""
        from jobfinder.profile import load_profile
        assert "staff" in load_profile().avoid_titles
        assert self._verdict("Member of Technical Staff").bucket == "eligible"

    def test_a_profile_without_an_avoid_list_avoids_nothing(self):
        """The original contract still holds when no avoid list is configured:
        the gate then judges level and years only."""
        class Profile:
            locations = ["Bengaluru", "India"]

        class Cfg:
            current_title_level = 1.0
            max_level_gap = 1.0
            years_experience_start = "2025-10-01"
            graduation_year = 2025
            allow_ftc = False

        class Job:
            title = "Associate Software Engineer - Test Automation"
            description = "0-2 years"
            location = "Bengaluru, India"

        assert assess(Job(), Profile(), Cfg(),
                      today="2026-09-29").bucket == "eligible"


class TestAWorkdayLocationCountIsNotAPlace:
    """Workday's list payload says "2 Locations" for a multi-location posting;
    the places themselves are only on the detail page. Read as a place it failed
    every target, and all 61 such rows in the database were rejected - Visa,
    Salesforce and Philips engineering roles among them."""

    @pytest.mark.parametrize("location", ["2 Locations", "4 locations",
                                          "12 Locations"])
    def test_a_count_goes_to_a_human(self, location):
        from jobfinder.profile import load_profile

        class Job:
            title = "Software Engineer"
            description = "0-2 years of experience"

        job = Job()
        job.location = location
        got = assess(job, load_profile(), config.ELIGIBILITY,
                     today="2026-09-29")
        assert got.bucket == "needs_eyeball", got.reasons

    def test_a_real_place_containing_a_digit_is_still_judged(self):
        """Only a bare count is special. 'Bengaluru 560001' is a place."""
        from jobfinder.profile import load_profile

        class Job:
            title = "Software Engineer"
            description = "0-2 years of experience"
            location = "Bengaluru 560001, India"

        assert assess(Job(), load_profile(), config.ELIGIBILITY,
                      today="2026-09-29").bucket == "eligible"


class TestTheModelIsNotAskedToInventEvidence:
    """Both found the first time the live classifier was switched on."""

    @pytest.mark.parametrize("block,years", [
        # Linq Global's real wording. Every other numeric pattern needs a "+",
        # a range, "minimum" or "at least"; this has none, so it reached the
        # model for a question a regex answers.
        ("an AI Engineer with 2 years of hands-on experience in Generative AI",
         2.0),
        ("3 years experience required", 3.0),
        ("5 years of professional software development", 5.0),
        ("2 yrs of Python", 2.0),
    ])
    def test_a_bare_n_years_is_answered_deterministically(self, block, years):
        assert extract_min_years(block) == (years, False)

    def test_a_bare_number_needs_a_following_preposition(self):
        """"grew the team 2 years running" is not a requirement."""
        assert extract_min_years("grew the team 2 years running") == (None,
                                                                     False)

    @pytest.mark.parametrize("block,decorated", [
        ("5+ years of Java", 5.0),
        ("3-5 years of experience", 3.0),
        ("at least 4 years of Go", 4.0),
        ("minimum 6 years of Scala", 6.0),
    ])
    def test_the_decorated_patterns_still_win(self, block, decorated):
        """The bare pattern is checked last, so a range still yields its lower
        bound rather than whichever number the bare pattern reaches first."""
        assert extract_min_years(block)[0] == decorated

    @pytest.mark.parametrize("block,expected", [
        ("Integrate AI systems into the platform, ensuring functionality.",
         False),
        ("Build great products with Python and Kubernetes.", False),
        ("", False),
        ("Experience with any of the following:", True),
        ("5+ years of Java", True),
        ("We want a senior engineer", True),
    ])
    def test_seniority_signal_detection(self, block, expected):
        assert mentions_seniority(block) is expected

    def test_a_posting_silent_on_experience_never_reaches_the_model(self):
        """Measured: asked about descriptions that never mention years, the
        model answered ZERO_TO_TWO and those rows went out as eligible. With no
        evidence in the text there is no judgement to be had, so it is not
        asked - UNKNOWN by construction, and one fewer call."""
        from jobfinder.profile import load_profile

        calls = []

        class Job:
            title = "Founding AI Engineer"
            description = "Integrate AI systems into the platform."
            location = "Bengaluru, India"

        got = assess(Job(), load_profile(), config.ELIGIBILITY,
                     today="2026-09-29",
                     classify=lambda b: calls.append(b) or "ZERO_TO_TWO")
        assert calls == []
        assert got.bucket == "needs_eyeball"
        assert any("nothing about experience" in r for r in got.reasons)


class TestPlainLanguage:
    """The reason strings are an audit trail; `explain` is what a person reads.

    Every input below is a real shape taken from the live database - there were
    19 of them - so a new reason wording that this table does not cover shows up
    as a verbatim chip rather than silently vanishing.
    """

    @staticmethod
    def one(reason):
        from jobfinder.eligibility import explain
        got = explain([reason])
        return (got[0]["kind"], got[0]["text"]) if got else None

    @pytest.mark.parametrize("reason,kind,text", [
        # years
        ("requires 0y, has 0.9y from employment start",
         "pass", "No minimum experience"),
        ("requires 1y, has 1.3y from employment start",
         "pass", "Wants 1 year — you have 1.3"),
        ("requires 2y, has 0.9y from employment start",
         "fail", "Wants 2 years — you have 0.9"),
        ("degree-substitutable: a degree satisfies the 3-year alternative",
         "unsure", "Confirm whether your degree meets the alternative to 3 years"),
        ("classifier band ZERO_TO_TWO against 0.9y from employment start",
         "pass", "Junior-friendly — AI's read, not stated"),
        ("classifier band FOUR_PLUS against 0.9y from employment start",
         "fail", "Wants 4+ years — AI's read, not stated"),
        ("classifier returned UNKNOWN",
         "unsure", "AI could not tell the experience level"),
        ("the posting says nothing about experience at all",
         "unsure", "Posting never mentions experience"),
        ("no years stated and no classifier available",
         "unsure", "No experience level stated"),
        # seniority
        ("title proximity: level 1, gap 0", "pass", "Your level"),
        ("title proximity: level 1.5, gap 0.5", "pass", "Open at your level"),
        ("title proximity: level 2, gap 1", "pass", "One level up"),
        ("title proximity: level 3 is 2 above level 1, over the 1 limit",
         "fail", "Too senior — 2 levels above you"),
        ("title level unreadable; needs a human read",
         "unsure", "Cannot tell the seniority from the title"),
        ("not an engineering title: Customer Success Associate",
         "fail", "Not an engineering role"),
        ("title is on your avoid list: test automation",
         "fail", "On your avoid list (test automation)"),
        # location
        ("remote but restricted to united states",
         "fail", "Remote, but only from united states"),
        ("remote, region unspecified", "pass", "Remote, no country restriction"),
        ("location outside targets: US - Austin, TX",
         "fail", "Not somewhere you want to work"),
        ("posting lists 2 locations without naming them; needs a human read",
         "unsure", "Several locations, none of them named"),
        ("location not stated; needs a human read",
         "unsure", "No location given"),
        # contract
        ("fixed-term contract role and allow_ftc is false",
         "fail", "Fixed-term contract, not permanent"),
        ("fixed-term contract role, allowed by config",
         "pass", "Fixed-term contract"),
    ])
    def test_every_live_reason_shape_reads_as_plain_english(self, reason, kind,
                                                            text):
        assert self.one(reason) == (kind, text)

    def test_a_gap_of_half_a_level_is_not_called_senior(self):
        """It means the title carries no rung at all - the posting open to both
        a first-jobber and a two-year engineer. Calling that senior would put a
        warning on the friendliest rows on the page."""
        assert "senior" not in self.one("title proximity: level 1.5, gap 0.5")[1].lower()

    def test_location_matches_is_dropped_as_noise(self):
        """It repeats the line directly above it in every row."""
        from jobfinder.eligibility import explain
        assert explain(["location matches: Bengaluru, India"]) == []

    def test_experience_comes_before_seniority(self):
        """Ordered by the question a person asks first, and by an explicit topic
        rather than by sniffing the wording - which broke once, when "AI read"
        became "AI's read"."""
        from jobfinder.eligibility import explain
        got = explain(["title proximity: level 1.5, gap 0.5",
                       "location matches: X",
                       "classifier band ZERO_TO_TWO against 0.9y"])
        assert [c["topic"] for c in got] == ["years", "seniority"]

    def test_an_unknown_reason_is_shown_not_swallowed(self):
        from jobfinder.eligibility import explain
        got = explain(["some check nobody has translated yet"])
        assert got == [{"kind": "unsure", "topic": "other",
                        "text": "some check nobody has translated yet"}]

    def test_duplicates_collapse(self):
        from jobfinder.eligibility import explain
        assert len(explain(["title proximity: level 1, gap 0"] * 3)) == 1

    def test_no_reasons_is_no_chips(self):
        from jobfinder.eligibility import explain
        assert explain([]) == [] and explain(None) == []

    @pytest.mark.parametrize("gap,words", [
        (0, "Your level"), (0.0, "Your level"), (0.5, "Open at your level"),
        (1, "One level up"), (1.0, "One level up"), (2, "2 levels up"),
        (None, ""), ("nonsense", ""),
    ])
    def test_gap_in_words(self, gap, words):
        from jobfinder.eligibility import gap_in_words
        assert gap_in_words(gap) == words

    def test_every_stored_reason_in_the_database_translates(self):
        """The real corpus, not a fixture. Any reason falling through to "other"
        is a gap in the table - which is allowed, but should be a deliberate
        choice rather than a surprise."""
        import json
        from jobfinder import config, store
        from jobfinder.eligibility import explain
        if not config.DB_PATH.is_file():  # Opening a session would create it.
            pytest.skip("no local database")
        try:
            with store.session() as conn:
                rows = conn.execute(
                    "SELECT eligibility_reasons FROM jobs "
                    "WHERE eligibility_reasons IS NOT NULL LIMIT 4000"
                ).fetchall()
        except Exception:
            pytest.skip("no local database")
        if not rows:
            pytest.skip("database has no gated rows")
        untranslated = set()
        for row in rows:
            for chip in explain(json.loads(row[0] or "[]")):
                if chip["topic"] == "other":
                    untranslated.add(chip["text"][:70])
        assert not untranslated, f"reasons with no translation: {untranslated}"
