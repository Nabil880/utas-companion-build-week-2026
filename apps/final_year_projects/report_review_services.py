"""
FYP Report Review workflow services (C6F).
"""

from __future__ import annotations

import hashlib
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.core.files.base import ContentFile
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.accounts.role_resolution import user_effective_role_in

from .assessment_plan_services import get_assessment_plan_for_template
from .audit import log_fyp
from .models import (
    DEFAULT_REPORT_REVIEW_CHAPTER_CRITERIA,
    FYPAssessmentTaskPlanStatus,
    FYPAssessmentTaskType,
    FYPProjectReportReview,
    FYPProjectReportReviewAIResult,
    FYPProjectReportReviewAIResultStatus,
    FYPProjectReportReviewStatus,
    FYPProjectReportReviewStudentMark,
    FYPProjectWorkspace,
    FYPProjectWorkspaceStatus,
    FYPReportReviewChapterCriterion,
    FYPReportReviewCriteriaSet,
    FYPReportReviewCriteriaSetStatus,
    FYPTemplateProjectCoordinator,
    REPORT_REVIEW_CITATIONS_REFERENCES_MAX,
    REPORT_REVIEW_CHAPTER_SECTION_MAX,
    REPORT_REVIEW_SPELLING_MAX,
    REPORT_REVIEW_STRUCTURE_FORMATTING_MAX,
    REPORT_REVIEW_TOTAL_MAX,
)
from . import permissions as perm
from .report_review_ai_provider import (
    failure_error_code,
    run_configured_report_review,
    staff_safe_failure_message,
)
from .report_review_extraction import EXTRACTION_FAILED_MESSAGE, ReportTextExtractionError, extract_report_text_for_ai
from .tasks import (
    complete_report_reviewer_1_task,
    complete_report_reviewer_2_task,
    ensure_report_reviewer_1_task,
    ensure_report_reviewer_2_task,
)

FINAL_MARK_FIELDS = (
    "chapter_section_mark",
    "spelling_mark",
    "structure_formatting_mark",
    "citations_references_mark",
)
REVIEWER_1_MARK_FIELDS = (
    "reviewer_1_chapter_section_mark",
    "reviewer_1_spelling_mark",
    "reviewer_1_structure_formatting_mark",
    "reviewer_1_citations_references_mark",
)
AI_SUGGESTED_FIELDS = (
    "ai_suggested_chapter_section_mark",
    "ai_suggested_spelling_mark",
    "ai_suggested_structure_formatting_mark",
    "ai_suggested_citations_references_mark",
)
FIELD_MAX = {
    "chapter_section_mark": Decimal(str(REPORT_REVIEW_CHAPTER_SECTION_MAX)),
    "spelling_mark": Decimal(str(REPORT_REVIEW_SPELLING_MAX)),
    "structure_formatting_mark": Decimal(str(REPORT_REVIEW_STRUCTURE_FORMATTING_MAX)),
    "citations_references_mark": Decimal(str(REPORT_REVIEW_CITATIONS_REFERENCES_MAX)),
    "reviewer_1_chapter_section_mark": Decimal(str(REPORT_REVIEW_CHAPTER_SECTION_MAX)),
    "reviewer_1_spelling_mark": Decimal(str(REPORT_REVIEW_SPELLING_MAX)),
    "reviewer_1_structure_formatting_mark": Decimal(str(REPORT_REVIEW_STRUCTURE_FORMATTING_MAX)),
    "reviewer_1_citations_references_mark": Decimal(str(REPORT_REVIEW_CITATIONS_REFERENCES_MAX)),
}

REPORT_REVIEW_EXCLUDED_NOTE = (
    "Report Review is not included in the approved assessment task plan."
)
REPORT_REVIEW_PLAN_PENDING_FINALIZE_NOTE = (
    "Assessment task plan is not approved yet. Report review can be prepared, "
    "but finalization is blocked until the plan is approved."
)

LOCKED_STATUSES = frozenset(
    {
        FYPProjectReportReviewStatus.FINALIZED,
    }
)


def report_review_excluded_from_approved_plan(workspace: FYPProjectWorkspace) -> bool:
    plan = get_assessment_plan_for_template(workspace.template)
    if plan is None or plan.status != FYPAssessmentTaskPlanStatus.APPROVED:
        return False
    return not plan.items.filter(task_type=FYPAssessmentTaskType.REPORT_REVIEW).exists()


def assessment_plan_pending_for_report_review(workspace: FYPProjectWorkspace) -> bool:
    plan = get_assessment_plan_for_template(workspace.template)
    return plan is not None and plan.status != FYPAssessmentTaskPlanStatus.APPROVED


def report_review_setup_allowed(user, workspace: FYPProjectWorkspace) -> bool:
    if user and getattr(user, "is_superuser", False):
        return True
    return not report_review_excluded_from_approved_plan(workspace)


def report_review_finalization_allowed(workspace: FYPProjectWorkspace) -> tuple[bool, str]:
    if report_review_excluded_from_approved_plan(workspace):
        return False, REPORT_REVIEW_EXCLUDED_NOTE
    plan = get_assessment_plan_for_template(workspace.template)
    if plan is None or plan.status != FYPAssessmentTaskPlanStatus.APPROVED:
        return False, REPORT_REVIEW_PLAN_PENDING_FINALIZE_NOTE
    if not plan.items.filter(task_type=FYPAssessmentTaskType.REPORT_REVIEW).exists():
        return False, REPORT_REVIEW_EXCLUDED_NOTE
    return True, ""


def _compute_report_input_hash(file_bytes: bytes) -> str:
    return hashlib.sha256(file_bytes).hexdigest()


def _parse_mark(field: str, value) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("Marks must be numbers.") from None
    maximum = FIELD_MAX.get(field)
    if maximum is None:
        maximum = FIELD_MAX.get(field.replace("reviewer_1_", ""))
    if maximum is not None and (parsed < 0 or parsed > maximum):
        label = field.replace("_mark", "").replace("_", " ").title()
        raise ValueError(f"{label} must be between 0 and {maximum}.")
    return parsed


def calculate_report_review_total(mark_row: FYPProjectReportReviewStudentMark) -> Decimal:
    total = Decimal("0")
    has_any = False
    for field in FINAL_MARK_FIELDS:
        value = getattr(mark_row, field)
        if value is not None:
            total += value
            has_any = True
    if not has_any:
        return Decimal("0")
    if total > Decimal(str(REPORT_REVIEW_TOTAL_MAX)):
        raise ValueError(f"Total mark cannot exceed {REPORT_REVIEW_TOTAL_MAX}.")
    return total


def _calculate_reviewer_1_total(mark_row: FYPProjectReportReviewStudentMark) -> Decimal:
    total = Decimal("0")
    has_any = False
    for field in REVIEWER_1_MARK_FIELDS:
        value = getattr(mark_row, field)
        if value is not None:
            total += value
            has_any = True
    if not has_any:
        return Decimal("0")
    if total > Decimal(str(REPORT_REVIEW_TOTAL_MAX)):
        raise ValueError(f"Total mark cannot exceed {REPORT_REVIEW_TOTAL_MAX}.")
    return total


def _calculate_ai_suggested_total(mark_row: FYPProjectReportReviewStudentMark) -> Decimal:
    total = Decimal("0")
    has_any = False
    for field in AI_SUGGESTED_FIELDS:
        value = getattr(mark_row, field)
        if value is not None:
            total += value
            has_any = True
    if not has_any:
        return Decimal("0")
    return total


def resolve_reviewer_1_user(workspace: FYPProjectWorkspace):
    coord = (
        FYPTemplateProjectCoordinator.objects.filter(
            template=workspace.template,
            level=workspace.level,
        )
        .select_related("user")
        .order_by("pk")
        .first()
    )
    if coord and perm.staff_user_matches_template_branch(coord.user, workspace.template):
        return coord.user
    return None


def resolve_reviewer_2_user(template):
    profiles = StaffProfile.objects.filter(
        unit=template.unit,
        branch=template.branch,
        specialization=template.specialization,
    ).select_related("user")
    for profile in profiles:
        if user_effective_role_in(profile.user, "PROGRAM_COORDINATOR"):
            return profile.user
    if template.created_by_id and user_effective_role_in(template.created_by, "PROGRAM_COORDINATOR"):
        if perm.staff_user_matches_template_branch(template.created_by, template):
            return template.created_by
    return None


def get_or_create_default_report_review_criteria_set(
    template_or_workspace,
    *,
    user=None,
) -> FYPReportReviewCriteriaSet:
    if isinstance(template_or_workspace, FYPProjectWorkspace):
        template = template_or_workspace.template
        level = template_or_workspace.level
    else:
        template = template_or_workspace
        level = ""
    existing = (
        FYPReportReviewCriteriaSet.objects.filter(
            template=template,
            status=FYPReportReviewCriteriaSetStatus.ACTIVE,
        )
        .order_by("-pk")
        .first()
    )
    if existing:
        return existing
    criteria_set = FYPReportReviewCriteriaSet.objects.create(
        template=template,
        level=level or "",
        name="Default report review criteria",
        status=FYPReportReviewCriteriaSetStatus.ACTIVE,
        created_by=user,
    )
    for index, (title, description) in enumerate(DEFAULT_REPORT_REVIEW_CHAPTER_CRITERIA, start=1):
        FYPReportReviewChapterCriterion.objects.create(
            criteria_set=criteria_set,
            title=title,
            description=description,
            display_order=index,
            is_active=True,
        )
    if user is not None:
        log_fyp(
            user,
            "FYP_REPORT_REVIEW_CRITERIA_UPDATED",
            "FYPReportReviewCriteriaSet",
            criteria_set.pk,
            after={"template_id": template.pk, "operation": "seed_default"},
        )
    return criteria_set


def update_report_review_chapter_criterion(
    criterion: FYPReportReviewChapterCriterion,
    *,
    user,
    title: str | None = None,
    description: str | None = None,
    is_active: bool | None = None,
) -> FYPReportReviewChapterCriterion:
    if not perm.user_may_manage_report_review_criteria(user, criterion.criteria_set):
        raise ValueError("You cannot manage report review criteria for this template.")
    update_fields: list[str] = []
    if title is not None:
        criterion.title = title.strip()
        update_fields.append("title")
    if description is not None:
        criterion.description = description.strip()
        update_fields.append("description")
    if is_active is not None:
        criterion.is_active = is_active
        update_fields.append("is_active")
    if update_fields:
        criterion.save(update_fields=update_fields)
    log_fyp(
        user,
        "FYP_REPORT_REVIEW_CRITERIA_UPDATED",
        "FYPReportReviewChapterCriterion",
        criterion.pk,
        after={"criteria_set_id": criterion.criteria_set_id},
    )
    return criterion


def sync_report_review_student_rows(report_review: FYPProjectReportReview) -> None:
    if report_review.status == FYPProjectReportReviewStatus.FINALIZED:
        return
    workspace = report_review.workspace
    current_students = list(workspace.proposal.students.order_by("student_name", "pk"))
    current_ids = {student.pk for student in current_students}
    report_review.student_marks.exclude(proposal_student_id__in=current_ids).delete()
    existing_ids = set(report_review.student_marks.values_list("proposal_student_id", flat=True))
    for student in current_students:
        if student.pk in existing_ids:
            mark_row = report_review.student_marks.get(proposal_student=student)
            mark_row.student_id_snapshot = student.student_id
            mark_row.student_name_snapshot = student.student_name
            mark_row.save(update_fields=["student_id_snapshot", "student_name_snapshot", "updated_at"])
            continue
        FYPProjectReportReviewStudentMark.objects.create(
            report_review=report_review,
            proposal_student=student,
            student_id_snapshot=student.student_id,
            student_name_snapshot=student.student_name,
        )


def get_or_create_report_review(
    workspace: FYPProjectWorkspace,
    *,
    user=None,
) -> tuple[FYPProjectReportReview, bool]:
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        raise ValueError("Report review is only available for active workspaces.")
    criteria_set = get_or_create_default_report_review_criteria_set(workspace, user=user)
    report_review, created = FYPProjectReportReview.objects.get_or_create(
        workspace=workspace,
        defaults={
            "criteria_set": criteria_set,
            "status": FYPProjectReportReviewStatus.NOT_STARTED,
            "reviewer_1": resolve_reviewer_1_user(workspace),
            "reviewer_2": resolve_reviewer_2_user(workspace.template),
        },
    )
    if created and user is not None:
        log_fyp(
            user,
            "FYP_REPORT_REVIEW_CREATED",
            "FYPProjectReportReview",
            report_review.pk,
            after={"workspace_id": workspace.pk},
        )
    sync_report_review_student_rows(report_review)
    return report_review, created


def get_latest_ai_result(report_review: FYPProjectReportReview) -> FYPProjectReportReviewAIResult | None:
    return report_review.ai_results.order_by("-created_at", "-pk").first()


def build_ai_payload(report_review: FYPProjectReportReview, *, report_text: str) -> dict:
    workspace = report_review.workspace
    proposal = workspace.proposal
    criteria = list(
        report_review.criteria_set.chapter_criteria.filter(is_active=True).order_by("display_order", "pk")
    )
    return {
        "project_title": (workspace.title or proposal.title or "").strip(),
        "approved_title": (proposal.title or "").strip(),
        "objectives": (proposal.objectives or "").strip(),
        "expected_outcomes": (proposal.expected_outcomes or "").strip(),
        "specialization": workspace.template.specialization,
        "unit": workspace.template.unit,
        "branch": workspace.template.branch,
        "level": workspace.level,
        "report_text": report_text,
        "criteria": [
            {
                "title": row.title,
                "description": row.description,
                "display_order": row.display_order,
            }
            for row in criteria
        ],
        "mark_limits": {
            "chapter_section_max": str(REPORT_REVIEW_CHAPTER_SECTION_MAX),
            "spelling_max": str(REPORT_REVIEW_SPELLING_MAX),
            "structure_formatting_max": str(REPORT_REVIEW_STRUCTURE_FORMATTING_MAX),
            "citations_references_max": str(REPORT_REVIEW_CITATIONS_REFERENCES_MAX),
            "total_max": str(REPORT_REVIEW_TOTAL_MAX),
        },
    }


def upload_report_file(report_review: FYPProjectReportReview, file, *, user) -> FYPProjectReportReview:
    if not perm.user_may_upload_report_for_review(user, report_review.workspace):
        raise ValueError("You cannot upload a report for this workspace.")
    if report_review.status == FYPProjectReportReviewStatus.FINALIZED:
        raise ValueError("Finalized report reviews cannot be changed.")
    if not report_review_setup_allowed(user, report_review.workspace):
        raise ValueError(REPORT_REVIEW_EXCLUDED_NOTE)
    file_bytes = file.read()
    report_review.report_file.save(file.name, ContentFile(file_bytes), save=False)
    report_review.report_input_hash = _compute_report_input_hash(file_bytes)
    report_review.report_uploaded_by = user
    report_review.report_uploaded_at = timezone.now()
    report_review.status = FYPProjectReportReviewStatus.REPORT_UPLOADED
    report_review.ai_error_code = ""
    report_review.ai_user_message = ""
    report_review.save()
    sync_report_review_student_rows(report_review)
    log_fyp(
        user,
        "FYP_REPORT_REVIEW_FILE_UPLOADED",
        "FYPProjectReportReview",
        report_review.pk,
        after={"workspace_id": report_review.workspace_id},
    )
    return report_review


def apply_ai_suggestions_to_student_rows(
    report_review: FYPProjectReportReview,
    ai_result: FYPProjectReportReviewAIResult,
) -> None:
    sync_report_review_student_rows(report_review)
    for mark_row in report_review.student_marks.all():
        mark_row.ai_suggested_chapter_section_mark = ai_result.suggested_chapter_section_mark
        mark_row.ai_suggested_spelling_mark = ai_result.suggested_spelling_mark
        mark_row.ai_suggested_structure_formatting_mark = ai_result.suggested_structure_formatting_mark
        mark_row.ai_suggested_citations_references_mark = ai_result.suggested_citations_references_mark
        mark_row.ai_suggested_total_mark = ai_result.suggested_total_mark
        mark_row.save()


def run_ai_report_review(report_review: FYPProjectReportReview) -> FYPProjectReportReviewAIResult:
    if not report_review.report_file:
        raise ValueError("Upload a final report before requesting AI review.")
    try:
        report_text = extract_report_text_for_ai(report_review.report_file)
    except ReportTextExtractionError as exc:
        report_review.status = FYPProjectReportReviewStatus.AI_REVIEW_FAILED
        report_review.ai_user_message = str(exc)
        report_review.ai_error_code = "EXTRACTION_FAILED"
        report_review.save(update_fields=["status", "ai_user_message", "ai_error_code", "updated_at"])
        ai_result = FYPProjectReportReviewAIResult.objects.create(
            report_review=report_review,
            status=FYPProjectReportReviewAIResultStatus.FAILED,
            input_hash=report_review.report_input_hash,
            safe_error_message=str(exc),
            completed_at=timezone.now(),
        )
        log_fyp(
            report_review.ai_requested_by,
            "FYP_REPORT_REVIEW_AI_FAILED",
            "FYPProjectReportReviewAIResult",
            ai_result.pk,
            after={"workspace_id": report_review.workspace_id, "reason": "extraction_failed"},
        )
        return ai_result
    payload = build_ai_payload(report_review, report_text=report_text)
    ai_result = FYPProjectReportReviewAIResult.objects.create(
        report_review=report_review,
        status=FYPProjectReportReviewAIResultStatus.PENDING,
        input_hash=report_review.report_input_hash,
    )
    try:
        output = run_configured_report_review(payload=payload, input_hash=report_review.report_input_hash)
    except Exception as exc:
        message = staff_safe_failure_message(exc)
        ai_result.status = FYPProjectReportReviewAIResultStatus.FAILED
        ai_result.safe_error_message = message
        ai_result.completed_at = timezone.now()
        ai_result.save()
        report_review.status = FYPProjectReportReviewStatus.AI_REVIEW_FAILED
        report_review.ai_user_message = message
        report_review.ai_error_code = failure_error_code(exc)
        report_review.save(update_fields=["status", "ai_user_message", "ai_error_code", "updated_at"])
        log_fyp(
            report_review.ai_requested_by,
            "FYP_REPORT_REVIEW_AI_FAILED",
            "FYPProjectReportReviewAIResult",
            ai_result.pk,
            after={"workspace_id": report_review.workspace_id},
        )
        return ai_result
    ai_result.status = FYPProjectReportReviewAIResultStatus.COMPLETED
    ai_result.model_name = output.get("model_used") or ""
    ai_result.summary = output.get("summary") or ""
    ai_result.chapter_section_feedback = output.get("chapter_section_feedback") or ""
    ai_result.spelling_feedback = output.get("spelling_feedback") or ""
    ai_result.structure_formatting_feedback = output.get("structure_formatting_feedback") or ""
    ai_result.citations_references_feedback = output.get("citations_references_feedback") or ""
    ai_result.suggested_chapter_section_mark = output.get("suggested_chapter_section_mark")
    ai_result.suggested_spelling_mark = output.get("suggested_spelling_mark")
    ai_result.suggested_structure_formatting_mark = output.get("suggested_structure_formatting_mark")
    ai_result.suggested_citations_references_mark = output.get("suggested_citations_references_mark")
    ai_result.suggested_total_mark = output.get("suggested_total_mark")
    ai_result.suggested_reviewer_comments = output.get("suggested_reviewer_comments") or ""
    ai_result.limitations = output.get("limitations") or ""
    ai_result.completed_at = timezone.now()
    ai_result.save()
    apply_ai_suggestions_to_student_rows(report_review, ai_result)
    now = timezone.now()
    report_review.status = FYPProjectReportReviewStatus.AI_REVIEW_COMPLETED
    report_review.ai_completed_at = now
    report_review.ai_error_code = ""
    report_review.ai_user_message = ""
    report_review.reviewer_1 = report_review.reviewer_1 or resolve_reviewer_1_user(report_review.workspace)
    report_review.save()
    ensure_report_reviewer_1_task(report_review)
    log_fyp(
        report_review.ai_requested_by,
        "FYP_REPORT_REVIEW_AI_COMPLETED",
        "FYPProjectReportReview",
        report_review.pk,
        after={"workspace_id": report_review.workspace_id, "ai_result_id": ai_result.pk},
    )
    return ai_result


def request_ai_report_review(report_review: FYPProjectReportReview, *, user) -> FYPProjectReportReviewAIResult:
    if not perm.user_may_request_ai_report_review(user, report_review):
        raise ValueError("You cannot request AI report review for this workspace.")
    if report_review.status == FYPProjectReportReviewStatus.FINALIZED:
        raise ValueError("Finalized report reviews cannot request AI review.")
    if not report_review.report_file:
        raise ValueError("Upload a final report before requesting AI review.")
    now = timezone.now()
    report_review.ai_requested_by = user
    report_review.ai_requested_at = now
    report_review.status = FYPProjectReportReviewStatus.AI_REVIEW_REQUESTED
    report_review.save(update_fields=["ai_requested_by", "ai_requested_at", "status", "updated_at"])
    log_fyp(
        user,
        "FYP_REPORT_REVIEW_AI_REQUESTED",
        "FYPProjectReportReview",
        report_review.pk,
        after={"workspace_id": report_review.workspace_id},
    )
    return run_ai_report_review(report_review)


def start_reviewer_1_review(report_review: FYPProjectReportReview, *, user) -> FYPProjectReportReview:
    if not perm.user_may_perform_report_reviewer_1(user, report_review):
        raise ValueError("You cannot perform Reviewer 1 review for this workspace.")
    if report_review.status not in (
        FYPProjectReportReviewStatus.AI_REVIEW_COMPLETED,
        FYPProjectReportReviewStatus.REVIEWER_1_IN_PROGRESS,
    ):
        raise ValueError("AI review must be completed before Reviewer 1 review.")
    report_review.status = FYPProjectReportReviewStatus.REVIEWER_1_IN_PROGRESS
    report_review.reviewer_1 = user
    report_review.save(update_fields=["status", "reviewer_1", "updated_at"])
    sync_report_review_student_rows(report_review)
    log_fyp(
        user,
        "FYP_REPORT_REVIEW_REVIEWER_1_STARTED",
        "FYPProjectReportReview",
        report_review.pk,
        after={"workspace_id": report_review.workspace_id},
    )
    return report_review


def _apply_reviewer_1_marks(report_review, data):
    for mark_row in report_review.student_marks.select_related("proposal_student").all():
        prefix = f"student_{mark_row.proposal_student_id}_"
        for field in REVIEWER_1_MARK_FIELDS:
            short = field.replace("reviewer_1_", "")
            if f"{prefix}{short}" in data:
                setattr(mark_row, field, _parse_mark(field, data.get(f"{prefix}{short}")))
        mark_row.reviewer_1_total_mark = _calculate_reviewer_1_total(mark_row)
        mark_row.save()


def save_reviewer_1_draft(report_review: FYPProjectReportReview, data, *, user) -> FYPProjectReportReview:
    if not perm.user_may_perform_report_reviewer_1(user, report_review):
        raise ValueError("You cannot edit Reviewer 1 marks for this workspace.")
    if report_review.status in LOCKED_STATUSES:
        raise ValueError("This report review is locked.")
    if report_review.status == FYPProjectReportReviewStatus.REVIEWER_1_SUBMITTED:
        raise ValueError("Reviewer 1 review has already been submitted.")
    if report_review.status not in (
        FYPProjectReportReviewStatus.AI_REVIEW_COMPLETED,
        FYPProjectReportReviewStatus.REVIEWER_1_IN_PROGRESS,
    ):
        raise ValueError("AI review must be completed before Reviewer 1 review.")
    start_reviewer_1_review(report_review, user=user)
    if "reviewer_1_comments" in data:
        report_review.reviewer_1_comments = (data.get("reviewer_1_comments") or "").strip()
    _apply_reviewer_1_marks(report_review, data)
    report_review.save(update_fields=["reviewer_1_comments", "updated_at"])
    return report_review


def _validate_reviewer_1_ready(report_review: FYPProjectReportReview) -> None:
    sync_report_review_student_rows(report_review)
    students = list(report_review.workspace.proposal.students.all())
    if not students:
        raise ValueError("Assign at least one student before submitting Reviewer 1 review.")
    for mark_row in report_review.student_marks.all():
        for field in REVIEWER_1_MARK_FIELDS:
            if getattr(mark_row, field) is None:
                label = mark_row.student_name_snapshot or mark_row.student_id_snapshot
                raise ValueError(f"All component marks are required for {label}.")


def submit_reviewer_1_review(
    report_review: FYPProjectReportReview,
    data,
    *,
    user,
    signature_name: str,
) -> FYPProjectReportReview:
    if not perm.user_may_perform_report_reviewer_1(user, report_review):
        raise ValueError("You cannot submit Reviewer 1 review for this workspace.")
    signature_name = (signature_name or "").strip()
    if not signature_name:
        raise ValueError("Signature name is required to submit Reviewer 1 review.")
    if any(key.startswith("student_") for key in data):
        save_reviewer_1_draft(report_review, data, user=user)
    elif report_review.status not in (
        FYPProjectReportReviewStatus.REVIEWER_1_IN_PROGRESS,
    ):
        start_reviewer_1_review(report_review, user=user)
    report_review.refresh_from_db()
    _validate_reviewer_1_ready(report_review)
    now = timezone.now()
    report_review.reviewer_1_signature_name = signature_name
    report_review.reviewer_1_signed_at = now
    report_review.reviewer_1_submitted_at = now
    report_review.status = FYPProjectReportReviewStatus.REVIEWER_1_SUBMITTED
    report_review.reviewer_2 = report_review.reviewer_2 or resolve_reviewer_2_user(report_review.workspace.template)
    report_review.save()
    complete_report_reviewer_1_task(report_review)
    ensure_report_reviewer_2_task(report_review)
    log_fyp(
        user,
        "FYP_REPORT_REVIEW_REVIEWER_1_SUBMITTED",
        "FYPProjectReportReview",
        report_review.pk,
        after={"workspace_id": report_review.workspace_id},
    )
    return report_review


def start_reviewer_2_review(report_review: FYPProjectReportReview, *, user) -> FYPProjectReportReview:
    if not perm.user_may_perform_report_reviewer_2(user, report_review):
        raise ValueError("You cannot perform Reviewer 2 review for this workspace.")
    if report_review.status not in (
        FYPProjectReportReviewStatus.REVIEWER_1_SUBMITTED,
        FYPProjectReportReviewStatus.REVIEWER_2_IN_PROGRESS,
    ):
        raise ValueError("Reviewer 1 must submit before Reviewer 2 review.")
    report_review.status = FYPProjectReportReviewStatus.REVIEWER_2_IN_PROGRESS
    report_review.reviewer_2 = user
    report_review.save(update_fields=["status", "reviewer_2", "updated_at"])
    sync_report_review_student_rows(report_review)
    log_fyp(
        user,
        "FYP_REPORT_REVIEW_REVIEWER_2_STARTED",
        "FYPProjectReportReview",
        report_review.pk,
        after={"workspace_id": report_review.workspace_id},
    )
    return report_review


def _copy_reviewer_1_to_final_if_blank(report_review: FYPProjectReportReview) -> None:
    mapping = (
        ("reviewer_1_chapter_section_mark", "chapter_section_mark"),
        ("reviewer_1_spelling_mark", "spelling_mark"),
        ("reviewer_1_structure_formatting_mark", "structure_formatting_mark"),
        ("reviewer_1_citations_references_mark", "citations_references_mark"),
    )
    for mark_row in report_review.student_marks.all():
        for source, target in mapping:
            if getattr(mark_row, target) is None:
                setattr(mark_row, target, getattr(mark_row, source))
        mark_row.total_mark = calculate_report_review_total(mark_row)
        mark_row.save()


def save_reviewer_2_draft(report_review: FYPProjectReportReview, data, *, user) -> FYPProjectReportReview:
    if not perm.user_may_perform_report_reviewer_2(user, report_review):
        raise ValueError("You cannot edit Reviewer 2 marks for this workspace.")
    if report_review.status in LOCKED_STATUSES:
        raise ValueError("This report review is locked.")
    if report_review.status == FYPProjectReportReviewStatus.FINALIZED:
        raise ValueError("This report review is already finalized.")
    start_reviewer_2_review(report_review, user=user)
    if "reviewer_2_comments" in data:
        report_review.reviewer_2_comments = (data.get("reviewer_2_comments") or "").strip()
    for mark_row in report_review.student_marks.select_related("proposal_student").all():
        prefix = f"student_{mark_row.proposal_student_id}_"
        for field in FINAL_MARK_FIELDS:
            if f"{prefix}{field}" in data:
                setattr(mark_row, field, _parse_mark(field, data.get(f"{prefix}{field}")))
        mark_row.total_mark = calculate_report_review_total(mark_row)
        mark_row.save()
    report_review.save(update_fields=["reviewer_2_comments", "updated_at"])
    return report_review


def _validate_finalize_ready(report_review: FYPProjectReportReview) -> None:
    sync_report_review_student_rows(report_review)
    students = list(report_review.workspace.proposal.students.all())
    if not students:
        raise ValueError("Assign at least one student before finalizing report review.")
    for mark_row in report_review.student_marks.all():
        for field in FINAL_MARK_FIELDS:
            if getattr(mark_row, field) is None:
                label = mark_row.student_name_snapshot or mark_row.student_id_snapshot
                raise ValueError(f"All final component marks are required for {label}.")


def merge_report_reviewer_comments(report_review: FYPProjectReportReview) -> str:
    lines = []
    if report_review.reviewer_1_comments.strip():
        name = report_review.reviewer_1_signature_name or (
            report_review.reviewer_1.get_full_name() if report_review.reviewer_1 else "Reviewer 1"
        )
        lines.append(f"Reviewer 1 — {name}: {report_review.reviewer_1_comments.strip()}")
    if report_review.reviewer_2_comments.strip():
        name = report_review.reviewer_2_signature_name or (
            report_review.reviewer_2.get_full_name() if report_review.reviewer_2 else "Reviewer 2"
        )
        lines.append(f"Reviewer 2 — {name}: {report_review.reviewer_2_comments.strip()}")
    return "\n\n".join(lines)


def finalize_report_review(
    report_review: FYPProjectReportReview,
    data,
    *,
    user,
    signature_name: str,
) -> FYPProjectReportReview:
    if not perm.user_may_finalize_report_review(user, report_review):
        raise ValueError("You cannot finalize this report review.")
    allowed, message = report_review_finalization_allowed(report_review.workspace)
    if not allowed:
        raise ValueError(message)
    signature_name = (signature_name or "").strip()
    if not signature_name:
        raise ValueError("Signature name is required to finalize report review.")
    if any(key.startswith("student_") for key in data):
        save_reviewer_2_draft(report_review, data, user=user)
    else:
        if report_review.status not in (
            FYPProjectReportReviewStatus.REVIEWER_2_IN_PROGRESS,
        ):
            start_reviewer_2_review(report_review, user=user)
        _copy_reviewer_1_to_final_if_blank(report_review)
    report_review.refresh_from_db()
    _validate_finalize_ready(report_review)
    now = timezone.now()
    with transaction.atomic():
        report_review.reviewer_2_signature_name = signature_name
        report_review.reviewer_2_signed_at = now
        report_review.reviewer_2_finalized_at = now
        report_review.merged_reviewer_comments = merge_report_reviewer_comments(report_review)
        report_review.status = FYPProjectReportReviewStatus.FINALIZED
        report_review.save()
    complete_report_reviewer_2_task(report_review)
    log_fyp(
        user,
        "FYP_REPORT_REVIEW_FINALIZED",
        "FYPProjectReportReview",
        report_review.pk,
        after={"workspace_id": report_review.workspace_id},
    )
    return report_review


def get_workspace_report_review_summary(workspace: FYPProjectWorkspace) -> dict:
    report_review = getattr(workspace, "report_review", None)
    assigned_count = workspace.proposal.students.count()
    plan_pending_note = (
        REPORT_REVIEW_PLAN_PENDING_FINALIZE_NOTE
        if assessment_plan_pending_for_report_review(workspace)
        else ""
    )
    excluded = report_review_excluded_from_approved_plan(workspace)
    if report_review is None:
        return {
            "status_label": "Not started",
            "status_code": None,
            "report_review": None,
            "ai_result": None,
            "assigned_students": assigned_count,
            "finalized_at": None,
            "excluded_from_plan": excluded,
            "plan_pending_note": plan_pending_note,
            "report_uploaded": False,
            "ai_status_label": "Not requested",
        }
    ai_result = get_latest_ai_result(report_review)
    return {
        "status_label": report_review.get_status_display(),
        "status_code": report_review.status,
        "report_review": report_review,
        "ai_result": ai_result,
        "assigned_students": assigned_count,
        "finalized_at": report_review.reviewer_2_finalized_at,
        "excluded_from_plan": excluded,
        "plan_pending_note": plan_pending_note,
        "report_uploaded": bool(report_review.report_file),
        "ai_status_label": (
            ai_result.get_status_display()
            if ai_result
            else ("Not requested" if not report_review.ai_requested_at else "Pending")
        ),
    }
