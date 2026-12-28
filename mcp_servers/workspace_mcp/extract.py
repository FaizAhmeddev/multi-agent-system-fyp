"""Text extraction for CVs and documents: PDF, Word (.docx), Excel (.xlsx), PowerPoint (.pptx), plain text, CSV,
Markdown.

Used by the Gmail attachment, Drive and local-folder tools. Everything returned is
untrusted content written by other people.
"""
from __future__ import annotations

import io
import zipfile

MAX_BYTES = 20 * 1024 * 1024
TEXT_TYPES = (".txt", ".md", ".csv", ".json", ".text")
DOC_TYPES = (".pdf", ".docx", ".xlsx", ".xlsm", ".pptx", *TEXT_TYPES)
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
OFFICE_MIMES = (DOCX_MIME, XLSX_MIME, PPTX_MIME, "application/vnd.ms-excel.sheet.macroEnabled.12")
MAX_SHEETS, MAX_ROWS = 10, 500


class ExtractError(Exception):
    """A message that is safe to show the user."""


def kind_of(filename: str, mime: str = "") -> str | None:
    name = (filename or "").lower()
    if name.endswith(".pdf") or mime == "application/pdf":
        return "pdf"
    if name.endswith(".docx") or mime == DOCX_MIME:
        return "docx"
    if name.endswith((".xlsx", ".xlsm")) or mime in (XLSX_MIME, "application/vnd.ms-excel.sheet.macroEnabled.12"):
        return "xlsx"
    if name.endswith(".pptx") or mime == PPTX_MIME:
        return "pptx"
    if name.endswith(TEXT_TYPES) or mime.startswith("text/"):
        return "text"
    return None


def pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return "\n".join((p.extract_text() or "") for p in reader.pages[:50])


def docx_text(data: bytes) -> str:
    try:
        from docx import Document
    except ImportError:  # python-docx missing: read the XML directly
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read("word/document.xml").decode("utf-8", errors="replace")
        import re

        xml = re.sub(r"</w:p>", "\n", xml)
        return re.sub(r"<[^>]+>", "", xml)
    doc = Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(parts)


def xlsx_text(data: bytes) -> str:
    """Each sheet as rows of cells separated by ' | ' (values, not formulas), skipping empty rows."""
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    parts = []
    for ws in wb.worksheets[:MAX_SHEETS]:
        rows = []
        for row in ws.iter_rows(values_only=True):
            cells = ["" if v is None else str(v).strip() for v in row]
            while cells and not cells[-1]:
                cells.pop()
            if any(cells):
                rows.append(" | ".join(cells))
            if len(rows) >= MAX_ROWS:
                rows.append(f"... (only the first {MAX_ROWS} rows are shown)")
                break
        parts.append(f"## Sheet: {ws.title}\n" + ("\n".join(rows) if rows else "(empty)"))
    if len(wb.worksheets) > MAX_SHEETS:
        parts.append(f"... ({len(wb.worksheets) - MAX_SHEETS} more sheets not shown)")
    wb.close()
    return "\n\n".join(parts)


def pptx_text(data: bytes) -> str:
    """The text on each slide, in order (read from the slide XML; no extra library needed)."""
    import re

    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                       key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)))
        out = []
        for i, n in enumerate(names, 1):
            xml = z.read(n).decode("utf-8", errors="replace")
            paras = [re.sub(r"<[^>]+>", "", p) for p in re.findall(r"<a:p>.*?</a:p>", xml, flags=re.S)]
            text = "\n".join(p for p in (x.strip() for x in paras) if p)
            out.append(f"## Slide {i}\n{text or '(no text)'}")
    return "\n\n".join(out)


def text_of(data: bytes, filename: str, mime: str = "") -> tuple[str, str]:
    """Return (text, how). Raises ExtractError for types AgentsMind cannot read."""
    if len(data) > MAX_BYTES:
        raise ExtractError(f"{filename} is larger than 20 MB.")
    k = kind_of(filename, mime)
    try:
        if k == "pdf":
            return pdf_text(data), "pdf"
        if k == "docx":
            return docx_text(data), "docx"
        if k == "xlsx":
            return xlsx_text(data), "xlsx"
        if k == "pptx":
            return pptx_text(data), "pptx"
        if k == "text":
            return data.decode("utf-8", errors="replace"), "text"
    except Exception as exc:  # noqa: BLE001 - corrupt or encrypted files
        raise ExtractError(f"Could not read {filename} ({type(exc).__name__}).") from exc
    raise ExtractError(f"AgentsMind reads PDF, Word (.docx), Excel (.xlsx), PowerPoint (.pptx) and text files; "
                       f"{filename} is not one of them.")
