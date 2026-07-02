"""Program Coordinator approval AI readiness vs internal creator AI baseline (Phase 6C)."""

from __future__ import annotations

from apps.cdp_builder.ai_baseline import cdp_has_ai_baseline
from apps.cdp_builder.ai_baseline_submit import ensure_creator_baseline_on_submit
from apps.cdp_builder.ai_jobs import (
    CREATOR_AI_TRIGGER_SUBMIT_AUTO,
    OWNER_AI_REVIEW_PURPOSES,
    get_active_creator_ai_job_for_document,
)
from apps.cdp_builder.models import CDPAIReviewJob, CDPDocument

APPROVAL_AI_PREP_PENDING_MESSAGE = (
    "AI Review is being prepared for this CDP. Please try again shortly."
)
APPROVAL_AI_PREP_DEGRADED_MESSAGE = (
    "AI Review could not be prepared automatically. You can still run AI Review based on the current CDP."
)

READINESS_READY = "ready"
READINESS_PENDING = "pending"
READINESS_DEGRADED = "degraded"


def creator_ai_baseline_prep_failed(doc: CDPDocument) -> bool:
    """True when submit_auto creator prep failed and no baseline exists."""
    if cdp_has_ai_baseline(doc):
        return False
    if get_active_creator_ai_job_for_document(doc):
        return False
    jobs = CDPAIReviewJob.objects.filter(
        cdp_document=doc,
        purpose__in=OWNER_AI_REVIEW_PURPOSES,
        status=CDPAIReviewJob.Status.FAILED,
    ).order_by("-created_at")[:20]
    for job in jobs:
        payload = job.input_payload_json if isinstance(job.input_payload_json, dict) else {}
        if payload.get("trigger") == CREATOR_AI_TRIGGER_SUBMIT_AUTO:
            return True
    return False


def resolve_approval_ai_creator_readiness(*, doc: CDPDocument, actor) -> str:
    """
    Decide whether PC approval AI may run now.

    - ready: baseline exists (creator context may be included)
    - pending: creator AI is being prepared; do not enqueue APPROVAL_REVIEW
    - degraded: automatic prep failed; allow approval AI without creator context
    """
    if cdp_has_ai_baseline(doc):
        return READINESS_READY
    if get_active_creator_ai_job_for_document(doc):
        return READINESS_PENDING
    if creator_ai_baseline_prep_failed(doc):
        return READINESS_DEGRADED

    # Legacy / edge case: no baseline and no submit_auto job yet — queue prep now.
    ensure_creator_baseline_on_submit(doc=doc, actor=actor or doc.owner)
    if get_active_creator_ai_job_for_document(doc):
        return READINESS_PENDING
    if creator_ai_baseline_prep_failed(doc):
        return READINESS_DEGRADED
    return READINESS_PENDING
