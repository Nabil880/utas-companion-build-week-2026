import base64
import json
import os
from io import BytesIO

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.http import HttpResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone

from apps.artifacts.models import Artifact
from apps.accounts.models import StaffProfile
from apps.cdp_builder.access import user_may_run_cdp_approval_ai_review
from apps.cdp_builder.ai_approval_readiness import creator_ai_baseline_prep_failed
from apps.cdp_builder.ai_baseline_submit import creator_ai_review_preparation_pending
from apps.cdp_builder.ai_jobs import approval_ai_review_job_bootstrap_dict, latest_approval_ai_review_job_for_user
from apps.cdp_builder.cdp_pc_approval import (
    deputy_pc_candidates_for_cdp,
    pc_assignee_is_deputy_for_doc,
    reassign_cdp_pc_approval_to_deputy,
    user_can_delegate_cdp_pc_approval,
)
from apps.cdp_builder.models import CDPDocument
from .models import WorkflowInstance, Task, AuditLog
from .forms import ArtifactUploadForm


def _approval_ai_job_bootstrap(cdp_doc, user):
    if not cdp_doc or not user_may_run_cdp_approval_ai_review(user, cdp_doc):
        return None
    job = latest_approval_ai_review_job_for_user(cdp_document=cdp_doc, requested_by=user)
    if not job:
        return None
    return approval_ai_review_job_bootstrap_dict(job)


def _audit(actor, action, entity_type, entity_id, before=None, after=None):
    AuditLog.objects.create(
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        before=before,
        after=after,
    )


def _is_cdp_signoff_task(task):
    return task.task_type in ("CDP_SIGNOFF_PREPARED_BY", "CDP_APPROVAL_SIGN")


def _display_name_for_user(user):
    if not user:
        return ""
    profile = StaffProfile.objects.filter(user=user).only("name").first()
    if profile and profile.name:
        return profile.name
    full_name = user.get_full_name().strip()
    if full_name:
        return full_name
    return user.username

@login_required
def create_demo_workflow(request):
    wf = WorkflowInstance.objects.create(
        workflow_type="EXAM_MODERATION",
        status="IN_PROGRESS",
        context={"course_code": "EGCO3110", "semester": "S1-2025-26"},
        created_by=request.user,
    )
    t1 = Task.objects.create(
        workflow=wf,
        task_type="UPLOAD_APPROVED_CDP",
        title="Upload Verified Approved CDP JSON",
        status="TODO",
        assigned_to=request.user,
    )
    _audit(request.user, "WORKFLOW_CREATED", "WorkflowInstance", wf.id, after={"workflow_type": wf.workflow_type})
    _audit(request.user, "TASK_CREATED", "Task", t1.id, after={"task_type": t1.task_type})
    return redirect("workflow_detail", workflow_id=wf.id)

@login_required
def workflow_detail(request, workflow_id: int):
    wf = get_object_or_404(WorkflowInstance.objects.prefetch_related("cdp_documents"), id=workflow_id)
    tasks = wf.tasks.order_by("-created_at")
    return render(request, "workflows/workflow_detail.html", {"wf": wf, "tasks": tasks})

def _handle_cdp_signature_submit(request, task, wf):
    """Process signature (file upload or base64) for CDP sign-off task. Returns (True, None) on success, (False, response) on error."""
    from apps.cdp_builder.models import CDPSignOff, CDPDocument
    from apps.cdp_builder.views import get_approved_payload_for_doc

    try:
        signoff = task.cdp_signoff
    except CDPSignOff.DoesNotExist:
        signoff = None
    if not signoff or task.assigned_to_id != request.user.id:
        return False, None
    doc = signoff.cdp_document
    rev = doc.revision

    signature_file = None
    if request.FILES.get("signature_file"):
        signature_file = request.FILES["signature_file"]
    elif request.POST.get("signature_data"):
        raw = request.POST["signature_data"]
        if raw.startswith("data:image/"):
            raw = raw.split(",", 1)[-1]
        try:
            data = base64.b64decode(raw)
            signature_file = ContentFile(data, name="signature.png")
        except Exception:
            return False, None

    if not signature_file:
        return False, None

    artifact = Artifact.objects.create(
        artifact_type="SIGNATURE",
        workflow=wf,
        uploaded_by=request.user,
        file=signature_file,
        original_name=signature_file.name or "signature.png",
        metadata={"cdp_document_id": doc.id, "signoff_key": signoff.signoff_key, "revision": rev},
    )
    signoff.status = "SIGNED"
    signoff.signed_by = request.user
    signoff.signed_at = timezone.now()
    signoff.revision_at_sign = rev
    signoff.signature_artifact = artifact
    signoff.save(update_fields=["status", "signed_by", "signed_at", "revision_at_sign", "signature_artifact"])

    before = {"status": task.status}
    task.status = "DONE"
    task.completed_at = timezone.now()
    task.save(update_fields=["status", "completed_at"])
    _audit(request.user, "TASK_COMPLETED", "Task", task.id, before=before, after={"status": task.status})
    _audit(request.user, "CDP_SIGNOFF_SIGNED", "CDPSignOff", signoff.id, after={"signoff_key": signoff.signoff_key})

    if task.task_type == "CDP_APPROVAL_SIGN":
        doc.status = "APPROVED"
        doc.save(update_fields=["status", "updated_at"])
        from apps.cdp_builder.template_sync import sync_course_template_from_approved_cdp

        tpl = sync_course_template_from_approved_cdp(doc)
        if tpl:
            _audit(
                request.user,
                "CDP_TEMPLATE_UPDATED",
                "CDPTemplate",
                tpl.id,
                after={"course_code": doc.course_code, "source": "APPROVED_CDP"},
            )
        wf.status = "COMPLETED"
        wf.save(update_fields=["status"])
        payload = get_approved_payload_for_doc(doc)
        json_bytes = json.dumps(payload, indent=2).encode("utf-8")
        approved_file = ContentFile(json_bytes, name=f"cdp-{doc.course_code}-approved.json")
        approved_artifact = Artifact.objects.create(
            artifact_type="CDP_APPROVED_JSON",
            workflow=wf,
            uploaded_by=request.user,
            file=approved_file,
            original_name=approved_file.name,
            metadata={"cdp_document_id": doc.id},
        )
        _audit(request.user, "CDP_APPROVED", "CDPDocument", doc.id)
        _audit(request.user, "ARTIFACT_UPLOADED", "Artifact", approved_artifact.id, after={"artifact_type": "CDP_APPROVED_JSON"})
        # COURSE-WORKSPACE-H2C-A-E: sync Lecturers/Instructors from approved CDP participants.
        try:
            from apps.course_workspace.cdp_participant_sync import (
                sync_course_staff_from_approved_cdp,
            )

            sync_course_staff_from_approved_cdp(doc, actor=request.user)
        except Exception:
            # Sync must not block CDP approval; failures are recoverable via manual re-sync.
            import logging

            logging.getLogger(__name__).exception(
                "CDP participant sync failed for CDPDocument id=%s", doc.id
            )
    return True, None


@login_required
def task_detail(request, task_id: int):
    task = get_object_or_404(Task, id=task_id)
    wf = task.workflow
    if (
        task.task_type == "FYP_HOU_APPROVAL"
        and getattr(settings, "FYP_ENABLE_HOU_APPROVAL", False)
        and getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False)
        and task.assigned_to_id == request.user.id
    ):
        tid = (task.payload or {}).get("fyp_template_id")
        if tid is not None:
            return redirect(reverse("final_year_projects:hou_review", kwargs={"pk": int(tid)}))
    if (
        task.task_type == "FYP_SUPERVISOR_PROPOSALS"
        and getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False)
        and task.assigned_to_id == request.user.id
    ):
        aid = (task.payload or {}).get("fyp_supervisor_assignment_id")
        if aid is not None:
            return redirect(
                reverse("final_year_projects:supervisor_proposals", kwargs={"assignment_id": int(aid)})
            )
    if (
        task.task_type == "FYP_PANEL_REVIEW_PROPOSAL"
        and getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False)
        and getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False)
        and task.assigned_to_id == request.user.id
    ):
        pid = (task.payload or {}).get("fyp_proposal_id")
        if pid is not None:
            return redirect(reverse("final_year_projects:panel_review", kwargs={"pk": int(pid)}))
    if (
        task.task_type == "FYP_SUPERVISOR_PROPOSAL_REVISION"
        and getattr(settings, "FYP_ENABLE_SUPERVISOR_PROPOSALS", False)
        and task.assigned_to_id == request.user.id
    ):
        panel = getattr(settings, "FYP_ENABLE_PANEL_REVIEW", False)
        ai_coord = getattr(settings, "FYP_ENABLE_AI_PROPOSAL_REVIEW", False) and getattr(
            settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False
        )
        if panel or ai_coord:
            pid = (task.payload or {}).get("fyp_proposal_id")
            if pid is not None:
                return redirect(reverse("final_year_projects:proposal_revision", kwargs={"pk": int(pid)}))
    if (
        task.task_type == "FYP_COORDINATOR_PROPOSAL_DECISION"
        and getattr(settings, "FYP_ENABLE_COORDINATOR_PROPOSAL_REVIEW", False)
        and task.assigned_to_id == request.user.id
    ):
        payload = task.payload or {}
        pid = payload.get("fyp_proposal_id")
        tid = payload.get("fyp_template_id")
        cid = payload.get("fyp_cycle_id")
        if pid is not None and tid is not None and cid is not None:
            return redirect(
                reverse(
                    "final_year_projects:specialization_proposal_detail",
                    kwargs={"cycle_pk": int(cid), "template_pk": int(tid), "proposal_pk": int(pid)},
                )
            )
    if (
        task.task_type == "FYP_INTERIM_PRESENTATION_MARKS_ENTRY"
        and getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False)
        and task.assigned_to_id == request.user.id
    ):
        sid = (task.payload or {}).get("fyp_interim_submission_id")
        if sid is not None:
            return redirect(
                reverse(
                    "final_year_projects:interim_submission_edit",
                    kwargs={"submission_pk": int(sid)},
                )
            )
    if (
        task.task_type == "FYP_FINAL_PRESENTATION_MARKS_ENTRY"
        and getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False)
        and task.assigned_to_id == request.user.id
    ):
        sid = (task.payload or {}).get("fyp_final_submission_id")
        if sid is not None:
            return redirect(
                reverse(
                    "final_year_projects:final_submission_edit",
                    kwargs={"submission_pk": int(sid)},
                )
            )
    if (
        task.task_type == "FYP_REPORT_REVIEW_REVIEWER_1"
        and getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False)
        and task.assigned_to_id == request.user.id
    ):
        wid = (task.payload or {}).get("fyp_workspace_id")
        if wid is not None:
            return redirect(
                reverse(
                    "final_year_projects:report_review_reviewer_1",
                    kwargs={"workspace_pk": int(wid)},
                )
            )
    if (
        task.task_type == "FYP_REPORT_REVIEW_REVIEWER_2"
        and getattr(settings, "FYP_ENABLE_STUDENT_ASSIGNMENT", False)
        and task.assigned_to_id == request.user.id
    ):
        wid = (task.payload or {}).get("fyp_workspace_id")
        if wid is not None:
            return redirect(
                reverse(
                    "final_year_projects:report_review_reviewer_2",
                    kwargs={"workspace_pk": int(wid)},
                )
            )
    if task.task_type == "FINAL_RESULTS_LAB_ENTRY" and hasattr(task, "final_results_lab_entry_request"):
        return redirect(reverse("final_results_lab_entry_task", kwargs={"task_id": task.id}))
    # Exam moderation PC review: send assignee straight to the exam moderation review page
    if task.task_type == "EXAM_MODERATION_PC_REVIEW" and task.assigned_to_id == request.user.id:
        from apps.exam_moderation.models import ExamModerationRequest
        req = ExamModerationRequest.objects.filter(workflow=wf).first()
        if req:
            return redirect(reverse("exam_moderation_review", kwargs={"pk": req.pk}))
    # Exam moderation moderator task: send assignee to the moderator view
    if task.task_type == "EXAM_MODERATION_MODERATOR_REVIEW" and task.assigned_to_id == request.user.id:
        from apps.exam_moderation.models import ExamModerationRequest
        req = ExamModerationRequest.objects.filter(workflow=wf).first()
        if req:
            return redirect(reverse("exam_moderation_moderator_view", kwargs={"pk": req.pk}))
    if task.task_type == "ADVISORY_AUDIT_ADVISOR_SIGN" and task.assigned_to_id == request.user.id:
        if (task.payload or {}).get("advisor_row_id"):
            return redirect(reverse("advising_advisory_audit_from_task", kwargs={"task_id": task.id}))
    if task.task_type == "EJADA_STAFF_CONFIRM" and task.assigned_to_id == request.user.id:
        plan_id = (task.payload or {}).get("staff_plan_id")
        if plan_id is not None:
            return redirect(reverse("ejada:staff_plan_detail", kwargs={"plan_id": int(plan_id)}))
    if task.task_type == "EJADA_KR_REVIEW" and task.assigned_to_id == request.user.id:
        payload = task.payload or {}
        plan_id = payload.get("staff_plan_id")
        kr_id = payload.get("key_result_id")
        if plan_id is not None:
            url = reverse("ejada:reviewer_staff_plan", kwargs={"plan_id": int(plan_id)})
            if kr_id is not None:
                url = f"{url}?kr={int(kr_id)}"
            return redirect(url)
        if kr_id is not None:
            return redirect(reverse("ejada:reviewer_detail", kwargs={"kr_id": int(kr_id)}))
    if task.task_type == "EJADA_HOU_STAFF_APPROVAL" and task.assigned_to_id == request.user.id:
        plan_id = (task.payload or {}).get("staff_plan_id")
        if plan_id is not None:
            return redirect(reverse("ejada:hou_staff_plan_review", kwargs={"plan_id": int(plan_id)}))
    if getattr(request.user, "is_superuser", False) and task.task_type == "ADVISORY_AUDIT_ADVISOR_SIGN":
        if (task.payload or {}).get("advisor_row_id"):
            return redirect(reverse("advising_advisory_audit_from_task", kwargs={"task_id": task.id}))
    if task.task_type in ("COURSE_AUDIT_PC_REVIEW_SIGN", "COURSE_AUDIT_CC_REVIEW_SIGN") and task.assigned_to_id == request.user.id:
        if (task.payload or {}).get("course_audit_request_id"):
            return redirect(reverse("course_audit_from_task", kwargs={"task_id": task.id}))
    artifacts = wf.artifacts.all()
    upload_form = ArtifactUploadForm()
    is_cdp_signoff = _is_cdp_signoff_task(task)

    if request.method == "POST":
        if (
            request.POST.get("action") == "assign_deputy_pc"
            and task.task_type == "CDP_APPROVAL_SIGN"
        ):
            cdp_doc_id = (task.payload or {}).get("cdp_document_id")
            cdp_doc = CDPDocument.objects.filter(pk=cdp_doc_id).first() if cdp_doc_id else None
            if not cdp_doc or not user_can_delegate_cdp_pc_approval(
                request.user, cdp_doc, task=task
            ):
                raise PermissionDenied(
                    "Only the assigned Program Coordinator may delegate this approval."
                )
            uid = (request.POST.get("deputy_pc_user") or "").strip()
            if not uid:
                messages.error(request, "Select a Deputy Program Coordinator.")
            elif not deputy_pc_candidates_for_cdp(request.user, cdp_doc).filter(
                pk=int(uid)
            ).exists():
                messages.error(
                    request,
                    "Select a Deputy Program Coordinator from the scoped list for this branch.",
                )
            else:
                try:
                    reassign_cdp_pc_approval_to_deputy(
                        cdp_doc, request.user, int(uid), task=task
                    )
                    messages.success(
                        request,
                        "Deputy Program Coordinator assigned for this approval.",
                    )
                except ValueError as e:
                    messages.error(request, str(e))
            return redirect("task_detail", task_id=task.id)
        # PC rejection for CDP approval task
        if task.task_type == "CDP_APPROVAL_SIGN" and task.assigned_to_id == request.user.id and request.POST.get("reject"):
            reasons = (request.POST.get("rejection_reasons") or "").strip()
            if reasons:
                task.status = "REJECTED"
                task.completed_at = timezone.now()
                if not task.payload:
                    task.payload = {}
                task.payload["rejection_reasons"] = reasons
                task.save(update_fields=["status", "completed_at", "payload"])
                _audit(request.user, "TASK_REJECTED", "Task", task.id, after={"status": "REJECTED"})
                doc = get_object_or_404(CDPDocument, id=task.payload.get("cdp_document_id"))
                doc.status = "REJECTED"
                doc.save(update_fields=["status", "updated_at"])
                _audit(request.user, "CDP_REJECTED", "CDPDocument", doc.id, after={"status": "REJECTED"})
                # After PC rejection, keep the owner's prepared-by signature but require the
                # additional prepared-by staff to sign again when the owner resends sign-off.
                doc.signoffs.filter(signoff_key__startswith="PREPARED_BY").exclude(signoff_key="PREPARED_BY_1").update(
                    status="PENDING",
                    signed_by=None,
                    signed_at=None,
                    revision_at_sign=None,
                    signature_artifact=None,
                )
                return redirect("workflow_detail", workflow_id=wf.id)
        if is_cdp_signoff and (request.FILES.get("signature_file") or request.POST.get("signature_data")):
            success, err_response = _handle_cdp_signature_submit(request, task, wf)
            if success:
                return redirect("workflow_detail", workflow_id=wf.id)
        if request.FILES.get("file"):
            form = ArtifactUploadForm(request.POST, request.FILES)
            if form.is_valid():
                uploaded_file = form.cleaned_data["file"]
                artifact = Artifact.objects.create(
                    artifact_type="TASK_UPLOAD",
                    workflow=wf,
                    uploaded_by=request.user,
                    file=uploaded_file,
                    original_name=uploaded_file.name,
                )
                _audit(
                    request.user,
                    "ARTIFACT_UPLOADED",
                    "Artifact",
                    artifact.id,
                    after={"artifact_type": artifact.artifact_type, "original_name": artifact.original_name},
                )
                if getattr(request, "htmx", False):
                    artifacts = wf.artifacts.all()
                    return render(request, "workflows/partials/artifact_list.html", {"artifacts": artifacts})
                return redirect("task_detail", task_id=task.id)
            else:
                if getattr(request, "htmx", False):
                    response = HttpResponse(status=422)
                    response["HX-Refresh"] = "true"
                    return response
                cdp_doc_id = task.payload.get("cdp_document_id") if is_cdp_signoff else None
                signature_artifact = None
                if is_cdp_signoff:
                    try:
                        from apps.cdp_builder.models import CDPSignOff
                        signoff = task.cdp_signoff
                        signature_artifact = getattr(signoff, "signature_artifact", None)
                    except (CDPSignOff.DoesNotExist, AttributeError):
                        pass
                is_cdp_approval_task = task.task_type == "CDP_APPROVAL_SIGN"
                rejection_reasons = (task.payload or {}).get("rejection_reasons", "") if task.status == "REJECTED" else ""
                err_cdp_doc = (
                    CDPDocument.objects.select_related("owner").filter(id=cdp_doc_id).first() if cdp_doc_id else None
                )
                return render(
                    request,
                    "workflows/task_detail.html",
                    {
                        "task": task,
                        "wf": wf,
                        "artifacts": artifacts,
                        "upload_form": form,
                        "is_cdp_signoff": is_cdp_signoff,
                        "is_cdp_approval_task": is_cdp_approval_task,
                        "cdp_doc_id": cdp_doc_id,
                        "signature_artifact": signature_artifact,
                        "rejection_reasons": rejection_reasons,
                        "approval_ai_job_bootstrap": _approval_ai_job_bootstrap(err_cdp_doc, request.user),
                        "creator_ai_review_prep_pending": (
                            creator_ai_review_preparation_pending(err_cdp_doc)
                            if is_cdp_approval_task and err_cdp_doc
                            else False
                        ),
                        "creator_ai_review_prep_failed": (
                            creator_ai_baseline_prep_failed(err_cdp_doc)
                            if is_cdp_approval_task and err_cdp_doc
                            else False
                        ),
                    },
                )
        elif not is_cdp_signoff and task.task_type not in (
            "COURSE_AUDIT_PC_REVIEW_SIGN",
            "COURSE_AUDIT_CC_REVIEW_SIGN",
        ):
            before = {"status": task.status}
            task.status = "DONE"
            task.completed_at = timezone.now()
            task.save(update_fields=["status", "completed_at"])
            _audit(request.user, "TASK_COMPLETED", "Task", task.id, before=before, after={"status": task.status})
            return redirect("workflow_detail", workflow_id=wf.id)

    cdp_doc_id = task.payload.get("cdp_document_id") if is_cdp_signoff else None
    signature_artifact = None
    cdp_doc = None
    cdp_owner_name = ""
    if is_cdp_signoff:
        try:
            from apps.cdp_builder.models import CDPSignOff
            signoff = task.cdp_signoff
            signature_artifact = getattr(signoff, "signature_artifact", None)
        except (CDPSignOff.DoesNotExist, AttributeError):
            pass
        if cdp_doc_id:
            cdp_doc = CDPDocument.objects.select_related("owner").filter(id=cdp_doc_id).first()
            if cdp_doc:
                cdp_owner_name = _display_name_for_user(cdp_doc.owner)
    is_cdp_approval_task = task.task_type == "CDP_APPROVAL_SIGN"
    rejection_reasons = ""
    if task.status == "REJECTED" and isinstance(task.payload, dict):
        rejection_reasons = (task.payload.get("rejection_reasons") or "").strip()
    can_delegate_cdp_pc = False
    deputy_pc_users = []
    pc_assignee_is_deputy = False
    if is_cdp_approval_task and cdp_doc:
        pc_assignee_is_deputy = pc_assignee_is_deputy_for_doc(cdp_doc)
        can_delegate_cdp_pc = user_can_delegate_cdp_pc_approval(
            request.user, cdp_doc, task=task
        )
        if can_delegate_cdp_pc:
            deputy_pc_users = list(deputy_pc_candidates_for_cdp(request.user, cdp_doc))
    return render(
        request,
        "workflows/task_detail.html",
        {
            "task": task,
            "wf": wf,
            "artifacts": artifacts,
            "upload_form": upload_form,
            "is_cdp_signoff": is_cdp_signoff,
            "is_cdp_approval_task": is_cdp_approval_task,
            "cdp_doc_id": cdp_doc_id,
            "cdp_doc": cdp_doc,
            "cdp_owner_name": cdp_owner_name,
            "signature_artifact": signature_artifact,
            "rejection_reasons": rejection_reasons,
            "approval_ai_job_bootstrap": _approval_ai_job_bootstrap(cdp_doc, request.user),
            "creator_ai_review_prep_pending": (
                creator_ai_review_preparation_pending(cdp_doc)
                if is_cdp_approval_task and cdp_doc
                else False
            ),
            "creator_ai_review_prep_failed": (
                creator_ai_baseline_prep_failed(cdp_doc)
                if is_cdp_approval_task and cdp_doc
                else False
            ),
            "can_delegate_cdp_pc": can_delegate_cdp_pc,
            "deputy_pc_users": deputy_pc_users,
            "pc_assignee_is_deputy": pc_assignee_is_deputy,
        },
    )
