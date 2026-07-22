"""
Celery tasks for FYP AI-assisted proposal review (FYP-AI-REAL-H2).
"""

from __future__ import annotations

from celery import shared_task
from django.db import transaction

from .models import FYPProposalAIReview, FYPProposalAIReviewStatus


@shared_task
def run_fyp_proposal_ai_review_task(review_id: int) -> None:
    """
    Execute a queued FYP proposal AI review. Idempotent for terminal states.
    """
    review = (
        FYPProposalAIReview.objects.select_related(
            "proposal",
            "proposal__assignment",
            "proposal__assignment__template",
            "requested_by",
        )
        .filter(pk=review_id)
        .first()
    )
    if review is None:
        return
    if review.status in (
        FYPProposalAIReviewStatus.COMPLETED,
        FYPProposalAIReviewStatus.FAILED,
    ):
        return

    with transaction.atomic():
        locked = (
            FYPProposalAIReview.objects.select_for_update()
            .filter(pk=review_id)
            .first()
        )
        if locked is None:
            return
        if locked.status in (
            FYPProposalAIReviewStatus.COMPLETED,
            FYPProposalAIReviewStatus.FAILED,
        ):
            return

    review = (
        FYPProposalAIReview.objects.select_related(
            "proposal",
            "proposal__assignment",
            "proposal__assignment__template",
            "requested_by",
        )
        .filter(pk=review_id)
        .first()
    )
    if review is None:
        return

    from .ai_review_services import complete_proposal_ai_review

    complete_proposal_ai_review(review)
