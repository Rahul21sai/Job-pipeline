"""Build a small text-bearing PDF without LaTeX.

This exists so the post-compile half of the pipeline — /Info writing, page
counting, text extraction and keyword coverage — can be tested without needing
a TeX distribution in a clean checkout.
"""
from __future__ import annotations

from pathlib import Path


def minimal_pdf(lines: list[str], pages: int = 1,
                metadata: dict[str, str] | None = None) -> bytes:
    """A valid single-font PDF whose text pypdf can extract.

    metadata, when given, becomes the /Info dictionary — keys as raw PDF names
    ("/Keywords", "/Title"). It exists so the ats_parse guard's orphan-keyword
    warning can be tested: /Keywords lives in a channel that never reaches the
    content stream, which is the whole point of that finding.
    """
    per_page = max(1, -(-len(lines) // pages))  # ceiling division
    chunks = [lines[i:i + per_page] for i in range(0, len(lines), per_page)]
    while len(chunks) < pages:
        chunks.append([" "])
    chunks = chunks[:pages]

    objects: list[str] = []
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(len(chunks)))
    objects.append("<</Type/Catalog/Pages 2 0 R>>")
    objects.append(f"<</Type/Pages/Kids[{kids}]/Count {len(chunks)}>>")

    font_obj = 3 + 2 * len(chunks)
    for index, chunk in enumerate(chunks):
        content = "BT /F1 11 Tf 54 738 Td 13 TL\n"
        for line in chunk:
            escaped = (line.replace("\\", r"\\")
                           .replace("(", r"\(").replace(")", r"\)"))
            content += f"({escaped}) Tj T*\n"
        content += "ET"
        objects.append(
            f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]"
            f"/Resources<</Font<</F1 {font_obj} 0 R>>>>"
            f"/Contents {4 + 2 * index} 0 R>>")
        objects.append(f"<</Length {len(content)}>>\nstream\n{content}\nendstream")
    objects.append("<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>")

    # Appended after the font so font_obj above stays correct.
    info_ref = ""
    if metadata:
        entries = ""
        for key, value in metadata.items():
            escaped = (str(value).replace("\\", r"\\")
                                 .replace("(", r"\(").replace(")", r"\)"))
            entries += f"{key}({escaped})"
        objects.append(f"<<{entries}>>")
        info_ref = f"/Info {len(objects)} 0 R"

    out = "%PDF-1.4\n"
    offsets: list[int] = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n"

    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n"
    out += (f"trailer\n<</Size {len(objects) + 1}/Root 1 0 R{info_ref}>>\n"
            f"startxref\n{xref_at}\n%%EOF\n")
    return out.encode("latin-1", errors="replace")


def write_pdf(path: str | Path, text: str, pages: int = 1,
              metadata: dict[str, str] | None = None) -> str:
    """Render plain text into a PDF at path. Returns the path.

    metadata is an optional /Info dictionary; see minimal_pdf.
    """
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(minimal_pdf(lines or [" "], pages=pages,
                                       metadata=metadata))
    return str(path)
