"""Private, deterministic practice based only on a recorded job and its submitted PDF."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from html import escape
import io
from pathlib import Path
import re

from pypdf import PdfReader

from . import tracker, workspace_ui

_UI = Path(__file__).with_name("ui")
_STYLE = (_UI / "interview.css").read_text(encoding="utf-8")
_SCRIPT = (_UI / "interview.js").read_text(encoding="utf-8")


@dataclass(frozen=True)
class Source:
    posting: str
    pdf: bytes | None


def read_source(conn, record):
    """Copy a bounded snapshot under the connection. Parse the PDF after closing it."""
    row = conn.execute("""
        SELECT s.description, f.content
        FROM applications a
        LEFT JOIN tracker_role_snapshots s ON s.app=a.id
        LEFT JOIN tracker_files f ON f.sha=? AND length(f.content) <= ?
        WHERE a.id=?
    """, (record["resume_sha256"], tracker.MAX_PDF, record["id"])).fetchone()
    data = bytes(row["content"]) if row["content"] else None
    if data and hashlib.sha256(data).hexdigest() != record["resume_sha256"]:
        data = None
    return Source(row["description"] or "", data)


def _extract(pdf):
    if not pdf or not pdf.startswith(b"%PDF-"):
        return ""
    try:
        reader = PdfReader(io.BytesIO(pdf), strict=True)
        if reader.is_encrypted:
            return ""
        return "\n".join((page.extract_text() or "")[:30_000]
                         for page in reader.pages[:3]).strip()
    except Exception:
        # Arbitrary uploaded PDFs can be damaged or unsupported. Do not guess the
        # contents from a newer draft or include PDF parser details in the page.
        return ""


@dataclass(frozen=True)
class Prompt:
    kind: str
    topic: str
    question: str
    guide: str
    posting: str = ""
    evidence: str = ""


# A prompt is a hypothetical exercise, never an assertion of experience.
_TOPICS = (
    (r"agentic|agents?|tool calling|function calling|langgraph", "Tool failures",
     "An agent loses the response to a tool call. How would you decide whether it is safe to retry?",
     "Separate read and write actions. Explain how you would reconcile an uncertain result."),
    (r"llms?|evals?|evaluation|generative ai|agentic|machine learning|ai", "Evaluation",
     "How would you detect a regression in model quality before rolling out a change?",
     "Choose a representative test set, a baseline, failure slices and one release threshold."),
    (r"rag|retrieval|embeddings?|vector databases?", "Retrieval",
     "How would you distinguish a retrieval failure from an incorrect generated answer?",
     "Use a known query and inspect the retrieved evidence before evaluating the response."),
    (r"kafka|streaming|event.driven|message queues?", "Event delivery",
     "A consumer crashes after writing a record but before acknowledging it. How would you handle replay?",
     "Walk through the write and acknowledgement boundary, duplicate detection and recovery."),
    (r"apis?|restful|grpc|backend|back.end|microservices?", "Service reliability",
     "How would you keep a slow dependency from bringing down an API?",
     "Explain timeout budgets, fallback behavior and how you would test recovery."),
    (r"sql|postgres(?:ql)?|mysql|databases?|redis|storage", "Data integrity",
     "How would you protect against two users updating the same record at once?",
     "Explain the consistency rule, the write strategy and how conflicts reach the user."),
    (r"java|kotlin|python|golang|c\+\+|rust|concurrency|distributed systems?", "Concurrency",
     "A worker pool falls behind during a traffic spike. How would you bound resource use?",
     "Discuss backpressure, work limits and the metric that would tell you recovery is complete."),
    (r"react|frontend|javascript|typescript|web ui", "Interface state",
     "How would you keep a slow, stale response from replacing a newer search result?",
     "Describe request identity, cancellation, empty states and a repeatable test."),
    (r"kubernetes|devops|cloud|platform|aws|infrastructure", "Deployment",
     "How would you roll out a risky service change and know when to reverse it?",
     "Describe a small test group, health signals, a rollback trigger and data compatibility."),
    (r"ai|llms?|agentic", "Model boundaries",
     "Which decisions would you keep deterministic in an AI workflow, and why?",
     "Pick a consequential action and explain what gets validated before it can run."),
)
_GENERAL = (
    ("Design choices", "How would you turn an ambiguous request in this role into a testable design?",
     "Clarify the goal, constraints and acceptance criteria before comparing two approaches."),
    ("Failure recovery", "If a critical step failed halfway through, how would you recover safely?",
     "Name the last trustworthy state, how you would detect the issue and the recovery check."),
    ("Validation", "How would you measure whether your solution improved the user experience?",
     "Give a baseline, one outcome measure and a way to detect unintended consequences."),
)
_PRIVATE = re.compile(r"@|https?://|www\.|(?:\d[ ()+.-]*){9}|\b(?:phone|email|address)\b", re.I)
_PROJECT = re.compile(
    r"\b(?:built|developed|implemented|designed|launched|shipped|delivered|reduced|improved|"
    r"created|optimized|deployed|led|operated|migrated|maintained|automated|integrated)\b", re.I)


def _lines(text):
    return [line for raw in text.splitlines()
            if 5 <= len(line := raw.strip()) <= 300 and not _PRIVATE.search(line)]


def questions(role, posting, resume):
    """Keep literal evidence separate from generic rehearsal guidance."""
    job = _lines(re.sub(r"(?<=[.!?])\s+", "\n", posting))
    lines = _lines(resume)
    projects = [line for line in lines if _PROJECT.search(line)]
    technical = []
    for pattern, topic, question, guide in _TOPICS:
        match = re.compile(r"(?<!\w)(?:" + pattern + r")(?!\w)", re.I).search
        requirement = next((line for line in job if match(line)), "")
        if requirement or match(role):
            evidence = next((line for line in projects + lines if match(line)), "")
            technical.append(Prompt("Technical", topic, question, guide, requirement, evidence))
    for topic, question, guide in _GENERAL:
        if len(technical) >= 3:
            break
        technical.append(Prompt("Technical", topic, question, guide))

    # Use distinct lines where possible. An unrelated project is a discussion
    # starter only, never presented as evidence that a requirement is met.
    examples = list(dict.fromkeys(
        [prompt.evidence for prompt in technical if prompt.evidence in projects] + projects
    ))
    followups = []
    for i, (topic, question, guide) in enumerate((
        ("Ownership", "Choose a relevant project. What did you personally own and why?",
         "Separate your contribution from the team’s work. Explain one decision you made."),
        ("Impact", "Which project outcome could you defend if the interviewer challenged it?",
         "Describe what changed and how you checked it. State any limits on the evidence."),
    )):
        line = examples[i % len(examples)] if examples else ""
        match = next((p.posting for p in technical if line and p.evidence == line), "")
        followups.append(Prompt("Project", topic, question, guide, match, line))

    gap = next((p for p in technical if p.posting and not p.evidence), None)
    if gap and resume:
        revise = Prompt("Review", "Evidence gap",
                        "How would you discuss this part of the posting without overstating your experience?",
                        "No matching line surfaced. Check the original PDF, describe adjacent experience and name one thing to learn.",
                        gap.posting)
    else:
        revise = Prompt("Review", "One thing to revise",
                        "Which part of this role would you find hardest to explain in a follow-up?",
                        "Identify one uncertainty and a small exercise you can finish before the interview.",
                        next((p.posting for p in technical if p.posting), ""),
                        examples[0] if examples else "")
    return technical[:3] + followups + [revise]


def _card(i, prompt):
    p = prompt
    quotes = ""
    for title, value in (("Saved posting", p.posting), ("Submitted résumé", p.evidence)):
        if value:
            quotes += f"<div><dt>{title}</dt><dd>{escape(value)}</dd></div>"
    return f'''<article data-step="{i}" aria-labelledby="prompt-{i}">
      <span class="type">{p.kind} · {i + 1:02} / 06</span>
      <h2 id="prompt-{i}" tabindex="-1">{escape(p.question)}</h2>
      {f"<dl>{quotes}</dl>" if quotes else '<p class="muted">General exercise for this role</p>'}
      <details><summary>What to cover</summary><p>{escape(p.guide)}</p></details>
      <label>Practice notes
        <textarea autocomplete="off" rows="4" spellcheck="false" placeholder="Outline your answer here…"></textarea>
      </label>
    </article>'''


def render(record, source):
    app = record["id"]
    resume = _extract(source.pdf)
    prompts = questions(record["role"], source.posting, resume)
    if resume:
        attribution = (f'<a href="/api/tracker/{app}/resume">Submitted PDF</a> '
                       f'<code>{escape(record["resume_sha256"][:12])}</code>')
    else:
        attribution = "No readable submitted PDF. Keep the exact version handy as you practise."
    topic_list = "".join(
        f'<button type="button" data-jump="{i}"><span>{i + 1:02}</span>{p.topic}</button>'
        for i, p in enumerate(prompts))
    cards = "".join(_card(i, p) for i, p in enumerate(prompts))
    return f'''<!doctype html><html lang="en"><head>{workspace_ui.THEME_HEAD}
      <meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
      <title>Interview practice · RoleTrail</title>
      <style>{workspace_ui.STYLE}{_STYLE}</style></head><body>
      {workspace_ui.navigation("tracker")}
      <main class="practice">
        <a class="back" href="/tracker?id={app}">← Application details</a>
        <header><h1>Interview practice</h1>
          <p>{escape(record["role"])} · {escape(record["company"])}</p>
          <div class="muted">{"Saved posting" if source.posting else "Saved role title"} · {attribution}</div>
        </header>
        <div class="session">
          <aside hidden>
            <div class="row"><strong>Session</strong><output aria-live="polite">0 of 6 practised</output></div>
            <progress aria-label="Questions practised" value="0" max="6"></progress>
            <div class="topics">{topic_list}</div>
          </aside>
          <section>
            {cards}
            <div class="finished" hidden>
              <h2 tabindex="-1">All six questions practised</h2>
              <p>Revisit any question to review your notes before leaving this page.</p>
              <a href="/tracker?id={app}">Return to application</a>
            </div>
            <div class="controls row" hidden>
              <button type="button" data-prev>Previous</button>
              <button type="button" data-next>Practised · Next →</button>
            </div>
            <p class="muted">Notes and progress stay on this page only. Refreshing clears them.</p>
          </section>
        </div>
      </main><script>{_SCRIPT}</script></body></html>'''
