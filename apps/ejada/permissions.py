from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser

from apps.accounts.models import StaffProfile
from apps.accounts.role_resolution import user_effective_role_in

from .models import EjadaCycle, EjadaKeyResult, EjadaStaffPlan
from .scope import profile_has_ejada_branch, profile_matches_cycle_scope


def cycle_is_mutable(cycle: EjadaCycle) -> bool:
    return cycle.status not in (
        EjadaCycle.STATUS_APPROVED_LOCKED,
        EjadaCycle.STATUS_ARCHIVED,
    )


def cycle_is_locked_or_archived(cycle: EjadaCycle) -> bool:
    return not cycle_is_mutable(cycle)


def _profile(user: AbstractBaseUser | None) -> StaffProfile | None:
    if not user or not getattr(user, "is_authenticated", False):
        return None
    return getattr(user, "staff_profile", None)


def user_may_manage_ejada_cycles(user: AbstractBaseUser | None) -> bool:
    """
    HoU/superuser with a set branch may open Ejada cycle management (Phase 2A).
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    profile = _profile(user)
    if not profile or not user_effective_role_in(user, "HOU"):
        return False
    return profile_has_ejada_branch(profile)


def user_may_view_ejada_cycle(user: AbstractBaseUser | None, cycle: EjadaCycle) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    profile = _profile(user)
    if not profile:
        return False
    if user_may_manage_ejada_cycles(user) and profile_matches_cycle_scope(profile, cycle):
        return True
    return False


def user_may_issue_ejada_objectives(user: AbstractBaseUser | None, cycle: EjadaCycle) -> bool:
    """Show the Issue objectives action on a draft cycle without existing staff plans."""
    if not user_may_manage_ejada_cycles(user):
        return False
    if not user_may_view_ejada_cycle(user, cycle):
        return False
    if not cycle_is_mutable(cycle):
        return False
    from apps.ejada.services.plan_services import cycle_can_issue_objectives

    return cycle_can_issue_objectives(cycle)


def user_may_post_issue_ejada_objectives(user: AbstractBaseUser | None, cycle: EjadaCycle) -> bool:
    """Allow HoU/superuser POST handling, including idempotent repeat requests."""
    if not cycle_is_mutable(cycle):
        return False
    return user_may_manage_ejada_cycles(user) and user_may_view_ejada_cycle(user, cycle)


def user_owns_staff_plan(user: AbstractBaseUser | None, plan: EjadaStaffPlan) -> bool:
    profile = _profile(user)
    return bool(profile and plan.staff_profile_id == profile.pk)


def user_may_view_staff_plan(user: AbstractBaseUser | None, plan: EjadaStaffPlan) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    profile = _profile(user)
    if not profile:
        return False
    if user_owns_staff_plan(user, plan):
        return profile_matches_cycle_scope(profile, plan.cycle)
    return user_may_manage_ejada_cycles(user) and user_may_view_ejada_cycle(user, plan.cycle)


def user_may_confirm_staff_plan(user: AbstractBaseUser | None, plan: EjadaStaffPlan) -> bool:
    if not cycle_is_mutable(plan.cycle):
        return False
    if not user_owns_staff_plan(user, plan):
        return False
    if not profile_matches_cycle_scope(_profile(user), plan.cycle):
        return False
    if plan.status == EjadaStaffPlan.STATUS_AWAITING_STAFF_CONFIRMATION:
        return True
    if plan.status == EjadaStaffPlan.STATUS_RETURNED and not plan.confirmed_at:
        return True
    return False


def user_has_ejada_staff_plans(user: AbstractBaseUser | None) -> bool:
    profile = _profile(user)
    if not profile or not profile_has_ejada_branch(profile):
        return False
    for plan in EjadaStaffPlan.objects.filter(staff_profile=profile).select_related("cycle"):
        if profile_matches_cycle_scope(profile, plan.cycle):
            return True
    return False


def user_may_manage_plan_evidence(user: AbstractBaseUser | None, plan: EjadaStaffPlan) -> bool:
    if not cycle_is_mutable(plan.cycle):
        return False
    if not user_owns_staff_plan(user, plan):
        return False
    if not profile_matches_cycle_scope(_profile(user), plan.cycle):
        return False
    if plan.status == EjadaStaffPlan.STATUS_APPROVED:
        return False
    return plan.status in (
        EjadaStaffPlan.STATUS_CONFIRMED,
        EjadaStaffPlan.STATUS_EVIDENCE_NEEDED,
        EjadaStaffPlan.STATUS_UNDER_REVIEW,
        EjadaStaffPlan.STATUS_RETURNED,
    )


def user_may_upload_kr_evidence(user: AbstractBaseUser | None, kr: EjadaKeyResult) -> bool:
    from apps.ejada.services import evidence_services

    plan = kr.objective.staff_plan
    if not user_may_manage_plan_evidence(user, plan):
        return False
    if not evidence_services.kr_is_included_for_staff(kr):
        return False
    if not evidence_services.kr_allows_staff_evidence(kr):
        return False
    return evidence_services.kr_can_be_submitted(kr)


def user_may_submit_kr_for_review(user: AbstractBaseUser | None, kr: EjadaKeyResult) -> bool:
    from apps.ejada.services import evidence_services

    plan = kr.objective.staff_plan
    if not user_may_manage_plan_evidence(user, plan):
        return False
    if not evidence_services.kr_is_included_for_staff(kr):
        return False
    if not evidence_services.kr_allows_staff_evidence(kr):
        return False
    return evidence_services.kr_can_be_submitted(kr)


def user_may_view_kr_as_reviewer(user: AbstractBaseUser | None, kr: EjadaKeyResult) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if kr.reviewer_user_id != user.id:
        return False
    profile = _profile(user)
    return bool(profile and profile_matches_cycle_scope(profile, kr.objective.staff_plan.cycle))


def user_may_view_reviewer_staff_plan(user: AbstractBaseUser | None, plan: EjadaStaffPlan) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    from apps.ejada.services.review_services import REVIEWER_ASSIGNED_STATUSES

    if user.is_superuser:
        return EjadaKeyResult.objects.filter(
            objective__staff_plan=plan,
            status__in=REVIEWER_ASSIGNED_STATUSES,
        ).exists()
    profile = _profile(user)
    if not profile or not profile_has_ejada_branch(profile):
        return False
    if not profile_matches_cycle_scope(profile, plan.cycle):
        return False
    return EjadaKeyResult.objects.filter(
        objective__staff_plan=plan,
        reviewer_user=user,
        status__in=REVIEWER_ASSIGNED_STATUSES,
    ).exists()


def user_may_review_kr(user: AbstractBaseUser | None, kr: EjadaKeyResult) -> bool:
    if not cycle_is_mutable(kr.objective.staff_plan.cycle):
        return False
    return user_may_view_kr_as_reviewer(user, kr) and kr.status in (
        EjadaKeyResult.STATUS_SUBMITTED,
        EjadaKeyResult.STATUS_AWAITING_REVIEWER_REVISION,
    )


def user_may_return_kr_to_reviewer(user: AbstractBaseUser | None, kr: EjadaKeyResult) -> bool:
    plan = kr.objective.staff_plan
    if not cycle_is_mutable(plan.cycle):
        return False
    if plan.status != EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL:
        return False
    if kr.status != EjadaKeyResult.STATUS_REVIEWED:
        return False
    return user_may_manage_ejada_cycles(user) and user_may_view_ejada_cycle(user, plan.cycle)


def user_may_assign_ejada_reviewer(user: AbstractBaseUser | None, kr: EjadaKeyResult) -> bool:
    plan = kr.objective.staff_plan
    if not cycle_is_mutable(plan.cycle):
        return False
    return user_may_manage_ejada_cycles(user) and user_may_view_ejada_cycle(user, plan.cycle)


def user_may_management_override_review(user: AbstractBaseUser | None, kr: EjadaKeyResult) -> bool:
    cycle = kr.objective.staff_plan.cycle
    if not cycle_is_mutable(cycle):
        return False
    return user_may_manage_ejada_cycles(user) and user_may_view_ejada_cycle(user, cycle)


def user_may_view_hou_staff_plan_review(user: AbstractBaseUser | None, plan: EjadaStaffPlan) -> bool:
    return user_may_manage_ejada_cycles(user) and user_may_view_ejada_cycle(user, plan.cycle)


def user_may_decide_hou_staff_plan(user: AbstractBaseUser | None, plan: EjadaStaffPlan) -> bool:
    if not cycle_is_mutable(plan.cycle):
        return False
    return user_may_view_hou_staff_plan_review(user, plan) and plan.status == EjadaStaffPlan.STATUS_AWAITING_HOU_APPROVAL


def user_may_lock_ejada_cycle(user: AbstractBaseUser | None, cycle: EjadaCycle) -> bool:
    if not user_may_manage_ejada_cycles(user) or not user_may_view_ejada_cycle(user, cycle):
        return False
    return cycle_is_mutable(cycle)


def user_may_archive_ejada_cycle(user: AbstractBaseUser | None, cycle: EjadaCycle) -> bool:
    if not user_may_manage_ejada_cycles(user) or not user_may_view_ejada_cycle(user, cycle):
        return False
    return cycle.status == EjadaCycle.STATUS_APPROVED_LOCKED


def user_has_ejada_reviewer_tasks(user: AbstractBaseUser | None) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    from apps.ejada.workflow_tasks import TASK_TYPE_EJADA_KR_REVIEW
    from apps.workflows.models import Task

    profile = _profile(user)
    if not profile or not profile_has_ejada_branch(profile):
        return False
    task_ids = Task.objects.filter(
        assigned_to=user,
        task_type=TASK_TYPE_EJADA_KR_REVIEW,
        status__in=("TODO", "DOING"),
    ).values_list("payload__key_result_id", flat=True)
    if not any(task_ids):
        return False
    from apps.ejada.models import EjadaKeyResult

    for kr in EjadaKeyResult.objects.filter(pk__in=[tid for tid in task_ids if tid]).select_related(
        "objective__staff_plan__cycle"
    ):
        if profile_matches_cycle_scope(profile, kr.objective.staff_plan.cycle):
            return True
    return False


def user_has_ejada_reviewer_work(user: AbstractBaseUser | None) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user_has_ejada_reviewer_tasks(user):
        return True
    from apps.ejada.services.review_services import reviewer_staff_plan_groups_for_user

    return bool(reviewer_staff_plan_groups_for_user(user))


def user_has_ejada_hou_approval_tasks(user: AbstractBaseUser | None) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    from apps.ejada.workflow_tasks import TASK_TYPE_EJADA_HOU_STAFF_APPROVAL
    from apps.workflows.models import Task

    profile = _profile(user)
    if not profile or not profile_has_ejada_branch(profile):
        return False
    plan_ids = Task.objects.filter(
        assigned_to=user,
        task_type=TASK_TYPE_EJADA_HOU_STAFF_APPROVAL,
        status__in=("TODO", "DOING"),
    ).values_list("payload__staff_plan_id", flat=True)
    if not any(plan_ids):
        return False
    for plan in EjadaStaffPlan.objects.filter(pk__in=[pid for pid in plan_ids if pid]).select_related("cycle"):
        if profile_matches_cycle_scope(profile, plan.cycle):
            return True
    return False
