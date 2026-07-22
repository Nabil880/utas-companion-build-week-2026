"""
AI-assisted review and coordinator decision display helpers (C5C UI).
"""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser
from django.urls import reverse

from . import ai_review_services as ai_services
from . import current_cycle_similarity_services as cc_sim
from . import permissions as perm
from .models import (
    CoordinatorProposalDecision,
    FYP_ARCHIVED_PROPOSAL_SLOT_BASE,
    FYPProjectWorkspace,
    FYPProposal,
    FYPProposalAIReview,
    FYPProposalAIReviewRecommendation,
    FYPProposalAIReviewStatus,
    FYPProposalCoordinatorReview,
    FYPUnitCycle,
    FYPTemplate,
)
from .fyp_ai_prompts import (
    split_improvements_for_display,
    suggested_action_staff_label,
    unpack_review_metadata_from_summary,
)
from .proposal_status import AI_REVIEWABLE_PROPOSAL_STATUSES


def ai_coordinator_review_path_enabled() -> bool:
    return bool(
        getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False)
        and getattr(settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False)
    )


def panel_review_path_enabled() -> bool:
    return bool(
        getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False)
        and getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False)
    )


def review_workflow_enabled() -> bool:
    return ai_coordinator_review_path_enabled() or panel_review_path_enabled()


def prefer_ai_coordinator_on_cycle_pages() -> bool:
    """Cycle-first pages use AI/coordinator path when both C5B flags are on."""
    return ai_coordinator_review_path_enabled()


def suggested_coordinator_action_label(review: FYPProposalAIReview | None) -> str:
    if review is None or review.status != FYPProposalAIReviewStatus.COMPLETED:
        return ""
    _overview, _reason, suggested_action = unpack_review_metadata_from_summary(
        review.summary or ""
    )
    return suggested_action_staff_label(
        suggested_action=suggested_action,
        recommendation=review.recommendation,
    )


def suggested_action_reason(review: FYPProposalAIReview | None) -> str:
    if review is None or review.status != FYPProposalAIReviewStatus.COMPLETED:
        return ""
    _overview, reason, _suggested_action = unpack_review_metadata_from_summary(
        review.summary or ""
    )
    return reason


def ai_review_overview_text(review: FYPProposalAIReview | None) -> str:
    if review is None:
        return ""
    overview, _reason, _suggested_action = unpack_review_metadata_from_summary(
        review.summary or ""
    )
    return overview


def ai_review_should_auto_refresh(proposal: FYPProposal) -> bool:
    if proposal_has_recorded_coordinator_decision(proposal):
        return False
    latest = ai_services.get_latest_ai_review(proposal)
    if latest is None:
        return False
    return latest.status in (
        FYPProposalAIReviewStatus.PENDING,
        FYPProposalAIReviewStatus.PROCESSING,
    )


def ai_review_status_label(review: FYPProposalAIReview | None) -> str:
    if review is None:
        return "Not requested"
    status = review.status
    if status in (FYPProposalAIReviewStatus.PENDING, FYPProposalAIReviewStatus.PROCESSING):
        return "Being prepared"
    if status == FYPProposalAIReviewStatus.COMPLETED:
        return "Review guidance ready"
    if status == FYPProposalAIReviewStatus.FAILED:
        return "Failed"
    if status == FYPProposalAIReviewStatus.STALE:
        return "Stale"
    return "Not requested"


def ai_proposal_review_status_short(review: FYPProposalAIReview | None) -> str:
    """Compact AI review status for proposal detail summary lines."""
    if review is None:
        return "Not requested"
    status = review.status
    if status in (FYPProposalAIReviewStatus.PENDING, FYPProposalAIReviewStatus.PROCESSING):
        return "Being prepared"
    if status == FYPProposalAIReviewStatus.COMPLETED:
        return "Ready"
    if status == FYPProposalAIReviewStatus.FAILED:
        return "Failed"
    if status == FYPProposalAIReviewStatus.STALE:
        return "Stale"
    return "Not requested"


def ai_proposal_review_summary_line(review: FYPProposalAIReview | None) -> str:
    return f"AI Proposal Review: {ai_proposal_review_status_short(review)}"


def lpc_decision_compact_label(proposal: FYPProposal) -> str:
    label = coordinator_decision_status_label(proposal)
    mapping = {
        "Awaiting coordinator decision": "Awaiting decision",
        "Approved with title modification": "Approved with title modification",
    }
    return mapping.get(label, label)


def lpc_decision_summary_line(proposal: FYPProposal) -> str:
    return f"LPC Decision: {lpc_decision_compact_label(proposal)}"


def proposal_detail_main_badge(proposal: FYPProposal) -> tuple[str, str]:
    """Main workflow badge on proposal detail; avoids duplicating awaiting-coordinator wording."""
    if prefer_ai_coordinator_on_cycle_pages():
        if proposal.status == FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION:
            return "In review", "pending"
    return (
        proposal_status_display_for_ui(proposal),
        proposal_status_badge_key_for_ui(proposal),
    )


def suggested_action_badge_class(action_label: str) -> str:
    mapping = {
        "Approve": "approved",
        "Approve with modifications": "doing",
        "Reject": "blocked",
        "Coordinator attention needed": "neutral",
    }
    return mapping.get(action_label, "neutral")


def proposal_text_lines(text: str) -> list[str]:
    return [
        line.strip()
        for line in (text or "").replace("\r\n", "\n").split("\n")
        if line.strip()
    ]


def build_proposal_content_context(proposal: FYPProposal) -> dict:
    return {
        "description": (proposal.description or "").strip(),
        "objectives_lines": proposal_text_lines(proposal.objectives),
        "expected_outcomes_lines": proposal_text_lines(proposal.expected_outcomes),
        "nature_of_project": (proposal.nature_of_project or "").strip(),
        "software_used": (proposal.software_used or "").strip(),
        "idea_source": (proposal.idea_source or "").strip(),
        "has_content": any(
            [
                (proposal.description or "").strip(),
                (proposal.objectives or "").strip(),
                (proposal.expected_outcomes or "").strip(),
                (proposal.nature_of_project or "").strip(),
                (proposal.software_used or "").strip(),
                (proposal.idea_source or "").strip(),
            ]
        ),
    }


def ai_recommendation_display(review: FYPProposalAIReview | None) -> str:
    if review is None or review.status != FYPProposalAIReviewStatus.COMPLETED:
        return ""
    mapping = {
        FYPProposalAIReviewRecommendation.PROCEED: "Review guidance: Proceed",
        FYPProposalAIReviewRecommendation.REVISE: "Review guidance: Revise",
        FYPProposalAIReviewRecommendation.COORDINATOR_ATTENTION: (
            "Coordinator focus areas"
        ),
        FYPProposalAIReviewRecommendation.UNKNOWN: "Review guidance: Pending review",
    }
    return mapping.get(review.recommendation, "")


def latest_coordinator_review(proposal: FYPProposal) -> FYPProposalCoordinatorReview | None:
    return proposal.coordinator_reviews.order_by("-decided_at", "-pk").first()


def proposal_has_recorded_coordinator_decision(proposal: FYPProposal) -> bool:
    return proposal.coordinator_reviews.exists()


def coordinator_ai_block_reason(
    proposal: FYPProposal,
    latest_ai: FYPProposalAIReview | None,
) -> str:
    """Staff-facing reason the LPC decision form must stay hidden."""
    if not ai_coordinator_review_path_enabled():
        ai_required = getattr(settings, "FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION", False)
        if not ai_required:
            return ""
        if latest_ai is None or latest_ai.status != FYPProposalAIReviewStatus.COMPLETED:
            return (
                "A completed AI-assisted review is required before you can record a coordinator decision."
            )
        if latest_ai.status == FYPProposalAIReviewStatus.STALE:
            return (
                "Proposal content changed after the last AI-assisted review. "
                "Request fresh review guidance first."
            )
        return ""

    if latest_ai is None:
        return (
            "AI-assisted guidance must be prepared before the Level Project Coordinator decision."
        )
    if latest_ai.status in (
        FYPProposalAIReviewStatus.PENDING,
        FYPProposalAIReviewStatus.PROCESSING,
    ):
        return "AI-assisted review is being prepared."
    if latest_ai.status == FYPProposalAIReviewStatus.FAILED:
        return (
            "AI-assisted review could not be completed. Request a fresh review before "
            "recording your decision."
        )
    if latest_ai.status == FYPProposalAIReviewStatus.STALE:
        return (
            "Proposal content changed after the last AI-assisted review. "
            "Request fresh review guidance first."
        )
    if latest_ai.status != FYPProposalAIReviewStatus.COMPLETED:
        return (
            "AI-assisted guidance must be prepared before the Level Project Coordinator decision."
        )
    return ""


def coordinator_decision_status_label(proposal: FYPProposal) -> str:
    if not ai_coordinator_review_path_enabled():
        return "Not ready"
    review = latest_coordinator_review(proposal)
    if review is not None:
        mapping = {
            CoordinatorProposalDecision.APPROVED: "Approved",
            CoordinatorProposalDecision.APPROVED_WITH_TITLE_MODIFICATION: (
                "Approved with title modification"
            ),
            CoordinatorProposalDecision.RETURNED_FOR_REVISION: "Modifications requested",
            CoordinatorProposalDecision.REJECTED: "Rejected",
        }
        return mapping.get(review.decision, review.get_decision_display())
    if proposal.status == FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION:
        return "Awaiting coordinator decision"
    if proposal.status in AI_REVIEWABLE_PROPOSAL_STATUSES:
        latest_ai = ai_services.get_latest_ai_review(proposal)
        if latest_ai and latest_ai.status == FYPProposalAIReviewStatus.COMPLETED:
            return "Awaiting coordinator decision"
    return "Not ready"


def proposal_status_display_for_ui(proposal: FYPProposal) -> str:
    """Staff-facing status; coordinator wording when AI/coordinator path is active."""
    from . import hou_package_services as hou_pkg

    if hou_pkg.proposal_hou_approved(proposal):
        return "Approved by HoU"
    if prefer_ai_coordinator_on_cycle_pages():
        if proposal.status == FYPProposal.STATUS_COORDINATOR_APPROVED:
            return "Coordinator approved"
        if proposal.status == FYPProposal.STATUS_COORDINATOR_REJECTED:
            return "Coordinator rejected"
        if proposal.status == FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION:
            return "Awaiting coordinator decision"
        if proposal.status == FYPProposal.STATUS_PANEL_APPROVED:
            return "Panel approved"
    from .proposals_display import proposal_status_display

    return proposal_status_display(proposal)


def proposal_status_badge_key_for_ui(proposal: FYPProposal) -> str:
    from . import hou_package_services as hou_pkg

    if proposal.status == FYPProposal.STATUS_DRAFT and not (proposal.title or "").strip():
        return "awaiting"
    if hou_pkg.proposal_hou_approved(proposal):
        return "approved"
    if prefer_ai_coordinator_on_cycle_pages():
        if proposal.status == FYPProposal.STATUS_COORDINATOR_APPROVED:
            return "approved"
        if proposal.status == FYPProposal.STATUS_COORDINATOR_REJECTED:
            return "rejected"
        if proposal.status == FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION:
            return "pending"
    return (proposal.status or "draft").lower()


def build_ai_review_card_context(
    user: AbstractBaseUser,
    *,
    proposal: FYPProposal,
) -> dict:
    latest = ai_services.get_latest_ai_review(proposal)
    policy = ai_services.resolve_proposal_ai_review_request_policy(user, proposal)
    can_view = perm.user_may_view_ai_proposal_review(user, proposal)
    can_request = policy.allowed
    can_monitor = perm.user_may_monitor_proposal_review(user, proposal)
    request_ai_label = policy.request_button_label
    in_progress = bool(
        latest
        and latest.status
        in (FYPProposalAIReviewStatus.PENDING, FYPProposalAIReviewStatus.PROCESSING)
    )
    show_section = ai_coordinator_review_path_enabled() and (
        can_view
        or can_request
        or (in_progress and can_monitor)
        or user.is_superuser
    )
    improvements = []
    strengths = []
    concerns = []
    overview = ""
    if latest and isinstance(latest.suggested_improvements, list):
        split = split_improvements_for_display(
            [str(x) for x in latest.suggested_improvements if str(x).strip()]
        )
        strengths = split["strengths"]
        concerns = split["concerns"]
        improvements = split["suggested_improvements"]
    if latest and latest.status == FYPProposalAIReviewStatus.COMPLETED:
        overview = ai_review_overview_text(latest)
    suggested_action = suggested_coordinator_action_label(latest)
    should_auto_refresh = ai_review_should_auto_refresh(proposal)
    poll_url = ""
    if should_auto_refresh and latest:
        poll_url = reverse(
            "final_year_projects:proposal_ai_review_poll",
            args=[proposal.pk],
        )
    similarity_check = {}
    if latest and latest.status == FYPProposalAIReviewStatus.COMPLETED:
        previous_matches = ai_services.gather_similarity_matches(proposal)
        current_cycle_matches = ai_services.gather_current_cycle_similarity_matches(proposal)
        similarity_check = cc_sim.resolve_multi_source_similarity_check_context(
            proposal,
            previous_matches=previous_matches,
            current_cycle_matches=current_cycle_matches,
        )
    return {
        "show_section": show_section,
        "can_view": can_view,
        "can_request": can_request,
        "request_ai_label": request_ai_label,
        "ai_request_block_message": policy.message if not policy.allowed else "",
        "latest_review": latest,
        "status_label": ai_review_status_label(latest),
        "status_short": ai_proposal_review_status_short(latest),
        "recommendation_label": ai_recommendation_display(latest),
        "suggested_coordinator_action": suggested_action,
        "suggested_action_badge": suggested_action_badge_class(suggested_action),
        "suggested_action_reason": suggested_action_reason(latest),
        "overview_text": overview,
        "strengths": strengths,
        "concerns": concerns,
        "suggested_improvements": improvements,
        "is_stale": bool(latest and latest.status == FYPProposalAIReviewStatus.STALE),
        "is_failed": bool(latest and latest.status == FYPProposalAIReviewStatus.FAILED),
        "is_processing": bool(
            latest
            and latest.status
            in (FYPProposalAIReviewStatus.PENDING, FYPProposalAIReviewStatus.PROCESSING)
        ),
        "should_auto_refresh": should_auto_refresh,
        "poll_url": poll_url,
        "risk_badges": _risk_badges(latest),
        "similarity_check": similarity_check,
    }


def _risk_badges(review: FYPProposalAIReview | None) -> list[dict]:
    if review is None or review.status != FYPProposalAIReviewStatus.COMPLETED:
        return []
    return [
        {"label": "Originality risk", "value": review.get_originality_risk_display()},
        {"label": "Feasibility risk", "value": review.get_feasibility_risk_display()},
        {"label": "Scope risk", "value": review.get_scope_risk_display()},
        {"label": "Clarity risk", "value": review.get_clarity_risk_display()},
    ]


def build_coordinator_decision_card_context(
    user: AbstractBaseUser,
    *,
    proposal: FYPProposal,
) -> dict:
    review = latest_coordinator_review(proposal)
    show = bool(review and ai_coordinator_review_path_enabled())
    decided_by_name = ""
    if review and review.decided_by:
        profile = getattr(review.decided_by, "staff_profile", None)
        decided_by_name = (
            (profile.name if profile and profile.name else "")
            or review.decided_by.get_full_name()
            or review.decided_by.username
        )
    ai_used_label = ""
    if review and review.ai_review_id:
        ai_used_label = "AI-assisted review guidance was available at decision time."
    return {
        "show_card": show,
        "review": review,
        "decision_label": coordinator_decision_status_label(proposal) if review else "",
        "decided_by_name": decided_by_name,
        "ai_used_label": ai_used_label,
    }


def build_coordinator_decision_form_context(
    user: AbstractBaseUser,
    *,
    proposal: FYPProposal,
) -> dict:
    eligible = (
        ai_coordinator_review_path_enabled()
        and perm.user_may_decide_proposal_as_coordinator(user, proposal)
    )
    latest_ai = ai_services.get_latest_ai_review(proposal)
    ai_block_reason = coordinator_ai_block_reason(proposal, latest_ai)
    return {
        "show_form": eligible and not ai_block_reason,
        "ai_required": ai_coordinator_review_path_enabled()
        or getattr(settings, "FYP_AI_REVIEW_REQUIRED_FOR_COORDINATOR_DECISION", False),
        "ai_block_reason": ai_block_reason,
        "can_decide": eligible,
    }


_HOU_PACKAGE_CORRECTION_BLOCK = (
    "This proposal has moved to the HoU package stage and cannot be changed here."
)


def proposal_hou_return_lpc_rereview_active(proposal: FYPProposal) -> bool:
    return (
        proposal.hou_return_route == FYPProposal.HOU_RETURN_ROUTE_LPC
        and proposal.status == FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION
    )


def coordinator_correction_blocked_reason(proposal: FYPProposal) -> str:
    if proposal_hou_return_lpc_rereview_active(proposal):
        return ""
    if not ai_coordinator_review_path_enabled():
        return ""
    if not proposal.coordinator_reviews.exists():
        return ""
    if proposal.slot >= FYP_ARCHIVED_PROPOSAL_SLOT_BASE:
        return ""
    template = proposal.assignment.template
    if template.status == FYPTemplate.STATUS_LOCKED:
        return _HOU_PACKAGE_CORRECTION_BLOCK
    if template.hou_package_state in (
        FYPTemplate.HOU_PACKAGE_SUBMITTED_TO_HOU,
        FYPTemplate.HOU_PACKAGE_RETURNED,
        FYPTemplate.HOU_PACKAGE_APPROVED,
    ):
        return _HOU_PACKAGE_CORRECTION_BLOCK
    if proposal.students.exists():
        return "This proposal cannot be corrected after students have been assigned."
    if FYPProjectWorkspace.objects.filter(proposal_id=proposal.pk).exists():
        return (
            "This proposal cannot be corrected after a project workspace has been created."
        )
    return ""


def available_coordinator_correction_decisions(proposal: FYPProposal) -> list[tuple[str, str]]:
    if coordinator_correction_blocked_reason(proposal):
        return []
    review = latest_coordinator_review(proposal)
    if review is None:
        return []
    previous = review.decision
    if previous == CoordinatorProposalDecision.APPROVED_WITH_TITLE_MODIFICATION:
        previous = CoordinatorProposalDecision.APPROVED
    if previous == CoordinatorProposalDecision.APPROVED:
        if proposal.status != FYPProposal.STATUS_COORDINATOR_APPROVED:
            return []
        return [
            (
                CoordinatorProposalDecision.RETURNED_FOR_REVISION,
                "Approve with modifications",
            ),
            (CoordinatorProposalDecision.REJECTED, "Reject"),
        ]
    if previous == CoordinatorProposalDecision.RETURNED_FOR_REVISION:
        if proposal.status not in (
            FYPProposal.STATUS_REVISION_REQUESTED,
            FYPProposal.STATUS_REVISION_SUBMITTED,
        ):
            return []
        return [(CoordinatorProposalDecision.APPROVED, "Approve")]
    return []


def build_coordinator_decision_correction_context(
    user: AbstractBaseUser,
    *,
    proposal: FYPProposal,
) -> dict:
    if proposal_hou_return_lpc_rereview_active(proposal):
        return {
            "show_form": False,
            "show_blocked": False,
            "block_message": "",
            "can_correct": False,
            "choices": [],
        }
    from .hou_return_routing_services import proposal_hou_return_pending_pc_routing

    if proposal_hou_return_pending_pc_routing(proposal):
        return {
            "show_form": False,
            "show_blocked": False,
            "block_message": "",
            "can_correct": False,
            "choices": [],
        }
    can_correct = perm.user_may_correct_coordinator_proposal_decision(user, proposal)
    block_reason = coordinator_correction_blocked_reason(proposal)
    choices = available_coordinator_correction_decisions(proposal) if not block_reason else []
    has_decision = proposal.coordinator_reviews.exists()
    show_form = (
        can_correct
        and ai_coordinator_review_path_enabled()
        and has_decision
        and not block_reason
        and bool(choices)
    )
    show_blocked = (
        can_correct
        and ai_coordinator_review_path_enabled()
        and has_decision
        and bool(block_reason)
    )
    return {
        "show_form": show_form,
        "show_blocked": show_blocked,
        "block_message": block_reason,
        "can_correct": can_correct,
        "choices": choices,
    }


def proposal_detail_url(
    *,
    proposal: FYPProposal,
    cycle: FYPUnitCycle | None = None,
    template: FYPTemplate | None = None,
) -> str:
    template = template or proposal.assignment.template
    cycle = cycle or template.unit_cycle
    if cycle:
        return reverse(
            "final_year_projects:specialization_proposal_detail",
            args=[cycle.pk, template.pk, proposal.pk],
        )
    return reverse("final_year_projects:detail", args=[template.pk])


def empty_panel_detail_context() -> dict:
    return _empty_panel_card_fields()


def _proposal_shows_review_columns(proposal: FYPProposal) -> bool:
    """Hide AI/coordinator card lines on draft slots not yet in the review workflow."""
    from .models import FYPProposal as Proposal

    if proposal.status == Proposal.STATUS_DRAFT:
        return False
    post_submit_statuses = set(AI_REVIEWABLE_PROPOSAL_STATUSES) | {
        Proposal.STATUS_COORDINATOR_APPROVED,
        Proposal.STATUS_COORDINATOR_REJECTED,
        Proposal.STATUS_REVISION_REQUESTED,
    }
    return proposal.status in post_submit_statuses


def build_proposal_card_review_fields(
    user: AbstractBaseUser,
    *,
    proposal: FYPProposal,
    read_only: bool,
    template: FYPTemplate | None = None,
    panel_counts: dict[str, int] | None = None,
) -> dict:
    latest_ai = ai_services.get_latest_ai_review(proposal)
    if ai_coordinator_review_path_enabled():
        show_columns = _proposal_shows_review_columns(proposal)
        policy = ai_services.resolve_proposal_ai_review_request_policy(user, proposal)
        ai_label = policy.cycle_card_label or ai_review_status_label(latest_ai)
        return {
            "ai_review_label": ai_label if show_columns else "",
            "coordinator_label": coordinator_decision_status_label(proposal) if show_columns else "",
            "show_review_columns": show_columns,
            "request_ai_url": reverse(
                "final_year_projects:request_ai_proposal_review",
                args=[proposal.pk],
            ),
            "can_request_ai": (not read_only) and policy.allowed,
            "status_display": proposal_status_display_for_ui(proposal),
            "status_badge": proposal_status_badge_key_for_ui(proposal),
            "panel_review_label": "",
            "show_send_to_panel": False,
            "send_to_panel_url": "",
            "show_panel_not_assigned": False,
            "review_workflow_disabled_message": "",
        }
    panel_fields = (
        build_proposal_card_panel_fields(
            user,
            proposal=proposal,
            template=template,
            read_only=read_only,
            panel_counts=panel_counts or {},
        )
        if template is not None and panel_review_path_enabled()
        else _empty_panel_card_fields()
    )
    if panel_review_path_enabled():
        return {
            "ai_review_label": "",
            "coordinator_label": "",
            "show_review_columns": False,
            "request_ai_url": "",
            "can_request_ai": False,
            "status_display": None,
            "status_badge": None,
            **panel_fields,
        }
    from .proposals_display import proposal_is_submitted

    disabled_message = ""
    if not review_workflow_enabled() and proposal_is_submitted(proposal):
        disabled_message = "Review workflow is not enabled for this cycle."
    return {
        "ai_review_label": disabled_message,
        "coordinator_label": "",
        "show_review_columns": False,
        "request_ai_url": "",
        "can_request_ai": False,
        "status_display": None,
        "status_badge": None,
        "panel_review_label": "",
        "show_send_to_panel": False,
        "send_to_panel_url": "",
        "show_panel_not_assigned": False,
        "template_not_open_message": "",
        "review_workflow_disabled_message": disabled_message,
    }


def _empty_panel_card_fields() -> dict:
    return {
        "panel_review_label": "",
        "show_send_to_panel": False,
        "send_to_panel_url": "",
        "show_panel_not_assigned": False,
        "template_not_open_message": "",
        "review_workflow_disabled_message": "",
    }


def _user_may_send_proposal_to_panel_by_role(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    """Role/scope check for send-to-panel; ignores template open state and panel membership."""
    if not panel_review_path_enabled():
        return False
    template = proposal.assignment.template
    if proposal.status not in (
        FYPProposal.STATUS_SUBMITTED_BY_SUPERVISOR,
        FYPProposal.STATUS_REVISION_SUBMITTED,
    ):
        return False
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
    from .models import FYPTemplateProjectCoordinator

    return FYPTemplateProjectCoordinator.objects.filter(
        template=template, user=user, level=proposal.assignment.level
    ).exists()


def build_proposal_card_panel_fields(
    user: AbstractBaseUser,
    *,
    proposal: FYPProposal,
    template: FYPTemplate,
    read_only: bool,
    panel_counts: dict[str, int],
) -> dict:
    from .workspace_display import PRE_PANEL_SUBMITTED_STATUSES, _panel_review_summary

    result = _empty_panel_card_fields()
    if not panel_review_path_enabled():
        return result

    level = proposal.assignment.level
    panel_total = panel_counts.get(level, 0)
    could_send = perm.user_may_send_proposal_to_panel_phase3(user, proposal)
    role_ok = _user_may_send_proposal_to_panel_by_role(user, proposal)

    if proposal.status in PRE_PANEL_SUBMITTED_STATUSES:
        if role_ok and template.status != FYPTemplate.STATUS_OPEN:
            result["template_not_open_message"] = (
                "Open the FYP template before sending proposals to panel."
            )
        elif could_send and panel_total > 0 and not read_only:
            result["show_send_to_panel"] = True
            result["send_to_panel_url"] = reverse(
                "final_year_projects:send_proposal_to_panel",
                args=[proposal.pk],
            )
            result["panel_review_label"] = "Review: Ready to send to panel"
        elif role_ok and panel_total <= 0:
            result["show_panel_not_assigned"] = True
            result["panel_review_label"] = "Panel review: Not sent"
        elif role_ok:
            result["panel_review_label"] = "Panel review: Not sent"
    elif proposal.status == FYPProposal.STATUS_PANEL_REVIEW_PENDING:
        summary = _panel_review_summary(proposal, panel_total)
        result["panel_review_label"] = summary or "Panel review pending"
    elif proposal.status in (
        FYPProposal.STATUS_PANEL_APPROVED,
        FYPProposal.STATUS_PANEL_APPROVED_WITH_MODIFICATIONS,
        FYPProposal.STATUS_PANEL_REJECTED,
        FYPProposal.STATUS_REVISION_REQUESTED,
    ):
        summary = _panel_review_summary(proposal, panel_total)
        if summary:
            result["panel_review_label"] = f"Panel review: {summary}"
        else:
            result["panel_review_label"] = proposal.get_status_display()

    return result
