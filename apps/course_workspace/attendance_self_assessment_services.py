"""COURSE-WORKSPACE-H2C-A-D — Attendance staff self-assessment services (cf04–cf08).

Staff self-declare attendance-related evidence. This is NOT QA verification; final
verification is deferred to the Course File Audit QA Review UI (H2C-B).
"""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.utils import timezone

from apps.accounts.role_policy import has_staff_profile
from apps.accounts.role_resolution import get_effective_role_key
from apps.course_workspace.course_file_audit_constants import (
    ADAPTER_ATTENDANCE_SELF_ASSESSMENT,
    ATTENDANCE_BLANK,
    ATTENDANCE_ITEM_FIELDS,
    ATTENDANCE_NA,
    ATTENDANCE_NA_ITEM_KEYS,
    ATTENDANCE_NO,
    ATTENDANCE_YES,
    AUDIT_ATTENDANCE_SELF_ASSESSMENT_CREATED,
    AUDIT_ATTENDANCE_SELF_ASSESSMENT_UPDATED,
    SYSTEM_AVAILABLE,
    SYSTEM_NOT_APPLICABLE,
    SYSTEM_NOT_OK,
    SYSTEM_PENDING,
)
from apps.course_workspace.models import CourseAttendanceSelfAssessment, CourseOffering
from apps.course_workspace.scoping import (
    offering_matches_manage_scope,
    resolve_workspace_manage_scope,
)
from apps.workflows.audit_log import AuditScopeSnapshot, create_audit_log


class AttendanceSelfAssessmentError(Exception):
    """Domain error for attendance self-assessment operations."""


_VIEW_MANAGE_ROLES = {"PROGRAM_COORDINATOR", "HOU", "HOD"}

_ALLOWED_VALUES = {ATTENDANCE_BLANK, ATTENDANCE_YES, ATTENDANCE_NO}
_ALLOWED_VALUES_NA = {ATTENDANCE_BLANK, ATTENDANCE_YES, ATTENDANCE_NO, ATTENDANCE_NA}


def _is_owner(user: AbstractBaseUser, staff_profile_id: int) -> bool:
    return has_staff_profile(user) and user.staff_profile.pk == staff_profile_id


def _has_view_scope(user: AbstractBaseUser, offering: CourseOffering) -> bool:
    if not has_staff_profile(user):
        return False
    if get_effective_role_key(user) not in _VIEW_MANAGE_ROLES:
        return False
    return offering_matches_manage_scope(offering, resolve_workspace_manage_scope(user))


def allowed_values_for_item(item_key: str) -> set[str]:
    return set(_ALLOWED_VALUES_NA if item_key in ATTENDANCE_NA_ITEM_KEYS else _ALLOWED_VALUES)


# --- Access -------------------------------------------------------------


def user_can_view_attendance_self_assessment(user, assessment) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if _is_owner(user, assessment.staff_profile_id):
        return True
    return _has_view_scope(user, assessment.course_offering)


def user_can_edit_attendance_self_assessment(user, assessment) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    # Only the owner staff edits their own self-assessment (PC/HoU/QA verify later).
    return _is_owner(user, assessment.staff_profile_id)


def user_can_self_assess_offering(user, offering: CourseOffering, staff_profile) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return staff_profile is not None and _is_owner(user, staff_profile.pk)


# --- Persistence --------------------------------------------------------


def get_attendance_self_assessment(offering: CourseOffering, staff_profile):
    if staff_profile is None:
        return None
    return (
        CourseAttendanceSelfAssessment.objects.filter(
            course_offering=offering, staff_profile=staff_profile
        )
        .select_related("course", "term", "course_offering", "staff_profile")
        .first()
    )


def _scope(assessment) -> AuditScopeSnapshot:
    return AuditScopeSnapshot(
        branch=(assessment.branch or "").strip(),
        unit=(assessment.unit or "").strip(),
        department="",
        course_code=(assessment.course.code if assessment.course_id else "").strip(),
        specialization=(assessment.specialization or "").strip(),
    )


@transaction.atomic
def get_or_create_attendance_self_assessment(
    user: AbstractBaseUser,
    course_offering: CourseOffering,
    staff_profile,
) -> tuple[CourseAttendanceSelfAssessment, bool]:
    existing = get_attendance_self_assessment(course_offering, staff_profile)
    if existing is not None:
        return existing, False
    if not user_can_self_assess_offering(user, course_offering, staff_profile):
        raise AttendanceSelfAssessmentError(
            "You cannot create an attendance self-assessment for this course."
        )
    assessment = CourseAttendanceSelfAssessment.objects.create(
        course_offering=course_offering,
        staff_profile=staff_profile,
        term=course_offering.term,
        course=course_offering.course,
        branch=course_offering.branch,
        unit=course_offering.unit or "",
        specialization=course_offering.specialization or "",
        created_by=user if getattr(user, "is_authenticated", False) else None,
    )
    create_audit_log(
        user,
        AUDIT_ATTENDANCE_SELF_ASSESSMENT_CREATED,
        "CourseAttendanceSelfAssessment",
        assessment.pk,
        after={
            "course_offering_id": course_offering.pk,
            "staff_profile_id": staff_profile.pk if staff_profile else None,
        },
        scope=_scope(assessment),
    )
    return assessment, True


@transaction.atomic
def update_attendance_self_assessment(
    user: AbstractBaseUser,
    assessment: CourseAttendanceSelfAssessment,
    values: dict,
) -> CourseAttendanceSelfAssessment:
    if not user_can_edit_attendance_self_assessment(user, assessment):
        raise AttendanceSelfAssessmentError(
            "You cannot edit this attendance self-assessment."
        )
    update_fields = []
    for item_key, field_name in ATTENDANCE_ITEM_FIELDS.items():
        if field_name not in values:
            continue
        raw = (values.get(field_name) or ATTENDANCE_BLANK)
        raw = str(raw).strip().upper() or ATTENDANCE_BLANK
        if raw not in allowed_values_for_item(item_key):
            raise AttendanceSelfAssessmentError(
                f"Invalid value for {item_key}: {raw}."
            )
        setattr(assessment, field_name, raw)
        update_fields.append(field_name)

    if "remarks" in values:
        assessment.remarks = (values.get("remarks") or "").strip()
        update_fields.append("remarks")

    if not update_fields:
        return assessment

    assessment.submitted_at = timezone.now()
    update_fields += ["submitted_at", "updated_at"]
    assessment.save(update_fields=update_fields)
    create_audit_log(
        user,
        AUDIT_ATTENDANCE_SELF_ASSESSMENT_UPDATED,
        "CourseAttendanceSelfAssessment",
        assessment.pk,
        after={f: getattr(assessment, f) for f in ATTENDANCE_ITEM_FIELDS.values()},
        scope=_scope(assessment),
    )
    return assessment


# --- Readiness (cf04–cf08) ----------------------------------------------


def _readiness_for_value(item_key: str, value: str) -> dict:
    value = (value or ATTENDANCE_BLANK).upper()
    if value == ATTENDANCE_YES:
        return {
            "system_status": SYSTEM_AVAILABLE,
            "source_label": "Staff self-assessment: Yes",
            "remarks": "",
        }
    if value == ATTENDANCE_NO:
        return {
            "system_status": SYSTEM_NOT_OK,
            "source_label": "Staff self-assessment: No",
            "remarks": "Staff self-assessment: No",
        }
    if value == ATTENDANCE_NA and item_key in ATTENDANCE_NA_ITEM_KEYS:
        return {
            "system_status": SYSTEM_NOT_APPLICABLE,
            "source_label": "Staff self-assessment: N/A",
            "remarks": "Not applicable for this course.",
        }
    return {
        "system_status": SYSTEM_PENDING,
        "source_label": "Staff self-assessment: pending",
        "remarks": "Awaiting staff self-assessment (not QA-verified).",
    }


def get_attendance_readiness_for_offering(
    course_offering: CourseOffering,
    staff_profile,
) -> dict[str, dict]:
    """Return {cf04..cf08} -> {system_status, source_label, remarks, source_object}."""
    assessment = get_attendance_self_assessment(course_offering, staff_profile)
    rows: dict[str, dict] = {}
    for item_key, field_name in ATTENDANCE_ITEM_FIELDS.items():
        value = getattr(assessment, field_name, ATTENDANCE_BLANK) if assessment else ATTENDANCE_BLANK
        info = _readiness_for_value(item_key, value)
        info["source_object"] = assessment
        info["current_value"] = (value or ATTENDANCE_BLANK).upper()
        info["adapter"] = ADAPTER_ATTENDANCE_SELF_ASSESSMENT
        rows[item_key] = info
    return rows
