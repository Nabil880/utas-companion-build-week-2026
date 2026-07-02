"""
Destructive maintenance purge for all CDPDocument rows and directly related CDP records.

Not exposed in staff UI. See management command ``purge_cdp_documents``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from django.db import transaction
from django.db.models import Q

from apps.artifacts.models import Artifact
from apps.cdp_builder.models import (
    CDPAIApprovalReview,
    CDPAIReviewBaseline,
    CDPAIReviewJob,
    CDPDocument,
    CDPSignOff,
    CDPTemplate,
)
from apps.course_audit.models import CourseAuditRequest
from apps.workflows.models import AuditLog, Task, WorkflowInstance

CDP_WORKFLOW_TYPE = "CDP_APPROVAL"

CDP_ARTIFACT_TYPES = frozenset(
    {
        "CDP_APPROVED_JSON",
        "SIGNATURE",
    }
)

CDP_AUDIT_ENTITY_TYPES = frozenset(
    {
        "CDPDocument",
        "CDPSignOff",
        "CDPAIReviewBaseline",
        "CDPAIReviewJob",
        "CDPAIApprovalReview",
        "WorkflowInstance",
        "Task",
        "Artifact",
    }
)


@dataclass
class CdpPurgePlan:
    """Pre-delete inventory for dry-run or actual purge."""

    documents_by_status: dict[str, int] = field(default_factory=dict)
    document_total: int = 0
    signoffs: int = 0
    ai_jobs: int = 0
    ai_baselines: int = 0
    approval_ai_reviews: int = 0
    workflow_instances: int = 0
    workflow_tasks: int = 0
    artifacts: int = 0
    audit_logs: int = 0
    course_audit_links: int = 0
    cdp_templates: int = 0
    protected_or_uncertain: list[str] = field(default_factory=list)
    document_ids: list[int] = field(default_factory=list)
    workflow_ids: list[int] = field(default_factory=list)
    artifact_ids: list[int] = field(default_factory=list)
    audit_log_ids: list[int] = field(default_factory=list)

    def as_summary_lines(self) -> list[str]:
        lines = [
            f"CDPDocument total: {self.document_total}",
        ]
        if self.documents_by_status:
            for status, count in sorted(self.documents_by_status.items()):
                lines.append(f"  - {status}: {count}")
        lines.extend(
            [
                f"CDPSignOff: {self.signoffs}",
                f"CDPAIReviewJob: {self.ai_jobs}",
                f"CDPAIReviewBaseline: {self.ai_baselines}",
                f"CDPAIApprovalReview: {self.approval_ai_reviews}",
                f"WorkflowInstance ({CDP_WORKFLOW_TYPE}): {self.workflow_instances}",
                f"Workflow Task (CDP workflows): {self.workflow_tasks}",
                f"CDP-linked Artifact: {self.artifacts}",
                f"Safely identifiable AuditLog entries: {self.audit_logs}",
                f"CourseAuditRequest links (will SET_NULL, not deleted): {self.course_audit_links}",
                f"CDPTemplate (preserved): {self.cdp_templates}",
            ]
        )
        if self.protected_or_uncertain:
            lines.append("Protected or uncertain dependencies:")
            for item in self.protected_or_uncertain:
                lines.append(f"  - {item}")
        return lines


@dataclass
class CdpPurgeResult:
    plan: CdpPurgePlan
    deleted_documents: int = 0
    deleted_signoffs: int = 0
    deleted_ai_jobs: int = 0
    deleted_ai_baselines: int = 0
    deleted_approval_ai_reviews: int = 0
    deleted_workflow_instances: int = 0
    deleted_workflow_tasks: int = 0
    deleted_artifacts: int = 0
    deleted_audit_logs: int = 0
    artifact_files_deleted: int = 0
    artifact_files_skipped: int = 0
    course_audit_links_cleared: int = 0
    skipped_uncertain: list[str] = field(default_factory=list)


def build_cdp_purge_plan() -> CdpPurgePlan:
    """Inspect current database state for a full CDP purge."""
    plan = CdpPurgePlan()

    docs = list(CDPDocument.objects.order_by("pk").values("id", "status", "workflow_id"))
    plan.document_ids = [d["id"] for d in docs]
    plan.document_total = len(docs)
    for row in docs:
        status = row["status"] or "UNKNOWN"
        plan.documents_by_status[status] = plan.documents_by_status.get(status, 0) + 1

    doc_ids = plan.document_ids
    if not doc_ids:
        plan.cdp_templates = CDPTemplate.objects.count()
        plan.protected_or_uncertain.append("No CDPDocument rows found.")
        return plan

    plan.signoffs = CDPSignOff.objects.filter(cdp_document_id__in=doc_ids).count()
    plan.ai_jobs = CDPAIReviewJob.objects.filter(cdp_document_id__in=doc_ids).count()
    plan.ai_baselines = CDPAIReviewBaseline.objects.filter(cdp_document_id__in=doc_ids).count()
    plan.approval_ai_reviews = CDPAIApprovalReview.objects.filter(cdp_document_id__in=doc_ids).count()

    workflow_ids = sorted(
        {
            wid
            for wid in (d["workflow_id"] for d in docs if d["workflow_id"])
            if WorkflowInstance.objects.filter(pk=wid, workflow_type=CDP_WORKFLOW_TYPE).exists()
        }
    )
    plan.workflow_ids = workflow_ids
    plan.workflow_instances = len(workflow_ids)
    plan.workflow_tasks = Task.objects.filter(workflow_id__in=workflow_ids).count() if workflow_ids else 0

    plan.artifact_ids = _cdp_artifact_ids(doc_ids=doc_ids, workflow_ids=workflow_ids)
    plan.artifacts = len(plan.artifact_ids)

    plan.audit_log_ids = _cdp_audit_log_ids(doc_ids=doc_ids, workflow_ids=workflow_ids)
    plan.audit_logs = len(plan.audit_log_ids)

    plan.course_audit_links = CourseAuditRequest.objects.filter(cdp_document_id__in=doc_ids).count()
    plan.cdp_templates = CDPTemplate.objects.count()

    if plan.course_audit_links:
        plan.protected_or_uncertain.append(
            f"{plan.course_audit_links} CourseAuditRequest row(s) reference these CDPs; "
            "cdp_document will be SET_NULL (Course Audit records are preserved)."
        )

    other_workflows = (
        WorkflowInstance.objects.filter(cdp_documents__id__in=doc_ids)
        .exclude(workflow_type=CDP_WORKFLOW_TYPE)
        .distinct()
        .count()
    )
    if other_workflows:
        plan.protected_or_uncertain.append(
            f"{other_workflows} non-CDP workflow link(s) detected via CDPDocument.workflow — "
            "these workflows will not be deleted."
        )

    return plan


def _cdp_artifact_ids(*, doc_ids: list[int], workflow_ids: list[int]) -> list[int]:
    signoff_artifact_ids = list(
        CDPSignOff.objects.filter(cdp_document_id__in=doc_ids, signature_artifact_id__isnull=False)
        .values_list("signature_artifact_id", flat=True)
        .distinct()
    )
    workflow_artifact_ids = []
    if workflow_ids:
        workflow_artifact_ids = list(
            Artifact.objects.filter(workflow_id__in=workflow_ids).values_list("pk", flat=True)
        )
    metadata_artifact_ids = []
    for doc_id in doc_ids:
        metadata_artifact_ids.extend(
            Artifact.objects.filter(metadata__cdp_document_id=doc_id).values_list("pk", flat=True)
        )
    combined = set(signoff_artifact_ids) | set(workflow_artifact_ids) | set(metadata_artifact_ids)
    if not combined:
        return []
    return sorted(
        Artifact.objects.filter(pk__in=combined, artifact_type__in=CDP_ARTIFACT_TYPES).values_list(
            "pk", flat=True
        )
    )


def _cdp_audit_log_ids(*, doc_ids: list[int], workflow_ids: list[int]) -> list[int]:
    if not doc_ids:
        return []

    signoff_ids = list(
        CDPSignOff.objects.filter(cdp_document_id__in=doc_ids).values_list("pk", flat=True)
    )
    baseline_ids = list(
        CDPAIReviewBaseline.objects.filter(cdp_document_id__in=doc_ids).values_list("pk", flat=True)
    )
    job_ids = list(CDPAIReviewJob.objects.filter(cdp_document_id__in=doc_ids).values_list("pk", flat=True))
    approval_review_ids = list(
        CDPAIApprovalReview.objects.filter(cdp_document_id__in=doc_ids).values_list("pk", flat=True)
    )
    task_ids = []
    if workflow_ids:
        task_ids = list(Task.objects.filter(workflow_id__in=workflow_ids).values_list("pk", flat=True))
    artifact_ids = _cdp_artifact_ids(doc_ids=doc_ids, workflow_ids=workflow_ids)

    doc_id_strs = [str(i) for i in doc_ids]
    q = Q()
    q |= Q(entity_type="CDPDocument", entity_id__in=doc_id_strs)
    if signoff_ids:
        q |= Q(entity_type="CDPSignOff", entity_id__in=[str(i) for i in signoff_ids])
    if baseline_ids:
        q |= Q(entity_type="CDPAIReviewBaseline", entity_id__in=[str(i) for i in baseline_ids])
    if job_ids:
        q |= Q(entity_type="CDPAIReviewJob", entity_id__in=[str(i) for i in job_ids])
    if approval_review_ids:
        q |= Q(entity_type="CDPAIApprovalReview", entity_id__in=[str(i) for i in approval_review_ids])
    if workflow_ids:
        q |= Q(entity_type="WorkflowInstance", entity_id__in=[str(i) for i in workflow_ids])
    if task_ids:
        q |= Q(entity_type="Task", entity_id__in=[str(i) for i in task_ids])
    if artifact_ids:
        q |= Q(entity_type="Artifact", entity_id__in=[str(i) for i in artifact_ids])

    return list(AuditLog.objects.filter(q).values_list("pk", flat=True))


def _delete_artifact_files(artifact_ids: list[int]) -> tuple[int, int]:
    deleted = 0
    skipped = 0
    for art in Artifact.objects.filter(pk__in=artifact_ids).iterator():
        if not art.file:
            continue
        try:
            art.file.delete(save=False)
            deleted += 1
        except OSError:
            skipped += 1
    return deleted, skipped


@transaction.atomic
def execute_cdp_purge(*, delete_files: bool = True) -> CdpPurgeResult:
    """
    Delete all CDPDocument rows and directly related CDP-owned records.

    Rolls back fully on error.
    """
    plan = build_cdp_purge_plan()
    result = CdpPurgeResult(plan=plan)

    doc_ids = plan.document_ids
    if not doc_ids:
        return result

    workflow_ids = plan.workflow_ids
    artifact_ids = plan.artifact_ids
    audit_log_ids = plan.audit_log_ids

    _, baseline_detail = CDPAIReviewBaseline.objects.filter(
        cdp_document_id__in=doc_ids
    ).delete()
    result.deleted_ai_baselines = baseline_detail.get("cdp_builder.CDPAIReviewBaseline", 0)

    if delete_files and artifact_ids:
        result.artifact_files_deleted, result.artifact_files_skipped = _delete_artifact_files(
            artifact_ids
        )
    elif artifact_ids:
        result.skipped_uncertain.append(
            f"{len(artifact_ids)} artifact file(s) not deleted (delete_files=False)."
        )

    if artifact_ids:
        _, artifact_detail = Artifact.objects.filter(pk__in=artifact_ids).delete()
        result.deleted_artifacts = artifact_detail.get("artifacts.Artifact", 0)

    if workflow_ids:
        _, workflow_detail = WorkflowInstance.objects.filter(
            pk__in=workflow_ids, workflow_type=CDP_WORKFLOW_TYPE
        ).delete()
        result.deleted_workflow_instances = workflow_detail.get("workflows.WorkflowInstance", 0)
        result.deleted_workflow_tasks = workflow_detail.get("workflows.Task", 0)

    if audit_log_ids:
        _, audit_detail = AuditLog.objects.filter(pk__in=audit_log_ids).delete()
        result.deleted_audit_logs = audit_detail.get("workflows.AuditLog", 0)

    result.course_audit_links_cleared = CourseAuditRequest.objects.filter(
        cdp_document_id__in=doc_ids
    ).update(cdp_document=None)

    _, delete_counts = CDPDocument.objects.filter(pk__in=doc_ids).delete()

    result.deleted_documents = delete_counts.get("cdp_builder.CDPDocument", 0)
    result.deleted_signoffs = delete_counts.get("cdp_builder.CDPSignOff", 0)
    result.deleted_ai_jobs = delete_counts.get("cdp_builder.CDPAIReviewJob", 0)
    result.deleted_approval_ai_reviews = delete_counts.get("cdp_builder.CDPAIApprovalReview", 0)

    return result


def purge_plan_to_dict(plan: CdpPurgePlan) -> dict[str, Any]:
    return {
        "documents_by_status": plan.documents_by_status,
        "document_total": plan.document_total,
        "signoffs": plan.signoffs,
        "ai_jobs": plan.ai_jobs,
        "ai_baselines": plan.ai_baselines,
        "approval_ai_reviews": plan.approval_ai_reviews,
        "workflow_instances": plan.workflow_instances,
        "workflow_tasks": plan.workflow_tasks,
        "artifacts": plan.artifacts,
        "audit_logs": plan.audit_logs,
        "course_audit_links": plan.course_audit_links,
        "cdp_templates": plan.cdp_templates,
        "protected_or_uncertain": plan.protected_or_uncertain,
    }
