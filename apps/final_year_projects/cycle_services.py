from __future__ import annotations

from datetime import date, timedelta

from django.db import transaction
from django.utils import timezone

from apps.accounts.utas_branches import UtasBranch

from apps.accounts.staff_org import specializations_for_unit

from .audit import log_fyp
from .cycle_display import build_cycle_display_name
from .term_resolution import (
    FYP_TERM_NOT_CONFIGURED,
    FypCycleTermOption,
    TERM_OPTION_UNAVAILABLE_MSG,
    resolve_active_fyp_term,
    resolve_fyp_cycle_term_options,
)
from . import permissions as perm
from .models import (
    FYPCorrectionRequest,
    FYPPanelReview,
    FYPProposal,
    FYPProposalStudent,
    FYPTemplate,
    FYPTemplatePanelMember,
    FYPTemplateProjectCoordinator,
    FYPUnitCycle,
    FYPSupervisorAssignment,
)


def resolve_specializations_for_unit(unit: str, *, selected: list[str] | None = None) -> list[str]:
    mapped = specializations_for_unit(unit)
    if mapped is not None:
        return list(mapped)
    if not selected:
        raise ValueError("Select at least one specialization for this unit.")
    cleaned = []
    for spec in selected:
        spec = (spec or "").strip()
        if spec and spec not in cleaned:
            cleaned.append(spec)
    if not cleaned:
        raise ValueError("Select at least one specialization for this unit.")
    return cleaned


def cycle_has_meaningful_data(cycle: FYPUnitCycle) -> bool:
    """
    Operational data only — template status, audit backfill, and empty workflows do not count.
    """
    children = cycle.specialization_records.all()
    if not children.exists():
        return False
    child_ids = list(children.values_list("pk", flat=True))
    if FYPSupervisorAssignment.objects.filter(template_id__in=child_ids).exists():
        return True
    if FYPProposal.objects.filter(assignment__template_id__in=child_ids).exists():
        return True
    if FYPProposalStudent.objects.filter(proposal__assignment__template_id__in=child_ids).exists():
        return True
    if FYPCorrectionRequest.objects.filter(template_id__in=child_ids).exists():
        return True
    if FYPPanelReview.objects.filter(proposal__assignment__template_id__in=child_ids).exists():
        return True
    if FYPTemplatePanelMember.objects.filter(template_id__in=child_ids).exists():
        return True
    if FYPTemplateProjectCoordinator.objects.filter(template_id__in=child_ids).exists():
        return True
    workflow_ids = [
        wid for wid in children.values_list("workflow_id", flat=True) if wid
    ]
    if workflow_ids:
        from apps.workflows.models import Task

        if Task.objects.filter(workflow_id__in=workflow_ids).exists():
            return True
    for child in children:
        if (child.hou_package_state or "").strip():
            return True
        if child.hou_approved_at:
            return True
        if child.hou_submitted_at:
            return True
    return False


def cycle_is_empty(cycle: FYPUnitCycle) -> bool:
    return not cycle_has_meaningful_data(cycle)


def cycle_is_deletable(user, cycle: FYPUnitCycle) -> bool:
    """Whether the user may delete this cycle (empty + role/status rules)."""
    if cycle.status == FYPUnitCycle.STATUS_ARCHIVED:
        return False
    if not cycle_is_empty(cycle):
        return False
    return perm.user_may_delete_unit_cycle(user, cycle)


def cycle_delete_blocked_message(cycle: FYPUnitCycle) -> str:
    if cycle.status == FYPUnitCycle.STATUS_ARCHIVED:
        return "Archived cycles cannot be deleted."
    if not cycle_is_empty(cycle):
        return "This cycle has operational data. Archive it instead of deleting."
    return "You cannot delete this cycle."


def ensure_template_unit_cycle_link(template: FYPTemplate) -> FYPUnitCycle | None:
    """Attach a legacy or PC-created specialization record to its unit cycle."""
    if template.unit_cycle_id:
        return template.unit_cycle
    unit = (template.unit or "").strip()
    branch = (template.branch or "").strip()
    academic_year = (template.academic_year or "").strip()
    semester = (template.semester or "").strip()
    if not unit or not branch or not academic_year or not semester:
        return None
    cycle, created = FYPUnitCycle.objects.get_or_create(
        unit=unit,
        branch=branch,
        academic_year=academic_year,
        semester=semester,
        defaults={
            "display_name": build_cycle_display_name(semester=semester, academic_year=academic_year),
            "status": FYPUnitCycle.STATUS_DRAFT,
            "created_by_id": template.created_by_id,
        },
    )
    if not created:
        new_status = infer_cycle_status_from_children(cycle)
        if cycle.status != new_status and new_status != FYPUnitCycle.STATUS_ARCHIVED:
            cycle.status = new_status
            cycle.save(update_fields=["status", "updated_at"])
    FYPTemplate.objects.filter(pk=template.pk).update(unit_cycle_id=cycle.pk)
    template.unit_cycle_id = cycle.pk
    inferred = infer_cycle_status_from_children(cycle)
    if cycle.status != inferred:
        cycle.status = inferred
        cycle.save(update_fields=["status", "updated_at"])
    return cycle


def infer_cycle_status_from_children(cycle: FYPUnitCycle) -> str:
    statuses = list(cycle.specialization_records.values_list("status", flat=True))
    if not statuses:
        return FYPUnitCycle.STATUS_DRAFT
    if any(s == FYPTemplate.STATUS_OPEN for s in statuses):
        return FYPUnitCycle.STATUS_OPEN
    if all(s == FYPTemplate.STATUS_LOCKED for s in statuses):
        return FYPUnitCycle.STATUS_ARCHIVED
    if any(s == FYPTemplate.STATUS_OPEN for s in statuses):
        return FYPUnitCycle.STATUS_OPEN
    if any(s != FYPTemplate.STATUS_DRAFT for s in statuses):
        return FYPUnitCycle.STATUS_OPEN
    return FYPUnitCycle.STATUS_DRAFT


def sync_cycle_deadlines_to_children(cycle: FYPUnitCycle) -> int:
    """Push cycle-level deadlines to all child specialization records."""
    updates: dict = {}
    if cycle.proposal_deadline is not None:
        updates["proposal_deadline"] = cycle.proposal_deadline
    if cycle.hou_review_deadline is not None:
        updates["hou_review_deadline"] = cycle.hou_review_deadline
    if not updates:
        return 0
    return cycle.specialization_records.update(**updates)


@transaction.atomic
def update_cycle_proposal_deadline(*, cycle: FYPUnitCycle, user, deadline: date) -> FYPUnitCycle:
    if not perm.user_may_edit_unit_cycle_deadlines(user, cycle):
        raise ValueError("You cannot update deadlines for this cycle.")
    before = cycle.proposal_deadline
    cycle.proposal_deadline = deadline
    cycle.save(update_fields=["proposal_deadline", "updated_at"])
    sync_cycle_deadlines_to_children(cycle)
    log_fyp(
        user,
        "FYP_UNIT_CYCLE_PROPOSAL_DEADLINE_UPDATED",
        "FYPUnitCycle",
        cycle.pk,
        before={"proposal_deadline": before.isoformat() if before else None},
        after={"proposal_deadline": deadline.isoformat()},
    )
    return cycle


@transaction.atomic
def update_cycle_hou_review_deadline(
    *, cycle: FYPUnitCycle, user, deadline: date | None
) -> FYPUnitCycle:
    if not perm.user_may_edit_unit_cycle_deadlines(user, cycle):
        raise ValueError("You cannot update deadlines for this cycle.")
    before = cycle.hou_review_deadline
    cycle.hou_review_deadline = deadline
    cycle.save(update_fields=["hou_review_deadline", "updated_at"])
    sync_cycle_deadlines_to_children(cycle)
    log_fyp(
        user,
        "FYP_UNIT_CYCLE_HOU_DEADLINE_UPDATED",
        "FYPUnitCycle",
        cycle.pk,
        before={"hou_review_deadline": before.isoformat() if before else None},
        after={"hou_review_deadline": deadline.isoformat() if deadline else None},
    )
    return cycle


@transaction.atomic
def create_unit_cycle(
    *,
    user,
    unit: str,
    branch: str,
    academic_year: str,
    semester: str,
    proposal_deadline: date | None = None,
    specializations: list[str] | None = None,
    hou_review_deadline: date | None = None,
) -> FYPUnitCycle:
    if not perm.user_may_create_unit_cycle(user):
        raise ValueError("You cannot create FYP cycles.")
    unit = (unit or "").strip()
    branch = (branch or "").strip()
    academic_year = (academic_year or "").strip()
    semester = (semester or "").strip()
    if not unit or not branch or not academic_year or not semester:
        raise ValueError("Unit, branch, academic year, and semester are required.")
    if FYPUnitCycle.objects.filter(
        unit=unit, branch=branch, academic_year=academic_year, semester=semester
    ).exists():
        raise ValueError("A cycle already exists for this unit, branch, and term.")
    specs = resolve_specializations_for_unit(unit, selected=specializations)
    display_name = build_cycle_display_name(semester=semester, academic_year=academic_year)
    cycle = FYPUnitCycle.objects.create(
        unit=unit,
        branch=branch,
        academic_year=academic_year,
        semester=semester,
        display_name=display_name,
        status=FYPUnitCycle.STATUS_DRAFT,
        created_by=user,
        proposal_deadline=proposal_deadline,
        hou_review_deadline=hou_review_deadline,
    )
    template_proposal_deadline = proposal_deadline or default_proposal_deadline_for_new_cycle()
    for spec in specs:
        FYPTemplate.objects.create(
            unit_cycle=cycle,
            unit=unit,
            branch=branch,
            specialization=spec,
            academic_year=academic_year,
            semester=semester,
            proposal_deadline=template_proposal_deadline,
            hou_review_deadline=hou_review_deadline,
            status=FYPTemplate.STATUS_DRAFT,
            created_by=user,
        )
    log_fyp(
        user,
        "FYP_UNIT_CYCLE_CREATED",
        "FYPUnitCycle",
        cycle.pk,
        after={
            "unit": unit,
            "branch": branch,
            "academic_year": academic_year,
            "semester": semester,
            "display_name": display_name,
            "specialization_count": len(specs),
        },
    )
    return cycle


def default_proposal_deadline_for_new_cycle(*, today: date | None = None) -> date:
    today = today or timezone.localdate()
    return today + timedelta(days=60)


def _upc_scope_from_user(user) -> tuple[str, str]:
    from apps.accounts.models import StaffProfile

    profile = StaffProfile.objects.filter(user=user).first()
    if not profile:
        raise ValueError("Staff profile required to create a cycle.")
    unit = (profile.unit or "").strip()
    branch = (profile.branch or "").strip()
    if not branch:
        raise ValueError("Branch is required on your staff profile.")
    if not unit:
        raise ValueError("Unit is required on your staff profile.")
    return unit, branch


def specialization_count_for_unit(unit: str) -> int:
    return len(resolve_specializations_for_unit(unit, selected=None))


def find_existing_unit_cycle(*, unit: str, branch: str, option: FypCycleTermOption) -> FYPUnitCycle | None:
    if not option.available or not option.academic_year or not option.semester_code:
        return None
    return FYPUnitCycle.objects.filter(
        unit=unit,
        branch=branch,
        academic_year=option.academic_year,
        semester=option.semester_code,
    ).first()


@transaction.atomic
def create_or_get_unit_cycle_for_term_option(
    *, user, option: FypCycleTermOption
) -> tuple[FYPUnitCycle, bool]:
    """Create or return an existing unit cycle for a resolved current/next term option."""
    if not perm.user_may_create_unit_cycle(user):
        raise ValueError("You cannot create FYP cycles.")
    if not option.available:
        raise ValueError(option.unavailable_message or TERM_OPTION_UNAVAILABLE_MSG)
    unit, branch = _upc_scope_from_user(user)
    existing = find_existing_unit_cycle(unit=unit, branch=branch, option=option)
    if existing:
        return existing, False
    cycle = create_unit_cycle(
        user=user,
        unit=unit,
        branch=branch,
        academic_year=option.academic_year,
        semester=option.semester_code,
        proposal_deadline=None,
        hou_review_deadline=None,
        specializations=None,
    )
    return cycle, True


def build_cycle_create_option_cards(*, user, today: date | None = None) -> list[dict]:
    """UI rows for UPC current/next semester cycle creation."""
    from django.urls import reverse

    unit, branch = _upc_scope_from_user(user)
    spec_count = specialization_count_for_unit(unit)
    options = resolve_fyp_cycle_term_options(today=today or timezone.localdate())
    branch_display = dict(UtasBranch.choices).get(branch, branch)
    cards: list[dict] = []
    headings = {"current": "Current semester", "next": "Next semester"}
    for slot in ("current", "next"):
        option = options[slot]
        existing = find_existing_unit_cycle(unit=unit, branch=branch, option=option)
        cards.append(
            {
                "slot": slot,
                "heading": headings[slot],
                "option": option,
                "unit": unit,
                "branch": branch,
                "branch_display": branch_display,
                "specialization_count": spec_count,
                "existing_cycle": existing,
                "can_create": option.available and existing is None,
                "open_url": reverse("final_year_projects:cycle_detail", args=[existing.pk])
                if existing
                else None,
            }
        )
    return cards


@transaction.atomic
def create_or_get_current_unit_cycle(*, user, today: date | None = None) -> tuple[FYPUnitCycle, bool]:
    """
    Create the institutional current-semester unit cycle for a UPC, or return existing.
    Returns (cycle, created).
    """
    options = resolve_fyp_cycle_term_options(today=today or timezone.localdate())
    return create_or_get_unit_cycle_for_term_option(user=user, option=options["current"])


@transaction.atomic
def delete_empty_unit_cycle(*, cycle: FYPUnitCycle, user) -> None:
    if not perm.user_may_delete_unit_cycle(user, cycle):
        raise ValueError("You cannot delete this cycle.")
    if not cycle_is_empty(cycle):
        raise ValueError(cycle_delete_blocked_message(cycle))
    if not getattr(user, "is_superuser", False) and cycle.status != FYPUnitCycle.STATUS_DRAFT:
        raise ValueError("Only draft cycles can be deleted.")
    pk = cycle.pk
    child_ids = list(cycle.specialization_records.values_list("pk", flat=True))
    log_fyp(
        user,
        "FYP_UNIT_CYCLE_DELETED",
        "FYPUnitCycle",
        pk,
        after={
            "unit": cycle.unit,
            "branch": cycle.branch,
            "academic_year": cycle.academic_year,
            "semester": cycle.semester,
            "display_name": cycle.display_name,
            "status": cycle.status,
            "specialization_count": len(child_ids),
            "child_template_ids": child_ids,
        },
    )
    cycle.delete()


def build_cycle_purge_summary(cycle: FYPUnitCycle) -> dict:
    """Counts of FYP data scoped to this unit cycle (for purge confirmation UI)."""
    child_ids = list(cycle.specialization_records.values_list("pk", flat=True))
    if not child_ids:
        return {
            "specialization_count": 0,
            "supervisor_assignment_count": 0,
            "proposal_count": 0,
            "student_count": 0,
            "correction_request_count": 0,
            "panel_review_count": 0,
        }
    return {
        "specialization_count": len(child_ids),
        "supervisor_assignment_count": FYPSupervisorAssignment.objects.filter(
            template_id__in=child_ids
        ).count(),
        "proposal_count": FYPProposal.objects.filter(assignment__template_id__in=child_ids).count(),
        "student_count": FYPProposalStudent.objects.filter(
            proposal__assignment__template_id__in=child_ids
        ).count(),
        "correction_request_count": FYPCorrectionRequest.objects.filter(
            template_id__in=child_ids
        ).count(),
        "panel_review_count": FYPPanelReview.objects.filter(
            proposal__assignment__template_id__in=child_ids
        ).count(),
    }


def cycle_is_purgeable(user, cycle: FYPUnitCycle) -> bool:
    """Superuser purge is available when safe empty delete is not."""
    if not perm.user_may_purge_unit_cycle(user, cycle):
        return False
    return not cycle_is_deletable(user, cycle)


@transaction.atomic
def purge_unit_cycle(*, cycle: FYPUnitCycle, user) -> None:
    """
    Destructive superuser-only removal of a cycle and all child FYP operational data.
    Does not delete User, StaffProfile, or AuditLog rows.
    """
    if not perm.user_may_purge_unit_cycle(user, cycle):
        raise ValueError("You cannot purge this cycle.")
    summary = build_cycle_purge_summary(cycle)
    pk = cycle.pk
    child_ids = list(cycle.specialization_records.values_list("pk", flat=True))
    workflow_ids = list(
        FYPTemplate.objects.filter(pk__in=child_ids)
        .exclude(workflow_id__isnull=True)
        .values_list("workflow_id", flat=True)
    )
    audit_after = {
        "display_name": cycle.display_name,
        "unit": cycle.unit,
        "branch": cycle.branch,
        "academic_year": cycle.academic_year,
        "semester": cycle.semester,
        "specialization_count": summary["specialization_count"],
        "proposal_count": summary["proposal_count"],
        "student_count": summary["student_count"],
        "correction_request_count": summary["correction_request_count"],
        "panel_review_count": summary["panel_review_count"],
        "supervisor_assignment_count": summary["supervisor_assignment_count"],
        "child_template_ids": child_ids,
        "purged_by": user.pk,
        "purged_by_username": getattr(user, "username", ""),
    }
    log_fyp(user, "FYP_UNIT_CYCLE_PURGED", "FYPUnitCycle", pk, after=audit_after)
    if workflow_ids:
        from apps.workflows.models import Task, WorkflowInstance

        Task.objects.filter(workflow_id__in=workflow_ids).delete()
        WorkflowInstance.objects.filter(pk__in=workflow_ids, workflow_type="FYP_TEMPLATE").delete()
    cycle.delete()


@transaction.atomic
def archive_unit_cycle(*, cycle: FYPUnitCycle, user, remarks: str = "") -> FYPUnitCycle:
    if not perm.user_may_archive_unit_cycle(user, cycle):
        raise ValueError("You cannot archive this cycle.")
    if cycle.status == FYPUnitCycle.STATUS_ARCHIVED:
        raise ValueError("This cycle is already archived.")
    now = timezone.now()
    cycle.status = FYPUnitCycle.STATUS_ARCHIVED
    cycle.archived_at = now
    cycle.archived_by = user
    cycle.archive_remarks = (remarks or "").strip()
    cycle.save(
        update_fields=["status", "archived_at", "archived_by", "archive_remarks", "updated_at"]
    )
    cycle.specialization_records.exclude(status=FYPTemplate.STATUS_LOCKED).update(
        status=FYPTemplate.STATUS_LOCKED,
        locked_at=now,
        lock_reason="Archived with unit cycle",
    )
    log_fyp(
        user,
        "FYP_UNIT_CYCLE_ARCHIVED",
        "FYPUnitCycle",
        cycle.pk,
        after={"remarks": cycle.archive_remarks},
    )
    return cycle
