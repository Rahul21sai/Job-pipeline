"""End-to-end pipeline against a stub LLM and a stub compiler.

This exercises the whole of tailor.run() — both calls, every guard, hypersetup
injection, /Info writing, page counting and coverage scoring — at zero API cost
and with no TeX distribution installed.

What it deliberately does NOT prove: that real LaTeX compiles the output. Only
a real engine can show that.
"""
import json
from pathlib import Path

import pytest

from jobfinder import (compiler, config, latex, llm, pdfmeta, prompts,
                       tailor)
from jobfinder.profile import load_profile

from .pdfbuild import write_pdf

JD = """
Software Development Engineer, Bengaluru

Responsibilities:
- Build and operate backend services in Java
- Design and consume REST APIs
- Work with AWS and relational databases
- Partner with cross-functional teams

Requirements:
- Strong Java and Python
- Experience with REST APIs and SQL
- Familiarity with Git and Maven
- New grads welcome
"""

CANNED_KEYWORDS = ["Java", "Python", "REST APIs", "AWS", "SQL", "Git", "Maven",
                   "backend services", "cross-functional"]

# Realistic rewrites: reworded, reordered, no new facts.
REWRITES = [
    ("AI/ML engineer and full-stack developer building at the intersection of "
     "LLM tooling and production software",
     "Backend-focused software engineer building production services and "
     "LLM tooling"),
    ("Build and ship reusable components, templates, and workflows",
     "Engineered and shipped production-grade reusable services, templates "
     "and workflows"),
    ("Java, Python, JavaScript", "Java, Python, JavaScript"),
]


def make_tailored(master: str) -> str:
    out = master
    for old, new in REWRITES:
        assert old in out, f"fixture drifted: {old[:40]!r}"
        out = out.replace(old, new, 1)
    return out


@pytest.fixture
def profile(master_tex, tmp_path):
    path = tmp_path / "master.tex"
    path.write_text(master_tex, encoding="utf-8")
    return load_profile(str(path), "Morgan Example")


@pytest.fixture
def stub_llm(monkeypatch, master_tex):
    """Replace both API calls. Records what each was asked."""
    calls: list[dict] = []
    state = {"tailored": make_tailored(master_tex),
             "metadata": {"keywords": CANNED_KEYWORDS,
                          "subject": "SDE | Java | Python | AWS",
                          "changes_summary": "Reframed bullets toward backend "
                                             "services. Reordered skills."}}

    def fake_call(system_prompt, user_prompt, max_tokens=4096, provider=None,
                  retries=3):
        is_metadata = "ATS keyword extraction" in system_prompt
        calls.append({"kind": "metadata" if is_metadata else "tailor",
                      "system": system_prompt, "user": user_prompt,
                      "max_tokens": max_tokens})
        llm.last_usage = llm.Usage("stub", "stub", 1000, 500)
        if is_metadata:
            return json.dumps(state["metadata"])
        return state["tailored"]

    monkeypatch.setattr(llm, "call_llm", fake_call)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-stub")
    return {"calls": calls, "state": state}


@pytest.fixture
def stub_compiler(monkeypatch):
    """Render the .tex to text and emit a real PDF, standing in for pdflatex."""
    seen: list[str] = []

    def fake_compile(tex_content, output_dir, basename, engine=None):
        seen.append(tex_content)
        target = Path(output_dir) / f"{basename}.pdf"
        return write_pdf(target, latex.tex_to_text(tex_content))

    monkeypatch.setattr(compiler, "find_engine",
                        lambda: compiler.Engine("stub", "stub", False))
    monkeypatch.setattr(compiler, "compile_tex", fake_compile)
    monkeypatch.setattr(compiler, "master_page_count",
                        lambda master, engine=None: 1)
    return seen


# ── Happy path ───────────────────────────────────────────────────────────────
class TestFullPipeline:
    def test_completes_and_reports(self, profile, stub_llm, stub_compiler,
                                   tmp_path):
        result = tailor.run(profile, JD, "Amazon",
                            "Software Development Engineer",
                            output_dir=tmp_path / "out", quiet=True)
        assert result.company == "Amazon"
        assert result.keywords == CANNED_KEYWORDS
        assert result.subject == "SDE | Java | Python | AWS"
        assert "Reframed bullets" in result.changes_summary
        assert result.page_count == 1
        assert result.coverage is not None

    def test_exactly_two_api_calls_in_order(self, profile, stub_llm,
                                            stub_compiler, tmp_path):
        tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path, quiet=True)
        assert [c["kind"] for c in stub_llm["calls"]] == ["metadata", "tailor"]

    def test_call_one_never_sees_latex(self, profile, stub_llm, stub_compiler,
                                       tmp_path):
        """The whole reason for the two-call split."""
        tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path, quiet=True)
        metadata_call = stub_llm["calls"][0]
        assert "\\documentclass" not in metadata_call["user"]
        assert "\\begin{document}" not in metadata_call["user"]

    def test_call_two_receives_keywords_and_budgets(self, profile, stub_llm,
                                                   stub_compiler, tmp_path):
        """Call 1's output steers Call 2 — they are not independent."""
        tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path, quiet=True)
        user = stub_llm["calls"][1]["user"]
        assert "REST APIs" in user
        assert "Technical Skills:" in user
        assert "\\documentclass" in user

    def test_all_artifacts_written(self, profile, stub_llm, stub_compiler,
                                   tmp_path):
        result = tailor.run(profile, JD, "Amazon", "SDE",
                            output_dir=tmp_path / "out", quiet=True)
        for path in (result.tex_path, result.meta_path, result.pdf_path):
            assert Path(path).exists(), path
        assert Path(result.pdf_path).stat().st_size > 0

    def test_filenames_are_derived_safely(self, profile, stub_llm,
                                          stub_compiler, tmp_path):
        result = tailor.run(profile, JD, "J.P. Morgan Chase & Co.",
                            "SWE AI/ML", output_dir=tmp_path, quiet=True)
        assert Path(result.pdf_path).name == (
            "Morgan_Example_J_P_Morgan_Chase_Co_SWE_AI_ML_Resume.pdf")

    def test_metadata_json_backup_is_valid(self, profile, stub_llm,
                                           stub_compiler, tmp_path):
        result = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                            quiet=True)
        data = json.loads(Path(result.meta_path).read_text(encoding="utf-8"))
        assert data["keywords"] == CANNED_KEYWORDS
        assert data["keyword_source"] == "model"

    def test_same_company_and_role_have_separate_artifacts(
            self, profile, stub_llm, stub_compiler, tmp_path):
        first = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                           quiet=True)
        first_pdf = Path(first.pdf_path).read_bytes()
        stub_llm["state"]["metadata"]["subject"] = "Different requisition"
        second = tailor.run(profile, JD + " Different requisition.", "Amazon",
                            "SDE", output_dir=tmp_path, quiet=True)

        assert first.pdf_path != second.pdf_path
        assert first.tex_path != second.tex_path
        assert first.meta_path != second.meta_path
        assert Path(first.pdf_path).read_bytes() == first_pdf
        assert pdfmeta.read_info(second.pdf_path)["/Subject"] == "Different requisition"

    def test_token_usage_is_accumulated_across_both_calls(
            self, profile, stub_llm, stub_compiler, tmp_path):
        result = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                            quiet=True)
        assert result.input_tokens == 2000
        assert result.output_tokens == 1000


class TestMetadataReachesThePdf:
    def test_hypersetup_is_injected_before_compiling(
            self, profile, stub_llm, stub_compiler, tmp_path):
        """Not after. hyperref must write /Info and XMP consistently, which it
        can only do if the values are present at compile time."""
        tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path, quiet=True)
        compiled = stub_compiler[0]
        assert ("pdftitle={Morgan Example - Resume (Amazon)}"
                in compiled)
        assert "pdfkeywords={" in compiled
        assert "pdfsubject={SDE | Java | Python | AWS}" in compiled

    def test_saved_tex_matches_what_was_compiled(self, profile, stub_llm,
                                                 stub_compiler, tmp_path):
        result = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                            quiet=True)
        assert Path(result.tex_path).read_text(encoding="utf-8") == \
               stub_compiler[0]

    def test_info_dictionary_is_written(self, profile, stub_llm, stub_compiler,
                                        tmp_path):
        result = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                            quiet=True)
        info = pdfmeta.read_info(result.pdf_path)
        assert info["/Title"] == "Morgan Example - Resume (Amazon)"
        assert info["/Author"] == "Morgan Example"
        assert info["/Subject"] == "SDE | Java | Python | AWS"
        assert "REST APIs" in info["/Keywords"]
        assert info["/Producer"] == "Morgan Example"

    def test_coverage_is_scored_on_the_pdf_not_the_source(
            self, profile, stub_llm, stub_compiler, tmp_path):
        result = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                            quiet=True)
        assert result.coverage >= 60.0
        assert "Java" in result.matched_keywords
        assert set(result.matched_keywords) | set(result.missing_keywords) == \
               set(CANNED_KEYWORDS)

    def test_every_guard_runs_in_order(self, profile, stub_llm, stub_compiler,
                                       tmp_path):
        result = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                            quiet=True)
        # Six guards now. ats_parse joined the list because ats_text only sees
        # ligature glyphs: a broken text layer can drop or substitute characters
        # without emitting one, so the known-literal round-trip is what actually
        # catches it. This assertion exists to fail if a guard is ever silently
        # dropped from the pipeline - keep it exact.
        assert [g.name for g in result.guard_results] == [
            "structure", "fabrication", "length", "page_count", "ats_text",
            "ats_parse"]
        assert all(g.passed for g in result.guard_results), \
            [(g.name, g.problems) for g in result.guard_results]


# ── Guards inside the pipeline ───────────────────────────────────────────────
class TestGuardsBlockTheRun:
    def test_fabrication_aborts_and_keeps_the_tex(self, profile, stub_llm,
                                                  stub_compiler, tmp_path):
        stub_llm["state"]["tailored"] = stub_llm["state"]["tailored"].replace(
            "Java, Python, JavaScript", "Java, Python, JavaScript, Kubernetes")

        with pytest.raises(tailor.TailorAborted) as excinfo:
            tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                       quiet=True)
        assert "fabrication" in str(excinfo.value)
        # The specific claim must reach the caller, for the web UI.
        assert any("Kubernetes" in p
                   for g in excinfo.value.guard_report for p in g["problems"])

        # The expensive artifact must survive the abort.
        saved = list(Path(tmp_path).glob("attempt-*/*_Resume.tex"))
        assert saved, "tailored .tex was lost on abort"
        assert "Kubernetes" in saved[0].read_text(encoding="utf-8")

    def test_no_pdf_is_produced_when_blocked(self, profile, stub_llm,
                                             stub_compiler, tmp_path):
        stub_llm["state"]["tailored"] = stub_llm["state"]["tailored"].replace(
            "Java, Python", "Java, Python, Terraform")
        with pytest.raises(tailor.TailorAborted):
            tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                       quiet=True)
        assert list(Path(tmp_path).glob("attempt-*/*.pdf")) == []
        assert stub_compiler == [], "compiler ran despite a blocking guard"

    def test_allow_new_claims_overrides_fabrication(self, profile, stub_llm,
                                                    stub_compiler, tmp_path):
        stub_llm["state"]["tailored"] = stub_llm["state"]["tailored"].replace(
            "Java, Python, JavaScript", "Java, Python, JavaScript, Kubernetes")
        result = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                            allow_new_claims=True, quiet=True)
        assert Path(result.pdf_path).exists()
        fabrication = next(g for g in result.guard_results
                           if g.name == "fabrication")
        assert not fabrication.passed
        assert not fabrication.blocking, "override should downgrade, not hide"
        assert fabrication.problems, "the flagged claims must still be reported"

    def test_structure_damage_aborts(self, profile, stub_llm, stub_compiler,
                                     tmp_path):
        stub_llm["state"]["tailored"] = stub_llm["state"]["tailored"].replace(
            r"\end{itemize}", "", 1)
        with pytest.raises(tailor.TailorAborted) as excinfo:
            tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                       quiet=True)
        assert "structure" in str(excinfo.value)

    def test_structure_damage_is_not_overridable_by_allow_new_claims(
            self, profile, stub_llm, stub_compiler, tmp_path):
        """--allow-new-claims is about claims, not broken LaTeX."""
        stub_llm["state"]["tailored"] = stub_llm["state"]["tailored"].replace(
            r"\section*{Projects}", "")
        with pytest.raises(tailor.TailorAborted):
            tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                       allow_new_claims=True, quiet=True)

    def test_non_latex_response_aborts(self, profile, stub_llm, stub_compiler,
                                       tmp_path):
        stub_llm["state"]["tailored"] = "I'm sorry, I can't help with that."
        with pytest.raises(tailor.TailorAborted) as excinfo:
            tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                       quiet=True)
        assert "did not return a LaTeX document" in str(excinfo.value)


class TestOverflowArtifacts:
    @pytest.mark.parametrize("retry_pages", [1, 2])
    def test_only_fitting_retry_replaces_result(
            self, retry_pages, profile, stub_llm, stub_compiler, monkeypatch, tmp_path):
        compiled = []
        initial = stub_llm["state"]["tailored"]
        shorter = initial.replace("coordinating with support to deliver", "delivering")
        monkeypatch.setattr(config, "PAGE_OVERFLOW_RETRY", True)
        monkeypatch.setattr(tailor, "tailor_latex",
                            lambda *args, **kwargs: shorter if kwargs.get("shorten_note")
                            else initial)

        def compile_pages(tex, output_dir, basename, engine=None):
            target = Path(output_dir) / f"{basename}.pdf"
            compiled.append(target)
            return write_pdf(target, latex.tex_to_text(tex),
                             pages=2 if len(compiled) == 1 else retry_pages)

        monkeypatch.setattr(compiler, "compile_tex", compile_pages)
        result = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                            quiet=True)
        expected = compiled[1] if retry_pages == 1 else compiled[0]

        assert compiled[0] != compiled[1]
        assert pdfmeta.page_count(str(compiled[0])) == 2
        assert Path(result.pdf_path) == expected
        assert Path(result.tex_path).parent == expected.parent
        assert Path(result.meta_path).parent == expected.parent
        assert Path(result.tex_path).read_text(encoding="utf-8") == result.tailored_tex

    def test_overflow_retry_checks_markup_before_compiling(
            self, profile, stub_llm, stub_compiler, monkeypatch, tmp_path):
        initial = stub_llm["state"]["tailored"]
        shorter = initial.replace(r"\end{document}", r"\input{extra}\end{document}")
        monkeypatch.setattr(config, "PAGE_OVERFLOW_RETRY", True)
        monkeypatch.setattr(tailor, "tailor_latex",
                            lambda *args, **kwargs: shorter if kwargs.get("shorten_note")
                            else initial)
        compiled = []

        def compile_overflow(tex, output_dir, basename, engine=None):
            target = Path(output_dir) / f"{basename}.pdf"
            compiled.append(target)
            return write_pdf(target, latex.tex_to_text(tex), pages=2)

        monkeypatch.setattr(compiler, "compile_tex", compile_overflow)
        result = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                            allow_new_claims=True, quiet=True)

        assert compiled == [Path(result.pdf_path)]
        assert result.page_count == 2
        assert r"\input{extra}" not in result.tailored_tex


# ── skip-compile path ────────────────────────────────────────────────────────
class TestSkipCompile:
    def test_writes_tex_and_metadata_only(self, profile, stub_llm, tmp_path):
        result = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                            skip_compile=True, quiet=True)
        assert Path(result.tex_path).exists()
        assert Path(result.meta_path).exists()
        assert result.pdf_path == ""
        assert result.coverage is None
        assert list(Path(tmp_path).glob("attempt-*/*.pdf")) == []

    def test_guards_still_run(self, profile, stub_llm, tmp_path):
        result = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                            skip_compile=True, quiet=True)
        assert [g.name for g in result.guard_results] == \
               ["structure", "fabrication", "length"]

    def test_needs_no_latex_engine(self, profile, stub_llm, monkeypatch,
                                   tmp_path):
        monkeypatch.setattr(compiler, "find_engine", lambda: None)
        result = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                            skip_compile=True, quiet=True)
        assert Path(result.tex_path).exists()


class TestNoEngineAvailable:
    def test_compile_path_fails_with_actionable_guidance(
            self, profile, stub_llm, monkeypatch, tmp_path):
        monkeypatch.setattr(compiler, "find_engine", lambda: None)
        with pytest.raises(compiler.CompileError) as excinfo:
            tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                       quiet=True)
        message = str(excinfo.value)
        assert "--install-engine" in message
        assert "--skip-compile" in message

    def test_tex_survives_a_missing_engine(self, profile, stub_llm,
                                           monkeypatch, tmp_path):
        monkeypatch.setattr(compiler, "find_engine", lambda: None)
        with pytest.raises(compiler.CompileError):
            tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                       quiet=True)
        assert list(Path(tmp_path).glob("attempt-*/*_Resume.tex"))


# ── Call 1 robustness ────────────────────────────────────────────────────────
class TestMetadataFallbacks:
    def test_empty_keyword_list_falls_back_to_the_jd(self, profile, stub_llm,
                                                     stub_compiler, tmp_path):
        """A PDF with an empty Keywords field defeats the whole exercise."""
        stub_llm["state"]["metadata"] = {"keywords": [], "subject": "",
                                         "changes_summary": ""}
        result = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                            quiet=True)
        assert result.keywords, "fallback produced no keywords"
        assert any("java" in k.lower() for k in result.keywords)

    def test_missing_subject_is_synthesised(self, profile, stub_llm,
                                           stub_compiler, tmp_path):
        stub_llm["state"]["metadata"] = {"keywords": ["Java", "AWS", "SQL"],
                                         "subject": ""}
        result = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                            quiet=True)
        assert result.subject == "SDE | Java | AWS | SQL"

    def test_fallback_source_is_recorded(self, profile, stub_llm,
                                         stub_compiler, tmp_path):
        stub_llm["state"]["metadata"] = {"keywords": []}
        result = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                            quiet=True)
        data = json.loads(Path(result.meta_path).read_text(encoding="utf-8"))
        assert "fallback" in data["keyword_source"]

    def test_fenced_json_response_is_handled(self, profile, monkeypatch,
                                             stub_compiler, tmp_path,
                                             master_tex):
        def fake_call(system_prompt, user_prompt, **kwargs):
            llm.last_usage = None
            if "ATS keyword extraction" in system_prompt:
                return ('```json\n{"keywords":["Java"],"subject":"a | b",'
                        '"changes_summary":"c"}\n```')
            return "```latex\n" + make_tailored(master_tex) + "\n```"

        monkeypatch.setattr(llm, "call_llm", fake_call)
        result = tailor.run(profile, JD, "Amazon", "SDE", output_dir=tmp_path,
                            quiet=True)
        assert result.keywords == ["Java"]
        assert Path(result.pdf_path).exists()


class TestTruncationRetry:
    """Providers sometimes truncate below the requested max_tokens. Observed
    live: ~3,300 input tokens, max_tokens=8192, response cut off mid-word after
    ~900. Without explicit handling that surfaces as ten cascading
    structure-guard failures with one root cause."""

    def truncate(self, tex: str) -> str:
        return (tex[: tex.index(r"\section*{Projects}")]
                + "collaborating cross-funct")

    def test_retries_and_succeeds(self, master_tex, monkeypatch):
        budgets, retries, user_prompts = [], [], []
        full = make_tailored(master_tex)

        def fake_call(system_prompt, user_prompt, max_tokens=4096, **kwargs):
            llm.last_usage = None
            budgets.append(max_tokens)
            user_prompts.append(user_prompt)
            return full if len(budgets) > 1 else self.truncate(full)

        monkeypatch.setattr(llm, "call_llm", fake_call)
        result = tailor.tailor_latex(master_tex, JD, "Amazon", "SDE",
                                     on_retry=lambda *a: retries.append(a))
        assert r"\end{document}" in result
        assert len(budgets) == 2, "should have retried exactly once"
        assert budgets[1] > budgets[0], "budget must grow on retry"
        assert retries, "on_retry callback should fire"
        assert user_prompts[0] == user_prompts[1]
        assert user_prompts[1].endswith(master_tex)

    def test_gives_up_with_a_clear_message(self, monkeypatch, master_tex):
        truncated = self.truncate(make_tailored(master_tex))
        monkeypatch.setattr(llm, "call_llm", lambda *a, **k: truncated)
        with pytest.raises(tailor.TailorAborted) as excinfo:
            tailor.tailor_latex(master_tex, JD, "Amazon", "SDE")
        message = str(excinfo.value)
        assert "truncated" in message
        assert "cross-funct" in message, "should show where it stopped"

    def test_budget_is_capped(self, monkeypatch, master_tex):
        budgets = []
        truncated = self.truncate(make_tailored(master_tex))

        def fake_call(system, user, max_tokens=4096, **kwargs):
            budgets.append(max_tokens)
            return truncated

        monkeypatch.setattr(llm, "call_llm", fake_call)
        with pytest.raises(tailor.TailorAborted):
            tailor.tailor_latex(master_tex, JD, "Amazon", "SDE")
        assert all(b <= config.TAILOR_MAX_TOKENS_CEILING for b in budgets)

    def test_non_latex_response_does_not_retry(self, monkeypatch, master_tex):
        """A refusal or prose reply will not improve with more tokens."""
        calls = []

        def fake_call(system, user, **kwargs):
            calls.append(1)
            return "I'm sorry, I can't help with that."

        monkeypatch.setattr(llm, "call_llm", fake_call)
        with pytest.raises(tailor.TailorAborted) as excinfo:
            tailor.tailor_latex(master_tex, JD, "Amazon", "SDE")
        assert len(calls) == 1, "must not burn retries on a refusal"
        assert "did not return a LaTeX document" in str(excinfo.value)


class TestPromptContract:
    """Guard the prompt text itself — these strings are load-bearing."""

    def test_metadata_system_forbids_prose(self):
        assert "ONLY this JSON" in prompts.METADATA_SYSTEM

    def test_tailoring_system_forbids_json_and_fences(self):
        system = prompts.TAILORING_SYSTEM
        assert "no markdown" in system.lower()
        assert "no json" in system.lower()

    def test_tailoring_system_forbids_fabrication_explicitly(self):
        assert "NEVER invent" in prompts.TAILORING_SYSTEM

    def test_tailoring_system_protects_the_preamble(self):
        assert "preamble" in prompts.TAILORING_SYSTEM.lower()

    def test_tailoring_system_forbids_inline_bold(self):
        """Bold mid-sentence glues keyword tokens in the extracted text
        ("viaLLM APIs"), which makes an ATS miss the keyword."""
        assert "textbf" in prompts.TAILORING_SYSTEM

    def test_budgets_are_passed_as_numbers(self, master_tex):
        user = prompts.tailoring_user(
            master_tex, JD, "Amazon", "SDE",
            budgets=latex.section_budgets(master_tex))
        assert "Technical Skills: 221" in user
        assert "header/summary: 176" in user
        assert "TOTAL across all sections: 1506" in user

    @pytest.mark.parametrize("shorten_note", ["", "compiled to 2 pages"])
    def test_full_latex_is_passed_verbatim(self, master_tex, shorten_note):
        source = "% Preserve  these spaces and blank lines.\n\n\n" + master_tex
        source = source.replace("  colorlinks=true,", "\tcolorlinks=true,")
        source += "% Keep the trailing comment.\n"
        user = prompts.tailoring_user(source, JD, "A", "B", shorten_note=shorten_note)

        marker = "Original LaTeX resume — return the full modified document:\n"
        assert user.partition(marker)[2] == source

    def test_shorten_note_is_surfaced_prominently(self, master_tex):
        user = prompts.tailoring_user(master_tex, JD, "A", "B",
                                      shorten_note="compiled to 2 pages")
        assert "IMPORTANT" in user
        assert "compiled to 2 pages" in user
