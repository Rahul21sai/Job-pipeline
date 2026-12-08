"""The post-compile half of the pipeline, exercised on real PDF bytes.

These PDFs come from pdfbuild rather than from pdflatex, so the suite works in a
clean checkout with no TeX installed. The metadata, page-count and
text-extraction code under test does not care where the bytes came from.
"""
import pytest

from jobfinder import guards, latex, pdfmeta, scoring

from .pdfbuild import write_pdf


@pytest.fixture
def resume_pdf(tmp_path, master_tex):
    """A PDF carrying the master resume's actual rendered text."""
    return write_pdf(tmp_path / "resume.pdf", latex.tex_to_text(master_tex))


class TestWriteInfo:
    KW = ["Java", "REST APIs", "AWS", "R&D", "C++"]

    def test_round_trip(self, resume_pdf):
        pdfmeta.write_info(resume_pdf, "Morgan Example", "Amazon",
                           "SDE | Java | Python | AWS", self.KW)
        info = pdfmeta.read_info(resume_pdf)
        assert info["/Title"] == "Morgan Example - Resume (Amazon)"
        assert info["/Author"] == "Morgan Example"
        assert info["/Subject"] == "SDE | Java | Python | AWS"
        # /Keywords is now intersected with the text extracted from the PDF,
        # because metadata keywords absent from the body are inert for ATS
        # parsing and read as stuffing to a human (see pdfmeta's docstring).
        # Java, REST APIs and AWS are in the master's body; R&D and C++ are not.
        assert info["/Keywords"] == "Java, REST APIs, AWS"
        assert info["/Creator"] == "Morgan Example"
        assert info["/Producer"] == "Morgan Example"
        assert info["/ModDate"].startswith("D:")

    def test_removes_the_tool_fingerprint(self, tmp_path):
        """Producer normally names the PDF engine. ATS-wise it should say you."""
        path = write_pdf(tmp_path / "x.pdf", "hello")
        pdfmeta.write_info(path, "Morgan", "Visa", "s", ["a"])
        assert pdfmeta.read_info(path)["/Producer"] == "Morgan"

    def test_keywords_are_not_latex_escaped_in_the_pdf(self, tmp_path):
        """LaTeX escaping belongs in the .tex, not in the /Info dictionary.

        The body now states both terms so they survive the keyword intersection;
        escaping is what is under test here, not the intersection.
        """
        path = write_pdf(tmp_path / "x.pdf", "we shipped R&D at 100% coverage")
        pdfmeta.write_info(path, "Morgan", "X", "s", ["R&D", "100%"])
        assert pdfmeta.read_info(path)["/Keywords"] == "R&D, 100%"

    def test_page_content_is_preserved(self, resume_pdf):
        before = pdfmeta.pdf_text(resume_pdf)
        pdfmeta.write_info(resume_pdf, "Morgan", "X", "s", ["a"])
        assert pdfmeta.pdf_text(resume_pdf) == before

    def test_is_idempotent(self, resume_pdf):
        pdfmeta.write_info(resume_pdf, "Morgan", "X", "s", ["a"])
        first = pdfmeta.read_info(resume_pdf)
        pdfmeta.write_info(resume_pdf, "Morgan", "X", "s", ["a"])
        second = pdfmeta.read_info(resume_pdf)
        assert {k: v for k, v in first.items() if k != "/ModDate"} == \
               {k: v for k, v in second.items() if k != "/ModDate"}

    def test_explicit_title_overrides_the_default(self, resume_pdf):
        pdfmeta.write_info(resume_pdf, "Morgan", "X", "s", ["a"],
                           title="Custom Title")
        assert pdfmeta.read_info(resume_pdf)["/Title"] == "Custom Title"


class TestPageCount:
    def test_single_page(self, resume_pdf):
        assert pdfmeta.page_count(resume_pdf) == 1

    def test_two_pages(self, tmp_path, master_tex):
        path = write_pdf(tmp_path / "two.pdf", latex.tex_to_text(master_tex),
                         pages=2)
        assert pdfmeta.page_count(path) == 2

    def test_guard_passes_on_match(self, resume_pdf):
        assert guards.check_page_count(resume_pdf, 1).passed

    def test_guard_flags_the_overflow_to_page_two(self, tmp_path, master_tex):
        """The real failure this catches: tailoring pushed a one-page resume
        onto a second page."""
        path = write_pdf(tmp_path / "two.pdf", latex.tex_to_text(master_tex),
                         pages=2)
        result = guards.check_page_count(path, 1)
        assert not result.passed
        assert "2 page" in result.problems[0]

    def test_guard_is_non_blocking(self, tmp_path):
        path = write_pdf(tmp_path / "two.pdf", "x", pages=2)
        assert not guards.check_page_count(path, 1).blocked

    def test_guard_reports_an_unreadable_file(self, tmp_path):
        broken = tmp_path / "broken.pdf"
        broken.write_bytes(b"not a pdf at all")
        assert not guards.check_page_count(str(broken), 1).passed


class TestCoverageOnTheRealArtifact:
    def test_master_covers_its_own_skills(self, resume_pdf):
        """Scoring runs on text extracted from the PDF, not on the .tex, so
        this confirms the extraction path feeds the scorer correctly."""
        text = pdfmeta.pdf_text(resume_pdf)
        keywords = ["Java", "Python", "SQLite", "MongoDB", "REST APIs",
                    "PyTorch", "PostgreSQL"]
        coverage, matched, missing = scoring.ats_coverage(text, keywords)
        assert coverage == 100.0, f"missing: {missing}"
        assert set(matched) == set(keywords)

    def test_absent_keywords_are_reported_missing(self, resume_pdf):
        text = pdfmeta.pdf_text(resume_pdf)
        coverage, matched, missing = scoring.ats_coverage(
            text, ["Java", "Kubernetes", "Rust", "Terraform"])
        assert coverage == 25.0
        assert matched == ["Java"]
        assert set(missing) == {"Kubernetes", "Rust", "Terraform"}


class TestLigatureNormalisation:
    """LaTeX renders fi/fl as single glyphs U+FB01/U+FB02, so text extracted
    from a compiled PDF contains "Certiﬁed" and "workﬂows". Without
    normalisation those words are present in the resume yet score as missing,
    and the coverage number is silently understated."""

    LIGATURE_TEXT = ("Example Lab Certiﬁed Developer. Built workﬂows that "
                     "classiﬁes events oﬄine.")

    @pytest.mark.parametrize("keyword", ["Certified", "workflows",
                                         "classifies", "offline"])
    def test_ligature_words_still_match(self, keyword):
        coverage, matched, _ = scoring.ats_coverage(self.LIGATURE_TEXT,
                                                   [keyword])
        assert coverage == 100.0, f"{keyword} lost to a ligature"
        assert matched == [keyword]

    def test_genuinely_absent_word_still_misses(self):
        coverage, _, missing = scoring.ats_coverage(self.LIGATURE_TEXT,
                                                   ["Kubernetes"])
        assert coverage == 0.0
        assert missing == ["Kubernetes"]

    def test_all_latex_ligatures_are_handled(self):
        for glyph, plain in (("ﬀ", "ff"), ("ﬁ", "fi"),
                             ("ﬂ", "fl"), ("ﬃ", "ffi"),
                             ("ﬄ", "ffl")):
            text = f"we use a{glyph}x here"
            coverage, _, _ = scoring.ats_coverage(text, [f"a{plain}x"])
            assert coverage == 100.0, f"U+{ord(glyph):04X} not normalised"

    def test_keyword_written_with_a_ligature_also_matches(self):
        coverage, _, _ = scoring.ats_coverage("Adobe Certified Developer",
                                              ["Certiﬁed"])
        assert coverage == 100.0


class TestAtsTextFidelity:
    """Measured finding: tectonic (XeTeX) emits ligature glyphs, pdflatex does
    not. An ATS matching extracted text exactly would miss those words."""

    def test_clean_text_passes(self, tmp_path):
        path = write_pdf(tmp_path / "clean.pdf",
                         "Adobe Certified Developer built workflows")
        assert guards.check_ats_text_fidelity(path).passed

    def test_ligatures_are_flagged(self):
        found, affected = guards.ligature_problems(
            "Adobe Certiﬁed built workﬂows")
        assert found == ["ﬁ", "ﬂ"]
        assert affected == ["Certiﬁed", "workﬂows"]

    def test_clean_text_has_no_problems(self):
        assert guards.ligature_problems("Certified workflows") == ([], [])

    @pytest.mark.parametrize("glyph", ["ﬀ", "ﬁ", "ﬂ", "ﬃ",
                                       "ﬄ", "ﬅ", "ﬆ"])
    def test_every_latex_ligature_is_detected(self, glyph):
        found, _ = guards.ligature_problems(f"a{glyph}b")
        assert found == [glyph], f"U+{ord(glyph):04X} not detected"

    def test_punctuation_is_stripped_from_affected_words(self):
        _, affected = guards.ligature_problems("workﬂows.")
        assert affected == ["workﬂows"]

    def test_is_non_blocking_even_when_it_fails(self, tmp_path):
        """A property of the engine, not the tailoring. The PDF is still fine
        for a human reader, so it must not abort the run."""
        broken = tmp_path / "broken.pdf"
        broken.write_bytes(b"not a pdf")
        assert not guards.check_ats_text_fidelity(str(broken)).blocked

    def test_pdflatex_is_preferred_over_tectonic(self):
        """Engine order encodes the ligature finding."""
        from jobfinder import config
        order = list(config.ENGINE_ORDER)
        assert order.index("pdflatex") < order.index("tectonic")
