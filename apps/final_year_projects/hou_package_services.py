"""Phase 4 Head of Unit package helpers — per-proposal decisions and package recompute."""

from __future__ import annotations

from django.utils import timezone

from . import permissions as perm
from .audit import log_fyp
from .models import FYPHoUProposalDecision, FYPProposal, FYPTemplate
from .tasks import complete_hou_approval_tasks_for_template, ensure_hou_returned_proposal_tasks_for_proposal


def current_hou_package_round(template: FYPTemplate) -> int:
    return max(int(template.hou_package_round or 1), 1)


def _decisions_for_round(*, template: FYPTemplate, package_round: int | None = None):
    pkg_round = package_round if package_round is not None else current_hou_package_round(template)
    return FYPHoUProposalDecision.objects.filter(template=template, package_round=pkg_round)


def latest_hou_decision_for_proposal(
    proposal: FYPProposal,
    *,
    round: int | None = None,
) -> FYPHoUProposalDecision | None:
    template = proposal.assignment.template
    pkg_round = round if round is not None else current_hou_package_round(template)
    return (
        FYPHoUProposalDecision.objects.filter(
            proposal=proposal,
            package_round=pkg_round,
        )
        .order_by("-decided_at", "-pk")
        .first()
    )


def proposal_hou_approved(proposal: FYPProposal) -> bool:
    latest = latest_hou_decision_for_proposal(proposal)
    return latest is not None and latest.decision == FYPHoUProposalDecision.DECISION_APPROVED


def proposal_hou_returned(proposal: FYPProposal) -> bool:
    latest = latest_hou_decision_for_proposal(proposal)
    return latest is not None and latest.decision == FYPHoUProposalDecision.DECISION_RETURNED


def pending_hou_proposals_for_template(template: FYPTemplate):
    decided_ids = _decisions_for_round(template=template).values_list("proposal_id", flat=True)
    return FYPProposal.objects.filter(
        assignment__template=template,
        selected_for_hou=True,
    ).exclude(pk__in=decided_ids)


def approved_hou_proposals_for_template(template: FYPTemplate):
    approved_ids = _decisions_for_round(template=template).filter(
        decision=FYPHoUProposalDecision.DECISION_APPROVED,
    ).values_list("proposal_id", flat=True)
    return FYPProposal.objects.filter(pk__in=approved_ids)


def returned_hou_proposals_for_template(template: FYPTemplate):
    returned_ids = _decisions_for_round(template=template).filter(
        decision=FYPHoUProposalDecision.DECISION_RETURNED,
    ).values_list("proposal_id", flat=True)
    return FYPProposal.objects.filter(pk__in=returned_ids)


def proposals_in_hou_review_round(template: FYPTemplate):
    """Selected proposals plus any with a decision in the current package round."""
    from django.db.models import Q

    decided_ids = _decisions_for_round(template=template).values_list("proposal_id", flat=True)
    return FYPProposal.objects.filter(assignment__template=template).filter(
        Q(selected_for_hou=True) | Q(pk__in=decided_ids)
    )


def hou_proposal_decision_counts(template: FYPTemplate) -> dict[str, int]:
    return _hou_proposal_decision_counts(template)


def _hou_proposal_decision_counts(template: FYPTemplate) -> dict[str, int]:
    return {
        "selected_count": FYPProposal.objects.filter(
            assignment__template=template,
            selected_for_hou=True,
        ).count(),
        "pending_count": pending_hou_proposals_for_template(template).count(),
        "approved_count": approved_hou_proposals_for_template(template).count(),
        "returned_count": returned_hou_proposals_for_template(template).count(),
    }


def _hou_proposal_decision_audit_payload(
    *,
    template: FYPTemplate,
    proposal: FYPProposal,
    user,
    remarks: str = "",
) -> dict:
    counts = _hou_proposal_decision_counts(template)
    payload = {
        "proposal_id": proposal.pk,
        "template_id": template.pk,
        "cycle_id": template.unit_cycle_id,
        "specialization": template.specialization,
        "level": proposal.assignment.level,
        "actor_id": user.pk if user else None,
        "package_state": template.hou_package_state or "",
        "package_round": current_hou_package_round(template),
        **counts,
    }
    if remarks:
        payload["remarks"] = remarks.strip()[:8000]
    return payload


def _validate_proposal_for_hou_decision(*, template: FYPTemplate, proposal: FYPProposal) -> None:
    from .hou_package_display import proposal_eligible_for_hou_package_inclusion

    template = FYPTemplate.objects.get(pk=template.pk)
    if proposal.assignment.template_id != template.pk:
        raise ValueError("Proposal does not belong to this template.")
    if template.hou_package_state != FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU:
        raise ValueError("The Head of Unit package is not awaiting review.")
    if not proposal.selected_for_hou:
        raise ValueError("This proposal is not included in the active Head of Unit package.")
    if not proposal_eligible_for_hou_package_inclusion(proposal):
        raise ValueError("This proposal is not eligible for Head of Unit review.")
    if latest_hou_decision_for_proposal(proposal) is not None:
        raise ValueError("A Head of Unit decision has already been recorded for this proposal in the current round.")


def recompute_hou_package_state_phase4(*, template: FYPTemplate, actor=None) -> None:
    template.refresh_from_db()
    if template.hou_package_state != FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU:
        return

    pending_count = pending_hou_proposals_for_template(template).count()
    approved_count = approved_hou_proposals_for_template(template).count()

    if pending_count > 0:
        return

    now = timezone.now()
    if approved_count >= 1:
        template.hou_package_state = FYPTemplate.HOU_PACKAGE_APPROVED
        template.hou_approved_at = template.hou_approved_at or now
        if actor is not None:
            template.hou_reviewed_by = actor
        template.save(
            update_fields=["hou_package_state", "hou_approved_at", "hou_reviewed_by", "updated_at"]
        )
        complete_hou_approval_tasks_for_template(template)
        return

    template.hou_package_state = FYPTemplate.HOU_PACKAGE_RETURNED
    template.hou_approved_at = None
    if actor is not None:
        template.hou_reviewed_by = actor
    template.save(
        update_fields=["hou_package_state", "hou_approved_at", "hou_reviewed_by", "updated_at"]
    )
    complete_hou_approval_tasks_for_template(template)


def hou_approve_proposal_phase4(*, template: FYPTemplate, proposal: FYPProposal, actor) -> FYPHoUProposalDecision:
    if not perm.user_may_review_hou_package_phase4(actor, template):
        raise ValueError("You cannot approve this proposal.")
    _validate_proposal_for_hou_decision(template=template, proposal=proposal)
    now = timezone.now()
    decision = FYPHoUProposalDecision.objects.create(
        proposal=proposal,
        template=template,
        package_round=current_hou_package_round(template),
        decision=FYPHoUProposalDecision.DECISION_APPROVED,
        remarks="",
        decided_by=actor,
        decided_at=now,
    )
    log_fyp(
        actor,
        "FYP_HOU_PROPOSAL_APPROVED",
        "FYPProposal",
        proposal.pk,
        after=_hou_proposal_decision_audit_payload(template=template, proposal=proposal, user=actor),
    )
    recompute_hou_package_state_phase4(template=template, actor=actor)
    return decision


def hou_return_proposal_phase4(
    *,
    template: FYPTemplate,
    proposal: FYPProposal,
    actor,
    remarks: str,
) -> FYPHoUProposalDecision:
    cleaned_remarks = (remarks or "").strip()
    if not cleaned_remarks:
        raise ValueError("Remarks are required when returning a proposal.")
    if not perm.user_may_review_hou_package_phase4(actor, template):
        raise ValueError("You cannot return this proposal.")
    _validate_proposal_for_hou_decision(template=template, proposal=proposal)
    now = timezone.now()
    decision = FYPHoUProposalDecision.objects.create(
        proposal=proposal,
        template=template,
        package_round=current_hou_package_round(template),
        decision=FYPHoUProposalDecision.DECISION_RETURNED,
        remarks=cleaned_remarks[:8000],
        decided_by=actor,
        decided_at=now,
    )
    proposal.selected_for_hou = False
    proposal.selected_for_hou_at = None
    proposal.selected_for_hou_by = None
    proposal.save(
        update_fields=["selected_for_hou", "selected_for_hou_at", "selected_for_hou_by", "updated_at"]
    )
    log_fyp(
        actor,
        "FYP_HOU_PROPOSAL_RETURNED",
        "FYPProposal",
        proposal.pk,
        after=_hou_proposal_decision_audit_payload(
            template=template,
            proposal=proposal,
            user=actor,
            remarks=cleaned_remarks,
        ),
    )
    ensure_hou_returned_proposal_tasks_for_proposal(
        template=template,
        proposal=proposal,
        decision=decision,
        actor=actor,
    )
    recompute_hou_package_state_phase4(template=template, actor=actor)
    return decision


def ensure_hou_approved_decisions_for_selected_proposals(
    *,
    template: FYPTemplate,
    actor,
    proposals: list[FYPProposal] | None = None,
) -> None:
    """Bulk-approve selected proposals without a decision (full-package approve path)."""
    pkg_round = current_hou_package_round(template)
    selected = proposals
    if selected is None:
        selected = list(
            FYPProposal.objects.filter(assignment__template=template, selected_for_hou=True)
        )
    now = timezone.now()
    for proposal in selected:
        if latest_hou_decision_for_proposal(proposal, round=pkg_round) is not None:
            continue
        FYPHoUProposalDecision.objects.create(
            proposal=proposal,
            template=template,
            package_round=pkg_round,
            decision=FYPHoUProposalDecision.DECISION_APPROVED,
            remarks="",
            decided_by=actor,
            decided_at=now,
        )
