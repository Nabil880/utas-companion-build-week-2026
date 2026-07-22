"""CGA Program Coordinator assignee selection and Deputy PC delegation (ROLE-H2-1E)."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractBaseUser

from apps.accounts.approval_candidates import (
    TARGET_ROLE_DEPUTY_PC,
    candidate_staff_for_workflow_selection,
    program_coordinator_candidates_for_record,
)
from apps.accounts.deputy_pc import user_is_deputy_pc
from apps.accounts.pc_initiator_routing import (
    pc_stage_candidates_for_submit,
    pc_stage_requires_deputy_assignee,
    selected_role_for_pc_stage_user,
    validate_pc_stage_assignee,
)
from apps.accounts.role_resolution import user_effective_role_in
from apps.dashboard.audit_scope import get_allowed_course_codes_for_user
from apps.final_results.models import FinalResultsOffering
from apps.final_results.services import audit_final_results_offering, offering_delivery_branch

User = get_user_model()

PC_SUBMIT_ERROR = "Select a valid Program Coordinator for this course grade analysis."
PC_EMPTY_CANDIDATES_ERROR = (
    "No Program Coordinator is available for this branch. Contact your administrator."
)
CGA_NO_DEPUTY_PC_MESSAGE = (
    "No Deputy Program Coordinator is available for this specialization. "
    "Ask the Head of Unit to update Program Coordination."
)
CGA_INVALID_DEPUTY_PC_MESSAGE = (
    "Select a valid Deputy Program Coordinator for this course grade analysis."
)
CGA_DEPUTY_PC_LABEL = "Deputy Program Coordinator"
CGA_PC_REVIEWER_LABEL = "Program Coordinator reviewer"
CGA_DEPUTY_PC_HELPER = (
    "Because you are the Program Coordinator for this course grade analysis, select the "
    "Deputy Program Coordinator to avoid self-approval."
)
CGA_PC_HELPER = "Select the Program Coordinator for this branch."


def pc_candidates_for_offering(offering: FinalResultsOffering):
    """Branch-scoped Program Coordinator users for coordinator submit dropdown."""
    return program_coordinator_candidates_for_record(offering)


def pc_candidate_rows_for_offering(offering: FinalResultsOffering) -> list[dict]:
    rows = []
    for user in pc_candidates_for_offering(offering):
        sp = getattr(user, "staff_profile", None)
        name = (getattr(sp, "name", None) or user.get_full_name() or user.username or "").strip()
        rows.append({"user_id": user.id, "name": name})
    return rows


def pc_stage_candidate_rows_for_offering(
    offering: FinalResultsOffering,
    submitter: AbstractBaseUser | None,
) -> list[dict]:
    rows = []
    for user in pc_stage_candidates_for_submit(offering, submitter):
        sp = getattr(user, "staff_profile", None)
        name = (getattr(sp, "name", None) or user.get_full_name() or user.username or "").strip()
        rows.append({"user_id": user.id, "name": name})
    return rows


def validate_program_coordinator_for_submit(
    offering: FinalResultsOffering,
    pc_user_id,
    submitter: AbstractBaseUser | None = None,
):
    """Return selected User when valid; otherwise None."""
    return validate_pc_stage_assignee(offering, submitter, pc_user_id)


def pc_stage_submit_error(
    offering: FinalResultsOffering,
    submitter: AbstractBaseUser | None,
    user_id,
) -> str | None:
    if pc_stage_requires_deputy_assignee(offering, submitter):
        if not pc_stage_candidates_for_submit(offering, submitter).exists():
            return CGA_NO_DEPUTY_PC_MESSAGE
        if not validate_pc_stage_assignee(offering, submitter, user_id):
            return CGA_INVALID_DEPUTY_PC_MESSAGE
        return None
    if not pc_stage_candidates_for_submit(offering, submitter).exists():
        return PC_EMPTY_CANDIDATES_ERROR
    if not validate_pc_stage_assignee(offering, submitter, user_id):
        return PC_SUBMIT_ERROR
    return None


def _legacy_scoped_pc_may_act(user: AbstractBaseUser, offering: FinalResultsOffering) -> bool:
    if not user_effective_role_in(user, "PROGRAM_COORDINATOR"):
        return False
    codes = get_allowed_course_codes_for_user(user)
    return offering.course.code in codes


def user_may_act_as_final_results_pc_assignee(
    user: AbstractBaseUser | None,
    offering: FinalResultsOffering,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if offering.pc_assigned_to_id:
        if offering.pc_assigned_to_id != user.id:
            return False
        return user_effective_role_in(user, "PROGRAM_COORDINATOR") or user_is_deputy_pc(user)
    return _legacy_scoped_pc_may_act(user, offering)


def user_can_delegate_final_results_pc_review(
    user: AbstractBaseUser | None,
    offering: FinalResultsOffering,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if offering.approval_status != FinalResultsOffering.APPROVAL_SUBMITTED_TO_PC:
        return False
    if offering.pc_signed_at:
        return False
    if pc_assignee_is_deputy_for_offering(offering):
        return False
    if user.is_superuser:
        return bool(offering.pc_assigned_to_id)
    if offering.pc_assigned_to_id != user.id:
        return False
    return user_effective_role_in(user, "PROGRAM_COORDINATOR") and not user_is_deputy_pc(user)


def deputy_pc_candidates_for_offering(actor, offering: FinalResultsOffering):
    return candidate_staff_for_workflow_selection(
        actor,
        "final_results",
        offering,
        TARGET_ROLE_DEPUTY_PC,
    )


def pc_assignee_is_deputy_for_offering(offering: FinalResultsOffering) -> bool:
    assignee = offering.pc_assigned_to
    return bool(assignee and user_is_deputy_pc(assignee))


def reassign_final_results_pc_to_deputy(
    offering: FinalResultsOffering,
    actor,
    deputy_user_id: int,
) -> FinalResultsOffering:
    if not user_can_delegate_final_results_pc_review(actor, offering):
        raise ValueError("Only the assigned Program Coordinator may delegate this review.")

    deputy_user = deputy_pc_candidates_for_offering(actor, offering).filter(pk=deputy_user_id).first()
    if not deputy_user:
        raise ValueError(
            "Select a Deputy Program Coordinator from the scoped list for this branch."
        )

    previous_assignee_id = offering.pc_assigned_to_id
    offering.pc_assigned_to = deputy_user
    offering.save(update_fields=["pc_assigned_to", "updated_at"])

    audit_final_results_offering(
        actor,
        "FINAL_RESULTS_PC_APPROVER_REASSIGNED",
        offering,
        before={"assignee_id": previous_assignee_id},
        after={
            "offering_id": offering.pk,
            "selected_user_id": deputy_user.id,
            "selected_role": "DEPUTY_PC",
            "branch": offering_delivery_branch(offering),
        },
    )
    return offering
