"""
Explicit authorization policy on top of role_resolution (Phase 2).

Visibility vs metadata:
- Effective role (StaffProfile.role or UserRole fallback) answers "which role hat does this user wear?"
- StaffProfile presence answers "is this user a known staff record with org metadata (unit, specialization)?"

Policy (Phase 3):
- Audit dashboard: superusers always; others require StaffProfile + effective role PC / HoU / HoD / ADMIN.
- Django Admin menu link: superusers always; others require StaffProfile + effective role PC / HoU / HoD / CHIEF_T.
  UserRole-only users without StaffProfile are denied — they lack org context.
- Audit log / course scoping (see audit_scope.get_allowed_course_codes_for_user): require StaffProfile;
  scope uses effective role + profile fields. No StaffProfile => empty course set.
"""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.db.models import Q

from apps.accounts.models import CommitteeMembership, StaffProfile

from .role_resolution import user_effective_role_in


def has_staff_profile(user: AbstractBaseUser | None) -> bool:
    """True if this user has a StaffProfile row (org metadata may still be partial)."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    return StaffProfile.objects.filter(user=user).exists()


def user_may_view_audit_dashboard(user: AbstractBaseUser | None) -> bool:
    """
    Who may open the audit dashboard page.
    Superusers: yes. Others: must have StaffProfile and effective role PC / HoU / HoD / ADMIN.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not has_staff_profile(user):
        return False
    return user_effective_role_in(
        user,
        "PROGRAM_COORDINATOR",
        "HOU",
        "HOD",
        "ADMIN",
    )


def user_may_see_admin_menu_link(user: AbstractBaseUser | None) -> bool:
    """
    Who may see the Admin link in the top menu (opens Django admin in new tab).
    Superusers: yes. Others: StaffProfile + effective role PC, HoU, HoD, or CHIEF_T.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not has_staff_profile(user):
        return False
    return user_effective_role_in(
        user,
        "PROGRAM_COORDINATOR",
        "HOU",
        "HOD",
        "CHIEF_T",
    )


def user_may_use_final_year_projects(user: AbstractBaseUser | None) -> bool:
    """
    Dashboard tile and module entry: authenticated staff with a StaffProfile (org context).
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    return has_staff_profile(user)


def user_may_use_course_audit(user: AbstractBaseUser | None) -> bool:
    """
    Who may access the Course Audit module.
    Superusers: yes. Other staff: any authenticated user with a StaffProfile.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    return has_staff_profile(user)


def user_may_use_advising(user: AbstractBaseUser | None) -> bool:
    """
    Who may access the Advising module.
    Superusers: yes. Other staff: any authenticated user with a StaffProfile.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    return has_staff_profile(user)


def user_may_manage_advising_policy(user: AbstractBaseUser | None) -> bool:
    """
    Who may manage advising policy and curriculum structures.
    Superusers: yes. Others: staff with registrar/admin-style effective roles.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not has_staff_profile(user):
        return False
    return user_effective_role_in(
        user,
        "REGISTRAR",
        "DEPT_REGISTRAR",
        "ADMIN",
        "HOU",
        "HOD",
        "CHIEF_T",
    )


def user_may_manage_committees(user: AbstractBaseUser | None) -> bool:
    """
    Who may manage committee membership assignments.
    Superusers: yes. Others: HoU / HoD with a StaffProfile.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not has_staff_profile(user):
        return False
    return user_effective_role_in(user, "HOU", "HOD")


def user_may_run_advisory_audit(user: AbstractBaseUser | None) -> bool:
    """
    Unit Registrar advisory audit: superusers and effective role REGISTRAR with StaffProfile.
    Not HoU/HoD and not broad advising scope alone.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not has_staff_profile(user):
        return False
    return user_effective_role_in(user, "REGISTRAR")


def user_may_view_advising_actions(user: AbstractBaseUser | None) -> bool:
    """
    Who may view operational advising actions beyond their own advisee ownership.
    Superusers: yes. Others: registrar/admin-style staff.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not has_staff_profile(user):
        return False
    return user_effective_role_in(
        user,
        "REGISTRAR",
        "ADMIN",
        "HOU",
        "HOD",
        "CHIEF_T",
    )


def user_may_create_academic_operations_task_department(
    user: AbstractBaseUser | None,
) -> bool:
    """
    Academic operations board: create tasks visible to a whole department.
    Superusers: yes. Others: StaffProfile + role OPERATIONS_COORDINATOR_DEPARTMENT.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not has_staff_profile(user):
        return False
    return user_effective_role_in(
        user,
        "OPERATIONS_COORDINATOR_DEPARTMENT",
    )


def user_may_create_academic_operations_task_unit(user: AbstractBaseUser | None) -> bool:
    """
    Academic operations board: create tasks visible to a single unit.
    Superusers: yes. Others: StaffProfile + role OPERATIONS_COORDINATOR_UNIT or HOU
    (Head of Unit can push unit-scoped work).
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not has_staff_profile(user):
        return False
    return user_effective_role_in(
        user,
        "OPERATIONS_COORDINATOR_UNIT",
        "HOU",
    )


def user_may_manage_academic_operations(user: AbstractBaseUser | None) -> bool:
    """
    Coordinator-facing list/create/edit/soft-deactivate for academic operations tasks.
    Superusers: yes. Others: StaffProfile + at least one of department ops coord,
    unit ops coord, or HOU.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not has_staff_profile(user):
        return False
    return user_effective_role_in(
        user,
        "OPERATIONS_COORDINATOR_DEPARTMENT",
        "OPERATIONS_COORDINATOR_UNIT",
        "HOU",
    )


def can_manage_department_resources(user: AbstractBaseUser | None) -> bool:
    """
    Department resources managers:
    - superuser
    - effective HoD / HoU (StaffProfile.role first, UserRole fallback via role_resolution)
    - current HEAD of the "Quality Assurance" committee
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if user_effective_role_in(user, "HOU", "HOD"):
        return True
    if not has_staff_profile(user):
        return False

    # Prefer explicit department-scoped QA committee head assignments.
    has_department_scope_head = CommitteeMembership.objects.filter(
        staff_profile__user=user,
        role="HEAD",
        committee__active=True,
        committee__name__iexact="Quality Assurance",
        committee__scope_level="DEPARTMENT",
    ).exists()
    if has_department_scope_head:
        return True

    # Fallback: remain resilient if legacy committee scope fields are inconsistent.
    return CommitteeMembership.objects.filter(
        staff_profile__user=user,
        role="HEAD",
        committee__active=True,
        committee__name__iexact="Quality Assurance",
    ).filter(
        Q(committee__scope_level__isnull=True)
        | Q(committee__scope_level="")
        | Q(committee__scope_level="DEPARTMENT")
        | Q(committee__scope_level="UNIT")
        | Q(committee__scope_level="COLLEGE")
        | Q(committee__scope_level="BRANCH")
    ).exists()


def user_may_access_certificates_module(user: AbstractBaseUser | None) -> bool:
    """
    Certificates & Recognition dashboard tile and module entry.
    Superuser, or staff with effective role HR / HoU / HoD (requires StaffProfile for org context).
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not has_staff_profile(user):
        return False
    return user_effective_role_in(user, "HR", "HOU", "HOD")


def user_may_create_certificate_request(user: AbstractBaseUser | None) -> bool:
    """
    Who may start the certificate request flow (draft creation).

    Superusers; staff with Head of Unit or HR effective role.
    Head of Department alone does not receive create access (may still review).
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not has_staff_profile(user):
        return False
    return user_effective_role_in(user, "HR", "HOU")
