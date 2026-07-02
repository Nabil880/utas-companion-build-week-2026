"""
CDP AI review job helpers (Phase AI-2B).
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import timedelta
from typing import Any

from django.urls import reverse
from django.utils import timezone

from apps.platform_ai.client import admin_diagnostic_payload
from apps.platform_ai.errors import AIErrorCode, DEFAULT_USER_MESSAGES, PlatformAIError

from .ai_review_v3_display import DISPLAY_FORMAT_LEGACY, structured_display_for_job
from .models import CDPAIApprovalReview, CDPAIReviewJob, CDPDocument

# Staff-facing progress copy for JSON status (matches CDP edit / task poll UX).
CDP_OWNER_AI_QUEUED_USER_MESSAGE = (
    "AI review is queued and waiting for the background worker…"
)
CDP_OWNER_AI_RUNNING_USER_MESSAGE = "AI review is being processed…"
CDP_APPROVAL_AI_QUEUED_USER_MESSAGE = (
    "Approval AI review is queued and waiting for the background worker…"
)
CDP_APPROVAL_AI_RUNNING_USER_MESSAGE = "Approval AI review is being processed…"

OWNER_AI_REVIEW_PURPOSES = (
    CDPAIReviewJob.Purpose.OWNER_REVIEW,
    CDPAIReviewJob.Purpose.FOLLOW_UP_REVIEW,
)

CREATOR_AI_TRIGGER_MANUAL = "manual"
CREATOR_AI_TRIGGER_SUBMIT_AUTO = "submit_auto"

MANUAL_CREATOR_AI_RUN_LIMIT = 3
MANUAL_CREATOR_AI_RUN_LIMIT_MESSAGE = (
    "AI Review has already been run 3 times for this CDP. "
    "Please use the current feedback to finalize your CDP."
)

MANUAL_CREATOR_AI_COUNT_STATUSES = (
    CDPAIReviewJob.Status.QUEUED,
    CDPAIReviewJob.Status.RUNNING,
    CDPAIReviewJob.Status.COMPLETED,
)


def count_manual_creator_ai_runs(*, cdp_document: CDPDocument) -> int:
    """
    Manual creator AI runs that consume the per-CDP limit (Phase 6A).

    Counts OWNER_REVIEW and FOLLOW_UP_REVIEW jobs in QUEUED, RUNNING, or COMPLETED
    with trigger manual or legacy (no trigger key). Excludes submit_auto, FAILED,
    CANCELLED, and APPROVAL_REVIEW.
    """
    jobs = CDPAIReviewJob.objects.filter(
        cdp_document=cdp_document,
        purpose__in=OWNER_AI_REVIEW_PURPOSES,
        status__in=MANUAL_CREATOR_AI_COUNT_STATUSES,
    ).only("input_payload_json")
    count = 0
    for job in jobs:
        payload = job.input_payload_json if isinstance(job.input_payload_json, dict) else {}
        trigger = payload.get("trigger")
        if trigger == CREATOR_AI_TRIGGER_SUBMIT_AUTO:
            continue
        if trigger is None or trigger == CREATOR_AI_TRIGGER_MANUAL:
            count += 1
    return count


def is_cdp_ai_job_stale(job: CDPAIReviewJob, *, minutes: int = 10) -> bool:
    """
    True when a non-terminal job has been QUEUED or RUNNING longer than ``minutes``.
    Used for UI hints only; jobs are not auto-failed for staleness.
    """
    if job.status not in (CDPAIReviewJob.Status.QUEUED, CDPAIReviewJob.Status.RUNNING):
        return False
    anchor = job.started_at if job.status == CDPAIReviewJob.Status.RUNNING else None
    anchor = anchor or job.created_at
    if not anchor:
        return False
    return timezone.now() - anchor > timedelta(minutes=minutes)


def cancel_stale_queued_cdp_ai_jobs(
    *,
    cdp_document: CDPDocument,
    requested_by,
    purpose: str,
    minutes: int = 10,
) -> int:
    """
    Mark QUEUED jobs older than ``minutes`` as CANCELLED so a new run is not blocked
    after broker-dropped or never-registered-worker task incidents.
    """
    cutoff = timezone.now() - timedelta(minutes=minutes)
    return CDPAIReviewJob.objects.filter(
        cdp_document=cdp_document,
        requested_by=requested_by,
        purpose=purpose,
        status=CDPAIReviewJob.Status.QUEUED,
        created_at__lt=cutoff,
    ).update(status=CDPAIReviewJob.Status.CANCELLED, updated_at=timezone.now())


def _cdp_ai_job_is_terminal(job: CDPAIReviewJob) -> bool:
    return job.status in (
        CDPAIReviewJob.Status.COMPLETED,
        CDPAIReviewJob.Status.FAILED,
        CDPAIReviewJob.Status.CANCELLED,
    )


def _cdp_ai_job_status_label(job: CDPAIReviewJob) -> str:
    try:
        return CDPAIReviewJob.Status(job.status).label
    except ValueError:
        return job.status


def get_active_owner_ai_review_job(*, cdp_document: CDPDocument, requested_by) -> CDPAIReviewJob | None:
    """Latest QUEUED or RUNNING owner/follow-up AI job for this document and user."""
    return (
        CDPAIReviewJob.objects.filter(
            cdp_document=cdp_document,
            requested_by=requested_by,
            purpose__in=OWNER_AI_REVIEW_PURPOSES,
            status__in=(CDPAIReviewJob.Status.QUEUED, CDPAIReviewJob.Status.RUNNING),
        )
        .order_by("-created_at")
        .first()
    )


def get_active_creator_ai_job_for_document(cdp_document: CDPDocument) -> CDPAIReviewJob | None:
    """Latest QUEUED or RUNNING creator AI job for this CDP (any requester)."""
    return (
        CDPAIReviewJob.objects.filter(
            cdp_document=cdp_document,
            purpose__in=OWNER_AI_REVIEW_PURPOSES,
            status__in=(CDPAIReviewJob.Status.QUEUED, CDPAIReviewJob.Status.RUNNING),
        )
        .order_by("-created_at")
        .first()
    )


def latest_completed_creator_ai_job_for_document(cdp_document: CDPDocument) -> CDPAIReviewJob | None:
    """Most recent completed owner or follow-up creator AI job for this CDP (document-scoped)."""
    return (
        CDPAIReviewJob.objects.filter(
            cdp_document=cdp_document,
            purpose__in=OWNER_AI_REVIEW_PURPOSES,
            status=CDPAIReviewJob.Status.COMPLETED,
        )
        .order_by("-completed_at", "-created_at")
        .first()
    )


def latest_completed_owner_ai_result_job(
    *, cdp_document: CDPDocument, requested_by
) -> CDPAIReviewJob | None:
    """Most recent completed owner or follow-up AI job for display."""
    return (
        CDPAIReviewJob.objects.filter(
            cdp_document=cdp_document,
            requested_by=requested_by,
            purpose__in=OWNER_AI_REVIEW_PURPOSES,
            status=CDPAIReviewJob.Status.COMPLETED,
        )
        .order_by("-completed_at", "-created_at")
        .first()
    )


def latest_owner_ai_review_job_for_user(*, cdp_document: CDPDocument, requested_by) -> CDPAIReviewJob | None:
    """Most recent owner AI job for this document and user (any status)."""
    return (
        CDPAIReviewJob.objects.filter(
            cdp_document=cdp_document,
            requested_by=requested_by,
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
        )
        .order_by("-created_at")
        .first()
    )


def owner_ai_job_status_dict(job: CDPAIReviewJob) -> dict[str, Any]:
    """JSON-safe status payload for owner AI jobs (no admin diagnostics)."""

    def iso(dt):
        return dt.isoformat() if dt else None

    review = ""
    model_used = ""
    user_message = ""
    error_code = ""
    correlation_id = ""

    out_schema = ""
    has_structured = False
    structured_display = None
    review_format = DISPLAY_FORMAT_LEGACY
    if job.status == CDPAIReviewJob.Status.COMPLETED:
        review = job.full_review_text or ""
        model_used = job.model_used or ""
        oj = job.output_json if isinstance(getattr(job, "output_json", None), dict) else {}
        out_schema = _output_schema_version_from_job_json(oj)
        structured_display = structured_display_for_job(job)
        if structured_display:
            has_structured = True
            review_format = str(structured_display.get("format") or DISPLAY_FORMAT_LEGACY)
        else:
            has_structured = bool(out_schema)
    elif job.status == CDPAIReviewJob.Status.FAILED:
        user_message = job.user_message or ""
        error_code = job.error_code or ""
        correlation_id = job.correlation_id or ""
    elif job.status == CDPAIReviewJob.Status.RUNNING:
        model_used = job.model_used or ""
        user_message = CDP_OWNER_AI_RUNNING_USER_MESSAGE
    elif job.status == CDPAIReviewJob.Status.QUEUED:
        user_message = CDP_OWNER_AI_QUEUED_USER_MESSAGE
    elif job.status == CDPAIReviewJob.Status.CANCELLED:
        user_message = "This AI review was cancelled."

    is_terminal = _cdp_ai_job_is_terminal(job)
    is_stale = (not is_terminal) and is_cdp_ai_job_stale(job, minutes=10)

    return {
        "job_id": job.pk,
        "purpose": job.purpose,
        "status": job.status,
        "status_label": _cdp_ai_job_status_label(job),
        "is_terminal": is_terminal,
        "is_stale": is_stale,
        "review": review,
        "model_used": model_used,
        "user_message": user_message,
        "error_code": error_code,
        "correlation_id": correlation_id,
        "created_at": iso(job.created_at),
        "started_at": iso(job.started_at),
        "completed_at": iso(job.completed_at),
        "output_schema_version": out_schema,
        "has_structured_output": has_structured,
        "review_format": review_format,
        "structured_display": structured_display,
    }


def owner_ai_review_job_bootstrap_dict(job: CDPAIReviewJob) -> dict[str, Any]:
    """Edit-page bootstrap: status fields plus relative status_url for polling."""
    out = owner_ai_job_status_dict(job)
    out["status_url"] = reverse(
        "cdp_ai_review_job_status",
        kwargs={"pk": job.cdp_document_id, "job_id": job.pk},
    )
    return out


def get_active_approval_ai_review_job(*, cdp_document: CDPDocument, requested_by) -> CDPAIReviewJob | None:
    return (
        CDPAIReviewJob.objects.filter(
            cdp_document=cdp_document,
            requested_by=requested_by,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
            status__in=(CDPAIReviewJob.Status.QUEUED, CDPAIReviewJob.Status.RUNNING),
        )
        .order_by("-created_at")
        .first()
    )


def latest_approval_ai_review_job_for_user(*, cdp_document: CDPDocument, requested_by) -> CDPAIReviewJob | None:
    return (
        CDPAIReviewJob.objects.filter(
            cdp_document=cdp_document,
            requested_by=requested_by,
            purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
        )
        .order_by("-created_at")
        .first()
    )


def _suggested_rejection_str_from_job(job: CDPAIReviewJob) -> str:
    raw = job.suggested_rejection_reasons
    if isinstance(raw, list):
        return "\n".join(str(x) for x in raw if str(x).strip()).strip()
    return (str(raw) if raw else "").strip()


def approval_ai_job_status_dict(job: CDPAIReviewJob) -> dict[str, Any]:
    """JSON-safe status for PC approval AI jobs (no admin diagnostics)."""

    def iso(dt):
        return dt.isoformat() if dt else None

    quick_verdict = ""
    full_review = ""
    suggested_rejection_reasons = ""
    model_used = ""
    user_message = ""
    error_code = ""
    correlation_id = ""
    out_schema = ""
    has_structured = False
    structured_display = None
    review_format = DISPLAY_FORMAT_LEGACY
    if job.status == CDPAIReviewJob.Status.COMPLETED:
        quick_verdict = job.quick_verdict or ""
        full_review = job.full_review_text or ""
        suggested_rejection_reasons = _suggested_rejection_str_from_job(job)
        model_used = job.model_used or ""
        oj = job.output_json if isinstance(getattr(job, "output_json", None), dict) else {}
        out_schema = _output_schema_version_from_job_json(oj)
        structured_display = structured_display_for_job(job)
        if structured_display:
            has_structured = True
            review_format = str(structured_display.get("format") or DISPLAY_FORMAT_LEGACY)
        else:
            has_structured = bool(out_schema)
    elif job.status == CDPAIReviewJob.Status.FAILED:
        user_message = job.user_message or ""
        error_code = job.error_code or ""
        correlation_id = job.correlation_id or ""
    elif job.status == CDPAIReviewJob.Status.RUNNING:
        model_used = job.model_used or ""
        user_message = CDP_APPROVAL_AI_RUNNING_USER_MESSAGE
    elif job.status == CDPAIReviewJob.Status.QUEUED:
        user_message = CDP_APPROVAL_AI_QUEUED_USER_MESSAGE
    elif job.status == CDPAIReviewJob.Status.CANCELLED:
        user_message = "This approval AI review was cancelled."

    is_terminal = _cdp_ai_job_is_terminal(job)
    is_stale = (not is_terminal) and is_cdp_ai_job_stale(job, minutes=10)

    return {
        "job_id": job.pk,
        "purpose": job.purpose,
        "status": job.status,
        "status_label": _cdp_ai_job_status_label(job),
        "is_terminal": is_terminal,
        "is_stale": is_stale,
        "quick_verdict": quick_verdict,
        "full_review": full_review,
        "suggested_rejection_reasons": suggested_rejection_reasons,
        "model_used": model_used,
        "user_message": user_message,
        "error_code": error_code,
        "correlation_id": correlation_id,
        "created_at": iso(job.created_at),
        "started_at": iso(job.started_at),
        "completed_at": iso(job.completed_at),
        "output_schema_version": out_schema,
        "has_structured_output": has_structured,
        "review_format": review_format,
        "structured_display": structured_display,
    }


def approval_ai_review_job_bootstrap_dict(job: CDPAIReviewJob) -> dict[str, Any]:
    out = approval_ai_job_status_dict(job)
    out["status_url"] = reverse(
        "cdp_ai_approval_review_job_status",
        kwargs={"pk": job.cdp_document_id, "job_id": job.pk},
    )
    return out


def build_cdp_ai_input_fingerprint(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:64]


def _http_status_from_admin_message(admin_message: str) -> int | None:
    if not admin_message:
        return None
    m = re.search(r"OpenAI HTTP (\d{3})", admin_message)
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def create_cdp_ai_review_job(
    *,
    cdp_document: CDPDocument,
    requested_by,
    purpose: str,
    input_payload_json: dict[str, Any],
    workflow_task_id: int | None = None,
) -> CDPAIReviewJob:
    fp = build_cdp_ai_input_fingerprint(input_payload_json)
    return CDPAIReviewJob.objects.create(
        cdp_document=cdp_document,
        requested_by=requested_by,
        purpose=purpose,
        status=CDPAIReviewJob.Status.QUEUED,
        input_payload_json=input_payload_json,
        input_fingerprint=fp,
        workflow_task_id=workflow_task_id,
    )


def mark_cdp_ai_job_running(job: CDPAIReviewJob) -> None:
    now = timezone.now()
    job.status = CDPAIReviewJob.Status.RUNNING
    job.started_at = now
    job.save(update_fields=["status", "started_at", "updated_at"])


def _normalize_suggested_json(suggested_rejection_reasons: list | str | None) -> list:
    if suggested_rejection_reasons is None:
        return []
    if isinstance(suggested_rejection_reasons, str):
        return [suggested_rejection_reasons] if suggested_rejection_reasons.strip() else []
    if isinstance(suggested_rejection_reasons, list):
        return suggested_rejection_reasons
    return []


def mark_cdp_ai_job_completed(
    job: CDPAIReviewJob,
    *,
    full_review_text: str,
    model_used: str,
    quick_verdict: str = "",
    suggested_rejection_reasons: list | str | None = None,
    output_json: dict[str, Any] | None = None,
) -> None:
    now = timezone.now()
    job.status = CDPAIReviewJob.Status.COMPLETED
    job.full_review_text = full_review_text
    job.model_used = model_used
    job.quick_verdict = quick_verdict
    job.suggested_rejection_reasons = _normalize_suggested_json(suggested_rejection_reasons)
    job.output_json = {} if output_json is None else output_json
    job.completed_at = now
    job.error_code = ""
    job.user_message = ""
    job.admin_diagnostic_json = {}
    job.save(
        update_fields=[
            "status",
            "full_review_text",
            "output_json",
            "model_used",
            "quick_verdict",
            "suggested_rejection_reasons",
            "completed_at",
            "error_code",
            "user_message",
            "admin_diagnostic_json",
            "updated_at",
        ]
    )


def mark_cdp_ai_job_failed(job: CDPAIReviewJob, error: BaseException) -> None:
    now = timezone.now()
    job.status = CDPAIReviewJob.Status.FAILED
    job.completed_at = now
    if isinstance(error, PlatformAIError):
        job.error_code = error.code.value
        job.user_message = error.user_message
        http = _http_status_from_admin_message(error.admin_message)
        job.admin_diagnostic_json = admin_diagnostic_payload(
            error,
            http_status=http,
            extra={"purpose": "cdp_ai_review_job", "job_id": job.pk},
        )
        job.correlation_id = error.correlation_id
    else:
        job.error_code = AIErrorCode.AI_UNKNOWN.value
        job.user_message = DEFAULT_USER_MESSAGES[AIErrorCode.AI_UNKNOWN]
        job.admin_diagnostic_json = {
            "code": AIErrorCode.AI_UNKNOWN.value,
            "exc_type": type(error).__name__,
            "exc_message": str(error)[:2000],
            "job_id": job.pk,
        }
        job.correlation_id = ""
    job.save(
        update_fields=[
            "status",
            "completed_at",
            "error_code",
            "user_message",
            "admin_diagnostic_json",
            "correlation_id",
            "updated_at",
        ]
    )


def mark_cdp_ai_job_failed_schema_validation(
    job: CDPAIReviewJob,
    detail: str,
    *,
    parsed_json: dict[str, Any] | None = None,
) -> None:
    """Mark FAILED after Creator v2 JSON failed local schema validation (no provider secrets)."""
    now = timezone.now()
    job.status = CDPAIReviewJob.Status.FAILED
    job.completed_at = now
    job.full_review_text = ""
    job.output_json = {}
    job.error_code = AIErrorCode.AI_SCHEMA_VALIDATION_FAILED.value
    job.user_message = DEFAULT_USER_MESSAGES[AIErrorCode.AI_SCHEMA_VALIDATION_FAILED]
    keys = sorted(parsed_json.keys()) if isinstance(parsed_json, dict) else []
    job.admin_diagnostic_json = {
        "code": job.error_code,
        "validation_detail": (detail or "")[:2000],
        "parsed_top_level_keys": keys,
        "job_id": job.pk,
        "purpose": "cdp_ai_review_job",
    }
    job.correlation_id = str(uuid.uuid4())
    job.save(
        update_fields=[
            "status",
            "completed_at",
            "full_review_text",
            "output_json",
            "error_code",
            "user_message",
            "admin_diagnostic_json",
            "correlation_id",
            "updated_at",
        ]
    )


def _output_schema_version_from_job_json(oj: dict[str, Any]) -> str:
    if not oj:
        return ""
    if oj.get("schema_version") == "cdp_ai_followup_bundle_v1":
        followup = oj.get("followup_review") if isinstance(oj.get("followup_review"), dict) else {}
        return str(followup.get("schema_version") or oj.get("schema_version") or "")
    if oj.get("schema_version") == "cdp_ai_review_v3_bundle":
        stages = oj.get("stages") if isinstance(oj.get("stages"), dict) else {}
        synthesis = stages.get("synthesis") if isinstance(stages.get("synthesis"), dict) else {}
        return str(synthesis.get("schema_version") or oj.get("schema_version") or "")
    return str(oj.get("schema_version") or "")


def parsed_approval_log_fields_from_v2(*, validated: dict[str, Any]) -> dict[str, str]:
    """Map Approver Review v2 JSON to ``CDPAIApprovalReview`` / job quick fields (no DB renames)."""
    return {
        "quick_verdict": str(validated.get("quick_summary") or "").strip(),
        "suggested_rejection_reasons": str(validated.get("suggested_return_remarks") or "").strip(),
    }


def parsed_approval_log_fields_from_v3(*, validated: dict[str, Any]) -> dict[str, str]:
    """Map Approver Review v3 synthesis JSON to approval log fields (no DB renames)."""
    return parsed_approval_log_fields_from_v2(validated=validated)


def persist_approval_review_log(*, job: CDPAIReviewJob, full_text: str, parsed: dict[str, str]) -> CDPAIApprovalReview:
    if not job.requested_by_id:
        raise ValueError("requested_by is required to create CDPAIApprovalReview.")
    return CDPAIApprovalReview.objects.create(
        cdp_document=job.cdp_document,
        run_by=job.requested_by,
        quick_verdict=parsed["quick_verdict"],
        full_review=full_text,
        suggested_rejection_reasons=parsed["suggested_rejection_reasons"],
    )
