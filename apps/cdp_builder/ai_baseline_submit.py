"""Submit-time assurance for internal creator AI baseline (Phase 6B)."""

from __future__ import annotations

from apps.cdp_builder.ai_baseline import cdp_has_ai_baseline
from apps.cdp_builder.ai_jobs import (
    CREATOR_AI_TRIGGER_SUBMIT_AUTO,
    create_cdp_ai_review_job,
    get_active_creator_ai_job_for_document,
    mark_cdp_ai_job_failed,
)
from apps.cdp_builder.ai_review_payload import build_owner_ai_payload_from_doc
from apps.cdp_builder.models import CDPAIReviewJob, CDPDocument
from apps.cdp_builder.tasks import run_cdp_ai_review_job as run_cdp_ai_review_job_task
from apps.workflows.models import AuditLog


def creator_ai_review_preparation_pending(doc: CDPDocument) -> bool:
    """True when creator AI Review is queued/running and no baseline exists yet (PC readiness hint)."""
    if cdp_has_ai_baseline(doc):
        return False
    return get_active_creator_ai_job_for_document(doc) is not None


def ensure_creator_baseline_on_submit(*, doc: CDPDocument, actor) -> CDPAIReviewJob | None:
    """
    Queue internal OWNER_REVIEW with trigger submit_auto when baseline is missing.

    Never raises; submission must complete even if Celery enqueue fails.
    """
    if cdp_has_ai_baseline(doc):
        return None
    if get_active_creator_ai_job_for_document(doc):
        return None
    if not doc.owner_id:
        return None

    payload = build_owner_ai_payload_from_doc(doc)
    payload["trigger"] = CREATOR_AI_TRIGGER_SUBMIT_AUTO

    job = create_cdp_ai_review_job(
        cdp_document=doc,
        requested_by=doc.owner,
        purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
        input_payload_json=payload,
    )

    try:
        async_result = run_cdp_ai_review_job_task.delay(job.id)
    except Exception:  # noqa: BLE001 — broker / transport failures only
        mark_cdp_ai_job_failed(job, RuntimeError("celery_enqueue_failed"))
        if actor:
            AuditLog.objects.create(
                actor=actor,
                action="CDP_AI_BASELINE_PREP_FAILED",
                entity_type="CDPAIReviewJob",
                entity_id=str(job.pk),
                after={"cdp_document_id": doc.pk},
            )
        return None

    task_id = getattr(async_result, "id", None) or getattr(async_result, "task_id", None) or ""
    if task_id:
        job.celery_task_id = str(task_id)
        job.save(update_fields=["celery_task_id", "updated_at"])

    if actor:
        AuditLog.objects.create(
            actor=actor,
            action="CDP_AI_BASELINE_PREP_QUEUED",
            entity_type="CDPAIReviewJob",
            entity_id=str(job.pk),
            after={
                "cdp_document_id": doc.pk,
                "trigger": CREATOR_AI_TRIGGER_SUBMIT_AUTO,
            },
        )
    return job
