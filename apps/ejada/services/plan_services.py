from __future__ import annotations

from dataclasses import dataclass, field

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import StaffProfile
from apps.ejada.audit import log_ejada
from apps.ejada.models import (
    EjadaCycle,
    EjadaKeyResult,
    EjadaKeyResultTemplate,
    EjadaObjective,
    EjadaObjectiveTemplate,
    EjadaRoleTemplate,
    EjadaStaffPlan,
)
from apps.ejada.role_mapping import resolve_role_template_key_for_profile
from apps.ejada.workflow_tasks import (
    create_confirmation_task_for_plan,
    ensure_ejada_cycle_workflow,
)

from apps.ejada.scope import (
    blank_branch_staff_for_cycle_unit,
    blank_unit_staff_for_cycle_unit,
    profile_matches_cycle_scope,
)


@dataclass
class SkippedStaff:
    staff_profile_id: int
    name: str
    designation: str
    reason: str


@dataclass
class IssueObjectivesResult:
    created_count: int = 0
    skipped: list[SkippedStaff] = field(default_factory=list)
    already_issued: bool = False
    tasks_created: int = 0
    tasks_skipped_no_user: list[SkippedStaff] = field(default_factory=list)


def staff_profile_matches_cycle(profile: StaffProfile, cycle: EjadaCycle) -> bool:
    """Strict branch + unit scope (Phase 2A)."""
    return profile_matches_cycle_scope(profile, cycle)


def staff_profiles_for_cycle(cycle: EjadaCycle):
    cycle_branch = (cycle.branch or "").strip()
    if not cycle_branch:
        return []
    qs = (
        StaffProfile.objects.filter(user__is_active=True, branch=cycle_branch)
        .select_related("user")
        .order_by("name")
    )
    return [profile for profile in qs if profile_matches_cycle_scope(profile, cycle)]


def cycle_can_issue_objectives(cycle: EjadaCycle) -> bool:
    if cycle.status in (EjadaCycle.STATUS_APPROVED_LOCKED, EjadaCycle.STATUS_ARCHIVED):
        return False
    if cycle.status != EjadaCycle.STATUS_DRAFT:
        return False
    return not cycle.staff_plans.exists()


def _clone_plan_from_template(*, plan: EjadaStaffPlan, role_template: EjadaRoleTemplate) -> None:
    objective_templates = (
        EjadaObjectiveTemplate.objects.filter(role_template=role_template, active=True)
        .prefetch_related("key_result_templates")
        .order_by("sort_order", "code")
    )
    for obj_tpl in objective_templates:
        objective = EjadaObjective.objects.create(
            staff_plan=plan,
            template=obj_tpl,
            title=obj_tpl.title,
            intended_weight=obj_tpl.intended_weight,
            selection_mode=obj_tpl.selection_mode,
            required_selected_weight=obj_tpl.required_selected_weight,
            sort_order=obj_tpl.sort_order,
        )
        kr_rows = []
        for kr_tpl in obj_tpl.key_result_templates.filter(active=True).order_by("sort_order", "code"):
            is_pool = kr_tpl.contributes_to_optional_pool
            kr_rows.append(
                EjadaKeyResult(
                    objective=objective,
                    template=kr_tpl,
                    code=kr_tpl.code,
                    title=kr_tpl.title,
                    weight=kr_tpl.weight,
                    evidence_mode=kr_tpl.evidence_mode,
                    reviewer_role_key=kr_tpl.reviewer_role_key,
                    is_optional=kr_tpl.is_optional,
                    contributes_to_optional_pool=is_pool,
                    selected_by_staff=not is_pool,
                    status=EjadaKeyResult.STATUS_NOT_STARTED,
                    sort_order=kr_tpl.sort_order,
                )
            )
        if kr_rows:
            EjadaKeyResult.objects.bulk_create(kr_rows)


@transaction.atomic
def issue_objectives_for_cycle(*, cycle: EjadaCycle, actor: AbstractBaseUser) -> IssueObjectivesResult:
    cycle = EjadaCycle.objects.select_for_update().get(pk=cycle.pk)
    result = IssueObjectivesResult()

    if cycle.status in (EjadaCycle.STATUS_APPROVED_LOCKED, EjadaCycle.STATUS_ARCHIVED):
        raise ValueError("This cycle is locked. Objectives cannot be issued.")

    if cycle.status != EjadaCycle.STATUS_DRAFT:
        result.already_issued = True
        return result

    if cycle.staff_plans.exists():
        result.already_issued = True
        return result

    role_templates = {
        tpl.key: tpl
        for tpl in EjadaRoleTemplate.objects.filter(active=True).prefetch_related(
            "objective_templates__key_result_templates"
        )
    }
    if not role_templates:
        raise ValueError(
            "No active Ejada role templates are configured. "
            "Run: docker compose exec web python manage.py seed_ejada_role_templates"
        )

    now = timezone.now()
    workflow = None
    for profile in blank_branch_staff_for_cycle_unit(cycle):
        result.skipped.append(
            SkippedStaff(
                staff_profile_id=profile.pk,
                name=profile.name,
                designation=profile.designation or "",
                reason="Branch is not set on staff profile.",
            )
        )
    for profile in blank_unit_staff_for_cycle_unit(cycle):
        result.skipped.append(
            SkippedStaff(
                staff_profile_id=profile.pk,
                name=profile.name,
                designation=profile.designation or "",
                reason="Unit is not set on staff profile.",
            )
        )
    for profile in staff_profiles_for_cycle(cycle):
        template_key = resolve_role_template_key_for_profile(profile)
        role_template = role_templates.get(template_key) if template_key else None
        if not role_template:
            result.skipped.append(
                SkippedStaff(
                    staff_profile_id=profile.pk,
                    name=profile.name,
                    designation=profile.designation or "",
                    reason="No role template mapping for this designation or role.",
                )
            )
            continue

        user = getattr(profile, "user", None)
        if not user or not user.is_active:
            result.skipped.append(
                SkippedStaff(
                    staff_profile_id=profile.pk,
                    name=profile.name,
                    designation=profile.designation or "",
                    reason="No linked active user account.",
                )
            )
            continue

        plan = EjadaStaffPlan.objects.create(
            cycle=cycle,
            staff_profile=profile,
            role_template=role_template,
            status=EjadaStaffPlan.STATUS_AWAITING_STAFF_CONFIRMATION,
            issued_at=now,
        )
        _clone_plan_from_template(plan=plan, role_template=role_template)
        result.created_count += 1

        if workflow is None:
            workflow = ensure_ejada_cycle_workflow(cycle=cycle, actor=actor)
        task = create_confirmation_task_for_plan(plan=plan, workflow=workflow)
        if task:
            result.tasks_created += 1
        elif not getattr(profile, "user_id", None):
            result.tasks_skipped_no_user.append(
                SkippedStaff(
                    staff_profile_id=profile.pk,
                    name=profile.name,
                    designation=profile.designation or "",
                    reason="No linked user account for confirmation task.",
                )
            )

    cycle.status = EjadaCycle.STATUS_STAFF_CONFIRMATION_IN_PROGRESS
    cycle.save(update_fields=["status", "updated_at"])

    log_ejada(
        actor,
        "EJADA_OBJECTIVES_ISSUED",
        "EjadaCycle",
        cycle.pk,
        before={"status": EjadaCycle.STATUS_DRAFT},
        after={
            "status": cycle.status,
            "staff_plans_created": result.created_count,
            "staff_skipped": len(result.skipped),
            "confirmation_tasks_created": result.tasks_created,
        },
    )
    return result
