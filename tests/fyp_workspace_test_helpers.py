"""Shared FYP test helpers for HoU approval + student assignment (workspace-ready fixtures).

Test-only. Do not import from product code.
Reflects current product rules:
- per-proposal HoU approval before student assignment
- supervisor / Level PC (not PC/UPC) may add students before workspace exists
- workspace is created only via explicit finalize (not on first student add)
"""

from __future__ import annotations

from apps.final_year_projects import hou_package_services as hou_pkg
from apps.final_year_projects import services as fyp_services
from apps.final_year_projects.models import FYPProposal, FYPProposalStudent, FYPProjectWorkspace, FYPTemplate


def hou_approve_proposal_for_student_assignment(
    *,
    proposal: FYPProposal,
    pc,
    hou,
) -> FYPProposal:
    """
    Select proposal for HoU, submit package, and record per-proposal HoU approval.

    Uses product services (not permission bypasses). Caller must supply a PC/UPC
    who may select/submit and a HoU who may approve.
    """
    template: FYPTemplate = proposal.assignment.template
    fyp_services.set_proposal_selected_for_hou_phase4(
        proposal=proposal, user=pc, selected=True
    )
    fyp_services.submit_template_hou_package_phase4(template=template, user=pc)
    hou_pkg.hou_approve_proposal_phase4(
        template=template, proposal=proposal, actor=hou
    )
    proposal.refresh_from_db()
    return proposal


def add_student_for_workspace_fixture(
    *,
    proposal: FYPProposal,
    actor,
    student_id: str,
    student_name: str,
    finalize_workspace: bool = True,
) -> FYPProposalStudent:
    """
    Add a student after HoU approval using an allowed actor (supervisor or Level PC).

    Prefer this over calling add_student_to_proposal_phase4 with a PC/UPC user —
    PC/UPC are not default student-assignment actors under current rules.

    By default also finalizes the student group so a project workspace exists
    (C6/export fixtures). Pass finalize_workspace=False for draft-student tests.
    """
    row = fyp_services.add_student_to_proposal_phase4(
        proposal=proposal,
        user=actor,
        student_id=student_id,
        student_name=student_name,
    )
    if finalize_workspace and not FYPProjectWorkspace.objects.filter(
        proposal_id=proposal.pk
    ).exists():
        fyp_services.finalize_student_group_and_create_workspace(
            proposal=proposal, actor=actor
        )
    return row
