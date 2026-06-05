"""
Celery tasks for Course Audit (Phase CA-AI-1).
"""

from __future__ import annotations

from django.db import transaction

from utascompanion.celery import app

from apps.course_audit.ai_jobs import (
    COURSE_AUDIT_AI_TERMINAL_STATUSES,
    _safe_staff_failure_hint,
    mark_course_audit_ai_job_completed,
    mark_course_audit_ai_job_failed,
    mark_course_audit_ai_job_running,
)
from apps.course_audit.ai_review_v2_pipeline import (
    CourseAuditAIPipelineError,
    pipeline_failure_admin_diagnostic,
)
from apps.course_audit.models import CourseAuditAIJob, CourseAuditRequest
from apps.course_audit.services import execute_course_audit_ai_pipeline
from apps.platform_ai.errors import PlatformAIError


@app.task(name="apps.course_audit.tasks.run_course_audit_ai_job")
def run_course_audit_ai_job(job_id: int) -> None:
    """
    Execute a queued Course Audit AI job. Idempotent for terminal job rows.
    """
    try:
        with transaction.atomic():
            job = CourseAuditAIJob.objects.select_for_update().filter(pk=job_id).first()
            if not job:
                return
            if job.status in COURSE_AUDIT_AI_TERMINAL_STATUSES:
                return
            if job.status != CourseAuditAIJob.Status.QUEUED:
                return
            mark_course_audit_ai_job_running(job)
    except Exception as exc:  # noqa: BLE001 — promote-to-running must not leave a stuck QUEUED row
        with transaction.atomic():
            locked = CourseAuditAIJob.objects.select_for_update().filter(pk=job_id).first()
            if locked and locked.status == CourseAuditAIJob.Status.QUEUED:
                hint = _safe_staff_failure_hint(exc)
                base = (
                    "The handout audit could not start in the background. "
                    "Try running the audit again, or contact an administrator."
                )
                promote_msg = f"{base} ({hint})" if hint else base
                mark_course_audit_ai_job_failed(
                    locked,
                    exc,
                    code="PROMOTE_RUNNING_FAILED"[:64],
                    request_ai_error_message=promote_msg,
                )
        return

    req_id = job.request_id
    correlation_id = (job.correlation_id or "").strip()
    pipeline_bundle: dict = {}

    try:
        req = CourseAuditRequest.objects.get(pk=req_id)
        user = job.requested_by
        if user is None:
            raise ValueError("Course audit AI job has no requested_by user.")
        pipeline_bundle = execute_course_audit_ai_pipeline(
            req,
            user,
            correlation_id=correlation_id,
        )
    except CourseAuditAIPipelineError as exc:
        with transaction.atomic():
            locked = CourseAuditAIJob.objects.select_for_update().filter(pk=job_id).first()
            if not locked or locked.status != CourseAuditAIJob.Status.RUNNING:
                return
            um = exc.cause.user_message.strip()
            if correlation_id:
                um = f"{um} Run ID (audit trace): {correlation_id}"
            mark_course_audit_ai_job_failed(
                locked,
                exc,
                code=str(exc.cause.code.value)[:64],
                admin_diagnostic=pipeline_failure_admin_diagnostic(
                    exc,
                    job_correlation_id=correlation_id,
                ),
                request_ai_error_message=um[:4000],
            )
        return
    except PlatformAIError as exc:
        with transaction.atomic():
            locked = CourseAuditAIJob.objects.select_for_update().filter(pk=job_id).first()
            if not locked or locked.status != CourseAuditAIJob.Status.RUNNING:
                return
            um = exc.user_message.strip()
            if correlation_id:
                um = f"{um} Run ID (audit trace): {correlation_id}"
            mark_course_audit_ai_job_failed(
                locked,
                exc,
                code=str(exc.code.value)[:64],
                admin_diagnostic=pipeline_failure_admin_diagnostic(
                    exc,
                    job_correlation_id=correlation_id,
                ),
                request_ai_error_message=um[:4000],
            )
        return
    except Exception as exc:  # noqa: BLE001 — task boundary
        with transaction.atomic():
            locked = CourseAuditAIJob.objects.select_for_update().filter(pk=job_id).first()
            if not locked or locked.status != CourseAuditAIJob.Status.RUNNING:
                return
            code_str = str(getattr(exc, "code", "") or "").strip() or type(exc).__name__
            mark_course_audit_ai_job_failed(
                locked,
                exc,
                code=code_str[:64],
            )
        return

    with transaction.atomic():
        locked = CourseAuditAIJob.objects.select_for_update().filter(pk=job_id).first()
        if not locked or locked.status != CourseAuditAIJob.Status.RUNNING:
            return
        req = CourseAuditRequest.objects.get(pk=req_id)
        mark_course_audit_ai_job_completed(
            locked,
            req.audit_result_json or {},
            model_used=req.ai_model or "",
            truth_snapshot_json=req.audit_truth_snapshot_json or {},
            input_snapshot_json=req.audit_input_snapshot_json or {},
            pipeline_outputs_json=pipeline_bundle or {},
        )
