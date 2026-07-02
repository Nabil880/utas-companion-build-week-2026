"""
FYP Project Logbook assessment score services (C6H).
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.utils import timezone

from .assessment_plan_services import get_assessment_plan_for_template
from .audit import log_fyp
from .models import (
    FYPAssessmentTaskPlanStatus,
    FYPAssessmentTaskType,
    FYPProjectLogbookAssessment,
    FYPProjectLogbookAssessmentStatus,
    FYPProjectLogbookEntryStatus,
    FYPProjectWorkspace,
    FYPProjectWorkspaceStatus,
    LOGBOOK_ASSESSMENT_TOTAL_MAX,
)
from . import permissions as perm

LOGBOOK_ASSESSMENT_EXCLUDED_NOTE = (
    "Project Logbook is not included in the approved assessment task plan."
)
LOGBOOK_ASSESSMENT_PLAN_PENDING_FINALIZE_NOTE = (
    "Assessment task plan is not approved yet. Logbook score can be prepared, "
    "but finalization is blocked until the plan is approved."
)
LOGBOOK_ASSESSMENT_OWNERSHIP_NOTE = (
    "Project Logbook score is recorded by the Level Project Coordinator."
)
LOGBOOK_ASSESSMENT_EDIT_GUIDANCE = (
    "Review the recorded project logbook evidence before assigning the logbook score out of 5."
)
NO_LOGBOOK_ENTRIES_WARNING = (
    "No logbook entries have been recorded for this workspace."
)


def logbook_assessment_excluded_from_approved_plan(workspace: FYPProjectWorkspace) -> bool:
    plan = get_assessment_plan_for_template(workspace.template)
    if plan is None or plan.status != FYPAssessmentTaskPlanStatus.APPROVED:
        return False
    return not plan.items.filter(task_type=FYPAssessmentTaskType.LOGBOOK).exists()


def assessment_plan_pending_for_logbook_assessment(workspace: FYPProjectWorkspace) -> bool:
    plan = get_assessment_plan_for_template(workspace.template)
    return plan is not None and plan.status != FYPAssessmentTaskPlanStatus.APPROVED


def logbook_assessment_setup_allowed(user, workspace: FYPProjectWorkspace) -> bool:
    if user and getattr(user, "is_superuser", False):
        return True
    return not logbook_assessment_excluded_from_approved_plan(workspace)


def logbook_assessment_finalization_allowed(workspace: FYPProjectWorkspace) -> tuple[bool, str]:
    if logbook_assessment_excluded_from_approved_plan(workspace):
        return False, LOGBOOK_ASSESSMENT_EXCLUDED_NOTE
    plan = get_assessment_plan_for_template(workspace.template)
    if plan is None or plan.status != FYPAssessmentTaskPlanStatus.APPROVED:
        return False, LOGBOOK_ASSESSMENT_PLAN_PENDING_FINALIZE_NOTE
    if not plan.items.filter(task_type=FYPAssessmentTaskType.LOGBOOK).exists():
        return False, LOGBOOK_ASSESSMENT_EXCLUDED_NOTE
    return True, ""


def _parse_score(value) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("Score must be a number.") from None
    if parsed < 0 or parsed > Decimal(str(LOGBOOK_ASSESSMENT_TOTAL_MAX)):
        raise ValueError(f"Logbook score must be between 0 and {LOGBOOK_ASSESSMENT_TOTAL_MAX}.")
    return parsed


def calculate_logbook_evidence_summary(workspace: FYPProjectWorkspace) -> dict:
    entries = workspace.logbook_entries.all()
    total_entries = entries.count()
    reviewed_entries = entries.filter(status=FYPProjectLogbookEntryStatus.REVIEWED).count()
    latest = entries.order_by("-entry_date", "-entry_no", "-pk").first()
    return {
        "total_entries": total_entries,
        "reviewed_entries": reviewed_entries,
        "latest_entry_date": latest.entry_date if latest else None,
        "no_entries_warning": total_entries == 0,
        "no_entries_message": NO_LOGBOOK_ENTRIES_WARNING if total_entries == 0 else "",
    }


def get_or_create_logbook_assessment(
    workspace: FYPProjectWorkspace,
    *,
    user=None,
) -> tuple[FYPProjectLogbookAssessment, bool]:
    if workspace.status != FYPProjectWorkspaceStatus.ACTIVE:
        raise ValueError("Logbook assessment is only available for active workspaces.")
    existing = getattr(workspace, "logbook_assessment", None)
    if existing is not None:
        return existing, False
    if user is not None and not perm.user_may_edit_logbook_assessment(user, workspace):
        raise ValueError("You cannot create logbook assessment for this workspace.")
    assessment = FYPProjectLogbookAssessment.objects.create(
        workspace=workspace,
        status=FYPProjectLogbookAssessmentStatus.DRAFT,
        created_by=user,
    )
    if user is not None:
        log_fyp(
            user,
            "FYP_LOGBOOK_ASSESSMENT_CREATED",
            "FYPProjectLogbookAssessment",
            assessment.pk,
            after={"workspace_id": workspace.pk},
        )
    return assessment, True


def update_logbook_assessment(
    assessment: FYPProjectLogbookAssessment,
    data,
    *,
    user,
) -> FYPProjectLogbookAssessment:
    if not perm.user_may_edit_logbook_assessment(user, assessment):
        raise ValueError("You cannot edit this logbook assessment.")
    if assessment.status != FYPProjectLogbookAssessmentStatus.DRAFT:
        raise ValueError("Only draft logbook assessments can be edited.")
    if "score" in data:
        assessment.score = _parse_score(data.get("score"))
    if "comments" in data:
        assessment.comments = (data.get("comments") or "").strip()
    assessment.save()
    log_fyp(
        user,
        "FYP_LOGBOOK_ASSESSMENT_UPDATED",
        "FYPProjectLogbookAssessment",
        assessment.pk,
        after={"workspace_id": assessment.workspace_id},
    )
    return assessment


def finalize_logbook_assessment(
    assessment: FYPProjectLogbookAssessment,
    *,
    user,
) -> FYPProjectLogbookAssessment:
    if not perm.user_may_finalize_logbook_assessment(user, assessment):
        raise ValueError("You cannot finalize this logbook assessment.")
    if assessment.status != FYPProjectLogbookAssessmentStatus.DRAFT:
        raise ValueError("Only draft logbook assessments can be finalized.")
    allowed, message = logbook_assessment_finalization_allowed(assessment.workspace)
    if not allowed and not user.is_superuser:
        raise ValueError(message)
    if assessment.score is None:
        raise ValueError("Logbook score is required before finalization.")
    now = timezone.now()
    assessment.status = FYPProjectLogbookAssessmentStatus.FINALIZED
    assessment.finalized_by = user
    assessment.finalized_at = now
    assessment.save(update_fields=["status", "finalized_by", "finalized_at", "updated_at"])
    log_fyp(
        user,
        "FYP_LOGBOOK_ASSESSMENT_FINALIZED",
        "FYPProjectLogbookAssessment",
        assessment.pk,
        after={"workspace_id": assessment.workspace_id},
    )
    return assessment


def get_workspace_logbook_assessment_summary(workspace: FYPProjectWorkspace) -> dict:
    assessment = getattr(workspace, "logbook_assessment", None)
    evidence = calculate_logbook_evidence_summary(workspace)
    excluded = logbook_assessment_excluded_from_approved_plan(workspace)
    plan_pending_note = (
        LOGBOOK_ASSESSMENT_PLAN_PENDING_FINALIZE_NOTE
        if assessment_plan_pending_for_logbook_assessment(workspace)
        else ""
    )
    if assessment is None:
        return {
            "status_label": "Not started",
            "status_code": None,
            "assessment": None,
            "score": None,
            "score_label": "",
            "updated_at": None,
            "finalized_at": None,
            "evidence": evidence,
            "excluded_from_plan": excluded,
            "plan_pending_note": plan_pending_note,
        }
    if assessment.status == FYPProjectLogbookAssessmentStatus.FINALIZED:
        status_label = "Finalized"
    elif assessment.score is not None or (assessment.comments or "").strip():
        status_label = "Draft"
    else:
        status_label = "Draft"
    score_label = ""
    if assessment.score is not None:
        score_label = f"{assessment.score} / {LOGBOOK_ASSESSMENT_TOTAL_MAX}"
    return {
        "status_label": status_label,
        "status_code": assessment.status,
        "assessment": assessment,
        "score": assessment.score,
        "score_label": score_label,
        "updated_at": assessment.updated_at,
        "finalized_at": assessment.finalized_at,
        "evidence": evidence,
        "excluded_from_plan": excluded,
        "plan_pending_note": plan_pending_note,
    }
