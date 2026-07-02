"""
Level-grouped workspace cards for specialization workspaces page (C4/C6A).

C6A prefers persisted ``FYPProjectWorkspace`` records created after HoU approval
and student assignment.
"""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.db.models import Count, Prefetch
from django.urls import reverse

from . import permissions as perm
from . import workspace_services
from .assessment_plan_services import assessment_plan_status_label, get_assessment_plan_for_template
from .models import (
    FYPProjectWorkspace,
    FYPProjectWorkspaceStatus,
    FYPTemplate,
    FYPUnitCycle,
    ProjectCoordinatorLevel,
)
from .proposals_display import (
    _coordinator_display_name,
    _scoped_assignments,
    user_sees_all_template_proposals,
)
from .specialization_dashboard import specialization_dashboard_title
from .workspace_eligibility import (
    pending_workspace_proposal_count,
    proposal_is_pending_workspace,
    proposal_is_workspace_ready,
    workspace_ready_proposals_qs,
)

LOGBOOK_STATUS_EMPTY = "Logbook entries: 0"
SUPERVISOR_MARKS_STATUS_PLACEHOLDER = "Coming later"
WORKSPACE_STATUS_LABEL = "Active"
WORKSPACE_PENDING_SYNC_LABEL = "Pending workspace sync"
WORKSPACE_EMPTY_LEVEL_MESSAGE = (
    "No active workspaces for this level yet. Workspaces appear after HoU approval "
    "and student assignment."
)


def _student_summary_from_workspace(workspace: FYPProjectWorkspace) -> str:
    students = list(workspace.proposal.students.all()[:3])
    names = [s.student_name or s.student_id for s in students]
    if not names:
        return "—"
    if workspace.student_count > 3:
        return f"{', '.join(names)}, +{workspace.student_count - 3} more"
    return ", ".join(names)


def _filter_workspaces_for_user(
    user: AbstractBaseUser, template: FYPTemplate, workspaces: list[FYPProjectWorkspace]
) -> list[FYPProjectWorkspace]:
    if user_sees_all_template_proposals(user, template):
        return workspaces
    if perm.user_is_assigned_supervisor(user, template) and not (
        user.is_superuser
        or perm.user_is_program_coordinator_for_template(user, template)
        or perm.user_is_upc_for_template(user, template)
        or perm.user_is_assigned_project_coordinator(user, template)
    ):
        return [ws for ws in workspaces if ws.supervisor_id == user.id]
    visible_levels = {
        row.level
        for row in template.project_coordinators.filter(user=user).only("level")
    }
    if visible_levels:
        return [ws for ws in workspaces if ws.level in visible_levels]
    return workspaces


def build_workspace_card_action(
    user: AbstractBaseUser,
    *,
    workspace: FYPProjectWorkspace,
    template: FYPTemplate,
    read_only: bool,
) -> dict:
    if read_only or not perm.user_may_view_project_workspace(user, workspace):
        return {
            "label": "View details coming later",
            "url": None,
            "disabled": True,
            "primary": False,
        }
    return {
        "label": "Open workspace",
        "url": reverse("final_year_projects:project_workspace_detail", args=[workspace.pk]),
        "disabled": False,
        "primary": True,
    }


def build_pending_workspace_card_action(
    user: AbstractBaseUser,
    *,
    proposal,
    template: FYPTemplate,
    read_only: bool,
) -> dict:
    if read_only:
        return {
            "label": "Open student assignment",
            "url": None,
            "disabled": True,
            "primary": False,
        }
    if perm.user_may_view_student_assignments_phase4(user, proposal):
        return {
            "label": "Open student assignment",
            "url": reverse("final_year_projects:student_assignments", args=[proposal.pk]),
            "disabled": False,
            "primary": True,
        }
    return {
        "label": "Pending workspace sync",
        "url": None,
        "disabled": True,
        "primary": False,
    }


def build_workspaces_page_context(
    *,
    user: AbstractBaseUser,
    cycle: FYPUnitCycle,
    template: FYPTemplate,
) -> dict:
    read_only = perm.user_is_hou_for_template(user, template) or perm.user_is_hod_for_template(
        user, template
    )
    if user.is_superuser:
        read_only = False

    workspace_services.sync_project_workspaces_for_template(template=template, user=user)
    plan = get_assessment_plan_for_template(template)
    assessment_plan_status = assessment_plan_status_label(plan)

    coordinators = {
        c.level: c.user
        for c in template.project_coordinators.select_related("user", "user__staff_profile").all()
    }

    workspaces_qs = (
        FYPProjectWorkspace.objects.filter(
            template=template,
            status=FYPProjectWorkspaceStatus.ACTIVE,
            student_count__gt=0,
        )
        .select_related("proposal", "supervisor", "supervisor__staff_profile")
        .prefetch_related(
            Prefetch("proposal__students", to_attr="_prefetched_students"),
        )
        .annotate(logbook_entry_count=Count("logbook_entries"))
        .order_by("level", "supervisor_id", "title", "pk")
    )
    scoped_workspaces = _filter_workspaces_for_user(user, template, list(workspaces_qs))

    assignments = _scoped_assignments(user, template)
    if user_sees_all_template_proposals(user, template):
        levels_to_render = list(ProjectCoordinatorLevel.choices)
    else:
        visible = {ws.level for ws in scoped_workspaces} | {a.level for a in assignments}
        levels_to_render = [
            (value, label)
            for value, label in ProjectCoordinatorLevel.choices
            if value in visible
        ]

    summary = {
        "active_workspaces": len(scoped_workspaces),
        "students_assigned": sum(ws.student_count for ws in scoped_workspaces),
        "supervisors_involved": len({ws.supervisor_id for ws in scoped_workspaces if ws.supervisor_id}),
        "pending_workspaces": pending_workspace_proposal_count(template),
    }
    level_sections: list[dict] = []
    pending_in_scope = 0

    workspace_by_proposal = {ws.proposal_id: ws for ws in scoped_workspaces}

    for value, label in levels_to_render:
        cards: list[dict] = []
        level_workspaces = [ws for ws in scoped_workspaces if ws.level == value]
        for workspace in level_workspaces:
            supervisor_name = workspace.supervisor_name or (
                _coordinator_display_name(workspace.supervisor) if workspace.supervisor else "—"
            )
            cards.append(
                {
                    "workspace": workspace,
                    "proposal": workspace.proposal,
                    "title": workspace.title,
                    "supervisor_name": supervisor_name,
                    "level_label": label,
                    "student_count": workspace.student_count,
                    "student_summary": _student_summary_from_workspace(workspace),
                    "status_label": WORKSPACE_STATUS_LABEL,
                    "assessment_plan_status": assessment_plan_status,
                    "logbook_status": (
                        f"Logbook entries: {workspace.logbook_entry_count}"
                        if workspace.logbook_entry_count
                        else LOGBOOK_STATUS_EMPTY
                    ),
                    "marks_status": SUPERVISOR_MARKS_STATUS_PLACEHOLDER,
                    "action": build_workspace_card_action(
                        user,
                        workspace=workspace,
                        template=template,
                        read_only=read_only,
                    ),
                }
            )

        level_assignments = [a for a in assignments if a.level == value]
        for assignment in level_assignments:
            for proposal in assignment.proposals.all():
                if proposal.pk in workspace_by_proposal:
                    continue
                if proposal_is_pending_workspace(proposal=proposal, template=template):
                    pending_in_scope += 1
                    continue
                if not workspace_services.proposal_is_workspace_ready(proposal):
                    continue
                pending_in_scope += 1
                students = list(proposal.students.all())
                cards.append(
                    {
                        "workspace": None,
                        "proposal": proposal,
                        "title": (proposal.title or "").strip() or "Untitled project",
                        "supervisor_name": _coordinator_display_name(assignment.supervisor)
                        or assignment.supervisor.username,
                        "level_label": label,
                        "student_count": len(students),
                        "student_summary": ", ".join(
                            s.student_name or s.student_id for s in students[:3]
                        ),
                        "status_label": WORKSPACE_PENDING_SYNC_LABEL,
                        "assessment_plan_status": assessment_plan_status,
                        "logbook_status": (
                        f"Logbook entries: {workspace.logbook_entry_count}"
                        if workspace.logbook_entry_count
                        else LOGBOOK_STATUS_EMPTY
                    ),
                        "marks_status": SUPERVISOR_MARKS_STATUS_PLACEHOLDER,
                        "action": build_pending_workspace_card_action(
                            user,
                            proposal=proposal,
                            template=template,
                            read_only=read_only,
                        ),
                    }
                )

        coordinator = coordinators.get(value)
        level_sections.append(
            {
                "value": value,
                "label": label,
                "coordinator_name": _coordinator_display_name(coordinator) if coordinator else "",
                "workspace_count": len(cards),
                "cards": cards,
                "empty_message": WORKSPACE_EMPTY_LEVEL_MESSAGE if not cards else "",
            }
        )

    if not user_sees_all_template_proposals(user, template):
        summary["pending_workspaces"] = pending_in_scope

    page_title = f"{specialization_dashboard_title(template)} — Workspaces"
    return {
        "page_title": page_title,
        "summary": summary,
        "level_sections": level_sections,
        "read_only": read_only,
        "assessment_plan_status": assessment_plan_status,
    }
