import base64
import copy
import json
import hmac
import hashlib
import logging
import os
import re

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, JsonResponse, Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_GET, require_POST

from apps.accounts.models import UserRole
from apps.accounts.role_resolution import get_first_user_for_role_key
from apps.catalog.models import Course
from apps.artifacts.models import Artifact
from apps.platform_ai.client import admin_diagnostic_payload
from apps.platform_ai.errors import PlatformAIError
from apps.workflows.models import WorkflowInstance, Task
from apps.workflows.audit_log import create_audit_log

from .cdp_pc_approval import (
    CDP_DEPUTY_APPROVE_BY_HELPER,
    CDP_DEPUTY_APPROVE_BY_LABEL,
    CDP_PC_APPROVE_BY_HELPER,
    CDP_PC_APPROVE_BY_LABEL,
    cdp_approve_by_profiles_for_edit,
    cdp_approve_by_submit_error,
    cdp_requires_deputy_approve_by,
    selected_role_for_cdp_approve_by_user,
    validate_cdp_approve_by_selection,
)
from .models import CDPDocument, CDPSignOff, CDPAIReviewJob, CDPTemplate
from .forms import CDPCreateForm, CDPEditForm
from .ai_jobs import (
    approval_ai_job_status_dict,
    cancel_stale_queued_cdp_ai_jobs,
    count_manual_creator_ai_runs,
    create_cdp_ai_review_job,
    CREATOR_AI_TRIGGER_MANUAL,
    get_active_approval_ai_review_job,
    get_active_owner_ai_review_job,
    latest_completed_owner_ai_result_job,
    MANUAL_CREATOR_AI_RUN_LIMIT,
    MANUAL_CREATOR_AI_RUN_LIMIT_MESSAGE,
    mark_cdp_ai_job_failed,
    OWNER_AI_REVIEW_PURPOSES,
    owner_ai_job_status_dict,
    owner_ai_review_job_bootstrap_dict,
)
from .ai_approval_readiness import (
    APPROVAL_AI_PREP_DEGRADED_MESSAGE,
    APPROVAL_AI_PREP_PENDING_MESSAGE,
    READINESS_DEGRADED,
    READINESS_PENDING,
    resolve_approval_ai_creator_readiness,
)
from .ai_creator_context import build_approval_creator_context
from .ai_review_payload import build_owner_ai_payload_from_doc
from .tasks import run_cdp_ai_review_job as run_cdp_ai_review_job_task
from .access import (
    cdp_list_visible_to_user,
    user_can_download_approved_cdp_exports,
    user_can_view_approved_cdp,
    user_may_run_cdp_approval_ai_review,
)
from .cdp_branch_scope import (
    CDP_BRANCH_ASSIGNMENT_ERROR,
    CDP_DUPLICATE_DELIVERY_ERROR,
    assert_creator_may_create_cdp,
    branch_for_cdp_creator,
    find_conflicting_cdp,
)
from .course_workspace_create import (
    CDP_NO_COORDINATOR_ASSIGNMENT,
    academic_year_from_offering_term,
    apply_offering_term_to_cdp_data,
    cdp_workspace_term_inherited,
    get_eligible_offering_for_cdp_create,
    list_eligible_offerings_for_cdp_create,
    offering_choice_label,
    preserve_workspace_create_keys,
    semester_term_from_offering,
)
from .cdp_data import (
    apply_catalog_field_lock_to_parsed,
    default_cdp_data,
    merge_data_with_doc,
    parse_cdp_post,
    resolve_prepared_by_branches_from_staff,
    restore_cdp_json_arrays_from_snapshot,
    seed_cdp_edit_data_for_user,
)
from .cdp_docx import MAX_PREPARED_BY, build_cdp_docx
from .cdp_practical_lab import cdp_requires_practical_lab_component
from .ai_baseline import (
    cdp_has_ai_baseline,
    get_cdp_ai_baseline,
    owner_ai_review_result_bootstrap_dict,
)

# PREPARED_BY_1 = owner; PREPARED_BY_2.. = additional signers (keys up to PREPARED_BY_MAX).
MAX_PREPARED_BY_SLOTS = MAX_PREPARED_BY
from .course_roster import load_courses, COURSE_LEVEL_CHOICES, SEMESTER_TERM_CHOICES, COURSE_TYPE_OPTIONS
from .extract_cdp_from_docx import extract_cdp_from_docx
from .template_sync import template_data_from_cdp_doc as _template_data_from_cdp_doc

logger = logging.getLogger(__name__)

_CDP_AI_PUBLIC_ERROR = (
    "AI review could not be completed. Please try again later or contact the system administrator."
)


def _http_status_from_platform_ai_admin_message(admin_message: str) -> int | None:
    if not admin_message:
        return None
    m = re.search(r"OpenAI HTTP (\d{3})", admin_message)
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def _cdp_ai_log_platform_failure(*, purpose: str, exc: PlatformAIError | None, unexpected: bool) -> None:
    if unexpected:
        logger.warning("CDP platform AI unexpected failure purpose=%s", purpose)
        return
    if exc is None:
        return
    http_status = _http_status_from_platform_ai_admin_message(exc.admin_message)
    payload = admin_diagnostic_payload(
        exc,
        http_status=http_status,
        extra={"purpose": purpose, "module": "cdp_builder"},
    )
    logger.warning("CDP platform AI failure: %s", payload)


def _cdp_ai_fail_jsonresponse(*, purpose: str, exc: PlatformAIError | None = None, unexpected: bool = False):
    _cdp_ai_log_platform_failure(purpose=purpose, exc=exc, unexpected=unexpected)
    return JsonResponse({"error": _CDP_AI_PUBLIC_ERROR}, status=502)


def _catalog_course_for_cdp_doc(doc: CDPDocument):
    """Catalog row for this CDP's course code, if any (used for read-only metadata)."""
    code = (doc.course_code or "").strip()
    if not code:
        return None
    return Course.objects.filter(code__iexact=code).first()


def _apply_full_cdp_post_save(request, doc):
    """
    Apply the same persistence as CDP "Save CDP" from request.POST.
    Ordinary saves should not invalidate prepared-by signatures.
    Used by cdp_edit POST and by cdp_sign_creator when the browser sends the full main form with the signature.
    """
    merge_data_with_doc(doc)
    old_data_snapshot = copy.deepcopy(doc.data)
    parsed = parse_cdp_post(request.POST)
    parsed = restore_cdp_json_arrays_from_snapshot(request, old_data_snapshot, parsed)
    resolve_prepared_by_branches_from_staff(parsed)
    parsed = apply_catalog_field_lock_to_parsed(
        old_data_snapshot, parsed, is_superuser=request.user.is_superuser
    )
    parsed = preserve_workspace_create_keys(old_data_snapshot, parsed)
    term_locked = cdp_workspace_term_inherited(doc) and not request.user.is_superuser
    if request.user.is_superuser:
        doc.course_code = (request.POST.get("course_code") or "").strip() or doc.course_code
        doc.course_title = (request.POST.get("course_title") or "").strip() or doc.course_title
    if term_locked:
        # Keep semester/year inherited from Course Workspace offering.
        parsed["semester_term"] = (old_data_snapshot.get("semester_term") or "").strip()
        if parsed["semester_term"]:
            doc.semester = parsed["semester_term"]
    else:
        semester_term = (request.POST.get("semester_term") or "").strip()
        if semester_term:
            doc.semester = semester_term
        doc.academic_year = (request.POST.get("academic_year") or "").strip() or doc.academic_year
    doc.data = parsed
    doc.revision += 1
    doc.save(update_fields=["course_code", "course_title", "semester", "academic_year", "data", "revision", "updated_at"])
    _audit(request.user, "CDP_UPDATED", "CDPDocument", doc.id, after={"revision": doc.revision})


def _complete_preparer_sign(request, doc):
    """
    Record PREPARED_BY_1 canvas/file signature. Caller must have saved doc.data already (same as Save CDP).
    Returns HttpResponse redirect.
    """
    from django.core.files.base import ContentFile

    if doc.status not in ("DRAFT", "PREPARER_SIGNED", "IN_SIGNOFF", "REJECTED"):
        messages.error(request, "This CDP cannot be signed in its current state.")
        return redirect("cdp_edit", pk=doc.id)

    _ensure_creator_prepared_signoff(doc)
    so = CDPSignOff.objects.get(cdp_document=doc, signoff_key="PREPARED_BY_1")

    signature_file = None
    if request.FILES.get("signature_file"):
        signature_file = request.FILES["signature_file"]
    elif request.POST.get("signature_data"):
        raw = request.POST["signature_data"]
        if raw.startswith("data:image/"):
            raw = raw.split(",", 1)[-1]
        try:
            raw_bytes = base64.b64decode(raw)
            signature_file = ContentFile(raw_bytes, name="signature.png")
        except Exception:
            signature_file = None

    if not signature_file:
        messages.error(request, "Provide a signature (draw on the canvas or upload an image).")
        return redirect("cdp_edit", pk=doc.id)

    wf = doc.workflow
    rev = doc.revision
    artifact = Artifact.objects.create(
        artifact_type="SIGNATURE",
        workflow=wf,
        uploaded_by=request.user,
        file=signature_file,
        original_name=getattr(signature_file, "name", None) or "signature.png",
        metadata={"cdp_document_id": doc.id, "signoff_key": "PREPARED_BY_1", "revision": rev},
    )
    so.status = "SIGNED"
    so.signed_by = request.user
    so.signed_at = timezone.now()
    so.revision_at_sign = rev
    so.signature_artifact = artifact
    so.save(update_fields=["status", "signed_by", "signed_at", "revision_at_sign", "signature_artifact"])
    _audit(request.user, "CDP_SIGNOFF_SIGNED", "CDPSignOff", so.id, after={"signoff_key": "PREPARED_BY_1"})
    doc.status = "PREPARER_SIGNED"
    doc.save(update_fields=["status", "updated_at"])
    _audit(request.user, "CDP_STATUS", "CDPDocument", doc.id, after={"status": "PREPARER_SIGNED"})
    messages.success(request, "Your signature as preparer has been saved.")
    return redirect("cdp_edit", pk=doc.id)


def _audit(actor, action, entity_type, entity_id, before=None, after=None):
    create_audit_log(
        actor,
        action,
        entity_type,
        entity_id,
        before=before,
        after=after,
    )


def _get_first_program_coordinator():
    return get_first_user_for_role_key("PROGRAM_COORDINATOR")


def _additional_staff_ids_sorted(doc):
    """Sorted list of user ids for additional prepared-by rows (excludes owner)."""
    prepared_by = (doc.data or {}).get("prepared_by") or []
    ids = []
    for r in prepared_by:
        s = str((r or {}).get("staff_user_id") or "").strip()
        if s.isdigit():
            ids.append(int(s))
    return sorted(ids)


def _request_signoff_already_sent_for_current_list(doc):
    """
    True when we already ran Request sign-off for this exact additional-staff list and the
    document is still in sign-off with the same staff snapshot.
    """
    if doc.status != "IN_SIGNOFF":
        return False
    current = _additional_staff_ids_sorted(doc)
    if not current:
        return False
    last = (doc.data or {}).get("last_signoff_staff_snapshot")
    if not isinstance(last, list):
        return False
    try:
        last_norm = sorted(int(x) for x in last)
    except (TypeError, ValueError):
        return False
    return current == last_norm


def _ensure_creator_prepared_signoff(doc):
    """
    PREPARED_BY_1 is always the CDP owner; they sign on the edit page (no workflow task).
    """
    so, _ = CDPSignOff.objects.get_or_create(
        cdp_document=doc,
        signoff_key="PREPARED_BY_1",
        defaults={"assigned_to": doc.owner, "status": "PENDING"},
    )
    to_update = []
    if so.assigned_to_id != doc.owner_id:
        so.assigned_to = doc.owner
        to_update.append("assigned_to")
    if so.related_task_id:
        Task.objects.filter(pk=so.related_task_id).delete()
        so.related_task = None
        to_update.append("related_task")
    if to_update:
        so.save(update_fields=to_update)
    return so


def _owner_required(view_func):
    """Decorator: only CDP owner can perform the action."""
    def wrapped(request, pk, *args, **kwargs):
        doc = get_object_or_404(CDPDocument, pk=pk)
        if doc.owner_id != request.user.id:
            raise Http404()
        return view_func(request, doc, *args, **kwargs)
    return wrapped


def _owner_or_superuser_doc(view_func):
    """Load CDP by pk; allow owner or superuser (for owner AI job status)."""
    def wrapped(request, pk, *args, **kwargs):
        doc = get_object_or_404(CDPDocument, pk=pk)
        if not (request.user.is_superuser or doc.owner_id == request.user.id):
            raise Http404()
        return view_func(request, doc, *args, **kwargs)
    return wrapped


def _owner_ai_review_bootstrap_for_edit_page(doc, user):
    active = get_active_owner_ai_review_job(cdp_document=doc, requested_by=user)
    if active:
        return owner_ai_review_job_bootstrap_dict(active)

    latest = latest_completed_owner_ai_result_job(cdp_document=doc, requested_by=user)
    if latest:
        return owner_ai_review_job_bootstrap_dict(latest)

    baseline = get_cdp_ai_baseline(doc)
    if baseline:
        return owner_ai_review_result_bootstrap_dict(
            review_text=baseline.baseline_full_review_text,
            output_json=baseline.baseline_output_json or {},
            model_used=baseline.model_used or "",
            purpose=CDPAIReviewJob.Purpose.OWNER_REVIEW,
            created_at=baseline.created_at,
        )
    return None


def _build_owner_ai_review_payload(request, doc) -> dict:
    if doc.data is None:
        doc.data = {}
    merge_data_with_doc(doc)
    old_data_snapshot = copy.deepcopy(doc.data)
    parsed = parse_cdp_post(request.POST)
    parsed = restore_cdp_json_arrays_from_snapshot(request, old_data_snapshot, parsed)
    resolve_prepared_by_branches_from_staff(parsed)
    parsed = apply_catalog_field_lock_to_parsed(
        old_data_snapshot, parsed, is_superuser=request.user.is_superuser
    )
    cc = (request.POST.get("course_code") or doc.course_code or "").strip()
    ct = (request.POST.get("course_title") or doc.course_title or "").strip()
    if not request.user.is_superuser:
        cc = (doc.course_code or "").strip()
        ct = (doc.course_title or "").strip()
    return {
        "course_code": cc,
        "course_title": ct,
        "course_description": (parsed.get("course_description") or doc.data.get("course_description") or "").strip(),
        "course_objectives": parsed.get("course_objectives") or doc.data.get("course_objectives") or [],
        "clos": parsed.get("clos") or doc.data.get("clos") or [],
        "weekly_theory": parsed.get("weekly_theory") or [],
        "weekly_practical": parsed.get("weekly_practical") or [],
        "assessments_theory": parsed.get("assessments_theory") or [],
        "assessments_practical": parsed.get("assessments_practical") or [],
        "practical_lab_applicable": cdp_requires_practical_lab_component(doc),
        "references": {
            "textbooks": parsed.get("references_textbooks") or "",
            "books": parsed.get("references_books") or "",
            "web": parsed.get("references_web") or "",
            "software": parsed.get("references_software") or "",
            "hardware": parsed.get("references_hardware") or "",
        },
    }


@login_required
@_owner_required
@require_POST
def cdp_ai_review(request, doc):
    """
    Queue an AI quality review of the editable CDP sections (Phase AI-2C).
    Does NOT modify the CDP; returns 202 with job_id and status_url for polling.
    """
    cdp_payload = _build_owner_ai_review_payload(request, doc)
    cdp_payload["trigger"] = CREATOR_AI_TRIGGER_MANUAL
    has_prior_review = cdp_has_ai_baseline(doc)
    purpose = (
        CDPAIReviewJob.Purpose.FOLLOW_UP_REVIEW
        if has_prior_review
        else CDPAIReviewJob.Purpose.OWNER_REVIEW
    )

    cancel_stale_queued_cdp_ai_jobs(
        cdp_document=doc,
        requested_by=request.user,
        purpose=purpose,
    )

    active = get_active_owner_ai_review_job(cdp_document=doc, requested_by=request.user)
    if active:
        return JsonResponse(
            {
                "job_id": active.id,
                "status": active.status,
                "status_url": reverse(
                    "cdp_ai_review_job_status",
                    kwargs={"pk": doc.pk, "job_id": active.id},
                ),
                "message": "AI review is already queued or running for this document.",
            },
            status=202,
        )

    if count_manual_creator_ai_runs(cdp_document=doc) >= MANUAL_CREATOR_AI_RUN_LIMIT:
        return JsonResponse({"error": MANUAL_CREATOR_AI_RUN_LIMIT_MESSAGE}, status=200)

    job = create_cdp_ai_review_job(
        cdp_document=doc,
        requested_by=request.user,
        purpose=purpose,
        input_payload_json=cdp_payload,
    )
    try:
        async_result = run_cdp_ai_review_job_task.delay(job.id)
    except Exception:  # noqa: BLE001 — broker / transport failures only
        mark_cdp_ai_job_failed(job, RuntimeError("celery_enqueue_failed"))
        return JsonResponse({"error": _CDP_AI_PUBLIC_ERROR}, status=503)

    task_id = getattr(async_result, "id", None) or getattr(async_result, "task_id", None) or ""
    if task_id:
        job.celery_task_id = str(task_id)
        job.save(update_fields=["celery_task_id", "updated_at"])

    return JsonResponse(
        {
            "job_id": job.id,
            "status": job.status,
            "status_url": reverse(
                "cdp_ai_review_job_status",
                kwargs={"pk": doc.pk, "job_id": job.id},
            ),
            "message": "AI review is queued for the background worker.",
        },
        status=202,
    )


@login_required
@_owner_or_superuser_doc
@require_GET
def cdp_ai_review_job_status(request, doc, job_id: int):
    """JSON status for a CDP owner AI review job (no admin diagnostics)."""
    job = get_object_or_404(
        CDPAIReviewJob,
        pk=job_id,
        cdp_document=doc,
        purpose__in=OWNER_AI_REVIEW_PURPOSES,
    )
    return JsonResponse(owner_ai_job_status_dict(job))


def _optional_workflow_task_id(request) -> int | None:
    raw = request.GET.get("workflow_task_id")
    if raw is None or str(raw).strip() == "":
        return None
    try:
        v = int(raw)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


@login_required
@require_GET
def cdp_ai_approval_review(request, pk):
    """
    Queue an AI review for the PC approver (Phase AI-2D). Returns 202 + job_id + status_url for polling.
    CDPAIApprovalReview is created by the Celery task on success only.

    Access: superuser, or assignee on an active ``CDP_APPROVAL_SIGN`` workflow task for this document
    (see ``user_may_run_cdp_approval_ai_review``).
    """
    doc = get_object_or_404(CDPDocument, pk=pk)
    if not user_may_run_cdp_approval_ai_review(request.user, doc):
        return JsonResponse(
            {"error": "You do not have permission to run this AI review."},
            status=403,
        )

    readiness = resolve_approval_ai_creator_readiness(doc=doc, actor=request.user)
    if readiness == READINESS_PENDING:
        return JsonResponse(
            {
                "message": APPROVAL_AI_PREP_PENDING_MESSAGE,
                "creator_prep_pending": True,
            },
            status=200,
        )

    cdp_payload = build_owner_ai_payload_from_doc(doc)
    creator_context = build_approval_creator_context(doc)
    if creator_context:
        cdp_payload["creator_context"] = creator_context

    wf_tid = _optional_workflow_task_id(request)

    cancel_stale_queued_cdp_ai_jobs(
        cdp_document=doc,
        requested_by=request.user,
        purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
    )

    active = get_active_approval_ai_review_job(cdp_document=doc, requested_by=request.user)
    if active:
        return JsonResponse(
            {
                "job_id": active.id,
                "status": active.status,
                "status_url": reverse(
                    "cdp_ai_approval_review_job_status",
                    kwargs={"pk": doc.pk, "job_id": active.id},
                ),
                "message": "Approval AI review is already queued or running for this document.",
            },
            status=202,
        )

    job = create_cdp_ai_review_job(
        cdp_document=doc,
        requested_by=request.user,
        purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
        input_payload_json=cdp_payload,
        workflow_task_id=wf_tid,
    )
    try:
        async_result = run_cdp_ai_review_job_task.delay(job.id)
    except Exception:  # noqa: BLE001
        mark_cdp_ai_job_failed(job, RuntimeError("celery_enqueue_failed"))
        return JsonResponse({"error": _CDP_AI_PUBLIC_ERROR}, status=503)

    task_id = getattr(async_result, "id", None) or getattr(async_result, "task_id", None) or ""
    if task_id:
        job.celery_task_id = str(task_id)
        job.save(update_fields=["celery_task_id", "updated_at"])

    response_body = {
        "job_id": job.id,
        "status": job.status,
        "status_url": reverse(
            "cdp_ai_approval_review_job_status",
            kwargs={"pk": doc.pk, "job_id": job.id},
        ),
        "message": "Approval AI review is queued for the background worker.",
    }
    if readiness == READINESS_DEGRADED:
        response_body["info_message"] = APPROVAL_AI_PREP_DEGRADED_MESSAGE
    return JsonResponse(response_body, status=202)


@login_required
@require_GET
def cdp_ai_approval_review_job_status(request, pk, job_id: int):
    """JSON status for a CDP approval AI job (no admin diagnostics)."""
    doc = get_object_or_404(CDPDocument, pk=pk)
    if not user_may_run_cdp_approval_ai_review(request.user, doc):
        return JsonResponse(
            {"error": "You do not have permission to run this AI review."},
            status=403,
        )
    job = get_object_or_404(
        CDPAIReviewJob,
        pk=job_id,
        cdp_document=doc,
        purpose=CDPAIReviewJob.Purpose.APPROVAL_REVIEW,
    )
    return JsonResponse(approval_ai_job_status_dict(job))


@login_required
@require_http_methods(["GET"])
def cdp_list(request):
    documents = cdp_list_visible_to_user(request.user)
    return render(request, "cdp_builder/cdp_list.html", {"documents": documents})


@login_required
@_owner_required
@require_POST
def cdp_delete(request, doc):
    """Delete a CDP. Only owner can delete."""
    _audit(request.user, "CDP_DELETED", "CDPDocument", doc.id, before={"course_code": doc.course_code})
    doc.delete()
    return redirect("cdp_list")


def _default_academic_year():
    """Return e.g. 2025-26 based on current date."""
    from datetime import date
    today = date.today()
    year = today.year
    if today.month >= 7:
        return f"{year}-{str(year + 1)[2:]}"
    return f"{year - 1}-{str(year)[2:]}"


def _creation_date_str():
    """
    Return creation date in local timezone (e.g. "23 Feb 2026").
    Uses timezone.localtime() so it respects TIME_ZONE (e.g. Asia/Muscat).
    """
    from django.utils import timezone
    now = timezone.localtime(timezone.now())
    return now.strftime("%d %b %Y")


def _cdp_create_form_kwargs(user, *, allow_cdp_upload):
    """Build CDPCreateForm kwargs for normal (workspace-restricted) vs superuser paths."""
    if allow_cdp_upload:
        return {
            "allow_cdp_upload": True,
            "restrict_to_workspace": False,
            "offering_choices": None,
            "_offerings": None,
            "_workspace_error": "",
        }
    offerings, workspace_error = list_eligible_offerings_for_cdp_create(user)
    offering_choices = [(str(o.pk), offering_choice_label(o)) for o in offerings]
    return {
        "allow_cdp_upload": False,
        "restrict_to_workspace": True,
        "offering_choices": offering_choices,
        "_offerings": offerings,
        "_workspace_error": workspace_error,
    }


def _cdp_new_render_context(
    form,
    *,
    user,
    allow_cdp_upload,
    workspace_error="",
    create_enabled=True,
):
    if "offering_id" in form.fields:
        course_choices = [
            {"id": str(c[0]), "code": str(c[0]), "label": c[1]}
            for c in form.fields["offering_id"].choices
            if c[0]
        ]
        choice_field_name = "offering_id"
    else:
        course_choices = [
            {"id": c[0], "code": c[0], "label": c[1]}
            for c in form.fields["course_code"].choices
            if c[0]
        ]
        choice_field_name = "course_code"
    creator_branch = branch_for_cdp_creator(user)
    return {
        "form": form,
        "course_choices_json": json.dumps(course_choices),
        "choice_field_name": choice_field_name,
        "allow_cdp_upload": allow_cdp_upload,
        "creator_branch": creator_branch,
        "creator_branch_blocked": creator_branch is None,
        "cdp_branch_assignment_error": CDP_BRANCH_ASSIGNMENT_ERROR,
        "workspace_error": workspace_error,
        "create_enabled": create_enabled and creator_branch is not None,
        "restrict_to_workspace": getattr(form, "restrict_to_workspace", False),
    }


def _render_cdp_new(request, form, *, allow_cdp_upload, workspace_error="", create_enabled=True):
    return render(
        request,
        "cdp_builder/cdp_new.html",
        _cdp_new_render_context(
            form,
            user=request.user,
            allow_cdp_upload=allow_cdp_upload,
            workspace_error=workspace_error,
            create_enabled=create_enabled,
        ),
    )


@login_required
@require_http_methods(["GET", "POST"])
def cdp_new(request):
    # Superuser retains broader catalog create + upload (documented H1E bypass).
    allow_cdp_upload = request.user.is_superuser
    form_kwargs = _cdp_create_form_kwargs(request.user, allow_cdp_upload=allow_cdp_upload)
    form_kwargs.pop("_offerings", None)
    workspace_error = form_kwargs.pop("_workspace_error", "") or ""
    create_enabled = allow_cdp_upload or bool(form_kwargs.get("offering_choices"))

    if request.method == "GET":
        try:
            assert_creator_may_create_cdp(request.user)
        except ValueError:
            pass
        form = CDPCreateForm(**form_kwargs)
        return _render_cdp_new(
            request,
            form,
            allow_cdp_upload=allow_cdp_upload,
            workspace_error=workspace_error,
            create_enabled=create_enabled,
        )

    # POST
    if request.FILES.get("cdp_doc") and not request.user.is_superuser:
        raise PermissionDenied("CDP document upload is restricted to administrators.")

    if not allow_cdp_upload and not create_enabled:
        messages.error(request, workspace_error or CDP_NO_COORDINATOR_ASSIGNMENT)
        form = CDPCreateForm(**form_kwargs)
        return _render_cdp_new(
            request,
            form,
            allow_cdp_upload=allow_cdp_upload,
            workspace_error=workspace_error or CDP_NO_COORDINATOR_ASSIGNMENT,
            create_enabled=False,
        )

    try:
        creator_branch = assert_creator_may_create_cdp(request.user)
    except ValueError as exc:
        form = CDPCreateForm(request.POST, request.FILES, **form_kwargs)
        form.add_error(None, str(exc))
        return _render_cdp_new(
            request,
            form,
            allow_cdp_upload=allow_cdp_upload,
            workspace_error=workspace_error,
            create_enabled=create_enabled,
        )

    form = CDPCreateForm(request.POST, request.FILES, **form_kwargs)
    if form.is_valid():
            workspace_offering = None
            if not allow_cdp_upload:
                workspace_offering = get_eligible_offering_for_cdp_create(
                    request.user,
                    offering_id=form.cleaned_data.get("offering_id"),
                )
                if workspace_offering is None:
                    form.add_error(None, workspace_error or CDP_NO_COORDINATOR_ASSIGNMENT)
                    return _render_cdp_new(
                        request,
                        form,
                        allow_cdp_upload=allow_cdp_upload,
                        workspace_error=workspace_error,
                        create_enabled=create_enabled,
                    )
                course_code_from_dropdown = workspace_offering.course.code
            else:
                course_code_from_dropdown = (form.cleaned_data.get("course_code") or "").strip()
            uploaded_file = form.cleaned_data.get("cdp_doc") if allow_cdp_upload else None

            if uploaded_file:
                # Create from uploaded CDP document (extract fields from .docx)
                try:
                    file_bytes = uploaded_file.read()
                    extracted_code, extracted_title, data = extract_cdp_from_docx(file_bytes)
                except ValueError as e:
                    form.add_error("cdp_doc", str(e))
                    return _render_cdp_new(
                        request,
                        form,
                        allow_cdp_upload=allow_cdp_upload,
                        workspace_error=workspace_error,
                        create_enabled=create_enabled,
                    )
                course_code = extracted_code or ""
                course_title = extracted_title or ""
                # If document had no course code/title, require user to select a course
                if not course_code and not course_title and not course_code_from_dropdown:
                    form.add_error(
                        "cdp_doc",
                        "Could not find Course Code or Course Title in the document. "
                        "Select a course above, or use a document that contains course information.",
                    )
                    return _render_cdp_new(
                        request,
                        form,
                        allow_cdp_upload=allow_cdp_upload,
                        workspace_error=workspace_error,
                        create_enabled=create_enabled,
                    )
                # If no code/title from doc but user selected a course, use it for code/title
                if not (course_code or course_title) and course_code_from_dropdown:
                    courses = load_courses()
                    course = next((c for c in courses if c["code"] == course_code_from_dropdown), None)
                    course_code = course_code_from_dropdown
                    course_title = course["title"] if course else course_code
                # Whenever we have a course code (from doc or dropdown), look up catalog and fill course info (same as "select course" flow)
                if course_code:
                    courses = load_courses()
                    course = next((c for c in courses if c["code"] == course_code), None)
                    if course:
                        course_title = course["title"]
                        data["credit_hours"] = str(course.get("credit_hours") or data.get("credit_hours") or "")
                        level = (course.get("course_level") or data.get("course_level") or "").strip()
                        level_map = {
                            "Diploma First Year": "Diploma FY",
                            "Diploma Second Year": "Diploma SY",
                        }
                        data["course_level"] = level_map.get(level, level)
                        data["contact_hours_theory"] = str(course.get("hours_theory") or data.get("contact_hours_theory") or "")
                        data["contact_hours_practical"] = str(course.get("hours_practical") or data.get("contact_hours_practical") or "")
                        data["passing_grade"] = (course.get("pass_grade") or data.get("passing_grade") or "").strip()
                        prereqs = course.get("prerequisites") or []
                        data["prerequisites"] = ", ".join(prereqs) if isinstance(prereqs, list) else str(prereqs)
                        ctype = (course.get("course_type") or "").strip()
                        data["course_type"] = [ctype] if ctype else data.get("course_type") or []
            else:
                # Create from course selection only (now also applies stored CDPTemplate)
                course_code = course_code_from_dropdown
                courses = load_courses()
                course = next((c for c in courses if c["code"] == course_code), None)
                if workspace_offering is not None:
                    course_title = workspace_offering.course.title
                else:
                    course_title = course["title"] if course else course_code
                data = default_cdp_data()
                if course:
                    data["credit_hours"] = str(course.get("credit_hours") or "")
                    level = (course.get("course_level") or "").strip()
                    level_map = {
                        "Diploma First Year": "Diploma FY",
                        "Diploma Second Year": "Diploma SY",
                    }
                    data["course_level"] = level_map.get(level, level)
                    data["contact_hours_theory"] = str(course.get("hours_theory") or "")
                    data["contact_hours_practical"] = str(course.get("hours_practical") or "")
                    data["passing_grade"] = (course.get("pass_grade") or "").strip()
                    prereqs = course.get("prerequisites") or []
                    data["prerequisites"] = ", ".join(prereqs) if isinstance(prereqs, list) else str(prereqs)
                    ctype = (course.get("course_type") or "").strip()
                    data["course_type"] = [ctype] if ctype else []
                data["clos"] = data.get("clos") or []

                # Apply stored CDPTemplate: full snapshot of saved doc.data (all keys). Catalog values above are only
                # defaults when no template exists; once a template is curated, it overrides credit hours, level, etc.
                tpl = CDPTemplate.objects.select_related("course").filter(course__code=course_code, active=True).first()
                if tpl and isinstance(tpl.data, dict):
                    for k, v in tpl.data.items():
                        data[k] = copy.deepcopy(v)

            if workspace_offering is not None:
                data = apply_offering_term_to_cdp_data(data, workspace_offering)
                academic_year = academic_year_from_offering_term(workspace_offering)
                semester_term = semester_term_from_offering(workspace_offering)
                delivery_branch = workspace_offering.branch
                semester_value = semester_term or _creation_date_str()
            else:
                academic_year = _default_academic_year()
                semester_term = (data.get("semester_term") or "").strip() if isinstance(data, dict) else ""
                delivery_branch = creator_branch
                semester_value = _creation_date_str()

            course_code_final = course_code[:32] if course_code else "UNKNOWN"
            if find_conflicting_cdp(
                course_code=course_code_final,
                academic_year=academic_year,
                branch=delivery_branch,
                semester_term=semester_term,
            ):
                form.add_error(None, CDP_DUPLICATE_DELIVERY_ERROR)
                return _render_cdp_new(
                    request,
                    form,
                    allow_cdp_upload=allow_cdp_upload,
                    workspace_error=workspace_error,
                    create_enabled=create_enabled,
                )

            doc = CDPDocument.objects.create(
                course_code=course_code_final,
                course_title=course_title or course_code or "Unknown",
                semester=semester_value,
                academic_year=academic_year,
                branch=delivery_branch,
                owner=request.user,
                status="DRAFT",
                data=data,
            )
            _audit(
                request.user,
                "CDP_CREATED",
                "CDPDocument",
                doc.id,
                after={"course_code": doc.course_code, "branch": doc.branch},
            )
            return redirect("cdp_edit", pk=doc.id)
    form = CDPCreateForm(**form_kwargs)
    return _render_cdp_new(
        request,
        form,
        allow_cdp_upload=allow_cdp_upload,
        workspace_error=workspace_error,
        create_enabled=create_enabled,
    )


@login_required
@_owner_required
@require_http_methods(["GET", "POST"])
def cdp_edit(request, doc):
    if doc.status not in ("DRAFT", "PREPARER_SIGNED", "IN_SIGNOFF", "REJECTED", "SUBMITTED", "APPROVED"):
        return redirect("cdp_list")

    # Submitted/Approved: show view page with actions (no edit form)
    if request.method == "GET" and doc.status in ("SUBMITTED", "APPROVED"):
        merge_data_with_doc(doc)
        cdp_docx_error = request.session.pop("cdp_docx_error", None)
        return render(
            request,
            "cdp_builder/cdp_edit.html",
            {
                "doc": doc,
                "cdp_edit_initial_data": copy.deepcopy(doc.data or {}),
                "cdp_docx_error": cdp_docx_error,
                "catalog_fields_locked": False,
                "workspace_term_locked": False,
                "catalog_course": _catalog_course_for_cdp_doc(doc),
                "cdp_requires_practical_lab": cdp_requires_practical_lab_component(doc),
                "cdp_has_prior_ai_review": cdp_has_ai_baseline(doc),
                "owner_ai_review_job_bootstrap": _owner_ai_review_bootstrap_for_edit_page(doc, request.user),
            },
        )

    if doc.status not in ("DRAFT", "PREPARER_SIGNED", "IN_SIGNOFF", "REJECTED"):
        return redirect("cdp_list")

    merge_data_with_doc(doc)
    courses = load_courses()
    from apps.accounts.models import StaffProfile
    from django.contrib.auth import get_user_model
    User = get_user_model()
    # Staff for Prepared By dropdown (exclude root); include user id for assignment
    staff_profiles = list(
        StaffProfile.objects.select_related("user")
        .exclude(user__username__iexact="root")
        .order_by("name")
        .values("user__id", "user__username", "name", "email", "unit", "office", "extension", "branch")
    )
    # Approved By dropdown (scoped PC or Deputy PC when submitter is scoped PC)
    approve_by_profiles = cdp_approve_by_profiles_for_edit(doc, request.user)
    requires_deputy_approve_by = cdp_requires_deputy_approve_by(doc, request.user)
    _ensure_creator_prepared_signoff(doc)
    creator_so = (
        doc.signoffs.filter(signoff_key="PREPARED_BY_1").select_related("signature_artifact").first()
    )
    creator_signoff = None
    if creator_so:
        sig_url = ""
        if creator_so.signature_artifact and creator_so.signature_artifact.file:
            sig_url = creator_so.signature_artifact.file.url
        creator_signoff = {"status": creator_so.status, "signature_url": sig_url}

    from apps.accounts.models import StaffProfile

    try:
        osp = StaffProfile.objects.select_related("user").get(user_id=doc.owner_id)
        owner_display_name = (osp.name or doc.owner.get_full_name() or doc.owner.username or "").strip()
        owner_branch = (osp.branch or "").strip()
    except StaffProfile.DoesNotExist:
        owner_display_name = (doc.owner.get_full_name() or doc.owner.username or "").strip()
        owner_branch = ""

    # Additional signers: PREPARED_BY_{i+2} <-> prepared_by index i
    signoffs_by_index = {}
    for s in (
        doc.signoffs.filter(signoff_key__startswith="PREPARED_BY")
        .exclude(signoff_key="PREPARED_BY_1")
        .select_related("signature_artifact")
        .order_by("signoff_key")
    ):
        try:
            idx = int(s.signoff_key.rsplit("_", 1)[-1]) - 2
            if idx >= 0:
                signoffs_by_index[idx] = s
        except (ValueError, IndexError):
            pass
    prepared_rows = (doc.data or {}).get("prepared_by") or []
    max_idx = max(signoffs_by_index.keys()) + 1 if signoffs_by_index else 0
    n = max(len(prepared_rows), max_idx)
    signoffs_for_prepared = [None] * n
    for i in range(n):
        s = signoffs_by_index.get(i)
        if not s:
            continue
        sig_url = ""
        if s.signature_artifact and s.signature_artifact.file:
            sig_url = s.signature_artifact.file.url
        signoffs_for_prepared[i] = {"status": s.status, "signature_url": sig_url}

    if request.method == "POST":
        # Submit for approval: validate BEFORE any save (saving would bump revision and mark sign-offs STALE)
        if request.POST.get("submit_for_approval"):
            if not _all_prepared_by_signed(doc):
                request.session["submit_for_approval_error"] = (
                    "Cannot submit for approval: sign as preparer and ensure any additional signers have signed."
                )
                return redirect("cdp_edit", pk=doc.id)
            approved_by_id = (request.POST.get("approved_by_user_id") or "").strip()
            submit_err = cdp_approve_by_submit_error(doc, request.user, approved_by_id)
            if submit_err:
                request.session["submit_for_approval_error"] = submit_err
                return redirect("cdp_edit", pk=doc.id)
            if doc.data is None:
                doc.data = {}
            doc.data["approved_by_user_id"] = approved_by_id
            doc.save(update_fields=["data", "updated_at"])
            return _do_submit(request, doc)

        # Normal save (or Request sign-off): full save, revision bump, sign-offs may become STALE
        _apply_full_cdp_post_save(request, doc)
        doc.refresh_from_db()
        if request.POST.get("sign_cdp_after_save"):
            return _complete_preparer_sign(request, doc)
        if request.POST.get("update_cdp_template") and request.user.is_superuser:
            return _do_update_cdp_template(request, doc)
        if request.POST.get("request_signoff"):
            return _do_request_signoff(request, doc)
        return redirect("cdp_edit", pk=doc.id)

    all_prepared_signed = _all_prepared_by_signed(doc)
    request_signoff_already_sent = _request_signoff_already_sent_for_current_list(doc)
    submit_for_approval_error = request.session.pop("submit_for_approval_error", None)
    latest_rejection_reasons = ""
    if doc.status == "REJECTED" and doc.workflow_id:
        rejected_task = (
            doc.workflow.tasks.filter(task_type="CDP_APPROVAL_SIGN", status="REJECTED")
            .order_by("-updated_at")
            .first()
        )
        if rejected_task and isinstance(rejected_task.payload, dict):
            latest_rejection_reasons = (rejected_task.payload.get("rejection_reasons") or "").strip()
    cdp_edit_initial_data = copy.deepcopy(doc.data or {})
    seed_cdp_edit_data_for_user(cdp_edit_initial_data, request.user, owner_user_id=doc.owner_id)
    return render(
        request,
        "cdp_builder/cdp_edit.html",
        {
            "doc": doc,
            "cdp_edit_initial_data": cdp_edit_initial_data,
            "courses": courses,
            "staff_profiles": staff_profiles,
            "pc_profiles": approve_by_profiles,
            "cdp_approve_by_profiles": approve_by_profiles,
            "cdp_requires_deputy_approve_by": requires_deputy_approve_by,
            "cdp_approve_by_label": (
                CDP_DEPUTY_APPROVE_BY_LABEL
                if requires_deputy_approve_by
                else CDP_PC_APPROVE_BY_LABEL
            ),
            "cdp_approve_by_helper": (
                CDP_DEPUTY_APPROVE_BY_HELPER
                if requires_deputy_approve_by
                else CDP_PC_APPROVE_BY_HELPER
            ),
            "cdp_no_approve_by_candidates": not approve_by_profiles,
            "signoffs_by_index": signoffs_by_index,
            "signoffs_for_prepared": signoffs_for_prepared,
            "creator_signoff": creator_signoff,
            "owner_display_name": owner_display_name,
            "owner_branch": owner_branch,
            "request_signoff_already_sent": request_signoff_already_sent,
            "course_level_choices": COURSE_LEVEL_CHOICES,
            "semester_term_choices": SEMESTER_TERM_CHOICES,
            "course_type_options": COURSE_TYPE_OPTIONS,
            "all_prepared_signed": all_prepared_signed,
            "submit_for_approval_error": submit_for_approval_error,
            "latest_rejection_reasons": latest_rejection_reasons,
            "catalog_fields_locked": not request.user.is_superuser,
            "workspace_term_locked": cdp_workspace_term_inherited(doc) and not request.user.is_superuser,
            "catalog_course": _catalog_course_for_cdp_doc(doc),
            "cdp_requires_practical_lab": cdp_requires_practical_lab_component(doc),
            "cdp_has_prior_ai_review": cdp_has_ai_baseline(doc),
            "owner_ai_review_job_bootstrap": _owner_ai_review_bootstrap_for_edit_page(doc, request.user),
        },
    )


def _do_update_cdp_template(request, doc):
    """
    Superuser only: copy this CDP's current saved data into CDPTemplate for its course code.
    Expects doc to reflect the latest save (caller saves first when updating from the edit form).
    """
    if not request.user.is_superuser:
        raise PermissionDenied("Only superusers can update the course CDP template.")

    if doc.status not in ("DRAFT", "PREPARER_SIGNED", "IN_SIGNOFF", "REJECTED"):
        messages.error(request, "You can only update the template from a draft CDP (save your work here first).")
        return redirect("cdp_edit", pk=doc.id)

    code = (doc.course_code or "").strip()
    if not code:
        messages.error(request, "This CDP has no course code; set Course Code before updating the template.")
        return redirect("cdp_edit", pk=doc.id)

    course = Course.objects.filter(code=code).first()
    if not course:
        messages.error(
            request,
            f"No catalog course found for code {code!r}. Create the course in Admin → Courses first.",
        )
        return redirect("cdp_edit", pk=doc.id)

    template_data = _template_data_from_cdp_doc(doc)
    tpl, created = CDPTemplate.objects.update_or_create(
        course=course,
        defaults={
            "title": (doc.course_title or course.title or "")[:255],
            "data": template_data,
            "source": "MANUAL",
            "active": True,
        },
    )
    messages.success(
        request,
        f"Updated the CDP template for {course.code}. New CDPs for this course will prefill from this content.",
    )
    _audit(
        request.user,
        "CDP_TEMPLATE_UPDATED",
        "CDPTemplate",
        tpl.id,
        after={"course_code": course.code, "created": created},
    )
    return redirect("cdp_edit", pk=doc.id)


@login_required
@require_POST
def cdp_update_template(request, pk):
    """
    Superuser only: copy this CDP's last saved data into CDPTemplate (no form save).
    Prefer using "Update CDP template" on the edit page, which saves the form first.
    """
    doc = get_object_or_404(CDPDocument, pk=pk)
    return _do_update_cdp_template(request, doc)


def _do_request_signoff(request, doc):
    """Create/update workflow and tasks for *additional* signers only (PREPARED_BY_2+). Owner signs on-page."""
    if doc.status not in ("DRAFT", "PREPARER_SIGNED", "IN_SIGNOFF", "REJECTED"):
        return redirect("cdp_list")
    from django.contrib.auth import get_user_model

    User = get_user_model()
    _ensure_creator_prepared_signoff(doc)
    prepared_by = (doc.data or {}).get("prepared_by") or []
    rows = [r for r in prepared_by if str((r or {}).get("staff_user_id") or "").strip()]
    if not rows:
        messages.warning(
            request,
            "Add at least one other staff member in “Additional signers”, or sign as preparer and use “Submit for approval” if you are the only signatory.",
        )
        return redirect("cdp_edit", pk=doc.id)
    if len(rows) > MAX_PREPARED_BY_SLOTS - 1:
        messages.error(
            request,
            f"At most {MAX_PREPARED_BY_SLOTS - 1} additional signers are supported in this version.",
        )
        return redirect("cdp_edit", pk=doc.id)

    creator_so = CDPSignOff.objects.filter(cdp_document=doc, signoff_key="PREPARED_BY_1").first()
    if not creator_so or creator_so.status != "SIGNED":
        messages.error(
            request,
            "Sign the CDP as the preparer (section 11) before requesting sign-off from other staff.",
        )
        return redirect("cdp_edit", pk=doc.id)

    # Create or get workflow for this CDP
    if not doc.workflow_id:
        wf = WorkflowInstance.objects.create(
            workflow_type="CDP_APPROVAL",
            status="IN_PROGRESS",
            context={
                "cdp_document_id": doc.id,
                "course_code": doc.course_code,
                "semester": doc.semester,
                "academic_year": doc.academic_year,
            },
            created_by=request.user,
        )
        doc.workflow = wf
        doc.save(update_fields=["workflow"])
        _audit(request.user, "WORKFLOW_CREATED", "WorkflowInstance", wf.id, after={"workflow_type": wf.workflow_type})

    wf = doc.workflow
    for i, row in enumerate(rows):
        user_id = row.get("staff_user_id")
        if not user_id:
            continue
        try:
            user = User.objects.get(pk=int(user_id))
        except (ValueError, User.DoesNotExist):
            continue
        if user.id == doc.owner_id:
            messages.error(request, "Additional signers cannot include yourself; you sign as the preparer above.")
            return redirect("cdp_edit", pk=doc.id)
        signoff_key = f"PREPARED_BY_{i + 2}"
        signoff, created = CDPSignOff.objects.get_or_create(
            cdp_document=doc,
            signoff_key=signoff_key,
            defaults={"assigned_to": user, "status": "PENDING"},
        )
        if created:
            task = Task.objects.create(
                workflow=wf,
                task_type="CDP_SIGNOFF_PREPARED_BY",
                title=f"Sign CDP: {doc.course_code} ({doc.course_title})",
                status="TODO",
                assigned_to=user,
                payload={"cdp_document_id": doc.id, "signoff_key": signoff_key},
            )
            signoff.related_task = task
            signoff.save(update_fields=["related_task"])
            _audit(request.user, "TASK_CREATED", "Task", task.id, after={"task_type": task.task_type})
        else:
            same_user = signoff.assigned_to_id == user.id
            task_pending = (
                signoff.related_task_id
                and signoff.related_task.status == "TODO"
                and signoff.status == "PENDING"
            )
            if doc.status == "IN_SIGNOFF" and same_user and task_pending:
                # Idempotent: already sent for this assignee; do not wipe signature/task
                continue
            signoff.assigned_to = user
            signoff.status = "PENDING"
            signoff.signed_by = None
            signoff.signed_at = None
            signoff.revision_at_sign = None
            signoff.signature_artifact = None
            signoff.save(
                update_fields=[
                    "assigned_to",
                    "status",
                    "signed_by",
                    "signed_at",
                    "revision_at_sign",
                    "signature_artifact",
                ]
            )
            if signoff.related_task_id:
                signoff.related_task.assigned_to = user
                signoff.related_task.status = "TODO"
                signoff.related_task.completed_at = None
                signoff.related_task.save(update_fields=["assigned_to", "status", "completed_at"])
            else:
                task = Task.objects.create(
                    workflow=wf,
                    task_type="CDP_SIGNOFF_PREPARED_BY",
                    title=f"Sign CDP: {doc.course_code} ({doc.course_title})",
                    status="TODO",
                    assigned_to=user,
                    payload={"cdp_document_id": doc.id, "signoff_key": signoff_key},
                )
                signoff.related_task = task
                signoff.save(update_fields=["related_task"])
                _audit(request.user, "TASK_CREATED", "Task", task.id, after={"task_type": task.task_type})

    # Remove sign-off slots beyond current additional rows (user removed a row)
    n_add = len(rows)
    for so in doc.signoffs.filter(signoff_key__startswith="PREPARED_BY").exclude(signoff_key="PREPARED_BY_1"):
        try:
            num = int(so.signoff_key.rsplit("_", 1)[-1])
        except ValueError:
            continue
        if num > n_add + 1:
            if so.related_task_id:
                Task.objects.filter(pk=so.related_task_id).delete()
            so.delete()

    doc.data = doc.data or {}
    doc.data["last_signoff_staff_snapshot"] = [str(x) for x in _additional_staff_ids_sorted(doc)]
    doc.status = "IN_SIGNOFF"
    doc.save(update_fields=["data", "status", "updated_at"])
    _audit(request.user, "CDP_SIGNOFF_REQUESTED", "CDPDocument", doc.id)
    messages.success(request, "Sign-off tasks were sent to the additional staff listed.")
    return redirect("cdp_edit", pk=doc.id)


@login_required
@_owner_required
@require_POST
def cdp_sign_creator(request, doc):
    """
    Standalone POST to sign only (legacy). Prefer posting to cdp_edit with sign_cdp_after_save=1
    so the same save path runs. If cdp_sign_with_full_cdp=1, save then sign.
    """
    if request.POST.get("cdp_sign_with_full_cdp") == "1":
        _apply_full_cdp_post_save(request, doc)
        doc.refresh_from_db()
    return _complete_preparer_sign(request, doc)


@login_required
@_owner_required
@require_POST
def request_signoff(request, doc):
    """Standalone POST endpoint for request sign-off (e.g. from a separate form). Uses doc.data."""
    return _do_request_signoff(request, doc)


def _all_prepared_by_signed(doc):
    """Owner (PREPARED_BY_1) + each additional row in doc.data['prepared_by'] must be signed."""
    c1 = doc.signoffs.filter(signoff_key="PREPARED_BY_1").first()
    if not c1 or c1.status != "SIGNED":
        return False
    prepared_by = (doc.data or {}).get("prepared_by") or []
    extra = [r for r in prepared_by if str((r or {}).get("staff_user_id") or "").strip()]
    if not extra:
        return True
    for i in range(len(extra)):
        key = f"PREPARED_BY_{i + 2}"
        s = doc.signoffs.filter(signoff_key=key).first()
        if not s or s.status != "SIGNED":
            return False
    return True


def _do_submit(request, doc):
    """Create PC approval task and set doc to SUBMITTED. Assumes doc.data has approved_by_user_id and all prepared-by signed."""
    approved_by_id = (doc.data or {}).get("approved_by_user_id")
    submit_err = cdp_approve_by_submit_error(doc, request.user, approved_by_id)
    if submit_err:
        request.session["submit_for_approval_error"] = submit_err
        return redirect("cdp_edit", pk=doc.id)
    approver = validate_cdp_approve_by_selection(doc, request.user, approved_by_id)
    if not approver:
        request.session["submit_for_approval_error"] = cdp_approve_by_submit_error(
            doc, request.user, approved_by_id
        ) or "Select a valid approver for this CDP."
        return redirect("cdp_edit", pk=doc.id)

    # Preparer-only submit never runs "Request sign-off", so there may be no workflow yet.
    if not doc.workflow_id:
        wf = WorkflowInstance.objects.create(
            workflow_type="CDP_APPROVAL",
            status="IN_PROGRESS",
            context={
                "cdp_document_id": doc.id,
                "course_code": doc.course_code,
                "semester": doc.semester,
                "academic_year": doc.academic_year,
            },
            created_by=request.user,
        )
        doc.workflow = wf
        doc.save(update_fields=["workflow"])
        _audit(request.user, "WORKFLOW_CREATED", "WorkflowInstance", wf.id, after={"workflow_type": wf.workflow_type})
    wf = doc.workflow

    approval_task = Task.objects.create(
        workflow=wf,
        task_type="CDP_APPROVAL_SIGN",
        title=f"Approve CDP: {doc.course_code}",
        status="TODO",
        assigned_to=approver,
        payload={"cdp_document_id": doc.id, "signoff_key": "PROGRAM_COORDINATOR_APPROVAL"},
    )
    signoff, _ = CDPSignOff.objects.get_or_create(
        cdp_document=doc,
        signoff_key="PROGRAM_COORDINATOR_APPROVAL",
        defaults={"assigned_to": approver, "status": "PENDING"},
    )
    signoff.related_task = approval_task
    signoff.assigned_to = approver
    signoff.status = "PENDING"
    signoff.save(update_fields=["related_task", "assigned_to", "status"])

    from django.utils import timezone

    # Mark submitted and capture date of submission (for Docx export)
    doc.status = "SUBMITTED"
    if doc.data is None:
        doc.data = {}
    submitted_on = timezone.localtime(timezone.now()).strftime("%d/%m/%Y")
    doc.data["date_of_submission"] = submitted_on
    doc.save(update_fields=["status", "data", "updated_at"])
    _audit(
        request.user,
        "CDP_SUBMITTED",
        "CDPDocument",
        doc.id,
        after={
            "selected_user_id": approver.id,
            "selected_role": selected_role_for_cdp_approve_by_user(approver),
            "branch": (doc.branch or "").strip(),
        },
    )
    _audit(request.user, "TASK_CREATED", "Task", approval_task.id, after={"task_type": approval_task.task_type})
    from apps.cdp_builder.ai_baseline_submit import ensure_creator_baseline_on_submit

    ensure_creator_baseline_on_submit(doc=doc, actor=request.user)
    return redirect("cdp_edit", pk=doc.id)


@login_required
@_owner_required
@require_POST
def submit(request, doc):
    if doc.status not in ("PREPARER_SIGNED", "IN_SIGNOFF", "REJECTED"):
        return redirect("cdp_list")
    if not _all_prepared_by_signed(doc):
        request.session["submit_for_approval_error"] = (
            "Cannot submit for approval: sign as preparer and ensure any additional signers have signed."
        )
        return redirect("cdp_edit", pk=doc.id)

    approved_by_id = (request.POST.get("approved_by_user_id") or "").strip()
    submit_err = cdp_approve_by_submit_error(doc, request.user, approved_by_id)
    if submit_err:
        request.session["submit_for_approval_error"] = submit_err
        return redirect("cdp_edit", pk=doc.id)
    if doc.data is None:
        doc.data = {}
    doc.data["approved_by_user_id"] = approved_by_id
    doc.save(update_fields=["data", "updated_at"])
    return _do_submit(request, doc)


def _draft_payload(doc):
    return {
        "course_code": doc.course_code,
        "course_title": doc.course_title,
        "semester": doc.semester,
        "academic_year": doc.academic_year,
        "revision": doc.revision,
        "status": doc.status,
        "data": doc.data,
    }


@login_required
@require_http_methods(["GET"])
def cdp_preview(request, pk):
    """Read-only CDP view for e.g. task assignees (sign-off)."""
    doc = get_object_or_404(CDPDocument, pk=pk)
    can_view = (
        doc.owner_id == request.user.id
        or doc.signoffs.filter(assigned_to=request.user).exists()
        or user_can_view_approved_cdp(request.user, doc)
    )
    if not can_view:
        raise Http404()
    merge_data_with_doc(doc)

    from apps.accounts.models import StaffProfile

    try:
        osp = StaffProfile.objects.select_related("user").get(user_id=doc.owner_id)
        owner_display_name = (osp.name or doc.owner.get_full_name() or doc.owner.username or "").strip()
        owner_branch = (osp.branch or "").strip()
    except StaffProfile.DoesNotExist:
        owner_display_name = (doc.owner.get_full_name() or doc.owner.username or "").strip()
        owner_branch = ""

    return render(
        request,
        "cdp_builder/cdp_preview.html",
        {
            "doc": doc,
            "owner_display_name": owner_display_name,
            "owner_branch": owner_branch,
            "can_download_exports": user_can_download_approved_cdp_exports(request.user, doc),
            "cdp_requires_practical_lab": cdp_requires_practical_lab_component(doc),
        },
    )


@login_required
@_owner_required
@require_GET
def export_draft_json(request, doc):
    payload = _draft_payload(doc)
    return HttpResponse(
        json.dumps(payload, indent=2),
        content_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="cdp-{doc.course_code}-draft.json"'},
    )


def _build_approved_payload(doc):
    payload = _draft_payload(doc)
    payload["status"] = "approved"
    secret = getattr(settings, "CDP_APPROVAL_HMAC_KEY", "") or os.environ.get("CDP_APPROVAL_HMAC_KEY", "dev-insecure-hmac-key")
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    signature = base64.b64encode(hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).digest()).decode("ascii")
    approval = {
        "status": "approved",
        "approved_at": timezone.now().isoformat(),
        "approved_by": doc.signoffs.filter(signoff_key="PROGRAM_COORDINATOR_APPROVAL").first().signed_by.email if doc.signoffs.filter(signoff_key="PROGRAM_COORDINATOR_APPROVAL").exists() else "",
        "signature_alg": "HMAC-SHA256",
        "signature": signature,
    }
    payload["approval"] = approval
    return payload


@login_required
@require_GET
def export_approved_json(request, pk):
    doc = get_object_or_404(CDPDocument, pk=pk)
    if doc.status != "APPROVED":
        raise Http404("CDP is not approved")
    if not user_can_download_approved_cdp_exports(request.user, doc):
        raise Http404()
    payload = _build_approved_payload(doc)
    return HttpResponse(
        json.dumps(payload, indent=2),
        content_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="cdp-{doc.course_code}-approved.json"'},
    )


def _cdp_export_error_redirect(request, doc):
    if doc.owner_id == request.user.id:
        return redirect("cdp_edit", pk=doc.id)
    return redirect("cdp_preview", pk=doc.id)


@login_required
@require_GET
def export_docx(request, pk):
    """Generate and download CDP as Word document for approved CDPs."""
    doc = get_object_or_404(CDPDocument, pk=pk)
    if not user_can_download_approved_cdp_exports(request.user, doc):
        raise Http404()
    if doc.status != "APPROVED":
        raise Http404("CDP is not approved")
    try:
        docx_bytes = build_cdp_docx(doc)
    except FileNotFoundError as e:
        request.session["cdp_docx_error"] = str(e)
        return _cdp_export_error_redirect(request, doc)
    except ValueError as e:
        request.session["cdp_docx_error"] = str(e)
        return _cdp_export_error_redirect(request, doc)
    except ImportError:
        request.session["cdp_docx_error"] = "Generate Docx requires python-docx. Run: pip install python-docx"
        return _cdp_export_error_redirect(request, doc)
    except Exception as e:
        import traceback
        request.session["cdp_docx_error"] = f"Generate Docx failed: {e!s}"
        traceback.print_exc()
        return _cdp_export_error_redirect(request, doc)
    filename = f"CDP-{doc.course_code}.docx"
    return HttpResponse(
        docx_bytes,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@login_required
@_owner_required
@require_GET
def cdp_clone(request, doc):
    """Create a new CDP as a copy of this one (DRAFT, new semester/year) for reuse in a future semester."""
    if doc.status not in ("SUBMITTED", "APPROVED", "DRAFT", "PREPARER_SIGNED", "IN_SIGNOFF", "REJECTED"):
        return redirect("cdp_list")
    try:
        creator_branch = assert_creator_may_create_cdp(request.user)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("cdp_list")

    workspace_offering = None
    if not request.user.is_superuser:
        offerings, workspace_error = list_eligible_offerings_for_cdp_create(request.user)
        code = (doc.course_code or "").strip().upper()
        for offering in offerings:
            if offering.course.code.upper() == code:
                workspace_offering = offering
                break
        if workspace_offering is None:
            messages.error(request, workspace_error or CDP_NO_COORDINATOR_ASSIGNMENT)
            return redirect("cdp_edit", pk=doc.id)

    data_copy = copy.deepcopy(doc.data) if doc.data else {}
    if workspace_offering is not None:
        data_copy = apply_offering_term_to_cdp_data(data_copy, workspace_offering)
        academic_year = academic_year_from_offering_term(workspace_offering)
        semester_term = semester_term_from_offering(workspace_offering)
        delivery_branch = workspace_offering.branch
        semester_value = semester_term or _creation_date_str()
    else:
        academic_year = _default_academic_year()
        semester_term = (data_copy.get("semester_term") or "").strip()
        delivery_branch = creator_branch
        semester_value = _creation_date_str()
        # Superuser clone: drop prior workspace lock so term/year stay editable.
        data_copy.pop("workspace_term_inherited", None)
        data_copy.pop("workspace_offering_id", None)

    if find_conflicting_cdp(
        course_code=doc.course_code,
        academic_year=academic_year,
        branch=delivery_branch,
        semester_term=semester_term,
    ):
        messages.error(request, CDP_DUPLICATE_DELIVERY_ERROR)
        return redirect("cdp_edit", pk=doc.id)
    new_doc = CDPDocument.objects.create(
        owner=request.user,
        course_code=doc.course_code,
        course_title=doc.course_title,
        semester=semester_value,
        academic_year=academic_year,
        branch=delivery_branch,
        status="DRAFT",
        revision=1,
        data=data_copy,
        workflow=None,
    )
    _audit(
        request.user,
        "CDP_CLONED",
        "CDPDocument",
        new_doc.id,
        before={"source_id": doc.id},
        after={"course_code": new_doc.course_code, "branch": new_doc.branch},
    )
    return redirect("cdp_edit", pk=new_doc.id)


# Export approved payload for use from workflows (when PC completes task)
def get_approved_payload_for_doc(doc):
    return _build_approved_payload(doc)
