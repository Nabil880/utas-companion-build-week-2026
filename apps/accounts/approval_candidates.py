"""
Branch-scoped workflow approval candidate helpers (ROLE-H2-1B).

Shared selection logic for Deputy PC and upper-role approver assignment.
No module UI integration in this phase — callers validate POST ids against these querysets later.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractBaseUser
from django.db.models import QuerySet

from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.accounts.deputy_pc import DEPUTY_PC_ROLE_KEY
from apps.accounts.models import Role, StaffProfile, UserRole
from apps.accounts.role_policy import has_staff_profile
from apps.accounts.role_resolution import get_effective_role_key, user_effective_role_in
from apps.catalog.leadership_course_scope import (
    leadership_department_label_matches,
    leadership_unit_label_matches,
)

User = get_user_model()

TARGET_ROLE_DEPUTY_PC = "DEPUTY_PC"
TARGET_ROLE_PROGRAM_COORDINATOR = "PROGRAM_COORDINATOR"
TARGET_ROLE_ANY_IN_SCOPE_STAFF = "ANY_IN_SCOPE_STAFF"

_UPPER_ROLES = frozenset({"HOU", "HOD", "ADMIN"})


@dataclass(frozen=True)
class RecordScope:
    """Organizational scope extracted from a workflow record."""

    branch: str
    unit: str
    department: str
    specialization: str
    course_code: str
    scope_ok: bool

    @classmethod
    def unsafe(cls) -> RecordScope:
        return cls("", "", "", "", "", scope_ok=False)


@dataclass(frozen=True)
class WorkflowActorScope:
    """Actor profile fields combined with record scope for assignment decisions."""

    branch: str
    unit: str
    department: str
    specialization: str
    course_code: str
    actor_role: str | None


def _normalize_specialization(value: str) -> str:
    if not value:
        return ""
    v = value.lower()
    for ch in [",", ".", "&", "/"]:
        v = v.replace(ch, " ")
    return " ".join(v.split())


def _specialization_labels_match(left: str, right: str) -> bool:
    left = (left or "").strip()
    right = (right or "").strip()
    if not left or not right:
        return False
    if left == right:
        return True
    ln = _normalize_specialization(left)
    rn = _normalize_specialization(right)
    return ln == rn or ln in rn or rn in ln


def _units_match_for_program_scope(scope_unit: str, profile_unit: str) -> bool:
    """
    Strict unit equivalence for PC / Deputy program-scope gates.

    Uses normalized equality (including EECE / MCE / CAE aliases) but not
    substring containment. Substring matching falsely treats specialization
    labels such as \"Computer Engineering\" as matching the full EECE unit.
    """
    from apps.catalog.leadership_course_scope import _normalize_unit

    left = _normalize_unit((scope_unit or "").strip())
    right = _normalize_unit((profile_unit or "").strip())
    return bool(left and right and left == right)


def _profile_branch(profile: StaffProfile) -> str:
    return normalize_branch_value(getattr(profile, "branch", None) or "")


def _course_from_record(record: Any):
    course = getattr(record, "course", None)
    if course is not None:
        return course
    return getattr(record, "source_course", None)


def _creator_profile(record: Any) -> StaffProfile | None:
    for attr in ("created_by", "owner"):
        user = getattr(record, attr, None)
        if user is None:
            continue
        profile = getattr(user, "staff_profile", None)
        if profile is not None:
            return profile
    return None


def _record_branch(record: Any) -> str:
    if record is None:
        return ""
    if hasattr(record, "audit_delivery_branch_for_scoping"):
        branch = record.audit_delivery_branch_for_scoping()
        if (branch or "").strip():
            return normalize_branch_value(branch)
    branch_val = getattr(record, "branch", None)
    if (branch_val or "").strip():
        return normalize_branch_value(branch_val)
    source_cdp = getattr(record, "source_cdp", None)
    if source_cdp is not None:
        cdp_branch = getattr(source_cdp, "branch", None)
        if (cdp_branch or "").strip():
            return normalize_branch_value(cdp_branch)
    cdp_document = getattr(record, "cdp_document", None)
    if cdp_document is not None:
        cdp_branch = getattr(cdp_document, "branch", None)
        if (cdp_branch or "").strip():
            return normalize_branch_value(cdp_branch)
    creator = _creator_profile(record)
    if creator is not None:
        return _profile_branch(creator)
    return ""


def _enrich_scope_from_course_code(scope: RecordScope) -> RecordScope:
    """Fill unit/department/specialization from catalog when only course_code is known."""
    if not scope.scope_ok or not scope.course_code:
        return scope
    if scope.unit or scope.specialization or scope.department:
        return scope
    from apps.catalog.models import Course

    qs = Course.objects.filter(code=scope.course_code, active=True)
    if scope.branch:
        qs = qs.filter(branch__iexact=scope.branch)
    course = qs.order_by("pk").first()
    if course is None:
        return scope
    return RecordScope(
        branch=scope.branch,
        unit=(course.unit or "").strip() or scope.unit,
        department=(course.department or "").strip() or scope.department,
        specialization=(course.specialization or "").strip() or scope.specialization,
        course_code=scope.course_code,
        scope_ok=True,
    )


def extract_record_scope(record: Any) -> RecordScope:
    """
    Derive branch/unit/department/specialization/course_code from supported workflow records.

    Returns ``scope_ok=False`` when branch cannot be determined safely (empty candidates).
    """
    if record is None:
        return RecordScope.unsafe()

    branch = _record_branch(record)
    if not branch:
        return RecordScope.unsafe()

    unit = (getattr(record, "unit", None) or "").strip()
    specialization = (getattr(record, "specialization", None) or "").strip()
    department = (getattr(record, "department", None) or "").strip()
    course_code = (getattr(record, "course_code", None) or "").strip()

    course = _course_from_record(record)
    if course is not None:
        unit = unit or (getattr(course, "unit", None) or "").strip()
        department = department or (getattr(course, "department", None) or "").strip()
        specialization = specialization or (getattr(course, "specialization", None) or "").strip()
        course_code = course_code or (getattr(course, "code", None) or "").strip()

    if not course_code and hasattr(record, "course_code"):
        course_code = (record.course_code or "").strip()

    creator = _creator_profile(record)
    if creator is not None:
        unit = unit or (creator.unit or "").strip()
        department = department or (creator.department or "").strip()
        specialization = specialization or (creator.specialization or "").strip()

    scope = RecordScope(
        branch=branch,
        unit=unit,
        department=department,
        specialization=specialization,
        course_code=course_code,
        scope_ok=True,
    )
    return _enrich_scope_from_course_code(scope)


def actor_scope_for_workflow(actor: AbstractBaseUser | None, record: Any) -> WorkflowActorScope:
    """Actor StaffProfile org fields plus effective role, merged with record scope."""
    record_scope = extract_record_scope(record)
    actor_role = get_effective_role_key(actor) if actor else None
    if not actor or not has_staff_profile(actor):
        return WorkflowActorScope(
            branch=record_scope.branch,
            unit=record_scope.unit,
            department=record_scope.department,
            specialization=record_scope.specialization,
            course_code=record_scope.course_code,
            actor_role=actor_role,
        )
    profile = actor.staff_profile
    return WorkflowActorScope(
        branch=_profile_branch(profile) or record_scope.branch,
        unit=(profile.unit or "").strip() or record_scope.unit,
        department=(profile.department or "").strip() or record_scope.department,
        specialization=(profile.specialization or "").strip() or record_scope.specialization,
        course_code=record_scope.course_code,
        actor_role=actor_role,
    )


def _profile_matches_record_scope(profile: StaffProfile, scope: RecordScope) -> bool:
    if not scope.scope_ok:
        return False
    if not branches_equivalent(_profile_branch(profile), scope.branch):
        return False
    if scope.specialization:
        if not _specialization_labels_match(profile.specialization, scope.specialization):
            return False
        # Specialization alone is insufficient when unit is known: test/debug
        # Program Coordinator profiles often store the specialization name as unit.
        if scope.unit:
            return _units_match_for_program_scope(scope.unit, profile.unit)
        return True
    if scope.unit:
        return leadership_unit_label_matches(scope.unit, profile.unit)
    if scope.department:
        return leadership_department_label_matches(scope.department, profile.department)
    if scope.course_code:
        return False
    return False


def user_is_in_scope_for_record(user: AbstractBaseUser | None, record: Any) -> bool:
    """
    True when user's StaffProfile aligns with the record's branch and org scope.

    Matching priority on the record: specialization, then unit, then department.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not has_staff_profile(user):
        return False
    scope = extract_record_scope(record)
    if not scope.scope_ok:
        return False
    return _profile_matches_record_scope(user.staff_profile, scope)


def user_can_assign_workflow_approver(
    actor: AbstractBaseUser | None,
    module: str,
    record: Any,
    *,
    target_role: str | None = None,
) -> bool:
    """
    Whether ``actor`` may choose workflow approvers for ``record``.

    - PC: ``DEPUTY_PC`` only.
    - HoU / HoD / ADMIN: ``ANY_IN_SCOPE_STAFF``.
    - Superuser: allowed (candidates remain record branch-scoped).
    - Non-superusers must share the record's delivery branch.
    """
    del module  # reserved for module-specific rules in integration phases
    if not actor or not getattr(actor, "is_authenticated", False):
        return False
    if getattr(actor, "is_superuser", False):
        return True
    if not has_staff_profile(actor):
        return False

    record_scope = extract_record_scope(record)
    if not record_scope.scope_ok:
        return False
    if not branches_equivalent(_profile_branch(actor.staff_profile), record_scope.branch):
        return False

    role = target_role or TARGET_ROLE_DEPUTY_PC
    if role == TARGET_ROLE_DEPUTY_PC:
        return user_effective_role_in(actor, "PROGRAM_COORDINATOR")
    if role == TARGET_ROLE_ANY_IN_SCOPE_STAFF:
        return user_effective_role_in(actor, *_UPPER_ROLES)
    return False


def _active_staff_users() -> QuerySet:
    return (
        User.objects.filter(is_active=True, staff_profile__isnull=False)
        .select_related("staff_profile", "staff_profile__role")
        .order_by("first_name", "last_name", "username")
    )


def _user_ids_for_role_key(role_key: str) -> set[int]:
    role = Role.objects.filter(key=role_key).first()
    if not role:
        return set()
    ids = set(StaffProfile.objects.filter(role=role).values_list("user_id", flat=True))
    ids |= set(UserRole.objects.filter(role=role).values_list("user_id", flat=True))
    return ids


def _users_matching_record_scope(
    users_qs: QuerySet,
    scope: RecordScope,
) -> QuerySet:
    if not scope.scope_ok:
        return User.objects.none()
    matched_ids: list[int] = []
    for user in users_qs:
        profile = getattr(user, "staff_profile", None)
        if profile is None:
            continue
        if _profile_matches_record_scope(profile, scope):
            matched_ids.append(user.pk)
    if not matched_ids:
        return User.objects.none()
    return (
        User.objects.filter(pk__in=matched_ids, is_active=True)
        .select_related("staff_profile", "staff_profile__role")
        .order_by("first_name", "last_name", "username")
    )


def _candidates_deputy_pc(scope: RecordScope) -> QuerySet:
    deputy_ids = _user_ids_for_role_key(DEPUTY_PC_ROLE_KEY)
    if not deputy_ids:
        return User.objects.none()
    qs = _active_staff_users().filter(pk__in=deputy_ids)
    return _users_matching_record_scope(qs, scope)


def _candidates_program_coordinator(scope: RecordScope) -> QuerySet:
    pc_ids = _user_ids_for_role_key(TARGET_ROLE_PROGRAM_COORDINATOR)
    if not pc_ids:
        return User.objects.none()
    qs = _active_staff_users().filter(pk__in=pc_ids)
    return _users_matching_record_scope(qs, scope)


def program_coordinator_candidates_for_record(record: Any) -> QuerySet:
    """
    Branch- and record-scoped Program Coordinators for owner initial PC selection.

    No actor permission gate — callers must validate POST ids against this queryset.
    """
    scope = extract_record_scope(record)
    if not scope.scope_ok:
        return User.objects.none()
    return _candidates_program_coordinator(scope)


def deputy_pc_candidates_for_record(
    record: Any,
    *,
    exclude_user_id: int | None = None,
) -> QuerySet:
    """
    Branch- and record-scoped Deputy Program Coordinators for workflow selection.

    No actor permission gate — callers must validate POST ids against this queryset.
    When the record scope includes a unit, unit equivalence is required in addition to
    branch/specialization matching (specialization-only match alone is insufficient).
    """
    scope = extract_record_scope(record)
    if not scope.scope_ok:
        return User.objects.none()
    qs = _candidates_deputy_pc(scope)
    if scope.unit:
        matched_ids = [
            u.pk
            for u in qs
            if _units_match_for_program_scope(scope.unit, (u.staff_profile.unit or ""))
        ]
        qs = qs.filter(pk__in=matched_ids)
    if exclude_user_id is not None:
        qs = qs.exclude(pk=exclude_user_id)
    return qs


def _candidates_any_in_scope_staff(
    actor: AbstractBaseUser,
    scope: RecordScope,
) -> QuerySet:
    if not scope.scope_ok:
        return User.objects.none()

    actor_role = get_effective_role_key(actor)
    qs = _active_staff_users()

    if getattr(actor, "is_superuser", False):
        qs = qs.filter(staff_profile__branch__iexact=scope.branch)
        if scope.unit:
            matched = [
                u.pk
                for u in qs
                if leadership_unit_label_matches(scope.unit, u.staff_profile.unit)
            ]
            return _active_staff_users().filter(pk__in=matched)
        if scope.department:
            matched = [
                u.pk
                for u in qs
                if leadership_department_label_matches(scope.department, u.staff_profile.department)
            ]
            return _active_staff_users().filter(pk__in=matched)
        return User.objects.none()

    if actor_role == "HOU":
        actor_unit = (actor.staff_profile.unit or "").strip()
        if not actor_unit or not scope.unit:
            return User.objects.none()
        if not branches_equivalent(_profile_branch(actor.staff_profile), scope.branch):
            return User.objects.none()
        if not leadership_unit_label_matches(scope.unit, actor_unit):
            return User.objects.none()
        matched = [
            u.pk
            for u in qs
            if branches_equivalent(_profile_branch(u.staff_profile), scope.branch)
            and leadership_unit_label_matches(scope.unit, u.staff_profile.unit)
        ]
        return _active_staff_users().filter(pk__in=matched)

    if actor_role == "HOD":
        actor_department = (actor.staff_profile.department or "").strip()
        if not actor_department:
            return User.objects.none()
        if not branches_equivalent(_profile_branch(actor.staff_profile), scope.branch):
            return User.objects.none()
        if scope.department and not leadership_department_label_matches(
            scope.department, actor_department
        ):
            return User.objects.none()
        matched = [
            u.pk
            for u in qs
            if branches_equivalent(_profile_branch(u.staff_profile), scope.branch)
            and leadership_department_label_matches(actor_department, u.staff_profile.department)
        ]
        return _active_staff_users().filter(pk__in=matched)

    if actor_role == "ADMIN":
        matched = [
            u.pk
            for u in qs
            if branches_equivalent(_profile_branch(u.staff_profile), scope.branch)
        ]
        return _active_staff_users().filter(pk__in=matched)

    return User.objects.none()


def candidate_staff_for_workflow_selection(
    actor: AbstractBaseUser | None,
    module: str,
    record: Any,
    target_role: str,
    purpose: str | None = None,
) -> QuerySet:
    """
    Active staff users eligible for workflow approver selection.

    Always requires StaffProfile, active user, and record branch match.
    Returns empty queryset when scope is unsafe or actor lacks permission.
    """
    del purpose  # reserved for integration-phase audit labels
    if not user_can_assign_workflow_approver(actor, module, record, target_role=target_role):
        return User.objects.none()

    scope = extract_record_scope(record)
    if not scope.scope_ok:
        return User.objects.none()

    if target_role == TARGET_ROLE_DEPUTY_PC:
        return _candidates_deputy_pc(scope)
    if target_role == TARGET_ROLE_ANY_IN_SCOPE_STAFF:
        return _candidates_any_in_scope_staff(actor, scope)
    return User.objects.none()
