"""Specialization dashboard cards (minimal C2+ navigation)."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.urls import reverse

from . import permissions as perm
from .home import user_fyp_role_flags
from .models import FYPTemplate, FYPUnitCycle


def specialization_dashboard_title(template: FYPTemplate) -> str:
    from .cycle_display import specialization_year_label

    year_label = specialization_year_label(
        semester=template.semester,
        academic_year=template.academic_year,
    )
    return f"{template.specialization} FYP {year_label}"


def _card(*, key: str, title: str, description: str, url: str, badge: int | None = None) -> dict:
    return {
        "key": key,
        "title": title,
        "description": description,
        "url": url,
        "badge": badge,
    }


def user_may_access_cycle_setup(user: AbstractBaseUser, template: FYPTemplate) -> bool:
    """Legacy template admin — superuser only."""
    return bool(user.is_superuser)


def user_may_manage_level_project_coordinators(
    user: AbstractBaseUser, template: FYPTemplate
) -> bool:
    """UPC / PC / superuser may assign level project coordinators."""
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if not perm.user_may_view_template(user, template):
        return False
    if perm.user_is_upc_for_template(user, template):
        return True
    if perm.user_is_program_coordinator_for_template(user, template):
        return True
    return False


def build_specialization_primary_cards(
    user: AbstractBaseUser,
    *,
    cycle: FYPUnitCycle,
    template: FYPTemplate,
    metrics: dict,
) -> list[dict]:
    """Large Proposals / Workspaces cards only."""
    flags = user_fyp_role_flags(user)
    cycle_pk = cycle.pk
    template_pk = template.pk
    proposals_url = reverse(
        "final_year_projects:specialization_proposals",
        args=[cycle_pk, template_pk],
    )
    workspaces_url = reverse(
        "final_year_projects:specialization_workspaces",
        args=[cycle_pk, template_pk],
    )

    if flags["supervisor"] and not (flags["superuser"] or flags["pc"] or flags["upc"]):
        proposals_desc = "Your assigned proposal requests and submissions."
        workspaces_desc = "Student assignments and project workspaces."
    elif flags["level_pc"] and not (flags["superuser"] or flags["pc"] or flags["upc"]):
        proposals_desc = "Proposal status for your assigned level."
        workspaces_desc = "Project workspaces for your level."
    else:
        proposals_desc = "Supervisor proposals and proposal requests."
        workspaces_desc = "Active projects and student assignments."

    return [
        _card(
            key="proposals",
            title="Proposals",
            description=proposals_desc,
            url=proposals_url,
            badge=metrics.get("awaiting_supervisor_submission") or None,
        ),
        _card(
            key="workspaces",
            title="Workspaces",
            description=workspaces_desc,
            url=workspaces_url,
            badge=metrics.get("active_workspaces") or None,
        ),
    ]


def build_specialization_action_cards(
    user: AbstractBaseUser,
    *,
    cycle: FYPUnitCycle,
    template: FYPTemplate,
    metrics: dict,
) -> list[dict]:
    """Backward-compatible alias — primary cards only."""
    return build_specialization_primary_cards(
        user, cycle=cycle, template=template, metrics=metrics
    )
