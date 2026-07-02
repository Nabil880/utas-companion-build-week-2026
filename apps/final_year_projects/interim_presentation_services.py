"""
FYP Interim Presentation panel workflow services (C6D / C6D.1).
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from .assessment_plan_services import get_assessment_plan_for_template
from .audit import log_fyp
from .models import (
    ACTIVE_INTERIM_ASSIGNMENT_STATUSES,
    FYPAssessmentTaskPlanStatus,
    FYPAssessmentTaskType,
    FYPInterimPresentationAssignment,
    FYPInterimPresentationAssignmentStatus,
    FYPInterimPresentationPanel,
    FYPInterimPresentationPanelMember,
    FYPInterimPresentationPanelMemberRole,
    FYPInterimPresentationPanelStatus,
    FYPInterimPresentationPanelSubmission,
    FYPInterimPresentationPanelSubmissionStudentMark,
    FYPInterimPresentationSubmissionStatus,
    FYPProjectInterimPresentationAssessment,
    FYPProjectInterimPresentationAssessmentStatus,
    FYPProjectInterimPresentationStudentMark,
    FYPProjectWorkspace,
    FYPProjectWorkspaceStatus,
    INTERIM_PRESENTATION_TOTAL_MAX,
    ProjectCoordinatorLevel,
)
from . import permissions as perm
from .tasks import (
    complete_interim_marking_task_for_submission,
    ensure_interim_marking_tasks_for_assignment,
    refresh_interim_marking_task_schedule,
)

User = get_user_model()

COMPONENT_FIELDS = (
    "technical_skills_mark",
    "questions_answers_mark",
    "communication_skills_mark",
    "time_management_mark",
    "progress_mark",
)

COMPONENT_FIELD_MAX = {
    "technical_skills_mark": Decimal("3"),
    "questions_answers_mark": Decimal("3"),
    "communication_skills_mark": Decimal("2"),
    "time_management_mark": Decimal("1"),
    "progress_mark": Decimal("1"),
}

INTERIM_PRESENTATION_EXCLUDED_NOTE = (
    "Interim Presentation is not included in the approved assessment task plan."
)

INTERIM_PLAN_PENDING_FINALIZE_NOTE = (
    "Assessment task plan is not approved yet. Interim presentation setup and mark entry "
    "can be prepared, but finalization is blocked until the plan is approved."
)

MARKS_DATE_GATE_MESSAGE = "Marks can be entered on the scheduled presentation date."


def interim_presentation_in_approved_plan(workspace: FYPProjectWorkspace) -> bool:
    plan = get_assessment_plan_for_template(workspace.template)
    if plan is None or plan.status != FYPAssessmentTaskPlanStatus.APPROVED:
        return True
    return plan.items.filter(task_type=FYPAssessmentTaskType.INTERIM_PRESENTATION).exists()


def interim_presentation_excluded_from_approved_plan(workspace: FYPProjectWorkspace) -> bool:
    plan = get_assessment_plan_for_template(workspace.template)
    if plan is None or plan.status != FYPAssessmentTaskPlanStatus.APPROVED:
        return False
    return not plan.items.filter(task_type=FYPAssessmentTaskType.INTERIM_PRESENTATION).exists()


def assessment_plan_pending_for_interim_presentation(workspace: FYPProjectWorkspace) -> bool:
    plan = get_assessment_plan_for_template(workspace.template)
    return plan is not None and plan.status != FYPAssessmentTaskPlanStatus.APPROVED


def interim_setup_allowed(user, workspace: FYPProjectWorkspace) -> bool:
    if user.is_superuser:
        return True
    return not interim_presentation_excluded_from_approved_plan(workspace)


def interim_finalization_allowed(workspace: FYPProjectWorkspace) -> tuple[bool, str]:
    if interim_presentation_excluded_from_approved_plan(workspace):
        return False, INTERIM_PRESENTATION_EXCLUDED_NOTE
    plan = get_assessment_plan_for_template(workspace.template)
    if plan is None or plan.status != FYPAssessmentTaskPlanStatus.APPROVED:
        return False, INTERIM_PLAN_PENDING_FINALIZE_NOTE
    if not plan.items.filter(task_type=FYPAssessmentTaskType.INTERIM_PRESENTATION).exists():
        return False, INTERIM_PRESENTATION_EXCLUDED_NOTE
    return True, ""


def get_active_interim_assignment(workspace: FYPProjectWorkspace) -> FYPInterimPresentationAssignment | None:
    return (
        workspace.interim_presentation_assignments.filter(status__in=ACTIVE_INTERIM_ASSIGNMENT_STATUSES)
        .select_related("panel")
        .order_by("-pk")
        .first()
    )


def interim_marks_entry_enabled(assignment: FYPInterimPresentationAssignment) -> bool:
    return timezone.localdate() >= assignment.scheduled_date


def _parse_component_mark(field: str, value) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("Marks must be numbers.") from None
    maximum = COMPONENT_FIELD_MAX[field]
    if parsed < 0 or parsed > maximum:
        label = field.replace("_mark", "").replace("_", " ").title()
        raise ValueError(f"{label} must be between 0 and {maximum}.")
    return parsed


def calculate_interim_submission_student_total(
    mark_row: FYPInterimPresentationPanelSubmissionStudentMark,
) -> Decimal:
    total = Decimal("0")
    has_any = False
    for field in COMPONENT_FIELDS:
        value = getattr(mark_row, field)
        if value is not None:
            total += value
            has_any = True
    if not has_any:
        return Decimal("0")
    if total > Decimal(str(INTERIM_PRESENTATION_TOTAL_MAX)):
        raise ValueError(f"Total mark cannot exceed {INTERIM_PRESENTATION_TOTAL_MAX}.")
    return total


calculate_student_interim_total = calculate_interim_submission_student_total


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def validate_interim_panel_ready(panel: FYPInterimPresentationPanel) -> None:
    members = list(panel.members.select_related("user").all())
    if not members:
        raise ValueError("Add at least one panel member before issuing tasks.")
    heads = [m for m in members if m.role == FYPInterimPresentationPanelMemberRole.HEAD]
    if len(heads) != 1:
        raise ValueError("The panel must have exactly one panel head.")


def create_interim_panel(
    *,
    template,
    level: str,
    name: str,
    user,
) -> FYPInterimPresentationPanel:
    if level not in ProjectCoordinatorLevel.values:
        raise ValueError("Invalid project level.")
    if not perm.user_may_create_interim_panel(user, template, level):
        raise ValueError("You cannot create interim presentation panels for this level.")
    panel = FYPInterimPresentationPanel.objects.create(
        template=template,
        level=level,
        name=name.strip(),
        status=FYPInterimPresentationPanelStatus.DRAFT,
        created_by=user,
    )
    log_fyp(
        user,
        "FYP_INTERIM_PANEL_CREATED",
        "FYPInterimPresentationPanel",
        panel.pk,
        after={"template_id": template.pk, "level": level},
    )
    return panel


def update_interim_panel(*, panel: FYPInterimPresentationPanel, name: str, user) -> FYPInterimPresentationPanel:
    if not perm.user_may_manage_interim_panels(user, panel.template, panel.level):
        raise ValueError("You cannot edit this interim presentation panel.")
    panel.name = name.strip()
    panel.save(update_fields=["name", "updated_at"])
    log_fyp(
        user,
        "FYP_INTERIM_PANEL_UPDATED",
        "FYPInterimPresentationPanel",
        panel.pk,
        after={"name": panel.name},
    )
    return panel


def add_interim_panel_member(
    *,
    panel: FYPInterimPresentationPanel,
    user_id: int,
    role: str,
    display_order: int,
    actor,
) -> FYPInterimPresentationPanelMember:
    if not perm.user_may_manage_interim_panels(actor, panel.template, panel.level):
        raise ValueError("You cannot manage this interim presentation panel.")
    if role not in FYPInterimPresentationPanelMemberRole.values:
        raise ValueError("Invalid panel member role.")
    member_user = User.objects.filter(pk=user_id).first()
    if not member_user:
        raise ValueError("Invalid panel member.")
    perm.require_staff_user_matches_template_branch(member_user, panel.template)
    if panel.members.filter(user_id=user_id).exists():
        raise ValueError("This staff member is already on the panel.")
    if (
        role == FYPInterimPresentationPanelMemberRole.HEAD
        and panel.members.filter(role=FYPInterimPresentationPanelMemberRole.HEAD).exists()
    ):
        raise ValueError("This panel already has a panel head.")
    member = FYPInterimPresentationPanelMember.objects.create(
        panel=panel,
        user_id=user_id,
        role=role,
        display_order=display_order or 1,
        added_by=actor,
    )
    if panel.status == FYPInterimPresentationPanelStatus.DRAFT and panel.members.exists():
        panel.status = FYPInterimPresentationPanelStatus.ACTIVE
        panel.save(update_fields=["status", "updated_at"])
    log_fyp(
        actor,
        "FYP_INTERIM_PANEL_MEMBER_ADDED",
        "FYPInterimPresentationPanelMember",
        member.pk,
        after={"panel_id": panel.pk, "user_id": user_id, "role": role},
    )
    return member


def remove_interim_panel_member(*, member: FYPInterimPresentationPanelMember, actor) -> None:
    panel = member.panel
    if not perm.user_may_manage_interim_panels(actor, panel.template, panel.level):
        raise ValueError("You cannot manage this interim presentation panel.")
    if panel.assignments.filter(
        status__in=ACTIVE_INTERIM_ASSIGNMENT_STATUSES,
    ).exists():
        raise ValueError("Remove active assignments before changing panel membership.")
    member_id = member.pk
    user_id = member.user_id
    member.delete()
    log_fyp(
        actor,
        "FYP_INTERIM_PANEL_MEMBER_REMOVED",
        "FYPInterimPresentationPanelMember",
        member_id,
        after={"panel_id": panel.pk, "user_id": user_id},
    )


def assign_interim_panel_to_workspace(
    *,
    workspace: FYPProjectWorkspace,
    panel: FYPInterimPresentationPanel,
    scheduled_date,
    start_time,
    end_time=None,
    venue: str = "",
    user,
) -> FYPInterimPresentationAssignment:
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        raise ValueError("Interim presentation is only available for active workspaces.")
    if not perm.user_may_assign_interim_panel(user, workspace):
        raise ValueError("You cannot assign interim presentation panels for this workspace.")
    if panel.template_id != workspace.template_id or panel.level != workspace.level:
        raise ValueError("Panel level and specialization must match the project workspace.")
    if get_active_interim_assignment(workspace) is not None:
        raise ValueError("This workspace already has an active interim presentation assignment.")
    validate_interim_panel_ready(panel)
    assignment = FYPInterimPresentationAssignment.objects.create(
        workspace=workspace,
        panel=panel,
        scheduled_date=scheduled_date,
        start_time=start_time,
        end_time=end_time,
        venue=(venue or "").strip(),
        status=FYPInterimPresentationAssignmentStatus.DRAFT,
    )
    log_fyp(
        user,
        "FYP_INTERIM_ASSIGNMENT_CREATED",
        "FYPInterimPresentationAssignment",
        assignment.pk,
        after={"workspace_id": workspace.pk, "panel_id": panel.pk},
    )
    return assignment


def update_interim_assignment_schedule(
    *,
    assignment: FYPInterimPresentationAssignment,
    scheduled_date,
    start_time,
    end_time=None,
    venue: str | None = None,
    user,
) -> FYPInterimPresentationAssignment:
    if not perm.user_may_update_interim_assignment_schedule(user, assignment):
        raise ValueError("You cannot update this interim presentation schedule.")
    if assignment.status == FYPInterimPresentationAssignmentStatus.FINALIZED:
        raise ValueError("Finalized interim presentation assignments cannot be changed.")
    assignment.scheduled_date = scheduled_date
    assignment.start_time = start_time
    assignment.end_time = end_time
    if venue is not None:
        assignment.venue = venue.strip()
    assignment.save(update_fields=["scheduled_date", "start_time", "end_time", "venue", "updated_at"])
    refresh_interim_marking_task_schedule(assignment)
    log_fyp(
        user,
        "FYP_INTERIM_ASSIGNMENT_UPDATED",
        "FYPInterimPresentationAssignment",
        assignment.pk,
        after={
            "scheduled_date": str(scheduled_date),
            "start_time": str(start_time),
        },
    )
    return assignment


def sync_interim_submission_student_rows(
    submission: FYPInterimPresentationPanelSubmission,
) -> None:
    if submission.status == FYPInterimPresentationSubmissionStatus.SUBMITTED:
        return
    workspace = submission.assignment.workspace
    current_students = list(workspace.proposal.students.order_by("student_name", "pk"))
    current_ids = {student.pk for student in current_students}
    submission.student_marks.exclude(proposal_student_id__in=current_ids).delete()
    existing_ids = set(submission.student_marks.values_list("proposal_student_id", flat=True))
    for student in current_students:
        if student.pk in existing_ids:
            mark_row = submission.student_marks.get(proposal_student=student)
            mark_row.student_id_snapshot = student.student_id
            mark_row.student_name_snapshot = student.student_name
            mark_row.save(
                update_fields=["student_id_snapshot", "student_name_snapshot", "updated_at"]
            )
            continue
        FYPInterimPresentationPanelSubmissionStudentMark.objects.create(
            submission=submission,
            proposal_student=student,
            student_id_snapshot=student.student_id,
            student_name_snapshot=student.student_name,
        )


def get_or_create_panel_submission(
    assignment: FYPInterimPresentationAssignment,
    panel_member: FYPInterimPresentationPanelMember,
) -> FYPInterimPresentationPanelSubmission:
    submission, _created = FYPInterimPresentationPanelSubmission.objects.get_or_create(
        assignment=assignment,
        panel_member=panel_member,
        defaults={
            "assessor": panel_member.user,
            "status": FYPInterimPresentationSubmissionStatus.PENDING,
        },
    )
    sync_interim_submission_student_rows(submission)
    return submission


def issue_interim_marking_tasks(*, assignment: FYPInterimPresentationAssignment, user) -> None:
    if not perm.user_may_issue_interim_marking_tasks(user, assignment):
        raise ValueError("You cannot issue interim presentation marking tasks.")
    if assignment.status == FYPInterimPresentationAssignmentStatus.FINALIZED:
        raise ValueError("Finalized assignments cannot issue tasks.")
    validate_interim_panel_ready(assignment.panel)
    workspace = assignment.workspace
    if not interim_setup_allowed(user, workspace):
        raise ValueError(INTERIM_PRESENTATION_EXCLUDED_NOTE)
    now = timezone.now()
    for member in assignment.panel.members.select_related("user").all():
        submission = get_or_create_panel_submission(assignment, member)
        if submission.status == FYPInterimPresentationSubmissionStatus.PENDING:
            submission.status = FYPInterimPresentationSubmissionStatus.DRAFT
            submission.save(update_fields=["status", "updated_at"])
    ensure_interim_marking_tasks_for_assignment(assignment, actor=user)
    assignment.status = FYPInterimPresentationAssignmentStatus.TASKS_ISSUED
    assignment.initiated_by = user
    assignment.initiated_at = assignment.initiated_at or now
    assignment.save(update_fields=["status", "initiated_by", "initiated_at", "updated_at"])
    log_fyp(
        user,
        "FYP_INTERIM_MARKING_TASKS_ISSUED",
        "FYPInterimPresentationAssignment",
        assignment.pk,
        after={"workspace_id": workspace.pk},
    )


def _refresh_assignment_progress(assignment: FYPInterimPresentationAssignment) -> None:
    if assignment.status == FYPInterimPresentationAssignmentStatus.FINALIZED:
        return
    submissions = list(assignment.submissions.all())
    if not submissions:
        return
    submitted_count = sum(
        1 for s in submissions if s.status == FYPInterimPresentationSubmissionStatus.SUBMITTED
    )
    if submitted_count == 0:
        if assignment.status != FYPInterimPresentationAssignmentStatus.TASKS_ISSUED:
            assignment.status = FYPInterimPresentationAssignmentStatus.TASKS_ISSUED
            assignment.save(update_fields=["status", "updated_at"])
        return
    if submitted_count == len(submissions):
        assignment.status = FYPInterimPresentationAssignmentStatus.READY_TO_FINALIZE
    else:
        assignment.status = FYPInterimPresentationAssignmentStatus.MARKING_IN_PROGRESS
    assignment.save(update_fields=["status", "updated_at"])


def save_interim_panel_submission_draft(
    submission: FYPInterimPresentationPanelSubmission,
    data,
    *,
    user,
) -> FYPInterimPresentationPanelSubmission:
    if not perm.user_may_edit_interim_submission(user, submission):
        raise ValueError("You cannot edit this interim presentation submission.")
    if submission.status == FYPInterimPresentationSubmissionStatus.SUBMITTED:
        raise ValueError("Submitted interim presentation marks cannot be edited.")
    if not interim_marks_entry_enabled(submission.assignment):
        raise ValueError(MARKS_DATE_GATE_MESSAGE)
    sync_interim_submission_student_rows(submission)
    if "panel_comments" in data:
        submission.panel_comments = (data.get("panel_comments") or "").strip()
    for mark_row in submission.student_marks.select_related("proposal_student").all():
        prefix = f"student_{mark_row.proposal_student_id}_"
        for field in COMPONENT_FIELDS:
            if f"{prefix}{field}" in data:
                setattr(mark_row, field, _parse_component_mark(field, data.get(f"{prefix}{field}")))
        mark_row.total_mark = calculate_interim_submission_student_total(mark_row)
        mark_row.save()
    if submission.status == FYPInterimPresentationSubmissionStatus.PENDING:
        submission.status = FYPInterimPresentationSubmissionStatus.DRAFT
    submission.save(update_fields=["panel_comments", "status", "updated_at"])
    _refresh_assignment_progress(submission.assignment)
    log_fyp(
        user,
        "FYP_INTERIM_MARKS_SAVED",
        "FYPInterimPresentationPanelSubmission",
        submission.pk,
        after={"assignment_id": submission.assignment_id},
    )
    return submission


def _validate_submission_ready(submission: FYPInterimPresentationPanelSubmission) -> None:
    sync_interim_submission_student_rows(submission)
    students = list(submission.assignment.workspace.proposal.students.all())
    if not students:
        raise ValueError("Assign at least one student before submitting interim presentation marks.")
    mark_rows = list(submission.student_marks.select_related("proposal_student").all())
    if len(mark_rows) != len(students):
        raise ValueError("Interim presentation rows must match assigned students.")
    for mark_row in mark_rows:
        for field in COMPONENT_FIELDS:
            if getattr(mark_row, field) is None:
                label = mark_row.student_name_snapshot or mark_row.student_id_snapshot
                raise ValueError(f"All component marks are required for {label}.")
        calculate_interim_submission_student_total(mark_row)


def submit_interim_panel_submission(
    submission: FYPInterimPresentationPanelSubmission,
    data,
    *,
    user,
) -> FYPInterimPresentationPanelSubmission:
    if not perm.user_may_submit_interim_submission(user, submission):
        raise ValueError("You cannot submit this interim presentation submission.")
    if not interim_marks_entry_enabled(submission.assignment):
        raise ValueError(MARKS_DATE_GATE_MESSAGE)
    save_interim_panel_submission_draft(submission, data, user=user)
    signature_name = (data.get("signature_name") or "").strip()
    if not signature_name:
        raise ValueError("Signature name is required to submit interim presentation marks.")
    if data.get("signature_confirm") not in ("1", "on", "true", True):
        raise ValueError("Confirm your attestation before submitting.")
    _validate_submission_ready(submission)
    now = timezone.now()
    submission.signature_name = signature_name
    submission.signed_at = now
    submission.submitted_at = now
    submission.status = FYPInterimPresentationSubmissionStatus.SUBMITTED
    submission.save(
        update_fields=[
            "signature_name",
            "signed_at",
            "submitted_at",
            "status",
            "updated_at",
        ]
    )
    complete_interim_marking_task_for_submission(submission)
    _refresh_assignment_progress(submission.assignment)
    log_fyp(
        user,
        "FYP_INTERIM_MARKS_SUBMITTED",
        "FYPInterimPresentationPanelSubmission",
        submission.pk,
        after={"assignment_id": submission.assignment_id},
    )
    return submission


def get_interim_assignment_submission_summary(assignment: FYPInterimPresentationAssignment) -> dict:
    submissions = list(
        assignment.submissions.select_related("panel_member__user", "assessor").order_by(
            "panel_member__display_order", "pk"
        )
    )
    submitted = [s for s in submissions if s.status == FYPInterimPresentationSubmissionStatus.SUBMITTED]
    missing = [s for s in submissions if s.status != FYPInterimPresentationSubmissionStatus.SUBMITTED]
    return {
        "submissions": submissions,
        "submitted_count": len(submitted),
        "missing_count": len(missing),
        "total_count": len(submissions),
        "all_submitted": bool(submissions) and not missing,
    }


def _ordered_submissions_for_merge(assignment: FYPInterimPresentationAssignment):
    submissions = list(
        assignment.submissions.filter(
            status=FYPInterimPresentationSubmissionStatus.SUBMITTED
        ).select_related("panel_member__user", "assessor")
    )
    head = [s for s in submissions if s.panel_member.role == FYPInterimPresentationPanelMemberRole.HEAD]
    members = [
        s for s in submissions if s.panel_member.role != FYPInterimPresentationPanelMemberRole.HEAD
    ]
    members.sort(key=lambda s: (s.panel_member.display_order, s.assessor.get_full_name() if s.assessor else ""))
    return head + members


def merge_interim_panel_comments(assignment: FYPInterimPresentationAssignment) -> str:
    lines: list[str] = []
    for submission in _ordered_submissions_for_merge(assignment):
        comments = (submission.panel_comments or "").strip()
        if not comments:
            continue
        assessor = submission.assessor
        name = submission.signature_name or (
            assessor.get_full_name() if assessor else "Assessor"
        )
        role_label = (
            "Panel Head"
            if submission.panel_member.role == FYPInterimPresentationPanelMemberRole.HEAD
            else "Panel Member"
        )
        lines.append(f"{role_label} — {name}: {comments}")
    return "\n\n".join(lines)


def calculate_final_interim_averages(
    assignment: FYPInterimPresentationAssignment,
) -> list[dict]:
    submitted = _ordered_submissions_for_merge(assignment)
    if not submitted:
        return []
    workspace = assignment.workspace
    students = list(workspace.proposal.students.order_by("student_name", "pk"))
    rows: list[dict] = []
    for student in students:
        component_avgs: dict[str, Decimal | None] = {}
        for field in COMPONENT_FIELDS:
            values = []
            for submission in submitted:
                mark_row = submission.student_marks.filter(proposal_student=student).first()
                if mark_row is None:
                    continue
                value = getattr(mark_row, field)
                if value is not None:
                    values.append(value)
            component_avgs[field] = _quantize(sum(values) / Decimal(len(values))) if values else None
        total = Decimal("0")
        for field in COMPONENT_FIELDS:
            value = component_avgs[field]
            if value is None:
                total = Decimal("0")
                break
            total += value
        else:
            total = _quantize(total)
        rows.append(
            {
                "proposal_student": student,
                "student_id_snapshot": student.student_id,
                "student_name_snapshot": student.student_name,
                **component_avgs,
                "total_mark": total,
            }
        )
    return rows


def finalize_interim_assignment(
    assignment: FYPInterimPresentationAssignment,
    *,
    user,
) -> FYPProjectInterimPresentationAssessment:
    if not perm.user_may_finalize_interim_assignment(user, assignment):
        raise ValueError("You cannot finalize this interim presentation assignment.")
    if assignment.status == FYPInterimPresentationAssignmentStatus.FINALIZED:
        raise ValueError("This interim presentation assignment is already finalized.")
    summary = get_interim_assignment_submission_summary(assignment)
    if not summary["all_submitted"]:
        raise ValueError("All panel members must submit marks before finalization.")
    allowed, message = interim_finalization_allowed(assignment.workspace)
    if not allowed:
        raise ValueError(message)
    averaged_rows = calculate_final_interim_averages(assignment)
    if not averaged_rows:
        raise ValueError("No averaged interim presentation marks are available.")
    merged_comments = merge_interim_panel_comments(assignment)
    now = timezone.now()
    with transaction.atomic():
        assessment, _created = FYPProjectInterimPresentationAssessment.objects.get_or_create(
            workspace=assignment.workspace,
            defaults={
                "status": FYPProjectInterimPresentationAssessmentStatus.FINALIZED,
                "created_by": user,
            },
        )
        assessment.source_assignment = assignment
        assessment.status = FYPProjectInterimPresentationAssessmentStatus.FINALIZED
        assessment.panel_comments = merged_comments
        assessment.finalized_by = user
        assessment.finalized_at = now
        assessment.save()
        assessment.student_marks.all().delete()
        for row in averaged_rows:
            FYPProjectInterimPresentationStudentMark.objects.create(
                assessment=assessment,
                proposal_student=row["proposal_student"],
                student_id_snapshot=row["student_id_snapshot"],
                student_name_snapshot=row["student_name_snapshot"],
                technical_skills_mark=row["technical_skills_mark"],
                questions_answers_mark=row["questions_answers_mark"],
                communication_skills_mark=row["communication_skills_mark"],
                time_management_mark=row["time_management_mark"],
                progress_mark=row["progress_mark"],
                total_mark=row["total_mark"],
            )
        assignment.status = FYPInterimPresentationAssignmentStatus.FINALIZED
        assignment.finalized_by = user
        assignment.finalized_at = now
        assignment.save(update_fields=["status", "finalized_by", "finalized_at", "updated_at"])
    log_fyp(
        user,
        "FYP_INTERIM_MARKS_FINALIZED",
        "FYPInterimPresentationAssignment",
        assignment.pk,
        after={"workspace_id": assignment.workspace_id, "assessment_id": assessment.pk},
    )
    return assessment


def _assignment_status_label(assignment: FYPInterimPresentationAssignment | None) -> str:
    if assignment is None:
        return "Not scheduled"
    return assignment.get_status_display()


def get_workspace_interim_presentation_summary(workspace: FYPProjectWorkspace) -> dict:
    assignment = get_active_interim_assignment(workspace)
    if assignment is None:
        assignment = (
            workspace.interim_presentation_assignments.filter(
                status=FYPInterimPresentationAssignmentStatus.FINALIZED
            )
            .order_by("-finalized_at", "-pk")
            .first()
        )
    assessment = getattr(workspace, "interim_presentation_assessment", None)
    assigned_count = workspace.proposal.students.count()
    plan_pending_note = (
        INTERIM_PLAN_PENDING_FINALIZE_NOTE
        if assessment_plan_pending_for_interim_presentation(workspace)
        else ""
    )
    excluded = interim_presentation_excluded_from_approved_plan(workspace)
    if assignment is None and assessment is None:
        return {
            "status_label": "Not scheduled",
            "status_code": None,
            "assignment": None,
            "assessment": None,
            "assigned_students": assigned_count,
            "assessed_students": 0,
            "updated_at": None,
            "finalized_at": None,
            "excluded_from_plan": excluded,
            "plan_pending_note": plan_pending_note,
            "schedule_label": "",
        }
    if assessment and assessment.status == FYPProjectInterimPresentationAssessmentStatus.FINALIZED:
        assessed_students = assessment.student_marks.count()
        return {
            "status_label": "Finalized",
            "status_code": "FINALIZED",
            "assignment": assignment,
            "assessment": assessment,
            "assigned_students": assigned_count,
            "assessed_students": assessed_students,
            "updated_at": assessment.updated_at,
            "finalized_at": assessment.finalized_at,
            "excluded_from_plan": excluded,
            "plan_pending_note": plan_pending_note,
            "schedule_label": _schedule_label(assignment),
        }
    submission_summary = (
        get_interim_assignment_submission_summary(assignment) if assignment else None
    )
    assessed_students = submission_summary["submitted_count"] if submission_summary else 0
    return {
        "status_label": _assignment_status_label(assignment),
        "status_code": assignment.status if assignment else None,
        "assignment": assignment,
        "assessment": assessment,
        "assigned_students": assigned_count,
        "assessed_students": assessed_students,
        "updated_at": assignment.updated_at if assignment else None,
        "finalized_at": assignment.finalized_at if assignment else None,
        "excluded_from_plan": excluded,
        "plan_pending_note": plan_pending_note,
        "schedule_label": _schedule_label(assignment),
        "submission_summary": submission_summary,
    }


def _schedule_label(assignment: FYPInterimPresentationAssignment | None) -> str:
    if assignment is None:
        return ""
    label = assignment.scheduled_date.strftime("%Y-%m-%d")
    label += f" {assignment.start_time.strftime('%H:%M')}"
    if assignment.end_time:
        label += f" – {assignment.end_time.strftime('%H:%M')}"
    if assignment.venue:
        label += f" · {assignment.venue}"
    return label


def submission_signature_rows(assignment: FYPInterimPresentationAssignment) -> list[dict]:
    rows = []
    for submission in _ordered_submissions_for_merge(assignment):
        assessor = submission.assessor
        rows.append(
            {
                "role_label": (
                    "Panel Head"
                    if submission.panel_member.role == FYPInterimPresentationPanelMemberRole.HEAD
                    else "Panel Member"
                ),
                "display_order": submission.panel_member.display_order,
                "name": submission.signature_name
                or (assessor.get_full_name() if assessor else ""),
                "signed_at": submission.signed_at,
            }
        )
    return rows
