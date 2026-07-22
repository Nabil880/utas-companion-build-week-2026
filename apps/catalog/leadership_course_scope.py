"""
Observatory-ready leadership course scoping (catalog only).

This module is intentionally separate from ``apps.dashboard.audit_scope``:
normalization helpers may parallel audit logic, but leadership / future Observatory
course sets use ``Course.branch`` and HoD department rules that differ from the
audit dashboard's ``get_allowed_course_codes_for_user`` behavior.

Public helpers ``leadership_unit_label_matches`` and ``leadership_department_label_matches``
are the supported API for Observatory and other callers comparing unit/department labels.

This module does **not** grant UI access; it only resolves which ``Course`` rows
are in scope for future leadership metrics.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from django.contrib.auth.models import AbstractBaseUser
from django.db.models import QuerySet

from apps.accounts.models import StaffProfile
from apps.accounts.role_policy import has_staff_profile
from apps.accounts.role_resolution import get_effective_role_key
from apps.accounts.utas_branches import UtasBranch, branch_from_config_value
from apps.catalog.models import Course


class LeadershipScopeType(StrEnum):
    GLOBAL = "GLOBAL"
    BRANCH = "BRANCH"
    DEPARTMENT = "DEPARTMENT"
    UNIT = "UNIT"
    SPECIALIZATION = "SPECIALIZATION"
    NONE = "NONE"


@dataclass(frozen=True)
class LeadershipCourseScope:
    """Resolved leadership course scope (materialized ids/codes; no lazy QuerySet)."""

    scope_type: LeadershipScopeType
    branch: str | None
    department: str | None
    unit: str | None
    specialization: str | None
    display_label: str
    warnings: tuple[str, ...]
    confidence: str
    course_ids: tuple[int, ...]
    course_codes: tuple[str, ...]


# ---------------------------------------------------------------------------
# Normalization (Observatory-ready course scoping only — not Audit Log code)
# ---------------------------------------------------------------------------
# The following mirrors the *idea* of ``audit_scope._normalize_unit`` /
# ``_normalize_specialization`` for course matching, but lives here so Audit Log
# behavior is never changed by edits to this file.


def _normalize_unit(value: str) -> str:
    """
    Normalize unit strings for leadership course matching.

    Intentionally separate from ``apps.dashboard.audit_scope``; does not change
    Audit Log behavior. See audit_scope docstring for rationale (punctuation drift).

    Includes common UTAS unit abbreviations (EECE, MCE, CAE) so staff profiles
    using short labels match full course/HoU unit strings.
    """
    if not value:
        return ""
    v = value.lower()
    for ch in [",", ".", "&", "/"]:
        v = v.replace(ch, " ")
    for token in ["engineering", "unit", "department", "and", "of"]:
        v = v.replace(token, " ")
    v = " ".join(v.split())
    alias_map = {
        "eece": "electrical electronics computer",
        "electrical electronics": "electrical electronics computer",
        "mce": "mechanical chemical",
        "cae": "civil architectural",
    }
    return alias_map.get(v, v)


def _normalize_specialization(value: str) -> str:
    """Normalize specialization strings (parallel intent to audit_scope)."""
    if not value:
        return ""
    v = value.lower()
    for ch in [",", ".", "&", "/"]:
        v = v.replace(ch, " ")
    return " ".join(v.split())


def _normalize_department(value: str) -> str:
    """Normalize department labels for HoD-style course matching."""
    if not value:
        return ""
    v = value.lower()
    for ch in [",", ".", "&"]:
        v = v.replace(ch, " ")
    for token in ["department", "faculty", "school"]:
        v = v.replace(token, " ")
    return " ".join(v.split())


def _unit_labels_match(target_norm: str, course_unit: str) -> bool:
    if not target_norm:
        return False
    cu_norm = _normalize_unit(course_unit or "")
    if not cu_norm:
        return False
    return (
        cu_norm == target_norm
        or target_norm in cu_norm
        or cu_norm in target_norm
    )


def _department_labels_match(target_norm: str, course_department: str) -> bool:
    if not target_norm:
        return False
    cd_norm = _normalize_department(course_department or "")
    if not cd_norm:
        return False
    return (
        cd_norm == target_norm
        or target_norm in cd_norm
        or cd_norm in target_norm
    )


def _specialization_labels_match(target_norm: str, course_spec: str) -> bool:
    if not target_norm:
        return False
    s_norm = _normalize_specialization(course_spec or "")
    if not s_norm:
        return False
    return (
        s_norm == target_norm
        or target_norm in s_norm
        or s_norm in target_norm
    )


# ---------------------------------------------------------------------------
# Public label matching (Observatory + other callers; do not import underscored helpers)
# ---------------------------------------------------------------------------


def leadership_unit_label_matches(reference_unit: str, candidate_unit_label: str) -> bool:
    """
    True if ``candidate_unit_label`` matches the leadership reference unit string
    (e.g. ``StaffProfile.unit`` vs ``CertificateRequest.unit_snapshot`` or ``Course.unit``).
    """
    ref = _normalize_unit((reference_unit or "").strip())
    return _unit_labels_match(ref, candidate_unit_label or "")


def leadership_department_label_matches(
    reference_department: str, candidate_department_label: str
) -> bool:
    """
    True if ``candidate_department_label`` matches the leadership reference department
    (e.g. HoD profile department vs ``CertificateRequest.department_snapshot`` or ``Course.department``).
    """
    ref = _normalize_department((reference_department or "").strip())
    return _department_labels_match(ref, candidate_department_label or "")


def _coerce_utas_branch(branch: str | None) -> str | None:
    """Return canonical UtasBranch value, or None if unusable."""
    if branch is None:
        return None
    s = str(branch).strip()
    if not s:
        return None
    v = branch_from_config_value(s)
    if v:
        return v
    if s in UtasBranch.values:
        return s
    return None


def _active_courses() -> QuerySet[Course]:
    return Course.objects.filter(active=True)


def get_courses_for_branch(branch: str) -> QuerySet[Course]:
    """Active courses on the given campus branch (canonical UtasBranch value)."""
    b = _coerce_utas_branch(branch)
    if not b:
        return Course.objects.none()
    return _active_courses().filter(branch=b).order_by("code")


def get_courses_for_department(department: str, branch: str | None = None) -> QuerySet[Course]:
    """Active courses whose department label matches (normalized); optional branch filter."""
    target = _normalize_department((department or "").strip())
    if not target:
        return Course.objects.none()
    qs_base = _active_courses()
    b = _coerce_utas_branch(branch) if branch else None
    if b:
        qs_base = qs_base.filter(branch=b)
    ids: list[int] = []
    for pk, cd in qs_base.values_list("pk", "department"):
        if _department_labels_match(target, cd):
            ids.append(pk)
    return Course.objects.filter(pk__in=ids).order_by("code")


def get_courses_for_unit(
    unit: str,
    *,
    department: str | None = None,
    branch: str | None = None,
) -> QuerySet[Course]:
    """Active courses whose unit label matches (normalized); optional department and branch."""
    target = _normalize_unit((unit or "").strip())
    if not target:
        return Course.objects.none()
    qs_base = _active_courses()
    b = _coerce_utas_branch(branch) if branch else None
    if b:
        qs_base = qs_base.filter(branch=b)
    dept_strip = (department or "").strip()
    ids: list[int] = []
    for pk, u, dept in qs_base.values_list("pk", "unit", "department"):
        if dept_strip and not _department_labels_match(_normalize_department(dept_strip), dept):
            continue
        if _unit_labels_match(target, u):
            ids.append(pk)
    return Course.objects.filter(pk__in=ids).order_by("code")


def get_courses_for_specialization(
    specialization: str,
    *,
    unit: str | None = None,
    department: str | None = None,
    branch: str | None = None,
) -> QuerySet[Course]:
    """Active courses matching specialization (normalized); optional unit, department, branch."""
    target = _normalize_specialization((specialization or "").strip())
    if not target:
        return Course.objects.none()
    qs_base = _active_courses()
    b = _coerce_utas_branch(branch) if branch else None
    if b:
        qs_base = qs_base.filter(branch=b)
    unit_target = _normalize_unit((unit or "").strip()) if (unit or "").strip() else ""
    dept_strip = (department or "").strip()
    ids: list[int] = []
    for pk, spec, u, dept in qs_base.values_list("pk", "specialization", "unit", "department"):
        if dept_strip and not _department_labels_match(_normalize_department(dept_strip), dept):
            continue
        if unit_target and not _unit_labels_match(unit_target, u):
            continue
        if _specialization_labels_match(target, spec):
            ids.append(pk)
    return Course.objects.filter(pk__in=ids).order_by("code")


def get_course_queryset_for_scope(scope: LeadershipCourseScope) -> QuerySet[Course]:
    """Return active courses for a previously resolved scope (by materialized ids)."""
    if scope.scope_type == LeadershipScopeType.NONE:
        return Course.objects.none()
    if scope.scope_type == LeadershipScopeType.GLOBAL:
        return _active_courses().order_by("code")
    if not scope.course_ids:
        return Course.objects.none()
    return _active_courses().filter(pk__in=scope.course_ids).order_by("code")


def _none_scope(warnings: Sequence[str], display_label: str = "No leadership course scope") -> LeadershipCourseScope:
    return LeadershipCourseScope(
        scope_type=LeadershipScopeType.NONE,
        branch=None,
        department=None,
        unit=None,
        specialization=None,
        display_label=display_label,
        warnings=tuple(warnings),
        confidence="low",
        course_ids=tuple(),
        course_codes=tuple(),
    )


def _scope_from_queryset(
    *,
    scope_type: LeadershipScopeType,
    branch: str | None,
    department: str | None,
    unit: str | None,
    specialization: str | None,
    display_label: str,
    warnings: list[str],
    qs: QuerySet[Course],
) -> LeadershipCourseScope:
    ids = list(qs.values_list("pk", flat=True))
    codes = list(qs.values_list("code", flat=True))
    w = list(warnings)
    confidence = "high"
    if w:
        confidence = "medium"
    if not ids:
        confidence = "low"
        w.append("no_courses_match_scope")
    return LeadershipCourseScope(
        scope_type=scope_type,
        branch=branch,
        department=department,
        unit=unit,
        specialization=specialization,
        display_label=display_label,
        warnings=tuple(w),
        confidence=confidence,
        course_ids=tuple(ids),
        course_codes=tuple(codes),
    )


def resolve_leadership_course_scope(user: AbstractBaseUser | None) -> LeadershipCourseScope:
    """
    Resolve leadership (future Observatory) course scope for a user.

    - Superuser: GLOBAL, all active courses.
    - HoU: UNIT — ``Course.unit`` + ``Course.branch`` vs profile.
    - HoD: DEPARTMENT — ``Course.department`` + ``Course.branch`` vs profile.
    - PROGRAM_COORDINATOR: SPECIALIZATION — active courses matching profile specialization (narrow; no unit/global fallback).
    - ADMIN / other roles: NONE (no assumed leadership scope).
    - AVC: BRANCH — active courses on the staff member's campus branch.
    - VC: GLOBAL — all active courses (same materialization as superuser scope).
    """
    if not user or not getattr(user, "is_authenticated", False):
        return _none_scope(("not_authenticated",), "Not signed in")

    if user.is_superuser:
        qs = _active_courses()
        return _scope_from_queryset(
            scope_type=LeadershipScopeType.GLOBAL,
            branch=None,
            department=None,
            unit=None,
            specialization=None,
            display_label="Global — all active courses",
            warnings=[],
            qs=qs,
        )

    if not has_staff_profile(user):
        return _none_scope(("no_staff_profile",), "No staff profile")

    try:
        profile = user.staff_profile
    except StaffProfile.DoesNotExist:
        return _none_scope(("staff_profile_missing",), "Staff profile missing")

    role_key = get_effective_role_key(user)
    if not role_key:
        return _none_scope(("no_effective_role",), "No effective role")

    if role_key == "ADMIN":
        return _none_scope(
            (f"role_excluded_from_leadership_scope:{role_key}",),
            "Leadership course scope not granted for this role",
        )

    warnings: list[str] = []
    br_raw = (profile.branch or "").strip()
    branch_eff = _coerce_utas_branch(br_raw) if br_raw else UtasBranch.MUSCAT
    if not br_raw:
        warnings.append("profile_branch_empty_used_default_muscat")

    if role_key == "PROGRAM_COORDINATOR":
        spec = (profile.specialization or "").strip()
        if not spec:
            warnings.append("pc_empty_specialization")
            return LeadershipCourseScope(
                scope_type=LeadershipScopeType.NONE,
                branch=branch_eff,
                department=(profile.department or "").strip() or None,
                unit=(profile.unit or "").strip() or None,
                specialization=None,
                display_label="Program Coordinator — no specialization on profile",
                warnings=tuple(warnings),
                confidence="low",
                course_ids=tuple(),
                course_codes=tuple(),
            )
        qs = get_courses_for_specialization(
            spec,
            unit=(profile.unit or "").strip() or None,
            department=(profile.department or "").strip() or None,
            branch=branch_eff,
        )
        return _scope_from_queryset(
            scope_type=LeadershipScopeType.SPECIALIZATION,
            branch=branch_eff,
            department=(profile.department or "").strip() or None,
            unit=(profile.unit or "").strip() or None,
            specialization=spec,
            display_label=f"Scope Specialization · {spec}",
            warnings=warnings,
            qs=qs,
        )

    if role_key == "HOU":
        unit = (profile.unit or "").strip()
        if not unit:
            warnings.append("hou_empty_unit")
            return LeadershipCourseScope(
                scope_type=LeadershipScopeType.NONE,
                branch=branch_eff,
                department=(profile.department or "").strip() or None,
                unit=None,
                specialization=(profile.specialization or "").strip() or None,
                display_label="Head of Unit — no unit on profile",
                warnings=tuple(warnings),
                confidence="low",
                course_ids=tuple(),
                course_codes=tuple(),
            )
        qs = get_courses_for_unit(unit, department=None, branch=branch_eff)
        warnings.append("staff_vs_course_org_labels_may_drift")
        return _scope_from_queryset(
            scope_type=LeadershipScopeType.UNIT,
            branch=branch_eff,
            department=(profile.department or "").strip() or None,
            unit=unit,
            specialization=(profile.specialization or "").strip() or None,
            display_label=f"{branch_eff} · Unit: {unit}",
            warnings=warnings,
            qs=qs,
        )

    if role_key == "HOD":
        department = (profile.department or "").strip()
        if not department:
            warnings.append("hod_empty_department")
            return LeadershipCourseScope(
                scope_type=LeadershipScopeType.NONE,
                branch=branch_eff,
                department=None,
                unit=(profile.unit or "").strip() or None,
                specialization=(profile.specialization or "").strip() or None,
                display_label="Head of Department — no department on profile",
                warnings=tuple(warnings),
                confidence="low",
                course_ids=tuple(),
                course_codes=tuple(),
            )
        qs = get_courses_for_department(department, branch=branch_eff)
        warnings.append("staff_vs_course_org_labels_may_drift")
        return _scope_from_queryset(
            scope_type=LeadershipScopeType.DEPARTMENT,
            branch=branch_eff,
            department=department,
            unit=(profile.unit or "").strip() or None,
            specialization=(profile.specialization or "").strip() or None,
            display_label=f"{branch_eff} · Department: {department}",
            warnings=warnings,
            qs=qs,
        )

    if role_key == "AVC":
        qs = get_courses_for_branch(branch_eff)
        warnings.append("avc_branch_scope_from_staff_profile")
        return _scope_from_queryset(
            scope_type=LeadershipScopeType.BRANCH,
            branch=branch_eff,
            department=None,
            unit=None,
            specialization=None,
            display_label=f"{branch_eff} · Assistant VC — branch scope",
            warnings=warnings,
            qs=qs,
        )

    if role_key == "VC":
        qs = _active_courses()
        return _scope_from_queryset(
            scope_type=LeadershipScopeType.GLOBAL,
            branch=None,
            department=None,
            unit=None,
            specialization=None,
            display_label="Vice Chancellor — global (all active courses)",
            warnings=[],
            qs=qs,
        )

    return _none_scope(
        (f"role_not_supported_for_leadership_scope:{role_key}",),
        "No leadership course scope for this role",
    )
