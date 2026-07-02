"""Ejada branch + unit scope helpers (Phase 2A)."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser

from apps.accounts.models import StaffProfile
from apps.ejada.models import EjadaCycle
from apps.final_year_projects.org import units_equivalent


def profile_has_ejada_branch(profile: StaffProfile | None) -> bool:
    return bool(profile and (profile.branch or "").strip())


def profile_matches_cycle_scope(profile: StaffProfile | None, cycle: EjadaCycle) -> bool:
    """
    Strict Ejada scope: unit equivalence + exact branch match.
    Blank profile branch never matches a branch-scoped cycle.
    """
    if not profile:
        return False
    if not units_equivalent(profile.unit, cycle.unit):
        return False
    cycle_branch = (cycle.branch or "").strip()
    if not cycle_branch:
        return False
    profile_branch = (profile.branch or "").strip()
    if not profile_branch:
        return False
    return profile_branch == cycle_branch


def cycle_scope_subtitle(cycle: EjadaCycle) -> str:
    parts = [cycle.unit, cycle.get_branch_display()]
    if cycle.semester:
        parts.append(cycle.semester)
    return " · ".join(part for part in parts if part)


def visible_cycles_for_user(user: AbstractBaseUser | None, *, limit: int = 400) -> list[EjadaCycle]:
    if not user or not getattr(user, "is_authenticated", False):
        return []
    qs = EjadaCycle.objects.select_related("created_by").order_by("-created_at")
    if user.is_superuser:
        return list(qs[:limit])
    profile = getattr(user, "staff_profile", None)
    if not profile or not profile_has_ejada_branch(profile):
        return []
    branch = profile.branch.strip()
    candidates = qs.filter(branch=branch)[: limit * 2]
    return [cycle for cycle in candidates if profile_matches_cycle_scope(profile, cycle)][:limit]


def blank_unit_staff_for_cycle_unit(cycle: EjadaCycle) -> list[StaffProfile]:
    """Active staff in the cycle branch with blank unit (skipped for Ejada issuance)."""
    cycle_branch = (cycle.branch or "").strip()
    if not cycle_branch:
        return []
    rows: list[StaffProfile] = []
    for profile in StaffProfile.objects.filter(user__is_active=True, branch=cycle_branch).select_related(
        "user"
    ).order_by("name"):
        if (profile.unit or "").strip():
            continue
        rows.append(profile)
    return rows


def blank_branch_staff_for_cycle_unit(cycle: EjadaCycle) -> list[StaffProfile]:
    """Active staff in the cycle unit with blank branch (skipped for Ejada issuance)."""
    cycle_branch = (cycle.branch or "").strip()
    if not cycle_branch:
        return []
    rows: list[StaffProfile] = []
    for profile in StaffProfile.objects.filter(user__is_active=True).select_related("user").order_by("name"):
        if not units_equivalent(profile.unit, cycle.unit):
            continue
        if (profile.branch or "").strip():
            continue
        rows.append(profile)
    return rows
