"""
Level Project Coordinator proposal decision backend (C5B).
"""

from __future__ import annotations

from django.conf import settings
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from . import permissions as perm
from . import services as fyp_services
from .ai_review_services import get_latest_ai_review
from .audit import log_fyp
from .models import (
    CoordinatorProposalDecision,
    FYP_ARCHIVED_PROPOSAL_SLOT_BASE,
    FYPTemplate,
    FYPProjectWorkspace,
    FYPProposal,
    FYPProposalAIReview,
    FYPProposalAIReviewStatus,
    FYPProposalCoordinatorReview,
)
from .proposal_status import COORDINATOR_DECISION_ELIGIBLE_STATUSES
from .tasks import (
    complete_coordinator_decision_tasks_for_proposal,
    complete_supervisor_revision_tasks_for_proposal,
    ensure_supervisor_revision_task,
)


from .proposal_review_display import (
    ai_coordinator_review_path_enabled,
    available_coordinator_correction_decisions,
    coordinator_correction_blocked_reason,
    latest_coordinator_review,
    proposal_hou_return_lpc_rereview_active,
)

_HOU_PACKAGE_CORRECTION_BLOCK = (
    "This proposal has moved to the HoU package stage and cannot be changed here."
)


def _coordinator_ai_review_satisfied(proposal: FYPProposal) -> tuple[bool, "FYPProposalAIReview | None"]:
    """Return (satisfied, latest_completed_review)."""
    ai_path = ai_coordinator_review_path_enabled()
    setting_required = getattr(settings, "FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION", False)
    if not ai_path and not setting_required:
        return True, get_latest_ai_review(proposal)
    latest = proposal.ai_reviews.order_by("-created_at").first()
    if latest is None:
        return False, None
    if latest.status == FYPProposalAIReviewStatus.STALE:
        return False, latest
    if latest.status != FYPProposalAIReviewStatus.COMPLETED:
        return False, latest
    return True, latest


def _audit_decision_context(
    *,
    proposal: FYPProposal,
    template: FYPTemplate,
    decided_by,
    previous_status: str,
) -> dict:
    assignment = proposal.assignment
    return {
        "proposal_id": proposal.pk,
        "assignment_id": assignment.pk,
        "level": assignment.level,
        "slot_number": proposal.slot,
        "cycle_id": template.unit_cycle_id,
        "specialization": template.specialization,
        "actor_id": decided_by.pk,
        "previous_status": previous_status,
    }


def record_coordinator_proposal_decision(
    *,
    proposal: FYPProposal,
    decision: str,
    decided_by,
    remarks: str = "",
    approved_title: str = "",
    ai_review=None,
) -> FYPProposalCoordinatorReview:
    if not getattr(settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False):
        raise ValueError("Coordinator proposal review is not enabled.")
    if not perm.user_may_decide_proposal_as_coordinator(decided_by, proposal):
        raise ValueError("You cannot record a coordinator decision on this proposal.")
    template = proposal.assignment.template
    if template.status == FYPTemplate.STATUS_LOCKED:
        raise ValueError("This template is locked for coordinator decisions.")
    if proposal.status not in COORDINATOR_DECISION_ELIGIBLE_STATUSES:
        raise ValueError("This proposal is not eligible for a coordinator decision.")

    remarks_clean = (remarks or "").strip()
    approved_title_clean = (approved_title or "").strip()

    if decision == CoordinatorProposalDecision.APPROVED_WITH_TITLE_MODIFICATION:
        if not approved_title_clean or not remarks_clean:
            raise ValueError("Approved title and remarks are required for title modification.")
    elif decision in (
        CoordinatorProposalDecision.RETURNED_FOR_REVISION,
        CoordinatorProposalDecision.REJECTED,
    ):
        if not remarks_clean:
            raise ValueError("Remarks are required for this coordinator decision.")
    elif decision != CoordinatorProposalDecision.APPROVED:
        raise ValueError("Invalid coordinator decision.")

    ai_ok, latest_completed = _coordinator_ai_review_satisfied(proposal)
    linked_ai_review = ai_review or latest_completed
    if not ai_ok:
        raise ValueError(
            "A completed, non-stale AI-assisted review is required before coordinator decision."
        )
    if linked_ai_review is not None and linked_ai_review.status == FYPProposalAIReviewStatus.STALE:
        raise ValueError(
            "A completed, non-stale AI-assisted review is required before coordinator decision."
        )

    review_round = (
        _next_coordinator_review_round(proposal)
        if proposal_hou_return_lpc_rereview_active(proposal)
        else (proposal.panel_review_round or 1)
    )
    now = timezone.now()
    previous_status = proposal.status
    audit_extra = {}
    if (
        not ai_coordinator_review_path_enabled()
        and not getattr(settings, "FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION", False)
        and linked_ai_review is None
    ):
        audit_extra = {
            "ai_review_required": False,
            "ai_review_present": False,
            "note": "Coordinator decision recorded without completed AI-assisted review.",
        }

    row = FYPProposalCoordinatorReview.objects.create(
        proposal=proposal,
        review_round=review_round,
        decision=decision,
        remarks=remarks_clean,
        approved_title=approved_title_clean,
        decided_by=decided_by,
        decided_at=now,
        ai_review=linked_ai_review,
    )

    audit_base = _audit_decision_context(
        proposal=proposal,
        template=template,
        decided_by=decided_by,
        previous_status=previous_status,
    )

    if decision == CoordinatorProposalDecision.APPROVED:
        proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        proposal.save(update_fields=["status", "updated_at"])
        log_fyp(
            decided_by,
            "FYP_COORDINATOR_PROPOSAL_APPROVED",
            "FYPProposalCoordinatorReview",
            row.pk,
            after={
                **audit_base,
                "decision": decision,
                "new_status": proposal.status,
                **audit_extra,
            },
        )
    elif decision == CoordinatorProposalDecision.APPROVED_WITH_TITLE_MODIFICATION:
        proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        proposal.save(update_fields=["status", "updated_at"])
        log_fyp(
            decided_by,
            "FYP_COORDINATOR_PROPOSAL_APPROVED_WITH_MODIFICATIONS",
            "FYPProposalCoordinatorReview",
            row.pk,
            after={
                **audit_base,
                "decision": decision,
                "new_status": proposal.status,
                "approved_title": approved_title_clean,
            },
        )
    elif decision == CoordinatorProposalDecision.RETURNED_FOR_REVISION:
        proposal.status = FYPProposal.STATUS_REVISION_REQUESTED
        proposal.save(update_fields=["status", "updated_at"])
        ensure_supervisor_revision_task(template, proposal, coordinator_review=row)
        log_fyp(
            decided_by,
            "FYP_COORDINATOR_PROPOSAL_MODIFICATIONS_REQUESTED",
            "FYPProposalCoordinatorReview",
            row.pk,
            after={
                **audit_base,
                "decision": decision,
                "new_status": proposal.status,
                "remarks": remarks_clean,
                "approved_title": approved_title_clean,
            },
        )
    elif decision == CoordinatorProposalDecision.REJECTED:
        proposal.status = FYPProposal.STATUS_COORDINATOR_REJECTED
        proposal.save(update_fields=["status", "updated_at"])
        replacement = fyp_services.reopen_proposal_slot_after_coordinator_rejection(
            proposal=proposal,
            actor=decided_by,
        )
        log_fyp(
            decided_by,
            "FYP_COORDINATOR_PROPOSAL_REJECTED",
            "FYPProposalCoordinatorReview",
            row.pk,
            after={
                **audit_base,
                "decision": decision,
                "new_status": proposal.status,
                "remarks": remarks_clean,
                "replacement_proposal_id": replacement.pk,
            },
        )

    complete_coordinator_decision_tasks_for_proposal(template=template, proposal_id=proposal.pk)
    return row


def _effective_source_decision(decision: str) -> str:
    if decision == CoordinatorProposalDecision.APPROVED_WITH_TITLE_MODIFICATION:
        return CoordinatorProposalDecision.APPROVED
    return decision


def _next_coordinator_review_round(proposal: FYPProposal) -> int:
    max_round = proposal.coordinator_reviews.aggregate(m=Max("review_round"))["m"] or 0
    return max_round + 1


def _validate_correction_transition(
    *,
    proposal: FYPProposal,
    previous_review: FYPProposalCoordinatorReview,
    new_decision: str,
) -> None:
    allowed = {
        (decision, label)
        for decision, label in available_coordinator_correction_decisions(proposal)
    }
    if not any(decision == new_decision for decision, _label in allowed):
        raise ValueError("This coordinator decision correction is not allowed.")
    previous_effective = _effective_source_decision(previous_review.decision)
    new_effective = _effective_source_decision(new_decision)
    if previous_effective == new_effective:
        raise ValueError("The corrected decision must differ from the current decision.")


def _deselect_from_hou_if_needed(*, proposal: FYPProposal, actor) -> bool:
    if not proposal.selected_for_hou:
        return False
    template = proposal.assignment.template
    before_selected = proposal.selected_for_hou
    proposal.selected_for_hou = False
    proposal.selected_for_hou_at = None
    proposal.selected_for_hou_by = None
    proposal.save(
        update_fields=[
            "selected_for_hou",
            "selected_for_hou_at",
            "selected_for_hou_by",
            "updated_at",
        ]
    )
    payload = {
        "proposal_id": proposal.pk,
        "template_id": template.pk,
        "cycle_id": template.unit_cycle_id,
        "specialization": template.specialization,
        "level": proposal.assignment.level,
        "actor_id": actor.pk if actor else None,
        "selected": False,
        "previous_selected": before_selected,
        "via_coordinator_correction": True,
    }
    log_fyp(
        actor,
        "FYP_PROPOSAL_UNSELECTED_FOR_HOU",
        "FYPProposal",
        proposal.pk,
        before={"selected_for_hou": before_selected},
        after=payload,
    )
    return True


@transaction.atomic
def correct_coordinator_proposal_decision(
    *,
    proposal: FYPProposal,
    new_decision: str,
    corrected_by,
    correction_reason: str,
    remarks: str = "",
    approved_title: str = "",
) -> FYPProposalCoordinatorReview:
    if not getattr(settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False):
        raise ValueError("Coordinator proposal review is not enabled.")
    if not perm.user_may_correct_coordinator_proposal_decision(corrected_by, proposal):
        raise ValueError("You cannot correct the coordinator decision on this proposal.")

    correction_reason_clean = (correction_reason or "").strip()
    if not correction_reason_clean:
        raise ValueError("A correction reason is required.")

    remarks_clean = (remarks or "").strip()
    approved_title_clean = (approved_title or "").strip()

    if new_decision in (
        CoordinatorProposalDecision.RETURNED_FOR_REVISION,
        CoordinatorProposalDecision.REJECTED,
    ):
        if not remarks_clean:
            raise ValueError("Decision remarks are required for this correction.")
    elif new_decision != CoordinatorProposalDecision.APPROVED:
        raise ValueError("Invalid coordinator decision correction.")

    proposal = FYPProposal.objects.select_for_update().get(pk=proposal.pk)
    template = proposal.assignment.template

    if not ai_coordinator_review_path_enabled():
        raise ValueError("Coordinator decision correction is not available on this path.")
    if not proposal.coordinator_reviews.exists():
        raise ValueError("No coordinator decision to correct.")
    if proposal.slot >= FYP_ARCHIVED_PROPOSAL_SLOT_BASE:
        raise ValueError("Archived proposals cannot be corrected.")
    if template.status == FYPTemplate.STATUS_LOCKED:
        raise ValueError(_HOU_PACKAGE_CORRECTION_BLOCK)
    if template.hou_package_state in (
        FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU,
        FYPTemplate.HOU_PACKAGE_RETURNED,
        FYPTemplate.HOU_PACKAGE_APPROVED,
    ):
        raise ValueError(_HOU_PACKAGE_CORRECTION_BLOCK)
    if proposal.students.exists():
        raise ValueError("This proposal cannot be corrected after students have been assigned.")
    if FYPProjectWorkspace.objects.filter(proposal_id=proposal.pk).exists():
        raise ValueError(
            "This proposal cannot be corrected after a project workspace has been created."
        )

    block_reason = coordinator_correction_blocked_reason(proposal)
    if block_reason:
        raise ValueError(block_reason)

    previous_review = latest_coordinator_review(proposal)
    if previous_review is None:
        raise ValueError("No coordinator decision to correct.")

    _validate_correction_transition(
        proposal=proposal,
        previous_review=previous_review,
        new_decision=new_decision,
    )

    previous_status = proposal.status
    previous_decision = previous_review.decision
    review_round = _next_coordinator_review_round(proposal)
    now = timezone.now()
    linked_ai_review = previous_review.ai_review

    row = FYPProposalCoordinatorReview.objects.create(
        proposal=proposal,
        review_round=review_round,
        decision=new_decision,
        remarks=remarks_clean,
        approved_title=approved_title_clean,
        decided_by=corrected_by,
        decided_at=now,
        ai_review=linked_ai_review,
    )

    removed_from_hou_draft = False
    replacement_proposal_id = None

    if new_decision == CoordinatorProposalDecision.RETURNED_FOR_REVISION:
        if previous_decision in (
            CoordinatorProposalDecision.APPROVED,
            CoordinatorProposalDecision.APPROVED_WITH_TITLE_MODIFICATION,
        ):
            removed_from_hou_draft = _deselect_from_hou_if_needed(
                proposal=proposal, actor=corrected_by
            )
        proposal.status = FYPProposal.STATUS_REVISION_REQUESTED
        proposal.save(update_fields=["status", "updated_at"])
        ensure_supervisor_revision_task(template, proposal, coordinator_review=row)
        log_fyp(
            corrected_by,
            "FYP_COORDINATOR_PROPOSAL_MODIFICATIONS_REQUESTED",
            "FYPProposalCoordinatorReview",
            row.pk,
            after={
                **_audit_decision_context(
                    proposal=proposal,
                    template=template,
                    decided_by=corrected_by,
                    previous_status=previous_status,
                ),
                "decision": new_decision,
                "new_status": proposal.status,
                "remarks": remarks_clean,
                "approved_title": approved_title_clean,
                "correction": True,
                "correction_reason": correction_reason_clean,
            },
        )
    elif new_decision == CoordinatorProposalDecision.REJECTED:
        if previous_decision in (
            CoordinatorProposalDecision.APPROVED,
            CoordinatorProposalDecision.APPROVED_WITH_TITLE_MODIFICATION,
        ):
            removed_from_hou_draft = _deselect_from_hou_if_needed(
                proposal=proposal, actor=corrected_by
            )
        proposal.status = FYPProposal.STATUS_COORDINATOR_REJECTED
        proposal.save(update_fields=["status", "updated_at"])
        replacement = fyp_services.reopen_proposal_slot_after_coordinator_rejection(
            proposal=proposal,
            actor=corrected_by,
        )
        replacement_proposal_id = replacement.pk
        log_fyp(
            corrected_by,
            "FYP_COORDINATOR_PROPOSAL_REJECTED",
            "FYPProposalCoordinatorReview",
            row.pk,
            after={
                **_audit_decision_context(
                    proposal=proposal,
                    template=template,
                    decided_by=corrected_by,
                    previous_status=previous_status,
                ),
                "decision": new_decision,
                "new_status": proposal.status,
                "remarks": remarks_clean,
                "replacement_proposal_id": replacement.pk,
                "correction": True,
                "correction_reason": correction_reason_clean,
            },
        )
    elif new_decision == CoordinatorProposalDecision.APPROVED:
        proposal.status = FYPProposal.STATUS_COORDINATOR_APPROVED
        proposal.save(update_fields=["status", "updated_at"])
        complete_supervisor_revision_tasks_for_proposal(
            template=template, proposal_id=proposal.pk
        )
        log_fyp(
            corrected_by,
            "FYP_COORDINATOR_PROPOSAL_APPROVED",
            "FYPProposalCoordinatorReview",
            row.pk,
            after={
                **_audit_decision_context(
                    proposal=proposal,
                    template=template,
                    decided_by=corrected_by,
                    previous_status=previous_status,
                ),
                "decision": new_decision,
                "new_status": proposal.status,
                "correction": True,
                "correction_reason": correction_reason_clean,
            },
        )

    assignment = proposal.assignment
    log_fyp(
        corrected_by,
        "FYP_COORDINATOR_PROPOSAL_DECISION_CORRECTED",
        "FYPProposalCoordinatorReview",
        row.pk,
        after={
            "proposal_id": proposal.pk,
            "cycle_id": template.unit_cycle_id,
            "specialization": template.specialization,
            "level": assignment.level,
            "actor_id": corrected_by.pk,
            "previous_decision": previous_decision,
            "new_decision": new_decision,
            "correction_reason": correction_reason_clean,
            "previous_status": previous_status,
            "new_status": proposal.status,
            "previous_coordinator_review_id": previous_review.pk,
            "new_coordinator_review_id": row.pk,
            "removed_from_hou_draft": removed_from_hou_draft,
            "replacement_proposal_id": replacement_proposal_id,
        },
    )

    return row
