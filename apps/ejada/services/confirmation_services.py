from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.utils import timezone

from apps.ejada.audit import log_ejada
from apps.ejada.models import EjadaKeyResult, EjadaObjectiveTemplate, EjadaStaffPlan
from apps.ejada.permissions import cycle_is_mutable
from apps.ejada.workflow_tasks import complete_confirmation_task


class ConfirmationError(Exception):
    def __init__(self, messages: list[str]):
        self.messages = messages
        Exception.__init__(self, "; ".join(messages))


@dataclass
class ConfirmPlanResult:
    plan: EjadaStaffPlan | None = None
    errors: list[str] = field(default_factory=list)


def plan_allows_confirmation(plan: EjadaStaffPlan) -> bool:
    return plan.status in (
        EjadaStaffPlan.STATUS_AWAITING_STAFF_CONFIRMATION,
        EjadaStaffPlan.STATUS_RETURNED,
    )


def parse_selected_kr_ids(post_data) -> list[int]:
    ids: list[int] = []
    for raw in post_data.getlist("selected_kr"):
        if str(raw).isdigit():
            ids.append(int(raw))
    return ids


def validate_confirmation_selection(plan: EjadaStaffPlan, selected_kr_ids: list[int]) -> list[str]:
    errors: list[str] = []
    selected_set = set(selected_kr_ids)
    objectives = list(
        plan.objectives.prefetch_related("key_results").order_by("sort_order", "pk")
    )

    for objective in objectives:
        if objective.selection_mode == EjadaObjectiveTemplate.SELECTION_FIXED:
            fixed_count = objective.key_results.filter(contributes_to_optional_pool=False).count()
            if fixed_count == 0:
                errors.append(f'"{objective.title}": required key results are missing.')
            continue

        pool_krs = [
            kr
            for kr in objective.key_results.all()
            if kr.contributes_to_optional_pool
        ]
        pool_ids = {kr.pk for kr in pool_krs}
        invalid = selected_set - pool_ids
        if invalid and pool_ids:
            errors.append(
                f'"{objective.title}": one or more selected key results are not part of this objective.'
            )
        selected_total = sum(
            (kr.weight for kr in pool_krs if kr.pk in selected_set),
            Decimal("0"),
        )
        required = objective.required_selected_weight
        if selected_total != required:
            errors.append(
                f'"{objective.title}": selected optional key results must total '
                f"{required}% (currently {selected_total}%)."
            )

    return errors


@transaction.atomic
def confirm_staff_plan(
    *,
    plan: EjadaStaffPlan,
    actor: AbstractBaseUser,
    selected_kr_ids: list[int],
) -> EjadaStaffPlan:
    plan = (
        EjadaStaffPlan.objects.select_for_update()
        .select_related("cycle", "staff_profile")
        .get(pk=plan.pk)
    )
    if not plan_allows_confirmation(plan):
        raise ConfirmationError(["This plan is not awaiting your confirmation."])
    if not cycle_is_mutable(plan.cycle):
        raise ConfirmationError(["This cycle is locked. Changes are no longer allowed."])

    errors = validate_confirmation_selection(plan, selected_kr_ids)
    if errors:
        raise ConfirmationError(errors)

    selected_set = set(selected_kr_ids)
    now = timezone.now()
    before_status = plan.status

    for objective in plan.objectives.prefetch_related("key_results").order_by("sort_order", "pk"):
        for kr in objective.key_results.all():
            if kr.contributes_to_optional_pool:
                if kr.pk in selected_set:
                    kr.selected_by_staff = True
                    kr.selected_at = now
                    kr.status = EjadaKeyResult.STATUS_NOT_STARTED
                else:
                    kr.selected_by_staff = False
                    kr.selected_at = None
                    kr.status = EjadaKeyResult.STATUS_NOT_APPLICABLE
            else:
                kr.selected_by_staff = True
                kr.selected_at = now
            kr.save(
                update_fields=[
                    "selected_by_staff",
                    "selected_at",
                    "status",
                ]
            )

    plan.status = EjadaStaffPlan.STATUS_CONFIRMED
    plan.confirmed_at = now
    plan.save(update_fields=["status", "confirmed_at", "updated_at"])

    complete_confirmation_task(plan=plan)

    log_ejada(
        actor,
        "EJADA_STAFF_CONFIRMED",
        "EjadaStaffPlan",
        plan.pk,
        before={"status": before_status},
        after={
            "status": plan.status,
            "cycle_id": plan.cycle_id,
            "staff_plan_id": plan.pk,
            "staff_profile_id": plan.staff_profile_id,
        },
    )
    return plan
