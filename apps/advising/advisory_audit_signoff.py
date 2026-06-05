"""
Advisory Audit advisor sign-off workflow (Phase 3A): tasks and bulk send.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.accounts.role_policy import user_may_run_advisory_audit
from apps.artifacts.models import Artifact
from apps.workflows.models import AuditLog, Task, WorkflowInstance

from .advisory_audit_docx import (
    build_advisory_audit_docx_bytes,
    build_advisory_audit_docx_filename,
)
from .models import (
    AdvisoryAuditAdvisorReturn,
    AdvisoryAuditAdvisorReturnUpload,
    AdvisoryAuditAdvisorRow,
    AdvisoryAuditRun,
)

ARTIFACT_TYPE_ADVISOR_SIGNATURE = "ADVISORY_AUDIT_ADVISOR_SIGNATURE"
ARTIFACT_TYPE_SIGNED_DOCX = "ADVISORY_AUDIT_SIGNED_DOCX"
ARTIFACT_TYPE_ADVISOR_RETURN_EVIDENCE = "ADVISORY_AUDIT_ADVISOR_RETURN_EVIDENCE"

WORKFLOW_TYPE_ADVISORY_AUDIT = "ADVISORY_AUDIT"
TASK_TYPE_ADVISORY_AUDIT_ADVISOR_SIGN = "ADVISORY_AUDIT_ADVISOR_SIGN"


@dataclass
class BulkSendResult:
    sent_row_ids: list[int] = field(default_factory=list)
    already_sent_row_ids: list[int] = field(default_factory=list)
    skipped_row_ids: list[int] = field(default_factory=list)


def _advisor_display_name(user) -> str:
    if not user:
        return ""
    profile = StaffProfile.objects.filter(user=user).only("name").first()
    if profile and profile.name:
        return profile.name.strip()
    full = user.get_full_name().strip()
    return full or user.username


def log_advisory_audit_sent_to_advisor_if_first(
    *,
    run: AdvisoryAuditRun,
    advisor_row: AdvisoryAuditAdvisorRow,
    actor,
    task_id: int,
) -> None:
    if AuditLog.objects.filter(
        action="ADVISORY_AUDIT_SENT_TO_ADVISOR",
        entity_type="AdvisoryAuditRun",
        entity_id=str(run.pk),
        after__advisor_row_id=advisor_row.pk,
    ).exists():
        return
    AuditLog.objects.create(
        actor=actor,
        action="ADVISORY_AUDIT_SENT_TO_ADVISOR",
        entity_type="AdvisoryAuditRun",
        entity_id=str(run.pk),
        before=None,
        after={
            "advisor_row_id": advisor_row.pk,
            "advisor_id": advisor_row.advisor_id,
            "task_id": task_id,
            "scope_unit": run.scope_unit,
        },
    )


def ensure_advisory_audit_workflow(*, run: AdvisoryAuditRun, actor) -> WorkflowInstance:
    if run.workflow_id:
        return run.workflow
    wf = WorkflowInstance.objects.create(
        workflow_type=WORKFLOW_TYPE_ADVISORY_AUDIT,
        status="IN_PROGRESS",
        context={
            "advisory_audit_run_id": run.pk,
            "scope_unit": run.scope_unit,
            "target_term_label": run.target_term_label,
            "target_term_code": run.target_term_code,
        },
        created_by=actor,
    )
    run.workflow = wf
    run.save(update_fields=["workflow"])
    return wf


def _row_already_sent_open(row: AdvisoryAuditAdvisorRow) -> bool:
    if not row.related_task_id:
        return False
    return Task.objects.filter(pk=row.related_task_id, status__in=("TODO", "DOING")).exists()


@transaction.atomic
def send_advisor_row_to_advisor(
    *,
    run: AdvisoryAuditRun,
    row: AdvisoryAuditAdvisorRow,
    actor,
    workflow: WorkflowInstance,
) -> str:
    """
    Send one advisor row to its advisor. Returns 'sent', 'already_sent', or 'skipped'.
    """
    row = (
        AdvisoryAuditAdvisorRow.objects.select_for_update()
        .select_related("advisor")
        .get(pk=row.pk)
    )

    if row.status != AdvisoryAuditAdvisorRow.STATUS_REVIEW_READY:
        return "already_sent"

    if _row_already_sent_open(row):
        return "already_sent"

    advisor = row.advisor
    title = f"Review and sign advisory audit — {_advisor_display_name(advisor)}"
    task = Task.objects.create(
        workflow=workflow,
        task_type=TASK_TYPE_ADVISORY_AUDIT_ADVISOR_SIGN,
        title=title,
        status="TODO",
        assigned_to=advisor,
        payload={
            "advisory_audit_run_id": run.pk,
            "advisor_row_id": row.pk,
        },
    )
    now = timezone.now()
    row.status = AdvisoryAuditAdvisorRow.STATUS_SENT_TO_ADVISOR
    row.related_task = task
    row.sent_by = actor
    row.sent_to_advisor_at = now
    row.save(
        update_fields=[
            "status",
            "related_task",
            "sent_by",
            "sent_to_advisor_at",
        ]
    )
    log_advisory_audit_sent_to_advisor_if_first(
        run=run,
        advisor_row=row,
        actor=actor,
        task_id=task.pk,
    )
    return "sent"


@transaction.atomic
def bulk_send_advisor_rows_to_advisors(
    *,
    run: AdvisoryAuditRun,
    actor,
    advisor_row_ids: list[int],
) -> BulkSendResult:
    result = BulkSendResult()
    if not advisor_row_ids:
        return result

    workflow = ensure_advisory_audit_workflow(run=run, actor=actor)
    valid_ids = set(
        AdvisoryAuditAdvisorRow.objects.filter(run=run, pk__in=advisor_row_ids).values_list("pk", flat=True)
    )
    for row_id in advisor_row_ids:
        if row_id not in valid_ids:
            result.skipped_row_ids.append(row_id)
            continue
        row = AdvisoryAuditAdvisorRow.objects.get(pk=row_id)
        outcome = send_advisor_row_to_advisor(run=run, row=row, actor=actor, workflow=workflow)
        if outcome == "sent":
            result.sent_row_ids.append(row_id)
        elif outcome == "already_sent":
            result.already_sent_row_ids.append(row_id)
        else:
            result.skipped_row_ids.append(row_id)
    return result


def registrar_may_edit_comments(row: AdvisoryAuditAdvisorRow) -> bool:
    return row.status in (
        AdvisoryAuditAdvisorRow.STATUS_REVIEW_READY,
        AdvisoryAuditAdvisorRow.STATUS_RETURNED_BY_ADVISOR,
    )


def task_is_active_for_advisor_row(task: Task | None, row: AdvisoryAuditAdvisorRow) -> bool:
    if not task or not row.related_task_id:
        return False
    return row.related_task_id == task.pk and task.status in ("TODO", "DOING")


def latest_advisor_return_for_row(row: AdvisoryAuditAdvisorRow) -> AdvisoryAuditAdvisorReturn | None:
    return (
        AdvisoryAuditAdvisorReturn.objects.filter(advisor_row=row)
        .prefetch_related("uploads__artifact")
        .order_by("-created_at", "-id")
        .first()
    )


def user_may_view_return_evidence(user, row: AdvisoryAuditAdvisorRow) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if user_may_run_advisory_audit(user) and _user_may_view_audit_run(user, row.run):
        return True
    return False


def user_may_view_advisor_audit_row(user, row: AdvisoryAuditAdvisorRow) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return row.advisor_id == user.id


def user_may_access_advisory_audit_task(user, task: Task) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if task.task_type != TASK_TYPE_ADVISORY_AUDIT_ADVISOR_SIGN:
        return False
    if getattr(user, "is_superuser", False):
        return True
    return task.assigned_to_id == user.id


def signature_file_from_request(request):
    """Prefer uploaded file; otherwise decode canvas ``signature_data`` (PNG base64)."""
    uploaded = request.FILES.get("signature")
    if uploaded:
        return uploaded
    raw = (request.POST.get("signature_data") or "").strip()
    if not raw:
        return None
    if raw.startswith("data:image/"):
        raw = raw.split(",", 1)[-1]
    try:
        data = base64.b64decode(raw)
    except Exception:
        return None
    if len(data) < 32:
        return None
    return ContentFile(data, name="signature.png")


def _user_may_view_audit_run(user, run: AdvisoryAuditRun) -> bool:
    if getattr(user, "is_superuser", False):
        return True
    return run.created_by_id == user.id


def advisor_row_is_completed(row: AdvisoryAuditAdvisorRow) -> bool:
    return row.status == AdvisoryAuditAdvisorRow.STATUS_COMPLETED


def advisor_may_sign_row(user, row: AdvisoryAuditAdvisorRow) -> bool:
    if not user_may_view_advisor_audit_row(user, row):
        return False
    if advisor_row_is_completed(row) or row.signed_docx_artifact_id:
        return False
    if row.status != AdvisoryAuditAdvisorRow.STATUS_SENT_TO_ADVISOR:
        return False
    task = row.related_task
    if not task or task.assigned_to_id != user.id:
        return False
    return task_is_active_for_advisor_row(task, row)


def advisor_may_return_row(user, row: AdvisoryAuditAdvisorRow, task: Task | None = None) -> bool:
    if not user_may_view_advisor_audit_row(user, row):
        return False
    if advisor_row_is_completed(row) or row.signed_docx_artifact_id:
        return False
    if row.advisor_signature_artifact_id:
        return False
    if row.status != AdvisoryAuditAdvisorRow.STATUS_SENT_TO_ADVISOR:
        return False
    active_task = task or row.related_task
    if not active_task or active_task.assigned_to_id != user.id:
        return False
    return task_is_active_for_advisor_row(active_task, row)


def registrar_may_resend_row(row: AdvisoryAuditAdvisorRow) -> bool:
    if row.status != AdvisoryAuditAdvisorRow.STATUS_RETURNED_BY_ADVISOR:
        return False
    if row.signed_docx_artifact_id or advisor_row_is_completed(row):
        return False
    return not _row_already_sent_open(row)


def user_may_download_signed_advisory_audit_docx(user, row: AdvisoryAuditAdvisorRow) -> bool:
    if not row.signed_docx_artifact_id:
        return False
    if user_may_view_advisor_audit_row(user, row):
        return True
    if user_may_run_advisory_audit(user) and _user_may_view_audit_run(user, row.run):
        return True
    return False


def log_advisory_audit_advisor_signed_if_first(*, run: AdvisoryAuditRun, advisor_row: AdvisoryAuditAdvisorRow, actor) -> None:
    if AuditLog.objects.filter(
        action="ADVISORY_AUDIT_ADVISOR_SIGNED",
        entity_type="AdvisoryAuditRun",
        entity_id=str(run.pk),
        after__advisor_row_id=advisor_row.pk,
    ).exists():
        return
    AuditLog.objects.create(
        actor=actor,
        action="ADVISORY_AUDIT_ADVISOR_SIGNED",
        entity_type="AdvisoryAuditRun",
        entity_id=str(run.pk),
        before=None,
        after={
            "advisor_row_id": advisor_row.pk,
            "advisor_id": advisor_row.advisor_id,
        },
    )


def log_advisory_audit_completed_if_first(*, run: AdvisoryAuditRun, advisor_row: AdvisoryAuditAdvisorRow, actor) -> None:
    if AuditLog.objects.filter(
        action="ADVISORY_AUDIT_COMPLETED",
        entity_type="AdvisoryAuditRun",
        entity_id=str(run.pk),
        after__advisor_row_id=advisor_row.pk,
    ).exists():
        return
    AuditLog.objects.create(
        actor=actor,
        action="ADVISORY_AUDIT_COMPLETED",
        entity_type="AdvisoryAuditRun",
        entity_id=str(run.pk),
        before=None,
        after={
            "advisor_row_id": advisor_row.pk,
            "advisor_id": advisor_row.advisor_id,
            "signed_docx_artifact_id": advisor_row.signed_docx_artifact_id,
        },
    )


@transaction.atomic
def record_advisor_signature_and_complete(
    *,
    advisor_row: AdvisoryAuditAdvisorRow,
    actor,
    signature_file,
) -> AdvisoryAuditAdvisorRow:
    """
    Store advisor signature, generate frozen signed DOCX, complete task and row.
    Idempotent when already completed.
    """
    row = (
        AdvisoryAuditAdvisorRow.objects.select_for_update()
        .select_related("advisor", "run")
        .get(pk=advisor_row.pk)
    )
    if advisor_row_is_completed(row):
        return row
    if not advisor_may_sign_row(actor, row):
        raise PermissionError("You cannot sign this advisory audit.")

    run = row.run
    workflow = run.workflow
    if not workflow:
        workflow = ensure_advisory_audit_workflow(run=run, actor=actor)

    sig_artifact = Artifact.objects.create(
        artifact_type=ARTIFACT_TYPE_ADVISOR_SIGNATURE,
        workflow=workflow,
        uploaded_by=actor,
        file=signature_file,
        original_name=getattr(signature_file, "name", "signature.png") or "signature.png",
        metadata={
            "advisory_audit_run_id": run.pk,
            "advisor_row_id": row.pk,
        },
    )
    now = timezone.now()
    row.advisor_signature_artifact = sig_artifact
    row.advisor_signed_by = actor
    row.advisor_signed_at = now
    row.status = AdvisoryAuditAdvisorRow.STATUS_ADVISOR_SIGNED
    row.save(
        update_fields=[
            "advisor_signature_artifact",
            "advisor_signed_by",
            "advisor_signed_at",
            "status",
        ]
    )
    log_advisory_audit_advisor_signed_if_first(run=run, advisor_row=row, actor=actor)

    row = AdvisoryAuditAdvisorRow.objects.select_related(
        "advisor",
        "advisor_signature_artifact",
        "run",
    ).prefetch_related("sample_rows").get(pk=row.pk)
    docx_bytes = build_advisory_audit_docx_bytes(row, auditor_user=run.created_by, signed=True)
    docx_name = build_advisory_audit_docx_filename(row, signed=True)
    docx_artifact = Artifact.objects.create(
        artifact_type=ARTIFACT_TYPE_SIGNED_DOCX,
        workflow=workflow,
        uploaded_by=actor,
        file=ContentFile(docx_bytes, name=docx_name),
        original_name=docx_name,
        metadata={
            "advisory_audit_run_id": run.pk,
            "advisor_row_id": row.pk,
        },
    )
    row.signed_docx_artifact = docx_artifact
    row.signed_docx_generated_at = now
    row.status = AdvisoryAuditAdvisorRow.STATUS_COMPLETED
    row.save(
        update_fields=[
            "signed_docx_artifact",
            "signed_docx_generated_at",
            "status",
        ]
    )

    if row.related_task_id:
        task = Task.objects.select_for_update().filter(pk=row.related_task_id).first()
        if task and task.status in ("TODO", "DOING"):
            task.status = "DONE"
            task.completed_at = now
            task.save(update_fields=["status", "completed_at", "updated_at"])

    from .advisory_audit_services import log_advisory_audit_exported_if_first

    log_advisory_audit_exported_if_first(run=run, advisor_row=row, actor=actor, signed=True)
    log_advisory_audit_completed_if_first(run=run, advisor_row=row, actor=actor)
    return row


def log_advisory_audit_returned_by_advisor(
    *,
    run: AdvisoryAuditRun,
    advisor_row: AdvisoryAuditAdvisorRow,
    actor,
    task_id: int,
    remarks: str,
    upload_count: int,
    uploaded_artifact_ids: list[int],
) -> None:
    AuditLog.objects.create(
        actor=actor,
        action="ADVISORY_AUDIT_RETURNED_BY_ADVISOR",
        entity_type="AdvisoryAuditRun",
        entity_id=str(run.pk),
        before=None,
        after={
            "run_id": run.pk,
            "advisor_row_id": advisor_row.pk,
            "advisor_id": advisor_row.advisor_id,
            "task_id": task_id,
            "remarks": remarks,
            "upload_count": upload_count,
            "uploaded_artifact_ids": uploaded_artifact_ids,
        },
    )


def log_advisory_audit_resent_to_advisor(
    *,
    run: AdvisoryAuditRun,
    advisor_row: AdvisoryAuditAdvisorRow,
    actor,
    new_task_id: int,
    supersedes_task_id: int | None,
) -> None:
    AuditLog.objects.create(
        actor=actor,
        action="ADVISORY_AUDIT_RESENT_TO_ADVISOR",
        entity_type="AdvisoryAuditRun",
        entity_id=str(run.pk),
        before=None,
        after={
            "run_id": run.pk,
            "advisor_row_id": advisor_row.pk,
            "advisor_id": advisor_row.advisor_id,
            "new_task_id": new_task_id,
            "supersedes_task_id": supersedes_task_id,
            "scope_unit": run.scope_unit,
        },
    )


@transaction.atomic
def return_advisor_row_to_registrar(
    *,
    advisor_row: AdvisoryAuditAdvisorRow,
    actor,
    remarks: str,
    uploaded_files: list | None = None,
) -> AdvisoryAuditAdvisorReturn:
    row = (
        AdvisoryAuditAdvisorRow.objects.select_for_update()
        .select_related("advisor", "run")
        .get(pk=advisor_row.pk)
    )
    task = None
    if row.related_task_id:
        task = Task.objects.select_for_update().filter(pk=row.related_task_id).first()
    if not advisor_may_return_row(actor, row, task=task):
        raise PermissionError("You cannot return this advisory audit to the registrar.")

    cleaned_remarks = (remarks or "").strip()
    if not cleaned_remarks:
        raise ValueError("Remarks are required when returning to the registrar.")

    run = row.run
    workflow = run.workflow
    if not workflow:
        workflow = ensure_advisory_audit_workflow(run=run, actor=actor)

    now = timezone.now()
    if task and task.status in ("TODO", "DOING"):
        payload = dict(task.payload or {})
        payload["return_remarks"] = cleaned_remarks
        payload["returned_at"] = now.isoformat()
        task.status = "REJECTED"
        task.completed_at = now
        task.payload = payload
        task.save(update_fields=["status", "completed_at", "payload", "updated_at"])

    return_event = AdvisoryAuditAdvisorReturn.objects.create(
        advisor_row=row,
        task=task,
        returned_by=actor,
        remarks=cleaned_remarks,
    )
    artifact_ids: list[int] = []
    for uploaded in uploaded_files or []:
        if not uploaded:
            continue
        artifact = Artifact.objects.create(
            artifact_type=ARTIFACT_TYPE_ADVISOR_RETURN_EVIDENCE,
            workflow=workflow,
            uploaded_by=actor,
            file=uploaded,
            original_name=getattr(uploaded, "name", "") or "evidence",
            metadata={
                "advisory_audit_run_id": run.pk,
                "advisor_row_id": row.pk,
                "return_id": return_event.pk,
            },
        )
        AdvisoryAuditAdvisorReturnUpload.objects.create(
            return_event=return_event,
            artifact=artifact,
            uploaded_by=actor,
        )
        artifact_ids.append(artifact.pk)

    row.status = AdvisoryAuditAdvisorRow.STATUS_RETURNED_BY_ADVISOR
    row.save(update_fields=["status"])

    log_advisory_audit_returned_by_advisor(
        run=run,
        advisor_row=row,
        actor=actor,
        task_id=task.pk if task else 0,
        remarks=cleaned_remarks,
        upload_count=len(artifact_ids),
        uploaded_artifact_ids=artifact_ids,
    )
    return return_event


@transaction.atomic
def resend_advisor_row_to_advisor(
    *,
    run: AdvisoryAuditRun,
    row: AdvisoryAuditAdvisorRow,
    actor,
) -> str:
    """
    Resend a returned advisor row. Returns 'sent', 'already_sent', or 'skipped'.
    """
    row = (
        AdvisoryAuditAdvisorRow.objects.select_for_update()
        .select_related("advisor")
        .get(pk=row.pk)
    )
    if _row_already_sent_open(row):
        return "already_sent"
    if not registrar_may_resend_row(row):
        return "skipped"

    workflow = ensure_advisory_audit_workflow(run=run, actor=actor)
    supersedes_task_id = row.related_task_id
    advisor = row.advisor
    title = f"Review and sign advisory audit — {_advisor_display_name(advisor)}"
    task = Task.objects.create(
        workflow=workflow,
        task_type=TASK_TYPE_ADVISORY_AUDIT_ADVISOR_SIGN,
        title=title,
        status="TODO",
        assigned_to=advisor,
        payload={
            "advisory_audit_run_id": run.pk,
            "advisor_row_id": row.pk,
        },
    )
    now = timezone.now()
    row.status = AdvisoryAuditAdvisorRow.STATUS_SENT_TO_ADVISOR
    row.related_task = task
    row.sent_by = actor
    row.sent_to_advisor_at = now
    row.save(
        update_fields=[
            "status",
            "related_task",
            "sent_by",
            "sent_to_advisor_at",
        ]
    )
    AdvisoryAuditAdvisorReturn.objects.filter(
        advisor_row=row,
        resolved_at__isnull=True,
    ).update(resolved_at=now, resolved_by=actor)

    log_advisory_audit_resent_to_advisor(
        run=run,
        advisor_row=row,
        actor=actor,
        new_task_id=task.pk,
        supersedes_task_id=supersedes_task_id,
    )
    return "sent"


def advisor_row_from_task(task: Task) -> AdvisoryAuditAdvisorRow | None:
    payload = task.payload or {}
    row_id = payload.get("advisor_row_id")
    run_id = payload.get("advisory_audit_run_id")
    if not row_id:
        return None
    qs = AdvisoryAuditAdvisorRow.objects.select_related(
        "advisor",
        "run",
        "related_task",
        "advisor_signature_artifact",
        "signed_docx_artifact",
    ).prefetch_related("sample_rows")
    if run_id:
        qs = qs.filter(run_id=run_id)
    return qs.filter(pk=row_id).first()
