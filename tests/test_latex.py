from jobfinder import latex


class TestLatexEscape:
    def test_jd_keywords_that_break_a_naive_implementation(self):
        assert latex.latex_escape("R&D") == r"R\&D"
        assert latex.latex_escape("100%") == r"100\%"
        assert latex.latex_escape("a_b") == r"a\_b"
        assert latex.latex_escape("#1") == r"\#1"
        assert latex.latex_escape("$5") == r"\$5"

    def test_characters_that_need_no_escape_are_untouched(self):
        for safe in ("C++", "Node.js", "CI/CD", "REST APIs", "AI/ML"):
            assert latex.latex_escape(safe) == safe

    def test_backslash_does_not_re_escape_its_own_output(self):
        # Sequential str.replace produces \textbackslash\{\}path here.
        assert latex.latex_escape(r"\path") == r"\textbackslash{}path"

    def test_caret_and_tilde(self):
        assert latex.latex_escape("x^2") == r"x\textasciicircum{}2"
        assert latex.latex_escape("~/home") == r"\textasciitilde{}/home"

    def test_braces(self):
        assert latex.latex_escape("{a}") == r"\{a\}"


class TestStripComments:
    def test_drops_comment_to_end_of_line(self):
        assert latex.strip_comments("keep % drop\nnext") == "keep \nnext"

    def test_keeps_escaped_percent(self):
        assert latex.strip_comments(r"90\% done % note") == "90\\% done "


class TestTexToText:
    def test_resolves_escapes_inside_macro_arguments(self, master_tex):
        text = latex.tex_to_text(master_tex)
        assert "Team_Atlas" in text
        assert "DATA_RULES.md" in text
        assert r"\_" not in text

    def test_no_markup_survives(self, master_tex):
        text = latex.tex_to_text(master_tex)
        assert "\\" not in text
        assert "{" not in text and "}" not in text

    def test_tabularx_column_spec_is_not_content(self, master_tex):
        assert "@{}l X@{}" not in latex.tex_to_text(master_tex)
        assert "textwidth" not in latex.tex_to_text(master_tex)

    def test_href_keeps_label_drops_url(self):
        tex = (r"\begin{document}\href{https://example.com/x}{example.com}"
               r"\end{document}")
        text = latex.tex_to_text(tex)
        assert "example.com" in text
        assert "https" not in text

    def test_ampersand_escape_survives_the_separator_pass(self):
        tex = r"\begin{document}Cloud \& Tools: a & b\end{document}"
        assert "Cloud & Tools" in latex.tex_to_text(tex)

    def test_layout_numbers_are_not_content(self):
        tex = r"\begin{document}\vspace{-2pt}Real 42\\[5pt]end\end{document}"
        text = latex.tex_to_text(tex)
        assert "42" in text
        assert "-2pt" not in text and "5pt" not in text

    def test_math_symbols(self):
        tex = r"\begin{document}Example Lab $\times$ Archive Club\end{document}"
        assert "Example Lab x Archive Club" in latex.tex_to_text(tex)

    def test_fixture_renders_to_a_known_size(self, master_tex):
        """Pins the parser against drift: the master is 1,506 rendered chars."""
        assert sum(latex.section_budgets(master_tex).values()) == 1506


class TestSections:
    def test_finds_the_real_sections(self, master_tex):
        names = set(latex.split_sections(master_tex))
        assert "Education" in names
        assert "Experience" in names
        assert "Projects" in names
        assert "Technical Skills" in names
        assert "_header" in names

    def test_budgets_are_positive(self, master_tex):
        assert all(v > 0 for v in latex.section_budgets(master_tex).values())


class TestEnvironments:
    def test_master_is_balanced(self, master_tex):
        assert latex.unbalanced_environments(master_tex) == []

    def test_detects_missing_end(self):
        assert latex.unbalanced_environments(r"\begin{itemize}\item a") != []

    def test_detects_crossed_environments(self):
        tex = r"\begin{itemize}\begin{center}\end{itemize}\end{center}"
        assert latex.unbalanced_environments(tex) != []


class TestDeterministicRepairs:
    """Things models drop that the structure guard cannot see, because it
    compares comment-stripped preambles."""

    def test_restores_a_dropped_magic_comment(self, master_tex):
        assert master_tex.startswith("%!TEX program = pdflatex")
        stripped = master_tex.split("\n", 1)[1]
        repaired = latex.restore_magic_comments(master_tex, stripped)
        assert repaired.startswith("%!TEX program = pdflatex")
        assert repaired.count("%!TEX") == 1

    def test_is_idempotent(self, master_tex):
        once = latex.restore_magic_comments(master_tex, master_tex)
        assert latex.restore_magic_comments(master_tex, once) == once
        assert once.count("%!TEX") == 1

    def test_no_magic_comment_in_master_changes_nothing(self):
        assert latex.restore_magic_comments(r"\documentclass{a}", "x") == "x"

    def test_tolerates_whitespace_variants(self, master_tex):
        """A model rewriting "%!TEX" as "% !TEX" must not get a duplicate."""
        variant = "% !TEX program = pdflatex\n" + r"\documentclass{a}"
        assert latex.restore_magic_comments(master_tex, variant) == variant

    def test_trailing_newline_normalised(self):
        assert latex.normalise_trailing_newline("a") == "a\n"
        assert latex.normalise_trailing_newline("a\n\n\n") == "a\n"
        assert latex.normalise_trailing_newline("a\n") == "a\n"
