"""
Template readiness checks for certificate DOCX generation (Phase 3C).

Validates files under MEDIA_ROOT/certificates/templates/ without a full template validator.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

logger = logging.getLogger(__name__)

USER_FACING_TEMPLATE_UNAVAILABLE = (
    "Certificate template is not available yet. Please contact the system administrator."
)


class CertificateTemplateError(Exception):
    """Raised when the selected template cannot be used; ``user_message`` is safe for staff UI."""

    def __init__(self, *, user_message: str, detail: str = ""):
        self.user_message = user_message
        self.detail = detail
        super().__init__(detail or user_message)


def _lazy_template_config():
    from .certificate_docx import TEMPLATE_FILES, get_certificate_templates_dir

    return TEMPLATE_FILES, get_certificate_templates_dir


def _python_docx_can_open(path: Path) -> bool:
    try:
        from docx import Document

        Document(str(path))
        return True
    except Exception as exc:
        logger.warning("Certificate template unreadable by python-docx: %s (%s)", path, exc)
        return False


def _placeholder_hint(path: Path) -> str:
    """Light sniff: note if no {{ }} tokens (optional — generation may still run)."""
    try:
        from docx import Document

        doc = Document(str(path))
        parts: list[str] = []
        for p in doc.paragraphs:
            parts.append(p.text)
        for table in doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    for p in cell.paragraphs:
                        parts.append(p.text)
        blob = "\n".join(parts)
    except Exception:
        return "could_not_scan"
    if "{{" in blob and "}}" in blob:
        return "has_mustache_tokens"
    return "no_mustache_tokens"


@dataclass(frozen=True)
class TemplateInventoryRow:
    key: str
    filename: str
    path: Path
    exists: bool
    extension_ok: bool
    readable: bool
    placeholder_hint: str


def inspect_template_file(key: str, filename: str, base_dir: Path) -> TemplateInventoryRow:
    path = base_dir / filename
    exists = path.is_file()
    ext_ok = path.suffix.lower() == ".docx"
    readable = False
    ph = ""
    if exists and ext_ok:
        readable = _python_docx_can_open(path)
        if readable:
            ph = _placeholder_hint(path)
    return TemplateInventoryRow(
        key=key,
        filename=filename,
        path=path,
        exists=exists,
        extension_ok=ext_ok,
        readable=readable,
        placeholder_hint=ph,
    )


def iter_template_inventory() -> Iterator[TemplateInventoryRow]:
    TEMPLATE_FILES, get_certificate_templates_dir = _lazy_template_config()
    base = get_certificate_templates_dir()
    for key, fname in sorted(TEMPLATE_FILES.items()):
        yield inspect_template_file(key, fname, base)


def ensure_template_ready(slug: str) -> Path:
    """Resolve template path for slug or raise CertificateTemplateError."""
    TEMPLATE_FILES, get_certificate_templates_dir = _lazy_template_config()
    name = TEMPLATE_FILES.get(slug) or TEMPLATE_FILES["flexible_appreciation"]
    p = get_certificate_templates_dir() / name
    if not p.is_file():
        logger.error("Certificate template missing: %s (slug=%s)", p, slug)
        raise CertificateTemplateError(
            user_message=USER_FACING_TEMPLATE_UNAVAILABLE,
            detail=f"Missing file for slug={slug}: {p}",
        )
    if p.suffix.lower() != ".docx":
        logger.error("Certificate template is not .docx: %s", p)
        raise CertificateTemplateError(
            user_message=USER_FACING_TEMPLATE_UNAVAILABLE,
            detail=f"Not a .docx file: {p}",
        )
    if not _python_docx_can_open(p):
        logger.error("Certificate template failed to open with python-docx: %s", p)
        raise CertificateTemplateError(
            user_message=USER_FACING_TEMPLATE_UNAVAILABLE,
            detail=f"Unreadable DOCX: {p}",
        )
    return p


def certificate_template_available_for_request(req) -> bool:
    from .certificate_docx import select_template_slug

    slug = select_template_slug(req)
    try:
        ensure_template_ready(slug)
        return True
    except CertificateTemplateError:
        return False
