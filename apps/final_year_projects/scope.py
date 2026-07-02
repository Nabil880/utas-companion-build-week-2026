"""Branch- and role-aware queryset helpers for Final Year Projects."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.db.models import Count, Q, QuerySet

from apps.accounts.role_resolution import get_effective_role_key, user_effective_role_in

from . import permissions as perm
from .models import FYPTemplate, FYPUnitCycle
from .org import units_equivalent

_VISIBLE_TEMPLATE_LIMIT = 400
_VISIBLE_CYCLE_LIMIT = 200


def _base_templates_qs() -> QuerySet[FYPTemplate]:
    return FYPTemplate.objects.select_related("created_by", "workflow", "unit_cycle").prefetch_related(
        "project_coordinators__user",
        "panel_memberships__user",
        "supervisor_assignments__supervisor",
    )


def _base_cycles_qs() -> QuerySet[FYPUnitCycle]:
    return FYPUnitCycle.objects.select_related("created_by").annotate(
        specialization_count=Count("specialization_records", distinct=True),
    )


def visible_templates_qs(user: AbstractBaseUser) -> QuerySet[FYPTemplate]:
    """
    Templates the user may view, scoped at the database where practical and
    refined with existing permission checks (unit/specialization equivalence).
    """
    if not user or not getattr(user, "is_authenticated", False):
        return FYPTemplate.objects.none()

    if user.is_superuser:
        return _base_templates_qs().order_by("-created_at")

    profile = getattr(user, "staff_profile", None)
    access_q = Q(created_by=user)
    access_q |= Q(project_coordinators__user=user)
    access_q |= Q(panel_memberships__user=user)
    access_q |= Q(supervisor_assignments__supervisor=user)

    if profile:
        branch = (profile.branch or "").strip()
        if branch and user_effective_role_in(user, "PROGRAM_COORDINATOR", "HOU", "HOD"):
            access_q |= Q(branch=branch)
        if branch and get_effective_role_key(user) == "UNIT_PROJECT_COORDINATOR":
            access_q |= Q(branch=branch)

    candidate_pks: list[int] = []
    candidates = (
        _base_templates_qs()
        .filter(access_q)
        .distinct()
        .order_by("-created_at")[: _VISIBLE_TEMPLATE_LIMIT * 3]
    )
    for template in candidates:
        if perm.user_may_view_template(user, template):
            candidate_pks.append(template.pk)
        if len(candidate_pks) >= _VISIBLE_TEMPLATE_LIMIT:
            break

    if not candidate_pks:
        return FYPTemplate.objects.none()

    return _base_templates_qs().filter(pk__in=candidate_pks).order_by("-created_at")


def visible_templates_list(user: AbstractBaseUser, *, limit: int = 400) -> list[FYPTemplate]:
    return list(visible_templates_qs(user).order_by("-created_at")[:limit])


def visible_unit_cycles_qs(user: AbstractBaseUser) -> QuerySet[FYPUnitCycle]:
    if not user or not getattr(user, "is_authenticated", False):
        return FYPUnitCycle.objects.none()

    if user.is_superuser:
        return _base_cycles_qs().order_by("-created_at")[:_VISIBLE_CYCLE_LIMIT]

    cycle_ids: set[int] = set()
    for template in visible_templates_qs(user).select_related("unit_cycle")[:_VISIBLE_TEMPLATE_LIMIT]:
        if template.unit_cycle_id:
            cycle_ids.add(template.unit_cycle_id)

    profile = getattr(user, "staff_profile", None)
    if profile:
        branch = (profile.branch or "").strip()
        unit = (profile.unit or "").strip()

        if branch and get_effective_role_key(user) == "UNIT_PROJECT_COORDINATOR" and unit:
            for cycle in _base_cycles_qs().filter(branch=branch)[:_VISIBLE_CYCLE_LIMIT]:
                if units_equivalent(cycle.unit, unit):
                    cycle_ids.add(cycle.pk)

        if branch and user_effective_role_in(user, "PROGRAM_COORDINATOR") and unit:
            spec = (profile.specialization or "").strip()
            for cycle in _base_cycles_qs().filter(branch=branch)[:_VISIBLE_CYCLE_LIMIT]:
                if not units_equivalent(cycle.unit, unit):
                    continue
                children = cycle.specialization_records.all()
                if not spec:
                    if children.exists():
                        cycle_ids.add(cycle.pk)
                else:
                    for child in children:
                        if perm.template_specialization_matches_pc(child, profile):
                            cycle_ids.add(cycle.pk)
                            break

        if branch and user_effective_role_in(user, "HOU") and unit:
            for cycle in _base_cycles_qs().filter(branch=branch)[:_VISIBLE_CYCLE_LIMIT]:
                if units_equivalent(cycle.unit, unit):
                    cycle_ids.add(cycle.pk)

        if branch and user_effective_role_in(user, "HOD"):
            for cycle in _base_cycles_qs().filter(branch=branch)[:_VISIBLE_CYCLE_LIMIT]:
                cycle_ids.add(cycle.pk)

    if not cycle_ids:
        return FYPUnitCycle.objects.none()

    visible_ids: list[int] = []
    for cycle in _base_cycles_qs().filter(pk__in=cycle_ids).order_by("-created_at"):
        if perm.user_may_view_unit_cycle(user, cycle):
            visible_ids.append(cycle.pk)
        if len(visible_ids) >= _VISIBLE_CYCLE_LIMIT:
            break

    return _base_cycles_qs().filter(pk__in=visible_ids).order_by("-created_at")
