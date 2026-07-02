from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.db.models import Q

from apps.accounts.models import Committee, CommitteeMembership, CommitteeDefinition, StaffProfile
from apps.accounts.role_policy import has_staff_profile
from apps.exams_invigilation.models import InvigilationAssignment, InvigilationCycle
from apps.exams_invigilation.scope import profile_matches_cycle_scope


ASSESSMENT_COMMITTEE_KEY = "ASSESSMENT_COMMITTEE"
FESC_COMMITTEE_KEY = "FINAL_EXAM_SUPERVISORY_COMMITTEE"


def _profile(user: AbstractBaseUser | None) -> StaffProfile | None:
    if not user or not getattr(user, "is_authenticated", False):
        return None
    return getattr(user, "staff_profile", None)


def _committee_membership_qs(user: AbstractBaseUser, definition_key: str, *, cycle: InvigilationCycle | None = None):
    qs = CommitteeMembership.objects.filter(
        staff_profile__user=user,
        committee__active=True,
        committee__definition__key=definition_key,
        committee__definition__active=True,
    )
    if cycle is not None:
        cycle_branch = (cycle.branch or "").strip()
        if cycle_branch:
            branch_q = Q(committee__branch__iexact=cycle_branch) | Q(committee__branch="")
        else:
            branch_q = Q(committee__branch="")
        qs = qs.filter(
            branch_q,
            Q(committee__unit=cycle.unit) | Q(committee__unit=""),
        )
    return qs


def user_is_assessment_committee_head(user: AbstractBaseUser | None, cycle: InvigilationCycle | None = None) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not has_staff_profile(user):
        return False
    return _committee_membership_qs(user, ASSESSMENT_COMMITTEE_KEY, cycle=cycle).filter(role="HEAD").exists()


def user_is_fesc_member(user: AbstractBaseUser | None, cycle: InvigilationCycle | None = None) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    if not has_staff_profile(user):
        return False
    return _committee_membership_qs(user, FESC_COMMITTEE_KEY, cycle=cycle).exists()


def user_may_manage_invigilation_cycles(user: AbstractBaseUser | None) -> bool:
    """Assessment Committee Head may open cycle management."""
    return user_is_assessment_committee_head(user)


def user_may_manage_cycle(user: AbstractBaseUser | None, cycle: InvigilationCycle) -> bool:
    if not user_is_assessment_committee_head(user, cycle=cycle):
        return False
    if user.is_superuser:
        return True
    profile = _profile(user)
    return bool(profile and profile_matches_cycle_scope(profile, cycle))


def cycle_is_mutable(cycle: InvigilationCycle) -> bool:
    return cycle.status not in {
        InvigilationCycle.STATUS_PUBLISHED,
        InvigilationCycle.STATUS_LOCKED,
        InvigilationCycle.STATUS_ARCHIVED,
    }


def cycle_is_discardable(cycle: InvigilationCycle) -> bool:
    return cycle.status in {
        InvigilationCycle.STATUS_DRAFT,
        InvigilationCycle.STATUS_UPLOADED,
        InvigilationCycle.STATUS_EXTRACTED,
        InvigilationCycle.STATUS_NEEDS_REVIEW,
    }


def user_may_view_cycle_management(user: AbstractBaseUser | None, cycle: InvigilationCycle) -> bool:
    return user_may_manage_cycle(user, cycle)


def user_may_view_published_cycle(user: AbstractBaseUser | None, cycle: InvigilationCycle) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not cycle.is_published:
        return user_may_manage_cycle(user, cycle)
    if user.is_superuser:
        return True
    profile = _profile(user)
    if not profile:
        return False
    if user_may_manage_cycle(user, cycle):
        return True
    if user_is_fesc_member(user, cycle=cycle) and profile_matches_cycle_scope(profile, cycle):
        return True
    if profile_matches_cycle_scope(profile, cycle) and has_staff_profile(user):
        return True
    return False


def user_may_access_module(user: AbstractBaseUser | None) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    return has_staff_profile(user)


def user_has_my_duties(user: AbstractBaseUser | None) -> bool:
    profile = _profile(user)
    if not profile:
        return False
    return InvigilationAssignment.objects.filter(
        staff_profile=profile,
        status=InvigilationAssignment.STATUS_ACTIVE,
        cycle__status__in=[
            InvigilationCycle.STATUS_PUBLISHED,
            InvigilationCycle.STATUS_LOCKED,
        ],
    ).exists()
