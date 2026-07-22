"""CDP Program Coordinator approval selection and Deputy PC delegation (ROLE-H2-1D)."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractBaseUser
from django.db.models import QuerySet

from apps.accounts.approval_candidates import (
    TARGET_ROLE_DEPUTY_PC,
    candidate_staff_for_workflow_selection,
    deputy_pc_candidates_for_record,
    program_coordinator_candidates_for_record,
    user_is_in_scope_for_record,
)
from apps.accounts.deputy_pc import user_is_deputy_pc
from apps.accounts.role_resolution import user_effective_role_in
from apps.cdp_builder.models import CDPDocument, CDPSignOff
from apps.workflows.audit_log import create_audit_log
from apps.workflows.models import Task

User = get_user_model()

PC_APPROVAL_SIGNOFF_KEY = "PROGRAM_COORDINATOR_APPROVAL"
CDP_APPROVAL_TASK_TYPE = "CDP_APPROVAL_SIGN"

CDP_NO_DEPUTY_PC_MESSAGE = (
    "No Deputy Program Coordinator is available for this specialization. "
    "Ask the Head of Unit to update Program Coordination."
)
CDP_INVALID_DEPUTY_APPROVE_BY_MESSAGE = (
    "Select a valid Deputy Program Coordinator for this CDP."
)
CDP_INVALID_PC_APPROVE_BY_MESSAGE = (
    "Select a valid Program Coordinator for this CDP."
)

CDP_DEPUTY_APPROVE_BY_LABEL = "Deputy Program Coordinator"
CDP_PC_APPROVE_BY_LABEL = "Program Coordinator"
CDP_DEPUTY_APPROVE_BY_HELPER = (
    "Because you are the Program Coordinator for this CDP, select the Deputy Program "
    "Coordinator to avoid self-approval."
)
CDP_PC_APPROVE_BY_HELPER = (
    "Select the Program Coordinator for this branch. Submit for approval only after you "
    "have signed as preparer and any additional signers have signed."
)


def _audit(actor, action: str, entity_type: str, entity_id, before=None, after=None):
    create_audit_log(actor, action, entity_type, entity_id, before=before, after=after)


def get_pc_approval_signoff(doc: CDPDocument) -> CDPSignOff | None:
    return (
        doc.signoffs.filter(signoff_key=PC_APPROVAL_SIGNOFF_KEY)
        .select_related("assigned_to", "related_task")
        .first()
    )


def get_open_pc_approval_task(doc: CDPDocument) -> Task | None:
    if not doc.workflow_id:
        return None
    return (
        Task.objects.filter(
            workflow_id=doc.workflow_id,
            task_type=CDP_APPROVAL_TASK_TYPE,
            status__in=("TODO", "DOING"),
        )
        .order_by("-created_at")
        .first()
    )


def pc_assignee_is_deputy_for_doc(doc: CDPDocument) -> bool:
    signoff = get_pc_approval_signoff(doc)
    assignee = signoff.assigned_to if signoff else None
    return bool(assignee and user_is_deputy_pc(assignee))


def cdp_submitter_is_scoped_program_coordinator(
    doc: CDPDocument,
    submitter: AbstractBaseUser | None,
) -> bool:
    if not submitter or not getattr(submitter, "is_authenticated", False):
        return False
    if user_is_deputy_pc(submitter):
        return False
    if not user_effective_role_in(submitter, "PROGRAM_COORDINATOR"):
        return False
    return user_is_in_scope_for_record(submitter, doc)


def cdp_requires_deputy_approve_by(
    doc: CDPDocument,
    submitter: AbstractBaseUser | None,
) -> bool:
    return cdp_submitter_is_scoped_program_coordinator(doc, submitter)


def cdp_approve_by_candidates_for_submit(
    doc: CDPDocument,
    submitter: AbstractBaseUser | None,
) -> QuerySet:
    if cdp_requires_deputy_approve_by(doc, submitter):
        exclude_id = submitter.pk if submitter else None
        return deputy_pc_candidates_for_record(doc, exclude_user_id=exclude_id)
    return program_coordinator_candidates_for_record(doc)


def _user_display_name(user: AbstractBaseUser) -> str:
    sp = getattr(user, "staff_profile", None)
    return (getattr(sp, "name", None) or user.get_full_name() or user.username or "").strip()


def cdp_approve_by_profiles_for_edit(
    doc: CDPDocument,
    submitter: AbstractBaseUser | None,
) -> list[dict]:
    """Dropdown rows for CDP edit template (user id + display name)."""
    rows = []
    for user in cdp_approve_by_candidates_for_submit(doc, submitter):
        rows.append({"user__id": user.id, "name": _user_display_name(user)})
    return rows


def pc_profiles_for_cdp_edit(doc: CDPDocument) -> list[dict]:
    """Legacy helper: PC candidates only (normal submitter path)."""
    rows = []
    for user in program_coordinator_candidates_for_record(doc):
        rows.append({"user__id": user.id, "name": _user_display_name(user)})
    return rows


def validate_cdp_approve_by_selection(
    doc: CDPDocument,
    submitter: AbstractBaseUser | None,
    selected_user_id,
) -> AbstractBaseUser | None:
    try:
        uid = int(selected_user_id)
    except (TypeError, ValueError):
        return None

    candidates = cdp_approve_by_candidates_for_submit(doc, submitter)
    user = candidates.filter(pk=uid).first()
    if user is None:
        return None

    if cdp_requires_deputy_approve_by(doc, submitter):
        if submitter and submitter.pk == user.pk:
            return None
        if user_effective_role_in(user, "PROGRAM_COORDINATOR") and not user_is_deputy_pc(user):
            return None
        if not user_is_deputy_pc(user):
            return None

    return user


def cdp_approve_by_submit_error(
    doc: CDPDocument,
    submitter: AbstractBaseUser | None,
    selected_user_id,
) -> str | None:
    if cdp_requires_deputy_approve_by(doc, submitter):
        if not cdp_approve_by_candidates_for_submit(doc, submitter).exists():
            return CDP_NO_DEPUTY_PC_MESSAGE
        if not validate_cdp_approve_by_selection(doc, submitter, selected_user_id):
            return CDP_INVALID_DEPUTY_APPROVE_BY_MESSAGE
        return None
    if not validate_cdp_approve_by_selection(doc, submitter, selected_user_id):
        return CDP_INVALID_PC_APPROVE_BY_MESSAGE
    return None


def validate_program_coordinator_for_cdp_submit(
    doc: CDPDocument,
    pc_user_id,
    submitter: AbstractBaseUser | None = None,
) -> bool:
    """Compatibility wrapper for normal-path PC validation."""
    return validate_cdp_approve_by_selection(doc, submitter, pc_user_id) is not None


def selected_role_for_cdp_approve_by_user(user: AbstractBaseUser) -> str:
    if user_is_deputy_pc(user):
        return TARGET_ROLE_DEPUTY_PC
    return "PROGRAM_COORDINATOR"


def user_may_act_as_cdp_pc_assignee(
    user: AbstractBaseUser | None,
    doc: CDPDocument,
    *,
    task: Task | None = None,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    signoff = get_pc_approval_signoff(doc)
    if not signoff or signoff.status != "PENDING":
        return False
    if signoff.assigned_to_id != user.id:
        return False
    if task is not None and task.assigned_to_id != user.id:
        return False
    return user_effective_role_in(user, "PROGRAM_COORDINATOR") or user_is_deputy_pc(user)


def user_can_delegate_cdp_pc_approval(
    user: AbstractBaseUser | None,
    doc: CDPDocument,
    *,
    task: Task | None = None,
) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if doc.status != "SUBMITTED":
        return False
    signoff = get_pc_approval_signoff(doc)
    if not signoff or signoff.status != "PENDING":
        return False
    active_task = task or get_open_pc_approval_task(doc)
    if not active_task or active_task.status not in ("TODO", "DOING"):
        return False
    if pc_assignee_is_deputy_for_doc(doc):
        return False
    if user.is_superuser:
        return True
    if signoff.assigned_to_id != user.id or active_task.assigned_to_id != user.id:
        return False
    return user_effective_role_in(user, "PROGRAM_COORDINATOR") and not user_is_deputy_pc(user)


def deputy_pc_candidates_for_cdp(actor, doc: CDPDocument):
    return candidate_staff_for_workflow_selection(
        actor,
        "cdp_builder",
        doc,
        TARGET_ROLE_DEPUTY_PC,
    )


def reassign_cdp_pc_approval_to_deputy(
    doc: CDPDocument,
    actor,
    deputy_user_id: int,
    *,
    task: Task | None = None,
) -> CDPDocument:
    candidates = deputy_pc_candidates_for_cdp(actor, doc)
    deputy_user = candidates.filter(pk=deputy_user_id).first()
    if not deputy_user:
        raise ValueError(
            "Select a Deputy Program Coordinator from the scoped list for this branch."
        )

    signoff = get_pc_approval_signoff(doc)
    if not signoff or signoff.status != "PENDING":
        raise ValueError("This CDP is not awaiting Program Coordinator approval.")

    active_task = task or get_open_pc_approval_task(doc)
    if not active_task:
        raise ValueError("No open Program Coordinator approval task was found.")

    previous_assignee_id = signoff.assigned_to_id
    signoff.assigned_to = deputy_user
    signoff.save(update_fields=["assigned_to"])

    active_task.assigned_to = deputy_user
    active_task.save(update_fields=["assigned_to"])

    if doc.data is None:
        doc.data = {}
    doc.data["approved_by_user_id"] = str(deputy_user.id)
    doc.save(update_fields=["data", "updated_at"])

    _audit(
        actor,
        "CDP_PC_APPROVER_REASSIGNED",
        "CDPDocument",
        doc.id,
        before={"assignee_id": previous_assignee_id},
        after={
            "cdp_document_id": doc.id,
            "selected_user_id": deputy_user.id,
            "selected_role": "DEPUTY_PC",
            "branch": (doc.branch or "").strip(),
        },
    )
    return doc
