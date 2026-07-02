"""
FYP Final Presentation / Poster panel workflow services (C6E).
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from apps.auth_security.hashing import hash_identifier

from .assessment_plan_services import get_assessment_plan_for_template
from .audit import log_fyp
from .models import (
    ACTIVE_FINAL_PRESENTATION_ASSIGNMENT_STATUSES,
    FINAL_PRESENTATION_TOTAL_MAX,
    FYPAssessmentTaskPlanStatus,
    FYPAssessmentTaskType,
    FYPFinalPresentationAssignment,
    FYPFinalPresentationAssignmentStatus,
    FYPFinalPresentationExternalPanelMember,
    FYPFinalPresentationPanel,
    FYPFinalPresentationPanelMember,
    FYPFinalPresentationPanelMemberRole,
    FYPFinalPresentationPanelStatus,
    FYPFinalPresentationPanelSubmission,
    FYPFinalPresentationPanelSubmissionStudentMark,
    FYPFinalPresentationSubmissionStatus,
    FYPProjectFinalPresentationAssessment,
    FYPProjectFinalPresentationAssessmentStatus,
    FYPProjectFinalPresentationStudentMark,
    FYPProjectWorkspace,
    FYPProjectWorkspaceStatus,
    ProjectCoordinatorLevel,
)
from . import permissions as perm
from .tasks import (
    complete_final_presentation_marking_task_for_submission,
    ensure_final_presentation_marking_tasks_for_assignment,
    refresh_final_presentation_marking_task_schedule,
)

User = get_user_model()

TOKEN_HASH_NAMESPACE = "fyp_final_presentation_external"
EXTERNAL_TOKEN_INVALID_MESSAGE = "This final presentation link is no longer valid."

COMPONENT_FIELDS = (
    "technical_skills_mark",
    "questions_answers_mark",
    "communication_skills_mark",
    "time_management_mark",
    "objective_achievement_mark",
    "poster_mark",
)

COMPONENT_FIELD_MAX = {
    "technical_skills_mark": Decimal("8"),
    "questions_answers_mark": Decimal("10"),
    "communication_skills_mark": Decimal("3"),
    "time_management_mark": Decimal("1"),
    "objective_achievement_mark": Decimal("3"),
    "poster_mark": Decimal("5"),
}

FINAL_PRESENTATION_EXCLUDED_NOTE = (
    "Final Presentation / Poster is not included in the approved assessment task plan."
)

FINAL_PLAN_PENDING_FINALIZE_NOTE = (
    "Assessment task plan is not approved yet. Final presentation/poster setup and mark entry "
    "can be prepared, but finalization is blocked until the plan is approved."
)

MARKS_DATE_GATE_MESSAGE = "Marks can be entered on the scheduled presentation date."


def hash_external_final_panel_token(raw_token: str) -> str:
    return hash_identifier(raw_token.strip(), namespace=TOKEN_HASH_NAMESPACE)


def final_presentation_excluded_from_approved_plan(workspace: FYPProjectWorkspace) -> bool:
    plan = get_assessment_plan_for_template(workspace.template)
    if plan is None or plan.status != FYPAssessmentTaskPlanStatus.APPROVED:
        return False
    return not plan.items.filter(task_type=FYPAssessmentTaskType.FINAL_PRESENTATION_POSTER).exists()


def assessment_plan_pending_for_final_presentation(workspace: FYPProjectWorkspace) -> bool:
    plan = get_assessment_plan_for_template(workspace.template)
    return plan is not None and plan.status != FYPAssessmentTaskPlanStatus.APPROVED


def final_setup_allowed(user, workspace: FYPProjectWorkspace) -> bool:
    if user and getattr(user, "is_superuser", False):
        return True
    return not final_presentation_excluded_from_approved_plan(workspace)


def final_finalization_allowed(workspace: FYPProjectWorkspace) -> tuple[bool, str]:
    if final_presentation_excluded_from_approved_plan(workspace):
        return False, FINAL_PRESENTATION_EXCLUDED_NOTE
    plan = get_assessment_plan_for_template(workspace.template)
    if plan is None or plan.status != FYPAssessmentTaskPlanStatus.APPROVED:
        return False, FINAL_PLAN_PENDING_FINALIZE_NOTE
    if not plan.items.filter(task_type=FYPAssessmentTaskType.FINAL_PRESENTATION_POSTER).exists():
        return False, FINAL_PRESENTATION_EXCLUDED_NOTE
    return True, ""


def get_active_final_presentation_assignment(
    workspace: FYPProjectWorkspace,
) -> FYPFinalPresentationAssignment | None:
    return (
        workspace.final_presentation_assignments.filter(status__in=ACTIVE_FINAL_PRESENTATION_ASSIGNMENT_STATUSES)
        .select_related("panel")
        .order_by("-pk")
        .first()
    )


def final_marks_entry_enabled(assignment: FYPFinalPresentationAssignment) -> bool:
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


def calculate_final_submission_student_total(
    mark_row: FYPFinalPresentationPanelSubmissionStudentMark,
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
    if total > Decimal(str(FINAL_PRESENTATION_TOTAL_MAX)):
        raise ValueError(f"Total mark cannot exceed {FINAL_PRESENTATION_TOTAL_MAX}.")
    return total


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def validate_final_presentation_panel_ready(panel: FYPFinalPresentationPanel) -> None:
    members = list(panel.members.select_related("user").all())
    if not members:
        raise ValueError("Add at least one panel member before issuing tasks.")
    heads = [m for m in members if m.role == FYPFinalPresentationPanelMemberRole.HEAD]
    if len(heads) != 1:
        raise ValueError("The panel must have exactly one panel head.")


def create_final_presentation_panel(*, template, level: str, name: str, user) -> FYPFinalPresentationPanel:
    if level not in ProjectCoordinatorLevel.values:
        raise ValueError("Invalid project level.")
    if not perm.user_may_create_final_presentation_panel(user, template, level):
        raise ValueError("You cannot create final presentation panels for this level.")
    panel = FYPFinalPresentationPanel.objects.create(
        template=template,
        level=level,
        name=name.strip(),
        status=FYPFinalPresentationPanelStatus.DRAFT,
        created_by=user,
    )
    log_fyp(user, "FYP_FINAL_PRESENTATION_PANEL_CREATED", "FYPFinalPresentationPanel", panel.pk, after={"template_id": template.pk, "level": level})
    return panel


def update_final_presentation_panel(*, panel: FYPFinalPresentationPanel, name: str, user) -> FYPFinalPresentationPanel:
    if not perm.user_may_manage_final_presentation_panels(user, panel.template, panel.level):
        raise ValueError("You cannot edit this final presentation panel.")
    panel.name = name.strip()
    panel.save(update_fields=["name", "updated_at"])
    log_fyp(user, "FYP_FINAL_PRESENTATION_PANEL_UPDATED", "FYPFinalPresentationPanel", panel.pk, after={"name": panel.name})
    return panel


def add_final_presentation_panel_member(*, panel, user_id: int, role: str, display_order: int, actor):
    if not perm.user_may_manage_final_presentation_panels(actor, panel.template, panel.level):
        raise ValueError("You cannot manage this final presentation panel.")
    if role not in FYPFinalPresentationPanelMemberRole.values:
        raise ValueError("Invalid panel member role.")
    member_user = User.objects.filter(pk=user_id).first()
    if not member_user:
        raise ValueError("Invalid panel member.")
    perm.require_staff_user_matches_template_branch(member_user, panel.template)
    if panel.members.filter(user_id=user_id).exists():
        raise ValueError("This staff member is already on the panel.")
    if role == FYPFinalPresentationPanelMemberRole.HEAD and panel.members.filter(role=FYPFinalPresentationPanelMemberRole.HEAD).exists():
        raise ValueError("This panel already has a panel head.")
    member = FYPFinalPresentationPanelMember.objects.create(
        panel=panel, user_id=user_id, role=role, display_order=display_order or 1, added_by=actor,
    )
    if panel.status == FYPFinalPresentationPanelStatus.DRAFT and panel.members.exists():
        panel.status = FYPFinalPresentationPanelStatus.ACTIVE
        panel.save(update_fields=["status", "updated_at"])
    log_fyp(actor, "FYP_FINAL_PRESENTATION_PANEL_MEMBER_ADDED", "FYPFinalPresentationPanelMember", member.pk, after={"panel_id": panel.pk, "user_id": user_id, "role": role})
    return member


def remove_final_presentation_panel_member(*, member: FYPFinalPresentationPanelMember, actor) -> None:
    panel = member.panel
    if not perm.user_may_manage_final_presentation_panels(actor, panel.template, panel.level):
        raise ValueError("You cannot manage this final presentation panel.")
    if panel.assignments.filter(status__in=ACTIVE_FINAL_PRESENTATION_ASSIGNMENT_STATUSES).exists():
        raise ValueError("Remove active assignments before changing panel membership.")
    member_id = member.pk
    user_id = member.user_id
    member.delete()
    log_fyp(actor, "FYP_FINAL_PRESENTATION_PANEL_MEMBER_REMOVED", "FYPFinalPresentationPanelMember", member_id, after={"panel_id": panel.pk, "user_id": user_id})


def assign_final_presentation_panel_to_workspace(
    *, workspace, panel, scheduled_date, start_time, end_time=None, venue="", user,
) -> FYPFinalPresentationAssignment:
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        raise ValueError("Final presentation is only available for active workspaces.")
    if not perm.user_may_assign_final_presentation_panel(user, workspace):
        raise ValueError("You cannot assign final presentation panels for this workspace.")
    if panel.template_id != workspace.template_id or panel.level != workspace.level:
        raise ValueError("Panel level and specialization must match the project workspace.")
    if get_active_final_presentation_assignment(workspace) is not None:
        raise ValueError("This workspace already has an active final presentation assignment.")
    validate_final_presentation_panel_ready(panel)
    assignment = FYPFinalPresentationAssignment.objects.create(
        workspace=workspace, panel=panel, scheduled_date=scheduled_date, start_time=start_time,
        end_time=end_time, venue=(venue or "").strip(), status=FYPFinalPresentationAssignmentStatus.DRAFT,
    )
    log_fyp(user, "FYP_FINAL_PRESENTATION_ASSIGNMENT_CREATED", "FYPFinalPresentationAssignment", assignment.pk, after={"workspace_id": workspace.pk, "panel_id": panel.pk})
    return assignment


def update_final_presentation_assignment_schedule(
    *, assignment, scheduled_date, start_time, end_time=None, venue=None, user,
) -> FYPFinalPresentationAssignment:
    if not perm.user_may_update_final_presentation_assignment_schedule(user, assignment):
        raise ValueError("You cannot update this final presentation schedule.")
    if assignment.status == FYPFinalPresentationAssignmentStatus.FINALIZED:
        raise ValueError("Finalized assignments cannot be changed.")
    assignment.scheduled_date = scheduled_date
    assignment.start_time = start_time
    assignment.end_time = end_time
    if venue is not None:
        assignment.venue = venue.strip()
    assignment.save(update_fields=["scheduled_date", "start_time", "end_time", "venue", "updated_at"])
    refresh_final_presentation_marking_task_schedule(assignment)
    log_fyp(user, "FYP_FINAL_PRESENTATION_ASSIGNMENT_UPDATED", "FYPFinalPresentationAssignment", assignment.pk, after={"scheduled_date": str(scheduled_date), "start_time": str(start_time)})
    return assignment


@dataclass
class ExternalTokenResult:
    external_member: FYPFinalPresentationExternalPanelMember
    raw_token: str
    public_path: str


def external_token_is_active_and_valid(external_member: FYPFinalPresentationExternalPanelMember) -> bool:
    if not external_member.is_active or external_member.revoked_at or not external_member.access_token_hash:
        return False
    if external_member.token_expires_at and external_member.token_expires_at <= timezone.now():
        return False
    return True


def generate_external_final_panel_access_token(external_member: FYPFinalPresentationExternalPanelMember) -> str:
    return secrets.token_urlsafe(32)


def validate_external_final_panel_access_token(raw_token: str) -> FYPFinalPresentationExternalPanelMember:
    if not raw_token or not raw_token.strip():
        raise ValueError(EXTERNAL_TOKEN_INVALID_MESSAGE)
    token_hash = hash_external_final_panel_token(raw_token)
    external_member = (
        FYPFinalPresentationExternalPanelMember.objects.select_related(
            "assignment__workspace__proposal", "assignment__panel"
        )
        .filter(access_token_hash=token_hash)
        .first()
    )
    if external_member is None or not external_token_is_active_and_valid(external_member):
        raise ValueError(EXTERNAL_TOKEN_INVALID_MESSAGE)
    return external_member


def get_external_submission_from_token(raw_token: str) -> FYPFinalPresentationPanelSubmission:
    external_member = validate_external_final_panel_access_token(raw_token)
    return get_or_create_final_panel_submission(external_member.assignment, external_member=external_member)


def add_external_final_panel_member(
    *, assignment, name: str, affiliation: str = "", email: str = "", display_order: int = 1, user,
) -> tuple[FYPFinalPresentationExternalPanelMember, ExternalTokenResult | None]:
    if not perm.user_may_add_external_final_panel_member(user, assignment):
        raise ValueError("You cannot add an external panel member for this assignment.")
    if assignment.status == FYPFinalPresentationAssignmentStatus.FINALIZED:
        raise ValueError("Finalized assignments cannot be changed.")
    external_member = FYPFinalPresentationExternalPanelMember.objects.create(
        assignment=assignment,
        name=name.strip(),
        affiliation=(affiliation or "").strip(),
        email=(email or "").strip(),
        display_order=display_order or 1,
        added_by=user,
    )
    get_or_create_final_panel_submission(assignment, external_member=external_member)
    log_fyp(user, "FYP_FINAL_PRESENTATION_EXTERNAL_MEMBER_ADDED", "FYPFinalPresentationExternalPanelMember", external_member.pk, after={"assignment_id": assignment.pk, "name": external_member.name})
    token_result = regenerate_external_final_panel_link(external_member=external_member, user=user)
    return external_member, token_result


def regenerate_external_final_panel_link(*, external_member, user) -> ExternalTokenResult:
    if not perm.user_may_add_external_final_panel_member(user, external_member.assignment):
        raise ValueError("You cannot regenerate this external link.")
    raw_token = generate_external_final_panel_access_token(external_member)
    now = timezone.now()
    external_member.access_token_hash = hash_external_final_panel_token(raw_token)
    external_member.token_created_at = now
    external_member.revoked_at = None
    external_member.token_expires_at = None
    external_member.save(update_fields=["access_token_hash", "token_created_at", "revoked_at", "token_expires_at"])
    log_fyp(user, "FYP_FINAL_PRESENTATION_EXTERNAL_LINK_REGENERATED", "FYPFinalPresentationExternalPanelMember", external_member.pk, after={"assignment_id": external_member.assignment_id})
    public_path = reverse_external_final_presentation_path(raw_token)
    return ExternalTokenResult(external_member=external_member, raw_token=raw_token, public_path=public_path)


def revoke_external_final_panel_link(*, external_member, user) -> None:
    if not perm.user_may_add_external_final_panel_member(user, external_member.assignment):
        raise ValueError("You cannot revoke this external link.")
    external_member.revoked_at = timezone.now()
    external_member.access_token_hash = ""
    external_member.save(update_fields=["revoked_at", "access_token_hash"])
    log_fyp(user, "FYP_FINAL_PRESENTATION_EXTERNAL_LINK_REVOKED", "FYPFinalPresentationExternalPanelMember", external_member.pk, after={"assignment_id": external_member.assignment_id})


def reverse_external_final_presentation_path(raw_token: str) -> str:
    from django.urls import reverse
    return reverse("final_year_projects:external_final_presentation", kwargs={"token": raw_token})


def sync_final_submission_student_rows(submission: FYPFinalPresentationPanelSubmission) -> None:
    if submission.status == FYPFinalPresentationSubmissionStatus.SUBMITTED:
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
            mark_row.save(update_fields=["student_id_snapshot", "student_name_snapshot", "updated_at"])
            continue
        FYPFinalPresentationPanelSubmissionStudentMark.objects.create(
            submission=submission,
            proposal_student=student,
            student_id_snapshot=student.student_id,
            student_name_snapshot=student.student_name,
        )


def get_or_create_final_panel_submission(
    assignment,
    *,
    panel_member=None,
    external_member=None,
) -> FYPFinalPresentationPanelSubmission:
    if panel_member is not None:
        submission, _created = FYPFinalPresentationPanelSubmission.objects.get_or_create(
            assignment=assignment,
            panel_member=panel_member,
            defaults={
                "assessor_user": panel_member.user,
                "assessor_name_snapshot": panel_member.user.get_full_name() or panel_member.user.username,
                "assessor_role_snapshot": panel_member.role,
                "status": FYPFinalPresentationSubmissionStatus.PENDING,
            },
        )
    elif external_member is not None:
        submission, _created = FYPFinalPresentationPanelSubmission.objects.get_or_create(
            assignment=assignment,
            external_member=external_member,
            defaults={
                "assessor_name_snapshot": external_member.name,
                "assessor_role_snapshot": "EXTERNAL",
                "status": FYPFinalPresentationSubmissionStatus.PENDING,
            },
        )
    else:
        raise ValueError("Panel member or external member is required.")
    sync_final_submission_student_rows(submission)
    return submission


def issue_final_presentation_marking_tasks(*, assignment, user) -> None:
    if not perm.user_may_issue_final_presentation_marking_tasks(user, assignment):
        raise ValueError("You cannot issue final presentation marking tasks.")
    if assignment.status == FYPFinalPresentationAssignmentStatus.FINALIZED:
        raise ValueError("Finalized assignments cannot issue tasks.")
    validate_final_presentation_panel_ready(assignment.panel)
    if not final_setup_allowed(user, assignment.workspace):
        raise ValueError(FINAL_PRESENTATION_EXCLUDED_NOTE)
    now = timezone.now()
    for member in assignment.panel.members.select_related("user").all():
        submission = get_or_create_final_panel_submission(assignment, panel_member=member)
        if submission.status == FYPFinalPresentationSubmissionStatus.PENDING:
            submission.status = FYPFinalPresentationSubmissionStatus.DRAFT
            submission.save(update_fields=["status", "updated_at"])
    for external_member in assignment.external_members.filter(is_active=True):
        submission = get_or_create_final_panel_submission(assignment, external_member=external_member)
        if submission.status == FYPFinalPresentationSubmissionStatus.PENDING:
            submission.status = FYPFinalPresentationSubmissionStatus.DRAFT
            submission.save(update_fields=["status", "updated_at"])
    ensure_final_presentation_marking_tasks_for_assignment(assignment, actor=user)
    assignment.status = FYPFinalPresentationAssignmentStatus.TASKS_ISSUED
    assignment.initiated_by = user
    assignment.initiated_at = assignment.initiated_at or now
    assignment.save(update_fields=["status", "initiated_by", "initiated_at", "updated_at"])
    log_fyp(user, "FYP_FINAL_PRESENTATION_MARKING_TASKS_ISSUED", "FYPFinalPresentationAssignment", assignment.pk, after={"workspace_id": assignment.workspace_id})


def _refresh_assignment_progress(assignment) -> None:
    if assignment.status == FYPFinalPresentationAssignmentStatus.FINALIZED:
        return
    required = _required_submissions(assignment)
    submitted_count = sum(1 for s in required if s.status == FYPFinalPresentationSubmissionStatus.SUBMITTED)
    if submitted_count == 0:
        if assignment.status != FYPFinalPresentationAssignmentStatus.TASKS_ISSUED:
            assignment.status = FYPFinalPresentationAssignmentStatus.TASKS_ISSUED
            assignment.save(update_fields=["status", "updated_at"])
        return
    if submitted_count == len(required):
        assignment.status = FYPFinalPresentationAssignmentStatus.READY_TO_FINALIZE
    else:
        assignment.status = FYPFinalPresentationAssignmentStatus.MARKING_IN_PROGRESS
    assignment.save(update_fields=["status", "updated_at"])


def _required_submissions(assignment) -> list[FYPFinalPresentationPanelSubmission]:
    submissions = []
    for member in assignment.panel.members.all():
        submissions.append(get_or_create_final_panel_submission(assignment, panel_member=member))
    for external_member in assignment.external_members.filter(is_active=True):
        submissions.append(get_or_create_final_panel_submission(assignment, external_member=external_member))
    return submissions


def _can_edit_submission(submission, *, user=None, external_member=None) -> bool:
    if submission.status == FYPFinalPresentationSubmissionStatus.SUBMITTED:
        return False
    if submission.assignment.status == FYPFinalPresentationAssignmentStatus.FINALIZED:
        return False
    if user is not None:
        return perm.user_may_edit_final_presentation_submission(user, submission)
    if external_member is not None:
        return (
            submission.external_member_id == external_member.pk
            and external_token_is_active_and_valid(external_member)
        )
    return False


def save_final_panel_submission_draft(submission, data, *, user=None, external_member=None):
    if not _can_edit_submission(submission, user=user, external_member=external_member):
        raise ValueError("You cannot edit this final presentation submission.")
    if submission.status == FYPFinalPresentationSubmissionStatus.SUBMITTED:
        raise ValueError("Submitted final presentation marks cannot be edited.")
    if not final_marks_entry_enabled(submission.assignment):
        raise ValueError(MARKS_DATE_GATE_MESSAGE)
    sync_final_submission_student_rows(submission)
    if "panel_comments" in data:
        submission.panel_comments = (data.get("panel_comments") or "").strip()
    for mark_row in submission.student_marks.select_related("proposal_student").all():
        prefix = f"student_{mark_row.proposal_student_id}_"
        for field in COMPONENT_FIELDS:
            if f"{prefix}{field}" in data:
                setattr(mark_row, field, _parse_component_mark(field, data.get(f"{prefix}{field}")))
        mark_row.total_mark = calculate_final_submission_student_total(mark_row)
        mark_row.save()
    if submission.status == FYPFinalPresentationSubmissionStatus.PENDING:
        submission.status = FYPFinalPresentationSubmissionStatus.DRAFT
    submission.save(update_fields=["panel_comments", "status", "updated_at"])
    _refresh_assignment_progress(submission.assignment)
    actor = user if user is not None else submission.assignment.initiated_by
    if actor is not None:
        log_fyp(actor, "FYP_FINAL_PRESENTATION_MARKS_SAVED", "FYPFinalPresentationPanelSubmission", submission.pk, after={"assignment_id": submission.assignment_id})
    return submission


def _validate_submission_ready(submission) -> None:
    sync_final_submission_student_rows(submission)
    students = list(submission.assignment.workspace.proposal.students.all())
    if not students:
        raise ValueError("Assign at least one student before submitting final presentation marks.")
    mark_rows = list(submission.student_marks.select_related("proposal_student").all())
    if len(mark_rows) != len(students):
        raise ValueError("Final presentation rows must match assigned students.")
    for mark_row in mark_rows:
        for field in COMPONENT_FIELDS:
            if getattr(mark_row, field) is None:
                label = mark_row.student_name_snapshot or mark_row.student_id_snapshot
                raise ValueError(f"All component marks are required for {label}.")
        calculate_final_submission_student_total(mark_row)


def submit_final_panel_submission(submission, data, *, user=None, external_member=None):
    if not _can_edit_submission(submission, user=user, external_member=external_member):
        raise ValueError("You cannot submit this final presentation submission.")
    if not final_marks_entry_enabled(submission.assignment):
        raise ValueError(MARKS_DATE_GATE_MESSAGE)
    save_final_panel_submission_draft(submission, data, user=user, external_member=external_member)
    signature_name = (data.get("signature_name") or "").strip()
    if not signature_name:
        raise ValueError("Signature name is required to submit final presentation marks.")
    if data.get("signature_confirm") not in ("1", "on", "true", True):
        raise ValueError("Confirm your attestation before submitting.")
    _validate_submission_ready(submission)
    now = timezone.now()
    submission.signature_name = signature_name
    submission.signed_at = now
    submission.submitted_at = now
    submission.status = FYPFinalPresentationSubmissionStatus.SUBMITTED
    submission.save(update_fields=["signature_name", "signed_at", "submitted_at", "status", "updated_at"])
    if submission.panel_member_id:
        complete_final_presentation_marking_task_for_submission(submission)
    _refresh_assignment_progress(submission.assignment)
    actor = user if user is not None else submission.assignment.initiated_by
    if actor is not None:
        log_fyp(actor, "FYP_FINAL_PRESENTATION_MARKS_SUBMITTED", "FYPFinalPresentationPanelSubmission", submission.pk, after={"assignment_id": submission.assignment_id})
    return submission


def get_final_assignment_submission_summary(assignment) -> dict:
    submissions = _required_submissions(assignment)
    submitted = [s for s in submissions if s.status == FYPFinalPresentationSubmissionStatus.SUBMITTED]
    missing = [s for s in submissions if s.status != FYPFinalPresentationSubmissionStatus.SUBMITTED]
    return {
        "submissions": submissions,
        "submitted_count": len(submitted),
        "missing_count": len(missing),
        "total_count": len(submissions),
        "all_submitted": bool(submissions) and not missing,
    }


def _ordered_submissions_for_merge(assignment):
    submitted = [
        s for s in _required_submissions(assignment)
        if s.status == FYPFinalPresentationSubmissionStatus.SUBMITTED
    ]
    head = [s for s in submitted if s.panel_member and s.panel_member.role == FYPFinalPresentationPanelMemberRole.HEAD]
    members = [s for s in submitted if s.panel_member and s.panel_member.role != FYPFinalPresentationPanelMemberRole.HEAD]
    members.sort(key=lambda s: (s.panel_member.display_order, s.assessor_name_snapshot))
    external = [s for s in submitted if s.external_member_id]
    external.sort(key=lambda s: (s.external_member.display_order, s.assessor_name_snapshot))
    return head + members + external


def merge_final_presentation_panel_comments(assignment) -> str:
    lines = []
    for submission in _ordered_submissions_for_merge(assignment):
        comments = (submission.panel_comments or "").strip()
        if not comments:
            continue
        if submission.external_member_id:
            role_label = "External Panel"
            name = submission.signature_name or submission.external_member.name
        elif submission.panel_member.role == FYPFinalPresentationPanelMemberRole.HEAD:
            role_label = "Panel Head"
            name = submission.signature_name or submission.assessor_name_snapshot
        else:
            role_label = "Panel Member"
            name = submission.signature_name or submission.assessor_name_snapshot
        lines.append(f"{role_label} — {name}: {comments}")
    return "\n\n".join(lines)


def get_final_presentation_signature_map(assignment) -> dict:
    internal = []
    for submission in _ordered_submissions_for_merge(assignment):
        if submission.external_member_id:
            continue
        internal.append(
            {
                "name": submission.signature_name or submission.assessor_name_snapshot,
                "role": submission.assessor_role_snapshot,
                "signed_at": submission.signed_at,
            }
        )
    external = None
    for submission in _ordered_submissions_for_merge(assignment):
        if submission.external_member_id:
            external = {
                "name": submission.signature_name or submission.external_member.name,
                "signed_at": submission.signed_at,
            }
            break
    return {
        "panel_1_name": internal[0]["name"] if len(internal) > 0 else "",
        "panel_1_signature": internal[0]["name"] if len(internal) > 0 else "",
        "panel_2_name": internal[1]["name"] if len(internal) > 1 else "",
        "panel_2_signature": internal[1]["name"] if len(internal) > 1 else "",
        "external_panel_name": external["name"] if external else "",
        "external_panel_signature": external["name"] if external else "",
        "internal_signatures": internal,
        "external_signature": external,
    }


def calculate_final_presentation_averages(assignment) -> list[dict]:
    submitted = _ordered_submissions_for_merge(assignment)
    if not submitted:
        return []
    students = list(assignment.workspace.proposal.students.order_by("student_name", "pk"))
    rows = []
    for student in students:
        component_avgs = {}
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


def finalize_final_presentation_assignment(assignment, *, user) -> FYPProjectFinalPresentationAssessment:
    if not perm.user_may_finalize_final_presentation_assignment(user, assignment):
        raise ValueError("You cannot finalize this final presentation assignment.")
    if assignment.status == FYPFinalPresentationAssignmentStatus.FINALIZED:
        raise ValueError("This final presentation assignment is already finalized.")
    summary = get_final_assignment_submission_summary(assignment)
    if not summary["all_submitted"]:
        raise ValueError("All required panel submissions must be submitted before finalization.")
    allowed, message = final_finalization_allowed(assignment.workspace)
    if not allowed:
        raise ValueError(message)
    averaged_rows = calculate_final_presentation_averages(assignment)
    if not averaged_rows:
        raise ValueError("No averaged final presentation marks are available.")
    merged_comments = merge_final_presentation_panel_comments(assignment)
    now = timezone.now()
    with transaction.atomic():
        assessment, _created = FYPProjectFinalPresentationAssessment.objects.get_or_create(
            workspace=assignment.workspace,
            defaults={"status": FYPProjectFinalPresentationAssessmentStatus.FINALIZED, "created_by": user},
        )
        assessment.source_assignment = assignment
        assessment.status = FYPProjectFinalPresentationAssessmentStatus.FINALIZED
        assessment.merged_panel_comments = merged_comments
        assessment.finalized_by = user
        assessment.finalized_at = now
        assessment.save()
        assessment.student_marks.all().delete()
        for row in averaged_rows:
            FYPProjectFinalPresentationStudentMark.objects.create(
                assessment=assessment,
                proposal_student=row["proposal_student"],
                student_id_snapshot=row["student_id_snapshot"],
                student_name_snapshot=row["student_name_snapshot"],
                technical_skills_mark=row["technical_skills_mark"],
                questions_answers_mark=row["questions_answers_mark"],
                communication_skills_mark=row["communication_skills_mark"],
                time_management_mark=row["time_management_mark"],
                objective_achievement_mark=row["objective_achievement_mark"],
                poster_mark=row["poster_mark"],
                total_mark=row["total_mark"],
            )
        assignment.status = FYPFinalPresentationAssignmentStatus.FINALIZED
        assignment.finalized_by = user
        assignment.finalized_at = now
        assignment.save(update_fields=["status", "finalized_by", "finalized_at", "updated_at"])
    log_fyp(user, "FYP_FINAL_PRESENTATION_MARKS_FINALIZED", "FYPFinalPresentationAssignment", assignment.pk, after={"workspace_id": assignment.workspace_id, "assessment_id": assessment.pk})
    return assessment


def _schedule_label(assignment) -> str:
    if assignment is None:
        return ""
    label = assignment.scheduled_date.strftime("%Y-%m-%d")
    label += f" {assignment.start_time.strftime('%H:%M')}"
    if assignment.end_time:
        label += f" – {assignment.end_time.strftime('%H:%M')}"
    if assignment.venue:
        label += f" · {assignment.venue}"
    return label


def get_workspace_final_presentation_summary(workspace) -> dict:
    assignment = get_active_final_presentation_assignment(workspace)
    if assignment is None:
        assignment = (
            workspace.final_presentation_assignments.filter(status=FYPFinalPresentationAssignmentStatus.FINALIZED)
            .order_by("-finalized_at", "-pk")
            .first()
        )
    assessment = getattr(workspace, "final_presentation_assessment", None)
    assigned_count = workspace.proposal.students.count()
    plan_pending_note = FINAL_PLAN_PENDING_FINALIZE_NOTE if assessment_plan_pending_for_final_presentation(workspace) else ""
    excluded = final_presentation_excluded_from_approved_plan(workspace)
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
    if assessment and assessment.status == FYPProjectFinalPresentationAssessmentStatus.FINALIZED:
        return {
            "status_label": "Finalized",
            "status_code": "FINALIZED",
            "assignment": assignment,
            "assessment": assessment,
            "assigned_students": assigned_count,
            "assessed_students": assessment.student_marks.count(),
            "updated_at": assessment.updated_at,
            "finalized_at": assessment.finalized_at,
            "excluded_from_plan": excluded,
            "plan_pending_note": plan_pending_note,
            "schedule_label": _schedule_label(assignment),
        }
    submission_summary = get_final_assignment_submission_summary(assignment) if assignment else None
    return {
        "status_label": assignment.get_status_display() if assignment else "Not scheduled",
        "status_code": assignment.status if assignment else None,
        "assignment": assignment,
        "assessment": assessment,
        "assigned_students": assigned_count,
        "assessed_students": submission_summary["submitted_count"] if submission_summary else 0,
        "updated_at": assignment.updated_at if assignment else None,
        "finalized_at": assignment.finalized_at if assignment else None,
        "excluded_from_plan": excluded,
        "plan_pending_note": plan_pending_note,
        "schedule_label": _schedule_label(assignment),
        "submission_summary": submission_summary,
    }


def submission_signature_rows(assignment) -> list[dict]:
    sig_map = get_final_presentation_signature_map(assignment)
    rows = []
    for index, sig in enumerate(sig_map.get("internal_signatures", []), start=1):
        rows.append(
            {
                "role_label": f"Panel {index}",
                "name": sig["name"],
                "signed_at": sig.get("signed_at"),
            }
        )
    external = sig_map.get("external_signature")
    if external:
        rows.append(
            {
                "role_label": "External Panel",
                "name": external["name"],
                "signed_at": external.get("signed_at"),
            }
        )
    return rows
