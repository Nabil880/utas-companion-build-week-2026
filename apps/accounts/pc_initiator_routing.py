"""PC-stage routing when a scoped Program Coordinator initiates a workflow (PC-INIT-H1)."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.db.models import QuerySet

from apps.accounts.approval_candidates import (
    TARGET_ROLE_DEPUTY_PC,
    deputy_pc_candidates_for_record,
    program_coordinator_candidates_for_record,
    user_is_in_scope_for_record,
)
from apps.accounts.deputy_pc import user_is_deputy_pc
from apps.accounts.role_resolution import user_effective_role_in


def submitter_is_scoped_program_coordinator(
    record,
    submitter: AbstractBaseUser | None,
) -> bool:
    if not submitter or not getattr(submitter, "is_authenticated", False):
        return False
    if user_is_deputy_pc(submitter):
        return False
    if not user_effective_role_in(submitter, "PROGRAM_COORDINATOR"):
        return False
    return user_is_in_scope_for_record(submitter, record)


def pc_stage_requires_deputy_assignee(
    record,
    submitter: AbstractBaseUser | None,
) -> bool:
    return submitter_is_scoped_program_coordinator(record, submitter)


def pc_stage_candidates_for_submit(
    record,
    submitter: AbstractBaseUser | None,
) -> QuerySet:
    if pc_stage_requires_deputy_assignee(record, submitter):
        exclude_id = submitter.pk if submitter else None
        return deputy_pc_candidates_for_record(record, exclude_user_id=exclude_id)
    return program_coordinator_candidates_for_record(record)


def validate_pc_stage_assignee(
    record,
    submitter: AbstractBaseUser | None,
    user_id,
) -> AbstractBaseUser | None:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None

    candidates = pc_stage_candidates_for_submit(record, submitter)
    user = candidates.filter(pk=uid).first()
    if user is None:
        return None

    if pc_stage_requires_deputy_assignee(record, submitter):
        if submitter and submitter.pk == user.pk:
            return None
        if user_effective_role_in(user, "PROGRAM_COORDINATOR") and not user_is_deputy_pc(user):
            return None
        if not user_is_deputy_pc(user):
            return None

    return user


def selected_role_for_pc_stage_user(user: AbstractBaseUser) -> str:
    if user_is_deputy_pc(user):
        return TARGET_ROLE_DEPUTY_PC
    return "PROGRAM_COORDINATOR"
