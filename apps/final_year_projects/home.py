"""Cycle-first FYP module home (C1)."""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser
from django.urls import reverse

from apps.workflows.models import Task

from . import cycle_services
from . import permissions as perm
from .cycle_display import cycle_term_label, staff_cycle_status_badge, staff_cycle_status_label
from .scope import visible_unit_cycles_qs
from .tasks import (
    TASK_ASSESSMENT_PLAN,
    TASK_COORDINATOR_DECISION,
    TASK_HOU,
    TASK_HOU_PROPOSAL_RETURNED,
    TASK_INTERIM_MARKS,
    TASK_PANEL,
    TASK_STUDENT_CORRECTION_APPLY,
    TASK_STUDENT_CORRECTION_LPC_REVIEW,
    TASK_SUPERVISOR,
    TASK_SUPERVISOR_REVISION,
)


def _open_fyp_tasks_qs(user: AbstractBaseUser):
    qs = Task.objects.filter(
        assigned_to=user,
        status__in=("TODO", "DOING"),
        workflow__workflow_type="FYP_TEMPLATE",
    ).exclude(task_type=TASK_ASSESSMENT_PLAN)
    if getattr(settings, "FYP_ENABLE_ADVANCED_WORKFLOW", False):
        return qs
    sup = getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False)
    panel = sup and getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False)
    coordinator = (
        getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False)
        and getattr(settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False)
    )
    hou = (
        getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False)
        and getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False)
    )
    student = getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False)
    allowed_types = []
    if sup:
        allowed_types.append(TASK_SUPERVISOR)
        allowed_types.append(TASK_SUPERVISOR_REVISION)
    if panel:
        allowed_types.append(TASK_PANEL)
    if coordinator:
        allowed_types.append(TASK_COORDINATOR_DECISION)
    if hou:
        allowed_types.extend([TASK_HOU, TASK_HOU_PROPOSAL_RETURNED])
        allowed_types.extend(
            [TASK_STUDENT_CORRECTION_LPC_REVIEW, TASK_STUDENT_CORRECTION_APPLY]
        )
    if student:
        allowed_types.append(TASK_INTERIM_MARKS)
    if not allowed_types:
        return qs.none()
    return qs.filter(task_type__in=allowed_types)


def user_fyp_role_flags(user: AbstractBaseUser) -> dict[str, bool]:
    from apps.accounts.role_resolution import get_effective_role_key, user_effective_role_in
    from .models import FYPTemplateProjectCoordinator, FYPSupervisorAssignment

    if not user or not getattr(user, "is_authenticated", False):
        return {}
    flags = {
        "superuser": bool(user.is_superuser),
        "pc": False,
        "upc": False,
        "hou": False,
        "hod": False,
        "level_pc": False,
        "supervisor": False,
    }
    if user.is_superuser:
        flags["pc"] = True
        flags["upc"] = True
        flags["hou"] = True
        flags["hod"] = True
        flags["level_pc"] = True
        flags["supervisor"] = True
        return flags
    flags["pc"] = user_effective_role_in(user, "PROGRAM_COORDINATOR")
    flags["upc"] = get_effective_role_key(user) == "UNIT_PROJECT_COORDINATOR"
    flags["hou"] = user_effective_role_in(user, "HOU")
    flags["hod"] = user_effective_role_in(user, "HOD")
    flags["level_pc"] = FYPTemplateProjectCoordinator.objects.filter(user=user).exists()
    flags["supervisor"] = FYPSupervisorAssignment.objects.filter(supervisor=user).exists()
    return flags


def build_cycle_home_rows(user: AbstractBaseUser) -> list[dict]:
    rows: list[dict] = []
    for cycle in visible_unit_cycles_qs(user):
        is_empty = cycle_services.cycle_is_empty(cycle)
        from .models import FYPUnitCycle

        can_delete = cycle_services.cycle_is_deletable(user, cycle)
        can_archive = (
            user.is_superuser
            and perm.user_may_archive_unit_cycle(user, cycle)
            and cycle.status != FYPUnitCycle.STATUS_ARCHIVED
            and not can_delete
        )
        can_purge = cycle_services.cycle_is_purgeable(user, cycle)
        rows.append(
            {
                "cycle": cycle,
                "term_label": cycle_term_label(
                    semester=cycle.semester, academic_year=cycle.academic_year
                ),
                "status_label": staff_cycle_status_label(cycle),
                "status_badge": staff_cycle_status_badge(cycle),
                "show_status": cycle.status == FYPUnitCycle.STATUS_ARCHIVED,
                "specialization_count": getattr(cycle, "specialization_count", None)
                or cycle.specialization_records.count(),
                "open_url": reverse("final_year_projects:cycle_detail", args=[cycle.pk]),
                "can_delete": can_delete,
                "can_archive": can_archive,
                "can_purge": can_purge,
                "delete_blocked_message": cycle_services.cycle_delete_blocked_message(cycle)
                if not can_delete and perm.user_may_delete_unit_cycle(user, cycle)
                else "",
                "read_only": not perm.user_may_create_unit_cycle(user) and not user.is_superuser,
            }
        )
    return rows


def home_empty_message(user: AbstractBaseUser, cycle_rows: list[dict]) -> str:
    if cycle_rows:
        return ""
    flags = user_fyp_role_flags(user)
    if flags.get("superuser"):
        return "No FYP cycles yet. Create a new cycle to get started."
    if flags.get("upc"):
        return "No FYP cycles in your unit yet. Create a new cycle when ready."
    if flags.get("supervisor"):
        return "No FYP cycles with your assignments yet."
    if flags.get("level_pc"):
        return "No FYP cycles for your level coordinator assignments yet."
    if flags.get("hou"):
        return "No FYP cycles in your unit yet."
    if flags.get("hod"):
        return "No FYP cycles in your branch yet."
    if _open_fyp_tasks_qs(user).exists():
        return ""
    return "No FYP cycles available for your scope yet."
