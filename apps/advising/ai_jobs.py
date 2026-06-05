"""
Advising AI background job helpers (Phase AI-7C).
"""

from __future__ import annotations

import traceback
import uuid
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.advising.ai_privacy import scrub_advising_job_admin_diagnostic
from apps.advising.models import AdvisingAIJob, AdvisingStudentProfile
from apps.platform_ai.client import admin_diagnostic_payload
from apps.platform_ai.errors import PlatformAIError

ADVISING_AI_PURPOSE_PROFILE_ANALYSIS = "PROFILE_ANALYSIS"

ADVISING_AI_ACTIVE_STATUSES: frozenset[str] = frozenset(
    {
        AdvisingAIJob.Status.QUEUED,
        AdvisingAIJob.Status.RUNNING,
    }
)

ADVISING_AI_TERMINAL_STATUSES: frozenset[str] = frozenset(
    {
        AdvisingAIJob.Status.COMPLETED,
        AdvisingAIJob.Status.FAILED,
    }
)

ADVISING_AI_QUEUED_USER_MESSAGE = "AI advising analysis is queued."
ADVISING_AI_RUNNING_USER_MESSAGE = "AI advising analysis is running in the background."
ADVISING_AI_COMPLETED_USER_MESSAGE = "AI advising analysis completed."
ADVISING_AI_FAILED_USER_MESSAGE = (
    "AI advising analysis could not be completed. Please try again later or contact your administrator."
)
ADVISING_AI_PRIVACY_STATUS_LINE = "Student identifiers are removed before AI analysis."


def latest_advising_ai_job(profile: AdvisingStudentProfile) -> AdvisingAIJob | None:
    return AdvisingAIJob.objects.filter(profile=profile).order_by("-created_at", "-id").first()


def create_advising_ai_job(
    profile: AdvisingStudentProfile,
    requested_by=None,
    *,
    purpose: str = ADVISING_AI_PURPOSE_PROFILE_ANALYSIS,
) -> AdvisingAIJob:
    return AdvisingAIJob.objects.create(
        profile=profile,
        requested_by=requested_by,
        status=AdvisingAIJob.Status.QUEUED,
        purpose=purpose,
        correlation_id=str(uuid.uuid4()),
    )


def resolve_advising_ai_job(*, profile_id: int, job_id: int | None = None) -> AdvisingAIJob | None:
    """Resolve an existing job or create one when callers only pass profile_id."""
    if job_id:
        job = AdvisingAIJob.objects.filter(pk=job_id, profile_id=profile_id).first()
        if job:
            return job
    profile = AdvisingStudentProfile.objects.filter(pk=profile_id).first()
    if not profile:
        return None
    active = (
        AdvisingAIJob.objects.filter(profile=profile, status__in=ADVISING_AI_ACTIVE_STATUSES)
        .order_by("-created_at", "-id")
        .first()
    )
    if active:
        return active
    return create_advising_ai_job(profile)


def mark_advising_ai_job_running(job: AdvisingAIJob, *, celery_task_id: str = "") -> None:
    job.status = AdvisingAIJob.Status.RUNNING
    job.started_at = timezone.now()
    if celery_task_id:
        job.celery_task_id = celery_task_id[:255]
    job.save(update_fields=["status", "started_at", "celery_task_id", "updated_at"])


def mark_advising_ai_job_completed(
    job: AdvisingAIJob,
    *,
    model_used: str = "",
    input_hash: str = "",
    privacy_summary_json: dict[str, Any] | None = None,
) -> None:
    job.model_used = (model_used or "")[:255]
    job.input_hash = (input_hash or "")[:64]
    job.privacy_summary_json = dict(privacy_summary_json or {})
    job.status = AdvisingAIJob.Status.COMPLETED
    job.completed_at = timezone.now()
    job.error_code = ""
    job.user_message = ""
    job.admin_diagnostic_json = {}
    job.save(
        update_fields=[
            "model_used",
            "input_hash",
            "privacy_summary_json",
            "status",
            "completed_at",
            "error_code",
            "user_message",
            "admin_diagnostic_json",
            "updated_at",
        ]
    )


def mark_advising_ai_job_failed_platform(job: AdvisingAIJob, exc: PlatformAIError) -> None:
    diag = scrub_advising_job_admin_diagnostic(
        admin_diagnostic_payload(
            exc,
            extra={"stage": "advising_profile_analysis"},
        )
    )
    cid = (exc.correlation_id or job.correlation_id or "").strip()
    if cid:
        job.correlation_id = cid[:64]
    job.status = AdvisingAIJob.Status.FAILED
    job.completed_at = timezone.now()
    job.error_code = str(exc.code.value)[:64]
    job.user_message = (exc.user_message or ADVISING_AI_FAILED_USER_MESSAGE).strip()[:4000]
    job.admin_diagnostic_json = diag
    job.save(
        update_fields=[
            "correlation_id",
            "status",
            "completed_at",
            "error_code",
            "user_message",
            "admin_diagnostic_json",
            "updated_at",
        ]
    )


def mark_advising_ai_job_failed_exception(
    job: AdvisingAIJob,
    exc: BaseException,
    *,
    code: str = "",
    user_message: str | None = None,
) -> None:
    job.status = AdvisingAIJob.Status.FAILED
    job.completed_at = timezone.now()
    job.error_code = (code or type(exc).__name__)[:64]
    job.user_message = (user_message or ADVISING_AI_FAILED_USER_MESSAGE).strip()[:4000]
    job.admin_diagnostic_json = scrub_advising_job_admin_diagnostic(
        {
            "exception_class": type(exc).__name__,
            "exception": str(exc)[:500],
            "traceback": traceback.format_exc()[:4000],
        }
    )
    job.save(
        update_fields=[
            "status",
            "completed_at",
            "error_code",
            "user_message",
            "admin_diagnostic_json",
            "updated_at",
        ]
    )


def mark_advising_ai_job_failed_cancelled(job: AdvisingAIJob) -> None:
    mark_advising_ai_job_failed_exception(
        job,
        RuntimeError("cancelled"),
        code="CANCELLED",
        user_message="Analysis was cancelled or the advisee profile was removed.",
    )


def advising_job_status_label(job: AdvisingAIJob | None, *, profile_status: str = "") -> str:
    if job is None:
        st = (profile_status or "").strip().upper()
        if st == "QUEUED":
            return ADVISING_AI_QUEUED_USER_MESSAGE
        if st in {"RUNNING", "PENDING"}:
            return ADVISING_AI_RUNNING_USER_MESSAGE
        if st == "READY":
            return ADVISING_AI_COMPLETED_USER_MESSAGE
        if st == "ERROR":
            return "AI advising analysis could not be completed for this profile."
        if st == "NOT_CONFIGURED":
            return "AI advising analysis is not configured for this environment."
        if st == "STALE":
            return "AI advisory insight needs refresh because the advising data changed."
        return "AI advisory insight is not available yet."
    if job.status == AdvisingAIJob.Status.QUEUED:
        return ADVISING_AI_QUEUED_USER_MESSAGE
    if job.status == AdvisingAIJob.Status.RUNNING:
        return ADVISING_AI_RUNNING_USER_MESSAGE
    if job.status == AdvisingAIJob.Status.COMPLETED:
        return ADVISING_AI_COMPLETED_USER_MESSAGE
    if job.status == AdvisingAIJob.Status.FAILED:
        cid = (job.correlation_id or "").strip()
        if cid:
            return f"AI advising analysis could not be completed. Reference ID: {cid}."
        return ADVISING_AI_FAILED_USER_MESSAGE
    return ADVISING_AI_RUNNING_USER_MESSAGE


def safe_job_status_dict(job: AdvisingAIJob | None, *, profile_status: str = "") -> dict[str, Any]:
    """Staff-safe job fields for polling JSON (no admin diagnostics or transcript text)."""
    if job is None:
        st = (profile_status or "").strip().upper()
        return {
            "job_id": None,
            "job_status": st or "",
            "status_label": advising_job_status_label(None, profile_status=profile_status),
            "is_terminal": st in {"READY", "ERROR", "NOT_CONFIGURED", "STALE"},
            "user_message": "",
            "correlation_id": "",
            "model_used": "",
            "privacy_status": ADVISING_AI_PRIVACY_STATUS_LINE,
            "created_at": "",
            "started_at": "",
            "completed_at": "",
        }
    is_terminal = job.status in ADVISING_AI_TERMINAL_STATUSES
    payload: dict[str, Any] = {
        "job_id": job.pk,
        "job_status": job.status,
        "status_label": advising_job_status_label(job, profile_status=profile_status),
        "is_terminal": is_terminal,
        "privacy_status": ADVISING_AI_PRIVACY_STATUS_LINE,
        "created_at": job.created_at.isoformat() if job.created_at else "",
        "started_at": job.started_at.isoformat() if job.started_at else "",
        "completed_at": job.completed_at.isoformat() if job.completed_at else "",
    }
    if job.status == AdvisingAIJob.Status.FAILED:
        payload["user_message"] = (job.user_message or ADVISING_AI_FAILED_USER_MESSAGE).strip()
        cid = (job.correlation_id or "").strip()
        if cid:
            payload["correlation_id"] = cid
    else:
        payload["user_message"] = ""
    if job.status == AdvisingAIJob.Status.COMPLETED and job.model_used:
        payload["model_used"] = job.model_used
    return payload


def finalize_advising_ai_job_for_profile(
    job: AdvisingAIJob,
    profile: AdvisingStudentProfile,
    *,
    bundle_meta: dict[str, Any] | None = None,
) -> None:
    """Mark job COMPLETED or FAILED from persisted profile analysis outcome."""
    profile.refresh_from_db()
    meta = bundle_meta or {}
    st = (profile.analysis_status or "").strip().upper()
    if st in {"READY", "NOT_CONFIGURED"}:
        mark_advising_ai_job_completed(
            job,
            model_used=str(meta.get("model_used") or profile.analysis_model or ""),
            input_hash=str(meta.get("input_hash") or ""),
            privacy_summary_json=meta.get("privacy_summary") or {},
        )
        return
    if st == "ERROR":
        mark_advising_ai_job_failed_exception(
            job,
            RuntimeError("advising_profile_analysis_error"),
            code="ANALYSIS_ERROR",
            user_message=ADVISING_AI_FAILED_USER_MESSAGE,
        )
        return
    mark_advising_ai_job_completed(
        job,
        model_used=str(meta.get("model_used") or ""),
        input_hash=str(meta.get("input_hash") or ""),
        privacy_summary_json=meta.get("privacy_summary") or {},
    )


def promote_advising_ai_job_running(job_id: int, *, celery_task_id: str = "") -> AdvisingAIJob | None:
    """Set QUEUED → RUNNING under row lock (Celery worker entry)."""
    try:
        with transaction.atomic():
            job = AdvisingAIJob.objects.select_for_update().filter(pk=job_id).first()
            if not job:
                return None
            if job.status in ADVISING_AI_TERMINAL_STATUSES:
                return job
            if job.status != AdvisingAIJob.Status.QUEUED:
                return job
            mark_advising_ai_job_running(job, celery_task_id=celery_task_id)
            return job
    except Exception:
        return AdvisingAIJob.objects.filter(pk=job_id).first()
