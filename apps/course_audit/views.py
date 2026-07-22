import base64
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.http import Http404, HttpResponse, JsonResponse
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from django.contrib.auth import get_user_model

from apps.accounts.role_policy import user_may_use_course_audit
from apps.workflows.models import Task

from .ai_jobs import (
    active_course_audit_ai_job,
    course_audit_ai_job_status_dict,
    create_course_audit_ai_job,
    latest_course_audit_ai_job,
    mark_course_audit_ai_job_cancelled,
)
from .models import CourseAuditAIJob, CourseAuditRequest, CourseAuditUpload
from .tasks import run_course_audit_ai_job
from .ui_helpers import (
    audit_course_choice_dicts,
    audit_course_choices_json,
    cc_users_for_audit,
    CA_DEPUTY_PC_HELPER,
    CA_DEPUTY_PC_LABEL,
    CA_NO_DEPUTY_PC_MESSAGE,
    CA_PC_EMPTY_CANDIDATES_MESSAGE,
    CA_PC_HELPER,
    CA_PC_LABEL,
    deputy_pc_users_for_audit,
    pc_assignee_is_deputy_pc,
    pc_stage_requires_deputy_assignee,
    pc_stage_submit_error_for_audit,
    pc_stage_users_for_audit,
    user_choices_json,
)
from .permissions import (
    user_can_delegate_pc_review_to_deputy,
    user_can_manage_request,
    user_can_view_course_audit_request,
    user_is_cc_assignee,
    user_may_act_as_pc_assignee,
    user_may_cancel_queued_course_audit_ai,
    user_may_queue_course_audit_ai,
)
from .result_normalization import normalize_course_audit_result
from .admin_delete import CourseAuditAdminDeleteError, administratively_delete_course_audit_request
from .services import (
    ValueUploadError,
    attach_upload,
    create_course_audit_request,
    effective_audit_result_json,
    generate_course_audit_form_docx_bytes,
    record_cc_signature,
    record_owner_signature,
    record_pc_signature,
    reassign_pc_review_to_deputy,
    send_to_cc,
    send_to_pc,
    validate_course_audit_ai_preconditions,
)

User = get_user_model()

# Matches static/css/app.css — primary (theory) vs secondary (lab) bucket styling
_UPLOAD_BUCKET_CSS = {
    "THEORY_CURRENT": "course-audit-bucket--theory-current",
    "THEORY_PREVIOUS": "course-audit-bucket--theory-previous",
    "LAB_CURRENT": "course-audit-bucket--lab-current",
    "LAB_PREVIOUS": "course-audit-bucket--lab-previous",
}


def _guard(user):
    """Restrict list/create to staff who may use the Course Audit module."""
    if not user_may_use_course_audit(user):
        raise PermissionDenied("You do not have access to Course Audit.")


def _course_audit_active_queryset():
    return CourseAuditRequest.objects.active()


def _course_audit_detail_queryset(user):
    qs = CourseAuditRequest.objects.all()
    if not user.is_superuser:
        qs = qs.active()
    return qs


def _uploads_map(req: CourseAuditRequest):
    out = {b[0]: None for b in CourseAuditUpload.BUCKET_CHOICES}
    for u in req.uploads.select_related("artifact").all():
        out[u.bucket] = u
    return out


def _signature_file_from_request(request):
    """Prefer uploaded file; otherwise decode canvas `signature_data` (PNG base64)."""
    f = request.FILES.get("signature")
    if f:
        return f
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


@login_required
def course_audit_list(request):
    _guard(request.user)
    qs = (
        _course_audit_active_queryset()
        .select_related(
            "course",
            "workflow",
            "created_by",
            "pc_assigned_to",
            "cc_assigned_to",
            "cdp_document",
        )
        .order_by("-updated_at")
    )
    if not request.user.is_superuser:
        qs = qs.filter(
            Q(created_by=request.user)
            | Q(pc_assigned_to=request.user)
            | Q(cc_assigned_to=request.user)
        ).distinct()
    qs = qs[:200]
    return render(request, "course_audit/list.html", {"requests": qs})


def _course_audit_create_context(request):
    cdp_rows = audit_course_choice_dicts(request.user)
    return {
        "course_choices_json": audit_course_choices_json(request.user),
        "has_courses": len(cdp_rows) > 0,
    }


@login_required
@require_http_methods(["GET", "POST"])
def course_audit_create(request):
    _guard(request.user)
    cdp_rows = audit_course_choice_dicts(request.user)
    allowed_cdp_ids = {c["id"] for c in cdp_rows}

    if request.method == "POST":
        try:
            cdp_document_id = int(request.POST.get("cdp_document_id") or 0)
        except ValueError:
            messages.error(request, "Select one approved CDP.")
            ctx = _course_audit_create_context(request)
            return render(request, "course_audit/create.html", ctx)

        if not cdp_document_id or cdp_document_id not in allowed_cdp_ids:
            messages.error(request, "That approved CDP is not available for a new audit.")
        else:
            try:
                req = create_course_audit_request(
                    user=request.user,
                    cdp_document_id=cdp_document_id,
                )
                messages.success(request, "Course audit started.")
                return redirect(reverse("course_audit_detail", kwargs={"pk": req.pk}))
            except Exception as e:
                messages.error(request, str(e))

    ctx = _course_audit_create_context(request)
    return render(request, "course_audit/create.html", ctx)


@login_required
@require_http_methods(["GET", "POST"])
def course_audit_detail(request, pk: int):
    # No _guard: PC / CC assignees must open audits via task link; permission is user_can_view_* below.
    req = get_object_or_404(
        _course_audit_detail_queryset(request.user)
        .select_related(
            "course",
            "workflow",
            "cdp_document",
            "created_by",
            "pc_assigned_to",
            "cc_assigned_to",
            "course_audit_form_docx_artifact",
            "deleted_by",
        ),
        pk=pk,
    )
    if not user_can_view_course_audit_request(request.user, req):
        raise PermissionDenied("You cannot view this request.")

    if req.is_deleted:
        return render(
            request,
            "course_audit/deleted.html",
            {
                "audit_request": req,
                "is_superuser": request.user.is_superuser,
            },
        )

    can_manage = user_can_manage_request(request.user, req)
    is_creator = req.created_by_id == request.user.id
    is_pc = user_may_act_as_pc_assignee(request.user, req)
    can_delegate_pc_to_deputy = user_can_delegate_pc_review_to_deputy(request.user, req)
    is_cc = user_is_cc_assignee(request.user, req)
    show_material_uploads = is_creator and req.status in ("DRAFT", "IN_PROGRESS", "OWNER_SIGNED")
    owner_stage = is_creator and req.status in ("DRAFT", "IN_PROGRESS", "OWNER_SIGNED")
    pc_stage = is_pc and req.status in ("SENT_TO_PC", "AI_AUDITED", "PC_SIGNED")
    cc_stage = is_cc and req.status in ("SENT_TO_CC",)

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        try:
            if action.startswith("upload_"):
                if not show_material_uploads:
                    raise PermissionDenied("Not allowed.")
                bucket = action.replace("upload_", "", 1).upper()
                key = None
                for code, _label in CourseAuditUpload.BUCKET_CHOICES:
                    if code == bucket:
                        key = code
                        break
                if not key or "file" not in request.FILES:
                    messages.error(request, "Choose a file to upload.")
                else:
                    attach_upload(req, request.user, key, request.FILES["file"])
                    messages.success(request, "File uploaded.")
            elif action == "run_ai":
                if not user_may_queue_course_audit_ai(request.user, req):
                    raise PermissionDenied(
                        "Only the assigned Program Coordinator can run the AI audit at this step. "
                        "After results are shown, only a platform superuser may queue another run."
                    )
                if not (
                    bool(getattr(settings, "AI_DEMO_MODE", False))
                    or str(getattr(settings, "OPENAI_API_KEY", "") or "").strip()
                ):
                    messages.error(
                        request,
                        "OpenAI API key is not configured — Course Audit AI cannot be queued.",
                    )
                else:
                    try:
                        validate_course_audit_ai_preconditions(req)
                    except ValueUploadError as e:
                        messages.error(request, str(e))
                    except ValueError as e:
                        messages.error(request, str(e))
                    else:
                        with transaction.atomic():
                            locked = CourseAuditRequest.objects.select_for_update().get(pk=req.pk)
                            act = active_course_audit_ai_job(locked)
                            if act:
                                dup_active = True
                                job = None
                            else:
                                dup_active = False
                                job = create_course_audit_ai_job(locked, request.user)
                        if dup_active:
                            messages.warning(request, "Course audit AI review is already running.")
                        else:
                            async_result = run_course_audit_ai_job.delay(job.pk)
                            job.celery_task_id = getattr(async_result, "id", "") or ""
                            job.save(update_fields=["celery_task_id", "updated_at"])
                            messages.success(request, "AI handout audit queued for the background worker.")
            elif action == "cancel_ai_job":
                if not user_may_cancel_queued_course_audit_ai(request.user, req):
                    raise PermissionDenied(
                        "Only the assigned Program Coordinator can cancel the AI audit at this step."
                    )
                act = active_course_audit_ai_job(req)
                if not act:
                    messages.warning(request, "No active AI review to cancel.")
                elif act.status != CourseAuditAIJob.Status.QUEUED:
                    messages.warning(
                        request,
                        "Only a queued AI review can be cancelled from this page. If it is already running on the server, "
                        "wait for it to finish or ask an administrator for help.",
                    )
                else:
                    cancelled = False
                    task_id = ""
                    with transaction.atomic():
                        locked_job = CourseAuditAIJob.objects.select_for_update().filter(pk=act.pk).first()
                        if (
                            locked_job
                            and locked_job.status == CourseAuditAIJob.Status.QUEUED
                        ):
                            task_id = (locked_job.celery_task_id or "").strip()
                            mark_course_audit_ai_job_cancelled(locked_job)
                            cancelled = True
                    if task_id:
                        try:
                            run_course_audit_ai_job.AsyncResult(task_id).revoke(terminate=False)
                        except Exception:
                            pass
                    if cancelled:
                        messages.success(request, "AI handout audit was cancelled.")
                    else:
                        messages.warning(request, "That review is no longer queued.")
            elif action == "set_cc_reviewer":
                if not owner_stage:
                    raise PermissionDenied("Not allowed.")
                uid = (request.POST.get("cc_user") or "").strip()
                if not uid:
                    messages.error(request, "Please select a Curriculum Committee reviewer before submitting.")
                elif not cc_users_for_audit(req).filter(pk=int(uid)).exists():
                    messages.error(request, "Select a Curriculum Committee reviewer from the scoped list.")
                else:
                    req.cc_assigned_to_id = int(uid)
                    req.save(update_fields=["cc_assigned_to", "updated_at"])
                    messages.success(request, "Curriculum Committee reviewer selected.")
            elif action == "owner_sign":
                if not is_creator:
                    raise PermissionDenied("Not allowed.")
                # Owner must upload Theory current handouts and select CC reviewer before sign-off.
                has_theory_cur = CourseAuditUpload.objects.filter(request=req, bucket="THEORY_CURRENT").exists()
                if not has_theory_cur:
                    messages.error(
                        request,
                        "Please upload Theory current handouts before submitting the audit to the Program Coordinator.",
                    )
                    return redirect(reverse("course_audit_detail", kwargs={"pk": req.pk}))
                if not req.cc_assigned_to_id:
                    messages.error(
                        request,
                        "Please select a Curriculum Committee reviewer before submitting the audit to the Program Coordinator.",
                    )
                    return redirect(reverse("course_audit_detail", kwargs={"pk": req.pk}))
                sig = _signature_file_from_request(request)
                if not sig:
                    messages.error(request, "Draw your signature or upload a signature image.")
                else:
                    record_owner_signature(req, request.user, sig)
                    messages.success(request, "Audit owner signature recorded.")
            elif action == "send_pc":
                if not is_creator:
                    raise PermissionDenied("Not allowed.")
                has_theory_cur = CourseAuditUpload.objects.filter(request=req, bucket="THEORY_CURRENT").exists()
                if not has_theory_cur:
                    messages.error(
                        request,
                        "Please upload Theory current handouts before submitting the audit to the Program Coordinator.",
                    )
                    return redirect(reverse("course_audit_detail", kwargs={"pk": req.pk}))
                if not req.lecturer_signature_artifact_id:
                    messages.error(request, "Please sign as the audit owner before submitting to the Program Coordinator.")
                    return redirect(reverse("course_audit_detail", kwargs={"pk": req.pk}))
                if not req.cc_assigned_to_id:
                    messages.error(
                        request,
                        "Please select a Curriculum Committee reviewer before submitting the audit to the Program Coordinator.",
                    )
                    return redirect(reverse("course_audit_detail", kwargs={"pk": req.pk}))
                uid = (request.POST.get("pc_user") or "").strip()
                if not uid:
                    messages.error(request, "Select a Program Coordinator.")
                else:
                    submit_err = pc_stage_submit_error_for_audit(req, request.user, uid)
                    if submit_err:
                        messages.error(request, submit_err)
                    else:
                        try:
                            send_to_pc(req, request.user, int(uid))
                            messages.success(request, "Sent to Program Coordinator for review.")
                        except ValueError as e:
                            messages.error(request, str(e))
            elif action == "assign_deputy_pc":
                if not can_delegate_pc_to_deputy:
                    raise PermissionDenied(
                        "Only the assigned Program Coordinator may delegate this review."
                    )
                uid = (request.POST.get("deputy_pc_user") or "").strip()
                if not uid:
                    messages.error(request, "Select a Deputy Program Coordinator.")
                elif not deputy_pc_users_for_audit(request.user, req).filter(pk=int(uid)).exists():
                    messages.error(
                        request,
                        "Select a Deputy Program Coordinator from the scoped list for this branch.",
                    )
                else:
                    try:
                        reassign_pc_review_to_deputy(req, request.user, int(uid))
                        messages.success(
                            request,
                            "Deputy Program Coordinator assigned for this review.",
                        )
                    except ValueError as e:
                        messages.error(request, str(e))
            elif action == "pc_save_review":
                if not is_pc or req.status not in ("SENT_TO_PC", "AI_AUDITED"):
                    raise PermissionDenied("Only the assigned Program Coordinator can edit this section.")
                base = effective_audit_result_json(req)
                pc_rows = base.get("pc_review") or []
                out_map: dict[str, dict] = {}
                allowed_ratings = {"Below", "Meet", "Above"}
                for i, row in enumerate(pc_rows):
                    crit = str((row or {}).get("criterion") or "").strip()
                    if not crit:
                        continue
                    rating = (request.POST.get(f"pc_rating_{i}") or "").strip().title()
                    if rating and rating not in allowed_ratings:
                        rating = ""
                    out_map[crit] = {
                        "criterion": crit,
                        "rating": rating,
                        "remarks": (request.POST.get(f"pc_remarks_{i}") or "").strip(),
                        "evidence": (request.POST.get(f"pc_evidence_{i}") or "").strip(),
                    }
                req.pc_review_override_json = out_map
                req.save(update_fields=["pc_review_override_json", "updated_at"])
                messages.success(request, "Program Coordinator review saved.")
            elif action == "pc_sign":
                if not is_pc:
                    raise PermissionDenied("Only the assigned Program Coordinator can sign.")
                if not req.audit_result_json:
                    messages.error(
                        request,
                        "AI audit has not been run yet. The Program Coordinator can run it after reviewing the submitted materials.",
                    )
                    return redirect(reverse("course_audit_detail", kwargs={"pk": req.pk}))
                sig = _signature_file_from_request(request)
                if not sig:
                    messages.error(request, "Draw your signature or upload a signature image.")
                else:
                    record_pc_signature(req, request.user, sig)
                    messages.success(request, "Program Coordinator signature recorded.")
            elif action == "pc_send_cc":
                if not is_pc or req.status != "PC_SIGNED":
                    raise PermissionDenied("Only the assigned Program Coordinator can submit to the selected CC reviewer.")
                if not req.audit_result_json:
                    messages.error(request, "AI audit must be run before submitting to Curriculum Committee.")
                    return redirect(reverse("course_audit_detail", kwargs={"pk": req.pk}))
                if not req.pc_review_override_json:
                    messages.error(request, "Program Coordinator review values must be saved before submitting.")
                    return redirect(reverse("course_audit_detail", kwargs={"pk": req.pk}))
                if not req.pc_signature_artifact_id:
                    messages.error(request, "Program Coordinator signature is required before submitting.")
                    return redirect(reverse("course_audit_detail", kwargs={"pk": req.pk}))
                if not req.cc_assigned_to_id:
                    messages.error(
                        request,
                        "No Curriculum Committee reviewer has been selected. Return the audit to the lecturer to select a reviewer.",
                    )
                    return redirect(reverse("course_audit_detail", kwargs={"pk": req.pk}))
                send_to_cc(req, request.user, int(req.cc_assigned_to_id))
                messages.success(request, "Sent to selected Curriculum Committee reviewer.")
            elif action == "pc_return_owner":
                if not is_pc or req.status not in ("SENT_TO_PC", "AI_AUDITED", "PC_SIGNED"):
                    raise PermissionDenied("Only the assigned Program Coordinator can return this audit for correction.")
                note = (request.POST.get("pc_return_note") or "").strip()
                req.pc_return_note = note
                # Return to owner stage; keep CC selection editable until resubmission.
                req.status = "IN_PROGRESS"
                req.save(update_fields=["pc_return_note", "status", "updated_at"])
                messages.success(request, "Returned to lecturer for correction.")
            elif action == "cc_save_review":
                if not is_cc or req.status != "SENT_TO_CC":
                    raise PermissionDenied("Only the assigned Curriculum Committee reviewer can edit this section.")
                base = effective_audit_result_json(req)
                cc_rows = base.get("cc_review") or []
                out_map: dict[str, dict] = {}
                allowed = {"Yes", "No"}
                for i, row in enumerate(cc_rows):
                    crit = str((row or {}).get("criterion") or "").strip()
                    if not crit:
                        continue
                    yn = (request.POST.get(f"cc_yesno_{i}") or "").strip().title()
                    if yn and yn not in allowed:
                        yn = ""
                    out_map[crit] = {
                        "criterion": crit,
                        "yes_no": yn.lower() if yn else "",
                        "remarks": (request.POST.get(f"cc_remarks_{i}") or "").strip(),
                        "evidence": (request.POST.get(f"cc_evidence_{i}") or "").strip(),
                    }
                req.cc_review_override_json = out_map
                req.save(update_fields=["cc_review_override_json", "updated_at"])
                messages.success(request, "Curriculum Committee review saved.")
            elif action == "cc_sign":
                if not is_cc:
                    raise PermissionDenied("Only the assigned CC member can sign.")
                sig = _signature_file_from_request(request)
                if not sig:
                    messages.error(request, "Draw your signature or upload a signature image.")
                else:
                    record_cc_signature(req, request.user, sig)
                    messages.success(request, "CC signature recorded.")
            elif action == "build_docx":
                if not user_can_view_course_audit_request(request.user, req):
                    raise PermissionDenied("Not allowed.")
                generate_course_audit_form_docx_bytes(req)
                messages.success(request, "Course Audit Form generated.")
            elif action == "admin_delete":
                if not request.user.is_superuser:
                    raise PermissionDenied("Only platform superusers can remove a course audit.")
                reason = (request.POST.get("deletion_reason") or "").strip()
                if not reason:
                    messages.error(request, "Enter a reason for removing this course audit.")
                else:
                    try:
                        administratively_delete_course_audit_request(
                            req=req,
                            actor=request.user,
                            reason=reason,
                        )
                        messages.success(request, "Course audit was administratively removed.")
                        return redirect(reverse("course_audit_list"))
                    except CourseAuditAdminDeleteError as e:
                        messages.error(request, str(e))
                    except Exception as e:
                        messages.error(
                            request,
                            f"Could not remove this course audit: {e}",
                        )
            else:
                messages.error(request, "Unknown action.")
        except ValueUploadError as e:
            messages.error(request, str(e))
        except PermissionDenied:
            raise
        except Exception as e:
            messages.error(request, str(e))
        return redirect(reverse("course_audit_detail", kwargs={"pk": req.pk}))

    pc_stage_requires_deputy = pc_stage_requires_deputy_assignee(req, request.user)
    pc_users = pc_stage_users_for_audit(req, request.user)
    pc_stage_no_candidates = pc_stage_requires_deputy and not pc_users.exists()
    deputy_pc_users = (
        deputy_pc_users_for_audit(request.user, req) if can_delegate_pc_to_deputy else User.objects.none()
    )
    cc_users = cc_users_for_audit(req)
    upload_map = _uploads_map(req)
    upload_sections = [
        {
            "code": code,
            "label": label,
            "row": upload_map.get(code),
            "bucket_css": _UPLOAD_BUCKET_CSS.get(code, ""),
        }
        for code, label in CourseAuditUpload.BUCKET_CHOICES
    ]
    can_build_docx = bool(req.audit_result_json)
    can_download_docx = bool(
        req.course_audit_form_docx_artifact_id
        and user_can_view_course_audit_request(request.user, req)
    )
    audit_effective = effective_audit_result_json(req) if req.audit_result_json else None
    audit_result = normalize_course_audit_result(audit_effective or {}) if audit_effective else None
    latest_ai_job = latest_course_audit_ai_job(req)
    active_ai_job = active_course_audit_ai_job(req)
    poll_url = (
        reverse(
            "course_audit_ai_job_status",
            kwargs={"pk": req.pk, "job_id": active_ai_job.pk},
        )
        if active_ai_job
        else ""
    )
    ai_bootstrap = course_audit_ai_job_status_dict(active_ai_job) if active_ai_job else None
    can_rerun_course_audit_ai = (
        request.user.is_superuser
        and req.status == "AI_AUDITED"
        and bool(req.ai_ran_at or req.audit_result_json)
    )
    can_show_run_course_audit_ai = (
        is_pc
        and bool(
            getattr(settings, "AI_DEMO_MODE", False)
            or str(getattr(settings, "OPENAI_API_KEY", None) or "").strip()
        )
        and not active_ai_job
        and (req.status == "SENT_TO_PC" or can_rerun_course_audit_ai)
    )
    return render(
        request,
        "course_audit/detail.html",
        {
            "audit_request": req,
            "upload_sections": upload_sections,
            "can_manage": can_manage,
            "is_creator": is_creator,
            "show_material_uploads": show_material_uploads,
            "is_pc": is_pc,
            "is_cc": is_cc,
            "pc_users": pc_users,
            "deputy_pc_users": deputy_pc_users,
            "can_delegate_pc_to_deputy": can_delegate_pc_to_deputy,
            "pc_assignee_is_deputy": pc_assignee_is_deputy_pc(req),
            "pc_stage_requires_deputy_assignee": pc_stage_requires_deputy,
            "pc_stage_label": CA_DEPUTY_PC_LABEL if pc_stage_requires_deputy else CA_PC_LABEL,
            "pc_stage_helper": CA_DEPUTY_PC_HELPER if pc_stage_requires_deputy else CA_PC_HELPER,
            "pc_stage_no_candidates": pc_stage_no_candidates,
            "pc_stage_no_candidates_message": CA_NO_DEPUTY_PC_MESSAGE,
            "pc_empty_candidates_message": CA_PC_EMPTY_CANDIDATES_MESSAGE,
            "cc_users": cc_users,
            "has_course_audit_ai": bool(
                getattr(settings, "AI_DEMO_MODE", False)
                or str(getattr(settings, "OPENAI_API_KEY", None) or "").strip()
            ),
            "can_build_docx": can_build_docx,
            "can_download_docx": can_download_docx,
            "audit_result": audit_result,
            "owner_stage": owner_stage,
            "pc_stage": pc_stage,
            "cc_stage": cc_stage,
            "course_audit_latest_ai_job": latest_ai_job,
            "course_audit_active_ai_job": active_ai_job,
            "course_audit_ai_poll_url": poll_url,
            "course_audit_ai_bootstrap": ai_bootstrap,
            "show_admin_delete": request.user.is_superuser,
            "can_rerun_course_audit_ai": can_rerun_course_audit_ai,
            "can_show_run_course_audit_ai": can_show_run_course_audit_ai,
        },
    )


@login_required
@require_http_methods(["GET"])
def course_audit_ai_job_status(request, pk: int, job_id: int):
    req = get_object_or_404(_course_audit_active_queryset(), pk=pk)
    if not user_can_view_course_audit_request(request.user, req):
        raise PermissionDenied("You cannot view this request.")
    job = get_object_or_404(CourseAuditAIJob, pk=job_id, request_id=req.pk)
    return JsonResponse(course_audit_ai_job_status_dict(job))


@login_required
def course_audit_download_docx(request, pk: int):
    req = get_object_or_404(
        _course_audit_active_queryset().select_related("course_audit_form_docx_artifact"),
        pk=pk,
    )
    if not user_can_view_course_audit_request(request.user, req):
        raise PermissionDenied()
    try:
        if req.course_audit_form_docx_artifact_id and req.course_audit_form_docx_artifact.file:
            art = req.course_audit_form_docx_artifact
            art.file.open("rb")
            try:
                raw = art.file.read()
            finally:
                art.file.close()
        else:
            raw = generate_course_audit_form_docx_bytes(req)
    except Exception as e:
        messages.error(request, str(e))
        return redirect(reverse("course_audit_detail", kwargs={"pk": pk}))
    name = f"course_audit_{req.course.code}_{req.id}.docx"
    resp = HttpResponse(
        raw,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    resp["Content-Disposition"] = f'attachment; filename="{name}"'
    return resp


@login_required
def course_audit_from_task(request, task_id: int):
    task = get_object_or_404(Task, id=task_id)
    if task.assigned_to_id != request.user.id:
        raise Http404("Task not assigned to you.")
    rid = (task.payload or {}).get("course_audit_request_id")
    if not rid:
        raise Http404("Missing course audit request on this task.")
    req = CourseAuditRequest.objects.filter(pk=int(rid)).first()
    if not req or req.is_deleted:
        raise Http404("Course audit request is not available.")
    return redirect(reverse("course_audit_detail", kwargs={"pk": int(rid)}))
