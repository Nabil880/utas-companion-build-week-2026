"""COURSE-WORKSPACE-H2C-A-C — Student E-learning Verification services (cf13/14/15).

Students verify actual e-learning / MS Teams usage through a tokenized public form.
Each of three Yes/No questions is evaluated independently against a response
threshold. Lecturers/coordinators only ever see aggregate results.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import date, timedelta

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.utils import timezone

from apps.accounts.role_policy import has_staff_profile
from apps.accounts.role_resolution import get_effective_role_key
from apps.course_workspace.course_delivery_followup_services import get_schedule
from apps.course_workspace.course_file_audit_constants import (
    SYSTEM_AVAILABLE,
    SYSTEM_NOT_OK,
    SYSTEM_PENDING,
)
from apps.course_workspace.elearning_verification_constants import (
    AUDIT_ELEARNING_VERIFICATION_CLOSED,
    AUDIT_ELEARNING_VERIFICATION_CREATED,
    AUDIT_ELEARNING_VERIFICATION_OPENED,
    ITEM_QUESTION_MAP,
    MIN_UNIQUE_RESPONSES,
    WEEK10_OFFSET_WEEKS,
    YES_THRESHOLD_PERCENT,
)
from apps.course_workspace.models import (
    CourseElearningVerification,
    CourseElearningVerificationResponse,
    CourseOffering,
)
from apps.course_workspace.scoping import (
    offering_matches_manage_scope,
    resolve_workspace_manage_scope,
)
from apps.workflows.audit_log import AuditScopeSnapshot, create_audit_log


class ElearningVerificationError(Exception):
    """Domain error for Student E-learning Verification operations."""


_MANAGE_ROLES = {"PROGRAM_COORDINATOR", "HOU", "HOD"}


# --- Week 10 timing ------------------------------------------------------


def week10_open_date(course_offering: CourseOffering) -> date | None:
    schedule = get_schedule(course_offering)
    if schedule is None:
        return None
    return schedule.week1_start_date + timedelta(weeks=WEEK10_OFFSET_WEEKS)


@dataclass(frozen=True)
class Week10State:
    is_open: bool
    reason: str  # empty when open
    open_date: date | None


def is_elearning_verification_open_for_week10(course_offering: CourseOffering) -> Week10State:
    open_date = week10_open_date(course_offering)
    if open_date is None:
        return Week10State(False, "Requires Week 1 setup", None)
    if timezone.localdate() >= open_date:
        return Week10State(True, "", open_date)
    return Week10State(False, f"Opens on {open_date.isoformat()}", open_date)


# --- Access -------------------------------------------------------------


def _is_owner(user: AbstractBaseUser, staff_profile_id: int) -> bool:
    return has_staff_profile(user) and user.staff_profile.pk == staff_profile_id


def _has_manage_scope(user: AbstractBaseUser, offering: CourseOffering) -> bool:
    if not has_staff_profile(user):
        return False
    if get_effective_role_key(user) not in _MANAGE_ROLES:
        return False
    return offering_matches_manage_scope(offering, resolve_workspace_manage_scope(user))


def user_can_manage_offering_verification(
    user: AbstractBaseUser | None,
    offering: CourseOffering,
    staff_profile,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if staff_profile is not None and _is_owner(user, staff_profile.pk):
        return True
    return _has_manage_scope(user, offering)


def user_can_view_elearning_verification(
    user: AbstractBaseUser | None,
    verification: CourseElearningVerification,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if _is_owner(user, verification.staff_profile_id):
        return True
    return _has_manage_scope(user, verification.course_offering)


def user_can_manage_elearning_verification(
    user: AbstractBaseUser | None,
    verification: CourseElearningVerification,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if _is_owner(user, verification.staff_profile_id):
        return True
    return _has_manage_scope(user, verification.course_offering)


def user_can_view_raw_responses(
    user: AbstractBaseUser | None,
    verification: CourseElearningVerification,
) -> bool:
    """Raw student IDs / individual answers are restricted (superuser; admin site)."""
    return bool(user and getattr(user, "is_superuser", False))


# --- Lifecycle ----------------------------------------------------------


def get_verification(offering: CourseOffering, staff_profile) -> CourseElearningVerification | None:
    if staff_profile is None:
        return None
    return (
        CourseElearningVerification.objects.filter(
            course_offering=offering, staff_profile=staff_profile
        )
        .select_related("course", "term", "course_offering", "staff_profile")
        .first()
    )


def get_verification_by_token(token: str) -> CourseElearningVerification | None:
    if not token or not str(token).strip():
        return None
    return (
        CourseElearningVerification.objects.filter(token=str(token).strip())
        .select_related("course", "term", "course_offering", "staff_profile")
        .first()
    )


def _scope(verification: CourseElearningVerification) -> AuditScopeSnapshot:
    return AuditScopeSnapshot(
        branch=(verification.branch or "").strip(),
        unit=(verification.unit or "").strip(),
        department="",
        course_code=(verification.course.code if verification.course_id else "").strip(),
        specialization=(verification.specialization or "").strip(),
    )


@transaction.atomic
def get_or_create_elearning_verification(
    user: AbstractBaseUser,
    course_offering: CourseOffering,
    staff_profile,
) -> tuple[CourseElearningVerification, bool]:
    existing = get_verification(course_offering, staff_profile)
    if existing is not None:
        return existing, False
    if not user_can_manage_offering_verification(user, course_offering, staff_profile):
        raise ElearningVerificationError(
            "You cannot create a verification for this course."
        )
    verification = CourseElearningVerification.objects.create(
        course_offering=course_offering,
        staff_profile=staff_profile,
        term=course_offering.term,
        course=course_offering.course,
        branch=course_offering.branch,
        unit=course_offering.unit or "",
        specialization=course_offering.specialization or "",
        token=secrets.token_urlsafe(24),
        status=CourseElearningVerification.Status.OPEN,
        opened_at=timezone.now(),
        created_by=user if getattr(user, "is_authenticated", False) else None,
    )
    create_audit_log(
        user,
        AUDIT_ELEARNING_VERIFICATION_CREATED,
        "CourseElearningVerification",
        verification.pk,
        after={
            "course_offering_id": course_offering.pk,
            "staff_profile_id": staff_profile.pk if staff_profile else None,
            "status": verification.status,
        },
        scope=_scope(verification),
    )
    return verification, True


@transaction.atomic
def open_elearning_verification(user, verification: CourseElearningVerification):
    if not user_can_manage_elearning_verification(user, verification):
        raise ElearningVerificationError("You cannot manage this verification.")
    if verification.status == CourseElearningVerification.Status.OPEN:
        return verification
    verification.status = CourseElearningVerification.Status.OPEN
    verification.opened_at = verification.opened_at or timezone.now()
    verification.closed_at = None
    verification.save(update_fields=["status", "opened_at", "closed_at", "updated_at"])
    create_audit_log(
        user,
        AUDIT_ELEARNING_VERIFICATION_OPENED,
        "CourseElearningVerification",
        verification.pk,
        after={"status": verification.status},
        scope=_scope(verification),
    )
    return verification


@transaction.atomic
def close_elearning_verification(user, verification: CourseElearningVerification):
    if not user_can_manage_elearning_verification(user, verification):
        raise ElearningVerificationError("You cannot manage this verification.")
    if verification.status == CourseElearningVerification.Status.CLOSED:
        return verification
    verification.status = CourseElearningVerification.Status.CLOSED
    verification.closed_at = timezone.now()
    verification.save(update_fields=["status", "closed_at", "updated_at"])
    create_audit_log(
        user,
        AUDIT_ELEARNING_VERIFICATION_CLOSED,
        "CourseElearningVerification",
        verification.pk,
        after={"status": verification.status},
        scope=_scope(verification),
    )
    return verification


# --- Student response (no central audit; privacy) -----------------------


@transaction.atomic
def submit_student_elearning_response(
    token: str,
    student_id: str,
    section_number,
    answers: dict,
    comment: str = "",
    *,
    allow_before_week10: bool = False,
) -> CourseElearningVerificationResponse:
    verification = get_verification_by_token(token)
    if verification is None:
        raise ElearningVerificationError("This verification link is invalid.")
    if verification.status == CourseElearningVerification.Status.CLOSED:
        raise ElearningVerificationError("This verification is closed.")
    if not allow_before_week10:
        if not is_elearning_verification_open_for_week10(
            verification.course_offering
        ).is_open:
            raise ElearningVerificationError(
                "Student verification opens in Week 10."
            )

    student_id = (student_id or "").strip()
    if not student_id:
        raise ElearningVerificationError("Student ID is required.")
    try:
        section_int = int(section_number)
    except (TypeError, ValueError):
        section_int = 0
    if section_int <= 0:
        raise ElearningVerificationError("A valid section number is required.")

    q1 = answers.get("q1")
    q2 = answers.get("q2")
    q3 = answers.get("q3")
    if q1 is None or q2 is None or q3 is None:
        raise ElearningVerificationError("Please answer all three questions.")

    response, _created = CourseElearningVerificationResponse.objects.update_or_create(
        verification=verification,
        student_id=student_id,
        defaults={
            "section_number": section_int,
            "q1_uses_platform": bool(q1),
            "q2_materials_available": bool(q2),
            "q3_marks_shared": bool(q3),
            "comment": (comment or "").strip(),
        },
    )
    return response


# --- Aggregation --------------------------------------------------------


def _question_status(n: int, yes_count: int) -> tuple[int, str]:
    percent = round(100 * yes_count / n) if n else 0
    if n < MIN_UNIQUE_RESPONSES:
        return percent, SYSTEM_PENDING
    if percent >= YES_THRESHOLD_PERCENT:
        return percent, SYSTEM_AVAILABLE
    return percent, SYSTEM_NOT_OK


def summarize_elearning_verification(verification: CourseElearningVerification) -> dict:
    responses = list(verification.responses.all())
    n = len(responses)
    q1_yes = sum(1 for r in responses if r.q1_uses_platform)
    q2_yes = sum(1 for r in responses if r.q2_materials_available)
    q3_yes = sum(1 for r in responses if r.q3_marks_shared)
    q1_pct, q1_status = _question_status(n, q1_yes)
    q2_pct, q2_status = _question_status(n, q2_yes)
    q3_pct, q3_status = _question_status(n, q3_yes)
    return {
        "unique_response_count": n,
        "meets_minimum": n >= MIN_UNIQUE_RESPONSES,
        "q1_yes_count": q1_yes,
        "q1_yes_percent": q1_pct,
        "q1_status": q1_status,
        "q1_threshold_met": q1_status == SYSTEM_AVAILABLE,
        "q2_yes_count": q2_yes,
        "q2_yes_percent": q2_pct,
        "q2_status": q2_status,
        "q2_threshold_met": q2_status == SYSTEM_AVAILABLE,
        "q3_yes_count": q3_yes,
        "q3_yes_percent": q3_pct,
        "q3_status": q3_status,
        "q3_threshold_met": q3_status == SYSTEM_AVAILABLE,
    }


# --- Readiness (cf13/cf14/cf15) -----------------------------------------


def get_elearning_readiness_for_offering(
    course_offering: CourseOffering,
    staff_profile,
) -> dict[str, dict]:
    """Return {cf13,cf14,cf15} -> {system_status, source_label, remarks, source_object}."""
    verification = get_verification(course_offering, staff_profile)
    week10 = is_elearning_verification_open_for_week10(course_offering)
    summary = (
        summarize_elearning_verification(verification)
        if verification is not None
        else None
    )
    n = summary["unique_response_count"] if summary else 0

    rows: dict[str, dict] = {}
    for item_key, qkey in ITEM_QUESTION_MAP.items():
        if summary is not None and n >= MIN_UNIQUE_RESPONSES:
            status = summary[f"{qkey}_status"]
            percent = summary[f"{qkey}_yes_percent"]
            source = f"Student verification: {percent}% Yes."
            remarks = "" if status == SYSTEM_AVAILABLE else source
        else:
            # Week 10 timing (if any) is surfaced in the Action column, not here.
            status = SYSTEM_PENDING
            source = f"Student verification: {n}/{MIN_UNIQUE_RESPONSES} responses."
            remarks = week10.reason if not week10.is_open else source
        rows[item_key] = {
            "system_status": status,
            "source_label": source,
            "remarks": remarks,
            "source_object": verification,
        }
    return rows
