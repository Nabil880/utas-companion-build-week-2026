"""Course workspace offering and staff-assignment services."""

from __future__ import annotations

from datetime import date

from django.contrib.auth.models import AbstractBaseUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Prefetch, QuerySet
from django.utils import timezone

from apps.accounts.committee_branch_scope import normalize_branch_value
from apps.accounts.models import StaffProfile
from apps.accounts.role_policy import has_staff_profile
from apps.accounts.utas_branches import branch_from_config_value
from apps.catalog.models import AcademicTermSequence, Course
from apps.course_workspace.models import CourseOffering, CourseStaffAssignment
from apps.course_workspace.scoping import (
    filter_offerings_for_manage_scope,
    list_assignable_courses_queryset,
    list_assignable_staff_queryset,
    offering_matches_manage_scope,
    resolve_workspace_manage_scope,
    staff_matches_offering_branch,
    staff_profile_in_manage_scope,
    user_has_workspace_manage_scope,
    user_is_assigned_to_offering,
)
from apps.workflows.audit_log import AuditScopeSnapshot, create_audit_log


def _audit_scope_for_offering(offering: CourseOffering) -> AuditScopeSnapshot:
    return AuditScopeSnapshot(
        branch=normalize_branch_value(offering.branch) or (offering.branch or ""),
        unit=(offering.unit or "").strip(),
        department=(offering.department or "").strip(),
        course_code=(offering.course.code if offering.course_id else "").strip(),
        specialization=(offering.specialization or "").strip(),
    )


def _offering_audit_payload(offering: CourseOffering) -> dict:
    return {
        "offering_id": offering.pk,
        "course_id": offering.course_id,
        "course_code": offering.course.code if offering.course_id else "",
        "term_id": offering.term_id,
        "term_label": offering.term.term_label if offering.term_id else "",
        "branch": offering.branch,
        "unit": offering.unit,
        "department": offering.department,
        "specialization": offering.specialization,
        "status": offering.status,
    }


def _assignment_audit_payload(assignment: CourseStaffAssignment) -> dict:
    return {
        "assignment_id": assignment.pk,
        "offering_id": assignment.offering_id,
        "staff_profile_id": assignment.staff_profile_id,
        "staff_user_id": assignment.staff_profile.user_id if assignment.staff_profile_id else None,
        "staff_name": assignment.staff_profile.name if assignment.staff_profile_id else "",
        "role": assignment.role,
        "is_active": assignment.is_active,
        "note": assignment.note,
    }


CURRENT_TERM_NOT_CONFIGURED = (
    "No active academic term is configured. "
    "Please contact the system administrator before assigning course coordinators."
)


def resolve_current_term(*, today: date | None = None) -> AcademicTermSequence | None:
    """
    Resolve the institutional current term for Course Workspace.

    Reuses the same AcademicTermSequence resolver as FYP / Invigilation:
    1. active term whose start/end window contains today (Fall/Spring)
    2. optional ``FYP_CURRENT_SEMESTER_NUMBER`` support pointer
    3. institutional calendar month rule → unique (term_code, year) row

    Never falls back to “highest semester_number” (which could select a
    far-future seeded term such as 2036 Fall).
    """
    row, _meta = resolve_current_term_result(today=today)
    return row


def resolve_current_term_result(
    *, today: date | None = None
) -> tuple[AcademicTermSequence | None, str]:
    """
    Return ``(term, error_message)``.

    On success ``error_message`` is empty. On failure ``term`` is None and
    ``error_message`` is staff-facing.
    """
    from apps.final_year_projects.term_resolution import resolve_current_academic_term_row

    today = today or timezone.localdate()
    row, meta = resolve_current_academic_term_row(today=today)
    if row is not None:
        return row, ""
    return None, CURRENT_TERM_NOT_CONFIGURED


def user_can_manage_course_offering(
    user: AbstractBaseUser | None,
    offering: CourseOffering,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if offering.status == CourseOffering.Status.ARCHIVED:
        return False
    scope = resolve_workspace_manage_scope(user)
    return offering_matches_manage_scope(offering, scope)


def user_can_view_course_offering(
    user: AbstractBaseUser | None,
    offering: CourseOffering,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if user_can_manage_course_offering(user, offering):
        return True
    return user_is_assigned_to_offering(user, offering)


def list_assignable_courses_for_user(user: AbstractBaseUser | None) -> QuerySet[Course]:
    return list_assignable_courses_queryset(user)


def list_assignable_staff_for_user(user: AbstractBaseUser | None) -> QuerySet[StaffProfile]:
    return list_assignable_staff_queryset(user)


def list_offerings_for_user(user: AbstractBaseUser | None) -> QuerySet[CourseOffering]:
    """
    Offerings the user may see: managed scope (PC/HoU/HoD/superuser) union
    active staff assignments. Branch isolation preserved via scope filters.
    """
    base = CourseOffering.objects.select_related(
        "course",
        "term",
        "created_by",
    ).prefetch_related(
        Prefetch(
            "staff_assignments",
            queryset=CourseStaffAssignment.objects.filter(is_active=True).select_related(
                "staff_profile",
                "staff_profile__user",
            ),
        )
    )
    if not user or not getattr(user, "is_authenticated", False):
        return base.none()
    if getattr(user, "is_superuser", False):
        return base.order_by("-term__semester_number", "course__code")

    ids: set[int] = set()
    scope = resolve_workspace_manage_scope(user)
    if scope.scope_type != "NONE":
        managed = filter_offerings_for_manage_scope(base.all(), scope)
        ids.update(managed.values_list("pk", flat=True))

    if has_staff_profile(user):
        assigned = base.filter(
            staff_assignments__staff_profile=user.staff_profile,
            staff_assignments__is_active=True,
        )
        ids.update(assigned.values_list("pk", flat=True))

    if not ids:
        return base.none()
    return base.filter(pk__in=ids).order_by("-term__semester_number", "course__code")


def get_current_term_offerings_for_staff(user: AbstractBaseUser | None) -> QuerySet[CourseOffering]:
    term = resolve_current_term()
    qs = list_offerings_for_user(user).filter(status=CourseOffering.Status.ACTIVE)
    if term is None:
        return qs.none()
    return qs.filter(term=term)


def user_can_assign_course_coordinators(user: AbstractBaseUser | None) -> bool:
    """Whether the user may open the Assign Course Coordinators UI."""
    return user_has_workspace_manage_scope(user)


def list_managed_active_coordinator_assignments(
    user: AbstractBaseUser | None,
    *,
    term: AcademicTermSequence | None = None,
) -> QuerySet[CourseStaffAssignment]:
    """
    Active COORDINATOR assignments on ACTIVE offerings in the user's manage scope.

    Defaults to the current institutional term when ``term`` is omitted.
    """
    if not user_can_assign_course_coordinators(user):
        return CourseStaffAssignment.objects.none()
    scope = resolve_workspace_manage_scope(user)
    offerings = CourseOffering.objects.filter(status=CourseOffering.Status.ACTIVE)
    if term is None:
        term = resolve_current_term()
    if term is not None:
        offerings = offerings.filter(term=term)
    offerings = filter_offerings_for_manage_scope(offerings, scope)
    return (
        CourseStaffAssignment.objects.filter(
            offering__in=offerings,
            role=CourseStaffAssignment.Role.COORDINATOR,
            is_active=True,
        )
        .select_related(
            "offering",
            "offering__course",
            "offering__term",
            "staff_profile",
            "staff_profile__user",
            "assigned_by",
        )
        .order_by("offering__course__code")
    )


def _normalize_org_fields(
    *,
    course: Course,
    branch: str,
    unit: str | None,
    department: str | None,
    specialization: str | None,
) -> dict[str, str]:
    branch_norm = branch_from_config_value(branch) or normalize_branch_value(branch)
    if not branch_norm:
        raise ValidationError("A valid UTAS branch is required for a course offering.")
    return {
        "branch": branch_norm,
        "unit": (unit if unit is not None else course.unit or "").strip(),
        "department": (department if department is not None else course.department or "").strip(),
        "specialization": (
            specialization if specialization is not None else course.specialization or ""
        ).strip(),
    }


@transaction.atomic
def create_or_get_course_offering(
    *,
    actor: AbstractBaseUser,
    course: Course,
    term: AcademicTermSequence,
    branch: str | None = None,
    unit: str | None = None,
    department: str | None = None,
    specialization: str | None = None,
) -> tuple[CourseOffering, bool]:
    """
    Create or fetch a CourseOffering in scope.

    Returns (offering, created).
    """
    if not actor or not getattr(actor, "is_authenticated", False):
        raise PermissionDenied("Authentication required.")
    if not getattr(actor, "is_superuser", False) and not user_has_workspace_manage_scope(actor):
        raise PermissionDenied("You do not have permission to manage course offerings.")

    org = _normalize_org_fields(
        course=course,
        branch=branch if branch is not None else (course.branch or ""),
        unit=unit,
        department=department,
        specialization=specialization,
    )

    from apps.course_workspace.archive_services import (
        ARCHIVED_SCOPE_MESSAGE,
        term_scope_is_archived,
    )

    if term_scope_is_archived(term=term, branch=org["branch"], unit=org["unit"]):
        raise ValidationError(ARCHIVED_SCOPE_MESSAGE)

    existing = CourseOffering.objects.filter(
        course=course,
        term=term,
        branch=org["branch"],
        unit=org["unit"],
        specialization=org["specialization"],
    ).first()
    if existing is not None:
        if not user_can_manage_course_offering(actor, existing):
            raise PermissionDenied("You do not have permission to manage this course offering.")
        return existing, False

    # Provisional offering for scope check before save.
    provisional = CourseOffering(
        course=course,
        term=term,
        branch=org["branch"],
        unit=org["unit"],
        department=org["department"],
        specialization=org["specialization"],
        status=CourseOffering.Status.ACTIVE,
        created_by=actor,
    )
    if not user_can_manage_course_offering(actor, provisional):
        raise PermissionDenied("Course offering is outside your management scope.")

    # Course must be assignable for non-superusers.
    if not getattr(actor, "is_superuser", False):
        if not list_assignable_courses_for_user(actor).filter(pk=course.pk).exists():
            raise PermissionDenied("Course is outside your management scope.")

    offering = CourseOffering.objects.create(
        course=course,
        term=term,
        branch=org["branch"],
        unit=org["unit"],
        department=org["department"],
        specialization=org["specialization"],
        status=CourseOffering.Status.ACTIVE,
        created_by=actor,
    )
    create_audit_log(
        actor,
        "COURSE_OFFERING_CREATED",
        "CourseOffering",
        offering.pk,
        before=None,
        after=_offering_audit_payload(offering),
        scope=_audit_scope_for_offering(offering),
    )
    return offering, True


def _assert_can_assign(
    *,
    actor: AbstractBaseUser,
    offering: CourseOffering,
    staff_profile: StaffProfile,
) -> None:
    if not user_can_manage_course_offering(actor, offering):
        raise PermissionDenied("You do not have permission to manage this course offering.")
    if not staff_matches_offering_branch(staff_profile, offering):
        raise ValidationError("Staff must belong to the same branch as the course offering.")
    if not getattr(actor, "is_superuser", False):
        scope = resolve_workspace_manage_scope(actor)
        if not staff_profile_in_manage_scope(staff_profile, scope):
            raise PermissionDenied("Staff is outside your management scope.")


@transaction.atomic
def assign_course_staff(
    *,
    actor: AbstractBaseUser,
    offering: CourseOffering,
    staff_profile: StaffProfile,
    role: str,
    note: str = "",
) -> CourseStaffAssignment:
    role = (role or "").strip().upper()
    if role not in CourseStaffAssignment.Role.values:
        raise ValidationError("Invalid course staff role.")
    if offering.status != CourseOffering.Status.ACTIVE:
        raise ValidationError("Staff can only be assigned on active course offerings.")

    _assert_can_assign(actor=actor, offering=offering, staff_profile=staff_profile)

    if role == CourseStaffAssignment.Role.COORDINATOR:
        return change_course_coordinator(
            actor=actor,
            offering=offering,
            staff_profile=staff_profile,
            note=note,
        )

    existing = (
        CourseStaffAssignment.objects.select_for_update()
        .filter(
            offering=offering,
            staff_profile=staff_profile,
            role=role,
            is_active=True,
        )
        .first()
    )
    if existing is not None:
        if note and existing.note != note:
            before = _assignment_audit_payload(existing)
            existing.note = note
            existing.save(update_fields=["note"])
            create_audit_log(
                actor,
                "COURSE_OFFERING_STAFF_ASSIGNED",
                "CourseStaffAssignment",
                existing.pk,
                before=before,
                after=_assignment_audit_payload(existing),
                scope=_audit_scope_for_offering(offering),
            )
        return existing

    assignment = CourseStaffAssignment.objects.create(
        offering=offering,
        staff_profile=staff_profile,
        role=role,
        assigned_by=actor,
        is_active=True,
        note=(note or "").strip(),
    )
    create_audit_log(
        actor,
        "COURSE_OFFERING_STAFF_ASSIGNED",
        "CourseStaffAssignment",
        assignment.pk,
        before=None,
        after=_assignment_audit_payload(assignment),
        scope=_audit_scope_for_offering(offering),
    )
    return assignment


@transaction.atomic
def change_course_coordinator(
    *,
    actor: AbstractBaseUser,
    offering: CourseOffering,
    staff_profile: StaffProfile,
    note: str = "",
) -> CourseStaffAssignment:
    if offering.status != CourseOffering.Status.ACTIVE:
        raise ValidationError("Coordinator can only be assigned on active course offerings.")
    _assert_can_assign(actor=actor, offering=offering, staff_profile=staff_profile)

    current = (
        CourseStaffAssignment.objects.select_for_update()
        .filter(
            offering=offering,
            role=CourseStaffAssignment.Role.COORDINATOR,
            is_active=True,
        )
        .select_related("staff_profile")
        .first()
    )
    if current is not None and current.staff_profile_id == staff_profile.pk:
        if note and current.note != note:
            before = _assignment_audit_payload(current)
            current.note = note
            current.save(update_fields=["note"])
            create_audit_log(
                actor,
                "COURSE_OFFERING_COORDINATOR_ASSIGNED",
                "CourseStaffAssignment",
                current.pk,
                before=before,
                after=_assignment_audit_payload(current),
                scope=_audit_scope_for_offering(offering),
            )
        return current

    before_payload = _assignment_audit_payload(current) if current is not None else None
    if current is not None:
        current.is_active = False
        current.save(update_fields=["is_active"])
        create_audit_log(
            actor,
            "COURSE_OFFERING_STAFF_REMOVED",
            "CourseStaffAssignment",
            current.pk,
            before=before_payload,
            after=_assignment_audit_payload(current),
            scope=_audit_scope_for_offering(offering),
        )

    assignment = CourseStaffAssignment.objects.create(
        offering=offering,
        staff_profile=staff_profile,
        role=CourseStaffAssignment.Role.COORDINATOR,
        assigned_by=actor,
        is_active=True,
        note=(note or "").strip(),
    )
    create_audit_log(
        actor,
        "COURSE_OFFERING_COORDINATOR_ASSIGNED",
        "CourseStaffAssignment",
        assignment.pk,
        before=before_payload,
        after=_assignment_audit_payload(assignment),
        scope=_audit_scope_for_offering(offering),
    )
    return assignment


@transaction.atomic
def deactivate_course_staff_assignment(
    *,
    actor: AbstractBaseUser,
    assignment: CourseStaffAssignment,
) -> CourseStaffAssignment:
    offering = assignment.offering
    if not user_can_manage_course_offering(actor, offering):
        raise PermissionDenied("You do not have permission to manage this course offering.")
    if not assignment.is_active:
        return assignment
    before = _assignment_audit_payload(assignment)
    assignment.is_active = False
    assignment.save(update_fields=["is_active"])
    create_audit_log(
        actor,
        "COURSE_OFFERING_STAFF_REMOVED",
        "CourseStaffAssignment",
        assignment.pk,
        before=before,
        after=_assignment_audit_payload(assignment),
        scope=_audit_scope_for_offering(offering),
    )
    return assignment
