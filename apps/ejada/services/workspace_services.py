from __future__ import annotations

import json

from apps.ejada.models import EjadaCycle, EjadaKeyResult, EjadaObjectiveTemplate, EjadaStaffPlan
from apps.ejada.scope import profile_has_ejada_branch, profile_matches_cycle_scope
from apps.ejada.services.evidence_services import build_kr_workspace_row, plan_allows_evidence_work


def staff_plans_queryset_for_user(user):
    profile = getattr(user, "staff_profile", None)
    if not profile or not profile_has_ejada_branch(profile):
        return EjadaStaffPlan.objects.none()
    branch = profile.branch.strip()
    base = (
        EjadaStaffPlan.objects.filter(staff_profile=profile, cycle__branch=branch)
        .select_related("cycle", "role_template", "staff_profile")
        .order_by("-cycle__created_at", "-pk")
    )
    matched_pks = [plan.pk for plan in base if profile_matches_cycle_scope(profile, plan.cycle)]
    if not matched_pks:
        return EjadaStaffPlan.objects.none()
    return (
        EjadaStaffPlan.objects.filter(pk__in=matched_pks)
        .select_related("cycle", "role_template", "staff_profile")
        .order_by("-cycle__created_at", "-pk")
    )


def user_has_staff_plans(user) -> bool:
    return staff_plans_queryset_for_user(user).exists()


def partition_staff_plans(plans) -> tuple[list[EjadaStaffPlan], list[EjadaStaffPlan]]:
    current: list[EjadaStaffPlan] = []
    previous: list[EjadaStaffPlan] = []
    for plan in plans:
        if (
            plan.cycle.status in (EjadaCycle.STATUS_ARCHIVED, EjadaCycle.STATUS_APPROVED_LOCKED)
            or plan.status == EjadaStaffPlan.STATUS_APPROVED
        ):
            previous.append(plan)
        else:
            current.append(plan)
    return current, previous


def _kr_status_badge_class(status: str) -> str:
    if status in (EjadaKeyResult.STATUS_SUBMITTED, EjadaKeyResult.STATUS_REVIEWED, EjadaKeyResult.STATUS_HOU_APPROVED):
        return "approved"
    if status in (
        EjadaKeyResult.STATUS_RETURNED,
        EjadaKeyResult.STATUS_EVIDENCE_REQUIRED,
        EjadaKeyResult.STATUS_AWAITING_REVIEWER_REVISION,
    ):
        return "blocked" if status == EjadaKeyResult.STATUS_RETURNED else "in_progress"
    if status == EjadaKeyResult.STATUS_NOT_APPLICABLE:
        return "draft"
    return "draft"


def build_staff_plan_workspace_context(
    plan: EjadaStaffPlan,
    *,
    can_confirm: bool,
    can_manage_evidence: bool,
    viewer_is_manager: bool,
    show_review_scores: bool = False,
) -> dict:
    objectives = []
    optional_confirm_required = None
    optional_confirm_weights_json = "{}"
    show_evidence_workspace = plan_allows_evidence_work(plan) or viewer_is_manager

    for objective in plan.objectives.prefetch_related("key_results").order_by("sort_order", "pk"):
        key_results = list(objective.key_results.order_by("sort_order", "pk"))
        fixed_krs = [kr for kr in key_results if not kr.contributes_to_optional_pool]
        optional_krs = [kr for kr in key_results if kr.contributes_to_optional_pool]

        active_rows = []
        not_applicable_rows = []
        if show_evidence_workspace and not can_confirm:
            for kr in key_results:
                row = build_kr_workspace_row(
                    kr,
                    can_manage_evidence=can_manage_evidence,
                    viewer_is_manager=viewer_is_manager,
                    show_performance_scores=show_review_scores,
                )
                row["status_badge_class"] = _kr_status_badge_class(kr.status)
                if row["is_not_applicable"]:
                    if viewer_is_manager:
                        not_applicable_rows.append(row)
                else:
                    active_rows.append(row)

        optional_weight_map = {str(kr.pk): float(kr.weight) for kr in optional_krs}
        if block_is_optional := (
            objective.selection_mode == EjadaObjectiveTemplate.SELECTION_OPTIONAL_POOL
        ):
            if can_confirm and optional_krs:
                optional_confirm_required = float(objective.required_selected_weight)
                optional_confirm_weights_json = json.dumps(optional_weight_map)

        objectives.append(
            {
                "objective": objective,
                "fixed_key_results": fixed_krs,
                "optional_key_results": optional_krs,
                "active_key_result_rows": active_rows,
                "not_applicable_key_result_rows": not_applicable_rows,
                "is_optional_pool": block_is_optional,
            }
        )

    if plan.status == EjadaStaffPlan.STATUS_CONFIRMED:
        next_action = "Add evidence for your key results and submit each one for review when ready."
    elif plan.status == EjadaStaffPlan.STATUS_EVIDENCE_NEEDED:
        next_action = "Continue adding evidence and submit remaining key results for review."
    elif plan.status == EjadaStaffPlan.STATUS_UNDER_REVIEW:
        next_action = "Your submitted key results are awaiting reviewer assessment."
    elif plan.status == EjadaStaffPlan.STATUS_RETURNED:
        next_action = "Update evidence or objectives as requested, then resubmit key results."
    elif plan.status == EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL:
        next_action = "Your assessments are complete. Your plan is awaiting Head of Unit review."
    elif plan.status == EjadaStaffPlan.STATUS_APPROVED:
        if plan.cycle.status == EjadaCycle.STATUS_ARCHIVED:
            next_action = "Your plan was approved. This cycle is archived and read-only."
        elif plan.cycle.status == EjadaCycle.STATUS_APPROVED_LOCKED:
            next_action = "Your plan was approved. This cycle is locked and read-only."
        else:
            next_action = "Your plan has been approved by the Head of Unit."
    elif plan.status == EjadaStaffPlan.STATUS_RETURNED and (plan.hou_return_remarks or "").strip():
        next_action = "Your plan was returned by the Head of Unit. Review the remarks and update evidence or resubmit key results as needed."
    elif plan.status == EjadaStaffPlan.STATUS_AWAITING_STAFF_CONFIRMATION:
        if can_confirm:
            next_action = "Review your objectives and confirm your optional key result selections."
        else:
            next_action = "Awaiting staff confirmation."
    else:
        next_action = plan.get_status_display()

    return {
        "objectives": objectives,
        "next_action": next_action,
        "can_confirm": can_confirm,
        "can_manage_evidence": can_manage_evidence,
        "viewer_is_manager": viewer_is_manager,
        "show_review_scores": show_review_scores,
        "show_evidence_workspace": show_evidence_workspace and not can_confirm,
        "optional_confirm_required": optional_confirm_required,
        "optional_confirm_weights_json": optional_confirm_weights_json,
    }
