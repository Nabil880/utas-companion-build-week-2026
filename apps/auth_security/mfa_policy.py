"""
Mandatory MFA policy (AUTH-SEC-5).
Environment-driven rollout; defaults keep MFA optional.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Q

from .mfa_services import mfa_globally_enabled, record_mfa_event, user_has_mfa_enabled
from .models import AuthSecurityEvent, UserMFASetting

User = get_user_model()

SESSION_MFA_SETUP_REQUIRED = "auth_security_mfa_setup_required"

REASON_ALL_USERS = "Required for all users"
REASON_SUPERUSERS = "Required for superusers"
REASON_STAFF = "Required for staff accounts"


def _policy_all_users() -> bool:
    return bool(getattr(settings, "AUTH_SECURITY_MFA_REQUIRED_FOR_ALL_USERS", False))


def _policy_superusers() -> bool:
    return bool(getattr(settings, "AUTH_SECURITY_MFA_REQUIRED_FOR_SUPERUSERS", False))


def _policy_staff() -> bool:
    return bool(getattr(settings, "AUTH_SECURITY_MFA_REQUIRED_FOR_STAFF", False))


def _user_counts_as_staff(user) -> bool:
    if getattr(user, "is_staff", False):
        return True
    from apps.accounts.models import StaffProfile

    return StaffProfile.objects.filter(user=user).exists()


def mfa_required_for_user(user) -> bool:
    """True when security policy mandates MFA enrollment for this active user."""
    if not mfa_globally_enabled() or not user or not getattr(user, "is_active", True):
        return False
    if _policy_all_users():
        return True
    if _policy_superusers() and user.is_superuser:
        return True
    if _policy_staff() and _user_counts_as_staff(user):
        return True
    return False


def mfa_requirement_reason(user) -> str:
    if not mfa_required_for_user(user):
        return ""
    if _policy_all_users():
        return REASON_ALL_USERS
    reasons: list[str] = []
    if _policy_superusers() and user.is_superuser:
        reasons.append(REASON_SUPERUSERS)
    if _policy_staff() and _user_counts_as_staff(user):
        reasons.append(REASON_STAFF)
    return reasons[0] if reasons else REASON_ALL_USERS


def user_has_enabled_mfa(user) -> bool:
    return user_has_mfa_enabled(user)


def mfa_login_step_up_required(user) -> bool:
    """True when the user must complete TOTP/recovery verification at login."""
    return bool(mfa_globally_enabled() and user and user_has_enabled_mfa(user))


def user_is_mfa_compliant(user) -> bool:
    if not user or not getattr(user, "is_active", True):
        return True
    if not mfa_required_for_user(user):
        return True
    return user_has_enabled_mfa(user)


def mfa_policy_mandates_enrollment(user) -> bool:
    """Policy requires MFA but user may not have enrolled yet."""
    return mfa_required_for_user(user) and not user_has_enabled_mfa(user)


def mfa_policy_context_for_user(user) -> dict[str, Any]:
    required = mfa_required_for_user(user)
    return {
        "mfa_policy_required": required,
        "mfa_policy_optional": not required,
        "mfa_requirement_reason": mfa_requirement_reason(user) if required else "",
        "mfa_policy_compliant": user_is_mfa_compliant(user),
        "mfa_setup_required": mfa_policy_mandates_enrollment(user),
        "mfa_login_step_up_required": mfa_login_step_up_required(user),
    }


def mfa_policy_flags() -> dict[str, bool]:
    return {
        "required_for_superusers": _policy_superusers(),
        "required_for_staff": _policy_staff(),
        "required_for_all_users": _policy_all_users(),
    }


def users_subject_to_mfa_policy_queryset():
    qs = User.objects.filter(is_active=True)
    if not mfa_globally_enabled():
        return qs.none()
    if _policy_all_users():
        return qs
    filters = Q()
    if _policy_superusers():
        filters |= Q(is_superuser=True)
    if _policy_staff():
        filters |= Q(is_staff=True)
        from apps.accounts.models import StaffProfile

        staff_user_ids = StaffProfile.objects.values_list("user_id", flat=True)
        filters |= Q(pk__in=staff_user_ids)
    if not filters:
        return qs.none()
    return qs.filter(filters).distinct()


def mfa_rollout_compliance_stats() -> dict[str, Any]:
    required_qs = users_subject_to_mfa_policy_queryset()
    required_count = required_qs.count()
    enabled_qs = UserMFASetting.objects.filter(
        is_enabled=True,
        user__in=required_qs,
    )
    with_mfa = enabled_qs.count()
    missing = max(0, required_count - with_mfa)

    super_required = required_qs.filter(is_superuser=True) if required_count else required_qs.none()
    staff_required = required_qs.filter(is_staff=True)
    if _policy_staff() and not _policy_all_users():
        from apps.accounts.models import StaffProfile

        staff_ids = StaffProfile.objects.values_list("user_id", flat=True)
        staff_required = required_qs.filter(Q(is_staff=True) | Q(pk__in=staff_ids))

    def _missing_count(subset):
        if not subset.exists():
            return 0
        return subset.exclude(
            pk__in=UserMFASetting.objects.filter(is_enabled=True).values_list("user_id", flat=True)
        ).count()

    zero_recovery = UserMFASetting.objects.filter(is_enabled=True, recovery_codes_remaining=0).count()
    low_recovery = UserMFASetting.objects.filter(
        is_enabled=True,
        recovery_codes_remaining__lte=2,
        recovery_codes_remaining__gt=0,
    ).count()

    return {
        "policy_flags": mfa_policy_flags(),
        "required_user_count": required_count,
        "required_with_mfa_enabled": with_mfa,
        "required_missing_mfa": missing,
        "superusers_missing_mfa": _missing_count(super_required),
        "staff_missing_mfa": _missing_count(staff_required.distinct()),
        "recovery_codes_zero": zero_recovery,
        "recovery_codes_low": low_recovery,
    }


def set_mfa_setup_required_session(session) -> None:
    session[SESSION_MFA_SETUP_REQUIRED] = True
    session.modified = True


def clear_mfa_setup_required_session(session) -> None:
    session.pop(SESSION_MFA_SETUP_REQUIRED, None)
    session.pop("_authsec_mfa_enroll_msg", None)
    session.modified = True


def is_mfa_setup_required_session(session) -> bool:
    return bool(session.get(SESSION_MFA_SETUP_REQUIRED))


def record_mfa_setup_required_event(*, request, user) -> None:
    record_mfa_event(
        AuthSecurityEvent.EVENT_MFA_SETUP_REQUIRED,
        request=request,
        user=user,
        metadata={
            "reason": mfa_requirement_reason(user),
            "user_id": user.pk,
        },
    )


def record_mfa_disable_blocked_event(*, request, user) -> None:
    record_mfa_event(
        AuthSecurityEvent.EVENT_MFA_DISABLE_BLOCKED_BY_POLICY,
        request=request,
        user=user,
        metadata={
            "reason": mfa_requirement_reason(user),
            "user_id": user.pk,
        },
    )
