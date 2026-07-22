"""Cycle-first post-HoU student assignment / workspace entry display (H1/H2/H2B)."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.urls import reverse

from . import hou_package_services as hou_pkg
from . import permissions as perm
from .models import FYP_ARCHIVED_PROPOSAL_SLOT_BASE, FYPProposal, FYPTemplate
from .workspace_eligibility import proposal_is_pending_workspace


def _project_workspace_or_none(proposal: FYPProposal):
    from .models import FYPProjectWorkspace

    try:
        return proposal.project_workspace
    except FYPProjectWorkspace.DoesNotExist:
        return None


def build_student_workspace_entry_context(
    user: AbstractBaseUser,
    *,
    proposal: FYPProposal,
    template: FYPTemplate | None = None,
) -> dict:
    """Entry points and status copy for post-HoU student assignment / workspace."""
    template = template or proposal.assignment.template
    cycle = template.unit_cycle
    archived = proposal.slot >= FYP_ARCHIVED_PROPOSAL_SLOT_BASE
    hou_approved = (not archived) and hou_pkg.proposal_hou_approved(proposal)
    hou_returned = (not archived) and hou_pkg.proposal_hou_returned(proposal)
    student_count = proposal.students.count() if not archived else 0
    workspace = None if archived else _project_workspace_or_none(proposal)
    workspace_active = bool(workspace is not None)

    can_manage_draft = (not archived) and perm.user_may_manage_students_on_proposal_phase4(
        user, proposal
    )
    can_finalize = (not archived) and perm.user_may_finalize_student_group_workspace(
        user, proposal
    )
    can_view_students = (not archived) and perm.user_may_view_student_assignments_phase4(
        user, proposal
    )

    awaiting = bool(
        hou_approved
        and student_count == 0
        and proposal_is_pending_workspace(proposal=proposal, template=template)
    )
    draft_students = bool(hou_approved and student_count > 0 and not workspace_active)

    students_url = ""
    if can_view_students and hou_approved and (awaiting or draft_students or workspace_active):
        students_url = reverse(
            "final_year_projects:student_assignments", args=[proposal.pk]
        )

    open_workspace = None
    if workspace_active and workspace is not None:
        if perm.user_may_open_proposal_workspace_primary(user, proposal):
            open_workspace = {
                "label": "Open workspace",
                "url": reverse(
                    "final_year_projects:project_workspace_detail",
                    args=[workspace.pk],
                ),
            }

    workspace_status_label = ""
    if hou_approved:
        workspace_status_label = "Active" if workspace_active else "Not created"

    next_step_label = ""
    if awaiting:
        next_step_label = "Awaiting student assignment"
    elif draft_students:
        next_step_label = "Finalize student group and open workspace"

    can_assign_students = bool(students_url and awaiting and can_manage_draft)
    can_manage_students = bool(
        students_url
        and (
            (draft_students and (can_manage_draft or can_finalize))
            or workspace_active
        )
    )

    return {
        "hou_approved": hou_approved,
        "hou_returned": hou_returned,
        "student_count": student_count,
        "awaiting_student_assignment": awaiting,
        "draft_students": draft_students,
        "next_step_label": next_step_label,
        "workspace_status_label": workspace_status_label,
        "workspace_active": workspace_active,
        "can_assign_students": can_assign_students,
        "can_manage_students": can_manage_students,
        "assign_students_url": students_url if can_assign_students else "",
        "manage_students_url": students_url if can_manage_students else "",
        "students_action_label": (
            "Assign students"
            if can_assign_students
            else ("Manage students" if can_manage_students else "")
        ),
        "students_action_url": (
            students_url if (can_assign_students or can_manage_students) else ""
        ),
        "show_awaiting_readonly": bool(awaiting and not can_assign_students and not archived),
        "show_finalize_readonly": bool(
            draft_students and not can_manage_students and not archived
        ),
        "open_workspace": open_workspace,
        "cycle_id": cycle.pk if cycle else None,
    }
