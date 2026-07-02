"""Conservative Ejada KR reviewer resolution (Phase 1E-B, branch-scoped Phase 2A)."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser

from apps.accounts.models import StaffProfile
from apps.ejada.models import EjadaKeyResult
from apps.ejada.scope import profile_matches_cycle_scope

REVIEWER_ROLE_KEY_MAP: dict[str, str] = {
    "HOU": "HOU",
    "PROGRAM_COORDINATOR": "PROGRAM_COORDINATOR",
    "REGISTRAR": "REGISTRAR",
    "DEPT_REGISTRAR": "DEPT_REGISTRAR",
}


def resolve_reviewer_user(kr: EjadaKeyResult) -> AbstractBaseUser | None:
    if kr.reviewer_user_id:
        return kr.reviewer_user

    raw_key = (kr.reviewer_role_key or "").strip().upper()
    if not raw_key:
        return None

    role_key = REVIEWER_ROLE_KEY_MAP.get(raw_key)
    if not role_key:
        return None

    plan = kr.objective.staff_plan
    cycle = plan.cycle
    cycle_branch = (cycle.branch or "").strip()
    if not cycle_branch:
        return None

    candidates = (
        StaffProfile.objects.filter(role__key=role_key, user__is_active=True, branch=cycle_branch)
        .select_related("user")
        .order_by("pk")
    )
    matched = [profile for profile in candidates if profile_matches_cycle_scope(profile, cycle)]
    if len(matched) == 1:
        return matched[0].user
    return None


def eligible_reviewer_profiles_for_cycle(cycle) -> list[StaffProfile]:
    cycle_branch = (cycle.branch or "").strip()
    if not cycle_branch:
        return []
    profiles = (
        StaffProfile.objects.filter(user__is_active=True, branch=cycle_branch)
        .select_related("user", "role")
        .order_by("name", "pk")
    )
    return [profile for profile in profiles if profile_matches_cycle_scope(profile, cycle)]
