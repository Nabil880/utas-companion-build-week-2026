"""HoU final staff plan decisions (Phase 1F-B)."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.utils import timezone

from apps.ejada.audit import log_ejada
from apps.ejada.models import EjadaKeyResult, EjadaStaffPlan
from apps.ejada.permissions import cycle_is_mutable
from apps.ejada.services.scoring_services import (
    READINESS_READY,
    assess_plan_readiness,
    compute_plan_preview,
    included_key_results_qs,
)
from apps.ejada.workflow_tasks import (
    complete_hou_approval_task_for_plan,
    reject_hou_approval_task_for_plan,
)


class HouDecisionError(Exception):
    def __init__(self, message: str):
        self.message = message
        Exception.__init__(self, message)


@transaction.atomic
def approve_staff_plan_by_hou(
    *,
    plan: EjadaStaffPlan,
    actor: AbstractBaseUser,
    decision_remarks: str = "",
) -> EjadaStaffPlan:
    plan = EjadaStaffPlan.objects.select_for_update().select_related("cycle").get(pk=plan.pk)
    if not cycle_is_mutable(plan.cycle):
        raise HouDecisionError("This cycle is locked. Staff plan decisions are no longer allowed.")
    if plan.status != EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL:
        raise HouDecisionError("This staff plan is not awaiting Head of Unit approval.")

    assessment = assess_plan_readiness(plan)
    if assessment["readiness"] != READINESS_READY or not assessment["ready"]:
        raise HouDecisionError("This staff plan is no longer ready for approval.")

    preview = compute_plan_preview(plan)
    now = timezone.now()
    before_status = plan.status
    plan.status = EjadaStaffPlan.STATUS_APPROVED
    plan.approved_by = actor
    plan.approved_at = now
    plan.hou_decision_remarks = (decision_remarks or "").strip()
    plan.final_index_preview = preview["plan_index"]
    plan.final_index_snapshot_at = now
    plan.save(
        update_fields=[
            "status",
            "approved_by",
            "approved_at",
            "hou_decision_remarks",
            "final_index_preview",
            "final_index_snapshot_at",
            "updated_at",
        ]
    )

    complete_hou_approval_task_for_plan(plan=plan)

    log_ejada(
        actor,
        "EJADA_HOU_APPROVED_STAFF_PLAN",
        "EjadaStaffPlan",
        plan.pk,
        before={"status": before_status},
        after={
            "status": plan.status,
            "ejada_cycle_id": plan.cycle_id,
            "final_index_preview": str(plan.final_index_preview) if plan.final_index_preview is not None else None,
        },
    )
    return plan


@transaction.atomic
def return_staff_plan_by_hou(
    *,
    plan: EjadaStaffPlan,
    actor: AbstractBaseUser,
    return_remarks: str,
) -> EjadaStaffPlan:
    plan = EjadaStaffPlan.objects.select_for_update().select_related("cycle").get(pk=plan.pk)
    if not cycle_is_mutable(plan.cycle):
        raise HouDecisionError("This cycle is locked. Staff plan decisions are no longer allowed.")
    if plan.status != EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL:
        raise HouDecisionError("This staff plan is not awaiting Head of Unit approval.")

    cleaned = (return_remarks or "").strip()
    if not cleaned:
        raise HouDecisionError("Return remarks are required.")

    now = timezone.now()
    before_status = plan.status
    included_ids = list(included_key_results_qs(plan).values_list("pk", flat=True))
    for kr in EjadaKeyResult.objects.select_for_update().filter(pk__in=included_ids):
        if kr.status == EjadaKeyResult.STATUS_REVIEWED:
            kr.status = EjadaKeyResult.STATUS_EVIDENCE_REQUIRED
            kr.save(update_fields=["status"])

    plan.status = EjadaStaffPlan.STATUS_RETURNED
    plan.returned_by = actor
    plan.returned_at = now
    plan.hou_return_remarks = cleaned
    plan.save(
        update_fields=[
            "status",
            "returned_by",
            "returned_at",
            "hou_return_remarks",
            "updated_at",
        ]
    )

    reject_hou_approval_task_for_plan(plan=plan)

    log_ejada(
        actor,
        "EJADA_HOU_RETURNED_STAFF_PLAN",
        "EjadaStaffPlan",
        plan.pk,
        before={"status": before_status},
        after={
            "status": plan.status,
            "ejada_cycle_id": plan.cycle_id,
        },
    )
    return plan


@transaction.atomic
def return_key_result_to_reviewer_by_hou(
    *,
    plan: EjadaStaffPlan,
    kr: EjadaKeyResult,
    actor: AbstractBaseUser,
    return_remarks: str,
) -> EjadaKeyResult:
    plan = EjadaStaffPlan.objects.select_for_update().select_related("cycle").get(pk=plan.pk)
    kr = (
        EjadaKeyResult.objects.select_for_update()
        .select_related("objective__staff_plan__cycle")
        .get(pk=kr.pk, objective__staff_plan=plan)
    )
    if not cycle_is_mutable(plan.cycle):
        raise HouDecisionError("This cycle is locked. Staff plan decisions are no longer allowed.")
    if plan.status != EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL:
        raise HouDecisionError("This staff plan is not awaiting Head of Unit approval.")
    if kr.status != EjadaKeyResult.STATUS_REVIEWED:
        raise HouDecisionError("Only reviewed key results can be returned to the reviewer.")
    if not kr.reviewer_user_id:
        raise HouDecisionError("This key result has no assigned reviewer.")

    cleaned = (return_remarks or "").strip()
    if not cleaned:
        raise HouDecisionError("Return remarks are required.")

    now = timezone.now()
    before_status = kr.status
    kr.status = EjadaKeyResult.STATUS_AWAITING_REVIEWER_REVISION
    kr.hou_returned_to_reviewer_by = actor
    kr.hou_returned_to_reviewer_at = now
    kr.hou_returned_to_reviewer_remarks = cleaned
    kr.reviewer_assignment_status = EjadaKeyResult.ASSIGNMENT_ASSIGNED
    kr.save(
        update_fields=[
            "status",
            "hou_returned_to_reviewer_by",
            "hou_returned_to_reviewer_at",
            "hou_returned_to_reviewer_remarks",
            "reviewer_assignment_status",
        ]
    )

    reject_hou_approval_task_for_plan(plan=plan)
    plan.status = EjadaStaffPlan.STATUS_UNDER_REVIEW
    plan.save(update_fields=["status", "updated_at"])

    from apps.ejada.workflow_tasks import create_review_task_for_kr

    create_review_task_for_kr(kr=kr, workflow=plan.cycle.workflow)

    from apps.ejada.services.scoring_services import refresh_plan_hou_readiness

    refresh_plan_hou_readiness(plan, actor=actor)

    log_ejada(
        actor,
        "EJADA_HOU_RETURNED_KR_TO_REVIEWER",
        "EjadaKeyResult",
        kr.pk,
        before={"status": before_status, "staff_plan_status": EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL},
        after={
            "status": kr.status,
            "ejada_staff_plan_id": plan.pk,
            "ejada_cycle_id": plan.cycle_id,
            "reviewer_user_id": kr.reviewer_user_id,
        },
    )
    return kr
