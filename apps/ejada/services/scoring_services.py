"""Ejada performance index preview and HoU review readiness (Phase 1F-A)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.db.models import Q

from apps.ejada.audit import log_ejada
from apps.ejada.models import EjadaCycle, EjadaKeyResult, EjadaObjective, EjadaObjectiveTemplate, EjadaStaffPlan
from apps.ejada.permissions import user_may_manage_ejada_cycles, user_may_view_ejada_cycle
from apps.ejada.services.evidence_services import SUBMITTABLE_KR_STATUSES, active_evidence_count
from apps.ejada.services.review_services import PERFORMANCE_LABELS
from apps.ejada.workflow_tasks import create_hou_approval_task_for_plan

READINESS_NOT_CONFIRMED = "not_ready_missing_staff_confirmation"
READINESS_WEIGHT_MISMATCH = "not_ready_optional_weight_mismatch"
READINESS_UNSUBMITTED = "not_ready_unsubmitted_krs"
READINESS_PENDING_REVIEW = "not_ready_pending_review"
READINESS_RETURNED = "not_ready_returned_krs"
READINESS_READY = "ready_for_hou_review"

READINESS_LABELS = {
    READINESS_NOT_CONFIRMED: "Awaiting staff confirmation",
    READINESS_WEIGHT_MISMATCH: "Optional key result weight mismatch",
    READINESS_UNSUBMITTED: "Key results not yet submitted",
    READINESS_PENDING_REVIEW: "Key results pending reviewer assessment",
    READINESS_RETURNED: "Returned key results need staff action",
    READINESS_READY: "Ready for Head of Unit review",
}


def included_key_results_qs(plan: EjadaStaffPlan):
    return (
        EjadaKeyResult.objects.filter(objective__staff_plan=plan)
        .exclude(status=EjadaKeyResult.STATUS_NOT_APPLICABLE)
        .filter(
            Q(contributes_to_optional_pool=False) | Q(selected_by_staff=True),
        )
        .select_related("objective", "reviewer_user", "reviewed_by")
        .order_by("objective__sort_order", "sort_order", "pk")
    )


def _optional_weight_matches(plan: EjadaStaffPlan) -> bool:
    for objective in plan.objectives.filter(
        selection_mode=EjadaObjectiveTemplate.SELECTION_OPTIONAL_POOL,
    ):
        selected_total = sum(
            kr.weight
            for kr in objective.key_results.filter(selected_by_staff=True).exclude(
                status=EjadaKeyResult.STATUS_NOT_APPLICABLE
            )
        )
        if selected_total != objective.required_selected_weight:
            return False
    return True


def assess_plan_readiness(plan: EjadaStaffPlan) -> dict[str, Any]:
    if plan.status == EjadaStaffPlan.STATUS_AWAITING_STAFF_CONFIRMATION or not plan.confirmed_at:
        return {
            "readiness": READINESS_NOT_CONFIRMED,
            "ready": False,
            "unsubmitted_count": 0,
            "pending_review_count": 0,
            "returned_count": 0,
            "reviewed_count": 0,
            "included_count": 0,
        }

    if not _optional_weight_matches(plan):
        return {
            "readiness": READINESS_WEIGHT_MISMATCH,
            "ready": False,
            "unsubmitted_count": 0,
            "pending_review_count": 0,
            "returned_count": 0,
            "reviewed_count": 0,
            "included_count": included_key_results_qs(plan).count(),
        }

    included = list(included_key_results_qs(plan))
    returned_count = sum(1 for kr in included if kr.status == EjadaKeyResult.STATUS_RETURNED)
    if returned_count:
        return {
            "readiness": READINESS_RETURNED,
            "ready": False,
            "unsubmitted_count": 0,
            "pending_review_count": 0,
            "returned_count": returned_count,
            "reviewed_count": sum(1 for kr in included if kr.status == EjadaKeyResult.STATUS_REVIEWED),
            "included_count": len(included),
        }

    unsubmitted_count = sum(
        1
        for kr in included
        if kr.status in SUBMITTABLE_KR_STATUSES
        or kr.status
        in (
            EjadaKeyResult.STATUS_NOT_STARTED,
            EjadaKeyResult.STATUS_SYSTEM_EVIDENCE_FOUND,
        )
    )
    if unsubmitted_count:
        return {
            "readiness": READINESS_UNSUBMITTED,
            "ready": False,
            "unsubmitted_count": unsubmitted_count,
            "pending_review_count": 0,
            "returned_count": 0,
            "reviewed_count": sum(1 for kr in included if kr.status == EjadaKeyResult.STATUS_REVIEWED),
            "included_count": len(included),
        }

    pending_review_count = sum(
        1
        for kr in included
        if kr.status
        in (
            EjadaKeyResult.STATUS_SUBMITTED,
            EjadaKeyResult.STATUS_AWAITING_REVIEWER_REVISION,
        )
    )
    if pending_review_count:
        return {
            "readiness": READINESS_PENDING_REVIEW,
            "ready": False,
            "unsubmitted_count": 0,
            "pending_review_count": pending_review_count,
            "returned_count": 0,
            "reviewed_count": sum(1 for kr in included if kr.status == EjadaKeyResult.STATUS_REVIEWED),
            "included_count": len(included),
        }

    reviewed_count = sum(1 for kr in included if kr.status == EjadaKeyResult.STATUS_REVIEWED)
    if reviewed_count != len(included):
        awaiting_revision_count = sum(
            1 for kr in included if kr.status == EjadaKeyResult.STATUS_AWAITING_REVIEWER_REVISION
        )
        return {
            "readiness": READINESS_PENDING_REVIEW,
            "ready": False,
            "unsubmitted_count": 0,
            "pending_review_count": len(included) - reviewed_count,
            "returned_count": 0,
            "reviewed_count": reviewed_count,
            "included_count": len(included),
            "awaiting_reviewer_revision_count": awaiting_revision_count,
        }

    return {
        "readiness": READINESS_READY,
        "ready": True,
        "unsubmitted_count": 0,
        "pending_review_count": 0,
        "returned_count": 0,
        "reviewed_count": reviewed_count,
        "included_count": len(included),
    }


def _decimal_index(numerator: Decimal, denominator: Decimal) -> Decimal | None:
    if denominator <= 0:
        return None
    return numerator / denominator


def compute_objective_preview(objective: EjadaObjective, included_krs: list[EjadaKeyResult]) -> dict[str, Any]:
    objective_krs = [kr for kr in included_krs if kr.objective_id == objective.pk]
    reviewed_krs = [
        kr
        for kr in objective_krs
        if kr.status == EjadaKeyResult.STATUS_REVIEWED and kr.performance_level is not None
    ]
    weight_total = sum((kr.weight for kr in objective_krs), Decimal("0"))
    weighted_sum = sum(
        (kr.weight * Decimal(str(kr.performance_level)) for kr in reviewed_krs),
        Decimal("0"),
    )
    index = _decimal_index(weighted_sum, weight_total)
    return {
        "objective": objective,
        "index": index,
        "index_display": _format_index(index),
        "reviewed_count": len(reviewed_krs),
        "included_count": len(objective_krs),
    }


def compute_plan_preview(plan: EjadaStaffPlan) -> dict[str, Any]:
    included = list(included_key_results_qs(plan))
    objectives = list(plan.objectives.order_by("sort_order", "pk"))
    objective_rows = [compute_objective_preview(objective, included) for objective in objectives]

    numerator = Decimal("0")
    denominator = Decimal("0")
    for row in objective_rows:
        if row["index"] is None:
            continue
        weight = row["objective"].intended_weight
        numerator += row["index"] * weight
        denominator += weight

    plan_index = _decimal_index(numerator, denominator)
    return {
        "objective_rows": objective_rows,
        "plan_index": plan_index,
        "plan_index_display": _format_index(plan_index),
    }


def _format_index(value: Decimal | None) -> str:
    if value is None:
        return "—"
    return f"{value.quantize(Decimal('0.01'))}"


def build_reviewed_kr_rows(plan: EjadaStaffPlan) -> list[dict[str, Any]]:
    rows = []
    for kr in included_key_results_qs(plan).filter(
        status__in=(
            EjadaKeyResult.STATUS_REVIEWED,
            EjadaKeyResult.STATUS_AWAITING_REVIEWER_REVISION,
        )
    ):
        reviewer_name = ""
        if kr.reviewed_by:
            reviewer_name = kr.reviewed_by.get_full_name() or kr.reviewed_by.username
        elif kr.reviewer_user:
            reviewer_name = kr.reviewer_user.get_full_name() or kr.reviewer_user.username
        rows.append(
            {
                "kr": kr,
                "performance_label": PERFORMANCE_LABELS.get(kr.performance_level, "—"),
                "reviewer_name": reviewer_name,
                "evidence_count": active_evidence_count(kr),
                "can_return_to_reviewer": kr.status == EjadaKeyResult.STATUS_REVIEWED and bool(kr.reviewer_user_id),
            }
        )
    return rows


def build_hou_review_context(plan: EjadaStaffPlan) -> dict[str, Any]:
    readiness = assess_plan_readiness(plan)
    preview = compute_plan_preview(plan)
    return {
        "readiness": readiness,
        "readiness_label": READINESS_LABELS[readiness["readiness"]],
        "reviewed_kr_rows": build_reviewed_kr_rows(plan),
        **preview,
    }


def _revert_plan_status_if_needed(plan: EjadaStaffPlan, assessment: dict[str, Any]) -> None:
    if plan.status != EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL:
        return
    if assessment["readiness"] == READINESS_RETURNED:
        plan.status = EjadaStaffPlan.STATUS_RETURNED
        plan.save(update_fields=["status", "updated_at"])
        return
    from apps.ejada.services.evidence_services import refresh_plan_evidence_status

    refresh_plan_evidence_status(plan)


@transaction.atomic
def refresh_plan_hou_readiness(
    plan: EjadaStaffPlan,
    *,
    actor: AbstractBaseUser | None = None,
) -> EjadaStaffPlan:
    plan = (
        EjadaStaffPlan.objects.select_for_update()
        .select_related("cycle")
        .get(pk=plan.pk)
    )
    if plan.cycle.status in (EjadaCycle.STATUS_APPROVED_LOCKED, EjadaCycle.STATUS_ARCHIVED):
        return plan
    if plan.status == EjadaStaffPlan.STATUS_APPROVED:
        return plan

    assessment = assess_plan_readiness(plan)
    before_status = plan.status

    if assessment["ready"]:
        if plan.status != EjadaStaffPlan.STATUS_APPROVED:
            plan.status = EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL
            plan.save(update_fields=["status", "updated_at"])
        if before_status != EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL:
            audit_actor = actor or plan.cycle.created_by
            log_ejada(
                audit_actor,
                "EJADA_STAFF_PLAN_READY_FOR_HOU_REVIEW",
                "EjadaStaffPlan",
                plan.pk,
                before={"status": before_status},
                after={
                    "status": plan.status,
                    "ejada_cycle_id": plan.cycle_id,
                    "plan_index_preview": compute_plan_preview(plan)["plan_index_display"],
                },
            )
            create_hou_approval_task_for_plan(plan=plan, workflow=plan.cycle.workflow)
    elif plan.status == EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL:
        _revert_plan_status_if_needed(plan, assessment)

    return plan


def refresh_cycle_hou_readiness(cycle, *, actor: AbstractBaseUser | None = None) -> None:
    if cycle.status in (EjadaCycle.STATUS_APPROVED_LOCKED, EjadaCycle.STATUS_ARCHIVED):
        return
    for plan in EjadaStaffPlan.objects.filter(cycle=cycle).select_related("cycle"):
        refresh_plan_hou_readiness(plan, actor=actor)
