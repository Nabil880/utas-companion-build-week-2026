from __future__ import annotations

from django.db.models import Count

from apps.ejada.models import EjadaCycle, EjadaKeyResult, EjadaStaffPlan
from apps.ejada.services.cycle_closure_services import assess_cycle_lock_eligibility
from apps.ejada.services.scoring_services import (
    READINESS_NOT_CONFIRMED,
    READINESS_READY,
    assess_plan_readiness,
)


def build_cycle_dashboard_context(cycle: EjadaCycle) -> dict:
    plans_qs = (
        EjadaStaffPlan.objects.filter(cycle=cycle)
        .select_related("staff_profile", "role_template")
        .annotate(
            objective_count=Count("objectives", distinct=True),
            key_result_count=Count("objectives__key_results", distinct=True),
        )
        .order_by("staff_profile__name")
    )
    staff_plans = list(plans_qs)

    total = len(staff_plans)
    awaiting = sum(
        1 for p in staff_plans if p.status == EjadaStaffPlan.STATUS_AWAITING_STAFF_CONFIRMATION
    )
    awaiting_hou = sum(
        1 for p in staff_plans if p.status == EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL
    )
    approved_count = sum(1 for p in staff_plans if p.status == EjadaStaffPlan.STATUS_APPROVED)
    returned_by_hou = sum(
        1
        for p in staff_plans
        if p.status == EjadaStaffPlan.STATUS_RETURNED and (p.hou_return_remarks or "").strip()
    )
    not_ready_for_hou = sum(
        1
        for p in staff_plans
        if p.confirmed_at
        and p.status != EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL
        and p.status != EjadaStaffPlan.STATUS_APPROVED
        and assess_plan_readiness(p)["readiness"]
        not in (READINESS_READY, READINESS_NOT_CONFIRMED)
    )

    selected_krs = EjadaKeyResult.objects.filter(
        objective__staff_plan__cycle=cycle,
        selected_by_staff=True,
    ).exclude(status=EjadaKeyResult.STATUS_NOT_APPLICABLE)

    reviewed_count = selected_krs.filter(status=EjadaKeyResult.STATUS_REVIEWED).count()
    returned_kr_count = selected_krs.filter(status=EjadaKeyResult.STATUS_RETURNED).count()
    pending_review_count = selected_krs.filter(status=EjadaKeyResult.STATUS_SUBMITTED).count()

    indicator_cards = [
        {"label": "Staff plans issued", "value": str(total) if total else "0"},
        {"label": "Awaiting staff confirmation", "value": str(awaiting) if total else "0"},
        {"label": "Awaiting HoU approval", "value": str(awaiting_hou)},
        {"label": "Approved staff plans", "value": str(approved_count)},
        {"label": "Returned by HoU", "value": str(returned_by_hou)},
        {"label": "Not ready / pending review", "value": str(not_ready_for_hou)},
        {"label": "Reviewed key results", "value": str(reviewed_count)},
        {"label": "Returned key results", "value": str(returned_kr_count)},
    ]

    plan_readiness = {
        plan.pk: assess_plan_readiness(plan)
        for plan in staff_plans
    }
    lock_assessment = assess_cycle_lock_eligibility(cycle)

    return {
        "staff_plans": staff_plans,
        "indicator_cards": indicator_cards,
        "plan_readiness": plan_readiness,
        "can_issue_objectives": cycle.status == EjadaCycle.STATUS_DRAFT and total == 0,
        "lock_assessment": lock_assessment,
    }
