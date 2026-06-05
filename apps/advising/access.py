from __future__ import annotations

from django.db.models import Q, QuerySet

from apps.accounts.models import StaffProfile
from apps.accounts.role_policy import user_may_manage_advising_policy, user_may_use_advising, user_may_view_advising_actions
from apps.accounts.role_resolution import user_effective_role_in
from apps.accounts.staff_org import resolve_unit_for_org_chart

from .models import AdvisingAction, AdvisingStudentProfile, ProjectionRun


def user_has_broad_advising_scope(user) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    return bool(user.is_superuser or user_may_view_advising_actions(user) or user_may_manage_advising_policy(user))


def students_for_user(user) -> QuerySet[AdvisingStudentProfile]:
    qs = AdvisingStudentProfile.objects.all()
    if user_has_broad_advising_scope(user):
        return qs
    return qs.filter(advisor=user)


def personal_students_for_user(user) -> QuerySet[AdvisingStudentProfile]:
    return AdvisingStudentProfile.objects.filter(advisor=user)


def can_view_student(user, student: AdvisingStudentProfile) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user_has_broad_advising_scope(user):
        return True
    return student.advisor_id == user.id


def actions_for_user(user) -> QuerySet[AdvisingAction]:
    qs = AdvisingAction.objects.all()
    if user_has_broad_advising_scope(user):
        return qs
    return qs.filter(Q(owner=user) | Q(student__advisor=user)).distinct()


def can_manage_action(user, action: AdvisingAction) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user_has_broad_advising_scope(user):
        return True
    return action.owner_id == user.id or action.student.advisor_id == user.id or action.created_by_id == user.id


def projection_runs_for_user(user) -> QuerySet[ProjectionRun]:
    qs = ProjectionRun.objects.all()
    if user_has_broad_advising_scope(user):
        return qs
    return qs.filter(advisor=user)


def user_may_generate_projection_run(user) -> bool:
    return user_may_use_advising(user)


def projection_advisor_unit(user) -> str:
    profile = StaffProfile.objects.filter(user=user).only("unit").first()
    return resolve_unit_for_org_chart((profile.unit or "").strip()) if profile else ""


def user_may_submit_projection_run(user) -> bool:
    """
    Standard advisor submitter for registrar-requested projection runs.
    Registrar / HoU / HoD style roles can view/manage requests but are not treated as normal submitters.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not user_may_use_advising(user):
        return False
    if user_effective_role_in(user, "REGISTRAR", "DEPT_REGISTRAR", "ADMIN", "HOU", "HOD", "CHIEF_T"):
        return False
    return StaffProfile.objects.filter(user=user).exists()
