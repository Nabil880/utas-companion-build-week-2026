"""Ejada cycle lock and archive (Phase 1F-C)."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.utils import timezone

from apps.ejada.audit import log_ejada
from apps.ejada.models import EjadaCycle, EjadaStaffPlan
from apps.ejada.workflow_tasks import (
    TASK_TYPE_EJADA_HOU_STAFF_APPROVAL,
    TASK_TYPE_EJADA_KR_REVIEW,
    TASK_TYPE_EJADA_STAFF_CONFIRM,
)
from apps.workflows.models import Task

EJADA_OPEN_TASK_TYPES = (
    TASK_TYPE_EJADA_STAFF_CONFIRM,
    TASK_TYPE_EJADA_KR_REVIEW,
    TASK_TYPE_EJADA_HOU_STAFF_APPROVAL,
)


class CycleClosureError(Exception):
    def __init__(self, message: str):
        self.message = message
        Exception.__init__(self, message)


def count_open_ejada_tasks_for_cycle(cycle: EjadaCycle) -> int:
    if not cycle.workflow_id:
        return 0
    return Task.objects.filter(
        workflow_id=cycle.workflow_id,
        task_type__in=EJADA_OPEN_TASK_TYPES,
        status__in=("TODO", "DOING"),
    ).count()


def assess_cycle_lock_eligibility(cycle: EjadaCycle) -> dict:
    if cycle.status in (EjadaCycle.STATUS_APPROVED_LOCKED, EjadaCycle.STATUS_ARCHIVED):
        return {
            "eligible": False,
            "reasons": ["This cycle is already locked or archived."],
            "approved_count": 0,
            "pending_count": 0,
            "open_task_count": 0,
            "staff_plan_count": 0,
        }

    plans = list(
        EjadaStaffPlan.objects.filter(cycle=cycle)
        .select_related("staff_profile")
        .order_by("staff_profile__name")
    )
    staff_plan_count = len(plans)
    if staff_plan_count == 0:
        return {
            "eligible": False,
            "reasons": ["Issue objectives to at least one staff member before locking."],
            "approved_count": 0,
            "pending_count": 0,
            "open_task_count": count_open_ejada_tasks_for_cycle(cycle),
            "staff_plan_count": 0,
        }

    approved_count = sum(1 for plan in plans if plan.status == EjadaStaffPlan.STATUS_APPROVED)
    pending_count = staff_plan_count - approved_count
    open_task_count = count_open_ejada_tasks_for_cycle(cycle)

    reasons: list[str] = []
    if pending_count:
        pending_names = [
            f"{plan.staff_profile.name} ({plan.get_status_display()})"
            for plan in plans
            if plan.status != EjadaStaffPlan.STATUS_APPROVED
        ]
        reasons.append(
            f"{pending_count} staff plan{'s' if pending_count != 1 else ''} still pending approval: "
            + "; ".join(pending_names[:5])
            + (f" (+{len(pending_names) - 5} more)" if len(pending_names) > 5 else "")
        )
    if open_task_count:
        reasons.append(
            f"{open_task_count} open Ejada task{'s' if open_task_count != 1 else ''} remain."
        )

    eligible = pending_count == 0 and open_task_count == 0 and approved_count > 0
    return {
        "eligible": eligible,
        "reasons": reasons,
        "approved_count": approved_count,
        "pending_count": pending_count,
        "open_task_count": open_task_count,
        "staff_plan_count": staff_plan_count,
    }


@transaction.atomic
def lock_ejada_cycle(
    *,
    cycle: EjadaCycle,
    actor: AbstractBaseUser,
    closure_remarks: str = "",
) -> EjadaCycle:
    cycle = EjadaCycle.objects.select_for_update().get(pk=cycle.pk)
    assessment = assess_cycle_lock_eligibility(cycle)
    if not assessment["eligible"]:
        detail = assessment["reasons"][0] if assessment["reasons"] else "This cycle cannot be locked yet."
        raise CycleClosureError(detail)

    now = timezone.now()
    before_status = cycle.status
    cycle.status = EjadaCycle.STATUS_APPROVED_LOCKED
    cycle.locked_by = actor
    cycle.locked_at = now
    cycle.closure_remarks = (closure_remarks or "").strip()
    cycle.save(
        update_fields=[
            "status",
            "locked_by",
            "locked_at",
            "closure_remarks",
            "updated_at",
        ]
    )

    log_ejada(
        actor,
        "EJADA_CYCLE_LOCKED",
        "EjadaCycle",
        cycle.pk,
        before={"status": before_status},
        after={
            "status": cycle.status,
            "approved_staff_plans": assessment["approved_count"],
            "closure_remarks": cycle.closure_remarks or None,
        },
    )
    return cycle


@transaction.atomic
def archive_ejada_cycle(
    *,
    cycle: EjadaCycle,
    actor: AbstractBaseUser,
    archive_remarks: str = "",
) -> EjadaCycle:
    cycle = EjadaCycle.objects.select_for_update().get(pk=cycle.pk)
    if cycle.status != EjadaCycle.STATUS_APPROVED_LOCKED:
        raise CycleClosureError("Only a locked cycle can be archived.")

    now = timezone.now()
    before_status = cycle.status
    cycle.status = EjadaCycle.STATUS_ARCHIVED
    cycle.archived_by = actor
    cycle.archived_at = now
    cycle.archive_remarks = (archive_remarks or "").strip()
    cycle.save(
        update_fields=[
            "status",
            "archived_by",
            "archived_at",
            "archive_remarks",
            "updated_at",
        ]
    )

    log_ejada(
        actor,
        "EJADA_CYCLE_ARCHIVED",
        "EjadaCycle",
        cycle.pk,
        before={"status": before_status},
        after={
            "status": cycle.status,
            "archive_remarks": cycle.archive_remarks or None,
        },
    )
    return cycle
