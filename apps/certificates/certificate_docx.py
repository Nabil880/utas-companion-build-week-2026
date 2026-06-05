"""
DOCX certificate generation (Phase 3B) using the shared CDP docx_template_engine.

Template files live under MEDIA_ROOT / certificates / templates (see media/certificates/README.md).
Uses {{ key }} placeholders with optional internal spacing (handled by docx_template_engine).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.files.base import ContentFile

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.cdp_builder.docx_template_engine import fill_docx_template

from .models import CertificateRecipient, CertificateRequest

# Filenames expected from the Template Factory pack (place under media/certificates/templates/).
TEMPLATE_FILES: dict[str, str] = {
    "best_project": "best_project_certificate_template.docx",
    "flexible_appreciation": "flexible_appreciation_certificate_template.docx",
    "guest_speaker": "guest_speaker_certificate_template.docx",
    "event_participation": "event_participation_certificate_template.docx",
    "organization_visit": "organization_visit_appreciation_template.docx",
}


def get_certificate_templates_dir() -> Path:
    return Path(settings.MEDIA_ROOT) / "certificates" / "templates"


def select_template_slug(req: CertificateRequest) -> str:
    """
    Map this request to a template key under ``TEMPLATE_FILES``.

    Delegates to :func:`~apps.certificates.certificate_catalog.resolve_docx_template_slug`
    so category/recipient rules stay aligned with ``certificate_catalog.CATEGORY_CATALOG``.
    """
    from .certificate_catalog import resolve_docx_template_slug

    return resolve_docx_template_slug(req)


def resolve_template_path(slug: str) -> Path:
    from .certificate_template_readiness import ensure_template_ready

    return ensure_template_ready(slug)


def _primary_recipient(req: CertificateRequest) -> CertificateRecipient | None:
    return (
        req.recipients.all()
        .order_by("display_order", "pk")
        .first()
    )


def _staff_for_user(user) -> StaffProfile | None:
    if not user or not getattr(user, "is_authenticated", False):
        return None
    try:
        return user.staff_profile
    except StaffProfile.DoesNotExist:
        return None


def _format_date(d) -> str:
    if d is None:
        return ""
    return d.strftime("%d %B %Y")


def _campus_display_for_user(user) -> str:
    sp = _staff_for_user(user)
    if not sp or not (sp.branch or "").strip():
        return ""
    val = (sp.branch or "").strip()
    for c in UtasBranch:
        if c.value == val:
            return c.label
    return val


def _affiliation_from_recipient(r: CertificateRecipient | None) -> str:
    if not r:
        return ""
    parts = [p for p in [(r.designation or "").strip(), (r.organization or "").strip()] if p]
    return " · ".join(parts)


def _pronoun_possessive_for_recipient(r: CertificateRecipient | None) -> str:
    """Lowercase possessive for certificate wording (template {{ pronoun_possessive }})."""
    if not r:
        return "their"
    style = (r.pronoun_style or "").strip().upper()
    return {
        CertificateRecipient.PronounStyle.HIS.value: "his",
        CertificateRecipient.PronounStyle.HER.value: "her",
        CertificateRecipient.PronounStyle.THEIR.value: "their",
    }.get(style, "their")


def build_appreciation_body(req: CertificateRequest) -> str:
    """Short appreciation narrative from request fields (not a full wording engine)."""
    event = (req.event_name or "").strip()
    ext = (req.external_organization or "").strip()
    cat = req.get_category_display() if req.category else ""
    bits = ["This certificate is presented in appreciation"]
    if event:
        bits.append(f'for contributions related to "{event}"')
    elif cat:
        bits.append(f"for {cat.lower()}")
    if ext:
        bits.append(f"in association with {ext}")
    if req.event_date:
        bits.append(f"held on {_format_date(req.event_date)}")
    return " ".join(b for b in bits if b).strip() + "." if bits else "This certificate is presented in appreciation of outstanding contribution."


def build_participation_body(req: CertificateRequest) -> str:
    event = (req.event_name or "").strip()
    parts = ["This certificate acknowledges participation"]
    if event:
        parts.append(f'in "{event}"')
    if req.event_date:
        parts.append(f"on {_format_date(req.event_date)}")
    if req.certificate_type:
        parts.append(f"({req.get_certificate_type_display().lower()})")
    return " ".join(p for p in parts if p).strip() + "." if parts else "This certificate acknowledges participation."


def build_placeholder_context(
    req: CertificateRequest,
    *,
    acting_user,
    preview: bool,
) -> tuple[dict[str, Any], dict[str, bytes]]:
    """
    Build context (text) and images for signature placeholders.
    Preview: HoU/HoD name lines may use acting_user when reviewers are not yet on the request.
    Final: use stored hou_reviewer / hod_reviewer.
    """
    pr = _primary_recipient(req)
    full_name = (pr.full_name or "").strip() if pr else ""
    affil = _affiliation_from_recipient(pr)

    cert_title = "Certificate of Appreciation"
    if req.certificate_type == CertificateRequest.CertificateType.PARTICIPATION:
        cert_title = "Certificate of Participation"
    if req.category == CertificateRequest.Category.BEST_PROJECT:
        cert_title = "Best Project Certificate"

    level = req.get_academic_level_display() if req.academic_level else ""
    spec = (req.specialization or "").strip()
    lecture = (req.lecture_or_topic_title or "").strip()
    event_name = (req.event_name or "").strip()
    org_unit = (req.unit_snapshot or "").strip()
    dept_name = (req.department_snapshot or "").strip()
    org_name = (req.external_organization or "").strip()
    if not org_name and pr:
        org_name = (pr.organization or "").strip()
    unit_short = org_unit
    m = re.match(r"^([A-Za-z0-9 &]+)", org_unit)
    if m and len(m.group(1)) < len(org_unit):
        unit_short = m.group(1).strip()

    appreciation_body = build_appreciation_body(req)
    participation_body = build_participation_body(req)

    # --- HoU / HoD text and images ---
    hou_user = req.hou_reviewer
    hod_user = req.hod_reviewer
    if preview:
        if req.status == CertificateRequest.Status.SUBMITTED_TO_HOU and acting_user:
            if _request_visible_to_hou_simple(acting_user, req):
                hou_user = acting_user
        elif req.status == CertificateRequest.Status.HOU_APPROVED_PENDING_HOD and acting_user:
            if _request_visible_to_hod_simple(acting_user, req):
                hod_user = acting_user

    hou_sp = _staff_for_user(hou_user) if hou_user else None
    hod_sp = _staff_for_user(hod_user) if hod_user else None

    hou_name = (hou_sp.name if hou_sp else "") or (
        hou_user.get_full_name() if hou_user else ""
    ) or (hou_user.username if hou_user else "")
    hod_name = (hod_sp.name if hod_sp else "") or (
        hod_user.get_full_name() if hod_user else ""
    ) or (hod_user.username if hod_user else "")
    # Signature lines use formal role titles (not staff profile job short codes like HOS).
    hou_title = "Head of Unit"
    hod_title = "Head of Department"

    images: dict[str, bytes] = {}
    if hou_user and hou_sp and hou_sp.signature_image:
        try:
            hou_sp.signature_image.open("rb")
            data = hou_sp.signature_image.read()
            if data:
                images["hou_signature"] = data
        except OSError:
            pass
    if hod_user and hod_sp and hod_sp.signature_image:
        try:
            hod_sp.signature_image.open("rb")
            data = hod_sp.signature_image.read()
            if data:
                images["hod_signature"] = data
        except OSError:
            pass

    campus = _campus_display_for_user(req.created_by)

    ctx = {
        "certificate_title": cert_title,
        "recipient_name": full_name,
        "participant_name": full_name,
        "speaker_name": full_name,
        "speaker_affiliation": affil,
        "recipient_affiliation": affil,
        "pronoun_possessive": _pronoun_possessive_for_recipient(pr),
        "appreciation_body": appreciation_body,
        "participation_body": participation_body,
        "recognition_title": event_name,
        "project_title": (req.project_title or "").strip(),
        "level": level,
        "specialization": spec,
        "lecture_title": lecture,
        "audience": "",
        "event_date": _format_date(req.event_date),
        "certificate_date": _format_date(req.certificate_date),
        "organization_unit": org_unit,
        "organization_name": org_name,
        "unit_short_name": unit_short or org_unit,
        "campus": campus,
        "department_name": dept_name,
        "hou_name": hou_name,
        "hou_title": hou_title,
        "hod_name": hod_name,
        "hod_title": hod_title,
        # Text fallback clears {{ hou_signature }} when no image
        "hou_signature": "",
        "hod_signature": "",
    }

    return ctx, images


def _normalize_unit(u: str) -> str:
    from apps.dashboard.audit_scope import _normalize_unit as nu

    return nu(u or "")


def _units_match(user, req: CertificateRequest) -> bool:
    sp = _staff_for_user(user)
    if not sp:
        return False
    return _units_equivalent(
        _normalize_unit((sp.unit or "").strip()),
        _normalize_unit(req.unit_snapshot or ""),
    )


def _units_equivalent(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return a == b or a in b or b in a


def _request_visible_to_hou_simple(user, req: CertificateRequest) -> bool:
    return _units_match(user, req)


def _request_visible_to_hod_simple(user, req: CertificateRequest) -> bool:
    sp = _staff_for_user(user)
    if not sp:
        return False
    d1 = (sp.department or "").strip().lower()
    d2 = (req.department_snapshot or "").strip().lower()
    return bool(d1 and d2 and d1 == d2)


def render_certificate_docx_bytes(
    req: CertificateRequest,
    *,
    acting_user,
    preview: bool,
) -> bytes:
    slug = select_template_slug(req)
    path = resolve_template_path(slug)
    ctx, images = build_placeholder_context(req, acting_user=acting_user, preview=preview)
    return fill_docx_template(path, ctx, images=images or None)


def save_generated_docx(
    req: CertificateRequest,
    *,
    data: bytes,
    field_name: str,
    filename_suffix: str,
) -> str:
    """Save bytes to preview_docx or final_docx; returns stored relative file name."""
    base = f"{req.reference_number or req.pk}_{filename_suffix}.docx".replace(" ", "_")
    content = ContentFile(data)
    if field_name == "preview_docx":
        req.preview_docx.save(base, content, save=False)
        return req.preview_docx.name
    if field_name == "final_docx":
        req.final_docx.save(base, content, save=False)
        return req.final_docx.name
    raise ValueError("field_name must be preview_docx or final_docx")


def convert_certificate_docx_to_pdf_bytes(docx_bytes: bytes) -> bytes | None:
    """
    Optional DOCX→PDF using the same LibreOffice path as CDP (`docx_to_pdf`).
    Returns None on failure. Not used by Phase 3B views — hook for a later phase.
    """
    try:
        from apps.cdp_builder.docx_to_pdf import docx_bytes_to_pdf

        return docx_bytes_to_pdf(docx_bytes)
    except Exception:
        return None
