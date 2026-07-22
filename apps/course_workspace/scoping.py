"""Branch / unit / specialization scoping for course workspace management."""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.models import AbstractBaseUser
from django.db.models import QuerySet

from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.accounts.models import StaffProfile
from apps.accounts.role_policy import has_staff_profile
from apps.accounts.role_resolution import get_effective_role_key
from apps.accounts.utas_branches import branch_from_config_value
from apps.catalog.leadership_course_scope import (
    LeadershipScopeType,
    get_course_queryset_for_scope,
    get_courses_for_branch,
    get_courses_for_department,
    get_courses_for_specialization,
    get_courses_for_unit,
    leadership_department_label_matches,
    leadership_unit_label_matches,
    resolve_leadership_course_scope,
)
from apps.catalog.leadership_course_scope import LeadershipCourseScope
from apps.catalog.models import Course
from apps.course_workspace.models import CourseOffering


@dataclass(frozen=True)
class WorkspaceManageScope:
    """Resolved management scope for PC / HoU / HoD / superuser."""

    scope_type: str  # GLOBAL | BRANCH | DEPARTMENT | UNIT | SPECIALIZATION | NONE
    branch: str | None
    department: str | None
    unit: str | None
    specialization: str | None


def _none_manage_scope() -> WorkspaceManageScope:
    return WorkspaceManageScope(
        scope_type="NONE",
        branch=None,
        department=None,
        unit=None,
        specialization=None,
    )


def resolve_workspace_manage_scope(user: AbstractBaseUser | None) -> WorkspaceManageScope:
    """
    Management scope for creating offerings and assigning staff.

    - Program Coordinator: branch + unit (any specialization under the unit)
    - HoU: branch + unit
    - HoD: branch + department
    - Superuser: GLOBAL

    Note: PC course-workspace manage scope is intentionally unit-wide, not
    specialization-only, so coordinators may be assigned across specializations
    within the same unit.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return _none_manage_scope()
    if getattr(user, "is_superuser", False):
        return WorkspaceManageScope(
            scope_type="GLOBAL",
            branch=None,
            department=None,
            unit=None,
            specialization=None,
        )
    if not has_staff_profile(user):
        return _none_manage_scope()

    role_key = get_effective_role_key(user)
    profile = user.staff_profile
    branch_raw = (profile.branch or "").strip()
    branch = branch_from_config_value(branch_raw) or normalize_branch_value(branch_raw)
    unit = (profile.unit or "").strip()
    department = (profile.department or "").strip() or None

    if role_key == "PROGRAM_COORDINATOR":
        if not branch or not unit:
            return _none_manage_scope()
        return WorkspaceManageScope(
            scope_type="UNIT",
            branch=branch,
            department=department,
            unit=unit,
            specialization=None,
        )

    leadership = resolve_leadership_course_scope(user)
    if leadership.scope_type == LeadershipScopeType.NONE:
        return _none_manage_scope()
    return WorkspaceManageScope(
        scope_type=leadership.scope_type.value,
        branch=leadership.branch,
        department=leadership.department,
        unit=leadership.unit,
        specialization=leadership.specialization,
    )


def user_has_workspace_manage_scope(user: AbstractBaseUser | None) -> bool:
    return resolve_workspace_manage_scope(user).scope_type != "NONE"


def _normalize_specialization(value: str) -> str:
    if not value:
        return ""
    v = value.lower()
    for ch in [",", ".", "&", "/"]:
        v = v.replace(ch, " ")
    return " ".join(v.split())


def specialization_labels_match(a: str, b: str) -> bool:
    na = _normalize_specialization((a or "").strip())
    nb = _normalize_specialization((b or "").strip())
    if not na or not nb:
        return False
    return na == nb or na in nb or nb in na


def offering_matches_manage_scope(offering: CourseOffering, scope: WorkspaceManageScope) -> bool:
    if scope.scope_type == "NONE":
        return False
    if scope.scope_type == "GLOBAL":
        return True
    if not scope.branch or not branches_equivalent(offering.branch, scope.branch):
        return False
    if scope.scope_type == "SPECIALIZATION":
        if not scope.specialization:
            return False
        if not specialization_labels_match(offering.specialization, scope.specialization):
            return False
        if scope.unit and offering.unit:
            if not leadership_unit_label_matches(scope.unit, offering.unit):
                return False
        return True
    if scope.scope_type == "UNIT":
        if not scope.unit:
            return False
        return leadership_unit_label_matches(scope.unit, offering.unit)
    if scope.scope_type == "DEPARTMENT":
        if not scope.department:
            return False
        return leadership_department_label_matches(scope.department, offering.department)
    if scope.scope_type == "BRANCH":
        return True
    return False


def _leadership_from_manage_scope(scope: WorkspaceManageScope) -> LeadershipCourseScope:
    if scope.scope_type == "GLOBAL":
        qs = Course.objects.filter(active=True).order_by("code")
        ids = tuple(qs.values_list("pk", flat=True))
        codes = tuple(qs.values_list("code", flat=True))
        return LeadershipCourseScope(
            scope_type=LeadershipScopeType.GLOBAL,
            branch=None,
            department=None,
            unit=None,
            specialization=None,
            display_label="Global",
            warnings=(),
            confidence="high",
            course_ids=ids,
            course_codes=codes,
        )
    if scope.scope_type == "SPECIALIZATION" and scope.specialization and scope.branch:
        qs = get_courses_for_specialization(
            scope.specialization,
            unit=scope.unit,
            department=scope.department,
            branch=scope.branch,
        )
    elif scope.scope_type == "UNIT" and scope.unit and scope.branch:
        qs = get_courses_for_unit(scope.unit, department=None, branch=scope.branch)
    elif scope.scope_type == "DEPARTMENT" and scope.department and scope.branch:
        qs = get_courses_for_department(scope.department, branch=scope.branch)
    elif scope.scope_type == "BRANCH" and scope.branch:
        qs = get_courses_for_branch(scope.branch)
    else:
        return LeadershipCourseScope(
            scope_type=LeadershipScopeType.NONE,
            branch=None,
            department=None,
            unit=None,
            specialization=None,
            display_label="None",
            warnings=(),
            confidence="low",
            course_ids=(),
            course_codes=(),
        )
    ids = tuple(qs.values_list("pk", flat=True))
    codes = tuple(qs.values_list("code", flat=True))
    try:
        st = LeadershipScopeType(scope.scope_type)
    except ValueError:
        st = LeadershipScopeType.NONE
    return LeadershipCourseScope(
        scope_type=st,
        branch=scope.branch,
        department=scope.department,
        unit=scope.unit,
        specialization=scope.specialization,
        display_label=scope.scope_type,
        warnings=(),
        confidence="high",
        course_ids=ids,
        course_codes=codes,
    )


def filter_offerings_for_manage_scope(
    qs: QuerySet[CourseOffering],
    scope: WorkspaceManageScope,
) -> QuerySet[CourseOffering]:
    if scope.scope_type == "NONE":
        return qs.none()
    if scope.scope_type == "GLOBAL":
        return qs
    branch = normalize_branch_value(scope.branch or "")
    if not branch:
        return qs.none()
    qs = qs.filter(branch__iexact=branch)
    if scope.scope_type == "SPECIALIZATION":
        if not scope.specialization:
            return qs.none()
        spec = (scope.specialization or "").strip()
        candidates = list(qs.filter(specialization__iexact=spec))
        if not candidates:
            candidates = [
                o
                for o in qs.exclude(specialization="")
                if specialization_labels_match(o.specialization, spec)
            ]
        if scope.unit:
            candidates = [
                o
                for o in candidates
                if not o.unit or leadership_unit_label_matches(scope.unit, o.unit)
            ]
        return CourseOffering.objects.filter(pk__in=[o.pk for o in candidates])
    if scope.scope_type == "UNIT":
        if not scope.unit:
            return qs.none()
        ids = [o.pk for o in qs if leadership_unit_label_matches(scope.unit, o.unit)]
        return CourseOffering.objects.filter(pk__in=ids)
    if scope.scope_type == "DEPARTMENT":
        if not scope.department:
            return qs.none()
        ids = [
            o.pk
            for o in qs
            if leadership_department_label_matches(scope.department, o.department)
        ]
        return CourseOffering.objects.filter(pk__in=ids)
    if scope.scope_type == "BRANCH":
        return qs
    return qs.none()


def staff_profile_in_manage_scope(profile: StaffProfile, scope: WorkspaceManageScope) -> bool:
    """Whether a staff profile may be assigned within the actor's manage scope."""
    if scope.scope_type == "NONE":
        return False
    if scope.scope_type == "GLOBAL":
        return True
    if not scope.branch or not branches_equivalent(profile.branch, scope.branch):
        return False
    if scope.scope_type == "SPECIALIZATION":
        if not scope.specialization:
            return False
        return specialization_labels_match(profile.specialization, scope.specialization)
    if scope.scope_type == "UNIT":
        if not scope.unit:
            return False
        return leadership_unit_label_matches(scope.unit, profile.unit)
    if scope.scope_type == "DEPARTMENT":
        if not scope.department:
            return False
        return leadership_department_label_matches(scope.department, profile.department)
    if scope.scope_type == "BRANCH":
        return True
    return False


def staff_matches_offering_branch(profile: StaffProfile, offering: CourseOffering) -> bool:
    return branches_equivalent(profile.branch, offering.branch)


def user_is_assigned_to_offering(user: AbstractBaseUser | None, offering: CourseOffering) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not has_staff_profile(user):
        return False
    return offering.staff_assignments.filter(
        staff_profile=user.staff_profile,
        is_active=True,
    ).exists()


def list_assignable_courses_queryset(user: AbstractBaseUser | None) -> QuerySet[Course]:
    scope = resolve_workspace_manage_scope(user)
    leadership = _leadership_from_manage_scope(scope)
    return get_course_queryset_for_scope(leadership)


def list_assignable_staff_queryset(user: AbstractBaseUser | None) -> QuerySet[StaffProfile]:
    scope = resolve_workspace_manage_scope(user)
    qs = StaffProfile.objects.filter(user__is_active=True).select_related("user", "role")
    if scope.scope_type == "NONE":
        return qs.none()
    if scope.scope_type == "GLOBAL":
        return qs.order_by("name")
    branch = normalize_branch_value(scope.branch or "")
    if not branch:
        return qs.none()
    qs = qs.filter(branch__iexact=branch)
    if scope.scope_type == "SPECIALIZATION":
        if not scope.specialization:
            return qs.none()
        spec = (scope.specialization or "").strip()
        exact = list(qs.filter(specialization__iexact=spec))
        if exact:
            return StaffProfile.objects.filter(pk__in=[p.pk for p in exact]).order_by("name")
        matched = [
            p
            for p in qs.exclude(specialization="")
            if specialization_labels_match(p.specialization, spec)
        ]
        return StaffProfile.objects.filter(pk__in=[p.pk for p in matched]).order_by("name")
    if scope.scope_type == "UNIT":
        if not scope.unit:
            return qs.none()
        matched = [p for p in qs if leadership_unit_label_matches(scope.unit, p.unit)]
        return StaffProfile.objects.filter(pk__in=[p.pk for p in matched]).order_by("name")
    if scope.scope_type == "DEPARTMENT":
        if not scope.department:
            return qs.none()
        matched = [
            p for p in qs if leadership_department_label_matches(scope.department, p.department)
        ]
        return StaffProfile.objects.filter(pk__in=[p.pk for p in matched]).order_by("name")
    if scope.scope_type == "BRANCH":
        return qs.order_by("name")
    return qs.none()
