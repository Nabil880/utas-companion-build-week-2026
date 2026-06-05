"""
Course Audit AI background job helpers (Phase CA-AI-1).
"""

from __future__ import annotations

import traceback
import uuid
from datetime import timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.course_audit.models import CourseAuditAIJob, CourseAuditRequest

COURSE_AUDIT_AI_PURPOSE_DEFAULT = "COURSE_AUDIT_REVIEW"

COURSE_AUDIT_AI_ACTIVE_STATUSES: frozenset[str] = frozenset(
    {
        CourseAuditAIJob.Status.QUEUED,
        CourseAuditAIJob.Status.RUNNING,
    }
)

COURSE_AUDIT_AI_TERMINAL_STATUSES: frozenset[str] = frozenset(
    {
        CourseAuditAIJob.Status.COMPLETED,
        CourseAuditAIJob.Status.FAILED,
        CourseAuditAIJob.Status.CANCELLED,
    }
)

COURSE_AUDIT_AI_CANCELLED_USER_MESSAGE = (
    "This AI handout audit was cancelled. You can run it again when ready."
)

# Wording aligned with CDP Builder background AI (operational, not infra lectures).
COURSE_AUDIT_AI_QUEUED_USER_MESSAGE = (
    "AI handout audit is queued and waiting for the background worker…"
)
COURSE_AUDIT_AI_RUNNING_USER_MESSAGE = (
    "AI handout audit is running. A full review often takes several minutes while "
    "handouts and the course plan are analyzed."
)
COURSE_AUDIT_AI_COMPLETED_USER_MESSAGE = "AI handout audit is complete."
COURSE_AUDIT_AI_FAILED_USER_MESSAGE = (
    "AI handout audit could not be completed. "
    "Please try again later or contact the system administrator."
)

# Shown on CourseAuditRequest.ai_error when Celery finished but our row stayed queued.
COURSE_AUDIT_AI_BROKER_DESYNC_USER_MESSAGE = (
    "The handout audit stopped in the background before results were saved. "
    "Try running it again. If it keeps failing, check the worker logs or contact an administrator."
)

# Celery AsyncResult.state values that mean our QUEUED row is stale and must be healed.
_BROKER_TERMINAL_MISMATCH_STATES: frozenset[str] = frozenset({"FAILURE", "REVOKED"})


def _safe_staff_failure_hint(error: BaseException, *, max_len: int = 220) -> str:
    """One-line, truncated summary for PC-facing copy. Avoid echoing obvious secrets."""
    name = type(error).__name__
    detail = str(error).strip().replace("\n", " ")
    if not detail:
        return name
    s = f"{name}: {detail}"
    if len(s) > max_len:
        s = s[: max_len - 1] + "…"
    lowered = s.lower()
    for token in ("password", "secret", "api_key", "authorization", "bearer "):
        if token in lowered:
            return f"{name}: [detail hidden]"
    return s


def is_course_audit_ai_job_stale(
    job: CourseAuditAIJob,
    *,
    queued_minutes: int = 10,
    running_minutes: int = 45,
) -> bool:
    """UI hint only — jobs are not auto-failed."""
    if job.status == CourseAuditAIJob.Status.QUEUED:
        anchor = job.created_at
        return bool(anchor and timezone.now() - anchor > timedelta(minutes=queued_minutes))
    if job.status == CourseAuditAIJob.Status.RUNNING:
        anchor = job.started_at or job.created_at
        return bool(anchor and timezone.now() - anchor > timedelta(minutes=running_minutes))
    return False


def latest_course_audit_ai_job(request_obj: CourseAuditRequest) -> CourseAuditAIJob | None:
    return (
        CourseAuditAIJob.objects.filter(request=request_obj).order_by("-created_at").first()
    )


def latest_course_audit_ai_job_for_user(
    request_obj: CourseAuditRequest,
    user,
) -> CourseAuditAIJob | None:
    if user is None or not getattr(user, "pk", None):
        return None
    return (
        CourseAuditAIJob.objects.filter(request=request_obj, requested_by=user)
        .order_by("-created_at")
        .first()
    )


def active_course_audit_ai_job(request_obj: CourseAuditRequest) -> CourseAuditAIJob | None:
    return (
        CourseAuditAIJob.objects.filter(
            request=request_obj,
            status__in=COURSE_AUDIT_AI_ACTIVE_STATUSES,
        )
        .order_by("-created_at")
        .first()
    )


def create_course_audit_ai_job(
    request_obj: CourseAuditRequest,
    requested_by,
) -> CourseAuditAIJob:
    return CourseAuditAIJob.objects.create(
        request=request_obj,
        requested_by=requested_by,
        status=CourseAuditAIJob.Status.QUEUED,
        purpose=COURSE_AUDIT_AI_PURPOSE_DEFAULT,
        correlation_id=str(uuid.uuid4()),
    )


def mark_course_audit_ai_job_cancelled(job: CourseAuditAIJob) -> None:
    """Mark a **QUEUED** job cancelled (PC action). Does not set ``CourseAuditRequest`` to failed."""
    job.status = CourseAuditAIJob.Status.CANCELLED
    job.completed_at = timezone.now()
    job.error_code = "USER_CANCELLED"
    job.user_message = COURSE_AUDIT_AI_CANCELLED_USER_MESSAGE
    job.admin_diagnostic_json = {}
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
    req = job.request
    req.ai_error = ""
    req.save(update_fields=["ai_error", "updated_at"])


def mark_course_audit_ai_job_running(job: CourseAuditAIJob) -> None:
    job.status = CourseAuditAIJob.Status.RUNNING
    job.started_at = timezone.now()
    job.save(update_fields=["status", "started_at", "updated_at"])


def mark_course_audit_ai_job_completed(
    job: CourseAuditAIJob,
    result_json: dict[str, Any],
    *,
    model_used: str = "",
    truth_snapshot_json: dict[str, Any] | None = None,
    input_snapshot_json: dict[str, Any] | None = None,
    pipeline_outputs_json: dict[str, Any] | None = None,
) -> None:
    job.result_json = dict(result_json or {})
    job.pipeline_outputs_json = dict(pipeline_outputs_json or {})
    job.truth_snapshot_json = dict(truth_snapshot_json or {})
    job.input_snapshot_json = dict(input_snapshot_json or {})
    job.model_used = (model_used or "")[:255]
    job.status = CourseAuditAIJob.Status.COMPLETED
    job.completed_at = timezone.now()
    job.error_code = ""
    job.user_message = ""
    job.admin_diagnostic_json = {}
    job.save(
        update_fields=[
            "result_json",
            "pipeline_outputs_json",
            "truth_snapshot_json",
            "input_snapshot_json",
            "model_used",
            "status",
            "completed_at",
            "error_code",
            "user_message",
            "admin_diagnostic_json",
            "updated_at",
        ]
    )


def mark_course_audit_ai_job_failed(
    job: CourseAuditAIJob,
    error: BaseException,
    *,
    code: str = "",
    admin_diagnostic: dict[str, Any] | None = None,
    request_ai_error_message: str | None = None,
) -> None:
    diag = dict(admin_diagnostic or {})
    if "exception" not in diag:
        diag["exception"] = str(error)
    if "traceback" not in diag:
        diag["traceback"] = traceback.format_exc()[:8000]

    job.status = CourseAuditAIJob.Status.FAILED
    job.completed_at = timezone.now()
    job.error_code = (code or type(error).__name__)[:64]
    job.user_message = COURSE_AUDIT_AI_FAILED_USER_MESSAGE
    job.admin_diagnostic_json = diag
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

    req = job.request
    if request_ai_error_message:
        msg = request_ai_error_message.strip()
        cid = (job.correlation_id or "").strip()
        if cid and "Run ID (audit trace):" not in msg and "Reference ID:" not in msg:
            msg = f"{msg} Run ID (audit trace): {cid}"
    else:
        msg = COURSE_AUDIT_AI_FAILED_USER_MESSAGE
        if job.correlation_id:
            msg = f"{msg} Run ID (audit trace): {job.correlation_id}"
    req.ai_error = msg[:4000]
    req.save(update_fields=["ai_error", "updated_at"])


def _course_audit_ai_async_result(job: CourseAuditAIJob):
    """Celery AsyncResult for this job's task id, or None."""
    tid = (job.celery_task_id or "").strip()
    if not tid:
        return None
    if job.status not in (
        CourseAuditAIJob.Status.QUEUED,
        CourseAuditAIJob.Status.RUNNING,
    ):
        return None
    try:
        from celery.result import AsyncResult

        from apps.course_audit.tasks import run_course_audit_ai_job

        app = getattr(run_course_audit_ai_job, "app", None)
        if app is None:
            return None
        return AsyncResult(tid, app=app)
    except Exception:
        return None


def _broker_task_state(job: CourseAuditAIJob) -> str:
    """Celery AsyncResult state for the enqueued task (e.g. PENDING, STARTED), or ""."""
    ar = _course_audit_ai_async_result(job)
    if ar is None:
        return ""
    try:
        return str(ar.state or "")
    except Exception:
        return ""


def _exception_from_celery_async_result(ar, state: str) -> BaseException:
    if state == "REVOKED":
        return RuntimeError("Background task was revoked before it could finish.")
    if state == "FAILURE":
        try:
            r = ar.result
            if isinstance(r, BaseException):
                return r
            if r is not None:
                return RuntimeError(str(r))
        except BaseException as exc:
            # Celery often re-raises the task exception when reading ``.result``.
            return exc
        return RuntimeError("Background task failed.")
    return RuntimeError(f"Unexpected broker state {state!r}.")


def _admin_diag_from_async_result(ar, state: str) -> dict[str, Any]:
    diag: dict[str, Any] = {"broker_state": state, "source": "course_audit_ai_broker_reconcile"}
    try:
        tb = getattr(ar, "traceback", None)
        if tb:
            diag["celery_traceback"] = str(tb)[:8000]
    except Exception:
        pass
    try:
        info = getattr(ar, "info", None)
        if info is not None:
            diag["celery_info"] = str(info)[:2000]
    except Exception:
        pass
    return diag


def _maybe_reconcile_queued_job_with_broker(pk: int) -> None:
    """
    If Celery already finished (FAILURE/REVOKED) but our row is still QUEUED, mark FAILED.

    This happens when the worker raises before ``mark_course_audit_ai_job_running`` commits,
    or when failure handlers return early without updating the row.
    """
    with transaction.atomic():
        locked = CourseAuditAIJob.objects.select_for_update().filter(pk=pk).first()
        if not locked or locked.status != CourseAuditAIJob.Status.QUEUED:
            return
        ar = _course_audit_ai_async_result(locked)
        if ar is None:
            return
        try:
            state = str(ar.state or "")
        except Exception:
            return
        if state not in _BROKER_TERMINAL_MISMATCH_STATES:
            return
        exc = _exception_from_celery_async_result(ar, state)
        code = f"BROKER_{state}"[:64]
        hint = _safe_staff_failure_hint(exc)
        base = COURSE_AUDIT_AI_BROKER_DESYNC_USER_MESSAGE
        user_msg = f"{base} ({hint})" if hint else base
        if type(exc).__name__ == "NotRegistered" or (hint and "NotRegistered" in hint):
            user_msg = (
                f"{user_msg} Restart or rebuild the Companion Celery worker so it runs the "
                "same codebase as the web app (workers must import `apps.course_audit.tasks`)."
            )
        mark_course_audit_ai_job_failed(
            locked,
            exc,
            code=code,
            admin_diagnostic=_admin_diag_from_async_result(ar, state),
            request_ai_error_message=user_msg,
        )


def course_audit_ai_job_status_dict(job: CourseAuditAIJob) -> dict[str, Any]:
    pk = job.pk
    if job.status == CourseAuditAIJob.Status.QUEUED and (job.celery_task_id or "").strip():
        _maybe_reconcile_queued_job_with_broker(pk)
        job = CourseAuditAIJob.objects.filter(pk=pk).first()
        if not job:
            return {
                "job_id": pk,
                "status": "FAILED",
                "status_label": "Failed",
                "is_terminal": True,
                "user_message": COURSE_AUDIT_AI_FAILED_USER_MESSAGE,
                "error_code": "",
                "correlation_id": "",
                "model_used": "",
                "created_at": None,
                "started_at": None,
                "completed_at": None,
                "is_stale": False,
                "result_available": False,
                "reference_id": "",
                "broker_task_state": "",
            }

    def iso(dt):
        return dt.isoformat() if dt else None

    terminal = job.status in COURSE_AUDIT_AI_TERMINAL_STATUSES

    if job.status == CourseAuditAIJob.Status.QUEUED:
        user_message = COURSE_AUDIT_AI_QUEUED_USER_MESSAGE
    elif job.status == CourseAuditAIJob.Status.RUNNING:
        user_message = COURSE_AUDIT_AI_RUNNING_USER_MESSAGE
    elif job.status == CourseAuditAIJob.Status.COMPLETED:
        user_message = COURSE_AUDIT_AI_COMPLETED_USER_MESSAGE
    elif job.status == CourseAuditAIJob.Status.CANCELLED:
        user_message = COURSE_AUDIT_AI_CANCELLED_USER_MESSAGE
    else:
        user_message = COURSE_AUDIT_AI_FAILED_USER_MESSAGE

    stale = is_course_audit_ai_job_stale(job)
    try:
        status_label = CourseAuditAIJob.Status(job.status).label
    except ValueError:
        status_label = job.status

    result_available = job.status == CourseAuditAIJob.Status.COMPLETED and bool(job.result_json)
    broker_task_state = _broker_task_state(job)

    return {
        "job_id": job.pk,
        "status": job.status,
        "status_label": status_label,
        "is_terminal": terminal,
        "user_message": user_message,
        "error_code": job.error_code or "",
        "correlation_id": job.correlation_id or "",
        "model_used": job.model_used or "",
        "created_at": iso(job.created_at),
        "started_at": iso(job.started_at),
        "completed_at": iso(job.completed_at),
        "is_stale": stale,
        "result_available": result_available,
        "reference_id": job.correlation_id if job.status == CourseAuditAIJob.Status.FAILED else "",
        "broker_task_state": broker_task_state,
    }
