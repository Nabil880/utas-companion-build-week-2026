import base64
import copy
import json
import re
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.base import ContentFile
from django.http import Http404, HttpResponse, HttpResponseForbidden, HttpResponseGone
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_GET, require_POST

from apps.catalog.models import Course
from apps.artifacts.models import Artifact
from apps.workflows.models import WorkflowInstance, Task
from apps.workflows.audit_log import create_audit_log
from apps.cdp_builder.access import user_can_use_cdp_for_exam_moderation
from apps.cdp_builder.extract_cdp_from_docx import extract_cdp_from_docx
from apps.cdp_builder.cdp_data import default_cdp_data, merge_data_with_doc
from apps.cdp_builder.course_roster import load_courses
from apps.cdp_builder.models import CDPDocument, CDPTemplate
from apps.accounts.models import StaffProfile
from apps.accounts.role_resolution import user_effective_role_in
from apps.dashboard.audit_scope import get_allowed_course_codes_for_user

from .exam_moderation_pc_approval import (
    build_pc_delegation_review_context,
    reassign_exam_pc_review_to_deputy,
)
from .pc_resolution import (
    exam_moderation_pc_resolution_blocked_message,
    pc_resolution_audit_role,
    resolve_program_coordinator_for_exam_moderation,
    sync_program_coordinator_for_request,
)
from .models import (
    ExamModerationRequest,
    ExamModerationCLO,
    ExamModerationMappingRow,
    ExamModerationModeratorRemark,
    ExamModerationCourseModeratorAssignment,
    SecureExamPaper,
    SecureExamPaperAccessGrant,
)
from .forms import (
    ExamModerationCreateForm,
    ExamModerationEditorForm,
    ExamPaperUploadForm,
    ExamPaperVersion2UploadForm,
    SupportingDocumentsUploadForm,
)
from .moderation_form_docx import generate_moderation_form_docx_bytes
from .tos_docx import generate_tos_docx_bytes
from .exam_paper_pdf import stamp_exam_paper_initials
from .history_pdf import build_moderation_history_pdf_bytes, moderation_history_pdf_data_rows
from .moderation_form_header import (
    build_moderation_form_header_context,
    creator_branch_display,
)
from .step5_moderator import (
    MODERATION_FORM_CHECKLIST_KEYS,
    build_step5_moderator_template_context,
    parse_checklist_from_post,
)
from . import step5_pc
from .step5_pc import (
    MODERATION_FORM_PC_CHECKLIST_KEYS,
    build_step5_pc_template_context,
    parse_pc_checklist_from_post,
)
from .services import (
    CloInput,
    MappingRowInput,
    calculate_course_outcomes,
    calculate_lots_hots_targets,
    calculate_mapping_matrix_cognitive_summary,
    calculate_mapping_matrix_clo_summary,
    build_tos_preview,
)
from .paper_access import (
    is_encrypted_submission_file,
    read_exam_paper_plain_bytes_approved,
    has_key_answers,
    revoke_access_grants_for_request,
    get_active_secure_paper,
    exam_paper_version_from_kind,
    user_may_access_secure_submission_files,
)
from .package_secret import (
    build_submit_to_moderator_gate_context,
    generate_package_secret,
    has_active_secure_uploads,
    package_key_required_for_submit,
    package_secret_audit_payload,
    rotate_package_secret,
    reviewer_role_for_unlock,
    submit_post_includes_new_uploads,
    submit_to_moderator_blocked_reason,
    user_may_package_unlock,
    uses_shared_package_secret,
)
from .view_helpers_secure import (
    build_package_secret_ui_context,
    clear_legacy_paper_unlock_session,
    clear_package_unlock_session,
    enrich_submission_files_review_context,
    exam_paper_submission_links,
    exam_paper_unlock_view,
    flash_consolidated_secure_upload_message,
    has_exam_paper_v1,
    has_exam_paper_v2,
    is_package_unlocked,
    package_unlock_view,
    process_edit_secure_uploads_from_post,
    process_encrypted_exam_upload,
    read_submission_exam_bytes,
    secure_paper_ui_fields,
    stash_one_time_package_secret,
    submission_file_audit_payload,
)
from .secure_papers import SecurePaperAccessError
from .workflow_status import build_pc_review_banner_context, status_is_pc_package_review

def _audit(user, action, entity_type, entity_id, before=None, after=None):
    create_audit_log(
        user,
        action,
        entity_type,
        entity_id,
        before=before,
        after=after,
    )


def _moderator_exam_paper_ui_context(req: ExamModerationRequest, moderator_user) -> dict:
    """Template context for moderator exam paper section."""
    ctx = secure_paper_ui_fields(req, version=1)
    if ctx.get("secure_encrypted"):
        ctx["unlock_url"] = reverse(
            "exam_moderation_exam_paper_unlock",
            args=[req.pk, "exam_paper_v1"],
        )
    return ctx


def _complete_open_moderator_review_tasks(req: ExamModerationRequest) -> int:
    if not req.workflow_id or not req.moderator_id:
        return 0
    now = timezone.now()
    return Task.objects.filter(
        workflow_id=req.workflow_id,
        task_type="EXAM_MODERATION_MODERATOR_REVIEW",
        assigned_to_id=req.moderator_id,
        status="TODO",
    ).update(status="DONE", completed_at=now)


def _create_moderator_review_task(req: ExamModerationRequest) -> Task | None:
    if not req.workflow_id or not req.moderator_id:
        return None
    return Task.objects.create(
        workflow=req.workflow,
        task_type="EXAM_MODERATION_MODERATOR_REVIEW",
        title=f"Exam Moderation Mapping Matrix · {req.course_code}",
        assigned_to_id=req.moderator_id,
    )


def _ensure_pc_review_task(req: ExamModerationRequest) -> None:
    sync_program_coordinator_for_request(req)
    if not req.workflow_id:
        wf = WorkflowInstance.objects.create(
            workflow_type="EXAM_MODERATION",
            status="IN_PROGRESS",
            context={"course_code": req.course_code, "template_used_for": req.template_used_for},
            created_by=req.owner,
        )
        req.workflow = wf
        req.save(update_fields=["workflow"])
    existing = Task.objects.filter(
        workflow_id=req.workflow_id,
        task_type="EXAM_MODERATION_PC_REVIEW",
    ).first()
    if existing:
        Task.objects.filter(pk=existing.pk).update(
            status="TODO",
            completed_at=None,
            assigned_to_id=req.program_coordinator_id,
        )
    elif req.program_coordinator_id:
        Task.objects.create(
            workflow=req.workflow,
            task_type="EXAM_MODERATION_PC_REVIEW",
            title=f"Exam Moderation Review · {req.course_code}",
            assigned_to_id=req.program_coordinator_id,
        )


def _pc_exam_paper_ui_context(req: ExamModerationRequest, pc_user) -> dict:
    """Template context for Program Coordinator exam paper section."""
    ctx = secure_paper_ui_fields(req, version=1)
    if ctx.get("secure_encrypted"):
        ctx["unlock_url"] = reverse(
            "exam_moderation_exam_paper_unlock",
            args=[req.pk, "exam_paper_v1"],
        )
    return ctx


def _user_is_program_coordinator(user) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    return user_effective_role_in(user, "PROGRAM_COORDINATOR")


def _user_can_view_moderation_history(user) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    return user_effective_role_in(user, "PROGRAM_COORDINATOR", "HOU", "HOD")


def _moderation_history_scope_qs(user):
    qs = ExamModerationRequest.objects.filter(status="MODERATION_APPROVED").select_related(
        "created_by",
        "owner",
        "program_coordinator",
        "moderator",
    )
    if user.is_superuser:
        return qs
    allowed_codes = get_allowed_course_codes_for_user(user)
    if not allowed_codes:
        return qs.none()
    return qs.filter(course_code__in=allowed_codes)


def moderation_history_filtered_queryset(user, get) -> tuple:
    """
    Queryset and filter dict shared by the HTML history page and PDF export.
    GET keys: academic_year, semester, exam_type, course_q.
    """
    qs = _moderation_history_scope_qs(user)
    filters = {
        "academic_year": (get.get("academic_year") or "").strip(),
        "semester": (get.get("semester") or "").strip(),
        "exam_type": (get.get("exam_type") or "").strip().upper(),
        "course_q": (get.get("course_q") or "").strip(),
    }
    if filters["academic_year"]:
        qs = qs.filter(academic_year=filters["academic_year"])
    if filters["semester"]:
        qs = qs.filter(semester=filters["semester"])
    if filters["exam_type"] in {"MID", "FINAL"}:
        qs = qs.filter(template_used_for=filters["exam_type"])
    if filters["course_q"]:
        qs = qs.filter(course_code__icontains=filters["course_q"])
    qs = qs.order_by("-academic_year", "-semester", "course_code", "template_used_for")
    return qs, filters


def _resolve_course_assignment_moderator(req: ExamModerationRequest):
    """
    If a request has no moderator yet, try to resolve it from the per-course assignment.
    This is important for drafts created before the PC assigned moderators.
    """
    if req.moderator_id:
        return req.moderator
    course = req.source_course
    if not course and (req.course_code or "").strip():
        course = Course.objects.filter(code=(req.course_code or "").strip()).first()
    if not course:
        return None
    assignment = (
        ExamModerationCourseModeratorAssignment.objects.select_related("moderator")
        .filter(course=course)
        .first()
    )
    return assignment.moderator if assignment else None


def _default_academic_year():
    """e.g. 2025-26 from current date."""
    y = date.today().year
    return f"{y}-{str(y + 1)[-2:]}"


def _default_semester_digit() -> str:
    """
    Semester digit used across the app:
    - 1 for Sep–Jan (Autumn)
    - 2 for Feb–Jun (Spring)
    - 3 for Jul–Aug (Summer)
    """
    m = timezone.localdate().month
    if m in (9, 10, 11, 12, 1):
        return "1"
    if m in (2, 3, 4, 5, 6):
        return "2"
    return "3"


_CREATION_DATE_SEMESTER_RX = re.compile(r"^\d{2}\s+[A-Za-z]{3}\s+\d{4}$")


def _normalize_semester_value(value: str) -> str:
    """
    `CDPDocument.semester` has historically been stored as a creation date string
    (e.g. '30 Mar 2026') until a user edits it.
    Exam moderation expects a real semester value (digit/term), so treat creation-date
    strings as "unknown" and fall back to calendar-derived semester.
    """
    s = (value or "").strip()
    if not s:
        return ""
    if _CREATION_DATE_SEMESTER_RX.match(s):
        return ""
    return s


def _mapping_review_config(req):
    """Config for client-side live Mapping Matrix summary (Step 3)."""
    target_lots, target_hots = calculate_lots_hots_targets(req.level or "")
    exam_total = (
        req.mid_sem_exam_marks
        if req.template_used_for == "MID"
        else req.final_exam_marks
    )
    return {
        "target_lots_ratio": target_lots,
        "target_hots_ratio": target_hots,
        "target_lots_pct": int(round(target_lots * 100)),
        "target_hots_pct": int(round(target_hots * 100)),
        "exam_total_marks": exam_total,
    }


def _tos_signing_meta_bundle(req: ExamModerationRequest) -> str:
    """Course / exam header fields that appear on the ToS document (plus marks)."""
    return json.dumps(
        {
            "semester": req.semester,
            "academic_year": req.academic_year,
            "unit": req.unit,
            "course_code": req.course_code,
            "course_title": req.course_title,
            "nature_of_course": req.nature_of_course,
            "level": req.level,
            "specialization": req.specialization,
            "template_used_for": req.template_used_for,
            "mid_sem_exam_marks": req.mid_sem_exam_marks,
            "final_exam_marks": req.final_exam_marks,
        },
        sort_keys=True,
        default=str,
    )


def _tos_snapshot_canonical(snap) -> str:
    if snap is None:
        return "null"
    return json.dumps(snap, sort_keys=True, default=str)


def _tos_signing_bundle(req: ExamModerationRequest) -> str:
    """Full signing state (meta + snapshot); used in tests."""
    return json.dumps(
        {"meta": json.loads(_tos_signing_meta_bundle(req)), "tos_snapshot": req.tos_snapshot},
        sort_keys=True,
        default=str,
    )


def _clear_tos_prepared_signature(req: ExamModerationRequest) -> None:
    old_id = req.tos_prepared_by_signature_id
    if not old_id:
        return
    art = req.tos_prepared_by_signature
    req.tos_prepared_by_signature = None
    req.save(update_fields=["tos_prepared_by_signature"])
    if art:
        art.delete()


def _pc_may_sign_tos(request, req: ExamModerationRequest) -> bool:
    """Program Coordinator may sign Approved by on the ToS after the moderator sends the package."""
    if req.program_coordinator_id != request.user.id:
        return False
    if not status_is_pc_package_review(req.status):
        return False
    if not req.tos_generated_ok or not req.tos_prepared_by_signature_id:
        return False
    if not req.tos_moderated_by_signature_id or not _tos_moderated_signature_bundle_matches_request(req):
        return False
    if req.tos_approved_by_pc_signature_id and _tos_pc_signature_bundle_matches_request(req):
        return False
    return True


def _pc_may_edit_moderation_form_step5(request, req: ExamModerationRequest) -> bool:
    """PC may save/sign Step 5 only after moderator send-to-PC, PC ToS sign-off, moderator Step 5 signed, PC Step 5 not yet signed."""
    if req.program_coordinator_id != request.user.id:
        return False
    if not status_is_pc_package_review(req.status):
        return False
    if not _pc_tos_signoff_ok(req):
        return False
    if not req.moderation_form_moderator_signature_id:
        return False
    if req.moderation_form_pc_signature_id:
        return False
    return True


def _pc_tos_ui_context(request, req: ExamModerationRequest, *, moderator_review_page: bool) -> dict:
    """Template flags for PC ToS sign-off area (Step 4 on review)."""
    if moderator_review_page or req.program_coordinator_id != request.user.id:
        return {
            "pc_tos_can_sign": False,
            "pc_tos_signature_stale": False,
            "pc_tos_show_prereq_message": False,
        }
    stale = bool(
        req.tos_approved_by_pc_signature_id and not _tos_pc_signature_bundle_matches_request(req)
    )
    base_ok = (
        status_is_pc_package_review(req.status)
        and req.tos_generated_ok
        and req.tos_prepared_by_signature_id
        and req.tos_moderated_by_signature_id
        and _tos_moderated_signature_bundle_matches_request(req)
    )
    can_sign = base_ok and (not req.tos_approved_by_pc_signature_id or stale)
    show_prereq = (
        status_is_pc_package_review(req.status)
        and not req.tos_approved_by_pc_signature_id
        and not can_sign
        and not stale
    )
    return {
        "pc_tos_can_sign": can_sign,
        "pc_tos_signature_stale": stale,
        "pc_tos_show_prereq_message": show_prereq,
    }


def _delete_signature_artifact_by_id(artifact_id: int | None) -> None:
    if artifact_id:
        Artifact.objects.filter(pk=artifact_id).delete()


def _clear_moderation_form_moderator_step5(req: ExamModerationRequest) -> None:
    """Clear Step 5 moderator completion (e.g. when returning the request to the lecturer)."""
    old_id = req.moderation_form_moderator_signature_id
    req.moderation_form_moderator_signature = None
    req.moderation_form_moderator_checklist = {}
    req.moderation_form_moderator_remarks = ""
    req.moderation_form_moderator_signed_at = None
    req.save()
    _delete_signature_artifact_by_id(old_id)


def _clear_moderation_form_moderator_signature_only(req: ExamModerationRequest) -> None:
    old_id = req.moderation_form_moderator_signature_id
    req.moderation_form_moderator_signature = None
    req.moderation_form_moderator_signed_at = None
    req.save(update_fields=["moderation_form_moderator_signature", "moderation_form_moderator_signed_at"])
    _delete_signature_artifact_by_id(old_id)


def _clear_tos_moderated_signature(req: ExamModerationRequest) -> None:
    """Remove moderator ToS signature (e.g. return to lecturer, resubmit, or stale cycle)."""
    old_id = req.tos_moderated_by_signature_id
    if old_id:
        req.tos_moderated_by_signature = None
        req.moderator_signed_at = None
        req.save(update_fields=["tos_moderated_by_signature", "moderator_signed_at"])
        _delete_signature_artifact_by_id(old_id)
    _clear_tos_pc_signature(req)


def _clear_tos_pc_signature(req: ExamModerationRequest) -> None:
    """Remove Program Coordinator ToS signature (follows moderator ToS clearance)."""
    old_id = req.tos_approved_by_pc_signature_id
    if not old_id:
        return
    req.tos_approved_by_pc_signature = None
    req.tos_pc_signed_at = None
    req.save(update_fields=["tos_approved_by_pc_signature", "tos_pc_signed_at"])
    _delete_signature_artifact_by_id(old_id)


def _tos_pc_signature_bundle_matches_request(req: ExamModerationRequest) -> bool:
    """True if stored PC ToS signature metadata matches current signing bundle (not stale)."""
    art = req.tos_approved_by_pc_signature
    if not art or not isinstance(art.metadata, dict):
        return False
    stored = art.metadata.get("tos_signing_bundle")
    return stored == _tos_signing_bundle(req)


def _pc_tos_signoff_ok(req: ExamModerationRequest) -> bool:
    """PC has signed ToS and the signature matches the current Table of Specifications bundle."""
    if not req.tos_approved_by_pc_signature_id:
        return False
    return _tos_pc_signature_bundle_matches_request(req)


def _tos_moderated_signature_bundle_matches_request(req: ExamModerationRequest) -> bool:
    """True if stored moderator signature metadata matches current ToS signing bundle (not stale)."""
    art = req.tos_moderated_by_signature
    if not art or not isinstance(art.metadata, dict):
        return False
    stored = art.metadata.get("tos_signing_bundle")
    return stored == _tos_signing_bundle(req)


def _moderator_may_finalize_acceptance(req: ExamModerationRequest) -> bool:
    """
    Server-side gate for moderator Step 4 (ToS moderated by):
    - lecturer prepared-by ToS signature present (submission requirement),
    - moderator ToS signature present and tied to current tos_signing_bundle via artifact metadata,
    - ToS snapshot present.
    """
    if not req.tos_generated_ok or not req.tos_prepared_by_signature_id:
        return False
    if not req.tos_moderated_by_signature_id:
        return False
    return _tos_moderated_signature_bundle_matches_request(req)


def _complete_exam_moderation_on_pc_final_approval(
    req: ExamModerationRequest,
    *,
    actor=None,
) -> None:
    """Mark remaining exam-moderation tasks done and complete the workflow after PC final approval."""
    if not req.workflow_id:
        pass
    else:
        now = timezone.now()
        Task.objects.filter(
            workflow_id=req.workflow_id,
            status="TODO",
            task_type__in=("EXAM_MODERATION_PC_REVIEW", "EXAM_MODERATION_MODERATOR_REVIEW"),
        ).update(status="DONE", completed_at=now)
        wf = WorkflowInstance.objects.filter(pk=req.workflow_id).first()
        if wf and wf.status == "IN_PROGRESS":
            wf.status = "COMPLETED"
            wf.save(update_fields=["status"])

    from .final_export import open_final_export_window

    open_final_export_window(req, actor=actor or req.program_coordinator, audit_fn=_audit)


def _get_tos_signoffs(req):
    """Return designation and name for Prepared by (owner), Moderated by, Approved by (PC)."""
    def _label(user, default_designation):
        if not user:
            return default_designation, ""
        profile = getattr(user, "staff_profile", None)
        designation = (profile.designation if profile and getattr(profile, "designation", None) else None) or default_designation
        if profile and getattr(profile, "name", None):
            name = profile.name
        else:
            name = user.get_full_name() or user.username or ""
        return designation or default_designation, name

    return {
        "prepared_by_designation": _label(req.owner, "Course coordinator")[0],
        "prepared_by_name": _label(req.owner, "Course coordinator")[1],
        "moderated_by_designation": _label(req.moderator, "Course moderator")[0],
        "moderated_by_name": _label(req.moderator, "Course moderator")[1],
        "approved_by_designation": _label(req.program_coordinator, "Program coordinator")[0],
        "approved_by_name": _label(req.program_coordinator, "Program coordinator")[1],
    }


def _get_tos_rows_padded(tos_preview):
    """Return 10 rows for ToS table (CLO1–CLO10), filling with empty dicts if missing."""
    empty = {"cloNo": "", "cloText": "", "weightagePct": 0, "weightedMarks": 0, "actualAllottedMarks": 0, "lotsMarks": 0, "hotsMarks": 0}
    if tos_preview and isinstance(tos_preview.get("rows"), list):
        by_num = {r.get("cloNo", ""): r for r in tos_preview["rows"]}
        return [by_num.get(f"CLO{i}") or {**empty, "cloNo": f"CLO{i}"} for i in range(1, 11)]
    return [{**empty, "cloNo": f"CLO{i}"} for i in range(1, 11)]


def _clo_review_display(clos, tos_preview):
    """One row per CLO for Step 3 CLO table (marks, lots, hots); used for initial render and live JS updates."""
    rows_by_clo = {}
    if tos_preview and isinstance(tos_preview.get("rows"), list):
        for r in tos_preview["rows"]:
            label = r.get("cloNo") or ""
            rows_by_clo[label] = {
                "cloNo": label,
                "marks": r.get("actualAllottedMarks", 0),
                "lots": r.get("lotsMarks", 0),
                "hots": r.get("hotsMarks", 0),
            }
    result = []
    for c in clos:
        label = f"CLO{c.clo_no}"
        result.append(rows_by_clo.get(label, {"cloNo": label, "marks": 0, "lots": 0, "hots": 0}))
    return result


def _compute_totals_for_request(req, clos):
    """Build totals for CLO table footer from request and its CLOs (review/moderator views)."""
    if not clos:
        return None
    updated_clos = [
        CloInput(clo_no=c.clo_no, clo_text=c.clo_text, contact_hours=c.contact_hours, included_for=c.included_for)
        for c in clos
    ]
    _, totals = calculate_course_outcomes(
        template_used_for=req.template_used_for,
        mid_marks_total=req.mid_sem_exam_marks,
        final_marks_total=req.final_exam_marks,
        clos=updated_clos,
    )
    return totals


def _readonly_mapping_and_tos_context(req: ExamModerationRequest, clos: list) -> dict:
    """Mapping matrix + Step 3 summary + ToS snapshot for PC/moderator read-only review pages."""
    mapping_rows = list(req.mapping_rows.all().order_by("sort_order", "id"))
    mapping_rows_mcq = [r for r in mapping_rows if r.question_type == "MCQ_TF_MATCHING"]
    mapping_rows_short = [r for r in mapping_rows if r.question_type == "SHORT_ANSWER"]
    mapping_rows_long = [r for r in mapping_rows if r.question_type == "LONG_ANSWER"]

    updated_clos = [
        CloInput(clo_no=c.clo_no, clo_text=c.clo_text, contact_hours=c.contact_hours, included_for=c.included_for)
        for c in clos
    ]

    cognitive_summary = None
    tos_preview = None
    if req.tos_snapshot:
        tos_preview = req.tos_snapshot
        cognitive_summary = tos_preview.get("cognitiveSummary") if isinstance(tos_preview, dict) else None
    elif mapping_rows and updated_clos:
        mapping_inputs = [
            MappingRowInput(
                question_type=r.question_type,
                section_label=r.section_label,
                question_no=r.question_no,
                clo_no=r.clo_no,
                cognitive_level=r.cognitive_level,
                marks=float(r.marks),
            )
            for r in mapping_rows
        ]
        cognitive_summary = calculate_mapping_matrix_cognitive_summary(mapping_inputs)
        tos_preview = build_tos_preview(
            template_used_for=req.template_used_for,
            level=req.level or "",
            clos=clos,
            rows=mapping_inputs,
            mid_marks_total=req.mid_sem_exam_marks,
            final_marks_total=req.final_exam_marks,
        )

    tos_rows_padded = _get_tos_rows_padded(tos_preview)
    return {
        "mapping_rows_mcq": mapping_rows_mcq,
        "mapping_rows_short": mapping_rows_short,
        "mapping_rows_long": mapping_rows_long,
        "cognitive_summary": cognitive_summary,
        "tos_preview": tos_preview,
        "mapping_review_config": _mapping_review_config(req),
        "clo_review_display": _clo_review_display(clos, tos_preview),
        "tos_rows_padded": tos_rows_padded,
        "tos_signoffs": _get_tos_signoffs(req),
        "tos_creator_branch": creator_branch_display(req),
    }


@login_required
@require_GET
def exam_moderation_list(request):
    user = request.user
    if user.is_staff and user.is_superuser:
        qs = ExamModerationRequest.objects.all()
    else:
        # Lecturer sees own; PC sees those where they are PC; moderator sees assigned
        qs = ExamModerationRequest.objects.filter(
            created_by=user
        ) | ExamModerationRequest.objects.filter(program_coordinator=user) | ExamModerationRequest.objects.filter(
            moderator=user
        )
        qs = qs.distinct()
    qs = qs.select_related("owner", "program_coordinator", "moderator", "created_by").order_by("-updated_at")
    return render(
        request,
        "exam_moderation/list.html",
        {
            "requests": qs,
            "can_assign_moderators": _user_is_program_coordinator(request.user),
            "can_view_moderation_history": _user_can_view_moderation_history(
                request.user
            ),
        },
    )


@login_required
@require_GET
def exam_moderation_history(request):
    if not _user_can_view_moderation_history(request.user):
        return HttpResponseForbidden("Not allowed.")

    rows, filters = moderation_history_filtered_queryset(request.user, request.GET)

    from .final_export import ACTOR_HOU, final_export_actor_type, request_has_secure_exam_storage

    for req in rows:
        req.show_final_export_link = (
            final_export_actor_type(req, request.user) == ACTOR_HOU
            and request_has_secure_exam_storage(req)
        )

    filter_source = _moderation_history_scope_qs(request.user)
    year_options = list(
        filter_source.order_by("-academic_year")
        .values_list("academic_year", flat=True)
        .distinct()
    )
    semester_options = list(
        filter_source.order_by("-semester")
        .values_list("semester", flat=True)
        .distinct()
    )

    return render(
        request,
        "exam_moderation/history.html",
        {
            "rows": rows,
            "year_options": year_options,
            "semester_options": semester_options,
            "filters": filters,
        },
    )


@login_required
@require_GET
def exam_moderation_history_export_pdf(request):
    if not _user_can_view_moderation_history(request.user):
        return HttpResponseForbidden("Not allowed.")
    qs, filters = moderation_history_filtered_queryset(request.user, request.GET)
    data_rows = moderation_history_pdf_data_rows(qs)
    pdf_bytes = build_moderation_history_pdf_bytes(filters=filters, data_rows=data_rows)
    filename = f"exam_moderation_history_{timezone.localdate().strftime('%Y%m%d')}.pdf"
    resp = HttpResponse(pdf_bytes, content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


@login_required
@require_http_methods(["GET", "POST"])
def exam_moderation_assign_moderators(request):
    """
    Program Coordinator screen: assign one moderator per course (within the PC's specialization).
    """
    if not _user_is_program_coordinator(request.user):
        return HttpResponseForbidden("Not allowed.")

    profile = getattr(request.user, "staff_profile", None)
    pc_spec = (getattr(profile, "specialization", "") or "").strip()
    if not pc_spec and not request.user.is_superuser:
        return HttpResponseForbidden("Program Coordinator specialization is not set.")

    # Scope courses to PC specialization (or all for superuser).
    courses_qs = Course.objects.filter(active=True)
    if not request.user.is_superuser:
        courses_qs = courses_qs.filter(specialization=pc_spec)
    courses = list(courses_qs.order_by("code"))

    # Moderators: staff profiles in same specialization (or all for superuser).
    moderators_qs = StaffProfile.objects.select_related("user").order_by("name")
    if not request.user.is_superuser:
        moderators_qs = moderators_qs.filter(specialization=pc_spec)
    moderators = list(moderators_qs)

    if request.method == "POST":
        unassign_course_id = request.POST.get("unassign_course_id")
        if unassign_course_id:
            try:
                c_id = int(unassign_course_id)
            except (TypeError, ValueError):
                c_id = None
            course = Course.objects.filter(pk=c_id).first() if c_id else None
            if course and (request.user.is_superuser or course.specialization == pc_spec):
                ExamModerationCourseModeratorAssignment.objects.filter(course_id=course.id).delete()
                messages.success(request, f"Moderator unassigned for {course.code}.")
            return redirect("exam_moderation_assign_moderators")

        course_id = request.POST.get("course_id")
        moderator_user_id = request.POST.get("moderator_user_id")
        try:
            c_id = int(course_id or 0)
            m_id = int(moderator_user_id or 0)
        except (TypeError, ValueError):
            c_id = 0
            m_id = 0
        if not c_id or not m_id:
            messages.error(request, "Select a course and a moderator.")
            return redirect("exam_moderation_assign_moderators")

        course = Course.objects.filter(pk=c_id).first()
        sp = StaffProfile.objects.filter(user_id=m_id).select_related("user").first()
        if not course or not sp:
            messages.error(request, "Course or moderator not found.")
            return redirect("exam_moderation_assign_moderators")

        if not request.user.is_superuser:
            if course.specialization != pc_spec:
                return HttpResponseForbidden("Not allowed.")
            if (sp.specialization or "").strip() != pc_spec:
                messages.error(request, "Moderator must be within your specialization.")
                return redirect("exam_moderation_assign_moderators")

        ExamModerationCourseModeratorAssignment.objects.update_or_create(
            course=course,
            defaults={"moderator": sp.user, "assigned_by": request.user},
        )
        messages.success(request, f"Assigned {sp.name} as moderator for {course.code}.")
        return redirect("exam_moderation_assign_moderators")

    assignments = ExamModerationCourseModeratorAssignment.objects.select_related(
        "course", "moderator", "moderator__staff_profile", "assigned_by"
    ).order_by("course__code")
    if not request.user.is_superuser:
        assignments = assignments.filter(course__specialization=pc_spec)

    return render(
        request,
        "exam_moderation/assign_moderators.html",
        {
            "pc_specialization": pc_spec,
            "courses": courses,
            "moderators": moderators,
            "assignments": list(assignments),
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def exam_moderation_new(request):
    user = request.user
    if request.method == "POST":
        form = ExamModerationCreateForm(request.POST, request.FILES, user=user)
        if form.is_valid():
            owner = user

            semester = ""
            academic_year = ""
            unit = ""
            course_code = ""
            course_title = ""
            nature_of_course = "Theory with Lab"
            level = ""
            specialization = ""
            mid_marks = 0
            final_marks = 0
            source_course = None
            source_document = None
            source_cdp = None
            branch = ""
            cdp_doc = None
            data = default_cdp_data()

            if user.is_superuser:
                source_type = form.cleaned_data["source_type"]
                source_course = form.cleaned_data.get("source_course")
                cdp_file = form.cleaned_data.get("cdp_file")

                if source_type == "COURSE_DB" and source_course:
                    course_code = source_course.code
                    course_title = source_course.title
                    level = source_course.course_level or ""
                    specialization = source_course.specialization or ""
                    unit = source_course.unit or ""
                    mid_marks = 20
                    final_marks = 40
                if source_type == "COURSE_DB" and source_course:
                    tpl = CDPTemplate.objects.filter(course=source_course, active=True).first()
                    if tpl and isinstance(tpl.data, dict) and tpl.data:
                        data.update(tpl.data)

                if source_type == "CDP_UPLOAD" and cdp_file:
                    file_bytes = cdp_file.read()
                    extracted_code, extracted_title, extracted_data = extract_cdp_from_docx(file_bytes)
                    course_code = course_code or extracted_code
                    course_title = course_title or extracted_title
                    data.update(extracted_data or {})
                    source_document = Artifact.objects.create(
                        artifact_type="CDP_UPLOAD",
                        workflow=None,
                        uploaded_by=user,
                        file=cdp_file,
                        original_name=cdp_file.name,
                        metadata={},
                    )
            else:
                # Staff: only own approved CDP — ignore any crafted catalog/upload POST fields
                cdp_doc = form.cleaned_data["source_approved_cdp"]
                if not user_can_use_cdp_for_exam_moderation(user, cdp_doc):
                    return redirect("exam_moderation_list")
                if not (cdp_doc.branch or "").strip():
                    form.add_error(
                        None,
                        "This approved CDP does not have a branch. Please ask an administrator "
                        "to update the CDP before starting Exam Moderation.",
                    )
                    return render(request, "exam_moderation/new.html", {"form": form})
                source_type = "APPROVED_CDP"
                code = (cdp_doc.course_code or "").strip()
                source_course = Course.objects.filter(code=code).first()
                tmp = CDPDocument(data=copy.deepcopy(cdp_doc.data or {}))
                merge_data_with_doc(tmp)
                data = tmp.data
                course_code = cdp_doc.course_code
                course_title = cdp_doc.course_title
                semester = _normalize_semester_value(cdp_doc.semester or "")
                academic_year = cdp_doc.academic_year or ""
                unit = (source_course.unit if source_course else "") or ""
                level = (source_course.course_level or "") if source_course else (data.get("course_level") or "")
                specialization = (source_course.specialization or "") if source_course else ""
                mid_marks = 20
                final_marks = 40
                source_cdp = cdp_doc
                branch = (cdp_doc.branch or "").strip()

            # Default semester/AY so form validates when template dropdown auto-submits
            semester = semester or _default_semester_digit()
            academic_year = academic_year or _default_academic_year()

            program_coordinator = resolve_program_coordinator_for_exam_moderation(
                specialization=specialization,
                unit=unit,
                source_course=source_course,
                course_code=course_code,
                branch=branch,
                initiator=owner,
            )
            block_msg = exam_moderation_pc_resolution_blocked_message(
                initiator=owner,
                resolved=program_coordinator,
                specialization=specialization,
                unit=unit,
                source_course=source_course,
                course_code=course_code,
                branch=branch,
            )
            if block_msg:
                form.add_error(None, block_msg)
                return render(request, "exam_moderation/new.html", {"form": form})

            # Resolve per-course moderator assignment (configured by Program Coordinator).
            assigned_moderator = None
            if source_course:
                assignment = (
                    ExamModerationCourseModeratorAssignment.objects.select_related("moderator")
                    .filter(course=source_course)
                    .first()
                )
                assigned_moderator = assignment.moderator if assignment else None

            req = ExamModerationRequest.objects.create(
                created_by=user,
                owner=owner,
                program_coordinator=program_coordinator,
                moderator=assigned_moderator,
                source_type=source_type,
                source_course=source_course,
                source_document=source_document,
                source_cdp=source_cdp,
                branch=branch,
                semester=semester,
                academic_year=academic_year,
                unit=unit,
                course_code=course_code,
                course_title=course_title,
                nature_of_course=nature_of_course,
                level=level,
                specialization=specialization,
                template_used_for="MID",
                number_of_students_enrolled=form.cleaned_data.get(
                    "number_of_students_enrolled"
                ),
                mid_sem_exam_marks=mid_marks or 20,
                final_exam_marks=final_marks or 40,
            )

            # Prefill CLOs from CDP data if present (from CDPTemplate or extracted CDP)
            clos = data.get("clos") or []
            if not isinstance(clos, list):
                clos = [clos] if clos else []
            weekly_theory = data.get("weekly_theory") or []

            # Compute contact hours per CLO from weekly THEORY rows only (clos_covered like "1,2,6"),
            # skipping rows that are themselves assessments (Test, Mid exam, Final exam, Assignment, etc.).
            def _parse_clo_covered(s):
                if not s:
                    return []
                return [int(x.strip()) for x in str(s).replace(",", " ").split() if x.strip().isdigit()]

            contact_hours_by_clo = {}
            for row in weekly_theory:
                topic = (row.get("topic") or "").lower()
                if any(
                    kw in topic
                    for kw in ("test", "mid", "exam", "assignment", "quiz", "assessment")
                ):
                    continue
                try:
                    hrs = float(row.get("contact_hours") or 0)
                except (TypeError, ValueError):
                    hrs = 0
                for clo_one_based in _parse_clo_covered(row.get("clos_covered")):
                    contact_hours_by_clo[clo_one_based] = contact_hours_by_clo.get(clo_one_based, 0) + hrs

            created_clos: list[CloInput] = []
            for idx, clo_text in enumerate(clos[:10]):
                clo_no = str(idx + 1)
                contact = contact_hours_by_clo.get(idx + 1, 0)
                clo_obj = ExamModerationCLO.objects.create(
                    request=req,
                    clo_no=clo_no,
                    clo_text=clo_text if isinstance(clo_text, str) else str(clo_text or ""),
                    contact_hours=contact,
                    included_for="MID_AND_FINAL",
                    sort_order=idx,
                )
                created_clos.append(
                    CloInput(
                        clo_no=clo_no,
                        clo_text=clo_obj.clo_text,
                        contact_hours=clo_obj.contact_hours,
                        included_for=clo_obj.included_for,
                    )
                )

            # Run MID/FINAL calculations immediately so % and marks are visible on first load
            if created_clos:
                calculations, totals = calculate_course_outcomes(
                    template_used_for=req.template_used_for,
                    mid_marks_total=req.mid_sem_exam_marks,
                    final_marks_total=req.final_exam_marks,
                    clos=created_clos,
                )
                clos_qs = list(req.clos.all())
                for clo_obj, calc in zip(clos_qs, calculations):
                    clo_obj.mid_weightage_exact = calc.mid_weightage_exact
                    clo_obj.mid_marks_exact = calc.mid_marks_exact
                    clo_obj.mid_marks_display = calc.mid_marks_display
                    clo_obj.final_weightage_exact = calc.final_weightage_exact
                    clo_obj.final_marks_exact = calc.final_marks_exact
                    clo_obj.final_marks_display = calc.final_marks_display
                    clo_obj.save()

            audit_after = {"course_code": req.course_code}
            if source_type == "APPROVED_CDP" and cdp_doc is not None:
                audit_after["source_cdp_id"] = cdp_doc.id
            if branch:
                audit_after["branch"] = branch
            if unit:
                audit_after["unit"] = unit
            if specialization:
                audit_after["specialization"] = specialization
            audit_after["initiator_id"] = owner.id
            if program_coordinator:
                audit_after["program_coordinator_id"] = program_coordinator.id
                audit_after["selected_user_id"] = program_coordinator.id
                selected_role = pc_resolution_audit_role(program_coordinator)
                if selected_role:
                    audit_after["selected_role"] = selected_role
            _audit(
                user,
                "EXAM_MODERATION_CREATED",
                "ExamModerationRequest",
                req.id,
                after=audit_after,
            )
            return redirect("exam_moderation_edit", pk=req.id)
    else:
        form = ExamModerationCreateForm(user=user)
    return render(request, "exam_moderation/new.html", {"form": form})


@login_required
@require_http_methods(["GET", "POST"])
def exam_moderation_edit(request, pk):
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related(
            "created_by__staff_profile",
            "owner__staff_profile",
            "tos_prepared_by_signature",
            "moderation_form_moderator_signature",
            "moderation_form_pc_signature",
        ).prefetch_related(
            "moderator_remarks__created_by",
            "mapping_rows",
        ),
        pk=pk,
    )
    if req.owner_id != request.user.id or req.status not in (
        "DRAFT",
        "RETURNED_FOR_REVISION",
        "MODERATOR_COMPLETED",
        "MODERATION_APPROVED",
    ):
        return redirect("exam_moderation_list")

    lecturer_locked = req.status == "MODERATOR_COMPLETED"
    clos = list(req.clos.all())

    # Locked lecturer view should be read-only like the moderator page.
    if request.method == "GET" and req.status in ("MODERATOR_COMPLETED", "MODERATION_APPROVED"):
        totals = _compute_totals_for_request(req, clos)
        readonly_mx_tos = _readonly_mapping_and_tos_context(req, clos)
        ctx = {
            "request_obj": req,
            "clos": clos,
            "totals": totals,
            "staff_profiles": [],
            "show_assign_moderator": False,
            "moderator_view": False,
            "viewer_is_lecturer": True,
            "viewer_is_pc": False,
            "pc_exam_paper": None,
            "moderator_exam_paper": None,
            "show_moderator_acceptance_panel": False,
            "moderator_tos_signature_stale": False,
            "moderator_may_send_to_pc": False,
            "moderation_form_header": build_moderation_form_header_context(req),
            "moderation_form_step5_readonly": True,
            **build_step5_moderator_template_context(request, req, moderator_review_page=False),
            **build_step5_pc_template_context(
                request, req, pc_review_page=False, pc_tos_signoff_ok=_pc_tos_signoff_ok(req)
            ),
        }
        ctx.update(readonly_mx_tos)
        enrich_submission_files_review_context(request, req, ctx, audit_fn=_audit)
        return render(request, "exam_moderation/review.html", ctx)

    if request.method == "POST":
        # After moderator sign-off, the lecturer must not modify the package.
        # Only action posts are allowed; never bind the full editor form from a minimal POST.
        if lecturer_locked:
            if request.POST.get("cancel_request"):
                before_status = req.status
                req.status = "CANCELLED"
                req.save(update_fields=["status"])
                if req.workflow_id:
                    now = timezone.now()
                    Task.objects.filter(workflow_id=req.workflow_id, status="TODO").update(
                        status="DONE", completed_at=now
                    )
                    WorkflowInstance.objects.filter(pk=req.workflow_id).update(status="CANCELLED")
                _audit(
                    request.user,
                    "EXAM_MODERATION_CANCELLED_BY_LECTURER",
                    "ExamModerationRequest",
                    req.id,
                    before={"status": before_status},
                    after={"status": req.status},
                )
                messages.success(request, "Moderation request cancelled.")
                return redirect("exam_moderation_list")

            if request.POST.get("submit_to_pc"):
                # Validate current persisted package (no edits allowed here).
                if req.status != "MODERATOR_COMPLETED":
                    messages.error(request, "This moderation is not ready to submit to the Program Coordinator.")
                    return redirect("exam_moderation_edit", pk=pk)
                if not req.moderator_id:
                    messages.error(request, "No moderator is assigned for this request.")
                    return redirect("exam_moderation_edit", pk=pk)
                if not has_exam_paper_v1(req):
                    messages.error(request, "Please upload the exam paper before submitting.")
                    return redirect("exam_moderation_edit", pk=pk)
                if not req.course_outcomes_complete:
                    messages.error(request, "Please complete and balance the Course Outcomes step before submitting.")
                    return redirect("exam_moderation_edit", pk=pk)
                if not req.mapping_matrix_complete:
                    messages.error(request, "Please complete the Mapping Matrix step before submitting.")
                    return redirect("exam_moderation_edit", pk=pk)
                if not req.tos_generated_ok:
                    messages.error(
                        request,
                        "Unable to generate Table of Specifications preview. Please fix Course Outcomes or Mapping Matrix.",
                    )
                    return redirect("exam_moderation_edit", pk=pk)
                if not req.tos_prepared_by_signature_id:
                    messages.error(request, "Sign the ToS form first.")
                    return redirect("exam_moderation_edit", pk=pk)
                if (not req.tos_moderated_by_signature_id) or (not _tos_moderated_signature_bundle_matches_request(req)):
                    messages.error(
                        request,
                        "Moderator signature is missing or no longer matches the current ToS. Ask the moderator to sign again.",
                    )
                    return redirect("exam_moderation_edit", pk=pk)
                if not req.moderation_form_moderator_signature_id:
                    messages.error(request, "Moderator Step 5 signature is missing.")
                    return redirect("exam_moderation_edit", pk=pk)
                if not (req.section_numbers_text or "").strip() or not req.date_of_examination:
                    missing = []
                    if not (req.section_numbers_text or "").strip():
                        missing.append("Section No(s) (Step 5)")
                    if not req.date_of_examination:
                        missing.append("Date of Examination (Step 5)")
                    messages.error(
                        request,
                        "Cannot submit yet. Missing: "
                        + ", ".join(missing)
                        + ". This package is locked after moderator sign-off. Ask the moderator to return it for revision so you can complete these fields, then have the moderator sign again.",
                    )
                    return redirect("exam_moderation_edit", pk=pk)

                before_status = req.status
                req.status = "SUBMITTED_TO_PROGRAM_COORDINATOR"
                req.save(update_fields=["status"])
                _ensure_pc_review_task(req)
                _audit(
                    request.user,
                    "EXAM_MODERATION_SUBMITTED_TO_PC",
                    "ExamModerationRequest",
                    req.id,
                    before={"status": before_status},
                    after={"status": req.status},
                )
                messages.success(request, "Submitted to the Program Coordinator.")
                return redirect("exam_moderation_list")

            messages.error(
                request,
                "This moderation package is signed by the moderator and is now locked. Submit to the Program Coordinator to continue.",
            )
            return redirect("exam_moderation_edit", pk=pk)

        if request.POST.get("generate_package_secret"):
            if req.owner_id != request.user.id:
                return HttpResponseForbidden("Not allowed.")
            try:
                pkg, access_key = generate_package_secret(req, created_by=request.user)
            except SecurePaperAccessError as exc:
                messages.error(request, str(exc))
            else:
                stash_one_time_package_secret(
                    request.session, req_id=req.pk, access_key=access_key
                )
                clear_package_unlock_session(request.session, req_id=req.pk)
                audit_after = package_secret_audit_payload(pkg, req)
                _audit(
                    request.user,
                    "EXAM_PACKAGE_SECRET_CREATED",
                    "ExamModerationPackageSecret",
                    pkg.pk,
                    after=audit_after,
                )
                _audit(
                    request.user,
                    "EXAM_MODERATION_PACKAGE_KEY_GENERATED",
                    "ExamModerationRequest",
                    req.id,
                    after=audit_after,
                )
                messages.success(
                    request,
                    "Shared package key generated. Copy it now — it will not be shown again.",
                )
            return redirect(
                reverse("exam_moderation_edit", args=[req.pk]) + "#package-shared-key"
            )

        if request.POST.get("rotate_package_secret"):
            if req.owner_id != request.user.id:
                return HttpResponseForbidden("Not allowed.")
            try:
                pkg, access_key = rotate_package_secret(req, rotated_by=request.user)
            except SecurePaperAccessError as exc:
                messages.error(request, str(exc))
            else:
                stash_one_time_package_secret(
                    request.session, req_id=req.pk, access_key=access_key
                )
                clear_package_unlock_session(request.session, req_id=req.pk)
                audit_after = package_secret_audit_payload(pkg, req)
                _audit(
                    request.user,
                    "EXAM_PACKAGE_SECRET_ROTATED",
                    "ExamModerationPackageSecret",
                    pkg.pk,
                    after=audit_after,
                )
                _audit(
                    request.user,
                    "EXAM_MODERATION_PACKAGE_KEY_GENERATED",
                    "ExamModerationRequest",
                    req.id,
                    after=audit_after,
                )
                messages.success(
                    request,
                    "Shared package key rotated. Copy the new key now — it will not be shown again.",
                )
            return redirect(
                reverse("exam_moderation_edit", args=[req.pk]) + "#package-shared-key"
            )

        if request.POST.get("upload_and_encrypt"):
            if req.owner_id != request.user.id:
                return HttpResponseForbidden("Not allowed.")
            if not submit_post_includes_new_uploads(request):
                messages.error(
                    request,
                    "Select at least one exam file to upload and encrypt.",
                )
                return redirect(
                    reverse("exam_moderation_edit", args=[req.pk]) + "#exam-upload-actions"
                )
            secure_upload_count, _, _, _ = process_edit_secure_uploads_from_post(
                request,
                req,
                audit_fn=_audit,
                flash_message=False,
            )
            if secure_upload_count == 0:
                return redirect(
                    reverse("exam_moderation_edit", args=[req.pk]) + "#exam-upload-actions"
                )
            if package_key_required_for_submit(req):
                try:
                    pkg, access_key = generate_package_secret(req, created_by=request.user)
                except SecurePaperAccessError as exc:
                    messages.error(request, str(exc))
                else:
                    stash_one_time_package_secret(
                        request.session, req_id=req.pk, access_key=access_key
                    )
                    clear_package_unlock_session(request.session, req_id=req.pk)
                    audit_after = package_secret_audit_payload(pkg, req)
                    _audit(
                        request.user,
                        "EXAM_PACKAGE_SECRET_CREATED",
                        "ExamModerationPackageSecret",
                        pkg.pk,
                        after=audit_after,
                    )
                    _audit(
                        request.user,
                        "EXAM_MODERATION_PACKAGE_KEY_GENERATED",
                        "ExamModerationRequest",
                        req.id,
                        after=audit_after,
                    )
            messages.success(
                request,
                "Exam files uploaded and encrypted. Copy the secure key before sharing it outside the system.",
            )
            return redirect(
                reverse("exam_moderation_edit", args=[req.pk]) + "#package-shared-key"
            )

        _is_moderator_submit = bool(
            request.POST.get("submit_to_moderator")
            or request.POST.get("resubmit_to_moderator")
        )
        if _is_moderator_submit:
            _secure_upload_count = 0
            upload_form = ExamPaperUploadForm(request.POST, request.FILES)
            upload_form_v2 = ExamPaperVersion2UploadForm(request.POST, request.FILES)
            supporting_form = SupportingDocumentsUploadForm(request.POST, request.FILES)
        else:
            _secure_upload_count, upload_form, upload_form_v2, supporting_form = (
                process_edit_secure_uploads_from_post(request, req, audit_fn=_audit)
            )

        form = ExamModerationEditorForm(request.POST, instance=req)
        mapping_error_messages = []
        # Baseline before is_valid(): ModelForm may apply POST data to instance during validation.
        signing_meta_before = _tos_signing_meta_bundle(req)
        prior_tos_snapshot = copy.deepcopy(req.tos_snapshot)
        if form.is_valid():
            # Handle delete of whole moderation (only allowed in draft/returned)
            if request.POST.get("delete_request"):
                req_id = req.id
                req.delete()
                _audit(request.user, "EXAM_MODERATION_DELETED", "ExamModerationRequest", req_id, before={"status": "DRAFT"})
                return redirect("exam_moderation_list")

            # Cancel moderation request (allowed when locked with moderator sign-off and not yet submitted to PC)
            if request.POST.get("cancel_request") and req.status == "MODERATOR_COMPLETED":
                before_status = req.status
                req.status = "CANCELLED"
                req.save(update_fields=["status"])
                if req.workflow_id:
                    now = timezone.now()
                    Task.objects.filter(workflow_id=req.workflow_id, status="TODO").update(status="DONE", completed_at=now)
                    WorkflowInstance.objects.filter(pk=req.workflow_id).update(status="CANCELLED")
                _audit(
                    request.user,
                    "EXAM_MODERATION_CANCELLED_BY_LECTURER",
                    "ExamModerationRequest",
                    req.id,
                    before={"status": before_status},
                    after={"status": req.status},
                )
                messages.success(request, "Moderation request cancelled.")
                return redirect("exam_moderation_list")

            form.save()

            # Update CLOs from POST; track which CLOs we keep so we can delete cleared rows
            updated_clos: list[CloInput] = []
            kept_ids = set()
            new_clos_order = []
            for idx in range(10):
                prefix = f"clos-{idx}-"
                clo_no = (request.POST.get(prefix + "clo_no") or "").strip()
                clo_text = (request.POST.get(prefix + "clo_text") or "").strip()
                contact = request.POST.get(prefix + "contact_hours")
                included_for = request.POST.get(prefix + "included_for") or ""
                if not clo_no and not clo_text and not contact:
                    continue
                try:
                    contact_val = float(contact)
                except (TypeError, ValueError):
                    contact_val = 0.0
                included_norm = included_for or "MID_AND_FINAL"
                # Upsert row
                if idx < len(clos):
                    clo_obj = clos[idx]
                    clo_obj.clo_no = clo_no
                    clo_obj.clo_text = clo_text
                    clo_obj.contact_hours = contact_val
                    clo_obj.included_for = included_norm
                    clo_obj.sort_order = len(new_clos_order)
                    clo_obj.save()
                    kept_ids.add(clo_obj.id)
                    new_clos_order.append(clo_obj)
                else:
                    clo_obj = ExamModerationCLO.objects.create(
                        request=req,
                        clo_no=clo_no,
                        clo_text=clo_text,
                        contact_hours=contact_val,
                        included_for=included_norm,
                        sort_order=len(new_clos_order),
                    )
                    kept_ids.add(clo_obj.id)
                    new_clos_order.append(clo_obj)
                updated_clos.append(
                    CloInput(
                        clo_no=clo_obj.clo_no,
                        clo_text=clo_obj.clo_text,
                        contact_hours=clo_obj.contact_hours,
                        included_for=clo_obj.included_for,
                    )
                )
            # Delete CLOs whose row was cleared
            req.clos.exclude(id__in=kept_ids).delete()
            clos = new_clos_order

            # Recalculate MID/FINAL marks
            calculations, totals = calculate_course_outcomes(
                template_used_for=req.template_used_for,
                mid_marks_total=req.mid_sem_exam_marks,
                final_marks_total=req.final_exam_marks,
                clos=updated_clos,
            )
            for clo_obj, calc in zip(clos, calculations):
                clo_obj.mid_weightage_exact = calc.mid_weightage_exact
                clo_obj.mid_marks_exact = calc.mid_marks_exact
                clo_obj.mid_marks_display = calc.mid_marks_display
                clo_obj.final_weightage_exact = calc.final_weightage_exact
                clo_obj.final_marks_exact = calc.final_marks_exact
                clo_obj.final_marks_display = calc.final_marks_display
                clo_obj.save()

            # Determine if Course Outcomes step is complete
            course_outcomes_complete = bool(
                updated_clos
                and totals
                and totals.total_mid_marks_display == req.mid_sem_exam_marks
                and (
                    req.template_used_for != "FINAL"
                    or (
                        totals.total_final_marks_display is not None
                        and totals.total_final_marks_display == req.final_exam_marks
                    )
                )
            )
            req.course_outcomes_complete = course_outcomes_complete

            # Rebuild Mapping Matrix rows from three logical tables (MCQ/Short/Long)
            mapping_inputs: list[MappingRowInput] = []
            req.mapping_rows.all().delete()
            sort_index = 0

            def _consume_group(group_key: str, question_type: str, section_default: str) -> None:
                nonlocal sort_index, mapping_inputs
                max_rows = 12
                for idx in range(max_rows):
                    prefix = f"mm-{group_key}-{idx}-"
                    # Section is fixed per group (Section A for MCQ, Section B for others)
                    section_label = section_default
                    question_no = (request.POST.get(prefix + "question_no") or "").strip()
                    clo_no = (request.POST.get(prefix + "clo_no") or "").strip()
                    cognitive_level = (request.POST.get(prefix + "cognitive_level") or "").strip()
                    marks_raw = request.POST.get(prefix + "marks")

                    if not any([question_no, clo_no, cognitive_level, marks_raw]):
                        continue

                    if not (question_no and clo_no and cognitive_level and marks_raw):
                        mapping_error_messages.append("Please complete all required Mapping Matrix fields.")
                        continue

                    try:
                        marks_val = float(marks_raw)
                    except (TypeError, ValueError):
                        mapping_error_messages.append("Marks must be a number for all Mapping Matrix rows.")
                        continue

                    if marks_val <= 0:
                        mapping_error_messages.append("Marks must be greater than 0 for Mapping Matrix rows.")
                        continue

                    ExamModerationMappingRow.objects.create(
                        request=req,
                        sort_order=sort_index,
                        question_type=question_type,
                        section_label=section_label,
                        question_no=question_no,
                        clo_no=clo_no,
                        cognitive_level=cognitive_level,
                        marks=marks_val,
                    )
                    sort_index += 1
                    mapping_inputs.append(
                        MappingRowInput(
                            question_type=question_type,
                            section_label=section_label,
                            question_no=question_no,
                            clo_no=clo_no,
                            cognitive_level=cognitive_level,
                            marks=marks_val,
                        )
                    )

            _consume_group("mcq", "MCQ_TF_MATCHING", "Section A")
            _consume_group("short", "SHORT_ANSWER", "Section B")
            _consume_group("long", "LONG_ANSWER", "Section B")

            # Compute Mapping Matrix summary and ToS preview
            mapping_matrix_complete = bool(mapping_inputs) and not mapping_error_messages
            req.mapping_matrix_complete = mapping_matrix_complete
            if mapping_inputs:
                cognitive_summary = calculate_mapping_matrix_cognitive_summary(mapping_inputs)
                clo_summary = calculate_mapping_matrix_clo_summary(clos, mapping_inputs)
                req.mapping_matrix_summary = {
                    "cognitiveSummary": cognitive_summary,
                    "cloSummary": clo_summary,
                }
            else:
                cognitive_summary = None
                clo_summary = None
                req.mapping_matrix_summary = None

            tos_preview = None
            if mapping_matrix_complete and course_outcomes_complete:
                tos_preview = build_tos_preview(
                    template_used_for=req.template_used_for,
                    level=req.level or "",
                    clos=clos,
                    rows=mapping_inputs,
                    mid_marks_total=req.mid_sem_exam_marks,
                    final_marks_total=req.final_exam_marks,
                )
                req.tos_snapshot = tos_preview
                req.tos_generated_ok = True
            else:
                req.tos_snapshot = None
                req.tos_generated_ok = False

            req.save(
                update_fields=[
                    "course_outcomes_complete",
                    "mapping_matrix_complete",
                    "mapping_matrix_summary",
                    "tos_snapshot",
                    "tos_generated_ok",
                ]
            )

            signing_meta_after = _tos_signing_meta_bundle(req)
            snap_before = _tos_snapshot_canonical(prior_tos_snapshot)
            snap_after = _tos_snapshot_canonical(req.tos_snapshot)
            if (
                signing_meta_before != signing_meta_after
                or snap_before != snap_after
            ):
                _clear_tos_prepared_signature(req)
                _clear_tos_moderated_signature(req)

            # Handle supporting documents / exam paper uploads (processed above before form validation).
            error = None
            focus_anchor = None
            if _secure_upload_count and package_key_required_for_submit(req):
                focus_anchor = "package-shared-key"

            # Submit if requested
            if request.POST.get("submit_to_moderator"):
                focus_anchor = "submit-actions"
                if req.status != "DRAFT":
                    error = "Only drafts can be submitted to the moderator."
                elif not req.moderator_id:
                    resolved = _resolve_course_assignment_moderator(req)
                    if resolved:
                        req.moderator = resolved
                        req.save(update_fields=["moderator"])
                    else:
                        error = "No moderator is assigned for this course. Ask the Program Coordinator to assign a moderator, then try again."
                elif blocked := submit_to_moderator_blocked_reason(req, request.user, request):
                    error = blocked
                    if "Upload and encrypt" in blocked or "package key" in blocked.lower():
                        focus_anchor = "package-shared-key"
                elif (
                    not has_active_secure_uploads(req)
                    and req.number_of_students_enrolled is None
                ):
                    error = "Please enter and save the number of enrolled students before submitting to the moderator."
                elif not has_active_secure_uploads(req) and not has_key_answers(req):
                    error = "Please upload the key answers / marking scheme PDF before submitting to the moderator."
                elif not has_active_secure_uploads(req) and not has_exam_paper_v1(req):
                    error = "Please upload the exam paper PDF before submitting to the moderator."
                elif (
                    not has_active_secure_uploads(req)
                    and req.number_of_students_enrolled > 20
                    and not has_exam_paper_v2(req)
                ):
                    error = (
                        "Because the enrolled student count is above 20, please upload both exam paper "
                        "Version 1 and Version 2 before submitting to the moderator."
                    )
                elif not req.course_outcomes_complete:
                    error = "Please complete and balance the Course Outcomes step before submitting."
                elif not req.mapping_matrix_complete:
                    error = "Please complete the Mapping Matrix step before submitting."
                elif not req.tos_generated_ok:
                    error = "Unable to generate Table of Specifications preview. Please fix Course Outcomes or Mapping Matrix."
                elif not req.tos_prepared_by_signature_id:
                    error = "Sign the ToS form first."
                elif not (req.section_numbers_text or "").strip() or not req.date_of_examination:
                    missing = []
                    if not (req.section_numbers_text or "").strip():
                        missing.append("Section No(s) (Step 5)")
                    if not req.date_of_examination:
                        missing.append("Date of Examination (Step 5)")
                    error = "Cannot submit yet. Please complete: " + ", ".join(missing) + "."
                else:
                    req.status = "MODERATOR_ASSIGNED"
                    req.submitted_at = timezone.now()
                    req.moderator_assigned_at = timezone.now()
                    req.save(update_fields=["status", "submitted_at", "moderator_assigned_at"])
                    # Create workflow and task for moderator
                    wf = WorkflowInstance.objects.create(
                        workflow_type="EXAM_MODERATION",
                        status="IN_PROGRESS",
                        context={"course_code": req.course_code, "template_used_for": req.template_used_for},
                        created_by=request.user,
                    )
                    req.workflow = wf
                    req.save(update_fields=["workflow"])
                    Task.objects.create(
                        workflow=wf,
                        task_type="EXAM_MODERATION_MODERATOR_REVIEW",
                        title=f"Exam Moderation Mapping Matrix · {req.course_code}",
                        assigned_to=req.moderator,
                    )
                    _audit(request.user, "EXAM_MODERATION_SUBMITTED", "ExamModerationRequest", req.id, after={"status": req.status})
                    return redirect("exam_moderation_list")

            if request.POST.get("submit_to_pc"):
                focus_anchor = "submit-actions"
                if req.status != "MODERATOR_COMPLETED":
                    error = "This moderation is not ready to submit to the Program Coordinator."
                elif not req.moderator_id:
                    error = "No moderator is assigned for this request."
                elif not has_exam_paper_v1(req):
                    error = "Please upload the exam paper before submitting."
                elif not req.course_outcomes_complete:
                    error = "Please complete and balance the Course Outcomes step before submitting."
                elif not req.mapping_matrix_complete:
                    error = "Please complete the Mapping Matrix step before submitting."
                elif not req.tos_generated_ok:
                    error = "Unable to generate Table of Specifications preview. Please fix Course Outcomes or Mapping Matrix."
                elif not req.tos_prepared_by_signature_id:
                    error = "Sign the ToS form first."
                elif not req.tos_moderated_by_signature_id or not _tos_moderated_signature_bundle_matches_request(req):
                    error = "Moderator signature is missing or no longer matches the current ToS. Ask the moderator to sign again."
                elif not req.moderation_form_moderator_signature_id:
                    error = "Moderator Step 5 signature is missing."
                elif not (req.section_numbers_text or "").strip() or not req.date_of_examination:
                    missing = []
                    if not (req.section_numbers_text or "").strip():
                        missing.append("Section No(s) (Step 5)")
                    if not req.date_of_examination:
                        missing.append("Date of Examination (Step 5)")
                    if lecturer_locked:
                        error = (
                            "Cannot submit yet. Missing: "
                            + ", ".join(missing)
                            + ". This package is locked after moderator sign-off. Ask the moderator to return it for revision so you can complete these fields, then have the moderator sign again."
                        )
                    else:
                        error = "Cannot submit yet. Please complete: " + ", ".join(missing) + "."
                else:
                    before_status = req.status
                    req.status = "SUBMITTED_TO_PROGRAM_COORDINATOR"
                    req.save(update_fields=["status"])
                    _ensure_pc_review_task(req)
                    _audit(
                        request.user,
                        "EXAM_MODERATION_SUBMITTED_TO_PC",
                        "ExamModerationRequest",
                        req.id,
                        before={"status": before_status},
                        after={"status": req.status},
                    )
                    return redirect("exam_moderation_list")

            if request.POST.get("resubmit_to_moderator"):
                focus_anchor = "submit-actions"
                if req.owner_id != request.user.id or req.status != "RETURNED_FOR_REVISION":
                    error = "Resubmission to the moderator is not available in the current state."
                elif not req.moderator_id:
                    error = "No moderator is assigned for this request."
                elif blocked := submit_to_moderator_blocked_reason(req, request.user, request):
                    error = blocked
                    if "Upload and encrypt" in blocked or "package key" in blocked.lower():
                        focus_anchor = "package-shared-key"
                elif (
                    not has_active_secure_uploads(req)
                    and req.number_of_students_enrolled is None
                ):
                    error = "Please enter and save the number of enrolled students before submitting to the moderator."
                elif not has_active_secure_uploads(req) and not has_key_answers(req):
                    error = "Please upload the key answers / marking scheme PDF before submitting to the moderator."
                elif not has_active_secure_uploads(req) and not has_exam_paper_v1(req):
                    error = "Please upload the exam paper PDF before submitting to the moderator."
                elif (
                    not has_active_secure_uploads(req)
                    and req.number_of_students_enrolled > 20
                    and not has_exam_paper_v2(req)
                ):
                    error = (
                        "Because the enrolled student count is above 20, please upload both exam paper "
                        "Version 1 and Version 2 before submitting to the moderator."
                    )
                elif not req.course_outcomes_complete:
                    error = "Please complete and balance the Course Outcomes step before resubmitting."
                elif not req.mapping_matrix_complete:
                    error = "Please complete the Mapping Matrix step before resubmitting."
                elif not req.tos_generated_ok:
                    error = "Unable to generate Table of Specifications preview. Please fix Course Outcomes or Mapping Matrix."
                elif not req.tos_prepared_by_signature_id:
                    error = "Sign the ToS form first."
                elif not (req.section_numbers_text or "").strip() or not req.date_of_examination:
                    missing = []
                    if not (req.section_numbers_text or "").strip():
                        missing.append("Section No(s) (Step 5)")
                    if not req.date_of_examination:
                        missing.append("Date of Examination (Step 5)")
                    error = "Cannot resubmit yet. Please complete: " + ", ".join(missing) + "."
                else:
                    _clear_tos_moderated_signature(req)
                    req.status = "MODERATOR_ASSIGNED"
                    req.returned_at = None
                    req.moderator_decision = ""
                    req.moderator_comments = ""
                    req.save(
                        update_fields=[
                            "status",
                            "returned_at",
                            "moderator_decision",
                            "moderator_comments",
                        ]
                    )
                    _create_moderator_review_task(req)
                    _audit(
                        request.user,
                        "EXAM_MODERATION_RESUBMITTED_TO_MODERATOR",
                        "ExamModerationRequest",
                        req.id,
                        after={"moderator_id": req.moderator_id},
                    )
                    return redirect("exam_moderation_list")

            if mapping_error_messages and not error:
                error = " ".join(sorted(set(mapping_error_messages)))
                focus_anchor = focus_anchor or "submit-actions"

            # Use the CLO list and Mapping Matrix we just updated (already has new values in memory)
            clos_rows = list(clos)
            next_add_blank = 1 if len(clos_rows) < 10 else None

            mapping_rows = list(req.mapping_rows.all().order_by("sort_order", "id"))
            mcq_rows = [r for r in mapping_rows if r.question_type == "MCQ_TF_MATCHING"]
            short_rows = [r for r in mapping_rows if r.question_type == "SHORT_ANSWER"]
            long_rows = [r for r in mapping_rows if r.question_type == "LONG_ANSWER"]

            def _pad_rows(rows):
                rows = list(rows)
                if not rows:
                    return [None]
                return rows

            mapping_rows_mcq_rows = _pad_rows(mcq_rows)
            mapping_rows_short_rows = _pad_rows(short_rows)
            mapping_rows_long_rows = _pad_rows(long_rows)

            # "Generate ToS" should save-and-show in one action (no scroll-to-bottom Save required).
            if request.POST.get("generate_tos"):
                if tos_preview:
                    return redirect(
                        reverse("exam_moderation_edit", args=[pk]) + "?generate_tos=1#step4-tos"
                    )
                if not error:
                    error = (
                        "Unable to generate Table of Specifications yet. "
                        "Please complete and balance Course Outcomes (Step 1) and complete the Mapping Matrix (Step 2)."
                    )

            return render(
                request,
                "exam_moderation/edit.html",
                {
                    "request_obj": req,
                    "form": form,
                    "upload_form": upload_form,
                    "upload_form_v2": upload_form_v2,
                    "supporting_form": supporting_form,
                    "clos": clos,
                    "clos_rows": clos_rows,
                    "totals": totals,
                    "next_add_blank": next_add_blank,
                    "mapping_rows_mcq_rows": mapping_rows_mcq_rows,
                    "mapping_rows_short_rows": mapping_rows_short_rows,
                    "mapping_rows_long_rows": mapping_rows_long_rows,
                    "cognitive_summary": cognitive_summary,
                    "clo_summary": clo_summary,
                    "tos_preview": tos_preview,
                    "mapping_review_config": _mapping_review_config(req),
                    "clo_review_display": _clo_review_display(clos, tos_preview),
                    "show_tos_document": False,
                    "tos_signoffs": _get_tos_signoffs(req),
                    "tos_rows_padded": _get_tos_rows_padded(tos_preview),
                    "tos_creator_branch": creator_branch_display(req),
                    "moderation_form_header": build_moderation_form_header_context(req),
                    "moderation_form_step5_readonly": lecturer_locked,
                    **build_step5_moderator_template_context(
                        request, req, moderator_review_page=False
                    ),
                    **build_step5_pc_template_context(
                        request, req, pc_review_page=False, pc_tos_signoff_ok=_pc_tos_signoff_ok(req)
                    ),
                    "lecturer_locked": lecturer_locked,
                    "error": error,
                    "focus_anchor": focus_anchor,
                    "moderator_remarks": list(req.moderator_remarks.all()),
                    **build_package_secret_ui_context(req, request.session, user=request.user),
                    **build_submit_to_moderator_gate_context(req),
                    "secure_exam_paper_v1": secure_paper_ui_fields(req, version=1),
                    "secure_exam_paper_v2": secure_paper_ui_fields(req, version=2),
                    "secure_key_answers": secure_paper_ui_fields(
                        req, version=SecureExamPaper.VERSION_KEY_ANSWERS
                    ),
                },
            )
    else:
        # Pre-fill semester/academic_year when empty so template-change auto-submit validates
        initial = {}
        if not (req.semester or "").strip():
            initial["semester"] = _default_semester_digit()
        if not (req.academic_year or "").strip():
            initial["academic_year"] = _default_academic_year()
        form = (
            ExamModerationEditorForm(instance=req, initial=initial)
            if initial
            else ExamModerationEditorForm(instance=req)
        )
        upload_form = ExamPaperUploadForm()
        upload_form_v2 = ExamPaperVersion2UploadForm()
        supporting_form = SupportingDocumentsUploadForm()
    clos = list(req.clos.all())
    add_blank = int(request.GET.get("add_blank", 0))
    num_blank = add_blank
    clos_rows = (list(clos) + [None] * num_blank)[:10]
    next_add_blank = add_blank + 1 if len(clos_rows) < 10 else None
    # Compute totals for initial GET so footer can show them
    updated_clos: list[CloInput] = [
        CloInput(
            clo_no=c.clo_no,
            clo_text=c.clo_text,
            contact_hours=c.contact_hours,
            included_for=c.included_for,
        )
        for c in clos
    ]
    if updated_clos:
        _, totals = calculate_course_outcomes(
            template_used_for=req.template_used_for,
            mid_marks_total=req.mid_sem_exam_marks,
            final_marks_total=req.final_exam_marks,
            clos=updated_clos,
        )
    else:
        totals = None

    # Mapping Matrix rows for initial GET
    mapping_rows = list(req.mapping_rows.all().order_by("sort_order", "id"))
    mcq_rows = [r for r in mapping_rows if r.question_type == "MCQ_TF_MATCHING"]
    short_rows = [r for r in mapping_rows if r.question_type == "SHORT_ANSWER"]
    long_rows = [r for r in mapping_rows if r.question_type == "LONG_ANSWER"]

    def _pad_rows(rows):
        rows = list(rows)
        if not rows:
            return [None]
        return rows

    mapping_rows_mcq_rows = _pad_rows(mcq_rows)
    mapping_rows_short_rows = _pad_rows(short_rows)
    mapping_rows_long_rows = _pad_rows(long_rows)

    # Derive cognitive/CLO summary and ToS preview from snapshot when available
    cognitive_summary = None
    clo_summary = None
    tos_preview = None
    if req.tos_snapshot:
        tos_preview = req.tos_snapshot
        cognitive_summary = tos_preview.get("cognitiveSummary")
    elif mapping_rows and updated_clos:
        mapping_inputs = [
            MappingRowInput(
                question_type=r.question_type,
                section_label=r.section_label,
                question_no=r.question_no,
                clo_no=r.clo_no,
                cognitive_level=r.cognitive_level,
                marks=float(r.marks),
            )
            for r in mapping_rows
        ]
        cognitive_summary = calculate_mapping_matrix_cognitive_summary(mapping_inputs)
        clo_summary = calculate_mapping_matrix_clo_summary(clos, mapping_inputs)
        tos_preview = build_tos_preview(
            template_used_for=req.template_used_for,
            level=req.level or "",
            clos=clos,
            rows=mapping_inputs,
            mid_marks_total=req.mid_sem_exam_marks,
            final_marks_total=req.final_exam_marks,
        )

    show_tos_document = bool(tos_preview and (lecturer_locked or request.GET.get("generate_tos")))
    tos_signoffs = _get_tos_signoffs(req)
    tos_rows_padded = _get_tos_rows_padded(tos_preview)

    return render(
        request,
        "exam_moderation/edit.html",
        {
            "request_obj": req,
            "form": form,
            "upload_form": upload_form,
            "upload_form_v2": upload_form_v2,
            "supporting_form": supporting_form,
            "clos": clos,
            "clos_rows": clos_rows,
            "totals": totals,
            "next_add_blank": next_add_blank,
            "mapping_rows_mcq_rows": mapping_rows_mcq_rows,
            "mapping_rows_short_rows": mapping_rows_short_rows,
            "mapping_rows_long_rows": mapping_rows_long_rows,
            "cognitive_summary": cognitive_summary,
            "clo_summary": clo_summary,
            "tos_preview": tos_preview,
            "mapping_review_config": _mapping_review_config(req),
            "clo_review_display": _clo_review_display(clos, tos_preview),
            "show_tos_document": show_tos_document,
            "tos_signoffs": tos_signoffs,
            "tos_rows_padded": tos_rows_padded,
            "tos_creator_branch": creator_branch_display(req),
            "moderation_form_header": build_moderation_form_header_context(req),
            "moderation_form_step5_readonly": lecturer_locked,
            **build_step5_moderator_template_context(
                request, req, moderator_review_page=False
            ),
            **build_step5_pc_template_context(
                request, req, pc_review_page=False, pc_tos_signoff_ok=_pc_tos_signoff_ok(req)
            ),
            "lecturer_locked": lecturer_locked,
            "error": None,
            "moderator_remarks": list(req.moderator_remarks.all()),
            **build_package_secret_ui_context(req, request.session, user=request.user),
            **build_submit_to_moderator_gate_context(req),
            "secure_exam_paper_v1": secure_paper_ui_fields(req, version=1),
            "secure_exam_paper_v2": secure_paper_ui_fields(req, version=2),
            "secure_key_answers": secure_paper_ui_fields(
                req, version=SecureExamPaper.VERSION_KEY_ANSWERS
            ),
        },
    )


@login_required
@require_POST
def exam_moderation_sign_tos(request, pk):
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related("tos_prepared_by_signature"),
        pk=pk,
    )
    if req.owner_id != request.user.id or req.status not in ("DRAFT", "RETURNED_FOR_REVISION"):
        return HttpResponseForbidden("Not allowed.")
    if not req.tos_generated_ok:
        messages.error(request, "Generate the Table of Specifications before signing.")
        return redirect(reverse("exam_moderation_edit", args=[pk]) + "?generate_tos=1#step4-tos")

    uploaded = request.FILES.get("signature_file")
    if uploaded:
        if not (uploaded.content_type or "").lower().startswith("image/"):
            messages.error(request, "Please upload an image file for your signature.")
            return redirect(reverse("exam_moderation_edit", args=[pk]) + "?generate_tos=1#step4-tos")
        try:
            data = uploaded.read()
        except Exception:
            messages.error(request, "Unable to read uploaded signature file.")
            return redirect(reverse("exam_moderation_edit", args=[pk]) + "?generate_tos=1#step4-tos")
        original_name = uploaded.name or "signature"
        filename = original_name
    else:
        raw = (request.POST.get("signature_data") or "").strip()
        if not raw:
            messages.error(request, "Draw your signature or upload a signature image before saving.")
            return redirect(reverse("exam_moderation_edit", args=[pk]) + "?generate_tos=1#step4-tos")
        if raw.startswith("data:image/"):
            raw = raw.split(",", 1)[-1]
        try:
            data = base64.b64decode(raw)
        except Exception:
            messages.error(request, "Invalid signature data.")
            return redirect(reverse("exam_moderation_edit", args=[pk]) + "?generate_tos=1#step4-tos")
        filename = "tos_signature.png"
        original_name = "tos_signature.png"
    if len(data) < 32:
        messages.error(request, "Signature is too small.")
        return redirect(reverse("exam_moderation_edit", args=[pk]) + "?generate_tos=1#step4-tos")
    old_id = req.tos_prepared_by_signature_id
    art = Artifact.objects.create(
        artifact_type="TOS_PREPARED_BY_SIGNATURE",
        workflow=None,
        uploaded_by=request.user,
        file=ContentFile(data, name=filename),
        original_name=original_name,
    )
    req.tos_prepared_by_signature = art
    req.save(update_fields=["tos_prepared_by_signature"])
    if old_id:
        Artifact.objects.filter(pk=old_id).delete()
    messages.success(request, "ToS signature saved.")
    return redirect(reverse("exam_moderation_edit", args=[pk]) + "?generate_tos=1#step4-tos")


@login_required
@require_POST
def exam_moderation_pc_sign_tos(request, pk):
    """Program Coordinator signs Step 4 ToS (Approved by), after the moderator sends the package."""
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related(
            "tos_prepared_by_signature",
            "tos_moderated_by_signature",
            "tos_approved_by_pc_signature",
        ),
        pk=pk,
    )
    if not _pc_may_sign_tos(request, req):
        return HttpResponseForbidden("Not allowed.")
    raw = (request.POST.get("signature_data") or "").strip()
    if not raw:
        messages.error(request, "Draw your signature before saving.")
        return redirect(reverse("exam_moderation_review", args=[pk]) + "#step4-tos")
    if raw.startswith("data:image/"):
        raw = raw.split(",", 1)[-1]
    try:
        data = base64.b64decode(raw)
    except Exception:
        messages.error(request, "Invalid signature data.")
        return redirect(reverse("exam_moderation_review", args=[pk]) + "#step4-tos")
    if len(data) < 32:
        messages.error(request, "Signature is too small.")
        return redirect(reverse("exam_moderation_review", args=[pk]) + "#step4-tos")
    old_id = req.tos_approved_by_pc_signature_id
    bundle = _tos_signing_bundle(req)
    art = Artifact.objects.create(
        artifact_type="TOS_APPROVED_BY_PC_SIGNATURE",
        workflow=None,
        uploaded_by=request.user,
        file=ContentFile(data, name="tos_pc_approved_signature.png"),
        original_name="tos_pc_approved_signature.png",
        metadata={"tos_signing_bundle": bundle},
    )
    req.tos_approved_by_pc_signature = art
    req.tos_pc_signed_at = timezone.now()
    req.save(update_fields=["tos_approved_by_pc_signature", "tos_pc_signed_at"])
    if old_id:
        Artifact.objects.filter(pk=old_id).delete()
    messages.success(request, "Program Coordinator ToS signature saved (Approved by).")
    return redirect(reverse("exam_moderation_review", args=[pk]) + "#step4-tos")


@login_required
@require_http_methods(["GET", "POST"])
def exam_moderation_review(request, pk):
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related(
            "created_by",
            "created_by__staff_profile",
            "owner",
            "owner__staff_profile",
            "exam_paper_artifact",
            "tos_prepared_by_signature",
            "tos_moderated_by_signature",
            "tos_approved_by_pc_signature",
            "moderation_form_moderator_signature",
            "moderation_form_pc_signature",
        ).prefetch_related("mapping_rows"),
        pk=pk,
    )
    if req.program_coordinator_id != request.user.id:
        return redirect("exam_moderation_list")

    clos = list(req.clos.all())
    totals = _compute_totals_for_request(req, clos)
    readonly_mx_tos = _readonly_mapping_and_tos_context(req, clos)

    if request.method == "POST":
        # Assign moderator
        moderator_id = request.POST.get("moderator_user_id")
        if moderator_id:
            moderator = get_object_or_404(StaffProfile, user__id=moderator_id).user
            req.moderator = moderator
            req.status = "MODERATOR_ASSIGNED"
            req.moderator_assigned_at = timezone.now()
            req.save(update_fields=["moderator", "status", "moderator_assigned_at"])
            if req.workflow:
                Task.objects.create(
                    workflow=req.workflow,
                    task_type="EXAM_MODERATION_MODERATOR_REVIEW",
                    title=f"Exam Moderation Mapping Matrix · {req.course_code}",
                    assigned_to=moderator,
                )
            _audit(request.user, "EXAM_MODERATION_MODERATOR_ASSIGNED", "ExamModerationRequest", req.id, after={"moderator": moderator.id})
            return redirect("exam_moderation_list")

    # PC review page: metadata, CLOs, controlled exam paper access, moderator assignment when none yet
    staff_profiles = StaffProfile.objects.select_related("user").order_by("name")
    pc_exam_paper = _pc_exam_paper_ui_context(req, request.user)
    ctx = {
        "request_obj": req,
        "clos": clos,
        "totals": totals,
        "staff_profiles": staff_profiles,
        "show_assign_moderator": False,
        "pc_exam_paper": pc_exam_paper,
        "show_moderator_acceptance_panel": False,
        "moderator_tos_signature_stale": False,
        "moderator_may_send_to_pc": False,
        "viewer_is_pc": True,
        "viewer_is_lecturer": False,
        "moderation_form_header": build_moderation_form_header_context(req),
        "moderation_form_step5_readonly": True,
        **build_step5_moderator_template_context(request, req, moderator_review_page=False),
        **build_step5_pc_template_context(
            request, req, pc_review_page=True, pc_tos_signoff_ok=_pc_tos_signoff_ok(req)
        ),
        **_pc_tos_ui_context(request, req, moderator_review_page=False),
        "package_unlock_available": uses_shared_package_secret(req),
        "package_unlock_url": reverse("exam_moderation_package_unlock", args=[req.pk])
        if uses_shared_package_secret(req)
        else "",
        "package_session_unlocked": is_package_unlocked(request.session, req, request.user.id),
        "secure_exam_paper_v1": secure_paper_ui_fields(req, version=1),
        "secure_exam_paper_v2": secure_paper_ui_fields(req, version=2),
        "secure_key_answers": secure_paper_ui_fields(
            req, version=SecureExamPaper.VERSION_KEY_ANSWERS
        ),
    }
    ctx.update(readonly_mx_tos)
    ctx.update(build_pc_review_banner_context(req))
    ctx.update(build_pc_delegation_review_context(request.user, req))
    enrich_submission_files_review_context(request, req, ctx, audit_fn=_audit)
    return render(request, "exam_moderation/review.html", ctx)


@login_required
@require_POST
def exam_moderation_assign_deputy_pc(request, pk):
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related("program_coordinator", "program_coordinator__staff_profile"),
        pk=pk,
    )
    if req.program_coordinator_id != request.user.id:
        return HttpResponseForbidden("Not allowed.")
    try:
        deputy_user_id = int(request.POST.get("deputy_pc_user") or 0)
    except (TypeError, ValueError):
        deputy_user_id = 0
    if not deputy_user_id:
        messages.error(request, "Select a Deputy Program Coordinator.")
        return redirect(reverse("exam_moderation_review", args=[pk]))
    try:
        reassign_exam_pc_review_to_deputy(req, request.user, deputy_user_id)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(reverse("exam_moderation_review", args=[pk]))
    messages.success(request, "Deputy Program Coordinator assigned.")
    return redirect(reverse("exam_moderation_review", args=[pk]))


@login_required
@require_GET
def exam_moderation_moderator_view(request, pk):
    """Read-only view for the assigned moderator while in moderator review."""
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related(
            "created_by",
            "created_by__staff_profile",
            "owner",
            "owner__staff_profile",
            "exam_paper_artifact",
            "tos_prepared_by_signature",
            "tos_moderated_by_signature",
            "tos_approved_by_pc_signature",
            "moderation_form_moderator_signature",
            "moderation_form_pc_signature",
        ).prefetch_related("mapping_rows"),
        pk=pk,
    )
    if req.moderator_id != request.user.id:
        return redirect("exam_moderation_list")
    if req.status != "MODERATOR_ASSIGNED":
        messages.info(request, "This moderation is not currently with the moderator for review.")
        return redirect("exam_moderation_list")
    clos = list(req.clos.all())
    totals = _compute_totals_for_request(req, clos)
    readonly_mx_tos = _readonly_mapping_and_tos_context(req, clos)
    mod_paper = _moderator_exam_paper_ui_context(req, request.user)
    mod_tos_stale = bool(
        req.tos_moderated_by_signature_id and not _tos_moderated_signature_bundle_matches_request(req)
    )
    ctx = {
        "request_obj": req,
        "clos": clos,
        "totals": totals,
        "staff_profiles": [],
        "show_assign_moderator": False,
        "moderator_view": True,
        "pc_exam_paper": None,
        "moderator_exam_paper": mod_paper,
        "show_moderator_acceptance_panel": True,
        "moderator_tos_signature_stale": mod_tos_stale,
        "moderator_may_send_to_pc": False,
        "moderation_form_header": build_moderation_form_header_context(req),
        "moderation_form_step5_readonly": True,
        **build_step5_moderator_template_context(request, req, moderator_review_page=True),
        **build_step5_pc_template_context(
            request, req, pc_review_page=False, pc_tos_signoff_ok=_pc_tos_signoff_ok(req)
        ),
        **_pc_tos_ui_context(request, req, moderator_review_page=True),
    }
    ctx.update(readonly_mx_tos)
    ctx["key_answers_links"] = exam_paper_submission_links(req, "key_answers")
    ctx["exam_paper_v1_links"] = exam_paper_submission_links(req, "exam_paper_v1")
    ctx["exam_paper_v2_links"] = exam_paper_submission_links(req, "exam_paper_v2")
    ctx["package_unlock_available"] = uses_shared_package_secret(req)
    ctx["package_unlock_url"] = (
        reverse("exam_moderation_package_unlock", args=[req.pk])
        if uses_shared_package_secret(req)
        else ""
    )
    ctx["package_session_unlocked"] = is_package_unlocked(request.session, req, request.user.id)
    return render(request, "exam_moderation/review.html", ctx)


@login_required
@require_POST
def exam_moderation_moderator_step5_save(request, pk):
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related("moderation_form_moderator_signature"),
        pk=pk,
    )
    if req.moderator_id != request.user.id or req.status != "MODERATOR_ASSIGNED":
        return HttpResponseForbidden("Not allowed.")
    if req.moderation_form_moderator_signature_id:
        messages.error(request, "The Moderation Form moderator section is signed and locked.")
        return redirect("exam_moderation_moderator_view", pk=pk)
    req.moderation_form_moderator_remarks = (request.POST.get("moderation_form_moderator_remarks") or "").strip()
    req.save(update_fields=["moderation_form_moderator_remarks"])
    messages.success(request, "Remarks saved.")
    return redirect("exam_moderation_moderator_view", pk=pk)


@login_required
@require_POST
def exam_moderation_moderator_step5_sign(request, pk):
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related("moderation_form_moderator_signature"),
        pk=pk,
    )
    if req.moderator_id != request.user.id or req.status != "MODERATOR_ASSIGNED":
        return HttpResponseForbidden("Not allowed.")
    if req.moderation_form_moderator_signature_id:
        messages.error(request, "The Moderation Form is already signed.")
        return redirect("exam_moderation_moderator_view", pk=pk)
    req.moderation_form_moderator_remarks = (request.POST.get("moderation_form_moderator_remarks") or "").strip()
    req.save(update_fields=["moderation_form_moderator_remarks"])
    raw = (request.POST.get("signature_data") or "").strip()
    if not raw:
        messages.error(request, "Draw your signature before signing the Moderation Form.")
        return redirect("exam_moderation_moderator_view", pk=pk)
    if raw.startswith("data:image/"):
        raw = raw.split(",", 1)[-1]
    try:
        data = base64.b64decode(raw)
    except Exception:
        messages.error(request, "Invalid signature data.")
        return redirect("exam_moderation_moderator_view", pk=pk)
    if len(data) < 32:
        messages.error(request, "Signature is too small.")
        return redirect("exam_moderation_moderator_view", pk=pk)
    art = Artifact.objects.create(
        artifact_type="MODERATION_FORM_MODERATOR_SIGNATURE",
        workflow=None,
        uploaded_by=request.user,
        file=ContentFile(data, name="moderation_form_moderator_signature.png"),
        original_name="moderation_form_moderator_signature.png",
        metadata={},
    )
    req.moderation_form_moderator_signature = art
    req.moderation_form_moderator_signed_at = timezone.now()
    req.save()
    messages.success(request, "Moderation Form signed (moderator).")
    return redirect("exam_moderation_moderator_view", pk=pk)


@login_required
@require_POST
def exam_moderation_pc_step5_save(request, pk):
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related("moderation_form_pc_signature"),
        pk=pk,
    )
    if not _pc_may_edit_moderation_form_step5(request, req):
        return HttpResponseForbidden("Not allowed.")
    req.moderation_form_pc_remarks = (request.POST.get("moderation_form_pc_remarks") or "").strip()
    req.save(update_fields=["moderation_form_pc_remarks"])
    messages.success(request, "Remarks saved.")
    return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")


@login_required
@require_POST
def exam_moderation_pc_step5_sign(request, pk):
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related("moderation_form_pc_signature"),
        pk=pk,
    )
    if not _pc_may_edit_moderation_form_step5(request, req):
        return HttpResponseForbidden("Not allowed.")
    pc_checklist = parse_pc_checklist_from_post(request.POST)
    pc_checklist_error = step5_pc.pc_checklist_signoff_error_message(pc_checklist)
    if pc_checklist_error:
        messages.error(request, pc_checklist_error)
        return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")

    remarks = (request.POST.get("moderation_form_pc_remarks") or "").strip()
    if not remarks:
        messages.error(request, "Please enter Program Coordinator remarks (Step 5) before signing.")
        return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")

    uploaded = request.FILES.get("signature_file")
    if uploaded:
        if not (uploaded.content_type or "").lower().startswith("image/"):
            messages.error(request, "Please upload an image file for your signature.")
            return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")
        try:
            data = uploaded.read()
        except Exception:
            messages.error(request, "Unable to read uploaded signature file.")
            return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")
        filename = uploaded.name or "pc_signature"
        original_name = uploaded.name or "pc_signature"
    else:
        raw = (request.POST.get("signature_data") or "").strip()
        if not raw:
            messages.error(request, "Draw your signature or upload a signature image before signing.")
            return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")
        if raw.startswith("data:image/"):
            raw = raw.split(",", 1)[-1]
        try:
            data = base64.b64decode(raw)
        except Exception:
            messages.error(request, "Invalid signature data.")
            return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")
        filename = "moderation_form_pc_signature.png"
        original_name = "moderation_form_pc_signature.png"

    if len(data) < 32:
        messages.error(request, "Signature is too small.")
        return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")

    req.moderation_form_pc_checklist = pc_checklist
    req.moderation_form_pc_remarks = remarks
    req.save(update_fields=["moderation_form_pc_checklist", "moderation_form_pc_remarks"])
    art = Artifact.objects.create(
        artifact_type="MODERATION_FORM_PC_SIGNATURE",
        workflow=None,
        uploaded_by=request.user,
        file=ContentFile(data, name=filename),
        original_name=original_name,
        metadata={},
    )
    req.moderation_form_pc_signature = art
    req.moderation_form_pc_signed_at = timezone.now()
    req.status = "MODERATION_APPROVED"
    req.approved_at = timezone.now()
    req.save(
        update_fields=[
            "moderation_form_pc_signature",
            "moderation_form_pc_signed_at",
            "status",
            "approved_at",
        ]
    )
    _complete_exam_moderation_on_pc_final_approval(req, actor=request.user)
    _audit(
        request.user,
        "EXAM_MODERATION_PC_STEP5_SIGNED",
        "ExamModerationRequest",
        req.id,
        after={
            "moderation_package_complete": True,
            "signed_at": req.moderation_form_pc_signed_at.isoformat(),
            "status": req.status,
        },
    )
    messages.success(request, "Moderation Form signed (Program Coordinator). Moderation is approved.")
    return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")


@login_required
@require_POST
def exam_moderation_pc_sign_package(request, pk):
    """
    Program Coordinator signs once; same signature is applied to:
    - Step 4 ToS (Approved by)
    - Step 5 Moderation Form (PC signature)
    """
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related(
            "workflow",
            "tos_prepared_by_signature",
            "tos_moderated_by_signature",
            "tos_approved_by_pc_signature",
            "moderation_form_moderator_signature",
            "moderation_form_pc_signature",
        ),
        pk=pk,
    )
    if req.program_coordinator_id != request.user.id or not status_is_pc_package_review(req.status):
        return HttpResponseForbidden("Not allowed.")
    if not req.moderation_form_moderator_signature_id:
        messages.error(request, "The assigned moderator must complete and sign Step 5 before you can sign.")
        return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")
    if not req.tos_generated_ok or not req.tos_prepared_by_signature_id or not req.tos_moderated_by_signature_id:
        messages.error(request, "The ToS must be generated and signed by the lecturer and moderator before you can sign.")
        return redirect(reverse("exam_moderation_review", args=[pk]) + "#step4-tos")
    if not _tos_moderated_signature_bundle_matches_request(req):
        messages.error(
            request,
            "Moderator signature is missing or no longer matches the current ToS. Ask the moderator to sign again.",
        )
        return redirect(reverse("exam_moderation_review", args=[pk]) + "#step4-tos")

    pc_checklist = parse_pc_checklist_from_post(request.POST)
    pc_checklist_error = step5_pc.pc_checklist_signoff_error_message(pc_checklist)
    if pc_checklist_error:
        messages.error(request, pc_checklist_error)
        return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")

    remarks = (request.POST.get("moderation_form_pc_remarks") or "").strip()
    if not remarks:
        messages.error(request, "Please enter Program Coordinator remarks (Step 5) before signing.")
        return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")

    uploaded = request.FILES.get("signature_file")
    if uploaded:
        if not (uploaded.content_type or "").lower().startswith("image/"):
            messages.error(request, "Please upload an image file for your signature.")
            return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")
        try:
            data = uploaded.read()
        except Exception:
            messages.error(request, "Unable to read uploaded signature file.")
            return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")
        filename = uploaded.name or "pc_signature"
        original_name = uploaded.name or "pc_signature"
    else:
        raw = (request.POST.get("signature_data") or "").strip()
        if not raw:
            messages.error(request, "Draw your signature or upload a signature image before signing.")
            return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")
        if raw.startswith("data:image/"):
            raw = raw.split(",", 1)[-1]
        try:
            data = base64.b64decode(raw)
        except Exception:
            messages.error(request, "Invalid signature data.")
            return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")
        filename = "pc_signature.png"
        original_name = "pc_signature.png"

    if len(data) < 32:
        messages.error(request, "Signature is too small.")
        return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")

    old_tos_id = req.tos_approved_by_pc_signature_id
    old_mf_id = req.moderation_form_pc_signature_id
    bundle = _tos_signing_bundle(req)
    art_tos = Artifact.objects.create(
        artifact_type="TOS_APPROVED_BY_PC_SIGNATURE",
        workflow=None,
        uploaded_by=request.user,
        file=ContentFile(data, name=filename),
        original_name=original_name,
        metadata={"tos_signing_bundle": bundle},
    )
    art_mf = Artifact.objects.create(
        artifact_type="MODERATION_FORM_PC_SIGNATURE",
        workflow=None,
        uploaded_by=request.user,
        file=ContentFile(data, name=filename),
        original_name=original_name,
        metadata={},
    )

    now = timezone.now()
    req.tos_approved_by_pc_signature = art_tos
    req.tos_pc_signed_at = now
    req.moderation_form_pc_signature = art_mf
    req.moderation_form_pc_signed_at = now
    req.moderation_form_pc_checklist = pc_checklist
    req.moderation_form_pc_remarks = remarks
    req.status = "MODERATION_APPROVED"
    req.approved_at = now
    req.save(
        update_fields=[
            "tos_approved_by_pc_signature",
            "tos_pc_signed_at",
            "moderation_form_pc_signature",
            "moderation_form_pc_signed_at",
            "moderation_form_pc_checklist",
            "moderation_form_pc_remarks",
            "status",
            "approved_at",
        ]
    )

    for old_id in {old_tos_id, old_mf_id}:
        if old_id and old_id not in {art_tos.id, art_mf.id}:
            Artifact.objects.filter(pk=old_id).delete()

    _complete_exam_moderation_on_pc_final_approval(req, actor=request.user)
    _audit(
        request.user,
        "EXAM_MODERATION_PC_SIGNED_PACKAGE",
        "ExamModerationRequest",
        req.id,
        after={"status": req.status},
    )
    messages.success(request, "Signed. Moderation is approved.")
    return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")


@login_required
@require_POST
def exam_moderation_pc_return_for_correction(request, pk):
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related("workflow"),
        pk=pk,
    )
    if req.program_coordinator_id != request.user.id or not status_is_pc_package_review(req.status):
        return HttpResponseForbidden("Not allowed.")
    remarks = (request.POST.get("pc_return_remarks") or "").strip()
    if not remarks:
        messages.error(request, "Please enter return remarks before returning the moderation request.")
        return redirect(reverse("exam_moderation_review", args=[pk]) + "#step5-moderation-form")

    # Keep checklist/remarks for visibility, but clear signatures so moderation must be re-reviewed.
    _clear_moderation_form_moderator_signature_only(req)
    _clear_tos_moderated_signature(req)
    req.moderation_form_pc_remarks = remarks
    req.status = "RETURNED_FOR_REVISION"
    req.returned_at = timezone.now()
    req.save(update_fields=["moderation_form_pc_remarks", "status", "returned_at"])
    clear_package_unlock_session(request.session, req_id=req.pk)
    clear_legacy_paper_unlock_session(request.session)
    grant_ids, handoff_ids = revoke_access_grants_for_request(
        req,
        revoked_by=request.user,
        reason="pc_return",
        roles=(
            SecureExamPaperAccessGrant.ROLE_MODERATOR,
            SecureExamPaperAccessGrant.ROLE_PROGRAM_COORDINATOR,
        ),
    )
    if grant_ids or handoff_ids:
        _audit(
            request.user,
            "EXAM_PAPER_ACCESS_REVOKED_ON_RETURN",
            "ExamModerationRequest",
            req.id,
            after={
                "moderation_request_id": req.pk,
                "grant_ids": grant_ids,
                "handoff_ids": handoff_ids,
                "course_code": req.course_code,
            },
        )
    for hid in handoff_ids:
        _audit(
            request.user,
            "EXAM_PAPER_KEY_HANDOFF_REVOKED",
            "SecureExamPaperKeyHandoff",
            hid,
            after={
                "moderation_request_id": req.pk,
                "handoff_id": hid,
                "course_code": req.course_code,
            },
        )
    _audit(
        request.user,
        "EXAM_MODERATION_PC_RETURNED_FOR_CORRECTION",
        "ExamModerationRequest",
        req.id,
        after={"remarks_excerpt": remarks[:500]},
    )
    messages.success(request, "Returned for correction.")
    return redirect("exam_moderation_list")


@login_required
@require_GET
def exam_moderation_moderation_form_docx_export(request, pk):
    """
    Test-only: download filled Moderation Form .docx for owner or Program Coordinator
    when the request is fully approved.
    """
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related(
            "owner",
            "program_coordinator",
            "moderator",
            "moderator__staff_profile",
            "program_coordinator__staff_profile",
            "moderation_form_moderator_signature",
            "moderation_form_pc_signature",
        ),
        pk=pk,
    )
    if req.status != "MODERATION_APPROVED":
        return HttpResponseForbidden("Export is only available when moderation is approved.")
    if req.owner_id != request.user.id and req.program_coordinator_id != request.user.id:
        return HttpResponseForbidden("Not allowed.")
    try:
        docx_bytes = generate_moderation_form_docx_bytes(req)
    except FileNotFoundError:
        raise Http404(
            "Moderation Form template file is not available. Ask an administrator to install the template."
        ) from None
    safe_code = "".join(
        c if c.isalnum() or c in "-_" else "_" for c in (req.course_code or "moderation")
    )
    filename = f"ModerationForm-{safe_code}.docx"
    response = HttpResponse(
        docx_bytes,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
@require_GET
def exam_moderation_exam_paper_signed_pdf_export(request, pk):
    """
    Download the uploaded exam paper PDF with footer initials:
    - Page 1: Moderator + PC initials
    - Page 2+: Moderator initials

    Available after moderation is approved.
    Legacy non-secure uploads only; secure uploads use final approved package export.
    """
    from .final_export import request_has_secure_exam_storage
    from .paper_access import is_encrypted_exam_paper

    req = get_object_or_404(
        ExamModerationRequest.objects.select_related(
            "owner",
            "program_coordinator",
            "moderator",
            "moderator__staff_profile",
            "program_coordinator__staff_profile",
            "exam_paper_artifact",
        ),
        pk=pk,
    )
    if req.status != "MODERATION_APPROVED":
        return HttpResponseForbidden("Export is only available when moderation is approved.")
    if request.user.id not in {req.owner_id, req.program_coordinator_id, req.moderator_id}:
        return HttpResponseForbidden("Not allowed.")
    if is_encrypted_exam_paper(req, 1) or request_has_secure_exam_storage(req):
        messages.info(request, "Use the final approved package download.")
        if request.user.id == req.owner_id:
            return redirect(reverse("exam_moderation_edit", args=[pk]))
        return redirect(reverse("exam_moderation_review", args=[pk]))
    if not has_exam_paper_v1(req):
        raise Http404("No exam paper uploaded.")
    if not req.moderation_form_moderator_signature_id or not req.moderation_form_pc_signature_id:
        return HttpResponseForbidden("Signatures are required before exporting a signed exam paper.")

    try:
        pdf_bytes = read_exam_paper_plain_bytes_approved(req, version=1)
    except SecurePaperAccessError as exc:
        raise Http404("No exam paper uploaded.") from exc

    mod_name = (
        getattr(getattr(req.moderator, "staff_profile", None), "name", None)
        or req.moderator.get_full_name()
        or req.moderator.username
    )
    pc_name = (
        getattr(getattr(req.program_coordinator, "staff_profile", None), "name", None)
        or req.program_coordinator.get_full_name()
        or req.program_coordinator.username
    )

    stamped = stamp_exam_paper_initials(
        pdf_bytes,
        moderator_name=mod_name or "",
        program_coordinator_name=pc_name or "",
    )

    safe_code = "".join(
        c if c.isalnum() or c in "-_" else "_" for c in (req.course_code or "exam")
    )
    filename = f"ExamPaper-Signed-{safe_code}.pdf"
    response = HttpResponse(stamped, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
@require_GET
def exam_moderation_final_export_page(request, pk):
    """HoU read-only final export page (EM-SEC-4E). Lecturers use the edit/review page."""
    from .final_export import ACTOR_HOU, final_export_actor_type

    req = get_object_or_404(ExamModerationRequest, pk=pk)
    if final_export_actor_type(req, request.user) != ACTOR_HOU:
        return redirect("exam_moderation_history")

    ctx = {
        "request_obj": req,
        "viewer_is_hou": True,
    }
    enrich_submission_files_review_context(request, req, ctx, audit_fn=_audit)
    return render(request, "exam_moderation/final_export.html", ctx)


@login_required
@require_GET
def exam_moderation_final_package_download(request, pk):
    """One-time final approved exam package for lecturer or HoU (EM-SEC-4C / EM-SEC-4E)."""
    from django.db import transaction

    from .final_export import (
        PURGE_REASON_BOTH_DOWNLOADED,
        both_final_export_actors_downloaded,
        build_final_package_zip_bytes,
        check_final_export_download,
        final_export_actor_type,
        final_export_redirect_url,
        mark_final_export_downloaded,
        purge_if_final_export_window_expired,
        purge_secure_uploads_after_final_export,
    )

    req = get_object_or_404(ExamModerationRequest, pk=pk)
    purge_if_final_export_window_expired(req, actor=request.user, audit_fn=_audit)
    req.refresh_from_db()

    allowed, message = check_final_export_download(req, request.user)
    if not allowed:
        messages.error(request, message)
        return redirect(final_export_redirect_url(req, request.user))

    zip_bytes = b""
    filename = "Final_Exam_Package.zip"
    included: list[str] = []
    missing: list[dict] = []
    actor_type = final_export_actor_type(req, request.user)

    with transaction.atomic():
        req = ExamModerationRequest.objects.select_for_update().get(pk=pk)
        purge_if_final_export_window_expired(req, actor=request.user, audit_fn=_audit)
        req.refresh_from_db()
        allowed, message = check_final_export_download(req, request.user)
        if not allowed:
            messages.error(request, message)
            return redirect(final_export_redirect_url(req, request.user))

        actor_type = final_export_actor_type(req, request.user)
        zip_bytes, filename, included, missing = build_final_package_zip_bytes(
            req,
            request.user,
            actor_type=actor_type,
        )
        mark_final_export_downloaded(req, user=request.user, actor_type=actor_type)
        req.refresh_from_db()
        if both_final_export_actors_downloaded(req):
            purge_secure_uploads_after_final_export(
                req,
                actor=request.user,
                audit_fn=_audit,
                reason=PURGE_REASON_BOTH_DOWNLOADED,
                included_documents=included,
                missing_documents=missing,
            )

    downloaded_at = (
        req.final_export_lecturer_downloaded_at
        if actor_type == "LECTURER"
        else req.final_export_hou_downloaded_at
    )
    _audit(
        request.user,
        "EXAM_FINAL_EXPORT_DOWNLOADED",
        "ExamModerationRequest",
        pk,
        after={
            "moderation_request_id": pk,
            "course_code": req.course_code,
            "course_title": req.course_title,
            "status": req.status,
            "actor_type": actor_type,
            "downloaded_at": downloaded_at.isoformat() if downloaded_at else None,
            "actor_id": request.user.pk,
            "included_documents": included,
            "missing_documents": missing,
            "export_available_until": (
                req.final_export_available_until.isoformat()
                if req.final_export_available_until
                else None
            ),
        },
    )

    response = HttpResponse(zip_bytes, content_type="application/zip")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
@require_GET
def exam_moderation_tos_docx_export(request, pk):
    """
    Download filled ToS (.docx) for owner, Program Coordinator, or moderator
    when the moderation is approved.
    """
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related(
            "owner",
            "program_coordinator",
            "moderator",
            "tos_prepared_by_signature",
            "tos_moderated_by_signature",
            "tos_approved_by_pc_signature",
        ),
        pk=pk,
    )
    if req.status != "MODERATION_APPROVED":
        return HttpResponseForbidden("Export is only available when moderation is approved.")
    if request.user.id not in {req.owner_id, req.program_coordinator_id, req.moderator_id}:
        return HttpResponseForbidden("Not allowed.")
    if not req.tos_snapshot:
        return HttpResponseForbidden("No ToS snapshot is available for export.")
    try:
        docx_bytes = generate_tos_docx_bytes(req)
    except FileNotFoundError:
        raise Http404(
            "ToS template file is not available. Ask an administrator to install the template."
        ) from None
    safe_code = "".join(c if c.isalnum() or c in "-_" else "_" for c in (req.course_code or "tos"))
    filename = f"ToS-{safe_code}.docx"
    response = HttpResponse(
        docx_bytes,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response

@login_required
@require_POST
def exam_moderation_moderator_return_to_lecturer(request, pk):
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related("workflow"),
        pk=pk,
    )
    if req.moderator_id != request.user.id or req.status != "MODERATOR_ASSIGNED":
        return HttpResponseForbidden("Not allowed.")
    remarks = (request.POST.get("remarks") or "").strip()
    if not remarks:
        messages.error(request, "Please enter return remarks before returning the moderation request.")
        return redirect("exam_moderation_moderator_view", pk=pk)
    mod_checklist = parse_checklist_from_post(request.POST)
    if not any(v in ("YES", "NO") for v in mod_checklist.values()):
        messages.error(
            request,
            "Please complete at least one moderator checklist item before returning the moderation request.",
        )
        return redirect("exam_moderation_moderator_view", pk=pk)
    req.moderation_form_moderator_checklist = mod_checklist
    req.moderation_form_moderator_remarks = remarks
    req.save(update_fields=["moderation_form_moderator_checklist", "moderation_form_moderator_remarks"])
    ExamModerationModeratorRemark.objects.create(
        exam_moderation_request=req,
        body=remarks,
        created_by=request.user,
    )
    req.status = "RETURNED_FOR_REVISION"
    req.moderator_decision = "RETURNED"
    req.moderator_comments = remarks
    req.returned_at = timezone.now()
    req.save(
        update_fields=[
            "status",
            "moderator_decision",
            "moderator_comments",
            "returned_at",
        ]
    )
    _complete_open_moderator_review_tasks(req)
    clear_package_unlock_session(request.session, req_id=req.pk)
    clear_legacy_paper_unlock_session(request.session)
    grant_ids, handoff_ids = revoke_access_grants_for_request(
        req,
        revoked_by=request.user,
        reason="moderator_return",
        roles=(
            SecureExamPaperAccessGrant.ROLE_MODERATOR,
            SecureExamPaperAccessGrant.ROLE_PROGRAM_COORDINATOR,
        ),
    )
    if grant_ids or handoff_ids:
        _audit(
            request.user,
            "EXAM_PAPER_ACCESS_REVOKED_ON_RETURN",
            "ExamModerationRequest",
            req.id,
            after={
                "moderation_request_id": req.pk,
                "grant_ids": grant_ids,
                "handoff_ids": handoff_ids,
                "course_code": req.course_code,
            },
        )
    for hid in handoff_ids:
        _audit(
            request.user,
            "EXAM_PAPER_KEY_HANDOFF_REVOKED",
            "SecureExamPaperKeyHandoff",
            hid,
            after={
                "moderation_request_id": req.pk,
                "handoff_id": hid,
                "course_code": req.course_code,
            },
        )
    _audit(
        request.user,
        "EXAM_MODERATION_MODERATOR_RETURNED_TO_LECTURER",
        "ExamModerationRequest",
        req.id,
        after={"remarks_excerpt": remarks[:500]},
    )
    messages.success(request, "The moderation has been returned to the lecturer with your remarks.")
    return redirect("exam_moderation_list")


@login_required
@require_POST
def exam_moderation_moderator_sign_package(request, pk):
    """
    Moderator signs once; same signature is used for:
    - Step 4 ToS (Moderated by)
    - Step 5 Moderation Form (moderator signature)

    After signing, the moderation routes directly to the Program Coordinator.
    """
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related(
            "workflow",
            "tos_prepared_by_signature",
            "tos_moderated_by_signature",
            "moderation_form_moderator_signature",
        ),
        pk=pk,
    )
    if req.moderator_id != request.user.id or req.status != "MODERATOR_ASSIGNED":
        return HttpResponseForbidden("Not allowed.")
    if not req.tos_generated_ok:
        messages.error(request, "A Table of Specifications snapshot is required before signing.")
        return redirect("exam_moderation_moderator_view", pk=pk)
    if not req.tos_prepared_by_signature_id:
        messages.error(
            request,
            "The course coordinator must have signed the ToS (Prepared by) before you can sign as moderator.",
        )
        return redirect("exam_moderation_moderator_view", pk=pk)

    # Step 5 header is lecturer-owned and must be present before moderator can complete the package.
    if not (req.section_numbers_text or "").strip() or not req.date_of_examination:
        messages.error(
            request,
            "The lecturer must complete Step 5 header details (Section No(s) and Date of Examination) before you can sign.",
        )
        return redirect("exam_moderation_moderator_view", pk=pk)

    mod_checklist = parse_checklist_from_post(request.POST)
    missing_mod = [k for k in MODERATION_FORM_CHECKLIST_KEYS if not mod_checklist.get(k)]
    if missing_mod:
        messages.error(
            request,
            "All required moderator checklist items must be marked Yes before signing and submitting to the Program Coordinator.",
        )
        return redirect("exam_moderation_moderator_view", pk=pk)
    non_yes_mod = [k for k in MODERATION_FORM_CHECKLIST_KEYS if mod_checklist.get(k) != "YES"]
    if non_yes_mod:
        messages.error(
            request,
            "All required moderator checklist items must be marked Yes before signing and submitting to the Program Coordinator.",
        )
        return redirect("exam_moderation_moderator_view", pk=pk)

    remarks = (request.POST.get("moderation_form_moderator_remarks") or "").strip()
    if not remarks:
        messages.error(request, "Please enter Moderator remarks (Step 5) before signing.")
        return redirect("exam_moderation_moderator_view", pk=pk)

    uploaded = request.FILES.get("signature_file")
    if uploaded:
        if not (uploaded.content_type or "").lower().startswith("image/"):
            messages.error(request, "Please upload an image file for your signature.")
            return redirect("exam_moderation_moderator_view", pk=pk)
        try:
            data = uploaded.read()
        except Exception:
            messages.error(request, "Unable to read uploaded signature file.")
            return redirect("exam_moderation_moderator_view", pk=pk)
        filename = uploaded.name or "moderator_signature"
        original_name = uploaded.name or "moderator_signature"
    else:
        raw = (request.POST.get("signature_data") or "").strip()
        if not raw:
            messages.error(request, "Draw your signature or upload a signature image before saving.")
            return redirect("exam_moderation_moderator_view", pk=pk)
        if raw.startswith("data:image/"):
            raw = raw.split(",", 1)[-1]
        try:
            data = base64.b64decode(raw)
        except Exception:
            messages.error(request, "Invalid signature data.")
            return redirect("exam_moderation_moderator_view", pk=pk)
        filename = "moderator_signature.png"
        original_name = "moderator_signature.png"

    if len(data) < 32:
        messages.error(request, "Signature is too small.")
        return redirect("exam_moderation_moderator_view", pk=pk)

    old_tos_id = req.tos_moderated_by_signature_id
    old_mf_id = req.moderation_form_moderator_signature_id
    bundle = _tos_signing_bundle(req)
    art = Artifact.objects.create(
        artifact_type="TOS_MODERATED_BY_SIGNATURE",
        workflow=None,
        uploaded_by=request.user,
        file=ContentFile(data, name=filename),
        original_name=original_name,
        metadata={"tos_signing_bundle": bundle},
    )

    now = timezone.now()
    req.tos_moderated_by_signature = art
    req.moderator_signed_at = now
    req.moderation_form_moderator_signature = art
    req.moderation_form_moderator_signed_at = now
    req.moderation_form_moderator_checklist = mod_checklist
    req.moderation_form_moderator_remarks = remarks
    req.moderator_decision = "APPROVED"
    req.status = "SUBMITTED_TO_PROGRAM_COORDINATOR"
    req.submitted_at = req.submitted_at or now
    req.save(
        update_fields=[
            "tos_moderated_by_signature",
            "moderator_signed_at",
            "moderation_form_moderator_signature",
            "moderation_form_moderator_signed_at",
            "moderation_form_moderator_checklist",
            "moderation_form_moderator_remarks",
            "moderator_decision",
            "status",
            "submitted_at",
        ]
    )

    # Clean up old signature artifacts if any (avoid deleting if they were the same).
    for old_id in {old_tos_id, old_mf_id}:
        if old_id and old_id != art.id:
            Artifact.objects.filter(pk=old_id).delete()

    _complete_open_moderator_review_tasks(req)
    _ensure_pc_review_task(req)
    _audit(
        request.user,
        "EXAM_MODERATION_MODERATOR_SIGNED_PACKAGE",
        "ExamModerationRequest",
        req.id,
        after={"status": req.status},
    )
    messages.success(
        request,
        "Signed and submitted to the Program Coordinator. Share the package access key with them if they have not received it yet.",
    )
    return redirect("exam_moderation_list")


def _secure_unlock_redirect(request, req: ExamModerationRequest, file_kind: str):
    from .final_export import secure_uploads_purged

    if secure_uploads_purged(req):
        return HttpResponseForbidden("Exam uploads removed after final export.")
    if uses_shared_package_secret(req):
        allowed, _role = user_may_package_unlock(request.user, req)
        if not allowed:
            return HttpResponseForbidden("Not allowed.")
        if not is_package_unlocked(request.session, req, request.user.id):
            return redirect("exam_moderation_package_unlock", pk=req.pk)
        return None
    if not is_encrypted_submission_file(req, file_kind):
        return None
    paper = get_active_secure_paper(req, exam_paper_version_from_kind(file_kind))
    if not paper:
        return None
    from .view_helpers_secure import is_legacy_paper_unlocked

    if not is_legacy_paper_unlocked(request.session, paper.pk):
        return redirect("exam_moderation_exam_paper_unlock", pk=req.pk, file_kind=file_kind)
    return None


@login_required
@require_GET
def exam_moderation_submission_file_download(request, pk, file_kind: str):
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related(
            "owner",
            "program_coordinator",
            "moderator",
            "supporting_documents_artifact",
            "exam_paper_artifact",
            "exam_paper_version_2_artifact",
        ),
        pk=pk,
    )
    if not user_may_access_secure_submission_files(request.user, req):
        return HttpResponseForbidden("Not allowed.")

    if file_kind in ("exam_paper_v1", "exam_paper_v2", "key_answers"):
        redirect_resp = _secure_unlock_redirect(request, req, file_kind)
        if redirect_resp is not None:
            return redirect_resp
        try:
            raw, filename, _ct = read_submission_exam_bytes(request, req, file_kind)
        except SecurePaperAccessError:
            redirect_resp = _secure_unlock_redirect(request, req, file_kind)
            if redirect_resp is not None:
                return redirect_resp
            return HttpResponseForbidden("Not allowed.")
        paper = get_active_secure_paper(req, exam_paper_version_from_kind(file_kind))
        role = reviewer_role_for_unlock(request.user, req)
        _audit(
            request.user,
            "EXAM_PACKAGE_FILE_DOWNLOADED",
            "SecureExamPaper",
            paper.pk if paper else 0,
            after=submission_file_audit_payload(
                req,
                file_kind=file_kind,
                paper_id=paper.pk if paper else None,
                actor_role=role,
            ),
        )
        filename = (filename or "download.pdf").replace('"', "")
        resp = HttpResponse(raw, content_type="application/octet-stream")
        resp["Content-Disposition"] = f'attachment; filename="{filename}"'
        return resp

    art = _resolve_submission_file_artifact(req, file_kind)
    if not art or not art.file:
        raise Http404("File not uploaded.")
    art.file.open("rb")
    try:
        raw = art.file.read()
    finally:
        art.file.close()
    filename = (art.original_name or art.file.name.split("/")[-1] or "download.pdf").replace('"', "")
    resp = HttpResponse(raw, content_type="application/octet-stream")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


def _resolve_submission_file_artifact(req: ExamModerationRequest, file_kind: str):
    if file_kind == "key_answers":
        return req.supporting_documents_artifact
    if file_kind == "exam_paper_v1":
        return req.exam_paper_artifact
    if file_kind == "exam_paper_v2":
        return req.exam_paper_version_2_artifact
    raise Http404("Unknown submission file.")


@login_required
@require_http_methods(["GET", "POST"])
def exam_moderation_package_unlock(request, pk):
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related(
            "owner",
            "program_coordinator",
            "moderator",
        ),
        pk=pk,
    )
    return package_unlock_view(request, req, _audit)


@login_required
@require_http_methods(["GET", "POST"])
def exam_moderation_exam_paper_unlock(request, pk, file_kind: str):
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related(
            "owner",
            "program_coordinator",
            "moderator",
        ),
        pk=pk,
    )
    return exam_paper_unlock_view(request, req, file_kind, _audit)


@login_required
@require_http_methods(["GET", "POST"])
def exam_moderation_key_handoff_pickup(request, pk, file_kind: str, handoff_id: int):
    """Retired EM-SEC-2 in-app key handoff (EM-SEC-4D)."""
    return HttpResponseGone(
        "In-app key handoff has been retired. Use the shared package key provided by the lecturer."
    )


@login_required
@require_GET
def exam_moderation_submission_file_view(request, pk, file_kind: str):
    req = get_object_or_404(
        ExamModerationRequest.objects.select_related(
            "owner",
            "program_coordinator",
            "moderator",
            "supporting_documents_artifact",
            "exam_paper_artifact",
            "exam_paper_version_2_artifact",
        ),
        pk=pk,
    )
    if not user_may_access_secure_submission_files(request.user, req):
        return HttpResponseForbidden("Not allowed.")

    if file_kind in ("exam_paper_v1", "exam_paper_v2", "key_answers"):
        redirect_resp = _secure_unlock_redirect(request, req, file_kind)
        if redirect_resp is not None:
            return redirect_resp
        try:
            raw, filename, content_type = read_submission_exam_bytes(request, req, file_kind)
        except SecurePaperAccessError:
            redirect_resp = _secure_unlock_redirect(request, req, file_kind)
            if redirect_resp is not None:
                return redirect_resp
            return HttpResponseForbidden("Not allowed.")
        paper = get_active_secure_paper(req, exam_paper_version_from_kind(file_kind))
        role = reviewer_role_for_unlock(request.user, req)
        _audit(
            request.user,
            "EXAM_PACKAGE_FILE_VIEWED",
            "SecureExamPaper",
            paper.pk if paper else 0,
            after=submission_file_audit_payload(
                req,
                file_kind=file_kind,
                paper_id=paper.pk if paper else None,
                actor_role=role,
            ),
        )
        lower = (filename or "").lower()
        previewable = lower.endswith(".pdf") or lower.endswith(".png") or lower.endswith(
            ".jpg"
        ) or lower.endswith(".jpeg") or lower.endswith(".gif") or lower.endswith(".webp")
        if not previewable:
            return render(
                request,
                "exam_moderation/submission_file_unpreviewable.html",
                {"request_obj": req, "file_name": filename},
            )
        if not content_type or content_type == "application/octet-stream":
            if lower.endswith(".pdf"):
                content_type = "application/pdf"
            elif lower.endswith(".png"):
                content_type = "image/png"
            elif lower.endswith(".jpg") or lower.endswith(".jpeg"):
                content_type = "image/jpeg"
            elif lower.endswith(".gif"):
                content_type = "image/gif"
            else:
                content_type = "image/webp"
        resp = HttpResponse(raw, content_type=content_type)
        resp["Content-Disposition"] = f'inline; filename="{filename.replace(chr(34), "")}"'
        return resp

    art = _resolve_submission_file_artifact(req, file_kind)
    if not art or not art.file:
        raise Http404("File not uploaded.")

    filename = art.original_name or art.file.name.split("/")[-1] or "file"
    lower = filename.lower()
    previewable = lower.endswith(".pdf") or lower.endswith(".png") or lower.endswith(".jpg") or lower.endswith(
        ".jpeg"
    ) or lower.endswith(".gif") or lower.endswith(".webp")
    if not previewable:
        return render(
            request,
            "exam_moderation/submission_file_unpreviewable.html",
            {"request_obj": req, "file_name": filename},
        )

    art.file.open("rb")
    try:
        raw = art.file.read()
    finally:
        art.file.close()
    if lower.endswith(".pdf"):
        content_type = "application/pdf"
    elif lower.endswith(".png"):
        content_type = "image/png"
    elif lower.endswith(".jpg") or lower.endswith(".jpeg"):
        content_type = "image/jpeg"
    elif lower.endswith(".gif"):
        content_type = "image/gif"
    else:
        content_type = "image/webp"
    resp = HttpResponse(raw, content_type=content_type)
    resp["Content-Disposition"] = f'inline; filename="{filename.replace(chr(34), "")}"'
    return resp


@login_required
@require_POST
def exam_moderation_delete(request, pk):
    req = get_object_or_404(ExamModerationRequest, pk=pk)
    if req.owner_id != request.user.id:
        return redirect("exam_moderation_list")
    if req.status != "DRAFT":
        return redirect("exam_moderation_list")
    req_id = req.id
    status_before = req.status
    req.delete()
    _audit(request.user, "EXAM_MODERATION_DELETED", "ExamModerationRequest", req_id, before={"status": status_before})
    return redirect("exam_moderation_list")

