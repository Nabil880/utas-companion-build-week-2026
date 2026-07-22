"""COURSE-WORKSPACE-H2C-B1 — Course Review & Reports access helpers.

QA Unit Coordinator = HEAD of the Quality Assurance Committee for the same
branch/unit. Access also granted to HoU (unit scope) and superuser.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.models import AbstractBaseUser
from django.db.models import Q

from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.accounts.models import CommitteeMembership
from apps.accounts.role_policy import has_staff_profile
from apps.accounts.role_resolution import user_effective_role_in
from apps.accounts.utas_branches import branch_from_config_value
from apps.catalog.leadership_course_scope import leadership_unit_label_matches
from apps.course_workspace.scoping import (
    WorkspaceManageScope,
    resolve_workspace_manage_scope,
)


@dataclass(frozen=True)
class CourseReviewReportScope:
    """Unit-level review scope (branch + unit)."""

    branch: str
    unit: str
    source: str  # SUPERUSER | HOU | QA_UNIT_COORDINATOR


def _normalize_branch(raw: str | None) -> str:
    text = (raw or "").strip()
    return branch_from_config_value(text) or normalize_branch_value(text) or text


def _qa_head_memberships_for_user(user: AbstractBaseUser):
    return (
        CommitteeMembership.objects.filter(
            staff_profile__user=user,
            role="HEAD",
            committee__active=True,
        )
        .filter(
            Q(committee__name__iexact="Quality Assurance")
            | Q(committee__name__icontains="Quality Assurance")
            | Q(committee__definition__key="QUALITY_ASSURANCE_COMMITTEE")
        )
        .select_related("committee", "staff_profile", "committee__definition")
    )


def is_quality_assurance_unit_coordinator(
    user: AbstractBaseUser | None,
    *,
    branch: str | None = None,
    unit: str | None = None,
) -> bool:
    """
    True when user is an active Quality Assurance Committee HEAD aligned to
    the given branch/unit (or any QA HEAD scope when branch/unit omitted).
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not has_staff_profile(user):
        return False
    memberships = _qa_head_memberships_for_user(user)
    if not memberships.exists():
        return False

    profile = user.staff_profile
    profile_branch = _normalize_branch(profile.branch)
    profile_unit = (profile.unit or "").strip()
    target_branch = _normalize_branch(branch) if branch else ""
    target_unit = (unit or "").strip()

    if not target_branch and not target_unit:
        return True

    for membership in memberships:
        committee = membership.committee
        cand_branch = _normalize_branch(committee.branch) or profile_branch
        cand_unit = (committee.unit or "").strip() or profile_unit
        if target_branch and cand_branch:
            if not branches_equivalent(cand_branch, target_branch):
                continue
        elif target_branch and not cand_branch:
            continue
        if target_unit and cand_unit:
            if not leadership_unit_label_matches(cand_unit, target_unit):
                continue
        elif target_unit and not cand_unit:
            continue
        return True
    return False


def get_course_review_report_scopes(
    user: AbstractBaseUser | None,
) -> list[CourseReviewReportScope]:
    """Return distinct branch/unit scopes the user may review."""
    if not user or not getattr(user, "is_authenticated", False):
        return []
    if getattr(user, "is_superuser", False):
        # Superuser is not limited to a single unit; callers treat empty as GLOBAL.
        return [
            CourseReviewReportScope(branch="", unit="", source="SUPERUSER"),
        ]

    scopes: list[CourseReviewReportScope] = []
    seen: set[tuple[str, str]] = set()

    def _add(branch: str, unit: str, source: str) -> None:
        b = _normalize_branch(branch)
        u = (unit or "").strip()
        if not b or not u:
            return
        key = (b.lower(), u.lower())
        if key in seen:
            return
        seen.add(key)
        scopes.append(CourseReviewReportScope(branch=b, unit=u, source=source))

    if user_effective_role_in(user, "HOU") and has_staff_profile(user):
        manage = resolve_workspace_manage_scope(user)
        if manage.scope_type == "UNIT":
            _add(manage.branch or "", manage.unit or "", "HOU")

    if has_staff_profile(user):
        profile = user.staff_profile
        profile_branch = _normalize_branch(profile.branch)
        profile_unit = (profile.unit or "").strip()
        for membership in _qa_head_memberships_for_user(user):
            committee = membership.committee
            _add(
                (committee.branch or "").strip() or profile_branch,
                (committee.unit or "").strip() or profile_unit,
                "QA_UNIT_COORDINATOR",
            )

    return scopes


def can_access_course_review_reports(
    user: AbstractBaseUser | None,
    *,
    branch: str | None = None,
    unit: str | None = None,
) -> bool:
    """Gate for Course Review & Reports listing and verify queue."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    scopes = get_course_review_report_scopes(user)
    if not scopes:
        return False
    if not branch and not unit:
        return True
    target_branch = _normalize_branch(branch)
    target_unit = (unit or "").strip()
    for scope in scopes:
        if target_branch and not branches_equivalent(scope.branch, target_branch):
            continue
        if target_unit and not leadership_unit_label_matches(scope.unit, target_unit):
            continue
        return True
    return False


def primary_course_review_manage_scope(
    user: AbstractBaseUser | None,
) -> WorkspaceManageScope:
    """
    Convert review scopes into a WorkspaceManageScope for offering filters.

    Superuser → GLOBAL. Otherwise first unit scope (HoU or QA Head).
    """
    if not user or not getattr(user, "is_authenticated", False):
        return WorkspaceManageScope(
            scope_type="NONE",
            branch=None,
            department=None,
            unit=None,
            specialization=None,
        )
    if getattr(user, "is_superuser", False):
        return WorkspaceManageScope(
            scope_type="GLOBAL",
            branch=None,
            department=None,
            unit=None,
            specialization=None,
        )
    scopes = get_course_review_report_scopes(user)
    if not scopes:
        return WorkspaceManageScope(
            scope_type="NONE",
            branch=None,
            department=None,
            unit=None,
            specialization=None,
        )
    first = scopes[0]
    return WorkspaceManageScope(
        scope_type="UNIT",
        branch=first.branch,
        department=None,
        unit=first.unit,
        specialization=None,
    )


def user_can_see_course_review_reports_button(user: AbstractBaseUser | None) -> bool:
    return can_access_course_review_reports(user)
