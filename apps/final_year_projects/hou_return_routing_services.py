"""PC/UPC routing for Head of Unit-returned proposals (H2D)."""

from __future__ import annotations

from django.utils import timezone

from . import hou_package_services as hou_pkg
from . import permissions as perm
from .audit import log_fyp
from .models import FYPHoUProposalDecision, FYPProposal, FYPProjectWorkspace
from .task_display import _staff_display_name
from .tasks import (
    complete_hou_returned_proposal_tasks_for_proposal,
    ensure_coordinator_decision_tasks_for_hou_return,
)


def _latest_hou_return_decision(proposal: FYPProposal) -> FYPHoUProposalDecision | None:
    decision = hou_pkg.latest_hou_decision_for_proposal(proposal)
    if decision is None or decision.decision != FYPHoUProposalDecision.DECISION_RETURNED:
        return None
    return decision


def proposal_hou_return_pending_pc_routing(proposal: FYPProposal) -> bool:
    if proposal.hou_return_routed_at:
        return False
    if proposal.status != FYPProposal.STATUS_COORDINATOR_APPROVED:
        return False
    if proposal.selected_for_hou:
        return False
    return _latest_hou_return_decision(proposal) is not None


def proposal_hou_return_blocks_inclusion(proposal: FYPProposal) -> bool:
    if not hou_pkg.proposal_hou_returned(proposal):
        return False
    if proposal.hou_return_route == FYPProposal.HOU_RETURN_ROUTE_SUPERVISOR_REPLACEMENT:
        return True
    if proposal.hou_return_routed_at and proposal.hou_return_route == FYPProposal.HOU_RETURN_ROUTE_LPC:
        return proposal.status != FYPProposal.STATUS_COORDINATOR_APPROVED
    return True


def _validate_hou_return_routing_preconditions(*, proposal: FYPProposal, actor) -> FYPHoUProposalDecision:
    if not perm.user_may_route_hou_returned_proposal(actor, proposal):
        raise ValueError("You cannot route this returned proposal.")
    decision = _latest_hou_return_decision(proposal)
    if decision is None:
        raise ValueError("This proposal does not have a Head of Unit return in the current round.")
    if proposal.selected_for_hou:
        raise ValueError("Returned proposal must not be included in the Head of Unit package.")
    if proposal.status != FYPProposal.STATUS_COORDINATOR_APPROVED:
        raise ValueError("Only coordinator-approved returned proposals can be routed.")
    if proposal.hou_return_routed_at:
        raise ValueError("This proposal has already been routed.")
    if proposal.students.exists():
        raise ValueError("Cannot route a proposal with assigned students.")
    if FYPProjectWorkspace.objects.filter(proposal_id=proposal.pk).exists():
        raise ValueError("Cannot route a proposal with a project workspace.")
    return decision


def _routing_audit_payload(
    *,
    proposal: FYPProposal,
    template,
    decision: FYPHoUProposalDecision,
    actor,
    routing_note: str,
    route: str,
    replacement_proposal_id: int | None = None,
) -> dict:
    return {
        "proposal_id": proposal.pk,
        "replacement_proposal_id": replacement_proposal_id,
        "template_id": template.pk,
        "cycle_id": template.unit_cycle_id,
        "specialization": template.specialization,
        "level": proposal.assignment.level,
        "actor_id": actor.pk if actor else None,
        "hou_return_decision_id": decision.pk,
        "hou_return_remarks": (decision.remarks or "").strip()[:8000],
        "routing_note": (routing_note or "").strip()[:8000],
        "package_round": decision.package_round,
        "route": route,
    }


def route_hou_return_to_lpc_phase4(
    *,
    proposal: FYPProposal,
    actor,
    routing_note: str = "",
) -> None:
    from django.db import transaction

    with transaction.atomic():
        proposal = FYPProposal.objects.select_for_update().get(pk=proposal.pk)
        decision = _validate_hou_return_routing_preconditions(proposal=proposal, actor=actor)
        template = proposal.assignment.template
        now = timezone.now()
        note = (routing_note or "").strip()
        proposal.hou_return_routed_at = now
        proposal.hou_return_route = FYPProposal.HOU_RETURN_ROUTE_LPC
        proposal.status = FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION
        proposal.selected_for_hou = False
        proposal.save(
            update_fields=[
                "hou_return_routed_at",
                "hou_return_route",
                "status",
                "selected_for_hou",
                "updated_at",
            ]
        )
        ensure_coordinator_decision_tasks_for_hou_return(
            proposal,
            hou_return_decision=decision,
            routing_note=note,
            routed_by=actor,
            routed_at=now,
        )
        complete_hou_returned_proposal_tasks_for_proposal(
            template=template,
            proposal=proposal,
            package_round=decision.package_round,
        )
        log_fyp(
            actor,
            "FYP_HOU_RETURN_ROUTED_TO_LPC",
            "FYPProposal",
            proposal.pk,
            after=_routing_audit_payload(
                proposal=proposal,
                template=template,
                decision=decision,
                actor=actor,
                routing_note=note,
                route=FYPProposal.HOU_RETURN_ROUTE_LPC,
            ),
        )


def route_hou_return_to_supervisor_replacement_phase4(
    *,
    proposal: FYPProposal,
    actor,
    routing_note: str,
) -> FYPProposal:
    from django.db import transaction

    from . import services as fyp_services

    note = (routing_note or "").strip()
    if not note:
        raise ValueError("Routing remarks are required when requesting a replacement proposal.")

    with transaction.atomic():
        proposal = FYPProposal.objects.select_for_update().get(pk=proposal.pk)
        decision = _validate_hou_return_routing_preconditions(proposal=proposal, actor=actor)
        template = proposal.assignment.template
        now = timezone.now()
        proposal.hou_return_routed_at = now
        proposal.hou_return_route = FYPProposal.HOU_RETURN_ROUTE_SUPERVISOR_REPLACEMENT
        proposal.selected_for_hou = False
        proposal.save(
            update_fields=[
                "hou_return_routed_at",
                "hou_return_route",
                "selected_for_hou",
                "updated_at",
            ]
        )
        archived, replacement = fyp_services.archive_proposal_and_create_replacement_draft(
            proposal=proposal,
            actor=actor,
        )
        complete_hou_returned_proposal_tasks_for_proposal(
            template=template,
            proposal=archived,
            package_round=decision.package_round,
        )
        log_fyp(
            actor,
            "FYP_HOU_RETURN_ROUTED_TO_SUPERVISOR_REPLACEMENT",
            "FYPProposal",
            archived.pk,
            after=_routing_audit_payload(
                proposal=archived,
                template=template,
                decision=decision,
                actor=actor,
                routing_note=note,
                route=FYPProposal.HOU_RETURN_ROUTE_SUPERVISOR_REPLACEMENT,
                replacement_proposal_id=replacement.pk,
            ),
        )
        return replacement


def hou_return_route_display(proposal: FYPProposal) -> str:
    if not proposal.hou_return_routed_at:
        return ""
    if proposal.hou_return_route == FYPProposal.HOU_RETURN_ROUTE_LPC:
        return "Routed to Level Project Coordinator"
    if proposal.hou_return_route == FYPProposal.HOU_RETURN_ROUTE_SUPERVISOR_REPLACEMENT:
        return "Replacement proposal requested from supervisor"
    return proposal.get_hou_return_route_display() or ""
