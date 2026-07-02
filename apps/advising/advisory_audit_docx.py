"""
DOCX export for Advisory Audit (Phase 2A) using the shared docx_template_engine.

Official template: ``media/advising_templates/UTAS_advisory_file_audit_placeholder_template.docx``
(configurable via ``ADVISORY_AUDIT_DOCX_TEMPLATE_PATH``).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from django.conf import settings
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.cdp_builder.docx_template_engine import fill_docx_template, get_template_path

from .advisory_audit_checks import _profile_is_probation_advisee, build_header_checklist_context
from .advisory_audit_form_evidence import summarize_advising_session_evidence_for_samples
from .advisory_audit_sample_checks import effective_check_display, effective_checks_for_display, sample_row_remarks
from .advisory_audit_sampling import is_ojt_only_student, student_has_mixing_status
from .models import AdvisingStudentProfile, AdvisoryAuditAdvisorRow

USER_FACING_TEMPLATE_UNAVAILABLE = (
    "Advisory audit form template is not available yet. Please contact the system administrator."
)

CHECK_KEY_TO_COLUMN = {
    "A": "transcript",
    "B": "projection",
    "C": "advised",
    "D": "timetable",
    "E": "return",
    "F": "mapping",
    "G": "withdrawal",
}

SAMPLE_ROW_COUNT = 6

class AdvisoryAuditTemplateError(Exception):
    """Raised when the advisory audit DOCX template cannot be used."""

    def __init__(self, *, user_message: str, detail: str = ""):
        self.user_message = user_message
        self.detail = detail
        super().__init__(detail or user_message)


def get_advisory_audit_template_path() -> Path:
    relative = getattr(
        settings,
        "ADVISORY_AUDIT_DOCX_TEMPLATE_PATH",
        "media/advising_templates/UTAS_advisory_file_audit_placeholder_template.docx",
    )
    return get_template_path(relative, settings.BASE_DIR)


def ensure_advisory_audit_template_ready() -> Path:
    path = get_advisory_audit_template_path()
    if not path.is_file():
        raise AdvisoryAuditTemplateError(
            user_message=USER_FACING_TEMPLATE_UNAVAILABLE,
            detail=f"Template not found: {path}",
        )
    if path.suffix.lower() != ".docx":
        raise AdvisoryAuditTemplateError(
            user_message=USER_FACING_TEMPLATE_UNAVAILABLE,
            detail=f"Template is not a .docx file: {path}",
        )
    try:
        from docx import Document

        Document(str(path))
    except Exception as exc:
        raise AdvisoryAuditTemplateError(
            user_message=USER_FACING_TEMPLATE_UNAVAILABLE,
            detail=f"Template unreadable: {path} ({exc})",
        ) from exc
    return path


def _staff_display_name(user) -> str:
    if not user:
        return ""
    try:
        profile = user.staff_profile
        if profile.name:
            return profile.name.strip()
    except StaffProfile.DoesNotExist:
        pass
    return (user.get_full_name() or "").strip() or getattr(user, "username", "") or ""


def _parse_academic_year_semester(run) -> tuple[str, str]:
    label = (run.target_term_label or "").strip()
    year_match = re.search(r"(20\d{2})", label)
    academic_year = year_match.group(1) if year_match else ""
    semester = ""
    for token in ("Fall", "Spring", "Summer"):
        if token.lower() in label.lower():
            semester = token
            break
    if not semester and run.target_term_code:
        code = (run.target_term_code or "").strip()
        if code and code != "ANY":
            semester = code.title()
    return academic_year, semester


def _check_value(checks: dict, key: str, *, profile=None) -> str:
    return effective_check_display(key, checks.get(key), profile=profile).get("value", "")


def _row_no_column_marker(checks: dict) -> str:
    """Official template ``sN_no`` column: mark when any check value is No."""
    for key in CHECK_KEY_TO_COLUMN:
        if _check_value(checks, key).upper() == "NO":
            return "X"
    return ""


def _check_remarks(checks: dict, *, profile=None) -> str:
    row_extra = sample_row_remarks(checks)
    parts: list[str] = []
    if row_extra:
        parts.append(row_extra)
    for key in CHECK_KEY_TO_COLUMN:
        remark = effective_check_display(key, checks.get(key), profile=profile).get("remark", "")
        if remark:
            parts.append(remark)
    return "; ".join(parts)


def _empty_sample_row_context(index: int) -> dict[str, str]:
    prefix = f"s{index}_"
    ctx: dict[str, str] = {f"{prefix}student_id": "", f"{prefix}level": ""}
    for field in CHECK_KEY_TO_COLUMN.values():
        ctx[f"{prefix}{field}"] = ""
    ctx[f"{prefix}remarks"] = ""
    ctx[f"{prefix}no"] = ""
    return ctx


def _sample_row_context(sample, index: int) -> dict[str, str]:
    prefix = f"s{index}_"
    checks = sample.checks_json or {}
    profile = sample.profile
    display_checks = effective_checks_for_display(checks, profile=profile)
    ctx = {
        f"{prefix}student_id": (sample.student_id or "").strip(),
        f"{prefix}level": (sample.academic_level or "").strip(),
        f"{prefix}remarks": _check_remarks(checks, profile=profile),
    }
    for key, field in CHECK_KEY_TO_COLUMN.items():
        ctx[f"{prefix}{field}"] = display_checks.get(key, {}).get("value", "")
    ctx[f"{prefix}no"] = _row_no_column_marker(
        {k: {"value": display_checks[k]["value"]} for k in display_checks}
    )
    return ctx


def _advisor_pool_counts(advisor_id: int) -> dict[str, int]:
    profiles = list(
        AdvisingStudentProfile.objects.filter(advisor_id=advisor_id).only(
            "pk",
            "status_code",
            "is_on_probation",
            "probation_label",
        )
    )
    ojt = 0
    probation = 0
    mixing = 0
    for profile in profiles:
        code = (profile.status_code or "").strip().upper()
        if code == "OJT" or is_ojt_only_student(profile):
            ojt += 1
        if _profile_is_probation_advisee(profile):
            probation += 1
        if student_has_mixing_status(profile):
            mixing += 1
    return {
        "ojt_advisee_count": ojt,
        "probation_advisee_count": probation,
        "mixing_level_advisee_count": mixing,
    }


def artifact_file_bytes(artifact) -> bytes | None:
    if not artifact or not getattr(artifact, "file", None):
        return None
    artifact.file.open("rb")
    try:
        return artifact.file.read()
    finally:
        artifact.file.close()


def build_advisory_audit_docx_context(
    advisor_row: AdvisoryAuditAdvisorRow,
    *,
    auditor_user,
    signed: bool = False,
) -> dict[str, Any]:
    """
    Build placeholder context for one advisor row (six fixed sample slots).
    """
    run = advisor_row.run
    advisor = advisor_row.advisor
    academic_year, semester = _parse_academic_year_semester(run)
    scope = run.scope_json or {}
    unit = (run.scope_unit or scope.get("label") or scope.get("target_unit") or "").strip()
    counts = _advisor_pool_counts(advisor_row.advisor_id)

    ctx: dict[str, Any] = {
        "academic_year": academic_year,
        "semester": semester,
        "unit": unit,
        "advisor_name": _staff_display_name(advisor),
        "audit_date": timezone.localdate(run.created_at).strftime("%d %B %Y"),
        "total_advisees": str(advisor_row.advisee_count),
        "audit_sample_count": str(advisor_row.sample_size),
        "ojt_advisee_count": str(counts["ojt_advisee_count"]),
        "probation_advisee_count": str(counts["probation_advisee_count"]),
        "mixing_level_advisee_count": str(counts["mixing_level_advisee_count"]),
        "meeting_records_status": summarize_advising_session_evidence_for_samples(advisor_row),
        "auditor_comments": (advisor_row.final_auditor_comments or "").strip(),
        "auditee_name": _staff_display_name(advisor),
        "auditee_signature": "",
        "auditee_signature_date": (
            timezone.localdate(advisor_row.advisor_signed_at).strftime("%d %B %Y")
            if signed and advisor_row.advisor_signed_at
            else ""
        ),
        "auditor_name": _staff_display_name(auditor_user or run.created_by),
        "auditor_signature": "",
        "auditor_signature_date": "",
        **build_header_checklist_context(advisor_row),
    }

    samples = list(advisor_row.sample_rows.all()[:SAMPLE_ROW_COUNT])
    for idx in range(1, SAMPLE_ROW_COUNT + 1):
        if idx <= len(samples):
            ctx.update(_sample_row_context(samples[idx - 1], idx))
        else:
            ctx.update(_empty_sample_row_context(idx))
    return ctx


def build_advisory_audit_docx_filename(advisor_row: AdvisoryAuditAdvisorRow, *, signed: bool = False) -> str:
    advisor = advisor_row.advisor
    slug = (getattr(advisor, "username", None) or "advisor").replace(" ", "_")
    suffix = "_signed" if signed else ""
    return f"advisory_audit_run_{advisor_row.run_id}_{slug}{suffix}.docx"


def build_advisory_audit_docx_images(advisor_row: AdvisoryAuditAdvisorRow, *, signed: bool = False) -> dict[str, bytes]:
    if not signed or not advisor_row.advisor_signature_artifact_id:
        return {}
    data = artifact_file_bytes(advisor_row.advisor_signature_artifact)
    if not data:
        return {}
    return {"auditee_signature": data}


def build_advisory_audit_docx_bytes(
    advisor_row: AdvisoryAuditAdvisorRow,
    *,
    auditor_user,
    signed: bool = False,
) -> bytes:
    template_path = ensure_advisory_audit_template_ready()
    context = build_advisory_audit_docx_context(advisor_row, auditor_user=auditor_user, signed=signed)
    images = build_advisory_audit_docx_images(advisor_row, signed=signed)
    return fill_docx_template(template_path, context, images=images or None)
