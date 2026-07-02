"""
FYP Supervisor Assessment marks services (C6C).
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from .assessment_plan_services import get_assessment_plan_for_template
from .audit import log_fyp
from .models import (
    FYPAssessmentTaskPlanStatus,
    FYPAssessmentTaskType,
    FYPProjectSupervisorAssessment,
    FYPProjectSupervisorAssessmentStatus,
    FYPProjectSupervisorAssessmentStudentMark,
    FYPProjectWorkspace,
    FYPProjectWorkspaceStatus,
    SUPERVISOR_ASSESSMENT_COMPONENT_MAX,
    SUPERVISOR_ASSESSMENT_TOTAL_MAX,
)
from . import permissions as perm

COMPONENT_FIELDS = (
    "task_1_mark",
    "task_2_mark",
    "task_3_mark",
    "task_4_mark",
    "final_report_mark",
)


SUPERVISOR_ASSESSMENT_EXCLUDED_NOTE = (
    "Supervisor Assessment is not included in the approved assessment task plan."
)


def supervisor_assessment_in_approved_plan(workspace: FYPProjectWorkspace) -> bool:
    plan = get_assessment_plan_for_template(workspace.template)
    if plan is None or plan.status != FYPAssessmentTaskPlanStatus.APPROVED:
        return True
    return plan.items.filter(task_type=FYPAssessmentTaskType.SUPERVISOR_ASSESSMENT).exists()


def supervisor_assessment_excluded_from_approved_plan(workspace: FYPProjectWorkspace) -> bool:
    plan = get_assessment_plan_for_template(workspace.template)
    if plan is None or plan.status != FYPAssessmentTaskPlanStatus.APPROVED:
        return False
    return not plan.items.filter(task_type=FYPAssessmentTaskType.SUPERVISOR_ASSESSMENT).exists()


def assessment_plan_pending_for_supervisor_assessment(workspace: FYPProjectWorkspace) -> bool:
    plan = get_assessment_plan_for_template(workspace.template)
    return plan is not None and plan.status != FYPAssessmentTaskPlanStatus.APPROVED


def _parse_component_mark(value) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("Marks must be numbers.") from None
    if parsed < 0 or parsed > Decimal(str(SUPERVISOR_ASSESSMENT_COMPONENT_MAX)):
        raise ValueError(
            f"Each component mark must be between 0 and {SUPERVISOR_ASSESSMENT_COMPONENT_MAX}."
        )
    return parsed


def calculate_student_supervisor_total(mark_row: FYPProjectSupervisorAssessmentStudentMark) -> Decimal:
    total = Decimal("0")
    has_any = False
    for field in COMPONENT_FIELDS:
        value = getattr(mark_row, field)
        if value is not None:
            total += value
            has_any = True
    if not has_any:
        return Decimal("0")
    if total > Decimal(str(SUPERVISOR_ASSESSMENT_TOTAL_MAX)):
        raise ValueError(f"Total mark cannot exceed {SUPERVISOR_ASSESSMENT_TOTAL_MAX}.")
    return total


def sync_supervisor_assessment_student_rows(
    assessment: FYPProjectSupervisorAssessment,
) -> None:
    if assessment.status != FYPProjectSupervisorAssessmentStatus.DRAFT:
        return
    workspace = assessment.workspace
    current_students = list(workspace.proposal.students.order_by("student_name", "pk"))
    current_ids = {student.pk for student in current_students}
    assessment.student_marks.exclude(proposal_student_id__in=current_ids).delete()
    existing_ids = set(
        assessment.student_marks.values_list("proposal_student_id", flat=True)
    )
    for student in current_students:
        if student.pk in existing_ids:
            mark_row = assessment.student_marks.get(proposal_student=student)
            mark_row.student_id_snapshot = student.student_id
            mark_row.student_name_snapshot = student.student_name
            mark_row.save(
                update_fields=[
                    "student_id_snapshot",
                    "student_name_snapshot",
                    "updated_at",
                ]
            )
            continue
        FYPProjectSupervisorAssessmentStudentMark.objects.create(
            assessment=assessment,
            proposal_student=student,
            student_id_snapshot=student.student_id,
            student_name_snapshot=student.student_name,
        )


def get_or_create_supervisor_assessment(
    workspace: FYPProjectWorkspace,
    *,
    user=None,
) -> tuple[FYPProjectSupervisorAssessment, bool]:
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        raise ValueError("Supervisor assessment is only available for active workspaces.")
    if user is not None and not perm.user_may_enter_supervisor_assessment(user, workspace):
        raise ValueError("You cannot create supervisor assessment for this workspace.")
    assessment, created = FYPProjectSupervisorAssessment.objects.get_or_create(
        workspace=workspace,
        defaults={
            "status": FYPProjectSupervisorAssessmentStatus.DRAFT,
            "created_by": user,
        },
    )
    if created and user is not None:
        log_fyp(
            user,
            "FYP_SUPERVISOR_ASSESSMENT_CREATED",
            "FYPProjectSupervisorAssessment",
            assessment.pk,
            after={"workspace_id": workspace.pk},
        )
    sync_supervisor_assessment_student_rows(assessment)
    return assessment, created


def update_supervisor_assessment_marks(
    assessment: FYPProjectSupervisorAssessment,
    data,
    *,
    user,
) -> FYPProjectSupervisorAssessment:
    if not perm.user_may_edit_supervisor_assessment(user, assessment):
        raise ValueError("You cannot edit this supervisor assessment.")
    if assessment.status != FYPProjectSupervisorAssessmentStatus.DRAFT:
        raise ValueError("Only draft supervisor assessments can be edited.")
    sync_supervisor_assessment_student_rows(assessment)
    comments = data.get("comments")
    if comments is not None:
        assessment.comments = (comments or "").strip()
    for mark_row in assessment.student_marks.select_related("proposal_student").all():
        prefix = f"student_{mark_row.proposal_student_id}_"
        for field in COMPONENT_FIELDS:
            setattr(mark_row, field, _parse_component_mark(data.get(f"{prefix}{field}")))
        mark_row.total_mark = calculate_student_supervisor_total(mark_row)
        mark_row.save()
    assessment.save(update_fields=["comments", "updated_at"])
    log_fyp(
        user,
        "FYP_SUPERVISOR_ASSESSMENT_UPDATED",
        "FYPProjectSupervisorAssessment",
        assessment.pk,
        after={"workspace_id": assessment.workspace_id},
    )
    return assessment


def _validate_finalize_ready(assessment: FYPProjectSupervisorAssessment) -> None:
    sync_supervisor_assessment_student_rows(assessment)
    students = list(assessment.workspace.proposal.students.all())
    if not students:
        raise ValueError("Assign at least one student before finalizing supervisor assessment.")
    mark_rows = list(assessment.student_marks.select_related("proposal_student").all())
    if len(mark_rows) != len(students):
        raise ValueError("Supervisor assessment rows must match assigned students.")
    for mark_row in mark_rows:
        for field in COMPONENT_FIELDS:
            if getattr(mark_row, field) is None:
                label = mark_row.student_name_snapshot or mark_row.student_id_snapshot
                raise ValueError(f"All component marks are required for {label}.")
        calculate_student_supervisor_total(mark_row)


def finalize_supervisor_assessment(
    assessment: FYPProjectSupervisorAssessment,
    *,
    user,
) -> FYPProjectSupervisorAssessment:
    if not perm.user_may_finalize_supervisor_assessment(user, assessment):
        raise ValueError("You cannot finalize this supervisor assessment.")
    if assessment.status != FYPProjectSupervisorAssessmentStatus.DRAFT:
        raise ValueError("Only draft supervisor assessments can be finalized.")
    _validate_finalize_ready(assessment)
    now = timezone.now()
    assessment.status = FYPProjectSupervisorAssessmentStatus.FINALIZED
    assessment.finalized_by = user
    assessment.finalized_at = now
    assessment.save(update_fields=["status", "finalized_by", "finalized_at", "updated_at"])
    log_fyp(
        user,
        "FYP_SUPERVISOR_ASSESSMENT_FINALIZED",
        "FYPProjectSupervisorAssessment",
        assessment.pk,
        after={"workspace_id": assessment.workspace_id},
    )
    return assessment


def get_workspace_supervisor_assessment_summary(workspace: FYPProjectWorkspace) -> dict:
    assessment = getattr(workspace, "supervisor_assessment", None)
    assigned_count = workspace.proposal.students.count()
    if assessment is None:
        return {
            "status_label": "Not started",
            "status_code": None,
            "assessment": None,
            "assigned_students": assigned_count,
            "assessed_students": 0,
            "updated_at": None,
            "finalized_at": None,
            "excluded_from_plan": supervisor_assessment_excluded_from_approved_plan(workspace),
            "plan_pending_note": (
                "Assessment task plan is not approved yet. Supervisor assessment marks can be "
                "prepared but are not final until the plan is approved."
                if assessment_plan_pending_for_supervisor_assessment(workspace)
                else ""
            ),
        }
    sync_supervisor_assessment_student_rows(assessment)
    assessed_students = assessment.student_marks.filter(
        task_1_mark__isnull=False,
        task_2_mark__isnull=False,
        task_3_mark__isnull=False,
        task_4_mark__isnull=False,
        final_report_mark__isnull=False,
    ).count()
    status_label = assessment.get_status_display()
    if assessment.status == FYPProjectSupervisorAssessmentStatus.DRAFT and assessed_students == 0:
        status_label = "Draft"
    return {
        "status_label": status_label,
        "status_code": assessment.status,
        "assessment": assessment,
        "assigned_students": assigned_count,
        "assessed_students": assessed_students,
        "updated_at": assessment.updated_at,
        "finalized_at": assessment.finalized_at,
        "excluded_from_plan": supervisor_assessment_excluded_from_approved_plan(workspace),
        "plan_pending_note": (
            "Assessment task plan is not approved yet. Supervisor assessment marks can be "
            "prepared but are not final until the plan is approved."
            if assessment_plan_pending_for_supervisor_assessment(workspace)
            else ""
        ),
    }
