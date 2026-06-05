"""
Celery tasks for CDP Builder (Phase AI-2B / AI-5A).
"""

from __future__ import annotations

from celery import shared_task
from django.db import transaction

from apps.platform_ai.errors import PlatformAIError

from . import ai_jobs
from .ai_review_v3_pipeline import run_cdp_ai_review_v3_pipeline
from .ai_review_v3_schema import CDPAIReviewV3ValidationError
from .models import CDPAIReviewJob


@shared_task
def run_cdp_ai_review_job(job_id: int) -> None:
    """
    Execute a queued CDP AI review job. Idempotent for terminal states.
    Does not enqueue itself; callers enqueue via Celery.
    """
    job = CDPAIReviewJob.objects.filter(pk=job_id).first()
    if not job:
        return
    if job.status in (
        CDPAIReviewJob.Status.COMPLETED,
        CDPAIReviewJob.Status.FAILED,
        CDPAIReviewJob.Status.CANCELLED,
    ):
        return
    if job.status != CDPAIReviewJob.Status.QUEUED:
        return

    with transaction.atomic():
        locked = CDPAIReviewJob.objects.select_for_update().filter(pk=job_id).first()
        if not locked:
            return
        if locked.status != CDPAIReviewJob.Status.QUEUED:
            return
        ai_jobs.mark_cdp_ai_job_running(locked)

    try:
        bundle, text, used_model = run_cdp_ai_review_v3_pipeline(locked)
    except PlatformAIError as exc:
        with transaction.atomic():
            locked = CDPAIReviewJob.objects.select_for_update().filter(pk=job_id).first()
            if not locked or locked.status != CDPAIReviewJob.Status.RUNNING:
                return
            ai_jobs.mark_cdp_ai_job_failed(locked, exc)
        return
    except CDPAIReviewV3ValidationError as exc:
        with transaction.atomic():
            locked = CDPAIReviewJob.objects.select_for_update().filter(pk=job_id).first()
            if not locked or locked.status != CDPAIReviewJob.Status.RUNNING:
                return
            ai_jobs.mark_cdp_ai_job_failed_schema_validation(locked, str(exc), parsed_json=None)
        return
    except Exception as exc:  # noqa: BLE001 — boundary: store safe diagnostics only
        with transaction.atomic():
            locked = CDPAIReviewJob.objects.select_for_update().filter(pk=job_id).first()
            if not locked or locked.status != CDPAIReviewJob.Status.RUNNING:
                return
            ai_jobs.mark_cdp_ai_job_failed(locked, exc)
        return

    with transaction.atomic():
        locked = CDPAIReviewJob.objects.select_for_update().filter(pk=job_id).first()
        if not locked or locked.status != CDPAIReviewJob.Status.RUNNING:
            return

        synthesis = (bundle.get("stages") or {}).get("synthesis") or {}

        if locked.purpose == CDPAIReviewJob.Purpose.APPROVAL_REVIEW:
            log_fields = ai_jobs.parsed_approval_log_fields_from_v3(validated=synthesis)
            remarks = log_fields["suggested_rejection_reasons"]
            suggested_list = [remarks] if remarks else []
            ai_jobs.mark_cdp_ai_job_completed(
                locked,
                full_review_text=text,
                model_used=used_model,
                quick_verdict=log_fields["quick_verdict"],
                suggested_rejection_reasons=suggested_list,
                output_json=bundle,
            )
            ai_jobs.persist_approval_review_log(job=locked, full_text=text, parsed=log_fields)
        else:
            ai_jobs.mark_cdp_ai_job_completed(
                locked,
                full_review_text=text,
                model_used=used_model,
                output_json=bundle,
            )
