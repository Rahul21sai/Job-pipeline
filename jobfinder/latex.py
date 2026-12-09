"""LaTeX primitives shared by the guards, the ATS scorer and metadata injection.

The important one is tex_to_text(): the guards compare *claims*, not markup, so
every check first needs the human-readable content with formatting stripped.
Doing this badly produces false positives on things like \\vspace{-2pt} being
read as the number -2.
"""
from __future__ import annotations

import re

# ── Escaping ─────────────────────────────────────────────────────────────────
_ESCAPE_MAP = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}
_ESCAPE_RE = re.compile("[" + re.escape("".join(_ESCAPE_MAP)) + "]")


def latex_escape(text: str) -> str:
    """Make arbitrary text safe inside a LaTeX argument.

    JD-derived keywords routinely contain C++, Node.js, CI/CD and R&D. Dropping
    those into \\hypersetup{pdfkeywords={...}} unescaped fails the compile.

    Single pass, because sequential str.replace re-escapes its own output: the
    braces emitted by \\textbackslash{} would be caught by the brace rule.
    """
    return _ESCAPE_RE.sub(lambda m: _ESCAPE_MAP[m.group()], text)


# ── Comment stripping ────────────────────────────────────────────────────────
def strip_comments(tex: str) -> str:
    """Drop LaTeX comments, leaving escaped \\% alone."""
    lines = []
    for line in tex.split("\n"):
        out, i, n = [], 0, len(line)
        while i < n:
            ch = line[i]
            if ch == "\\" and i + 1 < n:
                out.append(line[i : i + 2])
                i += 2
                continue
            if ch == "%":
                break
            out.append(ch)
            i += 1
        lines.append("".join(out))
    return "\n".join(lines)


# ── Argument-aware parsing ───────────────────────────────────────────────────
def _match_group(s: str, start: int, open_ch: str = "{", close_ch: str = "}") -> int:
    """Index just past the group starting at s[start]. -1 if not a group."""
    if start >= len(s) or s[start] != open_ch:
        return -1
    depth, i, n = 0, start, len(s)
    while i < n:
        ch = s[i]
        if ch == "\\":
            i += 2
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return -1


def _skip_args(s: str, i: int, limit: int | None = None) -> tuple[list[str], int]:
    """Collect consecutive {..} / [..] arg groups from position i."""
    args: list[str] = []
    n = len(s)
    while i < n:
        if limit is not None and len(args) >= limit:
            break
        j = i
        while j < n and s[j] in " \t\n":
            j += 1
        if j < n and s[j] == "{":
            end = _match_group(s, j)
            if end == -1:
                break
            args.append(s[j + 1 : end - 1])
            i = end
        elif j < n and s[j] == "[":
            end = _match_group(s, j, "[", "]")
            if end == -1:
                break
            i = end  # optional args are formatting; discard
        else:
            break
    return args, i


# Commands whose arguments are pure layout — remove command and args entirely.
DROP_WITH_ARGS = {
    "vspace", "hspace", "vskip", "hskip", "setlist", "titlespacing",
    "titleformat", "definecolor", "hypersetup", "usepackage", "documentclass",
    "newcommand", "renewcommand", "pagestyle", "geometry", "setlength",
    "addtolength", "rule", "colorbox", "phantom", "label", "input", "include",
}

# Commands with no arguments — remove the token, keep surrounding text.
DROP_BARE = {
    "small", "footnotesize", "scriptsize", "tiny", "large", "Large", "LARGE",
    "huge", "Huge", "normalsize", "itshape", "bfseries", "mdseries", "rmfamily",
    "sffamily", "ttfamily", "upshape", "raggedright", "raggedleft", "raggedbottom",
    "centering", "hfill", "vfill", "titlerule", "newpage", "clearpage", "noindent",
    "par", "linebreak", "smallskip", "medskip", "bigskip", "quad", "qquad",
}

# Content-bearing custom macros from the master: keep every argument, in order.
KEEP_ALL_ARGS = {"role", "proj", "section", "subsection", "textbf", "textit",
                 "texttt", "emph", "underline", "textsc", "uppercase", "mbox"}

# Literal replacements for symbol commands. Escaped ampersands and underscores
# go to sentinels first so the tabularx-separator pass below cannot eat them.
AMP = "\x00AMP\x00"
USC = "\x00USC\x00"

SYMBOLS = {
    r"\&": AMP, r"\_": USC,
    r"\%": "%", r"\$": "$", r"\#": "#",
    r"\{": "{", r"\}": "}",
    r"\;": " ", r"\,": " ", r"\:": " ", r"\!": "", r"\ ": " ",
    r"\ldots": "...", r"\dots": "...",
    r"\times": "x", r"\cdot": "-", r"\bullet": "-", r"\sep": " | ",
    r"\textbackslash": "\\", r"\textasciitilde": "~",
    r"\textasciicircum": "^",
}


# Recognise real control sequences and skip comments when locating document
# boundaries or an existing preamble command.
DOCUMENT_TOKEN = re.compile(
    r"\\(?:begin|end)\{document\}|\\(?:[A-Za-z@]+|[\s\S]?)|%[^\n]*")


def body_of(tex: str) -> str:
    """Content between \\begin{document} and \\end{document}, or all of it."""
    m = re.search(r"\\begin\{document\}", tex)
    start = m.end() if m else 0
    m2 = re.search(r"\\end\{document\}", tex)
    end = m2.start() if m2 else len(tex)
    return tex[start:end]


def preamble_of(tex: str) -> str:
    m = re.search(r"\\begin\{document\}", tex)
    return tex[: m.start()] if m else tex


MAGIC_COMMENT_RE = re.compile(r"^\s*%\s*!\s*TEX\b.*$", re.IGNORECASE)


def restore_magic_comments(master: str, tailored: str) -> str:
    """Put back any %!TEX magic comments the model dropped.

    Observed on the first real run: the model silently omitted
    "%!TEX program = pdflatex" from line 1. The structure guard cannot see it —
    it strips comments before comparing preambles — and the loss is harmless to
    compilation but changes the file, and Overleaf reads that line to pick an
    engine. Deterministic to restore, so restore it rather than flag it.
    """
    def key(line: str) -> str:
        # Compare on a whitespace-collapsed form so "% !TEX ..." is recognised
        # as the same directive as "%!TEX ..." and does not get duplicated.
        return re.sub(r"\s+", "", line).lower()

    wanted = [line for line in master.split("\n") if MAGIC_COMMENT_RE.match(line)]
    if not wanted:
        return tailored
    present = {key(line) for line in tailored.split("\n")
               if MAGIC_COMMENT_RE.match(line)}
    missing = [line for line in wanted if key(line) not in present]
    if not missing:
        return tailored
    return "\n".join(missing) + "\n" + tailored


def normalise_trailing_newline(tex: str) -> str:
    """Exactly one trailing newline, as the master has."""
    return tex.rstrip("\n") + "\n"


def _render(s: str) -> str:
    """Recursively reduce LaTeX source to text. Macro arguments are rendered
    through this same function, so \\textbf{Team\\_Atlas} resolves fully
    rather than leaking the inner escape."""
    out: list[str] = []
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue

        m = re.match(r"\\([A-Za-z]+)\*?", s[i:])
        if not m:
            # Symbol escape like \& , a thin space \; , or a line break \\
            two = s[i : i + 2]
            if two == "\\\\":
                # \\[5pt] — drop the optional length
                j = i + 2
                while j < n and s[j] in " \t":
                    j += 1
                if j < n and s[j] == "[":
                    end = _match_group(s, j, "[", "]")
                    if end != -1:
                        j = end
                out.append("\n")
                i = j
                continue
            if two in SYMBOLS:
                out.append(SYMBOLS[two])
                i += 2
                continue
            out.append(ch)
            i += 1
            continue

        name = m.group(1)
        after = i + m.end()

        if name == "href":
            args, after = _skip_args(s, after, limit=2)
            out.append(_render(args[1]) if len(args) > 1
                       else (_render(args[0]) if args else ""))
            i = after
            continue

        if name in ("begin", "end"):
            args, after = _skip_args(s, after, limit=1)
            # tabularx takes {width}{colspec}; tabular just {colspec}.
            if args and args[0] in ("tabularx", "tabular*"):
                _, after = _skip_args(s, after, limit=2)
            elif args and args[0] == "tabular":
                _, after = _skip_args(s, after, limit=1)
            out.append("\n")
            i = after
            continue

        if name == "item":
            out.append("\n")
            i = after
            continue

        if name in DROP_WITH_ARGS:
            _, after = _skip_args(s, after)
            i = after
            continue

        if name in DROP_BARE:
            out.append(" ")
            i = after
            continue

        sym = "\\" + name
        if sym in SYMBOLS:
            out.append(SYMBOLS[sym])
            i = after
            continue

        # Default and KEEP_ALL_ARGS both mean: keep the argument text.
        args, after = _skip_args(s, after)
        if args:
            out.append(" " + " ".join(_render(a) for a in args) + " ")
        else:
            out.append(" ")
        i = after

    return "".join(out)


def tex_to_text(tex: str, body_only: bool = True) -> str:
    """Render LaTeX source down to the words a human (or an ATS) would read."""
    s = strip_comments(tex)
    if body_only:
        s = body_of(s)

    text = _render(s)

    # tabularx cell separators, math delimiters and grouping braces are markup.
    # Escaped & and _ are held in sentinels so they survive this.
    text = text.replace("&", " ").replace("$", " ")
    text = text.replace("{", " ").replace("}", " ")
    text = text.replace(AMP, "&").replace(USC, "_")
    # Em/en dashes written as --- / --
    text = text.replace("---", " - ").replace("--", "-")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n[ \n]*", "\n", text)
    return text.strip()


# ── Sections ─────────────────────────────────────────────────────────────────
SECTION_RE = re.compile(r"\\section\*?\{([^}]*)\}")


def split_sections(tex: str) -> dict[str, str]:
    """Map section title -> raw LaTeX of that section's body.

    Anything before the first \\section lands under "_header".
    """
    body = body_of(strip_comments(tex))
    marks = list(SECTION_RE.finditer(body))
    out: dict[str, str] = {}
    if not marks:
        return {"_header": body}
    if marks[0].start() > 0:
        out["_header"] = body[: marks[0].start()]
    for idx, mark in enumerate(marks):
        end = marks[idx + 1].start() if idx + 1 < len(marks) else len(body)
        out[mark.group(1).strip()] = body[mark.end() : end]
    return out


def section_budgets(tex: str) -> dict[str, int]:
    """Rendered character count per section — the ceiling for tailored output."""
    return {name: len(tex_to_text(raw, body_only=False))
            for name, raw in split_sections(tex).items()}


# ── Environment / command inventory (structure guard) ────────────────────────
def environments(tex: str) -> list[tuple[str, str]]:
    """Ordered (kind, name) pairs for every \\begin / \\end in the source."""
    s = strip_comments(tex)
    return [(m.group(1), m.group(2))
            for m in re.finditer(r"\\(begin|end)\{([^}]*)\}", s)]


def unbalanced_environments(tex: str) -> list[str]:
    """Descriptions of any \\begin without a matching \\end, and vice versa."""
    stack: list[str] = []
    problems: list[str] = []
    for kind, name in environments(tex):
        if kind == "begin":
            stack.append(name)
        else:
            if not stack:
                problems.append(rf"\end{{{name}}} with no matching \begin")
            elif stack[-1] != name:
                problems.append(rf"\end{{{name}}} closes \begin{{{stack[-1]}}}")
                stack.pop()
            else:
                stack.pop()
    problems += [rf"\begin{{{name}}} never closed" for name in stack]
    return problems


def command_counts(tex: str) -> dict[str, int]:
    """Multiset of command names used in the source."""
    counts: dict[str, int] = {}
    for m in re.finditer(r"\\([A-Za-z]+)", strip_comments(tex)):
        counts[m.group(1)] = counts.get(m.group(1), 0) + 1
    return counts
