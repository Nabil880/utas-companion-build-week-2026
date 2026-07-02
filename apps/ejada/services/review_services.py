"""Ejada KR reviewer assignment and assessment (Phase 1E-B)."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.utils import timezone

from apps.ejada.audit import log_ejada
from apps.ejada.models import EjadaKeyResult, EjadaStaffPlan
from apps.ejada.permissions import cycle_is_mutable
from apps.ejada.services.evidence_services import SUBMITTABLE_KR_STATUSES, refresh_plan_evidence_status
from apps.ejada.services.reviewer_resolver import eligible_reviewer_profiles_for_cycle, resolve_reviewer_user
from apps.ejada.workflow_tasks import (
    complete_review_task_for_kr,
    create_review_task_for_kr,
    reject_review_task_for_kr,
)


class ReviewError(Exception):
    def __init__(self, message: str):
        self.message = message
        Exception.__init__(self, message)


PERFORMANCE_LABELS = {
    EjadaKeyResult.PERFORMANCE_BELOW: "Below Expectation",
    EjadaKeyResult.PERFORMANCE_MEET: "Meet Expectation",
    EjadaKeyResult.PERFORMANCE_ABOVE: "Above Expectation",
}


def refresh_plan_review_status(plan: EjadaStaffPlan, *, actor: AbstractBaseUser | None = None) -> None:
    selected_krs = EjadaKeyResult.objects.filter(
        objective__staff_plan=plan,
        selected_by_staff=True,
    ).exclude(status=EjadaKeyResult.STATUS_NOT_APPLICABLE)

    if selected_krs.filter(status=EjadaKeyResult.STATUS_RETURNED).exists():
        plan.status = EjadaStaffPlan.STATUS_RETURNED
        plan.save(update_fields=["status", "updated_at"])
    elif selected_krs.filter(status=EjadaKeyResult.STATUS_AWAITING_REVIEWER_REVISION).exists():
        plan.status = EjadaStaffPlan.STATUS_UNDER_REVIEW
        plan.save(update_fields=["status", "updated_at"])
    else:
        refresh_plan_evidence_status(plan)

    from apps.ejada.services.scoring_services import refresh_plan_hou_readiness

    refresh_plan_hou_readiness(plan, actor=actor)


@transaction.atomic
def ensure_reviewer_routing_for_kr(*, kr: EjadaKeyResult, actor: AbstractBaseUser) -> EjadaKeyResult:
    kr = (
        EjadaKeyResult.objects.select_for_update()
        .select_related("objective__staff_plan__cycle")
        .get(pk=kr.pk)
    )
    if kr.status != EjadaKeyResult.STATUS_SUBMITTED:
        return kr

    reviewer = resolve_reviewer_user(kr)
    if reviewer:
        return assign_reviewer_to_kr(kr=kr, reviewer_user=reviewer, actor=actor, manual=False)
    kr.reviewer_assignment_status = EjadaKeyResult.ASSIGNMENT_UNASSIGNED
    kr.save(update_fields=["reviewer_assignment_status"])
    return kr


@transaction.atomic
def assign_reviewer_to_kr(
    *,
    kr: EjadaKeyResult,
    reviewer_user: AbstractBaseUser,
    actor: AbstractBaseUser,
    manual: bool = True,
) -> EjadaKeyResult:
    kr = (
        EjadaKeyResult.objects.select_for_update()
        .select_related("objective__staff_plan__cycle")
        .get(pk=kr.pk)
    )
    if kr.status != EjadaKeyResult.STATUS_SUBMITTED:
        raise ReviewError("Only submitted key results can receive a reviewer assignment.")
    if not cycle_is_mutable(kr.objective.staff_plan.cycle):
        raise ReviewError("This cycle is locked. Changes are no longer allowed.")

    plan = kr.objective.staff_plan
    before_reviewer_id = kr.reviewer_user_id
    kr.reviewer_user = reviewer_user
    kr.reviewer_assignment_status = EjadaKeyResult.ASSIGNMENT_ASSIGNED
    kr.save(update_fields=["reviewer_user", "reviewer_assignment_status"])

    create_review_task_for_kr(kr=kr, workflow=plan.cycle.workflow)

    if manual or before_reviewer_id != reviewer_user.id:
        log_ejada(
            actor,
            "EJADA_REVIEWER_ASSIGNED",
            "EjadaKeyResult",
            kr.pk,
            before={"reviewer_user_id": before_reviewer_id},
            after={
                "reviewer_user_id": reviewer_user.id,
                "ejada_staff_plan_id": plan.pk,
                "ejada_cycle_id": plan.cycle_id,
                "manual": manual,
            },
        )
    return kr


@transaction.atomic
def mark_key_result_reviewed(
    *,
    kr: EjadaKeyResult,
    actor: AbstractBaseUser,
    performance_level: int,
    reviewer_remarks: str = "",
    management_override: bool = False,
) -> EjadaKeyResult:
    kr = (
        EjadaKeyResult.objects.select_for_update()
        .select_related("objective__staff_plan__cycle")
        .get(pk=kr.pk)
    )
    if kr.status not in (
        EjadaKeyResult.STATUS_SUBMITTED,
        EjadaKeyResult.STATUS_AWAITING_REVIEWER_REVISION,
    ):
        raise ReviewError("This key result is not awaiting review.")
    if not cycle_is_mutable(kr.objective.staff_plan.cycle):
        raise ReviewError("This cycle is locked. Changes are no longer allowed.")
    if not management_override and kr.reviewer_user_id != actor.id:
        raise ReviewError("You are not the assigned reviewer for this key result.")

    if performance_level not in (
        EjadaKeyResult.PERFORMANCE_BELOW,
        EjadaKeyResult.PERFORMANCE_MEET,
        EjadaKeyResult.PERFORMANCE_ABOVE,
    ):
        raise ReviewError("Select a valid performance level.")

    cleaned_remarks = (reviewer_remarks or "").strip()
    if performance_level == EjadaKeyResult.PERFORMANCE_BELOW and not cleaned_remarks:
        raise ReviewError("Reviewer remarks are required when performance is Below Expectation.")

    now = timezone.now()
    before_status = kr.status
    kr.status = EjadaKeyResult.STATUS_REVIEWED
    kr.reviewer_assignment_status = EjadaKeyResult.ASSIGNMENT_REVIEWED
    kr.performance_level = performance_level
    kr.reviewer_remarks = cleaned_remarks
    kr.reviewed_by = actor
    kr.reviewed_at = now
    kr.save(
        update_fields=[
            "status",
            "reviewer_assignment_status",
            "performance_level",
            "reviewer_remarks",
            "reviewed_by",
            "reviewed_at",
        ]
    )

    complete_review_task_for_kr(kr=kr)
    refresh_plan_review_status(kr.objective.staff_plan, actor=actor)

    log_ejada(
        actor,
        "EJADA_KR_REVIEWED",
        "EjadaKeyResult",
        kr.pk,
        before={"status": before_status},
        after={
            "status": kr.status,
            "performance_level": performance_level,
            "ejada_staff_plan_id": kr.objective.staff_plan_id,
            "ejada_cycle_id": kr.objective.staff_plan.cycle_id,
            "management_override": management_override,
        },
    )
    return kr


@transaction.atomic
def return_key_result_to_staff(
    *,
    kr: EjadaKeyResult,
    actor: AbstractBaseUser,
    return_remarks: str,
    management_override: bool = False,
) -> EjadaKeyResult:
    kr = (
        EjadaKeyResult.objects.select_for_update()
        .select_related("objective__staff_plan__cycle")
        .get(pk=kr.pk)
    )
    if kr.status != EjadaKeyResult.STATUS_SUBMITTED:
        raise ReviewError("This key result is not awaiting review.")
    if not cycle_is_mutable(kr.objective.staff_plan.cycle):
        raise ReviewError("This cycle is locked. Changes are no longer allowed.")
    if not management_override and kr.reviewer_user_id != actor.id:
        raise ReviewError("You are not the assigned reviewer for this key result.")

    cleaned = (return_remarks or "").strip()
    if not cleaned:
        raise ReviewError("Return remarks are required.")

    now = timezone.now()
    before_status = kr.status
    kr.status = EjadaKeyResult.STATUS_RETURNED
    kr.reviewer_assignment_status = EjadaKeyResult.ASSIGNMENT_RETURNED
    kr.return_remarks = cleaned
    kr.returned_at = now
    kr.performance_level = None
    kr.reviewer_remarks = ""
    kr.reviewed_by = None
    kr.reviewed_at = None
    kr.save(
        update_fields=[
            "status",
            "reviewer_assignment_status",
            "return_remarks",
            "returned_at",
            "performance_level",
            "reviewer_remarks",
            "reviewed_by",
            "reviewed_at",
        ]
    )

    reject_review_task_for_kr(kr=kr)
    refresh_plan_review_status(kr.objective.staff_plan, actor=actor)

    log_ejada(
        actor,
        "EJADA_KR_RETURNED",
        "EjadaKeyResult",
        kr.pk,
        before={"status": before_status},
        after={
            "status": kr.status,
            "ejada_staff_plan_id": kr.objective.staff_plan_id,
            "ejada_cycle_id": kr.objective.staff_plan.cycle_id,
            "management_override": management_override,
        },
    )
    return kr


def reviewer_queue_for_user(user: AbstractBaseUser):
    return reviewer_assigned_krs_queryset(user).filter(status=EjadaKeyResult.STATUS_SUBMITTED)


REVIEWER_ASSIGNED_STATUSES = (
    EjadaKeyResult.STATUS_SUBMITTED,
    EjadaKeyResult.STATUS_REVIEWED,
    EjadaKeyResult.STATUS_RETURNED,
    EjadaKeyResult.STATUS_AWAITING_REVIEWER_REVISION,
)


def reviewer_assigned_krs_queryset(user: AbstractBaseUser):
    if not user or not getattr(user, "is_authenticated", False):
        return EjadaKeyResult.objects.none()
    return (
        EjadaKeyResult.objects.filter(
            reviewer_user=user,
            status__in=REVIEWER_ASSIGNED_STATUSES,
        )
        .select_related(
            "objective__staff_plan__staff_profile",
            "objective__staff_plan__cycle",
            "objective__staff_plan__role_template",
            "objective__template",
        )
        .order_by("-objective__staff_plan__cycle__created_at", "objective__sort_order", "sort_order", "pk")
    )


def reviewer_staff_plan_groups_for_user(user: AbstractBaseUser) -> list[dict]:
    from apps.ejada import permissions as ejada_perm

    grouped: dict[int, dict] = {}
    for kr in reviewer_assigned_krs_queryset(user):
        if not ejada_perm.user_may_view_kr_as_reviewer(user, kr):
            continue
        plan = kr.objective.staff_plan
        bucket = grouped.setdefault(
            plan.pk,
            {
                "plan": plan,
                "staff_name": plan.staff_profile.name,
                "cycle": plan.cycle,
                "role_title": plan.role_template.title,
                "assigned_count": 0,
                "pending_count": 0,
                "returned_count": 0,
                "reviewed_count": 0,
            },
        )
        bucket["assigned_count"] += 1
        if kr.status == EjadaKeyResult.STATUS_SUBMITTED:
            bucket["pending_count"] += 1
        elif kr.status == EjadaKeyResult.STATUS_AWAITING_REVIEWER_REVISION:
            bucket["pending_count"] += 1
        elif kr.status == EjadaKeyResult.STATUS_RETURNED:
            bucket["returned_count"] += 1
        elif kr.status == EjadaKeyResult.STATUS_REVIEWED:
            bucket["reviewed_count"] += 1

    rows = list(grouped.values())
    rows.sort(
        key=lambda row: (
            -row["pending_count"],
            -row["plan"].cycle.created_at.timestamp() if row["plan"].cycle.created_at else 0,
            row["staff_name"].lower(),
        )
    )
    return rows


def assigned_krs_on_plan_for_reviewer(*, user: AbstractBaseUser, plan: EjadaStaffPlan):
    return reviewer_assigned_krs_queryset(user).filter(objective__staff_plan=plan)


def build_reviewer_staff_plan_context(*, user: AbstractBaseUser, plan: EjadaStaffPlan) -> dict:
    from apps.ejada import permissions as ejada_perm
    from apps.ejada.services.evidence_services import active_evidence_count, build_kr_workspace_row

    assigned_krs = list(assigned_krs_on_plan_for_reviewer(user=user, plan=plan))
    kr_rows = []
    for kr in assigned_krs:
        if not ejada_perm.user_may_view_kr_as_reviewer(user, kr):
            continue
        can_review = ejada_perm.user_may_review_kr(user, kr)
        can_override = ejada_perm.user_may_management_override_review(user, kr) and not can_review
        kr_rows.append(
            {
                "kr": kr,
                "evidence_count": active_evidence_count(kr),
                "evidence_row": build_kr_workspace_row(
                    kr,
                    can_manage_evidence=False,
                    viewer_is_manager=False,
                    show_performance_scores=kr.status
                    in (
                        EjadaKeyResult.STATUS_REVIEWED,
                        EjadaKeyResult.STATUS_AWAITING_REVIEWER_REVISION,
                    ),
                ),
                "can_review": can_review,
                "can_override": can_override,
            }
        )

    pending_count = sum(
        1
        for row in kr_rows
        if row["kr"].status
        in (EjadaKeyResult.STATUS_SUBMITTED, EjadaKeyResult.STATUS_AWAITING_REVIEWER_REVISION)
    )
    returned_count = sum(1 for row in kr_rows if row["kr"].status == EjadaKeyResult.STATUS_RETURNED)
    reviewed_count = sum(1 for row in kr_rows if row["kr"].status == EjadaKeyResult.STATUS_REVIEWED)

    return {
        "plan": plan,
        "cycle": plan.cycle,
        "kr_rows": kr_rows,
        "assigned_count": len(kr_rows),
        "pending_count": pending_count,
        "returned_count": returned_count,
        "reviewed_count": reviewed_count,
    }


def awaiting_assignment_rows_for_plan(plan: EjadaStaffPlan) -> list[EjadaKeyResult]:
    return list(
        EjadaKeyResult.objects.filter(
            objective__staff_plan=plan,
            status=EjadaKeyResult.STATUS_SUBMITTED,
            reviewer_assignment_status=EjadaKeyResult.ASSIGNMENT_UNASSIGNED,
        ).order_by("sort_order", "pk")
    )


def eligible_reviewer_options_for_plan(plan: EjadaStaffPlan):
    return eligible_reviewer_profiles_for_cycle(plan.cycle)
