import re

import pytest

from jobfinder import guards, latex, pdfmeta

from .pdfbuild import write_pdf


class TestSafeFilename:
    def test_real_company_names_that_break_naive_sanitisation(self):
        # replace(" ","_").replace("/","-") leaves the periods and the
        # ampersand, which Windows and most ATS dislike.
        got = pdfmeta.safe_filename("Morgan Example",
                                    "J.P. Morgan Chase & Co.", "SDE")
        assert got == "Morgan_Example_J_P_Morgan_Chase_Co_SDE"
        assert not re.search(r'[<>:"/\\|?*&]', got)

    @pytest.mark.parametrize("company", [
        "American Express", "Goldman Sachs", "myKaarma", "AT&T",
        "Ernst & Young", "Yahoo!", "Booking.com", "L'Oréal",
    ])
    def test_no_reserved_characters_survive(self, company):
        got = pdfmeta.safe_filename("Morgan", company, "Engineer")
        assert not re.search(r'[<>:"/\\|?*&,\'.]', got)
        assert not got.endswith((".", " "))

    def test_role_with_slash(self):
        assert "/" not in pdfmeta.safe_filename("Morgan", "Target", "SWE AI/ML")

    def test_collapses_repeated_separators(self):
        assert "__" not in pdfmeta.safe_filename("A  B", "C -- D", "E")

    def test_windows_device_name_is_defused(self):
        assert pdfmeta.safe_filename("CON", "X", "Y").startswith("file_")

    def test_never_returns_empty(self):
        assert pdfmeta.safe_filename("", "", "") == "resume"


class TestBuildTitle:
    def test_with_company(self):
        assert pdfmeta.build_title("Morgan", "Amazon") == "Morgan - Resume (Amazon)"

    def test_without_company(self):
        assert pdfmeta.build_title("Morgan") == "Morgan - Resume"


class TestInjectHypersetup:
    # Java and REST APIs are in the master's body; R&D, C++, CI/CD and
    # "100% test coverage" are not, so the intersection drops those four. That
    # is the point of the fix, not an accident of this fixture.
    KW = ["Java", "REST APIs", "R&D", "C++", "CI/CD", "100% test coverage"]

    def inject(self, tex, **kwargs):
        return pdfmeta.inject_hypersetup(
            tex, title="Morgan - Resume (Amazon)", author="Morgan",
            subject="SDE | Java | Python | AWS", keywords=self.KW, **kwargs)

    def test_overwrites_the_hardcoded_master_values(self, master_tex):
        assert "pdftitle={Morgan Example - Resume}" in master_tex
        out = self.inject(master_tex)
        assert "pdftitle={Morgan - Resume (Amazon)}" in out
        assert "pdftitle={Morgan Example - Resume}" not in out

    def test_adds_subject_and_keywords(self, master_tex):
        out = self.inject(master_tex)
        assert "pdfsubject={SDE | Java | Python | AWS}" in out
        assert "pdfkeywords={" in out

    def test_keywords_are_latex_escaped(self, master_tex):
        """An unescaped & or % fails the compile.

        Rewritten for the keyword intersection: the terms asserted here have to
        be terms that survive it, so the realistic case uses a phrase that is
        genuinely in the master body ("Acme Testing & Reliability Foundation",
        the certification line) rather than the invented "R&D".
        """
        out = pdfmeta.inject_hypersetup(
            master_tex, title="T", author="A", subject="S",
            keywords=["Testing & Reliability", "Java", "REST APIs"])
        block = out[out.find(r"\hypersetup"): out.find(r"\pagestyle")]
        assert r"Testing \& Reliability" in block
        # These need no escaping and must not be mangled.
        assert "REST APIs" in block

    def test_percent_in_a_kept_keyword_is_escaped(self):
        """100% would end the line as a comment unescaped.

        No master keyword contains a literal %, so the body is supplied directly
        — the escaping rule is what is under test here, not the intersection.
        """
        out = pdfmeta.inject_hypersetup(
            "\\documentclass{article}\n\\begin{document}\nx\n\\end{document}\n",
            title="T", author="A", subject="S",
            keywords=["100% test coverage", "C++", "CI/CD"],
            body_text="we hit 100% test coverage with C++ and CI/CD")
        block = out[: out.find(r"\begin{document}")]
        assert r"100\%" in block
        assert "C++" in block and "CI/CD" in block

    def test_preserves_unrelated_options(self, master_tex):
        out = self.inject(master_tex)
        assert "colorlinks=true" in out
        assert "urlcolor=accent" in out
        assert "linkcolor=accent" in out

    def test_is_idempotent(self, master_tex):
        once = self.inject(master_tex)
        assert self.inject(once) == once

    def test_result_is_still_balanced_latex(self, master_tex):
        out = self.inject(master_tex)
        assert latex.unbalanced_environments(out) == []
        assert out.count(r"\hypersetup") == 1

    def test_rewrites_only_the_uncommented_preamble_block(self, master_tex):
        comment = "% Example: " + r"\hypersetup{pdftitle={leave this alone}}" + "\n"
        original = comment + master_tex
        out = self.inject(original)
        assert out.startswith(comment)
        assert latex.body_of(out) == latex.body_of(original)
        assert guards.check_latex_structure(original, out).blocked

    def test_creates_a_block_when_none_exists(self):
        tex = ("\\documentclass{article}\n\\usepackage{hyperref}\n"
               "\\begin{document}\nhi\n\\end{document}\n")
        out = self.inject(tex)
        assert out.count(r"\hypersetup") == 1
        assert out.index(r"\hypersetup") < out.index(r"\begin{document}")
        assert out.index(r"\usepackage{hyperref}") < out.index(r"\hypersetup")

    def test_empty_keywords_omits_the_field(self, master_tex):
        out = pdfmeta.inject_hypersetup(master_tex, "T", "A", "S", [])
        assert "pdfkeywords=" not in out


class TestKeywordIntersection:
    """PDF metadata keywords are inert for ATS parsing.

    Apache Tika's PDFParser routes DocInfo/XMP into a Metadata map and body text
    into the ContentHandler — disjoint channels that never mix. Verified: a
    sentinel written to /Keywords is in the file bytes and absent from both pypdf
    and poppler extraction. So a keyword absent from the body buys nothing and
    reads as stuffing on the ATS parsed-text pane. The live case was 44 keywords
    on the Amazon SDE resume, 10 of them nowhere in the visible text.
    """

    BODY = ("Morgan Example, Pune. Acme. Java, Python, SQLite, "
            "Example Content Manager, Git. Example Database Developer "
            "Certified.")

    def test_present_keywords_are_kept_in_order(self):
        assert pdfmeta.body_keywords(
            ["Python", "Java", "SQLite"], self.BODY) == ["Python", "Java", "SQLite"]

    def test_absent_keywords_are_dropped(self):
        # Terms found in a job description and absent from the body.
        orphans = ["Software Development Engineer", "SDE", "OOP",
                   "Distributed Systems", "Microservices", "MCP", "Ownership",
                   "Bias for Action", "Customer Obsession", "Deliver Results"]
        assert pdfmeta.body_keywords(orphans, self.BODY) == []

    def test_matching_is_case_and_whitespace_insensitive(self):
        # hyperref writes keywords on wrapped lines, and extraction turns the
        # wrap into a newline, so a multi-word term must still match.
        assert pdfmeta.body_keywords(
            ["example   content\nmanager"],
            "Example Content Manager is the platform") == [
                "example   content\nmanager"]

    def test_duplicates_collapse(self):
        assert pdfmeta.body_keywords(["Java", "java", "JAVA"],
                                     self.BODY) == ["Java"]

    def test_inject_intersects_against_the_tex_body_by_default(self, master_tex):
        out = pdfmeta.inject_hypersetup(
            master_tex, "T", "A", "S",
            ["Java", "Kubernetes", "SQLite", "Microservices"])
        block = out[out.find(r"\hypersetup"): out.find(r"\pagestyle")]
        assert "pdfkeywords={Java, SQLite}" in block
        assert "Kubernetes" not in block and "Microservices" not in block

    def test_inject_omits_the_field_when_nothing_survives(self, master_tex):
        out = pdfmeta.inject_hypersetup(
            master_tex, "T", "A", "S", ["Kubernetes", "Distributed Systems"])
        assert "pdfkeywords=" not in out

    def test_inject_stays_idempotent_under_the_intersection(self, master_tex):
        once = pdfmeta.inject_hypersetup(
            master_tex, "T", "A", "S", ["Java", "Kubernetes", "SQLite"])
        assert pdfmeta.inject_hypersetup(
            once, "T", "A", "S", ["Java", "Kubernetes", "SQLite"]) == once


class TestWriteInfo:
    TEXT = ("Morgan Example\nAcme Pune\nJava Python SQLite\n"
            "morgan@example.test\n202-555-0142\n" + "x " * 200)

    def test_keywords_are_intersected_with_the_extracted_text(self, tmp_path):
        path = write_pdf(tmp_path / "r.pdf", self.TEXT)
        pdfmeta.write_info(path, author="Morgan", company="Amazon",
                           subject="SDE",
                           keywords=["Java", "Microservices", "SQLite", "SDE"])
        info = pdfmeta.read_info(path)
        assert info["/Keywords"] == "Java, SQLite"

    def test_the_field_is_removed_when_nothing_survives(self, tmp_path):
        path = write_pdf(tmp_path / "r.pdf", self.TEXT)
        pdfmeta.write_info(path, author="Morgan", company="Amazon",
                           subject="SDE",
                           keywords=["Microservices", "Distributed Systems"])
        assert "/Keywords" not in pdfmeta.read_info(path)

    def test_a_stuffed_keywords_value_already_in_the_file_is_corrected(
            self, tmp_path):
        # hyperref may have written the stuffed list at compile time, so it has
        # to be overwritten, not merely left alone.
        path = write_pdf(tmp_path / "r.pdf", self.TEXT,
                         metadata={"/Keywords": "Microservices, OOP, SDE"})
        assert "Microservices" in pdfmeta.read_info(path)["/Keywords"]
        pdfmeta.write_info(path, author="Morgan", company="Amazon",
                           subject="SDE", keywords=["Java"])
        assert pdfmeta.read_info(path)["/Keywords"] == "Java"

    def test_title_author_creator_and_producer_are_still_written(self, tmp_path):
        # Kept on purpose: /Title is the PDF viewer's tab label, and overwriting
        # /Creator and /Producer removes the pdfTeX fingerprint. Neither reason
        # depends on the ATS keyword myth, so neither gets stripped in a burst
        # of zeal.
        path = write_pdf(tmp_path / "r.pdf", self.TEXT)
        pdfmeta.write_info(path, author="Morgan", company="Amazon",
                           subject="SDE | Java", keywords=[])
        info = pdfmeta.read_info(path)
        assert info["/Title"] == "Morgan - Resume (Amazon)"
        assert info["/Author"] == "Morgan"
        assert info["/Creator"] == "Morgan"
        assert info["/Producer"] == "Morgan"
        assert info["/Subject"] == "SDE | Java"
        assert "pdfTeX" not in info["/Producer"]

    def test_the_result_passes_the_ats_parse_guard(self, tmp_path):
        path = write_pdf(tmp_path / "r.pdf", self.TEXT)
        pdfmeta.write_info(path, author="Morgan", company="Amazon",
                           subject="SDE",
                           keywords=["Java", "Microservices", "SQLite"])
        result = guards.check_ats_parse(
            path, ["Example", "Acme", "Java", "Python", "SQLite"])
        assert result.passed, result.problems
        # Nothing orphaned survived, so there is no stuffing note to raise.
        assert not any("Microservices" in note for note in result.notes)
