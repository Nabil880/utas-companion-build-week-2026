"""
AI-assisted FYP proposal review — mock and platform_ai providers (C5B/C5E).

Advisory review guidance only; Level Project Coordinator makes the official decision.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser
from django.utils import timezone

from apps.platform_ai.errors import PlatformAIError

from . import permissions as perm
from . import title_bank_services as bank_services
from .ai_review_provider import (
    FYPProviderConfigurationError,
    configured_fyp_ai_provider,
    failure_error_code,
    run_configured_proposal_review,
    staff_safe_failure_message,
    validate_fyp_ai_provider_ready,
)
from .audit import log_fyp
from .models import (
    FYPTemplate,
    FYPProposal,
    FYPProposalAIReview,
    FYPProposalAIReviewRecommendation,
    FYPProposalAIReviewRisk,
    FYPProposalAIReviewStatus,
)
from .proposal_status import AI_REVIEWABLE_PROPOSAL_STATUSES


def _ai_coordinator_review_path_enabled() -> bool:
    return bool(
        getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False)
        and getattr(settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False)
    )


def build_proposal_review_payload(proposal: FYPProposal) -> dict:
    """Staff-safe proposal content for AI review (no student or unnecessary PII)."""
    assignment = proposal.assignment
    template = assignment.template
    cycle = template.unit_cycle
    return {
        "title": (proposal.title or "").strip(),
        "description": (proposal.description or "").strip(),
        "objectives": (proposal.objectives or "").strip(),
        "expected_outcomes": (proposal.expected_outcomes or "").strip(),
        "nature_of_project": (proposal.nature_of_project or "").strip(),
        "software_used": (proposal.software_used or "").strip(),
        "idea_source": (proposal.idea_source or "").strip(),
        "level": assignment.level,
        "specialization": template.specialization,
        "unit": template.unit,
        "branch": template.branch,
        "academic_year": template.academic_year,
        "semester": template.semester,
        "cycle_display": cycle.display_name if cycle else "",
        "cycle_semester": cycle.semester if cycle else "",
    }


def compute_proposal_content_hash(proposal: FYPProposal) -> str:
    payload = build_proposal_review_payload(proposal)
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def get_latest_ai_review(proposal: FYPProposal) -> FYPProposalAIReview | None:
    return proposal.ai_reviews.order_by("-created_at").first()


@dataclass(frozen=True)
class ProposalAIReviewRequestPolicy:
    allowed: bool
    reason: str = ""
    message: str = ""
    request_button_label: str = "Request AI-assisted review"
    cycle_card_label: str = ""


def _user_role_may_initiate_ai_review(user: AbstractBaseUser, proposal: FYPProposal) -> bool:
    template = proposal.assignment.template
    if user.is_superuser:
        return True
    if perm.user_is_program_coordinator_for_template(user, template):
        return True
    if perm.user_is_upc_for_template(user, template):
        return True
    if perm.user_is_level_coordinator_for_proposal(user, proposal):
        return True
    return False


def resolve_proposal_ai_review_request_policy(
    user: AbstractBaseUser,
    proposal: FYPProposal,
) -> ProposalAIReviewRequestPolicy:
    """
    One AI-assisted review per proposal content version.
    Retry only when the latest review failed, is stale, or content hash changed.
    """
    if not getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False):
        return ProposalAIReviewRequestPolicy(
            allowed=False,
            reason="disabled",
            message="AI-assisted proposal review is not enabled.",
        )
    if not user.is_authenticated:
        return ProposalAIReviewRequestPolicy(
            allowed=False,
            reason="not_authenticated",
            message="You must be signed in to request AI-assisted review.",
        )
    template = proposal.assignment.template
    if not perm.user_may_view_template(user, template):
        return ProposalAIReviewRequestPolicy(
            allowed=False,
            reason="no_access",
            message="You cannot request AI-assisted review for this proposal.",
        )
    if template.status == FYPTemplate.STATUS_LOCKED:
        return ProposalAIReviewRequestPolicy(
            allowed=False,
            reason="template_locked",
            message="This template is locked.",
        )
    from .hou_return_routing_services import proposal_hou_return_pending_pc_routing

    if proposal_hou_return_pending_pc_routing(proposal):
        return ProposalAIReviewRequestPolicy(
            allowed=False,
            reason="hou_return_pending_routing",
            message="AI-assisted review is unavailable while the returned proposal awaits routing.",
            cycle_card_label="Awaiting PC routing after HoU return",
        )
    if proposal.status not in AI_REVIEWABLE_PROPOSAL_STATUSES:
        latest = get_latest_ai_review(proposal)
        label = ""
        if latest and latest.status == FYPProposalAIReviewStatus.COMPLETED:
            label = "Review guidance ready"
        return ProposalAIReviewRequestPolicy(
            allowed=False,
            reason="status_not_eligible",
            message="This proposal is not eligible for AI-assisted review.",
            cycle_card_label=label,
        )
    if not _user_role_may_initiate_ai_review(user, proposal):
        latest = get_latest_ai_review(proposal)
        return ProposalAIReviewRequestPolicy(
            allowed=False,
            reason="role_denied",
            message="You cannot request AI-assisted review for this proposal.",
            cycle_card_label=_cycle_card_label_for_review(latest),
        )

    latest = get_latest_ai_review(proposal)
    content_hash = compute_proposal_content_hash(proposal)

    if latest is None:
        return ProposalAIReviewRequestPolicy(
            allowed=True,
            reason="no_review_yet",
            cycle_card_label="Not requested",
        )

    if latest.status in (
        FYPProposalAIReviewStatus.PENDING,
        FYPProposalAIReviewStatus.PROCESSING,
    ):
        return ProposalAIReviewRequestPolicy(
            allowed=False,
            reason="in_progress",
            message="AI review is already being prepared.",
            cycle_card_label="Being prepared",
        )

    if latest.status == FYPProposalAIReviewStatus.FAILED:
        return ProposalAIReviewRequestPolicy(
            allowed=True,
            reason="retry_failed",
            message="AI review failed; retry available.",
            request_button_label="Request AI-assisted review again",
            cycle_card_label="Failed",
        )

    if latest.status == FYPProposalAIReviewStatus.STALE:
        return ProposalAIReviewRequestPolicy(
            allowed=True,
            reason="retry_stale",
            message="AI review is stale; updated review available.",
            request_button_label="Request AI-assisted review",
            cycle_card_label="Stale",
        )

    if latest.status == FYPProposalAIReviewStatus.COMPLETED:
        if latest.input_hash == content_hash:
            return ProposalAIReviewRequestPolicy(
                allowed=False,
                reason="completed_for_version",
                message="AI review already available for this proposal version.",
                cycle_card_label="Review guidance ready",
            )
        return ProposalAIReviewRequestPolicy(
            allowed=True,
            reason="content_changed",
            message="Proposal content changed; a new AI review may be requested.",
            cycle_card_label="Stale",
        )

    return ProposalAIReviewRequestPolicy(
        allowed=True,
        reason="eligible",
        cycle_card_label="Not requested",
    )


def _cycle_card_label_for_review(review: FYPProposalAIReview | None) -> str:
    if review is None:
        return "Not requested"
    if review.status in (FYPProposalAIReviewStatus.PENDING, FYPProposalAIReviewStatus.PROCESSING):
        return "Being prepared"
    if review.status == FYPProposalAIReviewStatus.COMPLETED:
        return "Review guidance ready"
    if review.status == FYPProposalAIReviewStatus.FAILED:
        return "Failed"
    if review.status == FYPProposalAIReviewStatus.STALE:
        return "Stale"
    return "Not requested"


def _latest_completed_ai_review(proposal: FYPProposal) -> FYPProposalAIReview | None:
    return (
        proposal.ai_reviews.filter(status=FYPProposalAIReviewStatus.COMPLETED)
        .order_by("-created_at")
        .first()
    )


def _fresh_completed_review(proposal: FYPProposal, content_hash: str) -> FYPProposalAIReview | None:
    return (
        proposal.ai_reviews.filter(
            status=FYPProposalAIReviewStatus.COMPLETED,
            input_hash=content_hash,
        )
        .order_by("-created_at")
        .first()
    )


def _proposal_reviewable_for_ai(proposal: FYPProposal) -> bool:
    template = proposal.assignment.template
    if template.status == FYPTemplate.STATUS_LOCKED:
        return False
    return proposal.status in AI_REVIEWABLE_PROPOSAL_STATUSES


def gather_similarity_matches(proposal: FYPProposal) -> list[dict]:
    limit = int(getattr(settings, "FYP_AI_MAX_PREVIOUS_PROJECT_MATCHES", 5))
    lookback = int(getattr(settings, "FYP_AI_INCLUDE_PREVIOUS_PROJECTS_LOOKBACK", 4))
    return bank_services.find_similar_previous_titles(
        proposal,
        limit=limit,
        lookback=lookback,
    )


def gather_current_cycle_similarity_matches(proposal: FYPProposal) -> list[dict]:
    from . import current_cycle_similarity_services as cc_sim

    limit = int(getattr(settings, "FYP_AI_MAX_PREVIOUS_PROJECT_MATCHES", 5))
    return cc_sim.find_similar_current_cycle_approved_proposals(proposal, limit=limit)


def build_provider_review_context(proposal: FYPProposal) -> tuple[dict, list[dict], list[dict], str, str]:
    from . import current_cycle_similarity_services as cc_sim

    payload = build_proposal_review_payload(proposal)
    previous_matches = gather_similarity_matches(proposal)
    current_cycle_matches = gather_current_cycle_similarity_matches(proposal)
    lookback = int(getattr(settings, "FYP_AI_INCLUDE_PREVIOUS_PROJECTS_LOOKBACK", 4))
    fallback_similarity_summary = cc_sim.build_multi_source_similarity_summary(
        proposal,
        previous_matches=previous_matches,
        current_cycle_matches=current_cycle_matches,
        lookback=lookback,
    )
    content_hash = compute_proposal_content_hash(proposal)
    return payload, previous_matches, current_cycle_matches, content_hash, fallback_similarity_summary


def _provider_label_for_audit() -> str:
    try:
        return configured_fyp_ai_provider()
    except FYPProviderConfigurationError:
        return (getattr(settings, "FYP_AI_REVIEW_PROVIDER", "") or "invalid").strip().lower()


_CELERY_ENQUEUE_FAILED = RuntimeError("celery_enqueue_failed")


def _audit_metadata_for_ai_review(
    proposal: FYPProposal,
    review: FYPProposalAIReview,
    *,
    provider: str,
    status: str,
    **extra,
) -> dict:
    """Non-sensitive audit payload for FYP AI review actions."""
    assignment = proposal.assignment
    template = assignment.template
    metadata = {
        "proposal_id": proposal.pk,
        "cycle_id": template.unit_cycle_id,
        "specialization": (template.specialization or "").strip(),
        "level": assignment.level,
        "requested_by_id": review.requested_by_id,
        "provider": provider,
        "status": status,
    }
    task_id = (getattr(review, "celery_task_id", None) or "").strip()
    if task_id:
        metadata["celery_task_id"] = task_id
    metadata.update(extra)
    return metadata


def _enqueue_platform_ai_review(review: FYPProposalAIReview) -> FYPProposalAIReview:
    from .ai_review_tasks import run_fyp_proposal_ai_review_task

    proposal = review.proposal
    content_hash = review.input_hash or compute_proposal_content_hash(proposal)
    try:
        async_result = run_fyp_proposal_ai_review_task.delay(review.pk)
    except Exception:
        return _fail_proposal_ai_review(review, _CELERY_ENQUEUE_FAILED, content_hash=content_hash)
    task_id = getattr(async_result, "id", None) or getattr(async_result, "task_id", None) or ""
    if task_id:
        review.celery_task_id = str(task_id)[:255]
        review.save(update_fields=["celery_task_id"])
    return review


def _apply_completed_review_output(
    review: FYPProposalAIReview,
    *,
    output: dict,
    content_hash: str,
) -> FYPProposalAIReview:
    proposal = review.proposal
    now = timezone.now()
    review.status = FYPProposalAIReviewStatus.COMPLETED
    review.input_hash = content_hash
    review.model_used = (output.get("model_used") or "").strip()
    review.correlation_id = (output.get("correlation_id") or "").strip()
    review.summary = output.get("summary") or ""
    review.similarity_summary = output.get("similarity_summary") or ""
    review.originality_risk = output.get("originality_risk") or FYPProposalAIReviewRisk.UNKNOWN
    review.feasibility_risk = output.get("feasibility_risk") or FYPProposalAIReviewRisk.UNKNOWN
    review.scope_risk = output.get("scope_risk") or FYPProposalAIReviewRisk.UNKNOWN
    review.clarity_risk = output.get("clarity_risk") or FYPProposalAIReviewRisk.UNKNOWN
    review.suggested_improvements = output.get("suggested_improvements") or []
    review.suggested_title_revision = output.get("suggested_title_revision") or ""
    review.recommendation = output.get("recommendation") or FYPProposalAIReviewRecommendation.UNKNOWN
    review.ethics_or_safety_notes = output.get("ethics_or_safety_notes") or ""
    review.error_code = ""
    review.user_message = ""
    review.completed_at = now
    review.save()
    proposal.status = FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION
    proposal.save(update_fields=["status", "updated_at"])
    from .tasks import ensure_coordinator_decision_tasks_for_proposal

    ensure_coordinator_decision_tasks_for_proposal(proposal)
    actor = review.requested_by
    if actor is not None:
        log_fyp(
            actor,
            "FYP_AI_PROPOSAL_REVIEW_COMPLETED",
            "FYPProposalAIReview",
            review.pk,
            after=_audit_metadata_for_ai_review(
                proposal,
                review,
                provider=configured_fyp_ai_provider(),
                status=FYPProposalAIReviewStatus.COMPLETED,
                recommendation=review.recommendation,
            ),
        )
    return review


def _fail_proposal_ai_review(
    review: FYPProposalAIReview,
    exc: Exception,
    *,
    content_hash: str,
) -> FYPProposalAIReview:
    review.status = FYPProposalAIReviewStatus.FAILED
    review.input_hash = content_hash
    review.error_code = failure_error_code(exc)
    review.user_message = staff_safe_failure_message(exc)
    review.completed_at = timezone.now()
    review.save()
    actor = review.requested_by
    if actor is not None:
        log_fyp(
            actor,
            "FYP_AI_PROPOSAL_REVIEW_FAILED",
            "FYPProposalAIReview",
            review.pk,
            after=_audit_metadata_for_ai_review(
                review.proposal,
                review,
                provider=_provider_label_for_audit(),
                status=FYPProposalAIReviewStatus.FAILED,
                error_code=review.error_code,
            ),
        )
    return review


def complete_proposal_ai_review(review: FYPProposalAIReview) -> FYPProposalAIReview:
    """Run configured provider synchronously and persist advisory output."""
    proposal = review.proposal
    payload, previous_matches, current_cycle_matches, content_hash, fallback_summary = (
        build_provider_review_context(proposal)
    )
    try:
        provider = validate_fyp_ai_provider_ready()
    except (FYPProviderConfigurationError, PlatformAIError) as exc:
        return _fail_proposal_ai_review(review, exc, content_hash=content_hash)
    if provider == "platform_ai":
        review.status = FYPProposalAIReviewStatus.PROCESSING
        review.input_hash = content_hash
        review.save(update_fields=["status", "input_hash"])
    try:
        output = run_configured_proposal_review(
            payload=payload,
            similarity_matches=previous_matches,
            current_cycle_matches=current_cycle_matches,
            content_hash=content_hash,
            fallback_similarity_summary=fallback_summary,
            correlation_id=review.correlation_id or None,
        )
    except (FYPProviderConfigurationError, PlatformAIError) as exc:
        return _fail_proposal_ai_review(review, exc, content_hash=content_hash)
    except Exception as exc:
        return _fail_proposal_ai_review(review, exc, content_hash=content_hash)
    return _apply_completed_review_output(review, output=output, content_hash=content_hash)


def complete_mock_proposal_ai_review(review: FYPProposalAIReview) -> FYPProposalAIReview:
    """Backward-compatible alias for tests and mock provider."""
    return complete_proposal_ai_review(review)


def request_proposal_ai_review(*, proposal: FYPProposal, requested_by) -> FYPProposalAIReview:
    if not getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False):
        raise ValueError("AI-assisted proposal review is not enabled.")
    if not _proposal_reviewable_for_ai(proposal):
        raise ValueError("This proposal is not eligible for AI-assisted review.")
    content_hash = compute_proposal_content_hash(proposal)
    policy = resolve_proposal_ai_review_request_policy(requested_by, proposal)
    if not policy.allowed:
        existing = _fresh_completed_review(proposal, content_hash)
        if existing is not None:
            return existing
        raise ValueError(
            policy.message or "You cannot request AI-assisted review for this proposal."
        )
    latest = get_latest_ai_review(proposal)
    if latest and latest.status in (
        FYPProposalAIReviewStatus.PENDING,
        FYPProposalAIReviewStatus.PROCESSING,
    ):
        return latest
    try:
        provider = validate_fyp_ai_provider_ready()
    except FYPProviderConfigurationError as exc:
        raise ValueError(str(exc)) from exc
    except PlatformAIError as exc:
        raise ValueError(staff_safe_failure_message(exc)) from exc
    review = FYPProposalAIReview.objects.create(
        proposal=proposal,
        status=FYPProposalAIReviewStatus.PENDING,
        input_hash=content_hash,
        requested_by=requested_by,
    )
    if provider == "platform_ai":
        review = _enqueue_platform_ai_review(review)
    log_fyp(
        requested_by,
        "FYP_AI_PROPOSAL_REVIEW_REQUESTED",
        "FYPProposalAIReview",
        review.pk,
        after=_audit_metadata_for_ai_review(
            proposal,
            review,
            provider=provider,
            status=FYPProposalAIReviewStatus.PENDING,
        ),
    )
    if provider == "platform_ai":
        return review
    return complete_proposal_ai_review(review)


def mark_ai_review_stale_if_content_changed(*, proposal: FYPProposal, actor) -> bool:
    """
    Mark the latest completed review stale when proposal content changed.
    Returns True when a review was marked stale.
    """
    latest = _latest_completed_ai_review(proposal)
    if latest is None:
        return False
    current_hash = compute_proposal_content_hash(proposal)
    if latest.input_hash == current_hash:
        return False
    if latest.status == FYPProposalAIReviewStatus.STALE:
        return False
    latest.status = FYPProposalAIReviewStatus.STALE
    latest.save(update_fields=["status"])
    log_fyp(
        actor,
        "FYP_AI_PROPOSAL_REVIEW_STALE",
        "FYPProposalAIReview",
        latest.pk,
        after={
            "proposal_id": proposal.pk,
            "previous_hash": latest.input_hash,
            "current_hash": current_hash,
        },
    )
    return True
