"""The tailoring pipeline: two API calls, five guards, one compile, two
metadata passes.

Order matters and is not arbitrary:

  Call 1 runs first so its keywords can steer Call 2 and be embedded in the PDF.
  The guards run before the compile, because a fabricated claim in a PDF that
  compiles cleanly is far worse than a PDF that never got built.
  Metadata is injected into the source before compiling so hyperref writes
  /Info and XMP consistently; pypdf then adds what hyperref cannot.
"""
from __future__ import annotations

import json
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import compiler, config, guards, hosted_files, llm, pdfmeta, prompts, report, scoring
from .profile import Profile


class TailorAborted(RuntimeError):
    """A blocking guard failed. The .tex is still on disk.

    Carries the guard results so a caller that cannot see stdout — the web UI —
    can still show *which* claims were flagged. "Blocked by fabrication" with no
    detail leaves the user nothing to act on.
    """

    def __init__(self, message: str, guard_results=(), tex_path: str = ""):
        super().__init__(message)
        self.guard_results = list(guard_results)
        self.tex_path = tex_path

    @property
    def guard_report(self) -> list[dict]:
        return _guard_report(self.guard_results)


def _guard_report(results) -> list[dict]:
    """Guard results as JSON for the store and the API.

    `name` is the identifier - stored, compared, asserted on - and `label` is the
    same thing for a person to read. Both travel together so no consumer has to
    own a second copy of the wording; `guards.IN_WORDS` is the one table.

    Rows written before `label` existed simply do not have it, so anything
    rendering a stored report must fall back to `name`.
    """
    return [{"name": r.name, "label": r.label, "passed": r.passed,
             "blocking": r.blocking, "problems": r.problems, "notes": r.notes}
            for r in results]


@dataclass
class TailorResult:
    company: str
    role: str
    keywords: list[str] = field(default_factory=list)
    subject: str = ""
    changes_summary: str = ""
    tailored_tex: str = ""
    tex_path: str = ""
    meta_path: str = ""
    pdf_path: str = ""
    coverage: float | None = None
    matched_keywords: list[str] = field(default_factory=list)
    missing_keywords: list[str] = field(default_factory=list)
    page_count: int | None = None
    guard_results: list[guards.GuardResult] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def guard_report(self) -> list[dict]:
        return _guard_report(self.guard_results)


# ── Call 1 ───────────────────────────────────────────────────────────────────
def _fallback_keywords(jd: str, limit: int = 20) -> list[str]:
    """If the model returns an unusable keyword list, mine the JD directly.

    Frequency of capitalised or acronym-shaped tokens. Crude, but better than
    shipping a PDF with an empty Keywords field.
    """
    import re
    from collections import Counter

    stop = guards.COMMON_WORDS
    counts: Counter[str] = Counter()
    for match in re.finditer(r"[A-Za-z][A-Za-z0-9+#./\-]{1,}", jd):
        token = match.group().strip("./-")
        if len(token) < 2 or token.lower() in stop:
            continue
        if token.isupper() or token[0].isupper() or re.search(r"[+#.]", token):
            counts[token] += 1
    return [token for token, _ in counts.most_common(limit)]


def extract_metadata(jd: str, company: str, role: str,
                     provider: str | None = None) -> dict:
    """Call 1 — small clean JSON, no LaTeX anywhere near it."""
    raw = llm.call_llm(
        prompts.METADATA_SYSTEM,
        prompts.metadata_user(jd, company, role),
        max_tokens=config.METADATA_MAX_TOKENS,
        provider=provider,
    )
    data = llm.extract_json(raw)

    keywords = [str(k).strip() for k in (data.get("keywords") or [])
                if str(k).strip()]
    if not keywords:
        keywords = _fallback_keywords(jd)
        data["keyword_source"] = "regex fallback (model returned none)"

    subject = str(data.get("subject") or "").strip()
    if not subject:
        subject = " | ".join([role] + keywords[:3])

    return {
        "keywords": keywords,
        "subject": subject,
        "changes_summary": str(data.get("changes_summary") or "").strip(),
        "keyword_source": data.get("keyword_source", "model"),
    }


# ── Call 2 ───────────────────────────────────────────────────────────────────
def tailor_latex(master_tex: str, jd: str, company: str, role: str,
                 keywords: list[str] | None = None,
                 provider: str | None = None,
                 on_retry=None,
                 shorten_note: str = "") -> str:
    """Call 2 — raw .tex out, never wrapped in JSON.

    Retries on a truncated response. Observed live: a request with ~3,300 input
    tokens and max_tokens=8192 came back cut off mid-word after ~900 tokens.
    Without this, that surfaces as ten cascading structure-guard failures
    ("missing \\end{document}", three sections removed, \\tabularx absent) which
    all have one cause and read like the model mangled the document.
    """
    user_prompt = prompts.tailoring_user(
        master_tex, jd, company, role,
        budgets=guards.latex.section_budgets(master_tex),
        keywords=keywords,
        shorten_note=shorten_note,
    )
    budget = config.TAILOR_MAX_TOKENS
    tailored = ""

    for attempt in range(config.TAILOR_ATTEMPTS):
        raw = llm.call_llm(prompts.TAILORING_SYSTEM, user_prompt,
                           max_tokens=budget, provider=provider)
        tailored = llm.strip_code_fences(raw)

        if r"\begin{document}" not in tailored:
            # Not a truncation — the model returned prose, a refusal, or the
            # wrong format entirely. Retrying with more tokens will not help.
            raise TailorAborted(
                "Call 2 did not return a LaTeX document. First 300 chars:\n"
                f"{tailored[:300]}"
            )

        if r"\end{document}" in tailored:
            break

        budget = min(budget * 2, config.TAILOR_MAX_TOKENS_CEILING)
        if on_retry:
            on_retry(attempt + 1, len(tailored), budget)
    else:
        raise TailorAborted(
            f"Call 2 was truncated on every one of {config.TAILOR_ATTEMPTS} "
            f"attempts — the response never reached \\end{{document}} "
            f"(last was {len(tailored)} chars, ending "
            f"{tailored[-60:].strip()!r}).\n"
            "The provider is cutting the response short. Try a shorter job "
            "description, or --provider anthropic."
        )

    # Restore the trusted editor directives before checking the preamble.
    tailored = guards.latex.restore_magic_comments(master_tex, tailored)
    return guards.latex.normalise_trailing_newline(tailored)


def _precompile_guards(profile: Profile, tex: str, result: TailorResult,
                       allow_new_claims: bool) -> list[guards.GuardResult]:
    master = profile.master_tex
    structure = guards.check_latex_structure(master, tex)
    fabrication = guards.check_fabrication(
        master, tex, company=result.company, role=result.role,
        allowlist=profile.keyword_allowlist, jd_keywords=result.keywords)
    if allow_new_claims:
        fabrication.blocking = False
    length = guards.check_length_budget(master, tex)
    return [structure, fabrication, length]


def _write_metadata_tex(tex: str, tex_path: Path, profile: Profile,
                        result: TailorResult) -> str:
    # Call 1 values and job labels are data. Remove control characters before
    # the metadata writer escapes the remaining TeX syntax.
    def clean(value: str) -> str:
        return re.sub(r"[\x00-\x1f\x7f]", " ", value)

    with_meta = pdfmeta.inject_hypersetup(
        tex,
        title=clean(pdfmeta.build_title(profile.author, result.company)),
        author=clean(profile.author),
        subject=clean(result.subject),
        keywords=[clean(keyword) for keyword in result.keywords],
    )
    tex_path.write_text(with_meta, encoding="utf-8")
    return with_meta


def _attempt_directory(output_root: Path) -> Path:
    return Path(tempfile.mkdtemp(prefix="attempt-", dir=output_root))


# ── Full pipeline ────────────────────────────────────────────────────────────
def _run(
    profile: Profile,
    jd: str,
    company: str,
    role: str,
    output_dir: str | Path | None = None,
    provider: str | None = None,
    skip_compile: bool = False,
    allow_new_claims: bool = False,
    install_engine: bool = False,
    quiet: bool = False,
    _artifact_sink=None,
) -> TailorResult:
    output_root = Path(output_dir or config.DEFAULT_OUTPUT)
    output_root.mkdir(parents=True, exist_ok=True)
    output_dir = _attempt_directory(output_root)

    provider_name, spec = llm.resolve_provider(provider)
    result = TailorResult(company=company, role=role,
                         provider=provider_name, model=spec["model"])
    name = pdfmeta.safe_filename(profile.author, company, role)
    base = f"{name}_Resume"
    meta_name = f"{name}_metadata.json"
    total = 3 if skip_compile else 5

    def say(index, message):
        if not quiet:
            report.step(index, total, message)

    master_tex = profile.master_tex

    # ── 1. metadata ──────────────────────────────────────────────────────────
    say(1, "Extracting ATS keywords and subject line...")
    meta = extract_metadata(jd, company, role, provider=provider_name)
    result.keywords = meta["keywords"]
    result.subject = meta["subject"]
    result.changes_summary = meta["changes_summary"]
    if llm.last_usage:
        result.input_tokens += llm.last_usage.input_tokens
        result.output_tokens += llm.last_usage.output_tokens
    if not quiet:
        report.ok(f"{len(result.keywords)} keywords ({meta['keyword_source']})")

    result.meta_path = str(output_dir / meta_name)
    meta_json = json.dumps(meta, indent=2)
    Path(result.meta_path).write_text(meta_json, encoding="utf-8")
    if _artifact_sink:
        _artifact_sink(result.meta_path)

    # ── 2. tailored LaTeX ────────────────────────────────────────────────────
    say(2, "Tailoring resume content...")

    def note_retry(attempt: int, got: int, budget: int) -> None:
        if not quiet:
            report.warn(f"response truncated at {got} chars on attempt "
                        f"{attempt}; retrying with max_tokens={budget}")

    tailored = tailor_latex(master_tex, jd, company, role,
                            keywords=result.keywords, provider=provider_name,
                            on_retry=note_retry)
    if llm.last_usage:
        result.input_tokens += llm.last_usage.input_tokens
        result.output_tokens += llm.last_usage.output_tokens
    if not quiet:
        report.ok(f"{len(tailored)} chars of LaTeX returned")

    # Write the tailoring immediately. It is the expensive artifact and must
    # survive every failure below it.
    result.tex_path = str(output_dir / f"{base}.tex")
    Path(result.tex_path).write_text(tailored, encoding="utf-8")
    if _artifact_sink:
        _artifact_sink(result.tex_path)

    # ── 3. guards ────────────────────────────────────────────────────────────
    say(3, "Verifying against the master resume...")
    result.guard_results = _precompile_guards(profile, tailored, result,
                                              allow_new_claims)
    fabrication = result.guard_results[1]

    blocking = [g for g in result.guard_results if g.blocked]
    if not quiet:
        for guard in result.guard_results:
            if guard.passed:
                report.ok(f"{guard.name} ok")
            elif guard.blocked:
                report.fail(f"{guard.name}: {len(guard.problems)} problem(s)")
                for problem in guard.problems:
                    report.fail(f"  {problem}")
            else:
                report.warn(f"{guard.name}: {'; '.join(guard.problems)}")

    if blocking:
        detail = "\n".join(f"  {g.name}: {problem}"
                           for g in blocking for problem in g.problems)
        raise TailorAborted(
            f"Blocked by {', '.join(g.name for g in blocking)}.\n{detail}\n"
            f"The tailored source is at {result.tex_path}.\n"
            + ("Re-run with --allow-new-claims only if you can defend every "
               "flagged claim in an interview." if fabrication.blocked else ""),
            guard_results=result.guard_results,
            tex_path=result.tex_path,
        )

    result.tailored_tex = tailored

    if skip_compile:
        if not quiet:
            report.warn("compile skipped — paste the .tex into Overleaf: "
                        f"{config.OVERLEAF_URL}")
        return result

    # ── 4. inject metadata, then compile ─────────────────────────────────────
    say(4, "Injecting ATS metadata and compiling...")
    with_meta = _write_metadata_tex(tailored, Path(result.tex_path), profile,
                                    result)
    if _artifact_sink:
        _artifact_sink(result.tex_path)
    result.tailored_tex = with_meta

    engine = compiler.find_engine()
    if engine is None and install_engine:
        engine = compiler.provision_tectonic(consent=True, verbose=not quiet)
    if engine is None:
        compiler.provision_tectonic(consent=False)  # raises with instructions

    result.pdf_path = compiler.compile_tex(with_meta, output_dir, base,
                                          engine=engine)
    if not quiet:
        report.ok(f"compiled with {engine.kind}")

    pdfmeta.write_info(result.pdf_path, profile.author, company,
                       result.subject, result.keywords)
    if _artifact_sink:
        _artifact_sink(result.pdf_path)
    if not quiet:
        report.ok("/Info dictionary written")

    # ── 5. score the artifact that will actually be submitted ────────────────
    say(5, "Scoring keyword coverage...")
    try:
        expected = compiler.master_page_count(master_tex, engine=engine)
    except compiler.CompileError:
        expected = pdfmeta.page_count(result.pdf_path)

    # If the tailoring overflowed onto a second page, re-tailor once with an
    # explicit instruction to cut. A one-page resume that becomes two is a
    # failed submission, and warning about it after the fact leaves the user to
    # fix it by hand — which is the manual work this tool exists to remove.
    if (pdfmeta.page_count(result.pdf_path) > expected
            and config.PAGE_OVERFLOW_RETRY):
        overflow = pdfmeta.page_count(result.pdf_path)
        if not quiet:
            report.warn(f"{overflow} pages (master has {expected}) — "
                        f"re-tailoring shorter")
        from pypdf.errors import PdfReadError

        try:
            shorter = tailor_latex(
                master_tex, jd, company, role, keywords=result.keywords,
                provider=provider_name,
                shorten_note=(
                    f"Your previous attempt compiled to {overflow} pages. This "
                    f"resume must be exactly {expected} page(s). Cut roughly "
                    f"{max(8, (overflow - expected) * 18)}% of the body text: "
                    f"shorten the longest bullets, drop the least relevant "
                    f"clause in each, and do not add any new phrases."),
            )
            retry_dir = _attempt_directory(output_root)
            retry_tex_path = retry_dir / f"{base}.tex"
            retry_tex_path.write_text(shorter, encoding="utf-8")
            if _artifact_sink:
                _artifact_sink(str(retry_tex_path))
            retry_meta_path = retry_dir / meta_name
            retry_meta_path.write_text(meta_json, encoding="utf-8")
            if _artifact_sink:
                _artifact_sink(str(retry_meta_path))
            checks = _precompile_guards(profile, shorter, result, allow_new_claims)
            if not any(check.blocked for check in checks):
                retry_tex = _write_metadata_tex(shorter, retry_tex_path, profile,
                                                result)
                if _artifact_sink:
                    _artifact_sink(str(retry_tex_path))
                retry_pdf = compiler.compile_tex(retry_tex, retry_dir, base,
                                                 engine=engine)
                if pdfmeta.page_count(retry_pdf) <= expected:
                    pdfmeta.write_info(retry_pdf, profile.author, company,
                                       result.subject, result.keywords)
                    if _artifact_sink:
                        _artifact_sink(retry_pdf)
                    result.tex_path = str(retry_tex_path)
                    result.meta_path = str(retry_meta_path)
                    result.tailored_tex = retry_tex
                    result.pdf_path = retry_pdf
                    result.guard_results = checks
                    if not quiet:
                        report.ok("shorter version fits")
                elif not quiet:
                    report.warn("the shorter version still overflowed; "
                                "keeping the first")
            elif not quiet:
                report.warn("the shorter version failed a guard; "
                            "keeping the first")
        except (TailorAborted, compiler.CompileError, llm.LLMError,
                OSError, PdfReadError) as exc:
            if isinstance(exc, hosted_files.ArtifactError):
                raise
            if not quiet:
                report.warn(f"could not shorten ({type(exc).__name__}); "
                            f"keeping the first")

    result.page_count = pdfmeta.page_count(result.pdf_path)
    text = pdfmeta.pdf_text(result.pdf_path)
    result.coverage, result.matched_keywords, result.missing_keywords = (
        scoring.ats_coverage(text, result.keywords))

    pages = guards.check_page_count(result.pdf_path, expected)
    fidelity = guards.check_ats_text_fidelity(result.pdf_path)
    # Check that text expected from the final LaTeX survives PDF extraction.
    parse = guards.check_ats_parse(result.pdf_path, guards.ats_literals(result.tailored_tex))
    result.guard_results += [pages, fidelity, parse]
    if not quiet:
        (report.ok if pages.passed else report.warn)(
            f"{result.page_count} page(s), {result.coverage}% keyword coverage")
        if not fidelity.passed:
            report.warn(fidelity.problems[0])
        for problem in parse.problems:
            report.warn(problem)
        for note in parse.notes:
            report.warn(note)

    return result


def run(
    profile: Profile,
    jd: str,
    company: str,
    role: str,
    output_dir: str | Path | None = None,
    provider: str | None = None,
    skip_compile: bool = False,
    allow_new_claims: bool = False,
    install_engine: bool = False,
    quiet: bool = False,
) -> TailorResult:
    """Run locally as before, or publish hosted artifacts before reporting success.

    Hosted workers compile in an isolated temporary directory. Every expensive
    source and final PDF is checkpointed to immutable private storage while the
    pipeline still uses local paths for the six checks. Only durable references
    leave this wrapper, including a rejected draft's source reference.
    """
    options = dict(provider=provider, skip_compile=skip_compile,
                   allow_new_claims=allow_new_claims, install_engine=install_engine, quiet=quiet)
    if not hosted_files.hosted():
        return _run(profile, jd, company, role, output_dir=output_dir, **options)

    saved: dict[str, str] = {}

    def checkpoint(path):
        saved[str(path)] = hosted_files.save_artifact(path)

    with tempfile.TemporaryDirectory(prefix="roletrail-tailor-") as cache:
        try:
            result = _run(profile, jd, company, role, output_dir=cache,
                          _artifact_sink=checkpoint, **options)
        except (TailorAborted, compiler.CompileError) as exc:
            if exc.tex_path:
                old = exc.tex_path
                if old not in saved:
                    checkpoint(old)
                exc.tex_path = saved[old]
                exc.args = (str(exc).replace(old, exc.tex_path),)
            raise
        for field_name in ("tex_path", "meta_path", "pdf_path"):
            path = getattr(result, field_name)
            if path:
                if path not in saved:
                    checkpoint(path)
                setattr(result, field_name, saved[path])
        return result
