"""ATS metadata, injected in two places for two different reasons.

The master prompt only did the post-hoc pypdf pass. That is not enough here.
The master .tex already hardcodes pdftitle and pdfauthor inside \\hypersetup,
and hyperref writes both the /Info dictionary and (depending on the build) an
XMP packet. pypdf's add_metadata rewrites /Info only, so a post-hoc-only
approach can leave /Info saying "Amazon" while XMP still carries the generic
title, and some parsers read XMP.

So:
  inject_hypersetup()  before compiling — hyperref emits consistent /Info + XMP
  write_info()         after compiling  — adds Creator/Producer/ModDate, which
                                          hyperref does not control

/Keywords is intersected with the body text rather than written as given.
----------------------------------------------------------------------------
PDF metadata keywords are inert for ATS parsing. Apache Tika's PDFParser routes
DocInfo/XMP into a `Metadata` map and body text into the `ContentHandler` —
structurally disjoint channels that never mix. Verified empirically: sentinel
strings written to /Keywords are present in the file bytes and absent from both
pypdf and poppler extraction. Rezi, a vendor who would profit from it working,
says the same in plain words.

So a /Keywords term that appears nowhere in the body buys nothing, and it reads
as gaming to a recruiter looking at the ATS parsed-text pane. Measured on the
live artifact: a sample PDF carried 44 keywords
of which 10 appear nowhere in the visible text — "Software Development
Engineer", "SDE", "OOP", "Distributed Systems", "Microservices", "MCP" and four
Amazon Leadership Principles.

The field is intersected rather than dropped so that what remains stays true.
/Title, /Author, /Creator and /Producer are kept deliberately: /Title is what a
PDF viewer shows in its tab, and overwriting /Creator and /Producer removes the
pdfTeX fingerprint. Neither reason depends on the ATS myth.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime

from .latex import DOCUMENT_TOKEN, _match_group, latex_escape, tex_to_text

# Windows-reserved characters plus the punctuation that shows up in real
# company names: "J.P. Morgan Chase & Co."
_FILENAME_BAD = re.compile(r'[<>:"/\\|?*&,\.\']+')
_FILENAME_WS = re.compile(r"[\s_]+")


def safe_filename(*parts: str) -> str:
    """Build a filesystem-safe basename from name / company / role fragments."""
    cleaned: list[str] = []
    for part in parts:
        if not part:
            continue
        text = _FILENAME_BAD.sub(" ", part)
        text = text.replace("-", " ")
        text = _FILENAME_WS.sub("_", text.strip())
        text = re.sub(r"_+", "_", text).strip("_")
        if text:
            cleaned.append(text)
    name = "_".join(cleaned)
    # Windows also rejects trailing dots/spaces and a few device names.
    name = name.rstrip(". ")
    if name.split("_")[0].upper() in {
        "CON", "PRN", "AUX", "NUL", "COM1", "COM2", "LPT1", "LPT2",
    }:
        name = "file_" + name
    return name or "resume"


def build_title(author: str, company: str = "") -> str:
    return f"{author} - Resume ({company})" if company else f"{author} - Resume"


# ── Keyword honesty ──────────────────────────────────────────────────────────
def _fold(text: str) -> str:
    """NFKC + casefold + collapsed whitespace, so a multi-word keyword still
    matches a body that wrapped it across a line."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).casefold()


def body_keywords(keywords: list[str], body_text: str) -> list[str]:
    """The keywords that actually appear in the body text, in the given order.

    Pure, so the rule is testable without a compile. Duplicates collapse, since
    a repeated /Keywords entry is noise either way.
    """
    haystack = _fold(body_text)
    kept: list[str] = []
    seen: set[str] = set()
    for keyword in keywords:
        term = (keyword or "").strip()
        folded = _fold(term)
        if not folded or folded in seen:
            continue
        if folded in haystack:
            kept.append(term)
            seen.add(folded)
    return kept


# ── Pre-compile: rewrite the \hypersetup block ───────────────────────────────
_PDF_KEYS = ("pdftitle", "pdfauthor", "pdfsubject", "pdfkeywords", "pdfcreator",
             "pdfproducer")


def _find_hypersetup(tex: str) -> tuple[int, int]:
    """Span of a preamble hypersetup call, or the position to insert one."""
    for token in DOCUMENT_TOKEN.finditer(tex):
        if token.group() == r"\begin{document}":
            return token.start(), token.start()
        if token.group() != r"\hypersetup":
            continue
        arg = token.end()
        while arg < len(tex) and tex[arg] in " \t\n":
            arg += 1
        end = _match_group(tex, arg)
        if end >= 0:
            return token.start(), end
    return len(tex), len(tex)


def _split_top_level(body: str) -> list[str]:
    """Split a hypersetup body on commas that are not inside braces."""
    out, depth, current = [], 0, []
    i, n = 0, len(body)
    while i < n:
        ch = body[i]
        if ch == "\\" and i + 1 < n:
            current.append(body[i : i + 2])
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(current))
            current = []
        else:
            current.append(ch)
        i += 1
    if current:
        out.append("".join(current))
    return out


def inject_hypersetup(
    tex: str,
    title: str,
    author: str,
    subject: str,
    keywords: list[str],
    *,
    body_text: str | None = None,
) -> str:
    """Replace the pdf* entries in \\hypersetup, preserving every other option.

    Idempotent: applying twice gives the same result as applying once. It stays
    idempotent under the keyword intersection because only the preamble is
    rewritten, so the body the keywords are checked against never changes.

    `keywords` is intersected with the document body — see the module docstring.
    `body_text` overrides where that body comes from; by default it is rendered
    from `tex` itself, which is the document about to be compiled. When nothing
    survives the intersection the field is omitted rather than written empty.
    """
    body = tex_to_text(tex) if body_text is None else body_text
    kept_keywords = body_keywords(keywords, body)

    fields = {
        "pdftitle": title,
        "pdfauthor": author,
        "pdfsubject": subject,
        "pdfkeywords": ", ".join(kept_keywords),
        "pdfcreator": author,
        "pdfproducer": author,
    }
    new_entries = [f"  {key}={{{latex_escape(value)}}}"
                   for key, value in fields.items() if value]

    start, end = _find_hypersetup(tex)
    if start == end:
        # Add the new block in the preamble after the hyperref package.
        block = "\\hypersetup{\n" + ",\n".join(new_entries) + ",\n}\n\n"
        return tex[:start] + block + tex[start:] if start < len(tex) else tex + "\n" + block

    body = tex[tex.find("{", start) + 1 : end - 1]
    kept = [
        entry for entry in _split_top_level(body)
        if entry.strip()
        and not any(re.match(rf"\s*{key}\s*=", entry) for key in _PDF_KEYS)
    ]
    entries = [entry.strip() for entry in kept] + [e.strip() for e in new_entries]
    rebuilt = "\\hypersetup{\n" + ",\n".join(f"  {e}" for e in entries) + ",\n}"
    return tex[:start] + rebuilt + tex[end:]


# ── Post-compile: the /Info dictionary ───────────────────────────────────────
def write_info(
    pdf_path: str,
    author: str,
    company: str,
    subject: str,
    keywords: list[str],
    title: str | None = None,
) -> str:
    """Add the fields hyperref does not control. Rewrites the file in place.

    /Keywords is intersected with the text extracted from this very PDF, which
    is the authoritative body: it is what an ATS will actually read. Anything
    that does not survive extraction is dropped, and if nothing survives the
    field is removed entirely rather than written empty — including any stuffed
    value hyperref already wrote at compile time.

    /Title, /Author, /Creator and /Producer are kept on purpose; see the module
    docstring for why those four do not depend on the ATS myth.
    """
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(pdf_path)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)

    # The extracted text, not the source we hope compiled. An extraction failure
    # keeps nothing: the terms are inert either way, so the safe default is to
    # write no claim we cannot verify.
    try:
        body = "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception:  # noqa: BLE001
        body = ""
    kept_keywords = body_keywords(keywords, body)

    existing = reader.metadata or {}
    merged = {key: value for key, value in existing.items()
              if isinstance(key, str) and key.startswith("/")}
    merged.pop("/Keywords", None)
    merged.update({
        "/Title": title or build_title(author, company),
        "/Author": author,
        "/Subject": subject,
        "/Creator": author,
        "/Producer": author,
        "/ModDate": datetime.now().strftime("D:%Y%m%d%H%M%S"),
    })
    if kept_keywords:
        merged["/Keywords"] = ", ".join(kept_keywords)
    writer.add_metadata(merged)

    with open(pdf_path, "wb") as handle:
        writer.write(handle)
    return pdf_path


def read_info(pdf_path: str) -> dict[str, str]:
    from pypdf import PdfReader

    meta = PdfReader(pdf_path).metadata or {}
    return {str(k): str(v) for k, v in meta.items()}


def pdf_text(pdf_path: str) -> str:
    """Extracted text, used to score keyword coverage on the real artifact
    rather than on the source we hope compiled."""
    from pypdf import PdfReader

    return "\n".join((page.extract_text() or "")
                     for page in PdfReader(pdf_path).pages)


def page_count(pdf_path: str) -> int:
    from pypdf import PdfReader

    return len(PdfReader(pdf_path).pages)
