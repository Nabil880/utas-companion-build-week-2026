"""Who can view or act on a CourseAuditRequest."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser

from apps.accounts.deputy_pc import user_is_deputy_pc
from apps.accounts.role_resolution import user_effective_role_in

from .models import CourseAuditRequest


def user_can_view_course_audit_request(user: AbstractBaseUser, req: CourseAuditRequest) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(req, "is_deleted", False) and not user.is_superuser:
        return False
    if user.is_superuser:
        return True
    if req.created_by_id == user.id:
        return True
    if req.pc_assigned_to_id == user.id:
        return True
    if req.cc_assigned_to_id == user.id:
        return True
    return False


def user_can_manage_request(user: AbstractBaseUser, req: CourseAuditRequest) -> bool:
    """Creator-owned actions: uploads, AI, owner sign, send to PC, send to CC, build docx."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    return req.created_by_id == user.id


def user_is_pc_assignee(user: AbstractBaseUser, req: CourseAuditRequest) -> bool:
    """Exact ``pc_assigned_to`` match (legacy alias; prefer ``user_may_act_as_pc_assignee`` for actions)."""
    return user_may_act_as_pc_assignee(user, req)


def user_may_act_as_pc_assignee(user: AbstractBaseUser, req: CourseAuditRequest) -> bool:
    """
    Assigned PC-stage reviewer: exact assignee plus Program Coordinator or Deputy PC role.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if req.pc_assigned_to_id != user.id:
        return False
    return user_effective_role_in(user, "PROGRAM_COORDINATOR") or user_is_deputy_pc(user)


def user_can_delegate_pc_review_to_deputy(user: AbstractBaseUser, req: CourseAuditRequest) -> bool:
    """Assigned Program Coordinator (not Deputy PC) may delegate before PC signature."""
    from apps.course_audit.ui_helpers import pc_assignee_is_deputy_pc

    if not user or not getattr(user, "is_authenticated", False):
        return False
    if req.status not in ("SENT_TO_PC", "AI_AUDITED"):
        return False
    if req.pc_signed_at:
        return False
    if pc_assignee_is_deputy_pc(req):
        return False
    if user.is_superuser:
        return True
    if req.pc_assigned_to_id != user.id:
        return False
    return user_effective_role_in(user, "PROGRAM_COORDINATOR") and not user_is_deputy_pc(user)


def user_is_cc_assignee(user: AbstractBaseUser, req: CourseAuditRequest) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    return req.cc_assigned_to_id == user.id


def user_may_queue_course_audit_ai(user: AbstractBaseUser, req: CourseAuditRequest) -> bool:
    """
    Program Coordinator may queue the handout AI review once at SENT_TO_PC.

    Platform superusers who are acting as PC (see ``user_is_pc_assignee``) may re-queue
    after AI_AUDITED to test or refresh results; normal staff cannot.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not user_may_act_as_pc_assignee(user, req):
        return False
    if req.status == "SENT_TO_PC":
        return True
    if user.is_superuser and req.status == "AI_AUDITED":
        return True
    return False


def user_may_cancel_queued_course_audit_ai(user: AbstractBaseUser, req: CourseAuditRequest) -> bool:
    """Cancel a queued handout AI job (same status gates as queue)."""
    return user_may_queue_course_audit_ai(user, req)
