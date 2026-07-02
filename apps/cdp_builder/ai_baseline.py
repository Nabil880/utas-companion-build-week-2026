"""CDP AI Review baseline snapshot (Phase 4, internal only)."""

from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from apps.cdp_builder.ai_review_v3_display import structured_display_for_output_bundle
from apps.cdp_builder.models import CDPAIReviewBaseline, CDPAIReviewJob, CDPDocument
from apps.workflows.models import AuditLog


def get_cdp_ai_baseline(doc: CDPDocument) -> CDPAIReviewBaseline | None:
    return CDPAIReviewBaseline.objects.filter(cdp_document=doc).first()


def cdp_has_ai_baseline(doc: CDPDocument) -> bool:
    return CDPAIReviewBaseline.objects.filter(cdp_document_id=doc.pk).exists()


def owner_ai_review_result_bootstrap_dict(
    *,
    review_text: str,
    output_json: dict[str, Any],
    model_used: str,
    purpose: str,
    created_at,
    job_id: int | None = None,
    status_url: str | None = None,
) -> dict[str, Any]:
    """Staff-facing bootstrap for a completed AI Review result (no internal architecture labels)."""
    structured_display = structured_display_for_output_bundle(output_json, purpose=purpose)
    iso = created_at.isoformat() if created_at else None
    out: dict[str, Any] = {
        "status": CDPAIReviewJob.Status.COMPLETED,
        "status_label": "Completed",
        "is_terminal": True,
        "is_stale": False,
        "review": review_text or "",
        "model_used": model_used or "",
        "user_message": "",
        "error_code": "",
        "correlation_id": "",
        "created_at": iso,
        "completed_at": iso,
        "output_schema_version": (output_json or {}).get("schema_version", ""),
        "has_structured_output": bool(structured_display),
        "review_format": str((structured_display or {}).get("format") or ""),
        "structured_display": structured_display,
    }
    if job_id is not None:
        out["job_id"] = job_id
    if status_url:
        out["status_url"] = status_url
    return out


def try_create_baseline_from_owner_job(job: CDPAIReviewJob) -> CDPAIReviewBaseline | None:
    """
    Create the immutable internal snapshot when the first owner review completes successfully.

    Returns the new baseline, or None when not applicable or one already exists.
    """
    if job.purpose != CDPAIReviewJob.Purpose.OWNER_REVIEW:
        return None
    if job.status != CDPAIReviewJob.Status.COMPLETED:
        return None
    output_json = job.output_json if isinstance(job.output_json, dict) else {}
    if not output_json:
        return None

    with transaction.atomic():
        if CDPAIReviewBaseline.objects.filter(cdp_document_id=job.cdp_document_id).exists():
            return None
        try:
            baseline = CDPAIReviewBaseline.objects.create(
                cdp_document_id=job.cdp_document_id,
                source_job=job,
                baseline_output_json=output_json,
                baseline_full_review_text=job.full_review_text or "",
                model_used=job.model_used or "",
                created_by=job.requested_by,
            )
        except IntegrityError:
            return CDPAIReviewBaseline.objects.filter(cdp_document_id=job.cdp_document_id).first()

    if job.requested_by_id:
        AuditLog.objects.create(
            actor=job.requested_by,
            action="CDP_AI_BASELINE_CREATED",
            entity_type="CDPAIReviewBaseline",
            entity_id=str(baseline.pk),
            after={"cdp_document_id": job.cdp_document_id, "source_job_id": job.pk},
        )
    return baseline
