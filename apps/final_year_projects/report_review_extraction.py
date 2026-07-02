"""Extract text from uploaded final report files for AI review (C6F)."""

from __future__ import annotations

import io

from django.conf import settings

EXTRACTION_FAILED_MESSAGE = (
    "The report text could not be extracted for AI review. "
    "Please upload a text-based DOCX/PDF."
)


class ReportTextExtractionError(ValueError):
    pass


def _max_text_chars() -> int:
    return int(getattr(settings, "FYP_REPORT_REVIEW_MAX_TEXT_CHARS", 120000))


def _extract_docx_text(file_bytes: bytes) -> str:
    try:
        from docx import Document
    except ImportError as exc:
        raise ReportTextExtractionError(EXTRACTION_FAILED_MESSAGE) from exc
    document = Document(io.BytesIO(file_bytes))
    parts: list[str] = []
    for paragraph in document.paragraphs:
        text = (paragraph.text or "").strip()
        if text:
            parts.append(text)
    for table in document.tables:
        for row in table.rows:
            cells = [(cell.text or "").strip() for cell in row.cells]
            line = " | ".join(cell for cell in cells if cell)
            if line:
                parts.append(line)
    return "\n".join(parts).strip()


def _extract_pdf_text(file_bytes: bytes) -> str:
    try:
        import pdfplumber
    except ImportError as exc:
        raise ReportTextExtractionError(EXTRACTION_FAILED_MESSAGE) from exc
    parts: list[str] = []
    with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
        for page in pdf.pages:
            text = (page.extract_text() or "").strip()
            if text:
                parts.append(text)
    return "\n".join(parts).strip()


def extract_report_text_for_ai(report_file) -> str:
    """Return extracted report text, truncated to configured max length."""
    if report_file is None:
        raise ReportTextExtractionError(EXTRACTION_FAILED_MESSAGE)
    name = (getattr(report_file, "name", "") or "").lower()
    report_file.open("rb")
    try:
        file_bytes = report_file.read()
    finally:
        report_file.close()
    if not file_bytes:
        raise ReportTextExtractionError(EXTRACTION_FAILED_MESSAGE)
    if name.endswith(".docx"):
        text = _extract_docx_text(file_bytes)
    elif name.endswith(".pdf"):
        text = _extract_pdf_text(file_bytes)
    else:
        raise ReportTextExtractionError(EXTRACTION_FAILED_MESSAGE)
    if not text.strip():
        raise ReportTextExtractionError(EXTRACTION_FAILED_MESSAGE)
    max_chars = _max_text_chars()
    if len(text) > max_chars:
        text = text[:max_chars].rsplit("\n", 1)[0].strip() or text[:max_chars]
    return text
