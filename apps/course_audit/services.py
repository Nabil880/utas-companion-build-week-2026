"""Course Audit orchestration."""

from __future__ import annotations

import os
from typing import Optional

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models.functions import Trim
from django.utils import timezone

from apps.artifacts.models import Artifact
from apps.catalog.models import Course
from apps.cdp_builder.access import user_can_use_cdp_for_course_audit
from apps.cdp_builder.models import CDPDocument
from apps.workflows.models import Task, WorkflowInstance
from apps.workflows.audit_log import create_audit_log

from .audit_pipeline import build_corpus_from_uploads, prepare_llm_payload
from .ai_direct_review import execute_course_audit_direct_pipeline
from .cdp_bundle import build_llm_cdp_bundle
from .course_audit_form_docx import render_course_audit_form_docx
from .models import CourseAuditRequest, CourseAuditUpload
from .result_normalization import normalize_course_audit_result
from apps.accounts.pc_initiator_routing import selected_role_for_pc_stage_user, validate_pc_stage_assignee
from .ui_helpers import cc_users_for_audit

User = get_user_model()


def _audit(actor, action: str, entity_type: str, entity_id, before=None, after=None):
    create_audit_log(
        actor,
        action,
        entity_type,
        entity_id,
        before=before,
        after=after,
    )


def _template_abs_path() -> str:
    p = getattr(settings, "COURSE_AUDIT_FORM_DOCX_TEMPLATE_PATH", "") or ""
    if os.path.isabs(p):
        return p
    return os.path.join(settings.BASE_DIR, p)


def _unit_code_for_course(course: Course) -> str:
    u = (course.unit or "").upper()
    if "CAE" in u:
        return "CAE"
    if "MCE" in u:
        return "MCE"
    if "EECE" in u or "ELECTRICAL" in u:
        return "EECE"
    return ""


def get_latest_cdp_document_for_course_code(course_code: str) -> CDPDocument | None:
    """
    Find the latest CDP for a course code string — same identifier CDP Builder uses
    when you pick a course (see `load_courses()` / new CDP draft).

    Match order: exact course_code, then trim + case-insensitive, then single title
    match when the catalog course for that code has a unique CDP by title.
    """
    code = (course_code or "").strip()
    if not code:
        return None

    doc = CDPDocument.objects.filter(course_code=code).order_by("-updated_at").first()
    if doc:
        return doc

    doc = (
        CDPDocument.objects.annotate(_code_norm=Trim("course_code"))
        .filter(_code_norm__iexact=code)
        .order_by("-updated_at")
        .first()
    )
    if doc:
        return doc

    course = Course.objects.filter(code__iexact=code).first()
    if course:
        title = (course.title or "").strip()
        if title:
            matches = list(
                CDPDocument.objects.filter(course_title__iexact=title).order_by("-updated_at")[:2]
            )
            if len(matches) == 1:
                return matches[0]
    return None


def find_cdp_approved_json_artifact(doc: CDPDocument) -> Artifact | None:
    if not doc.workflow_id:
        return None
    return (
        Artifact.objects.filter(
            workflow_id=doc.workflow_id,
            artifact_type="CDP_APPROVED_JSON",
        )
        .order_by("-id")
        .first()
    )


@transaction.atomic
def create_course_audit_request(*, user, cdp_document_id: int) -> CourseAuditRequest:
    """
    Start a course audit from one approved CDP owned by the requesting user.
    """
    doc = CDPDocument.objects.filter(pk=cdp_document_id, status="APPROVED").first()
    if not doc or not user_can_use_cdp_for_course_audit(user, doc):
        raise ValueError("Select one of your approved CDPs.")
    if not (doc.branch or "").strip():
        raise ValueError(
            "This approved CDP does not have a branch. Please ask an administrator "
            "to update the CDP before starting Course Audit."
        )
    code = (doc.course_code or "").strip()
    course = Course.objects.filter(code__iexact=code).first()
    if not course:
        raise ValueError(
            f"No catalog course matches «{code}». If your approved CDP code is correct, "
            "ask an administrator to add the course to the catalog."
        )
    if CourseAuditRequest.objects.filter(
        cdp_document=doc,
        created_by=user,
        is_deleted=False,
    ).exists():
        raise ValueError("A Course Audit already exists for this approved CDP.")

    json_art = find_cdp_approved_json_artifact(doc)

    wf = WorkflowInstance.objects.create(
        workflow_type="COURSE_AUDIT",
        status="IN_PROGRESS",
        context={
            "course_code": course.code,
            "semester": doc.semester,
            "academic_year": doc.academic_year,
            "cdp_document_id": doc.id,
        },
        created_by=user,
    )

    pl = prepare_llm_payload(build_llm_cdp_bundle(doc), [], None, None, None)
    truth = pl.get("cdp_snapshot") or {}

    req = CourseAuditRequest.objects.create(
        workflow=wf,
        course=course,
        cdp_document=doc,
        branch=(doc.branch or "").strip(),
        cdp_approved_json_artifact=json_art,
        created_by=user,
        status="DRAFT",
        audit_truth_snapshot_json=truth,
        audit_input_snapshot_json={},
    )
    audit_after = {
        "course": course.code,
        "cdp_document_id": doc.id,
        "branch": (doc.branch or "").strip(),
    }
    _audit(user, "COURSE_AUDIT_CREATED", "CourseAuditRequest", req.id, after=audit_after)
    return req


def load_upload_corpora(req: CourseAuditRequest):
    theory_cur: list[tuple[str, bytes]] = []
    theory_prev: list[tuple[str, bytes]] = []
    lab_cur: list[tuple[str, bytes]] = []
    lab_prev: list[tuple[str, bytes]] = []

    for u in req.uploads.select_related("artifact").order_by("id"):
        art = u.artifact
        if not art.file:
            continue
        art.file.open("rb")
        try:
            data = art.file.read()
        finally:
            art.file.close()
        name = art.original_name or os.path.basename(art.file.name)
        tup = (name, data)
        if u.bucket == "THEORY_CURRENT":
            theory_cur.append(tup)
        elif u.bucket == "THEORY_PREVIOUS":
            theory_prev.append(tup)
        elif u.bucket == "LAB_CURRENT":
            lab_cur.append(tup)
        elif u.bucket == "LAB_PREVIOUS":
            lab_prev.append(tup)

    c0 = build_corpus_from_uploads(theory_cur)
    c_prev = build_corpus_from_uploads(theory_prev) if theory_prev else None
    c_lab = build_corpus_from_uploads(lab_cur) if lab_cur else None
    c_lab_prev = build_corpus_from_uploads(lab_prev) if lab_prev else None
    return c0, c_prev, c_lab, c_lab_prev


class ValueUploadError(ValueError):
    pass


def validate_course_audit_ai_preconditions(req: CourseAuditRequest) -> None:
    """Raise ``ValueError`` / ``ValueUploadError`` when AI audit cannot run."""
    if not req.cdp_document_id:
        raise ValueError("No CDP document linked.")
    c0, c_prev, c_lab, c_lab_prev = load_upload_corpora(req)
    if not c0 and not c_lab:
        raise ValueUploadError(
            "Upload at least one current theory or lab handout before running the AI audit."
        )


def execute_course_audit_ai_pipeline(
    req: CourseAuditRequest,
    user,
    *,
    correlation_id: str = "",
    call_json=None,
) -> dict:
    """
    Run Course Audit AI via OpenAI direct source-rich review (CA-AI-3A).

    Used by the Celery task (Phase CA-AI-1); callers must not hold DB locks across this call.

    Returns the bundle stored on ``CourseAuditAIJob.pipeline_outputs_json``.
    """
    validate_course_audit_ai_preconditions(req)
    doc = req.cdp_document
    bundle = build_llm_cdp_bundle(doc)
    c0, c_prev, c_lab, c_lab_prev = load_upload_corpora(req)

    payload = prepare_llm_payload(bundle, c0, c_prev, c_lab, c_lab_prev)

    legacy_result, pipeline_bundle, model_used = execute_course_audit_direct_pipeline(
        req,
        user,
        correlation_id=correlation_id or "",
        call_json=call_json,
    )

    normalized = normalize_course_audit_result(legacy_result)
    req.audit_result_json = normalized
    # Seed reviewer override maps from AI output (manual edits stored separately).
    req.pc_review_override_json = {
        str((row or {}).get("criterion") or "").strip(): {
            "criterion": str((row or {}).get("criterion") or "").strip(),
            "rating": str((row or {}).get("rating") or "").strip(),
            "remarks": str((row or {}).get("remarks") or "").strip(),
            "evidence": str((row or {}).get("evidence") or "").strip(),
        }
        for row in (normalized.get("pc_review") or [])
        if str((row or {}).get("criterion") or "").strip()
    }
    req.cc_review_override_json = {
        str((row or {}).get("criterion") or "").strip(): {
            "criterion": str((row or {}).get("criterion") or "").strip(),
            "yes_no": str((row or {}).get("yes_no") or "").strip(),
            "remarks": str((row or {}).get("remarks") or "").strip(),
            "evidence": str((row or {}).get("evidence") or "").strip(),
        }
        for row in (normalized.get("cc_review") or [])
        if str((row or {}).get("criterion") or "").strip()
    }
    req.audit_truth_snapshot_json = payload.get("cdp_snapshot") or {}
    req.audit_input_snapshot_json = {
        "handout_counts": {
            "theory_current": len(c0),
            "theory_previous": len(c_prev or []),
            "lab_current": len(c_lab or []),
            "lab_previous": len(c_lab_prev or []),
        }
    }
    req.ai_model = model_used or ""
    req.ai_provider = "openai"
    req.ai_ran_at = timezone.now()
    req.ai_ran_by = user
    req.ai_error = ""
    req.status = "AI_AUDITED"
    req.save()
    _audit(user, "COURSE_AUDIT_AI_RAN", "CourseAuditRequest", req.id)
    return pipeline_bundle


def run_ai_audit(req: CourseAuditRequest, user) -> CourseAuditRequest:
    """Back-compat synchronous entrypoint (prefer Celery task for HTTP)."""
    execute_course_audit_ai_pipeline(req, user)
    return req


def effective_audit_result_json(req: CourseAuditRequest) -> dict:
    """
    Merge AI output with manual reviewer overrides for display and DOCX export.
    Original AI output remains in ``audit_result_json``.
    """
    base = normalize_course_audit_result(req.audit_result_json or {})
    pc_map = dict(req.pc_review_override_json or {})
    cc_map = dict(req.cc_review_override_json or {})

    out = dict(base)
    pc_rows = []
    for row in (base.get("pc_review") or []):
        crit = str((row or {}).get("criterion") or "").strip()
        merged = dict(row or {})
        if crit and crit in pc_map:
            merged.update({k: v for k, v in (pc_map.get(crit) or {}).items() if k in {"rating", "remarks", "evidence"}})
        pc_rows.append(merged)
    cc_rows = []
    for row in (base.get("cc_review") or []):
        crit = str((row or {}).get("criterion") or "").strip()
        merged = dict(row or {})
        if crit and crit in cc_map:
            merged.update({k: v for k, v in (cc_map.get(crit) or {}).items() if k in {"yes_no", "remarks", "evidence"}})
        cc_rows.append(merged)
    out["pc_review"] = pc_rows
    out["cc_review"] = cc_rows
    return out


@transaction.atomic
def attach_upload(req: CourseAuditRequest, user, bucket: str, uploaded_file) -> CourseAuditUpload:
    if bucket not in dict(CourseAuditUpload.BUCKET_CHOICES):
        raise ValueError("Invalid bucket.")
    art = Artifact.objects.create(
        artifact_type="COURSE_AUDIT_HANDOUT",
        workflow=req.workflow,
        uploaded_by=user,
        file=uploaded_file,
        original_name=getattr(uploaded_file, "name", "") or "",
        metadata={"course_audit_request_id": req.id, "bucket": bucket},
    )
    CourseAuditUpload.objects.filter(request=req, bucket=bucket).delete()
    row = CourseAuditUpload.objects.create(
        request=req,
        bucket=bucket,
        artifact=art,
        uploaded_by=user,
    )
    _audit(user, "COURSE_AUDIT_UPLOAD", "CourseAuditUpload", row.id, after={"bucket": bucket})
    if req.status == "DRAFT":
        req.status = "IN_PROGRESS"
        req.save(update_fields=["status", "updated_at"])
    return row


def _display_name(u) -> str:
    if not u:
        return ""
    sp = getattr(u, "staff_profile", None)
    if sp and getattr(sp, "name", None):
        return (sp.name or "").strip()
    return (u.get_full_name() or u.username or "").strip()


@transaction.atomic
def record_owner_signature(req: CourseAuditRequest, user, file_obj) -> CourseAuditRequest:
    art = Artifact.objects.create(
        artifact_type="COURSE_AUDIT_LECTURER_SIGNATURE",
        workflow=req.workflow,
        uploaded_by=user,
        file=file_obj,
        original_name=getattr(file_obj, "name", "signature.png"),
    )
    req.lecturer_signature_artifact = art
    req.lecturer_signed_by = user
    req.lecturer_signed_at = timezone.now()
    req.status = "OWNER_SIGNED"
    req.save(update_fields=["lecturer_signature_artifact", "lecturer_signed_by", "lecturer_signed_at", "status", "updated_at"])
    _audit(user, "COURSE_AUDIT_OWNER_SIGNED", "CourseAuditRequest", req.id)
    return req


@transaction.atomic
def send_to_pc(req: CourseAuditRequest, user, pc_user_id: int) -> CourseAuditRequest:
    from apps.course_audit.ui_helpers import pc_stage_submit_error_for_audit

    submit_err = pc_stage_submit_error_for_audit(req, user, pc_user_id)
    if submit_err:
        raise ValueError(submit_err)
    pc_user = validate_pc_stage_assignee(req, user, pc_user_id)
    if not pc_user:
        raise ValueError(
            "Select a Program Coordinator from the scoped list for this branch."
        )
    req.pc_assigned_to = pc_user
    req.status = "SENT_TO_PC"
    req.save()

    Task.objects.filter(
        workflow=req.workflow,
        task_type="COURSE_AUDIT_PC_REVIEW_SIGN",
        status="TODO",
    ).update(status="DONE", completed_at=timezone.now())

    t = Task.objects.create(
        workflow=req.workflow,
        task_type="COURSE_AUDIT_PC_REVIEW_SIGN",
        title=f"Course Audit PC review: {req.course.code}",
        status="TODO",
        assigned_to=pc_user,
        payload={"course_audit_request_id": req.id},
    )
    _audit(
        user,
        "COURSE_AUDIT_SENT_PC",
        "CourseAuditRequest",
        req.id,
        after={
            "task_id": t.id,
            "course_audit_request_id": req.id,
            "selected_user_id": pc_user.id,
            "selected_role": selected_role_for_pc_stage_user(pc_user),
            "pc_assigned_to_id": pc_user.pk,
            "branch": req.audit_delivery_branch_for_scoping(),
            "unit": (getattr(req.course, "unit", None) or "").strip(),
            "course_code": req.course.code,
        },
    )
    return req


@transaction.atomic
def reassign_pc_review_to_deputy(
    req: CourseAuditRequest,
    user,
    deputy_user_id: int,
) -> CourseAuditRequest:
    from apps.accounts.approval_candidates import (
        TARGET_ROLE_DEPUTY_PC,
        candidate_staff_for_workflow_selection,
    )

    candidates = candidate_staff_for_workflow_selection(
        user,
        "course_audit",
        req,
        TARGET_ROLE_DEPUTY_PC,
    )
    deputy_user = candidates.filter(pk=deputy_user_id).first()
    if not deputy_user:
        raise ValueError(
            "Select a Deputy Program Coordinator from the scoped list for this branch."
        )
    previous_assignee_id = req.pc_assigned_to_id
    req.pc_assigned_to = deputy_user
    req.save(update_fields=["pc_assigned_to", "updated_at"])

    Task.objects.filter(
        workflow=req.workflow,
        task_type="COURSE_AUDIT_PC_REVIEW_SIGN",
        status="TODO",
    ).update(assigned_to=deputy_user)

    _audit(
        user,
        "COURSE_AUDIT_PC_APPROVER_REASSIGNED",
        "CourseAuditRequest",
        req.id,
        before={"assignee_id": previous_assignee_id},
        after={
            "selected_user_id": deputy_user.id,
            "selected_role": "DEPUTY_PC",
            "branch": req.audit_delivery_branch_for_scoping(),
        },
    )
    return req


@transaction.atomic
def record_pc_signature(req: CourseAuditRequest, user, file_obj) -> CourseAuditRequest:
    art = Artifact.objects.create(
        artifact_type="COURSE_AUDIT_PC_SIGNATURE",
        workflow=req.workflow,
        uploaded_by=user,
        file=file_obj,
        original_name=getattr(file_obj, "name", "signature.png"),
    )
    req.pc_signature_artifact = art
    req.pc_signed_by = user
    req.pc_signed_at = timezone.now()
    req.status = "PC_SIGNED"
    req.save()

    Task.objects.filter(
        workflow=req.workflow,
        task_type="COURSE_AUDIT_PC_REVIEW_SIGN",
        assigned_to=user,
        status="TODO",
    ).update(status="DONE", completed_at=timezone.now())

    _audit(user, "COURSE_AUDIT_PC_SIGNED", "CourseAuditRequest", req.id)
    return req


@transaction.atomic
def send_to_cc(req: CourseAuditRequest, user, cc_user_id: int) -> CourseAuditRequest:
    cc_user = User.objects.get(pk=cc_user_id)
    if not cc_users_for_audit(req).filter(pk=cc_user.pk).exists():
        raise ValueError("Select a Curriculum Committee member.")
    req.cc_assigned_to = cc_user
    req.status = "SENT_TO_CC"
    req.save()

    Task.objects.filter(
        workflow=req.workflow,
        task_type="COURSE_AUDIT_CC_REVIEW_SIGN",
        status="TODO",
    ).update(status="DONE", completed_at=timezone.now())

    t = Task.objects.create(
        workflow=req.workflow,
        task_type="COURSE_AUDIT_CC_REVIEW_SIGN",
        title=f"Course Audit CC review: {req.course.code}",
        status="TODO",
        assigned_to=cc_user,
        payload={"course_audit_request_id": req.id},
    )
    _audit(user, "COURSE_AUDIT_SENT_CC", "CourseAuditRequest", req.id, after={"task_id": t.id})
    return req


@transaction.atomic
def record_cc_signature(req: CourseAuditRequest, user, file_obj) -> CourseAuditRequest:
    art = Artifact.objects.create(
        artifact_type="COURSE_AUDIT_CC_SIGNATURE",
        workflow=req.workflow,
        uploaded_by=user,
        file=file_obj,
        original_name=getattr(file_obj, "name", "signature.png"),
    )
    req.cc_signature_artifact = art
    req.cc_signed_by = user
    req.cc_signed_at = timezone.now()
    req.status = "COMPLETED"
    req.save()

    Task.objects.filter(
        workflow=req.workflow,
        task_type="COURSE_AUDIT_CC_REVIEW_SIGN",
        assigned_to=user,
        status="TODO",
    ).update(status="DONE", completed_at=timezone.now())

    wf = req.workflow
    wf.status = "COMPLETED"
    wf.save(update_fields=["status", "updated_at"])

    _audit(user, "COURSE_AUDIT_CC_SIGNED", "CourseAuditRequest", req.id)
    return req


def _artifact_signature_bytes(artifact) -> Optional[bytes]:
    if not artifact or not getattr(artifact, "file", None):
        return None
    f = artifact.file
    f.open("rb")
    try:
        return f.read()
    finally:
        f.close()


def generate_course_audit_form_docx_bytes(req: CourseAuditRequest) -> bytes:
    audit_json = effective_audit_result_json(req)
    snap = req.audit_truth_snapshot_json or {}
    if not audit_json:
        raise ValueError("Run the AI audit first.")

    req = CourseAuditRequest.objects.select_related(
        "course",
        "pc_signature_artifact",
        "cc_signature_artifact",
        "lecturer_signature_artifact",
        "created_by",
        "pc_signed_by",
        "cc_signed_by",
    ).get(pk=req.pk)

    course = req.course
    tpl = _template_abs_path()
    unit = _unit_code_for_course(course)
    spec = (course.specialization or "").strip()

    pc_name = _display_name(req.pc_signed_by)
    cc_name = _display_name(req.cc_signed_by)
    lec_name = _display_name(req.created_by)

    raw = render_course_audit_form_docx(
        tpl,
        audit_json,
        snap,
        specialization=spec,
        unit=unit,
        pc_name_sign=pc_name,
        cc_member_name_sign=cc_name,
        lecturer_name_override=lec_name,
        pc_sig_bytes=_artifact_signature_bytes(req.pc_signature_artifact),
        cc_sig_bytes=_artifact_signature_bytes(req.cc_signature_artifact),
        lecturer_sig_bytes=_artifact_signature_bytes(req.lecturer_signature_artifact),
    )

    name = f"course_audit_{course.code}_{req.id}.docx"
    art = Artifact.objects.create(
        artifact_type="COURSE_AUDIT_FORM_DOCX",
        workflow=req.workflow,
        uploaded_by=req.created_by,
        file=ContentFile(raw, name=name),
        original_name=name,
        metadata={"course_audit_request_id": req.id},
    )
    req.course_audit_form_docx_artifact = art
    req.save(update_fields=["course_audit_form_docx_artifact", "updated_at"])
    return raw
