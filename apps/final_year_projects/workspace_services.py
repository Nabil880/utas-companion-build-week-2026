"""
FYP Project Workspace creation and sync (C6A).
"""

from __future__ import annotations

from apps.final_year_projects.proposals_display import _coordinator_display_name

from .audit import log_fyp
from .models import (
    FYPProjectWorkspace,
    FYPProjectWorkspaceStatus,
    FYPProposal,
    FYPTemplate,
    FYPUnitCycle,
)
from .workspace_eligibility import workspace_ready_proposals_qs


def proposal_is_workspace_ready(proposal: FYPProposal) -> bool:
    """True when HoU-approved, selected, accepted status, and at least one student."""
    from .workspace_eligibility import proposal_is_workspace_ready as _is_ready

    template = proposal.assignment.template
    return _is_ready(proposal=proposal, template=template)


def _supervisor_display_name(proposal: FYPProposal) -> str:
    supervisor = proposal.assignment.supervisor
    return _coordinator_display_name(supervisor) or supervisor.username


def _workspace_defaults(proposal: FYPProposal) -> dict:
    assignment = proposal.assignment
    template = assignment.template
    title = (proposal.title or "").strip() or "Untitled project"
    student_count = proposal.students.count()
    return {
        "template": template,
        "unit_cycle": template.unit_cycle,
        "title": title,
        "approved_title": title,
        "level": assignment.level,
        "specialization": template.specialization,
        "unit": template.unit,
        "branch": template.branch,
        "supervisor": assignment.supervisor,
        "supervisor_name": _supervisor_display_name(proposal),
        "status": FYPProjectWorkspaceStatus.ACTIVE,
        "student_count": student_count,
        "created_from_student_assignment": True,
    }


def ensure_project_workspace_for_proposal(
    proposal: FYPProposal,
    *,
    created_by=None,
) -> FYPProjectWorkspace | None:
    """
    Create or update the project workspace for an eligible proposal.
    Returns None when the proposal is not workspace-ready.
    """
    existing = getattr(proposal, "project_workspace", None)
    if not proposal_is_workspace_ready(proposal):
        if existing is not None:
            count = proposal.students.count()
            if existing.student_count != count:
                existing.student_count = count
                existing.save(update_fields=["student_count", "updated_at"])
                if created_by is not None:
                    log_fyp(
                        created_by,
                        "FYP_PROJECT_WORKSPACE_UPDATED",
                        "FYPProjectWorkspace",
                        existing.pk,
                        after={
                            "proposal_id": proposal.pk,
                            "student_count": count,
                            "reason": "student_count_sync",
                        },
                    )
        return existing

    defaults = _workspace_defaults(proposal)
    workspace, created = FYPProjectWorkspace.objects.update_or_create(
        proposal=proposal,
        defaults=defaults,
    )
    if created and not workspace.reference_code:
        workspace.reference_code = f"FYP-WS-{workspace.pk}"
        workspace.save(update_fields=["reference_code", "updated_at"])
    if created:
        if created_by is not None:
            workspace.created_by = created_by
            workspace.save(update_fields=["created_by", "updated_at"])
        if created_by is not None:
            log_fyp(
                created_by,
                "FYP_PROJECT_WORKSPACE_CREATED",
                "FYPProjectWorkspace",
                workspace.pk,
                after={
                    "proposal_id": proposal.pk,
                    "workspace_id": workspace.pk,
                    "template_id": workspace.template_id,
                    "cycle_id": workspace.unit_cycle_id,
                    "specialization": workspace.specialization,
                    "level": workspace.level,
                    "actor_id": created_by.pk,
                    "student_count": workspace.student_count,
                },
            )
    else:
        changed = (
            workspace.title != defaults["title"]
            or workspace.student_count != defaults["student_count"]
            or workspace.supervisor_id != defaults["supervisor"].pk
            or workspace.supervisor_name != defaults["supervisor_name"]
        )
        if changed and created_by is not None:
            log_fyp(
                created_by,
                "FYP_PROJECT_WORKSPACE_UPDATED",
                "FYPProjectWorkspace",
                workspace.pk,
                after={
                    "proposal_id": proposal.pk,
                    "student_count": workspace.student_count,
                },
            )
    return workspace


def sync_project_workspaces_for_template(*, template: FYPTemplate, user=None) -> int:
    """Ensure workspaces exist for all workspace-ready proposals on a template."""
    count = 0
    for proposal in workspace_ready_proposals_qs(template):
        ensure_project_workspace_for_proposal(proposal, created_by=user)
        count += 1
    if user is not None and count:
        log_fyp(
            user,
            "FYP_PROJECT_WORKSPACES_SYNCED",
            "FYPTemplate",
            template.pk,
            after={"workspace_count": count},
        )
    return count


def sync_project_workspaces_for_cycle(*, cycle: FYPUnitCycle, user=None) -> int:
    total = 0
    for template in cycle.specialization_records.filter(status=FYPTemplate.STATUS_OPEN):
        total += sync_project_workspaces_for_template(template=template, user=user)
    return total
