"""Head of Unit package review page display context."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.urls import reverse

from . import ai_review_services
from . import hou_package_services as hou_pkg
from . import proposal_review_display as review_display
from . import title_bank_services as bank_services
from .models import (
    FYPHoUProposalDecision,
    FYPProposal,
    FYPTemplate,
    FYPUnitCycle,
)
from .proposal_review_display import (
    ai_proposal_review_status_short,
    latest_coordinator_review,
    proposal_status_badge_key_for_ui,
    proposal_status_display_for_ui,
    suggested_coordinator_action_label,
)


def _staff_display_name(user: AbstractBaseUser | None) -> str:
    if user is None:
        return "—"
    profile = getattr(user, "staff_profile", None)
    if profile and (profile.name or "").strip():
        return profile.name.strip()
    return (user.get_full_name() or "").strip() or user.username


def _package_status_label(template: FYPTemplate) -> str:
    state = template.hou_package_state or ""
    if state == FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU:
        return "Submitted to HoU"
    if state == FYPTemplate.HOU_PACKAGE_RETURNED:
        return "Returned by HoU"
    if state == FYPTemplate.HOU_PACKAGE_APPROVED or template.hou_approved_at:
        return "Approved by HoU"
    return template.get_hou_package_state_display() or "Not submitted"


def _decision_counts_line(*, pending_count: int, approved_count: int, returned_count: int) -> str:
    return f"{pending_count} pending · {approved_count} approved · {returned_count} returned"


def build_hou_review_package_summary(
    template: FYPTemplate,
    proposals: list[FYPProposal],
    *,
    cycle: FYPUnitCycle | None,
) -> dict:
    level_labels: list[str] = []
    seen_levels: set[str] = set()
    for proposal in proposals:
        label = proposal.assignment.get_level_display()
        if label not in seen_levels:
            seen_levels.add(label)
            level_labels.append(label)

    cycle_display_name = cycle.display_name if cycle else ""
    context_parts = [
        template.specialization or "",
        template.unit or "",
        template.get_branch_display() if template.branch else "",
    ]
    if cycle_display_name:
        context_parts.append(cycle_display_name)

    counts = hou_pkg.hou_proposal_decision_counts(template)

    return {
        "context_line": " · ".join(p for p in context_parts[:3] if p),
        "cycle_display_name": cycle_display_name,
        "submitted_by_name": _staff_display_name(template.hou_submitted_by),
        "submitted_at": template.hou_submitted_at,
        "proposal_count": len(proposals),
        "level_labels": level_labels,
        "levels_display": ", ".join(level_labels) if level_labels else "—",
        "package_status": _package_status_label(template),
        "package_status_key": (template.hou_package_state or "draft").lower(),
        "pending_count": counts["pending_count"],
        "approved_count": counts["approved_count"],
        "returned_count": counts["returned_count"],
        "decision_counts_line": _decision_counts_line(
            pending_count=counts["pending_count"],
            approved_count=counts["approved_count"],
            returned_count=counts["returned_count"],
        ),
    }


def build_hou_review_proposal_card(
    template: FYPTemplate,
    proposal: FYPProposal,
    *,
    cycle: FYPUnitCycle | None,
    can_act: bool,
) -> dict:
    assignment = proposal.assignment
    supervisor = assignment.supervisor
    coord_review = latest_coordinator_review(proposal)
    latest_ai = ai_review_services.get_latest_ai_review(proposal)
    latest_hou_decision = hou_pkg.latest_hou_decision_for_proposal(proposal)

    suggested_action = ""
    similarity_label = "Not available"
    similarity_badge = "neutral"

    if latest_ai is not None:
        short_status = ai_proposal_review_status_short(latest_ai)
        if short_status == "Ready":
            suggested_action = suggested_coordinator_action_label(latest_ai) or "—"
            matches = ai_review_services.gather_similarity_matches(proposal)
            sim_ctx = bank_services.resolve_similarity_check_context(proposal, matches)
            similarity_label = sim_ctx.get("badge_label") or "Checked"
            similarity_badge = sim_ctx.get("badge_key", "neutral")
        elif short_status in ("Being prepared", "Failed", "Stale"):
            suggested_action = short_status

    detail_url = ""
    if cycle:
        detail_url = reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[cycle.pk, template.pk, proposal.pk],
        )
        detail_url = f"{detail_url}?from_hou=1"

    status_badge = proposal_status_badge_key_for_ui(proposal)
    coordinator_badge_label = ""
    hou_status_badge_label = ""
    hou_status_badge_key = ""
    approved_by_hou = (
        latest_hou_decision is not None
        and latest_hou_decision.decision == FYPHoUProposalDecision.DECISION_APPROVED
    )
    returned_by_hou = (
        latest_hou_decision is not None
        and latest_hou_decision.decision == FYPHoUProposalDecision.DECISION_RETURNED
    )
    pending_hou_decision = (
        can_act
        and template.hou_package_state == FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU
        and proposal.selected_for_hou
        and latest_hou_decision is None
    )
    if approved_by_hou:
        hou_status_badge_label = "Approved by HoU"
        hou_status_badge_key = "approved"
    elif returned_by_hou:
        hou_status_badge_label = "Returned by HoU"
        hou_status_badge_key = "returned"
    elif coord_review and proposal.status == FYPProposal.STATUS_COORDINATOR_APPROVED:
        coordinator_badge_label = "Coordinator approved"

    hou_return_remarks = ""
    hou_return_remarks_snippet = ""
    if returned_by_hou and latest_hou_decision and latest_hou_decision.remarks:
        hou_return_remarks = latest_hou_decision.remarks.strip()
        hou_return_remarks_snippet = hou_return_remarks[:240]

    return {
        "proposal": proposal,
        "proposal_id": proposal.pk,
        "title": (proposal.title or "").strip() or "(no title)",
        "supervisor_name": _staff_display_name(supervisor),
        "level_label": assignment.get_level_display(),
        "slot_label": f"Request slot: {proposal.slot}" if proposal.slot else "",
        "status_display": proposal_status_display_for_ui(proposal),
        "status_badge": status_badge,
        "coordinator_badge_label": coordinator_badge_label,
        "hou_status_badge_label": hou_status_badge_label,
        "hou_status_badge_key": hou_status_badge_key,
        "pending_hou_decision": pending_hou_decision,
        "approved_by_hou": approved_by_hou,
        "returned_by_hou": returned_by_hou,
        "hou_return_remarks": hou_return_remarks,
        "hou_return_remarks_snippet": hou_return_remarks_snippet,
        "can_hou_approve": False,
        "can_hou_return": pending_hou_decision,
        "lpc_decision_label": review_display.coordinator_decision_status_label(proposal)
        if coord_review
        else "—",
        "lpc_decided_by_name": _staff_display_name(coord_review.decided_by) if coord_review else "",
        "lpc_decided_at": coord_review.decided_at if coord_review else None,
        "ai_suggested_action": suggested_action or "—",
        "similarity_label": similarity_label,
        "similarity_badge": similarity_badge,
        "detail_url": detail_url,
        "student_count": len(proposal.students.all()),
    }


def build_hou_review_page_context(
    template: FYPTemplate,
    proposals: list[FYPProposal],
    *,
    cycle: FYPUnitCycle | None,
    can_act: bool,
    review_post_url: str = "",
) -> dict:
    counts = hou_pkg.hou_proposal_decision_counts(template)
    package_summary = build_hou_review_package_summary(template, proposals, cycle=cycle)
    post_url = review_post_url or reverse("final_year_projects:hou_review", args=[template.pk])
    proposal_cards = []
    for proposal in proposals:
        card = build_hou_review_proposal_card(template, proposal, cycle=cycle, can_act=can_act)
        if card["can_hou_return"]:
            card["return_modal"] = build_hou_proposal_return_modal_fields(
                template,
                proposal,
                post_url=post_url,
                next_url=post_url,
            )
        proposal_cards.append(card)
    return {
        "package_summary": package_summary,
        "proposal_cards": proposal_cards,
        "can_bulk_approve": can_act and counts["pending_count"] > 0,
        "can_bulk_return": can_act,
        "bulk_approve_label": (
            "Approve remaining proposals"
            if counts["approved_count"] > 0 or counts["returned_count"] > 0
            else "Approve package"
        ),
        "review_complete": not can_act and template.hou_package_state in (
            FYPTemplate.HOU_PACKAGE_APPROVED,
            FYPTemplate.HOU_PACKAGE_RETURNED,
        ),
    }


def build_hou_proposal_return_modal_fields(
    template: FYPTemplate,
    proposal: FYPProposal,
    *,
    post_url: str,
    next_url: str = "",
) -> dict:
    assignment = proposal.assignment
    dialog_id = f"hou-return-dialog-{proposal.pk}"
    return {
        "dialog_id": dialog_id,
        "proposal_id": proposal.pk,
        "title": (proposal.title or "").strip() or "(no title)",
        "supervisor_name": _staff_display_name(assignment.supervisor),
        "level_label": assignment.get_level_display(),
        "return_post_url": post_url,
        "return_next_url": next_url,
    }
