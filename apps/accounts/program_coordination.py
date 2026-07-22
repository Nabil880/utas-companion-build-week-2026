"""
HoU Manage Program Coordination (SPEC-LEAD RESET-B1).

Updates StaffProfile.role and StaffProfile.specialization only — workflows continue
to use StaffProfile + effective-role resolution as the source of truth.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractBaseUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from apps.accounts.committee_branch_scope import branches_equivalent, normalize_branch_value
from apps.accounts.models import Role, StaffProfile
from apps.accounts.role_policy import has_staff_profile
from apps.accounts.role_resolution import user_effective_role_in
from apps.catalog.leadership_course_scope import (
    get_courses_for_branch,
    get_courses_for_unit,
    leadership_unit_label_matches,
)
from apps.workflows.audit_log import AuditScopeSnapshot, create_audit_log

User = get_user_model()

PC_ROLE_KEY = "PROGRAM_COORDINATOR"
DEPUTY_PC_ROLE_KEY = "DEPUTY_PC"


@dataclass(frozen=True)
class CoordinationWarning:
    level: str  # "warning" | "info"
    message: str


def user_may_access_manage_program_coordination_page(user: AbstractBaseUser | None) -> bool:
    """Whether the user may open Manage Program Coordination."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if not has_staff_profile(user):
        return False
    if not user_effective_role_in(user, "HOU"):
        return False
    profile = user.staff_profile
    return bool(normalize_branch_value(profile.branch) and (profile.unit or "").strip())


def user_can_manage_program_coordination_scope(
    user: AbstractBaseUser | None,
    branch: str,
    unit: str,
) -> bool:
    """Whether ``user`` may edit staff profiles for ``branch`` + ``unit``."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if not has_staff_profile(user) or not user_effective_role_in(user, "HOU"):
        return False
    profile = user.staff_profile
    branch_norm = normalize_branch_value(branch)
    unit_strip = (unit or "").strip()
    if not branch_norm or not unit_strip:
        return False
    if not branches_equivalent(profile.branch, branch_norm):
        return False
    return leadership_unit_label_matches(unit_strip, profile.unit)


def resolve_manage_program_coordination_scope(user: AbstractBaseUser, request) -> dict | None:
    """
    Resolve branch/unit for the management page.

    Superuser: from GET/POST when both provided; otherwise selector mode.
    HoU: fixed to own StaffProfile branch + unit.
    """
    if getattr(user, "is_superuser", False):
        branch = normalize_branch_value(
            (request.POST.get("branch") or request.GET.get("branch") or "").strip()
        )
        unit = (request.POST.get("unit") or request.GET.get("unit") or "").strip()
        if branch and unit:
            return {"mode": "SELECTED", "branch": branch, "unit": unit}
        return {"mode": "SELECT", "branch": "", "unit": ""}

    if not has_staff_profile(user) or not user_effective_role_in(user, "HOU"):
        return None

    profile = user.staff_profile
    branch = normalize_branch_value(profile.branch)
    unit = (profile.unit or "").strip()
    if not branch or not unit:
        return None
    if not user_can_manage_program_coordination_scope(user, branch, unit):
        return None
    return {"mode": "HOU", "branch": branch, "unit": unit}


def unit_choices_for_branch(branch: str) -> list[str]:
    """Distinct unit labels from active courses and staff profiles."""
    branch_norm = normalize_branch_value(branch)
    if not branch_norm:
        return []
    units: set[str] = set()
    for unit in get_courses_for_branch(branch_norm).values_list("unit", flat=True):
        label = (unit or "").strip()
        if label:
            units.add(label)
    for unit in StaffProfile.objects.filter(branch__iexact=branch_norm).values_list(
        "unit", flat=True
    ):
        label = (unit or "").strip()
        if label:
            units.add(label)
    return sorted(units, key=lambda value: value.lower())


def _profile_in_management_unit(profile: StaffProfile, branch_norm: str, unit_ref: str) -> bool:
    if not branches_equivalent(profile.branch, branch_norm):
        return False
    return leadership_unit_label_matches(unit_ref, profile.unit)


def staff_profiles_for_management_scope(branch: str, unit: str) -> list[StaffProfile]:
    """Active staff profiles in branch + unit (EECE alias aware)."""
    branch_norm = normalize_branch_value(branch)
    unit_strip = (unit or "").strip()
    if not branch_norm or not unit_strip:
        return []

    profiles: list[StaffProfile] = []
    qs = (
        StaffProfile.objects.filter(user__is_active=True)
        .select_related("user", "role")
        .order_by("name")
    )
    for profile in qs:
        if _profile_in_management_unit(profile, branch_norm, unit_strip):
            profiles.append(profile)
    return profiles


def specialization_choices_for_scope(branch: str, unit: str, *, extra: str = "") -> list[str]:
    """Distinct specialization labels from catalog courses and in-scope staff profiles."""
    branch_norm = normalize_branch_value(branch)
    unit_strip = (unit or "").strip()
    labels: set[str] = set()
    if branch_norm and unit_strip:
        for spec in get_courses_for_unit(unit_strip, branch=branch_norm).values_list(
            "specialization", flat=True
        ):
            label = (spec or "").strip()
            if label:
                labels.add(label)
        for profile in staff_profiles_for_management_scope(branch_norm, unit_strip):
            label = (profile.specialization or "").strip()
            if label:
                labels.add(label)
    extra_label = (extra or "").strip()
    if extra_label:
        labels.add(extra_label)
    return sorted(labels, key=lambda value: value.lower())


def specialization_allowed_for_scope(
    branch: str,
    unit: str,
    specialization: str,
    *,
    current_value: str = "",
) -> bool:
    spec = (specialization or "").strip()
    current = (current_value or "").strip()
    if not spec:
        return True
    if spec == current:
        return True
    return spec in specialization_choices_for_scope(branch, unit, extra=current)


def filter_staff_rows(
    profiles: list[StaffProfile],
    *,
    query: str = "",
    specialization: str = "",
    role_key: str = "",
) -> list[StaffProfile]:
    q = (query or "").strip().lower()
    spec_filter = (specialization or "").strip()
    role_filter = (role_key or "").strip().upper()

    rows: list[StaffProfile] = []
    for profile in profiles:
        if spec_filter and (profile.specialization or "").strip() != spec_filter:
            continue
        if role_filter:
            key = getattr(getattr(profile, "role", None), "key", None) or ""
            if key.upper() != role_filter:
                continue
        if q:
            haystack = " ".join(
                chunk
                for chunk in [
                    profile.name,
                    profile.email,
                    getattr(profile.user, "email", ""),
                    getattr(profile.user, "username", ""),
                    profile.designation,
                    (profile.specialization or ""),
                    getattr(getattr(profile, "role", None), "name", ""),
                ]
                if chunk
            ).lower()
            if q not in haystack:
                continue
        rows.append(profile)
    return rows


def build_coordination_warnings(branch: str, unit: str) -> list[CoordinationWarning]:
    """Read-only warnings for duplicate/missing PC and Deputy PC by specialization."""
    branch_norm = normalize_branch_value(branch)
    unit_strip = (unit or "").strip()
    if not branch_norm or not unit_strip:
        return []

    specs: set[str] = set()
    for profile in staff_profiles_for_management_scope(branch_norm, unit_strip):
        label = (profile.specialization or "").strip()
        if label:
            specs.add(label)
    for label in specialization_choices_for_scope(branch_norm, unit_strip):
        if label:
            specs.add(label)

    by_spec_pc: dict[str, list[str]] = {}
    by_spec_deputy: dict[str, list[str]] = {}
    for profile in staff_profiles_for_management_scope(branch_norm, unit_strip):
        spec = (profile.specialization or "").strip()
        if not spec:
            continue
        role_key = getattr(getattr(profile, "role", None), "key", None) or ""
        if role_key == PC_ROLE_KEY:
            by_spec_pc.setdefault(spec, []).append(profile.name)
        elif role_key == DEPUTY_PC_ROLE_KEY:
            by_spec_deputy.setdefault(spec, []).append(profile.name)

    warnings: list[CoordinationWarning] = []
    for spec in sorted(specs, key=lambda value: value.lower()):
        pc_names = by_spec_pc.get(spec, [])
        deputy_names = by_spec_deputy.get(spec, [])
        if len(pc_names) > 1:
            warnings.append(
                CoordinationWarning(
                    level="warning",
                    message=(
                        f"Multiple Program Coordinators for {spec}: "
                        + ", ".join(pc_names)
                    ),
                )
            )
        if len(deputy_names) > 1:
            warnings.append(
                CoordinationWarning(
                    level="warning",
                    message=(
                        f"Multiple Deputy Program Coordinators for {spec}: "
                        + ", ".join(deputy_names)
                    ),
                )
            )
        if not pc_names:
            warnings.append(
                CoordinationWarning(
                    level="info",
                    message=f"No Program Coordinator assigned for {spec}.",
                )
            )
        if not deputy_names:
            warnings.append(
                CoordinationWarning(
                    level="info",
                    message=f"No Deputy Program Coordinator assigned for {spec}.",
                )
            )
    return warnings


def get_staff_profile_for_management_edit(
    user: AbstractBaseUser,
    staff_user_id: int,
    branch: str,
    unit: str,
) -> StaffProfile:
    if not user_can_manage_program_coordination_scope(user, branch, unit):
        raise PermissionDenied("You may not manage program coordination for that scope.")
    try:
        staff_user = User.objects.get(pk=staff_user_id, is_active=True)
    except User.DoesNotExist as exc:
        raise ValidationError("Selected staff member is not active or does not exist.") from exc
    try:
        profile = staff_user.staff_profile
    except StaffProfile.DoesNotExist as exc:
        raise ValidationError("Selected staff member must have a staff profile.") from exc
    branch_norm = normalize_branch_value(branch)
    if not _profile_in_management_unit(profile, branch_norm, unit):
        raise ValidationError("Selected staff member is outside your branch and unit scope.")
    return profile


@transaction.atomic
def update_staff_program_coordination_profile(
    *,
    actor: AbstractBaseUser,
    staff_profile: StaffProfile,
    role: Role | None,
    specialization: str,
    branch: str,
    unit: str,
) -> StaffProfile:
    """Update role and specialization with central audit logging."""
    branch_norm = normalize_branch_value(branch)
    unit_strip = (unit or "").strip()
    if not user_can_manage_program_coordination_scope(actor, branch_norm, unit_strip):
        raise PermissionDenied("You may not manage program coordination for that scope.")

    spec_new = (specialization or "").strip()
    if not specialization_allowed_for_scope(
        branch_norm,
        unit_strip,
        spec_new,
        current_value=staff_profile.specialization or "",
    ):
        raise ValidationError("Selected specialization is not in scope for this branch and unit.")

    old_role = staff_profile.role
    old_role_id = old_role.pk if old_role else None
    old_role_label = old_role.name if old_role else ""
    old_spec = (staff_profile.specialization or "").strip()

    new_role_id = role.pk if role else None
    new_role_label = role.name if role else ""

    role_changed = old_role_id != new_role_id
    spec_changed = old_spec != spec_new

    if not role_changed and not spec_changed:
        return staff_profile

    if role_changed:
        staff_profile.role = role
    if spec_changed:
        staff_profile.specialization = spec_new

    update_fields = []
    if role_changed:
        update_fields.append("role")
    if spec_changed:
        update_fields.append("specialization")
    staff_profile.save(update_fields=update_fields)

    scope = AuditScopeSnapshot(
        branch=branch_norm,
        unit=unit_strip,
        specialization=spec_new or old_spec,
    )
    if role_changed:
        create_audit_log(
            actor,
            "STAFF_PROFILE_ROLE_UPDATED_BY_HOU",
            "StaffProfile",
            staff_profile.pk,
            before={
                "staff_user_id": staff_profile.user_id,
                "old_role_id": old_role_id,
                "old_role_label": old_role_label,
            },
            after={
                "staff_user_id": staff_profile.user_id,
                "new_role_id": new_role_id,
                "new_role_label": new_role_label,
                "branch": branch_norm,
                "unit": unit_strip,
                "actor_id": actor.pk,
            },
            scope=scope,
        )
    if spec_changed:
        create_audit_log(
            actor,
            "STAFF_PROFILE_SPECIALIZATION_UPDATED_BY_HOU",
            "StaffProfile",
            staff_profile.pk,
            before={
                "staff_user_id": staff_profile.user_id,
                "old_specialization": old_spec,
            },
            after={
                "staff_user_id": staff_profile.user_id,
                "new_specialization": spec_new,
                "branch": branch_norm,
                "unit": unit_strip,
                "actor_id": actor.pk,
            },
            scope=scope,
        )
    return staff_profile


def required_role_keys_present() -> dict[str, bool]:
    keys = {row.key for row in Role.objects.filter(key__in=[PC_ROLE_KEY, DEPUTY_PC_ROLE_KEY])}
    return {
        PC_ROLE_KEY: PC_ROLE_KEY in keys,
        DEPUTY_PC_ROLE_KEY: DEPUTY_PC_ROLE_KEY in keys,
    }
