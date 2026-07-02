"""Branch + unit scope helpers for invigilation cycles."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser

from apps.accounts.models import StaffProfile
from apps.exams_invigilation.models import InvigilationCycle
from apps.final_year_projects.org import units_equivalent


def profile_has_branch(profile: StaffProfile | None) -> bool:
    return bool(profile and (profile.branch or "").strip())


def profile_matches_cycle_scope(profile: StaffProfile | None, cycle: InvigilationCycle) -> bool:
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


def cycle_scope_subtitle(cycle: InvigilationCycle) -> str:
    parts = [cycle.unit, cycle.get_branch_display()]
    if cycle.semester:
        parts.append(cycle.semester)
    return " · ".join(part for part in parts if part)


def visible_cycles_for_user(user: AbstractBaseUser | None, *, limit: int = 400) -> list[InvigilationCycle]:
    if not user or not getattr(user, "is_authenticated", False):
        return []
    qs = InvigilationCycle.objects.select_related("created_by").order_by("-created_at")
    if user.is_superuser:
        return list(qs[:limit])
    profile = getattr(user, "staff_profile", None)
    if not profile or not profile_has_branch(profile):
        return []
    branch = profile.branch.strip()
    candidates = qs.filter(branch=branch)[: limit * 2]
    return [cycle for cycle in candidates if profile_matches_cycle_scope(profile, cycle)][:limit]


def published_cycles_for_user(user: AbstractBaseUser | None, *, limit: int = 50) -> list[InvigilationCycle]:
    cycles = visible_cycles_for_user(user, limit=limit * 2)
    return [c for c in cycles if c.is_published][:limit]
