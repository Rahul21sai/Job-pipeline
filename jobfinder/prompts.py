"""Prompt construction for the two calls.

The split is the whole design: LaTeX contains { } \\ $ , which break JSON string
encoding, so tailored source is never asked for inside JSON.

  Call 1  JD only  -> small clean JSON (keywords, subject, changes_summary)
  Call 2  JD + tex -> raw .tex, no JSON wrapper at all
"""
from __future__ import annotations

from . import llm

# ── Call 1: metadata ─────────────────────────────────────────────────────────
METADATA_SYSTEM = """You are an ATS keyword extraction specialist.

Output ONLY this JSON object. No markdown, no backticks, no commentary:
{"keywords":["kw1","kw2"],"subject":"Role | Skill1 | Skill2 | Skill3","changes_summary":"two sentences on what will be tailored"}

Rules for "keywords":
- 15 to 25 entries, ordered most to least important to this job
- Take them from the job description's own vocabulary, exactly as written
- Prefer concrete skills, technologies, methods and domain terms
- Exclude company names, benefits, locations and legal boilerplate
- No duplicates, no near-duplicates, no generic filler like "team player"

Rules for "subject": the target role, then the three most important skills,
separated by " | ".
"""


def metadata_user(jd: str, company: str, role: str) -> str:
    return (
        f"Company: {company}\n"
        f"Role: {role}\n\n"
        f"Job description:\n{llm.trim_text(jd)}"
    )


# ── Call 2: tailored LaTeX ───────────────────────────────────────────────────
TAILORING_SYSTEM = r"""You are a resume editor working directly in LaTeX source.

Return ONLY the complete modified LaTeX document. No explanation, no markdown
fences, no JSON. Start with the exact original preamble, including any leading
comments. End with \end{document}.

What to change:
- Rewrite bullet text to mirror the job description's language and priorities
- Reorder the skills rows so the most JD-relevant items come first within each row
- Rewrite the summary line under the header to match this role and company
- Reorder bullets within a role or project so the most relevant appears first

Hard constraints:
- NEVER invent experience, technologies, employers, metrics, dates or numbers.
  Every fact in your output must already be present in the input resume. If the
  job wants a skill the candidate does not have, leave it out. Output that adds
  an unearned claim is worse than output that matches the job poorly, because
  the candidate has to defend it in an interview.
- Reframe and re-emphasise only. You may change wording, order and emphasis.
- Keep the preamble byte-identical: same packages, macros, colours, geometry,
  spacing. Change nothing above \begin{document}.
- Keep every \section, every environment, and every custom macro
  (\role, \proj, \sep) exactly as they appear. Same count, same nesting.
- Keep all LaTeX escaping intact: \&, \_, \#, \%, $\times$.
- Preserve every \href URL unchanged.
- Do NOT add \textbf inside bullet prose. Bold mid-sentence glues the words
  together in the PDF's extractable text ("viaLLM APIs"), which makes an ATS
  matching on exact tokens miss the keyword entirely.
- Respect the per-section character budgets given below. This resume is one
  page by design and must stay one page.
"""


def tailoring_user(
    tex: str,
    jd: str,
    company: str,
    role: str,
    budgets: dict[str, int] | None = None,
    keywords: list[str] | None = None,
    shorten_note: str = "",
) -> str:
    parts = [f"Company: {company}", f"Role: {role}", ""]

    if shorten_note:
        parts += [f"IMPORTANT — {shorten_note}", ""]

    if keywords:
        parts += [
            "Priority keywords extracted from this job description — work in "
            "the ones the resume can already support honestly:",
            ", ".join(keywords),
            "",
        ]

    if budgets:
        total = sum(budgets.values())
        parts.append("Per-section rendered character budgets. These are hard "
                     "ceilings, not targets — this resume is one page by design "
                     "and a second page is a failed submission:")
        for name, budget in budgets.items():
            label = "header/summary" if name == "_header" else name
            parts.append(f"  {label}: {budget}")
        parts.append(f"  TOTAL across all sections: {total}")
        parts.append("Reordering and rewording are free. Adding words is not — "
                     "if you add a phrase, cut one of similar length.")
        parts.append("")

    parts += [
        "Job description:",
        llm.trim_text(jd),
        "",
        "Original LaTeX resume — return the full modified document:",
        llm.trim_text(tex),
    ]
    return "\n".join(parts)
