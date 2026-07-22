"""
FYP Assessment Task Plan shell — UPC prepare and confirm (C6A / UPC-CONFIRM-H1).
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.utils import timezone

from .audit import log_fyp
from .models import (
    FYPAssessmentTaskPlan,
    FYPAssessmentTaskPlanItem,
    FYPAssessmentTaskPlanStatus,
    FYPAssessmentTaskType,
    FYPTemplate,
)
from . import permissions as perm
from .tasks import complete_assessment_plan_review_tasks_for_template

_CONFIRMABLE_STATUSES = frozenset(
    {
        FYPAssessmentTaskPlanStatus.DRAFT,
        FYPAssessmentTaskPlanStatus.RETURNED,
        FYPAssessmentTaskPlanStatus.SUBMITTED,
    }
)

_UPC_EDITABLE_STATUSES = frozenset(
    {
        FYPAssessmentTaskPlanStatus.DRAFT,
        FYPAssessmentTaskPlanStatus.RETURNED,
        FYPAssessmentTaskPlanStatus.SUBMITTED,
    }
)

_STAFF_STATUS_LABELS = {
    FYPAssessmentTaskPlanStatus.DRAFT: "In preparation",
    FYPAssessmentTaskPlanStatus.SUBMITTED: "Awaiting confirmation",
    FYPAssessmentTaskPlanStatus.RETURNED: "Returned for revision",
    FYPAssessmentTaskPlanStatus.APPROVED: "Confirmed",
}

DEFAULT_ASSESSMENT_TASK_ITEMS: list[tuple[str, str, str, Decimal]] = [
    (
        FYPAssessmentTaskType.LOGBOOK,
        "Project Logbook",
        "Periodic record of project progress, meetings, tasks, and supervisor feedback.",
        Decimal("5"),
    ),
    (
        FYPAssessmentTaskType.SUPERVISOR_ASSESSMENT,
        "Supervisor Assessment",
        "Continuous supervisor evaluation of project progress, contribution, professionalism, and deliverables.",
        Decimal("40"),
    ),
    (
        FYPAssessmentTaskType.INTERIM_PRESENTATION,
        "Interim Presentation",
        "Mid-project presentation to review progress, scope, methodology, and initial outcomes.",
        Decimal("10"),
    ),
    (
        FYPAssessmentTaskType.FINAL_PRESENTATION_POSTER,
        "Final Presentation / Poster",
        "Final presentation and poster review of completed project outcomes and demonstration.",
        Decimal("30"),
    ),
    (
        FYPAssessmentTaskType.REPORT_REVIEW,
        "Report Review",
        "Review of the final written report against structure, technical quality, and completion expectations.",
        Decimal("15"),
    ),
]

STARTER_TASK_DEFAULTS_BY_TYPE: dict[str, dict[str, object]] = {
    task_type: {"title": title, "description": description, "weight": weight}
    for task_type, title, description, weight in DEFAULT_ASSESSMENT_TASK_ITEMS
}

STATUS_GUIDANCE = {
    FYPAssessmentTaskPlanStatus.DRAFT: (
        "In preparation by the Unit Project Coordinator."
    ),
    FYPAssessmentTaskPlanStatus.SUBMITTED: (
        "Awaiting confirmation. The Unit Project Coordinator can edit, then confirm and apply the plan."
    ),
    FYPAssessmentTaskPlanStatus.APPROVED: (
        "This assessment plan is active for the specialization workspaces."
    ),
    FYPAssessmentTaskPlanStatus.RETURNED: (
        "Returned for revision."
    ),
}


def assessment_plan_is_active(plan: FYPAssessmentTaskPlan | None) -> bool:
    return plan is not None and plan.status == FYPAssessmentTaskPlanStatus.APPROVED


def assessment_plan_is_upc_editable(plan: FYPAssessmentTaskPlan | None) -> bool:
    return plan is not None and plan.status in _UPC_EDITABLE_STATUSES


def assessment_plan_is_confirmable(plan: FYPAssessmentTaskPlan | None) -> bool:
    return plan is not None and plan.status in _CONFIRMABLE_STATUSES


def assessment_plan_status_label(plan: FYPAssessmentTaskPlan | None) -> str:
    if plan is None:
        return "Not prepared"
    return _STAFF_STATUS_LABELS.get(plan.status, plan.get_status_display())


def _audit_payload_for_plan(plan: FYPAssessmentTaskPlan, *, actor) -> dict:
    template = plan.template
    return {
        "plan_id": plan.pk,
        "template_id": template.pk if template else None,
        "cycle_id": template.unit_cycle_id if template else None,
        "specialization": template.specialization if template else "",
        "actor_id": actor.pk if actor else None,
        "item_count": plan.items.count(),
        "total_weight": (
            str(total_plan_weight(plan)) if total_plan_weight(plan) is not None else None
        ),
    }


def get_assessment_plan_for_template(template: FYPTemplate) -> FYPAssessmentTaskPlan | None:
    if not template.pk:
        return None
    return FYPAssessmentTaskPlan.objects.filter(template_id=template.pk).first()


def _seed_default_items(plan: FYPAssessmentTaskPlan) -> None:
    if plan.items.exists():
        return
    for idx, (task_type, title, description, weight) in enumerate(DEFAULT_ASSESSMENT_TASK_ITEMS):
        FYPAssessmentTaskPlanItem.objects.create(
            plan=plan,
            task_type=task_type,
            title=title,
            description=description,
            weight=weight,
            sort_order=idx,
            is_required=True,
        )


def populate_missing_starter_task_defaults(plan: FYPAssessmentTaskPlan) -> bool:
    """Fill blank starter descriptions/weights on draft or returned plans only."""
    if plan.status not in (
        FYPAssessmentTaskPlanStatus.DRAFT,
        FYPAssessmentTaskPlanStatus.RETURNED,
    ):
        return False
    updated = False
    for item in plan.items.all():
        defaults = STARTER_TASK_DEFAULTS_BY_TYPE.get(item.task_type)
        if not defaults:
            continue
        update_fields: list[str] = []
        if not (item.description or "").strip():
            item.description = str(defaults["description"])
            update_fields.append("description")
        if item.weight is None:
            item.weight = defaults["weight"]  # type: ignore[assignment]
            update_fields.append("weight")
        if update_fields:
            item.save(update_fields=update_fields)
            updated = True
    return updated


def refresh_assessment_plan_for_display(plan: FYPAssessmentTaskPlan | None) -> None:
    if plan is not None:
        populate_missing_starter_task_defaults(plan)


def ensure_assessment_plan_draft(*, template: FYPTemplate, user) -> FYPAssessmentTaskPlan:
    if not perm.user_may_edit_assessment_plan(user, template):
        raise ValueError("You cannot edit the assessment task plan for this specialization.")
    plan = get_assessment_plan_for_template(template)
    if plan is None:
        plan = FYPAssessmentTaskPlan.objects.create(
            template=template,
            unit_cycle=template.unit_cycle,
            status=FYPAssessmentTaskPlanStatus.DRAFT,
            prepared_by=user,
        )
        _seed_default_items(plan)
        log_fyp(
            user,
            "FYP_ASSESSMENT_PLAN_CREATED",
            "FYPAssessmentTaskPlan",
            plan.pk,
            after={"template_id": template.pk},
        )
        return plan
    if plan.status not in _UPC_EDITABLE_STATUSES:
        raise ValueError("The assessment task plan cannot be edited in its current status.")
    populate_missing_starter_task_defaults(plan)
    return plan


def add_assessment_plan_item(
    *,
    plan: FYPAssessmentTaskPlan,
    user,
    task_type: str,
    title: str,
    description: str = "",
    weight: str | Decimal | None = None,
    due_date=None,
    is_required: bool = True,
) -> FYPAssessmentTaskPlanItem:
    template = plan.template
    if not perm.user_may_edit_assessment_plan(user, template):
        raise ValueError("You cannot edit the assessment task plan.")
    if plan.status not in _UPC_EDITABLE_STATUSES:
        raise ValueError("Items can only be edited before the plan is confirmed.")
    title = (title or "").strip()
    if not title:
        raise ValueError("Task title is required.")
    parsed_weight = _parse_weight(weight)
    sort_order = plan.items.count()
    item = FYPAssessmentTaskPlanItem.objects.create(
        plan=plan,
        task_type=task_type or FYPAssessmentTaskType.OTHER,
        title=title,
        description=(description or "").strip(),
        weight=parsed_weight,
        due_date=due_date,
        is_required=is_required,
        sort_order=sort_order,
    )
    log_fyp(
        user,
        "FYP_ASSESSMENT_PLAN_UPDATED",
        "FYPAssessmentTaskPlan",
        plan.pk,
        after={"item_id": item.pk, "operation": "add"},
    )
    return item


def update_assessment_plan_item(
    *,
    item: FYPAssessmentTaskPlanItem,
    user,
    task_type: str | None = None,
    title: str | None = None,
    description: str | None = None,
    weight: str | Decimal | None = None,
    due_date=None,
    is_required: bool | None = None,
) -> FYPAssessmentTaskPlanItem:
    plan = item.plan
    template = plan.template
    if not perm.user_may_edit_assessment_plan(user, template):
        raise ValueError("You cannot edit the assessment task plan.")
    if plan.status not in _UPC_EDITABLE_STATUSES:
        raise ValueError("Items can only be edited before the plan is confirmed.")
    if task_type is not None:
        item.task_type = task_type
    if title is not None:
        cleaned = (title or "").strip()
        if not cleaned:
            raise ValueError("Task title is required.")
        item.title = cleaned
    if description is not None:
        item.description = (description or "").strip()
    if weight is not None or weight == "":
        item.weight = _parse_weight(weight)
    if due_date is not None or due_date == "":
        item.due_date = due_date or None
    if is_required is not None:
        item.is_required = is_required
    item.save()
    log_fyp(
        user,
        "FYP_ASSESSMENT_PLAN_UPDATED",
        "FYPAssessmentTaskPlan",
        plan.pk,
        after={"item_id": item.pk, "operation": "update"},
    )
    return item


def remove_assessment_plan_item(*, item: FYPAssessmentTaskPlanItem, user) -> None:
    plan = item.plan
    template = plan.template
    if not perm.user_may_edit_assessment_plan(user, template):
        raise ValueError("You cannot edit the assessment task plan.")
    if plan.status not in _UPC_EDITABLE_STATUSES:
        raise ValueError("Items can only be edited before the plan is confirmed.")
    item_pk = item.pk
    item.delete()
    log_fyp(
        user,
        "FYP_ASSESSMENT_PLAN_UPDATED",
        "FYPAssessmentTaskPlan",
        plan.pk,
        after={"item_id": item_pk, "operation": "remove"},
    )


def submit_assessment_plan(*, plan: FYPAssessmentTaskPlan, user) -> FYPAssessmentTaskPlan:
    template = plan.template
    if not perm.user_may_submit_assessment_plan(user, template):
        raise ValueError("You cannot submit this assessment task plan.")
    if plan.status not in (
        FYPAssessmentTaskPlanStatus.DRAFT,
        FYPAssessmentTaskPlanStatus.RETURNED,
    ):
        raise ValueError("Only draft or returned plans can be submitted.")
    readiness = build_plan_readiness(plan)
    if not readiness["is_ready"]:
        issues = "; ".join(readiness["issues"])
        raise ValueError(f"The assessment task plan is not ready for submission: {issues}")
    now = timezone.now()
    plan.status = FYPAssessmentTaskPlanStatus.SUBMITTED
    plan.submitted_by = user
    plan.submitted_at = now
    plan.return_remarks = ""
    plan.returned_by = None
    plan.returned_at = None
    plan.save(
        update_fields=[
            "status",
            "submitted_by",
            "submitted_at",
            "return_remarks",
            "returned_by",
            "returned_at",
            "updated_at",
        ]
    )
    log_fyp(
        user,
        "FYP_ASSESSMENT_PLAN_SUBMITTED",
        "FYPAssessmentTaskPlan",
        plan.pk,
        after={"template_id": template.pk},
    )
    return plan


def confirm_assessment_plan(*, plan: FYPAssessmentTaskPlan, user) -> FYPAssessmentTaskPlan:
    template = plan.template
    if not perm.user_may_confirm_assessment_plan(user, template):
        raise ValueError("You cannot confirm this assessment task plan.")
    if plan.status not in _CONFIRMABLE_STATUSES:
        raise ValueError("This assessment task plan cannot be confirmed in its current status.")
    readiness = build_plan_readiness(plan)
    if not readiness["is_ready"]:
        issues = "; ".join(readiness["issues"])
        raise ValueError(f"The assessment task plan is not ready to confirm: {issues}")
    now = timezone.now()
    plan.status = FYPAssessmentTaskPlanStatus.APPROVED
    plan.approved_by = user
    plan.approved_at = now
    plan.return_remarks = ""
    plan.returned_by = None
    plan.returned_at = None
    plan.save(
        update_fields=[
            "status",
            "approved_by",
            "approved_at",
            "return_remarks",
            "returned_by",
            "returned_at",
            "updated_at",
        ]
    )
    complete_assessment_plan_review_tasks_for_template(template)
    log_fyp(
        user,
        "FYP_ASSESSMENT_PLAN_CONFIRMED",
        "FYPAssessmentTaskPlan",
        plan.pk,
        after=_audit_payload_for_plan(plan, actor=user),
    )
    return plan


def approve_assessment_plan(*, plan: FYPAssessmentTaskPlan, user) -> FYPAssessmentTaskPlan:
    template = plan.template
    if not perm.user_may_review_assessment_plan_as_hou(user, template):
        raise ValueError("You cannot approve this assessment task plan.")
    if plan.status != FYPAssessmentTaskPlanStatus.SUBMITTED:
        raise ValueError("Only submitted plans can be approved.")
    now = timezone.now()
    plan.status = FYPAssessmentTaskPlanStatus.APPROVED
    plan.approved_by = user
    plan.approved_at = now
    plan.save(update_fields=["status", "approved_by", "approved_at", "updated_at"])
    complete_assessment_plan_review_tasks_for_template(template)
    log_fyp(
        user,
        "FYP_ASSESSMENT_PLAN_APPROVED",
        "FYPAssessmentTaskPlan",
        plan.pk,
        after={"template_id": template.pk},
    )
    return plan


def return_assessment_plan(
    *, plan: FYPAssessmentTaskPlan, user, remarks: str
) -> FYPAssessmentTaskPlan:
    template = plan.template
    if not perm.user_may_review_assessment_plan_as_hou(user, template):
        raise ValueError("You cannot return this assessment task plan.")
    if plan.status != FYPAssessmentTaskPlanStatus.SUBMITTED:
        raise ValueError("Only submitted plans can be returned.")
    now = timezone.now()
    plan.status = FYPAssessmentTaskPlanStatus.RETURNED
    plan.returned_by = user
    plan.returned_at = now
    plan.return_remarks = (remarks or "").strip()[:8000]
    plan.save(
        update_fields=["status", "returned_by", "returned_at", "return_remarks", "updated_at"]
    )
    complete_assessment_plan_review_tasks_for_template(template)
    log_fyp(
        user,
        "FYP_ASSESSMENT_PLAN_RETURNED",
        "FYPAssessmentTaskPlan",
        plan.pk,
        after={"template_id": template.pk},
    )
    return plan


def build_plan_readiness(plan: FYPAssessmentTaskPlan | None) -> dict:
    if plan is None:
        return {
            "is_ready": False,
            "label": "Incomplete",
            "summary": "Plan readiness: Incomplete",
            "issues": ["Create an assessment task plan for this specialization."],
            "total_weight": None,
        }
    issues: list[str] = []
    items = list(plan.items.order_by("sort_order", "pk"))
    missing_titles: list[str] = []
    missing_descriptions: list[str] = []
    missing_due_dates: list[str] = []
    missing_weights: list[str] = []
    if not items:
        issues.append("Add at least one assessment task.")
    for item in items:
        title = (item.title or "").strip() or f"Task #{item.pk}"
        if not (item.title or "").strip():
            missing_titles.append(title)
        if not (item.description or "").strip():
            missing_descriptions.append(title)
        if item.due_date is None:
            missing_due_dates.append(title)
        if item.weight is None:
            missing_weights.append(title)
    if missing_titles:
        issues.append(
            f"Titles are required for {len(missing_titles)} task(s): "
            f"{', '.join(missing_titles)}."
        )
    if missing_descriptions:
        issues.append(
            f"Descriptions are required for {len(missing_descriptions)} task(s): "
            f"{', '.join(missing_descriptions)}."
        )
    if missing_due_dates:
        if len(missing_due_dates) == 1:
            issues.append(f"Due date is required for 1 task: {missing_due_dates[0]}.")
        else:
            issues.append(
                f"Due dates are required for {len(missing_due_dates)} tasks: "
                f"{', '.join(missing_due_dates)}."
            )
    if missing_weights:
        if len(missing_weights) == 1:
            issues.append(f"Weight is required for 1 task: {missing_weights[0]}.")
        else:
            issues.append(
                f"Weights are required for {len(missing_weights)} tasks: "
                f"{', '.join(missing_weights)}."
            )
    total = total_plan_weight(plan) if items else None
    if items and not missing_weights:
        if total is None:
            issues.append("Total weight must equal 100%.")
        elif total != Decimal("100"):
            issues.append(
                f"Total weight must equal 100%. Current total: {format_plan_weight_total(total)}%."
            )
    is_ready = not issues
    return {
        "is_ready": is_ready,
        "label": "Ready to confirm" if is_ready else "Incomplete",
        "summary": (
            "Plan readiness: Ready to confirm"
            if is_ready
            else "Plan readiness: Incomplete"
        ),
        "issues": issues,
        "total_weight": total,
    }


def assessment_plan_status_guidance(plan: FYPAssessmentTaskPlan | None) -> str:
    if plan is None:
        return "No assessment task plan has been prepared for this specialization yet."
    return STATUS_GUIDANCE.get(plan.status, "")


def total_plan_weight(plan: FYPAssessmentTaskPlan) -> Decimal | None:
    weights = [item.weight for item in plan.items.all() if item.weight is not None]
    if not weights:
        return None
    return sum(weights, Decimal("0"))


def format_plan_weight_total(total: Decimal) -> str:
    quantized = total.quantize(Decimal("0.01"))
    if quantized == quantized.to_integral():
        return str(int(quantized))
    return str(quantized.normalize())


def weight_warning(plan: FYPAssessmentTaskPlan) -> str | None:
    """Deprecated for staff UI — use build_plan_readiness instead."""
    readiness = build_plan_readiness(plan)
    if readiness["is_ready"]:
        return None
    for issue in readiness["issues"]:
        if "Total weight" in issue:
            return issue
    return None


def _parse_weight(value) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("Weight must be a number.") from None
    if parsed < 0 or parsed > 100:
        raise ValueError("Weight must be between 0 and 100.")
    return parsed
