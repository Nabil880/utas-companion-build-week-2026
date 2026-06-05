"""
Superuser administrative removal of Course Audit requests (soft delete).
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from apps.course_audit.ai_jobs import (
    COURSE_AUDIT_AI_ACTIVE_STATUSES,
    active_course_audit_ai_job,
    mark_course_audit_ai_job_cancelled,
)
from apps.course_audit.models import CourseAuditAIJob, CourseAuditRequest
from apps.course_audit.tasks import run_course_audit_ai_job
from apps.workflows.models import AuditLog, Task, WorkflowInstance

User = get_user_model()


class CourseAuditAdminDeleteError(ValueError):
    """Raised when administrative deletion cannot proceed."""


def _display_user(user) -> str:
    if not user:
        return ""
    sp = getattr(user, "staff_profile", None)
    if sp and getattr(sp, "name", None):
        return str(sp.name).strip()
    full = (user.get_full_name() or "").strip()
    return full or user.username


def _admin_delete_before_snapshot(req: CourseAuditRequest) -> dict:
    course = req.course
    tasks = list(
        Task.objects.filter(workflow_id=req.workflow_id).values(
            "id",
            "task_type",
            "status",
            "assigned_to_id",
        )
    )
    ai_jobs = list(
        CourseAuditAIJob.objects.filter(request_id=req.pk).values(
            "id",
            "status",
            "celery_task_id",
            "correlation_id",
        )
    )
    return {
        "audit_id": req.pk,
        "course_code": (course.code if course else "") or "",
        "course_title": (course.title if course else "") or "",
        "status": req.status,
        "opened_by_id": req.created_by_id,
        "opened_by": _display_user(req.created_by),
        "pc_reviewer_id": req.pc_assigned_to_id,
        "pc_reviewer": _display_user(req.pc_assigned_to),
        "cc_reviewer_id": req.cc_assigned_to_id,
        "cc_reviewer": _display_user(req.cc_assigned_to),
        "created_at": req.created_at.isoformat() if req.created_at else None,
        "updated_at": req.updated_at.isoformat() if req.updated_at else None,
        "workflow_id": req.workflow_id,
        "workflow_status": req.workflow.status if req.workflow_id else None,
        "workflow_task_ids": [t["id"] for t in tasks],
        "workflow_tasks": tasks,
        "cdp_document_id": req.cdp_document_id,
        "ai_jobs": ai_jobs,
    }


def _close_workflow_tasks_for_deleted_audit(req: CourseAuditRequest) -> int:
    now = timezone.now()
    return Task.objects.filter(
        workflow_id=req.workflow_id,
        status__in=("TODO", "DOING"),
    ).update(status="DONE", completed_at=now, updated_at=now)


def _cancel_active_ai_jobs_for_deleted_audit(req: CourseAuditRequest) -> None:
    for job in CourseAuditAIJob.objects.filter(
        request_id=req.pk,
        status__in=COURSE_AUDIT_AI_ACTIVE_STATUSES,
    ):
        if job.status == CourseAuditAIJob.Status.RUNNING:
            raise CourseAuditAdminDeleteError(
                "Cannot remove this audit while an AI handout review is running. "
                "Wait for it to finish, or cancel the queued job first if it is still queued."
            )
        if job.status == CourseAuditAIJob.Status.QUEUED:
            task_id = (job.celery_task_id or "").strip()
            mark_course_audit_ai_job_cancelled(job)
            if task_id:
                try:
                    run_course_audit_ai_job.AsyncResult(task_id).revoke(terminate=False)
                except Exception:
                    pass


@transaction.atomic
def administratively_delete_course_audit_request(
    *,
    req: CourseAuditRequest,
    actor,
    reason: str,
) -> CourseAuditRequest:
    """
    Soft-delete a Course Audit request for superusers only.

    Writes central AuditLog, closes open workflow tasks, and cancels queued AI jobs.
    """
    if not actor or not getattr(actor, "is_superuser", False):
        raise PermissionError("Only platform superusers can administratively remove Course Audits.")

    reason = (reason or "").strip()
    if not reason:
        raise CourseAuditAdminDeleteError("A deletion reason is required.")

    # Lock only the request row — select_related + FOR UPDATE breaks on PostgreSQL
    # (nullable FK joins cannot be locked).
    locked = (
        CourseAuditRequest.objects.select_for_update(of=("self",))
        .select_related(
            "course",
            "workflow",
            "created_by",
            "pc_assigned_to",
            "cc_assigned_to",
        )
        .filter(pk=req.pk)
        .first()
    )
    if not locked:
        raise CourseAuditAdminDeleteError("Course audit request not found.")
    if locked.is_deleted:
        raise CourseAuditAdminDeleteError("This course audit has already been administratively removed.")

    _cancel_active_ai_jobs_for_deleted_audit(locked)
    tasks_closed = _close_workflow_tasks_for_deleted_audit(locked)

    before = _admin_delete_before_snapshot(locked)
    now = timezone.now()

    locked.is_deleted = True
    locked.deleted_at = now
    locked.deleted_by = actor
    locked.deletion_reason = reason[:4000]
    locked.save(
        update_fields=[
            "is_deleted",
            "deleted_at",
            "deleted_by",
            "deletion_reason",
            "updated_at",
        ]
    )

    wf = locked.workflow
    if wf and wf.status not in ("COMPLETED", "CANCELLED"):
        wf.status = "CANCELLED"
        wf.save(update_fields=["status", "updated_at"])

    after = {
        "is_deleted": True,
        "deleted_at": now.isoformat(),
        "deleted_by_id": actor.pk,
        "deleted_by": _display_user(actor),
        "deletion_reason": reason[:4000],
        "workflow_tasks_closed": tasks_closed,
    }

    AuditLog.objects.create(
        actor=actor,
        action="COURSE_AUDIT_ADMIN_DELETED",
        entity_type="CourseAuditRequest",
        entity_id=str(locked.pk),
        before=before,
        after=after,
    )

    return locked
