"""Terminal output. Plain ASCII box drawing so it survives any Windows codepage."""
from __future__ import annotations

import shutil
import textwrap

WIDTH = 74


def _term_width() -> int:
    return max(60, min(WIDTH, shutil.get_terminal_size((WIDTH, 24)).columns))


def rule(char: str = "-") -> str:
    return char * _term_width()


def hr(char: str = "-") -> None:
    print(rule(char))


def field(label: str, value: str, label_width: int = 12) -> None:
    """Label plus word-wrapped value, aligned under the first line.

    The label prefix is passed to textwrap as initial_indent so the first line
    wraps at the same column as the rest; wrapping the value alone leaves the
    first line label_width+3 characters too long.
    """
    prefix = f"  {label + ':':<{label_width}} "
    print(textwrap.fill(str(value) or "-", width=_term_width(),
                        initial_indent=prefix,
                        subsequent_indent=" " * len(prefix)))


def summary_card(
    *,
    author: str,
    company: str,
    role: str,
    subject: str,
    keywords: list[str],
    changes: str = "",
    pdf_path: str = "",
    tex_path: str = "",
    meta_path: str = "",
    coverage: float | None = None,
    missing_keywords: list[str] | None = None,
    guard_results: list = (),
    provider: str = "",
    model: str = "",
    tokens: tuple[int, int] | None = None,
) -> None:
    from .pdfmeta import build_title

    print()
    hr("=")
    print("  RESUME PIPELINE COMPLETE")
    hr("=")
    field("Title", build_title(author, company))
    field("Author", author)
    field("Role", role)
    field("Subject", subject)
    field("Keywords", ", ".join(keywords) if keywords else "-")
    field("Creator", author)

    if coverage is not None:
        note = f"{coverage}% of JD keywords present in the compiled PDF"
        if missing_keywords:
            note += f" | missing: {', '.join(missing_keywords)}"
        field("ATS score", note)

    if changes:
        hr()
        field("Changes", changes)

    if guard_results:
        hr()
        print("  Checks")
        for result in guard_results:
            mark = "PASS" if result.passed else ("FAIL" if result.blocking
                                                 else "WARN")
            # result.label, not result.name: "page_count" is the identifier and
            # this line is read by a person. Same table the web UI uses, so the
            # two cannot describe one check differently.
            print(f"    [{mark}] {result.label}")
            for problem in result.problems:
                print(textwrap.fill(problem, width=_term_width() - 12,
                                    initial_indent="           - ",
                                    subsequent_indent="             "))
            for note in result.notes:
                print(textwrap.fill(note, width=_term_width() - 12,
                                    initial_indent="           . ",
                                    subsequent_indent="             "))

    hr()
    if pdf_path:
        print(f"  PDF  -> {pdf_path}")
    if tex_path:
        print(f"  TEX  -> {tex_path}")
    if meta_path:
        print(f"  META -> {meta_path}")
    if provider:
        usage = ""
        if tokens:
            usage = f" | {tokens[0]} in / {tokens[1]} out tokens"
        print(f"  via {provider} {model}{usage}")
    hr("=")
    print()


def table(rows: list[dict], columns: list[tuple[str, str, int]]) -> None:
    """columns is a list of (key, heading, width). Width 0 means 'take the rest'."""
    if not rows:
        print("  (nothing to show)")
        return
    print(render_table(rows, columns))
    print()


def render_table(rows: list[dict], columns: list[tuple[str, str, int]]) -> str:
    """The body of `table` as a string, for callers that return text."""
    total = _term_width()
    fixed = sum(w for _, _, w in columns if w) + 2 * (len(columns) - 1)
    flex = max(12, total - fixed - 2)
    widths = [w if w else flex for _, _, w in columns]

    lines = ["  " + "  ".join(
        heading[:width].ljust(width)
        for (_, heading, _), width in zip(columns, widths))]
    lines.append("  " + "  ".join("-" * width for width in widths))

    for row in rows:
        cells = []
        for (key, _, _), width in zip(columns, widths):
            value = "" if row.get(key) is None else str(row.get(key))
            value = value.replace("\n", " ")
            if len(value) > width:
                value = value[: width - 1] + "." if width > 1 else value[:width]
            cells.append(value.ljust(width))
        lines.append("  " + "  ".join(cells))
    return "\n".join(lines)


# ── pipeline instrumentation ─────────────────────────────────────────────────
# Rows here come from store.channel_funnel / store.response_latency_buckets and
# are sqlite3.Row or dict, so every field read indexes with [] rather than
# reaching for an attribute.
def _cell(row, key, default=""):
    try:
        value = row[key]
    except (KeyError, IndexError, TypeError):
        return default
    return default if value is None else value


def _count(row, key) -> int:
    try:
        return int(_cell(row, key, 0) or 0)
    except (TypeError, ValueError):
        return 0


def _rate(part: int, whole: int) -> str:
    return f"{100.0 * part / whole:.1f}%" if whole else "-"


def channel_table(rows: list) -> str:
    """application -> response -> interview, per channel.

    The two rate columns are the reason this table exists. Measured conversion
    is 6.4% application-to-offer for a warm referral against 0.18% for a cold
    apply; raw counts of "3 sent" and "40 sent" hide that 36x gap behind mental
    arithmetic, and a gap you have to compute is a gap you do not act on.
    """
    if not rows:
        return "  (no applications recorded yet)"

    body = []
    for row in rows:
        sent = _count(row, "sent")
        responded = _count(row, "responded")
        interviews = _count(row, "interviews")
        body.append({
            "channel": str(_cell(row, "channel") or "unknown"),
            "sent": sent,
            "responded": responded,
            "reply": _rate(responded, sent),
            "interviews": interviews,
            "interview": _rate(interviews, sent),
        })
    return render_table(body, [
        ("channel", "CHANNEL", 14), ("sent", "SENT", 6),
        ("responded", "REPLIED", 8), ("reply", "REPLY%", 7),
        ("interviews", "INTERVIEW", 10), ("interview", "INTV%", 0)])


# Time-to-response names the rejection *mechanism*, which is the whole point of
# recording it. Spelled out in words because "knockout / human / silence" alone
# needs a legend, and a report that needs a legend gets misread.
LATENCY_ORDER = ("knockout", "human", "silence")
LATENCY_LABELS = {
    "knockout": "knockout (minutes) — an ATS form answer",
    "human": "human (days) — someone read it",
    "silence": "silence — queue filtering",
}


def latency_table(rows: list) -> str:
    """Response-latency buckets, always all three, in escalating-doubt order.

    A bucket the store did not return is shown as 0 rather than omitted: zero
    knockouts is a finding, and a row that vanishes reads as missing data.
    """
    counts: dict[str, int] = {}
    for row in rows or ():
        bucket = str(_cell(row, "bucket") or "unknown").strip().lower()
        counts[bucket] = counts.get(bucket, 0) + _count(row, "n")

    order = list(LATENCY_ORDER) + [b for b in counts if b not in LATENCY_ORDER]
    body = [{"n": counts.get(bucket, 0),
             "label": LATENCY_LABELS.get(bucket, bucket)}
            for bucket in order]
    return render_table(body, [("n", "N", 5),
                               ("label", "RESPONSE LATENCY", 0)])


def step(index: int, total: int, message: str) -> None:
    print(f"  [{index}/{total}] {message}")


def ok(message: str) -> None:
    print(f"        + {message}")


def warn(message: str) -> None:
    print(f"        ! {message}")


def fail(message: str) -> None:
    print(f"        x {message}")
