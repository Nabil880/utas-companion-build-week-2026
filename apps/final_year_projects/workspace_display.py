"""Build Proposal workspace display context for FYP template detail (operational UI only)."""

from __future__ import annotations

from django.conf import settings

from . import permissions as perm
from .models import (
    FYPPanelReview,
    FYPTemplate,
    FYPTemplatePanelMember,
    FYPTemplateProjectCoordinator,
    FYPSupervisorAssignment,
    FYPProposal,
    ProjectCoordinatorLevel,
)

# Proposal statuses shown in submitted-proposals list (excludes draft).
WORKSPACE_SUBMITTED_PROPOSAL_STATUSES = frozenset(
    {
        FYPProposal.STATUS_SUBMITTED,
        FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
        FYPProposal.STATUS_PENDING_PANEL,
        FYPProposal.STATUS_PANEL_REVIEW_PENDING,
        FYPProposal.STATUS_PANEL_APPROVED,
        FYPProposal.STATUS_PANEL_APPROVED_WITH_MODIFICATIONS,
        FYPProposal.STATUS_PANEL_REJECTED,
        FYPProposal.STATUS_REVISION_REQUESTED,
        FYPProposal.STATUS_REVISION_SUBMITTED,
        FYPProposal.STATUS_APPROVED,
        FYPProposal.STATUS_APPROVED_MODIFIED,
        FYPProposal.STATUS_REJECTED,
        FYPProposal.STATUS_REVISION_REQUIRED,
        FYPProposal.STATUS_HOU_QUEUED,
        FYPProposal.STATUS_HOU_APPROVED,
        FYPProposal.STATUS_HOU_DECLINED,
    }
)

PRE_PANEL_SUBMITTED_STATUSES = frozenset(
    {
        FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
        FYPProposal.STATUS_REVISION_SUBMITTED,
    }
)

PANEL_OUTCOME_LABELS = {
    FYPProposal.STATUS_PANEL_APPROVED: "Approved",
    FYPProposal.STATUS_PANEL_APPROVED_WITH_MODIFICATIONS: "Modifications requested",
    FYPProposal.STATUS_PANEL_REJECTED: "Rejected",
    FYPProposal.STATUS_REVISION_REQUESTED: "Modifications requested",
}


def _panel_count_by_level(template: FYPTemplate) -> dict[str, int]:
    counts = {lv: 0 for lv in ProjectCoordinatorLevel.values}
    for m in template.panel_memberships.all():
        counts[m.level] = counts.get(m.level, 0) + 1
    return counts


def _user_may_view_workspace_level(user, template: FYPTemplate, level: str) -> bool:
    if not perm.user_may_view_template(user, template):
        return False
    if user.is_superuser:
        return True
    if perm.user_is_program_coordinator_for_template(user, template):
        return True
    if perm.user_is_upc_for_template(user, template):
        return True
    if template.created_by_id == user.id:
        return True
    if FYPTemplateProjectCoordinator.objects.filter(
        template=template, user=user, level=level
    ).exists():
        return True
    if perm.user_is_panel_member_for_level(user, template, level):
        return True
    if FYPSupervisorAssignment.objects.filter(
        template=template, level=level, supervisor_id=user.id
    ).exists():
        return True
    return False


def _assignment_operational_status(assignment: FYPSupervisorAssignment) -> str:
    required = assignment.required_proposal_count
    props_by_slot = {p.slot: p for p in assignment.proposals.all() if p.slot <= required}
    statuses = [
        props_by_slot[slot].status if props_by_slot.get(slot) else FYPProposal.STATUS_DRAFT
        for slot in range(1, required + 1)
    ]
    if not statuses or all(s == FYPProposal.STATUS_DRAFT for s in statuses):
        return "Waiting for supervisor"
    if any(s == FYPProposal.STATUS_REVISION_REQUESTED for s in statuses):
        return "Modifications requested"
    if any(s == FYPProposal.STATUS_PANEL_REJECTED for s in statuses):
        return "Rejected"
    if any(s == FYPProposal.STATUS_PANEL_REVIEW_PENDING for s in statuses):
        return "Panel review pending"
    if all(s in (FYPProposal.STATUS_PANEL_APPROVED, FYPProposal.STATUS_PANEL_APPROVED_WITH_MODIFICATIONS) for s in statuses):
        return "Approved"
    if any(s in PRE_PANEL_SUBMITTED_STATUSES for s in statuses) and any(
        s == FYPProposal.STATUS_DRAFT for s in statuses
    ):
        return "Partially submitted"
    if all(s in PRE_PANEL_SUBMITTED_STATUSES for s in statuses):
        return "Submitted"
    if any(s != FYPProposal.STATUS_DRAFT for s in statuses):
        return "Submitted"
    return "Waiting for supervisor"


def _count_required_slots(assignment: FYPSupervisorAssignment) -> tuple[int, int, int]:
    required = assignment.required_proposal_count
    props_by_slot = {p.slot: p for p in assignment.proposals.all() if p.slot <= required}
    draft = 0
    submitted = 0
    for slot in range(1, required + 1):
        p = props_by_slot.get(slot)
        if not p or p.status == FYPProposal.STATUS_DRAFT:
            draft += 1
        else:
            submitted += 1
    return required, submitted, draft


def _panel_review_summary(proposal: FYPProposal, panel_total: int) -> str:
    if panel_total <= 0:
        return ""
    rr = proposal.panel_review_round or 1
    reviews = [r for r in proposal.panel_reviews.all() if r.review_round == rr]
    completed = len(reviews)
    if proposal.status == FYPProposal.STATUS_PANEL_REVIEW_PENDING:
        return f"Panel review pending — {completed} / {panel_total} completed"
    if proposal.status in PANEL_OUTCOME_LABELS:
        return PANEL_OUTCOME_LABELS[proposal.status]
    if proposal.status in PRE_PANEL_SUBMITTED_STATUSES:
        return "Submitted"
    return ""


def build_proposal_workspace_context(
    *,
    user,
    template: FYPTemplate,
    send_to_panel_ids: set[int],
    pending_panel_review_ids: set[int],
    revise_proposal_ids: set[int],
    phase4_toggle_hou_ids: set[int] | None = None,
    phase4_manage_student_ids: set[int] | None = None,
    hou_approval_enabled: bool = False,
    student_assignment_enabled: bool = False,
    can_submit_hou_package: bool = False,
    can_review_hou_package: bool = False,
) -> dict:
    phase4_toggle_hou_ids = phase4_toggle_hou_ids or set()
    phase4_manage_student_ids = phase4_manage_student_ids or set()
    sup_enabled = getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False)
    panel_enabled = getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False) and sup_enabled

    panel_counts = _panel_count_by_level(template)
    assignments = list(template.supervisor_assignments.all())
    has_any_supervisor = bool(assignments)

    progress_by_level: list[dict] = []
    submitted_rows: list[dict] = []

    for value, label in ProjectCoordinatorLevel.choices:
        if not _user_may_view_workspace_level(user, template, value):
            continue
        level_assignments = [a for a in assignments if a.level == value]
        progress_rows = []
        for assignment in level_assignments:
            if not perm.user_may_view_proposal_summary_for_assignment(user, assignment):
                continue
            required, submitted_n, draft_n = _count_required_slots(assignment)
            progress_rows.append(
                {
                    "assignment": assignment,
                    "supervisor": assignment.supervisor,
                    "required_count": required,
                    "submitted_count": submitted_n,
                    "draft_count": draft_n,
                    "operational_status": _assignment_operational_status(assignment),
                }
            )
        progress_by_level.append(
            {
                "value": value,
                "label": label,
                "assignments": progress_rows,
                "panel_count": panel_counts.get(value, 0),
            }
        )

        for assignment in level_assignments:
            if not perm.user_may_view_proposal_summary_for_assignment(user, assignment):
                continue
            for proposal in assignment.proposals.all():
                if proposal.status not in WORKSPACE_SUBMITTED_PROPOSAL_STATUSES:
                    continue
                level = assignment.level
                panel_total = panel_counts.get(level, 0)
                could_send_perm = (
                    panel_enabled
                    and perm.user_may_send_proposal_to_panel_phase3(user, proposal)
                )
                show_send = proposal.pk in send_to_panel_ids and panel_total > 0
                show_panel_not_assigned = (
                    panel_enabled
                    and could_send_perm
                    and panel_total <= 0
                    and proposal.status in PRE_PANEL_SUBMITTED_STATUSES
                )
                review_lines = []
                rr = proposal.panel_review_round or 1
                for r in proposal.panel_reviews.all():
                    if r.review_round == rr:
                        name = r.panelist.get_full_name() or r.panelist.username
                        review_lines.append(f"{name}: {r.get_decision_display()}")

                submitted_rows.append(
                    {
                        "proposal": proposal,
                        "assignment": assignment,
                        "level_label": label,
                        "supervisor": assignment.supervisor,
                        "show_send_to_panel": show_send,
                        "show_panel_not_assigned": show_panel_not_assigned,
                        "show_panel_review": proposal.pk in pending_panel_review_ids,
                        "show_revise": proposal.pk in revise_proposal_ids,
                        "show_toggle_hou": proposal.pk in phase4_toggle_hou_ids,
                        "show_manage_students": proposal.pk in phase4_manage_student_ids,
                        "included_in_hou_package": proposal.selected_for_hou,
                        "panel_summary": _panel_review_summary(proposal, panel_total),
                        "panel_review_lines": review_lines,
                        "revision_note": proposal.status == FYPProposal.STATUS_REVISION_REQUESTED,
                    }
                )

    submitted_rows.sort(
        key=lambda row: (
            row["assignment"].level,
            row["assignment"].supervisor_id,
            row["proposal"].slot,
        )
    )

    has_submitted_proposal = bool(submitted_rows)
    can_manage_supervisors = perm.user_may_assign_supervisors(user, template)

    summary_parts = []
    if not sup_enabled:
        summary_parts.append("Supervisor proposals are disabled by server configuration.")
    elif not has_any_supervisor:
        summary_parts.append("No supervisors assigned yet.")
    elif not has_submitted_proposal:
        summary_parts.append("Waiting for supervisor proposal submissions.")
    else:
        summary_parts.append(f"{len(submitted_rows)} submitted proposal slot(s) in this workspace.")
        if panel_enabled:
            pending = sum(1 for r in submitted_rows if r["proposal"].status == FYPProposal.STATUS_PANEL_REVIEW_PENDING)
            if pending:
                summary_parts.append(f"{pending} awaiting panel review.")

    hou_approved = perm.template_hou_package_approved(template)
    hou_selected_titles = [
        row["proposal"].title or "(no title)"
        for row in submitted_rows
        if row["proposal"].selected_for_hou
    ]

    return {
        "workspace_enabled": sup_enabled,
        "workspace_panel_enabled": panel_enabled,
        "workspace_progress_by_level": progress_by_level,
        "workspace_submitted_rows": submitted_rows,
        "workspace_summary": " ".join(summary_parts),
        "workspace_show_supervisor_disabled": not sup_enabled,
        "workspace_show_no_supervisors": sup_enabled and not has_any_supervisor,
        "workspace_show_waiting_submissions": sup_enabled and has_any_supervisor and not has_submitted_proposal,
        "workspace_show_panel_disabled": sup_enabled and not panel_enabled,
        "workspace_can_manage_supervisors": can_manage_supervisors,
        "workspace_panel_counts": panel_counts,
        "workspace_hou_approval_enabled": hou_approval_enabled,
        "workspace_student_assignment_enabled": student_assignment_enabled,
        "workspace_hou_package_state": template.hou_package_state,
        "workspace_hou_return_remarks": template.hou_return_remarks,
        "workspace_hou_approved": hou_approved,
        "workspace_hou_selected_titles": hou_selected_titles,
        "workspace_can_submit_hou_package": can_submit_hou_package,
        "workspace_can_review_hou_package": can_review_hou_package,
        "workspace_show_student_assignment_note": (
            student_assignment_enabled and hou_approval_enabled and not hou_approved
        ),
    }
