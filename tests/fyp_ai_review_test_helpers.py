"""Shared helpers for FYP AI-assisted proposal review tests."""

from __future__ import annotations

from apps.final_year_projects import ai_review_services
from apps.final_year_projects.models import (
    FYPProposal,
    FYPProposalAIReview,
    FYPProposalAIReviewStatus,
)


def ensure_completed_ai_review_for_proposal(
    proposal: FYPProposal,
    *,
    requested_by,
) -> FYPProposalAIReview:
    """
    Return a completed, non-stale FYPProposalAIReview for LPC decision eligibility.

    Uses the configured provider when possible; completes synchronously when a review
    is still pending (e.g. platform_ai enqueue in local .env).
    """
    content_hash = ai_review_services.compute_proposal_content_hash(proposal)
    existing = (
        proposal.ai_reviews.filter(
            status=FYPProposalAIReviewStatus.COMPLETED,
            input_hash=content_hash,
        )
        .order_by("-created_at")
        .first()
    )
    if existing is not None:
        if proposal.status != FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION:
            proposal.status = FYPProposal.STATUS_AWAITING_COORDINATOR_DECISION
            proposal.save(update_fields=["status", "updated_at"])
        return existing

    review = ai_review_services.request_proposal_ai_review(
        proposal=proposal,
        requested_by=requested_by,
    )
    if review.status != FYPProposalAIReviewStatus.COMPLETED:
        review = ai_review_services.complete_proposal_ai_review(review)
    proposal.refresh_from_db()
    review.refresh_from_db()
    return review
