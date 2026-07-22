"""
Active proposal request metrics and honest cycle progress (FYP-DASHBOARD-PROGRESS-H1).

Counts and progress use current proposal request slots only — archived history excluded.
"""

from __future__ import annotations

from typing import Iterable

from django.db.models import Sum

from . import hou_package_services as hou_pkg
from .models import (
    FYP_ARCHIVED_PROPOSAL_SLOT_BASE,
    FYPProposal,
    FYPProposalAIReviewStatus,
    FYPProjectWorkspace,
    FYPProjectWorkspaceStatus,
    FYPTemplate,
    FYPSupervisorAssignment,
)
from .proposal_review_display import ai_coordinator_review_path_enabled
from .proposal_status import APPROVED_FOR_HOU_STATUSES

# Proposal-review sub-step weights (sum 100 per proposal).
_PROPOSAL_WEIGHT_SUBMITTED = 15
_PROPOSAL_WEIGHT_AI_READY = 10
_PROPOSAL_WEIGHT_LPC_DECISION = 35
_PROPOSAL_WEIGHT_HOU_PACKAGE = 10
_PROPOSAL_WEIGHT_HOU_APPROVED = 30

# Overall cycle blend.
_OVERALL_WEIGHT_PROPOSAL = 0.40
_OVERALL_WEIGHT_PROJECT_SETUP = 0.25
_OVERALL_WEIGHT_ASSESSMENT = 0.35

_SETUP_PROGRESS_LABEL = (
    "Setup in progress. Progress begins after supervisor proposals are submitted."
)

_LPC_DECISION_STATUSES = frozenset(
    {
        FYPProposal.STATUS_COORDINATOR_APPROVED,
        FYPProposal.STATUS_COORDINATOR_REJECTED,
        FYPProposal.STATUS_REVISION_REQUESTED,
        FYPProposal.STATUS_PANEL_APPROVED,
        FYPProposal.STATUS_PANEL_APPROVED_WITH_MODIFICATIONS,
        FYPProposal.STATUS_PANEL_REJECTED,
        FYPProposal.STATUS_APPROVED,
        FYPProposal.STATUS_APPROVED_MODIFIED,
        FYPProposal.STATUS_REJECTED,
    }
)

_LPC_APPROVED_STATUSES = frozenset(
    {
        FYPProposal.STATUS_COORDINATOR_APPROVED,
        FYPProposal.STATUS_PANEL_APPROVED,
        FYPProposal.STATUS_PANEL_APPROVED_WITH_MODIFICATIONS,
        FYPProposal.STATUS_APPROVED,
        FYPProposal.STATUS_APPROVED_MODIFIED,
    }
)


def _assignment_qs(template: FYPTemplate):
    return FYPSupervisorAssignment.objects.filter(template=template)


def proposal_request_count(template: FYPTemplate) -> int:
    total = (
        _assignment_qs(template).aggregate(total=Sum("required_proposal_count")).get("total") or 0
    )
    return int(total)


def iter_active_proposal_requests(
    *,
    template: FYPTemplate | None = None,
    assignments: Iterable[FYPSupervisorAssignment] | None = None,
) -> Iterable[FYPProposal]:
    """Yield proposals for slots 1..required_proposal_count, excluding archived slots."""
    if assignments is None:
        if template is None:
            return
        assignments = _assignment_qs(template).prefetch_related("proposals")
    for assignment in assignments:
        props_by_slot = {
            p.slot: p
            for p in assignment.proposals.all()
            if p.slot < FYP_ARCHIVED_PROPOSAL_SLOT_BASE
        }
        for slot in range(1, assignment.required_proposal_count + 1):
            proposal = props_by_slot.get(slot)
            if proposal is not None:
                yield proposal


def active_proposal_requests_list(
    template: FYPTemplate,
    *,
    assignments: Iterable[FYPSupervisorAssignment] | None = None,
) -> list[FYPProposal]:
    return list(iter_active_proposal_requests(template=template, assignments=assignments))


def active_proposal_requests_qs(template: FYPTemplate):
    ids = [p.pk for p in active_proposal_requests_list(template)]
    if not ids:
        return FYPProposal.objects.none()
    return FYPProposal.objects.filter(pk__in=ids)


def _proposal_supervisor_submitted(proposal: FYPProposal) -> bool:
    if proposal.status != FYPProposal.STATUS_DRAFT:
        return True
    return bool((proposal.title or "").strip())


def _proposal_lpc_decision_reached(proposal: FYPProposal) -> bool:
    return proposal.status in _LPC_DECISION_STATUSES


def _proposal_ai_guidance_ready(proposal: FYPProposal) -> bool:
    if not ai_coordinator_review_path_enabled():
        return False
    from . import ai_review_services

    latest = ai_review_services.get_latest_ai_review(proposal)
    return latest is not None and latest.status == FYPProposalAIReviewStatus.COMPLETED


def _proposal_single_review_progress(proposal: FYPProposal) -> float:
    score = 0.0
    if _proposal_supervisor_submitted(proposal):
        score += _PROPOSAL_WEIGHT_SUBMITTED
    if _proposal_ai_guidance_ready(proposal):
        score += _PROPOSAL_WEIGHT_AI_READY
    if _proposal_lpc_decision_reached(proposal):
        score += _PROPOSAL_WEIGHT_LPC_DECISION
    if proposal.selected_for_hou:
        score += _PROPOSAL_WEIGHT_HOU_PACKAGE
    if hou_pkg.proposal_hou_approved(proposal):
        score += _PROPOSAL_WEIGHT_HOU_APPROVED
    return score


def compute_proposal_review_progress(proposals: list[FYPProposal]) -> int:
    if not proposals:
        return 0
    total = sum(_proposal_single_review_progress(p) for p in proposals)
    return int(round(total / len(proposals)))


def compute_project_setup_progress(proposals: list[FYPProposal]) -> int:
    hou_approved = [p for p in proposals if hou_pkg.proposal_hou_approved(p)]
    if not hou_approved:
        return 0
    total = len(hou_approved)
    with_students = sum(1 for p in hou_approved if p.students.exists())
    with_workspace = sum(
        1
        for p in hou_approved
        if getattr(p, "project_workspace", None) is not None
        and p.project_workspace.status == FYPProjectWorkspaceStatus.ACTIVE
    )
    student_ratio = with_students / total
    workspace_ratio = with_workspace / total
    return int(round(50 * student_ratio + 50 * workspace_ratio))


def compute_assessment_progress(template: FYPTemplate, proposals: list[FYPProposal]) -> int:
    """H1: 0 until at least one active workspace exists; full rollup deferred to H1B."""
    if not proposals:
        return 0
    active_ids = {p.pk for p in proposals}
    has_workspace = FYPProjectWorkspace.objects.filter(
        template=template,
        proposal_id__in=active_ids,
        status=FYPProjectWorkspaceStatus.ACTIVE,
        student_count__gt=0,
    ).exists()
    return 0 if not has_workspace else 0


def compute_overall_cycle_progress(
    *,
    proposal_review_progress: int,
    project_setup_progress: int,
    assessment_progress: int,
) -> int:
    overall = (
        _OVERALL_WEIGHT_PROPOSAL * proposal_review_progress
        + _OVERALL_WEIGHT_PROJECT_SETUP * project_setup_progress
        + _OVERALL_WEIGHT_ASSESSMENT * assessment_progress
    )
    return int(round(max(0, min(100, overall))))


def build_active_proposal_status_counts(proposals: list[FYPProposal]) -> dict[str, int]:
    counts = {
        "active_proposal_requests": len(proposals),
        "awaiting_supervisor_submission": 0,
        "in_proposal_review": 0,
        "submitted_for_review": 0,
        "awaiting_lpc_decision": 0,
        "approved_by_lpc": 0,
        "revision_requested": 0,
        "approved_by_hou": 0,
        "returned_by_hou": 0,
        "ai_review_ready": 0,
    }
    ai_enabled = ai_coordinator_review_path_enabled()
    for proposal in proposals:
        if proposal.status == FYPProposal.STATUS_DRAFT and not (proposal.title or "").strip():
            counts["awaiting_supervisor_submission"] += 1
            continue
        if proposal.status in (
            FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
            FYPProposal.STATUS_REVISION_SUBMITTED,
            FYPProposal.STATUS_SUBMITTED,
        ):
            counts["submitted_for_review"] += 1
        if proposal.status == FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION:
            counts["awaiting_lpc_decision"] += 1
        if proposal.status in _LPC_APPROVED_STATUSES or proposal.status in APPROVED_FOR_HOU_STATUSES:
            counts["approved_by_lpc"] += 1
        if proposal.status == FYPProposal.STATUS_REVISION_REQUESTED:
            counts["revision_requested"] += 1
        if hou_pkg.proposal_hou_approved(proposal):
            counts["approved_by_hou"] += 1
        elif hou_pkg.proposal_hou_returned(proposal):
            counts["returned_by_hou"] += 1
        if ai_enabled and _proposal_ai_guidance_ready(proposal):
            counts["ai_review_ready"] += 1
        if (
            not hou_pkg.proposal_hou_approved(proposal)
            and proposal.status != FYPProposal.STATUS_DRAFT
        ):
            counts["in_proposal_review"] += 1
    return counts


def project_setup_status_label(proposals: list[FYPProposal]) -> str | None:
    hou_approved = [p for p in proposals if hou_pkg.proposal_hou_approved(p)]
    if not hou_approved:
        return None
    if any(p.students.exists() for p in hou_approved):
        return None
    return "Awaiting student assignment"


def assessment_progress_label(template: FYPTemplate, proposals: list[FYPProposal]) -> str:
    progress = compute_assessment_progress(template, proposals)
    if progress == 0:
        return "Not started"
    return f"{progress}%"


def build_progress_snapshot(template: FYPTemplate) -> dict:
    assignments = FYPSupervisorAssignment.objects.filter(template=template).prefetch_related(
        "proposals",
        "proposals__students",
        "proposals__project_workspace",
        "proposals__ai_reviews",
    )
    proposals = active_proposal_requests_list(template, assignments=assignments)
    proposal_review = compute_proposal_review_progress(proposals)
    project_setup = compute_project_setup_progress(proposals)
    assessment = compute_assessment_progress(template, proposals)
    overall = compute_overall_cycle_progress(
        proposal_review_progress=proposal_review,
        project_setup_progress=project_setup,
        assessment_progress=assessment,
    )
    setup_only = overall == 0 and proposal_request_count(template) > 0 and not any(
        _proposal_supervisor_submitted(p) for p in proposals
    )
    return {
        "progress_percent": overall,
        "proposal_review_progress": proposal_review,
        "project_setup_progress": project_setup,
        "assessment_progress": assessment,
        "progress_label": _SETUP_PROGRESS_LABEL if setup_only else None,
        "project_setup_label": project_setup_status_label(proposals),
        "assessment_progress_label": assessment_progress_label(template, proposals),
    }
