"""
Specialization progress and metric counts for FYP dashboards (C2 + H1 recalibration).

Staff-facing progress uses active proposal request slots only and stage-based weighting.
"""

from __future__ import annotations

from . import hou_package_services as hou_pkg
from . import proposal_metrics as prop_metrics
from .models import (
    FYP_ARCHIVED_PROPOSAL_SLOT_BASE,
    FYPCorrectionRequest,
    FYPCorrectionRequestStatus,
    FYPProjectWorkspace,
    FYPProjectWorkspaceStatus,
    FYPProposal,
    FYPProposalStudent,
    FYPTemplate,
    FYPSupervisorAssignment,
    FYPUnitCycle,
)

from .proposal_status import APPROVED_PROPOSAL_STATUSES as _APPROVED_PROPOSAL_STATUSES

_PENDING_CORRECTION_STATUSES = frozenset(
    {
        FYPCorrectionRequestStatus.REQUESTED,
        FYPCorrectionRequestStatus.LEVEL_RECOMMENDED,
        FYPCorrectionRequestStatus.LEVEL_NOT_RECOMMENDED,
    }
)


def _assignment_qs(template: FYPTemplate):
    return FYPSupervisorAssignment.objects.filter(template=template)


def proposal_request_count(template: FYPTemplate) -> int:
    return prop_metrics.proposal_request_count(template)


def _active_proposals(template: FYPTemplate) -> list[FYPProposal]:
    return prop_metrics.active_proposal_requests_list(
        template,
        assignments=_assignment_qs(template).prefetch_related(
            "proposals",
            "proposals__students",
            "proposals__project_workspace",
            "proposals__ai_reviews",
        ),
    )


def _checkpoints(template: FYPTemplate) -> dict[str, bool]:
    proposals = _active_proposals(template)
    assignments = _assignment_qs(template)
    return {
        "supervisors_assigned": assignments.exists(),
        "proposal_requests_issued": assignments.filter(required_proposal_count__gt=0).exists()
        or bool(proposals),
        "proposals_submitted": any(prop_metrics._proposal_supervisor_submitted(p) for p in proposals),
        "proposals_approved": any(p.status in _APPROVED_PROPOSAL_STATUSES for p in proposals),
        "hou_package_approved": any(hou_pkg.proposal_hou_approved(p) for p in proposals),
        "students_assigned": FYPProposalStudent.objects.filter(
            proposal__assignment__template=template,
            proposal__slot__lt=FYP_ARCHIVED_PROPOSAL_SLOT_BASE,
        ).exists(),
    }


def compute_specialization_progress(template: FYPTemplate) -> int:
    """Overall cycle progress (0–100) using H1 stage weighting."""
    return prop_metrics.build_progress_snapshot(template)["progress_percent"]


def _active_workspaces_for_template(
    template: FYPTemplate, proposals: list[FYPProposal]
) -> list[FYPProjectWorkspace]:
    active_ids = {p.pk for p in proposals}
    if not active_ids:
        return []
    return list(
        FYPProjectWorkspace.objects.filter(
            template=template,
            proposal_id__in=active_ids,
            status=FYPProjectWorkspaceStatus.ACTIVE,
            student_count__gt=0,
        ).select_related(
            "logbook_assessment",
            "supervisor_assessment",
            "interim_presentation_assessment",
            "final_assessment_record",
        )
    )


def _assessment_stage_value(*, completed: int, total: int) -> str:
    if total == 0:
        return "Not started"
    return str(completed)


def _count_interim_finalized(workspaces: list[FYPProjectWorkspace]) -> int:
    from .models import FYPProjectInterimPresentationAssessmentStatus

    return sum(
        1
        for ws in workspaces
        if getattr(ws, "interim_presentation_assessment", None)
        and ws.interim_presentation_assessment.status
        == FYPProjectInterimPresentationAssessmentStatus.FINALIZED
    )


def _count_logbook_finalized(workspaces: list[FYPProjectWorkspace]) -> int:
    from .models import FYPProjectLogbookAssessmentStatus

    return sum(
        1
        for ws in workspaces
        if getattr(ws, "logbook_assessment", None)
        and ws.logbook_assessment.status == FYPProjectLogbookAssessmentStatus.FINALIZED
    )


def _count_supervisor_finalized(workspaces: list[FYPProjectWorkspace]) -> int:
    from .models import FYPProjectSupervisorAssessmentStatus

    return sum(
        1
        for ws in workspaces
        if getattr(ws, "supervisor_assessment", None)
        and ws.supervisor_assessment.status == FYPProjectSupervisorAssessmentStatus.FINALIZED
    )


def _count_final_assessment_locked(workspaces: list[FYPProjectWorkspace]) -> int:
    from .models import FYPProjectFinalAssessmentRecordStatus

    return sum(
        1
        for ws in workspaces
        if getattr(ws, "final_assessment_record", None)
        and ws.final_assessment_record.status == FYPProjectFinalAssessmentRecordStatus.LOCKED
    )


def build_lifecycle_stage_metrics(template: FYPTemplate, proposals: list[FYPProposal]) -> dict:
    """Major FYP lifecycle stage counts for the specialization dashboard (H1B)."""
    workspaces = _active_workspaces_for_template(template, proposals)
    workspace_total = len(workspaces)
    submitted_count = sum(
        1 for p in proposals if prop_metrics._proposal_supervisor_submitted(p)
    )
    hou_approved_count = sum(1 for p in proposals if hou_pkg.proposal_hou_approved(p))
    return {
        "proposal_requests": len(proposals),
        "submitted_proposals": submitted_count,
        "approved_proposals": hou_approved_count,
        "active_workspaces": workspace_total,
        "interim_assessment": _assessment_stage_value(
            completed=_count_interim_finalized(workspaces),
            total=workspace_total,
        ),
        "logbook_assessment": _assessment_stage_value(
            completed=_count_logbook_finalized(workspaces),
            total=workspace_total,
        ),
        "supervisor_assessment": _assessment_stage_value(
            completed=_count_supervisor_finalized(workspaces),
            total=workspace_total,
        ),
        "final_assessment": _assessment_stage_value(
            completed=_count_final_assessment_locked(workspaces),
            total=workspace_total,
        ),
    }


def build_specialization_metrics(template: FYPTemplate) -> dict:
    proposals = _active_proposals(template)
    status_counts = prop_metrics.build_active_proposal_status_counts(proposals)
    progress = prop_metrics.build_progress_snapshot(template)
    correction_requests = FYPCorrectionRequest.objects.filter(
        template=template,
        status__in=_PENDING_CORRECTION_STATUSES,
    ).count()
    workspaces = _active_workspaces_for_template(template, proposals)
    stage_metrics = build_lifecycle_stage_metrics(template, proposals)
    return {
        "progress_percent": progress["progress_percent"],
        "proposal_review_progress": progress["proposal_review_progress"],
        "project_setup_progress": progress["project_setup_progress"],
        "assessment_progress": progress["assessment_progress"],
        "progress_label": progress.get("progress_label"),
        "project_setup_label": progress.get("project_setup_label"),
        "assessment_progress_label": progress.get("assessment_progress_label"),
        "stage_metrics": stage_metrics,
        "proposal_request_count": proposal_request_count(template),
        "proposal_count": len(proposals),
        "active_proposal_requests": status_counts["active_proposal_requests"],
        "awaiting_supervisor_submission": status_counts["awaiting_supervisor_submission"],
        "in_proposal_review": status_counts["in_proposal_review"],
        "submitted_for_review": status_counts["submitted_for_review"],
        "awaiting_lpc_decision": status_counts["awaiting_lpc_decision"],
        "approved_by_lpc": status_counts["approved_by_lpc"],
        "revision_requested": status_counts["revision_requested"],
        "approved_by_hou": status_counts["approved_by_hou"],
        "returned_by_hou": status_counts["returned_by_hou"],
        "ai_review_ready": status_counts["ai_review_ready"],
        # Backward-compatible keys for callers still reading old names.
        "pending_proposals": status_counts["awaiting_supervisor_submission"],
        "submitted_proposals": status_counts["in_proposal_review"],
        "approved_proposals": status_counts["approved_by_lpc"],
        "hou_approved": status_counts["approved_by_hou"],
        "awaiting_coordinator_decision": status_counts["awaiting_lpc_decision"],
        "active_workspaces": len(workspaces),
        "correction_requests": correction_requests,
        "checkpoints": _checkpoints(template),
    }


def build_cycle_specialization_card(template: FYPTemplate) -> dict:
    metrics = build_specialization_metrics(template)
    request_count = metrics["active_proposal_requests"] or metrics["proposal_request_count"]
    in_review = metrics["in_proposal_review"]
    approved = metrics["approved_by_lpc"]
    return {
        "template": template,
        "metrics": metrics,
        "progress_percent": metrics["progress_percent"],
        "progress_label": metrics.get("progress_label"),
        "request_count": request_count,
        "submitted_count": in_review,
        "approved_count": approved,
        "counts_line": (
            f"{request_count} proposal request{'s' if request_count != 1 else ''}"
            f" · {in_review} in review · {approved} approved by LPC"
        ),
        "proposal_count": metrics["proposal_count"],
        "approved_proposals": approved,
        "active_workspaces": metrics["active_workspaces"],
    }


def build_cycle_rollup_metrics(cycle: FYPUnitCycle, templates: list[FYPTemplate]) -> dict:
    if not templates:
        return {"progress_percent": 0, "specialization_count": 0}
    progresses = [compute_specialization_progress(t) for t in templates]
    avg = sum(progresses) // len(progresses) if progresses else 0
    return {
        "progress_percent": avg,
        "specialization_count": len(templates),
    }
