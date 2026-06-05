"""Validators for exam moderation uploads."""

from django.core.exceptions import ValidationError

# PDF 1.7 spec: file shall begin with "%PDF-" (may be preceded only in some contexts; we require at offset 0).
_PDF_MAGIC = b"%PDF-"


def validate_exam_paper_is_pdf(uploaded_file) -> None:
    """
    Ensure the upload is a PDF using the standard header and a .pdf filename.

    Extension alone is insufficient (spoofing); magic bytes alone misses UX consistency
    for non-.pdf names. Together they reject typical DOCX/HTML uploads reliably.
    """
    name = (getattr(uploaded_file, "name", "") or "").strip()
    if not name.lower().endswith(".pdf"):
        raise ValidationError("Exam paper must be a PDF file (.pdf only).")

    uploaded_file.seek(0)
    head = uploaded_file.read(len(_PDF_MAGIC))
    uploaded_file.seek(0)
    if len(head) < len(_PDF_MAGIC) or not head.startswith(_PDF_MAGIC):
        raise ValidationError(
            "The file does not appear to be a valid PDF. Export or save the exam paper as PDF, then upload again."
        )
