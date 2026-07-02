"""Department Resources branch-scoped visibility and permissions (BS-4B)."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.db.models import Q, QuerySet

from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.accounts.models import StaffProfile
from apps.accounts.role_policy import can_manage_department_resources
from apps.accounts.utas_branches import branch_from_config_value

from .models import DepartmentResourceDocument, DepartmentResourceSection


def get_staff_profile_for_user(user: AbstractBaseUser | None) -> StaffProfile | None:
    if not user or not getattr(user, "is_authenticated", False):
        return None
    return StaffProfile.objects.filter(user=user).first()


def get_user_branch(user: AbstractBaseUser | None) -> str:
    """Recognized StaffProfile.branch for non-superusers; empty for superuser or missing."""
    if not user or not getattr(user, "is_authenticated", False):
        return ""
    if getattr(user, "is_superuser", False):
        return ""
    prof = get_staff_profile_for_user(user)
    if prof is None:
        return ""
    raw = (prof.branch or "").strip()
    if not raw:
        return ""
    return branch_from_config_value(raw) or ""


def section_branch_recognized(section: DepartmentResourceSection) -> bool:
    """True when section has a non-blank recognized UtasBranch value."""
    normalized = normalize_branch_value(section.branch)
    if not normalized:
        return False
    return bool(branch_from_config_value(normalized))


def _scoped_branch_q(branch: str) -> Q:
    """
    Match sections with non-blank branch equal to branch (case-insensitive).
    Legacy blank-branch rows never match.
    """
    normalized = normalize_branch_value(branch)
    if not normalized:
        return Q(pk__in=[])
    return Q(branch__iexact=normalized) & ~Q(branch="")


def user_can_manage_section(user: AbstractBaseUser | None, section: DepartmentResourceSection) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not can_manage_department_resources(user):
        return False
    if getattr(user, "is_superuser", False):
        return True
    user_branch = get_user_branch(user)
    if not user_branch:
        return False
    if not section_branch_recognized(section):
        return False
    return branches_equivalent(user_branch, section.branch)


def user_can_view_section(
    user: AbstractBaseUser | None,
    section: DepartmentResourceSection,
    *,
    include_inactive: bool = False,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    is_manager = user_can_manage_section(user, section)
    if not include_inactive and not section.is_active and not is_manager:
        return False
    user_branch = get_user_branch(user)
    if not user_branch:
        return False
    if not section_branch_recognized(section):
        return False
    return branches_equivalent(user_branch, section.branch)


def user_can_manage_document(
    user: AbstractBaseUser | None, document: DepartmentResourceDocument
) -> bool:
    return user_can_manage_section(user, document.section)


def user_can_view_document(
    user: AbstractBaseUser | None, document: DepartmentResourceDocument
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    section = document.section
    if getattr(user, "is_superuser", False):
        return True
    is_manager = user_can_manage_section(user, section)
    if not document.is_active and not is_manager:
        return False
    if not section.is_active and not is_manager:
        return False
    return user_can_view_section(user, section, include_inactive=is_manager)


def visible_sections_for_user(user: AbstractBaseUser | None) -> QuerySet[DepartmentResourceSection]:
    """Active sections visible to the user on the staff resources list."""
    qs = (
        DepartmentResourceSection.objects.filter(is_active=True)
        .prefetch_related("documents")
        .order_by("sort_order", "title", "id")
    )
    if not user or not getattr(user, "is_authenticated", False):
        return qs.none()
    if getattr(user, "is_superuser", False):
        return qs
    user_branch = get_user_branch(user)
    if not user_branch:
        return qs.none()
    return qs.filter(_scoped_branch_q(user_branch))


def manageable_sections_for_user(user: AbstractBaseUser | None) -> QuerySet[DepartmentResourceSection]:
    """Sections a resource manager may manage (includes inactive)."""
    qs = (
        DepartmentResourceSection.objects.all()
        .prefetch_related("documents")
        .order_by("sort_order", "title", "id")
    )
    if not user or not getattr(user, "is_authenticated", False):
        return qs.none()
    if not can_manage_department_resources(user):
        return qs.none()
    if getattr(user, "is_superuser", False):
        return qs
    user_branch = get_user_branch(user)
    if not user_branch:
        return qs.none()
    return qs.filter(_scoped_branch_q(user_branch))


def manageable_section_queryset_for_user(
    user: AbstractBaseUser | None,
    *,
    for_upload: bool = False,
    current_section_id: int | None = None,
) -> QuerySet[DepartmentResourceSection]:
    """
    Section choices for document forms.

    Non-superuser managers: same-branch sections only.
    Superuser: all sections (active-only for upload unless preserving current).
    """
    if not user or not getattr(user, "is_authenticated", False):
        return DepartmentResourceSection.objects.none()
    if getattr(user, "is_superuser", False):
        qs = DepartmentResourceSection.objects.all()
        if for_upload:
            qs = qs.filter(is_active=True)
        if current_section_id:
            qs = qs | DepartmentResourceSection.objects.filter(pk=current_section_id)
        return qs.order_by("sort_order", "title", "id").distinct()
    user_branch = get_user_branch(user)
    if not user_branch:
        return DepartmentResourceSection.objects.none()
    qs = DepartmentResourceSection.objects.filter(_scoped_branch_q(user_branch))
    if for_upload:
        qs = qs.filter(is_active=True)
    if current_section_id:
        qs = qs | DepartmentResourceSection.objects.filter(
            pk=current_section_id
        ).filter(_scoped_branch_q(user_branch))
    return qs.order_by("sort_order", "title", "id").distinct()
