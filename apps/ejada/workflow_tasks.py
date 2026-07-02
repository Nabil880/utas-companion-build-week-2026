"""Ejada workflow/task integration (Phase 1D)."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.utils import timezone

from apps.ejada.models import EjadaCycle, EjadaStaffPlan
from apps.workflows.models import Task, WorkflowInstance

WORKFLOW_TYPE_EJADA = "EJADA"
TASK_TYPE_EJADA_STAFF_CONFIRM = "EJADA_STAFF_CONFIRM"
TASK_TITLE_EJADA_STAFF_CONFIRM = "Confirm Ejada objectives"
TASK_DESCRIPTION_EJADA_STAFF_CONFIRM = (
    "Review your cycle objectives and confirm your selected optional activities."
)
TASK_TYPE_EJADA_KR_REVIEW = "EJADA_KR_REVIEW"
TASK_TITLE_EJADA_KR_REVIEW = "Review Ejada evidence"
TASK_DESCRIPTION_EJADA_KR_REVIEW = (
    "Review submitted evidence and record an assessment."
)
TASK_TYPE_EJADA_HOU_STAFF_APPROVAL = "EJADA_HOU_STAFF_APPROVAL"
TASK_TITLE_EJADA_HOU_STAFF_APPROVAL = "Review Ejada staff assessment"
TASK_DESCRIPTION_EJADA_HOU_STAFF_APPROVAL = (
    "Review completed key result assessments and prepare the staff plan for final approval."
)


def ensure_ejada_cycle_workflow(*, cycle: EjadaCycle, actor: AbstractBaseUser) -> WorkflowInstance:
    if cycle.workflow_id:
        return cycle.workflow
    wf = WorkflowInstance.objects.create(
        workflow_type=WORKFLOW_TYPE_EJADA,
        status="IN_PROGRESS",
        context={
            "ejada_cycle_id": cycle.pk,
            "unit": cycle.unit,
            "branch": cycle.branch,
            "academic_year": cycle.academic_year,
            "semester": cycle.semester,
            "term_code": cycle.term_code,
        },
        created_by=actor,
    )
    cycle.workflow = wf
    cycle.save(update_fields=["workflow", "updated_at"])
    return wf


def _plan_has_open_confirmation_task(plan: EjadaStaffPlan) -> bool:
    if not plan.confirmation_task_id:
        return False
    return plan.confirmation_task.status in ("TODO", "DOING")


def create_confirmation_task_for_plan(
    *,
    plan: EjadaStaffPlan,
    workflow: WorkflowInstance,
) -> Task | None:
    if plan.cycle.status in (EjadaCycle.STATUS_APPROVED_LOCKED, EjadaCycle.STATUS_ARCHIVED):
        return None
    if plan.status == EjadaStaffPlan.STATUS_CONFIRMED:
        return None
    if _plan_has_open_confirmation_task(plan):
        return plan.confirmation_task

    assignee = getattr(plan.staff_profile, "user", None)
    if not assignee:
        return None

    existing = (
        Task.objects.filter(
            workflow=workflow,
            task_type=TASK_TYPE_EJADA_STAFF_CONFIRM,
            assigned_to=assignee,
            status__in=("TODO", "DOING"),
        )
        .order_by("-created_at")
        .first()
    )
    if existing and (existing.payload or {}).get("staff_plan_id") == plan.pk:
        if plan.confirmation_task_id != existing.pk:
            plan.confirmation_task = existing
            plan.save(update_fields=["confirmation_task", "updated_at"])
        return existing

    task = Task.objects.create(
        workflow=workflow,
        task_type=TASK_TYPE_EJADA_STAFF_CONFIRM,
        title=TASK_TITLE_EJADA_STAFF_CONFIRM,
        status="TODO",
        assigned_to=assignee,
        payload={
            "ejada_cycle_id": plan.cycle_id,
            "staff_plan_id": plan.pk,
            "description": TASK_DESCRIPTION_EJADA_STAFF_CONFIRM,
        },
    )
    plan.confirmation_task = task
    plan.save(update_fields=["confirmation_task", "updated_at"])
    return task


def complete_confirmation_task(*, plan: EjadaStaffPlan) -> None:
    task = plan.confirmation_task
    if not task:
        task = (
            Task.objects.filter(
                task_type=TASK_TYPE_EJADA_STAFF_CONFIRM,
                payload__staff_plan_id=plan.pk,
            )
            .order_by("-created_at")
            .first()
        )
    if not task or task.status == "DONE":
        return
    now = timezone.now()
    task.status = "DONE"
    task.completed_at = now
    task.save(update_fields=["status", "completed_at", "updated_at"])


def _kr_has_open_review_task(kr) -> bool:
    if not kr.review_task_id:
        return False
    return kr.review_task.status in ("TODO", "DOING")


def create_review_task_for_kr(*, kr, workflow: WorkflowInstance | None) -> Task | None:
    from apps.ejada.models import EjadaKeyResult

    plan = kr.objective.staff_plan
    if plan.cycle.status in (EjadaCycle.STATUS_APPROVED_LOCKED, EjadaCycle.STATUS_ARCHIVED):
        return None
    if kr.status not in (
        EjadaKeyResult.STATUS_SUBMITTED,
        EjadaKeyResult.STATUS_AWAITING_REVIEWER_REVISION,
    ):
        return None
    if not kr.reviewer_user_id:
        return None
    if _kr_has_open_review_task(kr):
        return kr.review_task

    plan = kr.objective.staff_plan
    if workflow is None:
        workflow = plan.cycle.workflow
    if workflow is None:
        return None

    existing = (
        Task.objects.filter(
            workflow=workflow,
            task_type=TASK_TYPE_EJADA_KR_REVIEW,
            assigned_to_id=kr.reviewer_user_id,
            status__in=("TODO", "DOING"),
        )
        .order_by("-created_at")
        .first()
    )
    if existing and (existing.payload or {}).get("key_result_id") == kr.pk:
        if kr.review_task_id != existing.pk:
            kr.review_task = existing
            kr.save(update_fields=["review_task"])
        return existing

    task = Task.objects.create(
        workflow=workflow,
        task_type=TASK_TYPE_EJADA_KR_REVIEW,
        title=TASK_TITLE_EJADA_KR_REVIEW,
        status="TODO",
        assigned_to_id=kr.reviewer_user_id,
        payload={
            "ejada_cycle_id": plan.cycle_id,
            "staff_plan_id": plan.pk,
            "key_result_id": kr.pk,
            "description": TASK_DESCRIPTION_EJADA_KR_REVIEW,
        },
    )
    kr.review_task = task
    kr.save(update_fields=["review_task"])
    return task


def complete_review_task_for_kr(*, kr) -> None:
    task = kr.review_task
    if not task:
        task = (
            Task.objects.filter(
                task_type=TASK_TYPE_EJADA_KR_REVIEW,
                payload__key_result_id=kr.pk,
            )
            .order_by("-created_at")
            .first()
        )
    if not task or task.status == "DONE":
        return
    now = timezone.now()
    task.status = "DONE"
    task.completed_at = now
    task.save(update_fields=["status", "completed_at", "updated_at"])


def reject_review_task_for_kr(*, kr) -> None:
    task = kr.review_task
    if not task:
        task = (
            Task.objects.filter(
                task_type=TASK_TYPE_EJADA_KR_REVIEW,
                payload__key_result_id=kr.pk,
                status__in=("TODO", "DOING"),
            )
            .order_by("-created_at")
            .first()
        )
    if not task:
        return
    now = timezone.now()
    task.status = "REJECTED"
    task.completed_at = now
    task.save(update_fields=["status", "completed_at", "updated_at"])


def resolve_hou_approval_assignee(cycle: EjadaCycle):
    from apps.accounts.models import Role, StaffProfile
    from apps.ejada.scope import profile_matches_cycle_scope

    cycle_branch = (cycle.branch or "").strip()
    if not cycle_branch:
        return None
    role = Role.objects.filter(key="HOU").first()
    if not role:
        return None
    candidates = []
    for profile in StaffProfile.objects.filter(role=role, user__is_active=True, branch=cycle_branch).select_related(
        "user"
    ):
        if profile_matches_cycle_scope(profile, cycle):
            candidates.append(profile.user)
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    creator = cycle.created_by
    if creator and creator.pk in {user.pk for user in candidates}:
        return creator
    return None


def _plan_has_open_hou_approval_task(plan: EjadaStaffPlan) -> bool:
    if not plan.hou_approval_task_id:
        return False
    return plan.hou_approval_task.status in ("TODO", "DOING")


def create_hou_approval_task_for_plan(
    *,
    plan: EjadaStaffPlan,
    workflow: WorkflowInstance | None,
) -> Task | None:
    if plan.cycle.status in (EjadaCycle.STATUS_APPROVED_LOCKED, EjadaCycle.STATUS_ARCHIVED):
        return None
    if plan.status != EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL:
        return None
    if _plan_has_open_hou_approval_task(plan):
        return plan.hou_approval_task

    assignee = resolve_hou_approval_assignee(plan.cycle)
    if not assignee:
        return None

    if workflow is None:
        workflow = plan.cycle.workflow
    if workflow is None:
        return None

    existing = (
        Task.objects.filter(
            workflow=workflow,
            task_type=TASK_TYPE_EJADA_HOU_STAFF_APPROVAL,
            assigned_to=assignee,
            status__in=("TODO", "DOING"),
        )
        .order_by("-created_at")
        .first()
    )
    if existing and (existing.payload or {}).get("staff_plan_id") == plan.pk:
        if plan.hou_approval_task_id != existing.pk:
            plan.hou_approval_task = existing
            plan.save(update_fields=["hou_approval_task", "updated_at"])
        return existing

    task = Task.objects.create(
        workflow=workflow,
        task_type=TASK_TYPE_EJADA_HOU_STAFF_APPROVAL,
        title=TASK_TITLE_EJADA_HOU_STAFF_APPROVAL,
        status="TODO",
        assigned_to=assignee,
        payload={
            "ejada_cycle_id": plan.cycle_id,
            "staff_plan_id": plan.pk,
            "description": TASK_DESCRIPTION_EJADA_HOU_STAFF_APPROVAL,
        },
    )
    plan.hou_approval_task = task
    plan.save(update_fields=["hou_approval_task", "updated_at"])
    return task


def complete_hou_approval_task_for_plan(*, plan: EjadaStaffPlan) -> None:
    task = plan.hou_approval_task
    if not task:
        task = (
            Task.objects.filter(
                task_type=TASK_TYPE_EJADA_HOU_STAFF_APPROVAL,
                payload__staff_plan_id=plan.pk,
            )
            .order_by("-created_at")
            .first()
        )
    if not task or task.status == "DONE":
        return
    now = timezone.now()
    task.status = "DONE"
    task.completed_at = now
    task.save(update_fields=["status", "completed_at", "updated_at"])


def reject_hou_approval_task_for_plan(*, plan: EjadaStaffPlan) -> None:
    task = plan.hou_approval_task
    if not task:
        task = (
            Task.objects.filter(
                task_type=TASK_TYPE_EJADA_HOU_STAFF_APPROVAL,
                payload__staff_plan_id=plan.pk,
                status__in=("TODO", "DOING"),
            )
            .order_by("-created_at")
            .first()
        )
    if not task:
        return
    now = timezone.now()
    task.status = "REJECTED"
    task.completed_at = now
    task.save(update_fields=["status", "completed_at", "updated_at"])
