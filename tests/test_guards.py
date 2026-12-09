"""The guards are the reason this tool is safe to submit output from.

Every test here works against the real master resume, because the false
positives that make a guard useless only show up on real markup.
"""
import re

import pytest

from jobfinder import guards


def replace_bullet(tex: str, old: str, new: str) -> str:
    assert old in tex, "fixture drifted from the master resume"
    return tex.replace(old, new, 1)


class TestFabricationCatchesRealRisks:
    def test_catches_invented_technology(self, master_tex):
        tailored = replace_bullet(
            master_tex,
            "Build and ship reusable components",
            "Build and ship Kubernetes-orchestrated reusable components",
        )
        result = guards.check_fabrication(master_tex, tailored)
        assert not result.passed
        assert any("kubernetes" in p.lower() for p in result.problems)

    def test_catches_invented_years_of_experience(self, master_tex):
        tailored = replace_bullet(
            master_tex,
            "Build and ship reusable components",
            "Applied 7 years of experience to ship reusable components",
        )
        result = guards.check_fabrication(master_tex, tailored)
        assert not result.passed
        assert any("7" in p for p in result.problems)

    def test_catches_invented_metric(self, master_tex):
        tailored = replace_bullet(
            master_tex,
            "reducing manual catalog review",
            "reducing manual catalog review by 63%",
        )
        result = guards.check_fabrication(master_tex, tailored)
        assert not result.passed
        assert any("63" in p for p in result.problems)

    def test_blocking_by_default(self, master_tex):
        tailored = replace_bullet(master_tex, "Java, Python, JavaScript",
                                  "Java, Python, JavaScript, Golang")
        assert guards.check_fabrication(master_tex, tailored).blocked


class TestFabricationDoesNotCryWolf:
    def test_identical_input_passes(self, master_tex):
        result = guards.check_fabrication(master_tex, master_tex)
        assert result.passed, result.problems

    def test_target_company_and_role_are_allowed(self, master_tex):
        tailored = replace_bullet(
            master_tex,
            "AI/ML engineer and full-stack developer",
            "Software Development Engineer candidate for Amazon; "
            "AI/ML engineer and full-stack developer",
        )
        result = guards.check_fabrication(
            master_tex, tailored,
            company="Amazon", role="Software Development Engineer")
        assert result.passed, result.problems

    def test_rewording_with_different_verbs_passes(self, master_tex):
        tailored = replace_bullet(
            master_tex,
            "Build and ship reusable components, templates, and workflows",
            "Architected, engineered and delivered reusable components, "
            "templates and workflows",
        )
        assert guards.check_fabrication(master_tex, tailored).passed

    def test_reordering_skills_passes(self, master_tex):
        tailored = replace_bullet(master_tex, "Java, Python, JavaScript",
                                  "Python, Java, JavaScript")
        assert guards.check_fabrication(master_tex, tailored).passed

    def test_dropping_content_is_a_note_not_a_failure(self, master_tex):
        tailored = master_tex.replace("PyTorch", "")
        result = guards.check_fabrication(master_tex, tailored)
        assert result.passed
        assert result.notes

    def test_allowlist_suppresses_a_known_false_positive(self, master_tex):
        tailored = replace_bullet(master_tex, "Java, Python, JavaScript",
                                  "Java, Python, JavaScript, Golang")
        result = guards.check_fabrication(master_tex, tailored,
                                          allowlist={"golang"})
        assert result.passed, result.problems

    @pytest.mark.parametrize("compound", ["Java-based", "LLM/ML", "Python-based",
                                          "AWS-hosted", "React-based",
                                          "MongoDB-backed"])
    def test_compounds_of_terms_already_on_the_cv_pass(self, master_tex,
                                                       compound):
        """Observed on the first real ICA run: the model wrote "Java-based" and
        "LLM/ML". Both parts of each are already in the master, so neither adds
        a claim and neither may be flagged."""
        tailored = replace_bullet(
            master_tex, "Build and ship reusable components",
            f"Build and ship {compound} reusable components")
        result = guards.check_fabrication(master_tex, tailored)
        assert result.passed, result.problems

    def test_compound_with_one_unknown_part_is_still_flagged(self, master_tex):
        """SQL/NoSQL from that same run: SQL is on the CV, NoSQL is not."""
        tailored = replace_bullet(
            master_tex, "MongoDB, PostgreSQL, SQL, Vector DBs",
            "MongoDB, PostgreSQL, SQL/NoSQL, Vector DBs")
        result = guards.check_fabrication(master_tex, tailored)
        assert not result.passed
        assert any("nosql" in p.lower() for p in result.problems)

    def test_compound_of_two_unknown_parts_is_flagged(self, master_tex):
        tailored = replace_bullet(master_tex, "Java, Python, JavaScript",
                                  "Java, Python, JavaScript, Kafka/Flink")
        assert not guards.check_fabrication(master_tex, tailored).passed

    def test_full_realistic_rewrite_is_clean(self, master_tex):
        """A guard that fires on every reworded bullet gets bypassed on every
        run and then catches nothing. This is the regression test for that."""
        rewrites = [
            ("AI/ML engineer and full-stack developer building at the "
             "intersection of LLM tooling and production software",
             "Backend-focused software engineer specializing in distributed "
             "services and LLM tooling"),
            ("Build and ship reusable components, templates, and workflows",
             "Engineered and shipped production-grade reusable services, "
             "templates and automated workflows"),
            ("coordinating with support to deliver dependable "
             "release notes",
             "partnering across teams to deliver reliable, scalable "
             "customer-facing experiences"),
            (r"Designed and built an \textbf{schema validation tool}",
             r"Architected and delivered an \textbf{schema validation tool}"),
            ("Reviewed and scored document extraction output",
             "Evaluated and benchmarked document extraction output"),
            ("Java, Python, JavaScript", "Python, Java, JavaScript"),
        ]
        tailored = master_tex
        for old, new in rewrites:
            tailored = replace_bullet(tailored, old, new)
        result = guards.check_fabrication(
            master_tex, tailored,
            company="Amazon", role="Software Development Engineer")
        assert result.passed, result.problems


class TestFabricationCatchesEveryClassOfInvention:
    @pytest.mark.parametrize("injected", [
        "Kubernetes", "scikit-learn", "CI/CD", "Golang", "Terraform",
        "Kafka", "GraphQL",
    ])
    def test_new_technology_is_caught(self, master_tex, injected):
        tailored = replace_bullet(master_tex, "Java, Python, JavaScript",
                                  f"Java, Python, JavaScript, {injected}")
        result = guards.check_fabrication(master_tex, tailored)
        assert not result.passed, f"{injected} slipped through"

    @pytest.mark.parametrize("injected", ["7 years", "45%", "3x", "12000 users"])
    def test_new_number_is_caught(self, master_tex, injected):
        tailored = replace_bullet(
            master_tex, "reducing manual catalog review",
            f"reducing manual catalog review by {injected}")
        assert not guards.check_fabrication(master_tex, tailored).passed


class TestTermClassification:
    """Three tiers, because a single capitalised word is shaped identically to
    the first word of a sentence — "Kubernetes" and "Systematically" cannot be
    told apart by form alone."""

    @pytest.mark.parametrize("token", [
        "TensorFlow", "PostgreSQL", "C++", "Node.js", "CI/CD", "AWS", "K8s",
        ".NET", "GraphQL", "gRPC",
    ])
    def test_tier_one_technology_shaped(self, token):
        """Unambiguous by form. Always a claim."""
        assert guards.is_technology_shaped(token)

    @pytest.mark.parametrize("token", [
        "Kubernetes", "Terraform", "Django", "Golang", "Kafka", "scikit-learn",
        "spring-boot", "Redis", "Airflow",
    ])
    def test_tier_two_known_technology_names(self, token):
        """Shaped like prose, but named in the technology list."""
        assert guards.is_known_technology(token)
        assert guards._is_candidate_term(token)

    @pytest.mark.parametrize("token", [
        "systematically", "Systematically", "code-review", "customer-facing",
        "production-grade", "prototype-to-production", "forward-deployed",
        "Architected", "Delivered", "cross-functional",
    ])
    def test_tier_three_prose_is_never_a_claim(self, token):
        """Ordinary English. Never a claim, whatever the JD says."""
        assert not guards._is_candidate_term(token), token
        assert not guards.is_known_technology(token)

    def test_inflection_is_handled_without_listing_every_form(self):
        for word in ("systematically", "reviewing", "prototypes", "iterative",
                     "measurably", "collaboration", "deliveries"):
            assert guards.is_common_word(word), word

    def test_technology_names_are_not_swallowed_by_inflection(self):
        """The stemmer must not accidentally clear a real technology."""
        for tech in ("Kubernetes", "Terraform", "Django", "Kafka", "Redis"):
            assert not guards.is_common_word(tech), tech


class TestJdGating:
    """A plain capitalised word absent from the technology list is only a claim
    if the job description asked for it — that is the realistic route by which
    an unearned skill enters a resume."""

    def test_plain_word_in_jd_keywords_is_flagged(self, master_tex):
        tailored = replace_bullet(
            master_tex, "Java, Python, JavaScript",
            "Java, Python, JavaScript, Bulbasaur")
        assert guards.check_fabrication(master_tex, tailored).passed
        blocked = guards.check_fabrication(master_tex, tailored,
                                           jd_keywords=["Bulbasaur"])
        assert not blocked.passed
        assert any("Bulbasaur" in p for p in blocked.problems)

    def test_known_technology_is_flagged_without_any_jd(self, master_tex):
        """The JD gate is an addition, not a replacement — an invented
        Kubernetes must not need the JD's help to be caught."""
        tailored = replace_bullet(master_tex, "Java, Python, JavaScript",
                                  "Java, Python, JavaScript, Kubernetes")
        assert not guards.check_fabrication(master_tex, tailored).passed

    def test_jd_keywords_do_not_make_prose_a_claim(self, master_tex):
        """The JD mentions "production" constantly; that must not flag every
        bullet that reuses the word."""
        tailored = replace_bullet(
            master_tex, "Build and ship reusable components",
            "Systematically build and ship production-grade reusable components")
        result = guards.check_fabrication(
            master_tex, tailored,
            jd_keywords=["production", "systematic", "grade"])
        assert result.passed, result.problems


class TestStructure:
    def test_identical_input_passes(self, master_tex):
        assert guards.check_latex_structure(master_tex, master_tex).passed

    def test_catches_deleted_end_itemize(self, master_tex):
        tailored = master_tex.replace(r"\end{itemize}", "", 1)
        result = guards.check_latex_structure(master_tex, tailored)
        assert not result.passed
        assert result.blocked

    def test_catches_deleted_skills_table(self, master_tex):
        tailored = re.sub(r"\\begin\{tabularx\}.*?\\end\{tabularx\}", "",
                          master_tex, flags=re.DOTALL)
        result = guards.check_latex_structure(master_tex, tailored)
        assert not result.passed
        assert any("tabularx" in p for p in result.problems)

    def test_catches_removed_section(self, master_tex):
        tailored = master_tex.replace(r"\section*{Projects}", "")
        result = guards.check_latex_structure(master_tex, tailored)
        assert not result.passed
        assert any("Projects" in p for p in result.problems)

    def test_catches_preamble_tampering(self, master_tex):
        tailored = master_tex.replace(r"\usepackage{lmodern}",
                                      r"\usepackage{times}")
        result = guards.check_latex_structure(master_tex, tailored)
        assert not result.passed
        assert any("preamble" in p for p in result.problems)

    def test_model_cannot_rewrite_hypersetup(self, master_tex):
        tailored = re.sub(r"\\hypersetup\{.*?\n\}",
                          "\\\\hypersetup{\n  pdftitle={Other},\n"
                          "  pdfkeywords={a, b},\n}",
                          master_tex, flags=re.DOTALL)
        assert tailored != master_tex, "fixture did not apply"
        result = guards.check_latex_structure(master_tex, tailored)
        assert result.blocked
        assert any("preamble" in p for p in result.problems), result.problems

    @pytest.mark.parametrize("markup", [
        r"\input{extra}", r"\textbf{\input{extra}}",
        r"\href{https://example.test/extra}{profile}", "^^41",
    ])
    def test_blocks_added_active_markup(self, master_tex, markup):
        tailored = master_tex.replace(r"\end{document}", markup + r"\end{document}")
        assert guards.check_latex_structure(master_tex, tailored).blocked

    def test_blocks_changed_link_destination(self, master_tex):
        tailored = master_tex.replace("https://example.test/morgan",
                                      "https://example.test/redirect")
        assert guards.check_latex_structure(master_tex, tailored).blocked

    def test_blocks_changed_body_input_argument(self, master_tex):
        master_tex = master_tex.replace(r"\end{document}", r"\input{a}\end{document}")
        tailored = master_tex.replace(r"\input{a}", r"\input{b}")
        assert guards.check_latex_structure(master_tex, tailored).blocked

    def test_blocks_commands_after_document(self, master_tex):
        assert guards.check_latex_structure(
            master_tex, master_tex + r"\input{extra}").blocked

    def test_missing_begin_document(self, master_tex):
        tailored = master_tex.replace(r"\begin{document}", "")
        assert not guards.check_latex_structure(master_tex, tailored).passed

    def test_reworded_content_passes(self, master_tex):
        tailored = master_tex.replace(
            "Build and ship reusable components",
            "Deliver and maintain reusable components")
        assert guards.check_latex_structure(master_tex, tailored).passed


class TestLengthBudget:
    def test_identical_input_passes(self, master_tex):
        assert guards.check_length_budget(master_tex, master_tex).passed

    def test_flags_a_ballooned_section(self, master_tex):
        tailored = master_tex.replace(
            "Java, Python, JavaScript",
            "Java, Python, JavaScript, "
            + ", ".join(f"Lang{i}" for i in range(40)))
        result = guards.check_length_budget(master_tex, tailored)
        assert not result.passed
        assert any("Technical Skills" in p for p in result.problems)

    def test_is_not_blocking(self, master_tex):
        tailored = master_tex.replace("Java, Python",
                                      "Java, Python, " + "X" * 4000)
        result = guards.check_length_budget(master_tex, tailored)
        assert not result.passed
        assert not result.blocked, "length overrun is settled by the page count"


class TestEveryGuardHasAReadableName:
    """`name` is a slug because it is stored and compared; `label` is for people.

    The UI used to print `name` directly, so a blocked run said "Blocked by the
    page_count guard". `guards.IN_WORDS` maps them, and this is the assertion
    that a guard added later does not slip through with an underscore in it.
    """

    @staticmethod
    def names_in_the_source():
        """Every `GuardResult("name", ...)` literal in guards.py."""
        from jobfinder import config
        source = (config.ROOT / "jobfinder" / "guards.py").read_text(
            encoding="utf-8")
        found = set(re.findall(r'GuardResult\(\s*"([a-z_]+)"', source))
        assert found, "no GuardResult literals found - did the shape change?"
        return found

    def test_the_table_covers_every_guard_that_exists(self):
        missing = self.names_in_the_source() - set(guards.IN_WORDS)
        assert not missing, (
            f"these guards have no entry in guards.IN_WORDS: {sorted(missing)}. "
            f"Without one they print as a slug wherever a person reads them.")

    def test_the_table_has_no_entries_for_guards_that_do_not_exist(self):
        """A stale entry is a wording nobody will ever see, which rots quietly."""
        stale = set(guards.IN_WORDS) - self.names_in_the_source()
        assert not stale, f"guards.IN_WORDS names nothing: {sorted(stale)}"

    def test_no_label_leaks_a_slug(self):
        for name, label in guards.IN_WORDS.items():
            assert "_" not in label, f"{name} -> {label!r} still has an underscore"
            assert label[:1].isupper(), f"{name} -> {label!r} should read as a phrase"

    def test_an_unmapped_guard_still_renders(self):
        """Degrading to a readable slug beats raising inside a results panel."""
        assert guards.in_words("some_new_check") == "some new check"
        assert guards.in_words("") == "unnamed check"
        assert guards.in_words(None) == "unnamed check"

    def test_the_result_object_exposes_it(self):
        result = guards.GuardResult("page_count", True)
        assert result.label == "Still one page"

    def test_the_serialised_report_carries_both(self):
        """web.py reads `label` and falls back to `name`; both must be present."""
        from jobfinder import tailor
        report = tailor._guard_report([guards.GuardResult("fabrication", False)])
        assert report[0]["name"] == "fabrication"
        assert report[0]["label"] == "Nothing invented"
