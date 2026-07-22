"""Exam Moderation Program Coordinator approval and Deputy PC delegation (ROLE-H2-1F)."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction

from apps.accounts.approval_candidates import (
    TARGET_ROLE_DEPUTY_PC,
    candidate_staff_for_workflow_selection,
)
from apps.accounts.deputy_pc import user_is_deputy_pc
from apps.accounts.role_resolution import user_effective_role_in
from apps.workflows.models import Task

from .models import ExamModerationRequest
from .workflow_status import status_is_pc_package_review

EXAM_PC_REVIEW_TASK_TYPE = "EXAM_MODERATION_PC_REVIEW"


def _audit(actor, action: str, entity_type: str, entity_id, before=None, after=None):
    from apps.workflows.audit_log import create_audit_log

    create_audit_log(actor, action, entity_type, entity_id, before=before, after=after)


def deputy_pc_candidates_for_exam_moderation(actor, req: ExamModerationRequest):
    return candidate_staff_for_workflow_selection(
        actor,
        "exam_moderation",
        req,
        TARGET_ROLE_DEPUTY_PC,
    )


def pc_assignee_is_deputy(req: ExamModerationRequest) -> bool:
    assignee = getattr(req, "program_coordinator", None)
    return bool(assignee and user_is_deputy_pc(assignee))


def user_can_delegate_exam_pc(
    user: AbstractBaseUser | None,
    req: ExamModerationRequest,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if pc_assignee_is_deputy(req):
        return False
    if req.program_coordinator_id != user.id:
        return False
    if not user_effective_role_in(user, "PROGRAM_COORDINATOR"):
        return False
    if user_is_deputy_pc(user):
        return False
    if req.status == "MODERATION_APPROVED":
        return False
    if not status_is_pc_package_review(req.status):
        return False
    if req.moderation_form_pc_signature_id:
        return False
    return True


def pc_assignee_display_name(req: ExamModerationRequest) -> str:
    assignee = getattr(req, "program_coordinator", None)
    if not assignee:
        return ""
    profile = getattr(assignee, "staff_profile", None)
    name = (getattr(profile, "name", None) or assignee.get_full_name() or assignee.username or "").strip()
    return name


@transaction.atomic
def reassign_exam_pc_review_to_deputy(
    req: ExamModerationRequest,
    actor,
    deputy_user_id: int,
) -> ExamModerationRequest:
    if not user_can_delegate_exam_pc(actor, req):
        raise ValueError("You cannot delegate this Program Coordinator review.")

    candidates = deputy_pc_candidates_for_exam_moderation(actor, req)
    deputy_user = candidates.filter(pk=deputy_user_id).first()
    if not deputy_user:
        raise ValueError(
            "Select a Deputy Program Coordinator from the scoped list for this branch."
        )

    previous_assignee_id = req.program_coordinator_id
    req.program_coordinator = deputy_user
    req.save(update_fields=["program_coordinator", "updated_at"])

    if req.workflow_id:
        Task.objects.filter(
            workflow_id=req.workflow_id,
            task_type=EXAM_PC_REVIEW_TASK_TYPE,
            status="TODO",
        ).update(assigned_to=deputy_user)

    _audit(
        actor,
        "EXAM_MODERATION_PC_APPROVER_REASSIGNED",
        "ExamModerationRequest",
        req.id,
        before={"assignee_id": previous_assignee_id},
        after={
            "moderation_request_id": req.pk,
            "previous_assignee_id": previous_assignee_id,
            "selected_user_id": deputy_user.id,
            "selected_role": "DEPUTY_PC",
            "branch": (req.branch or "").strip(),
            "actor_id": actor.id,
        },
    )
    return req


def build_pc_delegation_review_context(user, req: ExamModerationRequest) -> dict:
    can_delegate = user_can_delegate_exam_pc(user, req)
    deputy_qs = deputy_pc_candidates_for_exam_moderation(user, req) if can_delegate else None
    return {
        "can_delegate_pc": can_delegate,
        "deputy_pc_users": list(deputy_qs) if deputy_qs is not None else [],
        "pc_assignee_is_deputy": pc_assignee_is_deputy(req),
        "current_pc_assignee": req.program_coordinator,
        "current_pc_assignee_name": pc_assignee_display_name(req),
    }
