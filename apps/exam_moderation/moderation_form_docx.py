"""
Test-phase DOCX export for the Exam Moderation Form (Step 5).

Uses apps.cdp_builder.docx_template_engine.fill_docx_template with {{ key }} placeholders.
"""

from __future__ import annotations

from django.conf import settings
from django.utils.formats import date_format

from apps.cdp_builder.docx_template_engine import fill_docx_template, get_template_path
from apps.catalog.models import Course

from .moderation_form_header import build_moderation_form_header_context, date_for_moderation_value
from .footer_context import build_exam_moderation_footer_context
from .models import ExamModerationRequest
from .step5_moderator import (
    MODERATION_FORM_CHECKLIST_KEYS,
    MODERATION_FORM_CHECKLIST_LABELS,
    merged_checklist,
)
from .step5_pc import (
    MODERATION_FORM_PC_CHECKLIST_KEYS,
    MODERATION_FORM_PC_CHECKLIST_LABELS,
    merged_pc_checklist,
)


def _staff_display_name(user) -> str:
    if not user:
        return ""
    profile = getattr(user, "staff_profile", None)
    if profile and getattr(profile, "name", None):
        return (profile.name or "").strip()
    return (user.get_full_name() or user.username or "").strip()


def _fmt_date(d) -> str:
    if not d:
        return ""
    return date_format(d, format="j M Y")


def _fmt_datetime(dt) -> str:
    if not dt:
        return ""
    return date_format(dt, format="j M Y, g:i A")


def _read_artifact_bytes(artifact) -> bytes | None:
    if not artifact or not artifact.file:
        return None
    artifact.file.open("rb")
    try:
        return artifact.file.read()
    finally:
        artifact.file.close()


def _yes_no(v) -> str:
    """
    Stored checklist values are "YES"/"NO" strings; older data may be boolean.
    Return a docx-friendly "Yes"/"No"/"" string.
    """
    if v is True:
        return "Yes"
    if v is False:
        return "No"
    s = (str(v or "")).strip().upper()
    if s == "YES":
        return "Yes"
    if s == "NO":
        return "No"
    return ""


def build_moderation_form_docx_context(req: ExamModerationRequest) -> tuple[dict[str, str], dict[str, bytes]]:
    """Text placeholders and signature images for the Moderation Form .docx template."""
    header = build_moderation_form_header_context(req)
    mod_ck = merged_checklist(req.moderation_form_moderator_checklist)
    pc_ck = merged_pc_checklist(req.moderation_form_pc_checklist)

    date_exam = getattr(req, "date_of_examination", None)
    date_moderation = date_for_moderation_value(req)

    dept = ""
    if getattr(req, "source_course_id", None):
        try:
            dept = (req.source_course.department or "").strip()
        except Exception:
            dept = ""
    if not dept:
        code = (req.course_code or "").strip()
        if code:
            dept = (Course.objects.filter(code=code).values_list("department", flat=True).first() or "").strip()

    text: dict[str, str] = {
        "branch": header.get("branch") or "",
        "semester_step5": header.get("semester") or "",
        "academic_year": header.get("academic_year") or "",
        "department": dept,
        "course_code": header.get("course_code") or "",
        "course_title": header.get("course_title") or "",
        "unit": header.get("unit") or "",
        "specialization": header.get("specialization") or "",
        "level": header.get("level") or "",
        "nature_of_course": (req.nature_of_course or "").strip(),
        "template_used_for": header.get("template_used_for") or "",
        "mid_sem_exam_marks": str(req.mid_sem_exam_marks),
        "final_exam_marks": str(req.final_exam_marks),
        "section_numbers": header.get("section_numbers") or "",
        "course_teacher_coordinator": header.get("course_teacher_coordinator") or "",
        "date_for_moderation": _fmt_date(date_moderation),
        "date_of_examination": _fmt_date(date_exam),
        "moderation_form_moderator_remarks": (req.moderation_form_moderator_remarks or "").strip(),
        "moderation_form_moderator_signed_at": _fmt_datetime(req.moderation_form_moderator_signed_at),
        "moderation_form_pc_remarks": (req.moderation_form_pc_remarks or "").strip(),
        "moderation_form_pc_signed_at": _fmt_datetime(req.moderation_form_pc_signed_at),
        "moderator_name": _staff_display_name(req.moderator),
        "program_coordinator_name": _staff_display_name(req.program_coordinator),
    }

    # Combined checklist blocks (single placeholder each)
    text["moderator_checklist_block"] = "\n".join(
        [
            f"{i}. {MODERATION_FORM_CHECKLIST_LABELS[k]}: **{_yes_no(mod_ck.get(k, ''))}**"
            for i, k in enumerate(MODERATION_FORM_CHECKLIST_KEYS, start=1)
        ]
    )
    text["program_coordinator_checklist_block"] = "\n".join(
        [
            f"{i}. {MODERATION_FORM_PC_CHECKLIST_LABELS[k]}: **{_yes_no(pc_ck.get(k, ''))}**"
            for i, k in enumerate(MODERATION_FORM_PC_CHECKLIST_KEYS, start=1)
        ]
    )

    for k in MODERATION_FORM_CHECKLIST_KEYS:
        text[f"mf5_ck_{k}"] = _yes_no(mod_ck.get(k, ""))
    for k in MODERATION_FORM_PC_CHECKLIST_KEYS:
        text[f"mf5_pc_ck_{k}"] = _yes_no(pc_ck.get(k, ""))

    text.update(build_exam_moderation_footer_context(req, report_code="EMF"))

    images: dict[str, bytes] = {}
    mod_sig = _read_artifact_bytes(req.moderation_form_moderator_signature)
    if mod_sig:
        images["sig_moderation_form_moderator_step5"] = mod_sig
    pc_sig = _read_artifact_bytes(req.moderation_form_pc_signature)
    if pc_sig:
        images["sig_moderation_form_pc_step5"] = pc_sig

    return text, images


def generate_moderation_form_docx_bytes(req: ExamModerationRequest) -> bytes:
    """Fill the configured Moderation Form template and return .docx bytes."""
    path = get_template_path(
        settings.EXAM_MODERATION_MODERATION_FORM_DOCX_TEMPLATE_PATH,
        settings.BASE_DIR,
    )
    if not path.exists():
        raise FileNotFoundError(str(path))
    text, images = build_moderation_form_docx_context(req)
    return fill_docx_template(path, text, images)
