"""
Authentication Security Overview context (AUTH-SEC-3).
Read-only aggregates and safe display helpers for superuser demo page.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model

from .email_otp import email_otp_stats_today, get_safe_email_otp_status_for_user
from .email_readiness import get_email_otp_readiness
from .mfa_policy import mfa_policy_context_for_user, mfa_rollout_compliance_stats
from .mfa_services import mfa_globally_enabled
from .models import AuthSecurityEvent, UserMFASetting
from .services import auth_security_enabled

User = get_user_model()

_METADATA_BLOCKED_KEYS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "session",
        "cookie",
        "csrf",
        "recovery",
        "totp",
        "otp",
        "code",
        "username",
        "ip",
        "user_agent",
        "hash",
    }
)

_IMPLEMENTATION_MAP = [
    ("Brute-force protection", "apps/auth_security/services.py"),
    ("Password hashing / validators", "utascompanion/settings.py"),
    ("Pwned-password validator", "apps/auth_security/validators.py"),
    ("MFA models", "apps/auth_security/models.py"),
    ("MFA crypto", "apps/auth_security/mfa_crypto.py"),
    ("MFA services", "apps/auth_security/mfa_services.py"),
    ("Login integration", "apps/accounts/views.py"),
    ("MFA views", "apps/accounts/views_mfa.py"),
    ("Audit display", "apps/dashboard/audit_display.py"),
    ("Email OTP", "apps/auth_security/email_otp.py"),
    ("Password reset views", "apps/accounts/views_password_reset.py"),
    ("Email OTP login views", "apps/accounts/views_email_otp.py"),
    ("Email readiness", "apps/auth_security/email_readiness.py"),
    ("Security test email", "apps/auth_security/email_test.py"),
    ("MFA policy", "apps/auth_security/mfa_policy.py"),
    ("MFA enrollment middleware", "apps/auth_security/middleware.py"),
    ("Security documentation", "docs/security/AUTHENTICATION_SECURITY_MAP.md"),
]


def _argon2_primary_hasher() -> bool:
    hashers = getattr(settings, "PASSWORD_HASHERS", []) or []
    return bool(hashers) and "Argon2" in hashers[0]


def summarize_metadata(metadata: dict[str, Any] | None) -> str:
    if not metadata:
        return "—"
    parts: list[str] = []
    for key, value in metadata.items():
        key_l = str(key).lower()
        if any(blocked in key_l for blocked in _METADATA_BLOCKED_KEYS):
            continue
        if isinstance(value, (dict, list)):
            continue
        parts.append(f"{key}: {value}")
    return "; ".join(parts) if parts else "—"


def _mfa_aggregates() -> dict[str, int]:
    active_users = User.objects.filter(is_active=True).count()
    mfa_enabled = UserMFASetting.objects.filter(is_enabled=True, user__is_active=True).count()
    superusers_active = User.objects.filter(is_superuser=True, is_active=True).count()
    superusers_mfa = UserMFASetting.objects.filter(
        is_enabled=True,
        user__is_superuser=True,
        user__is_active=True,
    ).count()
    return {
        "active_users": active_users,
        "mfa_enabled": mfa_enabled,
        "mfa_not_enabled": max(0, active_users - mfa_enabled),
        "superusers_active": superusers_active,
        "superusers_mfa_enabled": superusers_mfa,
        "superusers_mfa_not_enabled": max(0, superusers_active - superusers_mfa),
    }


def _recent_security_events() -> list[dict[str, Any]]:
    events = AuthSecurityEvent.objects.select_related("user").order_by("-created_at")[:20]
    rows: list[dict[str, Any]] = []
    for event in events:
        if event.user_id:
            subject = event.user.get_full_name() or event.user.username
        else:
            subject = "Unlinked / hashed identifier"
        rows.append(
            {
                "created_at": event.created_at,
                "event_type": event.get_event_type_display(),
                "event_type_raw": event.event_type,
                "subject": subject,
                "path": event.request_path or "—",
                "metadata_summary": summarize_metadata(event.metadata_json),
            }
        )
    return rows


def _overview_warnings(*, superusers_without_mfa: int) -> list[str]:
    warnings: list[str] = []
    if not getattr(settings, "SESSION_COOKIE_SECURE", False):
        warnings.append(
            "SESSION_COOKIE_SECURE is off. Recommended before production so session cookies are HTTPS-only."
        )
    if not getattr(settings, "CSRF_COOKIE_SECURE", False):
        warnings.append(
            "CSRF_COOKIE_SECURE is off. Recommended before production so CSRF cookies are HTTPS-only."
        )
    if not getattr(settings, "AUTH_SECURITY_PWNED_PASSWORD_CHECK_ENABLED", False):
        warnings.append(
            "Breached-password checking is disabled. Consider enabling AUTH_SECURITY_PWNED_PASSWORD_CHECK_ENABLED before production."
        )
    if superusers_without_mfa > 0:
        warnings.append(
            f"{superusers_without_mfa} active superuser account(s) do not have MFA enabled. "
            "Recommended before production for privileged accounts."
        )
    for note in get_email_otp_readiness().get("warnings", []):
        if note not in warnings:
            warnings.append(note)
    return warnings


def build_auth_security_overview_context(user=None) -> dict[str, Any]:
    mfa_stats = _mfa_aggregates()
    email_readiness = get_email_otp_readiness()
    globally_enforced = (
        getattr(settings, "AUTH_SECURITY_MFA_REQUIRED_FOR_SUPERUSERS", False)
        or getattr(settings, "AUTH_SECURITY_MFA_REQUIRED_FOR_STAFF", False)
        or getattr(settings, "AUTH_SECURITY_MFA_REQUIRED_FOR_ALL_USERS", False)
    )
    return {
        "posture": {
            "brute_force_active": auth_security_enabled(),
            "argon2_active": _argon2_primary_hasher(),
            "password_validation_active": True,
            "pwned_check_enabled": bool(
                getattr(settings, "AUTH_SECURITY_PWNED_PASSWORD_CHECK_ENABLED", False)
            ),
            "mfa_available": mfa_globally_enabled(),
            "mfa_globally_enforced": globally_enforced,
            "session_cookie_secure": bool(getattr(settings, "SESSION_COOKIE_SECURE", False)),
            "csrf_cookie_secure": bool(getattr(settings, "CSRF_COOKIE_SECURE", False)),
            "login_event_logging_active": True,
            "central_audit_active": True,
        },
        "brute_force": {
            "username_failure_limit": int(
                getattr(settings, "AUTH_SECURITY_USERNAME_FAILURE_LIMIT", 5)
            ),
            "ip_failure_limit": int(getattr(settings, "AUTH_SECURITY_IP_FAILURE_LIMIT", 20)),
            "window_minutes": int(getattr(settings, "AUTH_SECURITY_FAILURE_WINDOW_MINUTES", 15)),
            "lockout_minutes": int(getattr(settings, "AUTH_SECURITY_LOCKOUT_MINUTES", 15)),
            "progressive_lockout": bool(
                getattr(settings, "AUTH_SECURITY_PROGRESSIVE_LOCKOUT", True)
            ),
        },
        "mfa_stats": mfa_stats,
        "recent_events": _recent_security_events(),
        "implementation_map": _IMPLEMENTATION_MAP,
        "email_readiness": email_readiness,
        "email_otp_stats": email_otp_stats_today(),
        "superuser_has_email": bool(user and (getattr(user, "email", "") or "").strip()),
        "can_send_test_email": bool(
            user
            and getattr(user, "is_superuser", False)
            and (getattr(user, "email", "") or "").strip()
            and email_readiness.get("mail_delivery_configured")
        ),
        "mfa_rollout": mfa_rollout_compliance_stats(),
        "email_otp_recommendations": [
            "Use domain email such as no-reply@utascompanion.com for DEFAULT_FROM_EMAIL.",
            "Keep SMTP credentials in Render environment variables (never in the database or admin UI).",
            "Enable MFA for privileged users before production rollout.",
        ],
        "warnings": _overview_warnings(
            superusers_without_mfa=mfa_stats["superusers_mfa_not_enabled"]
        ),
    }


def staff_security_context(user) -> dict[str, Any]:
    from .mfa_services import get_or_create_mfa_setting, mfa_globally_enabled, user_has_mfa_enabled

    setting = get_or_create_mfa_setting(user)
    return {
        "mfa_enabled": setting.is_enabled,
        "mfa_confirmed_at": setting.confirmed_at,
        "mfa_last_verified_at": setting.last_verified_at,
        "recovery_codes_remaining": setting.recovery_codes_remaining,
        "mfa_globally_enabled": mfa_globally_enabled(),
        "can_setup_mfa": mfa_globally_enabled() and not user_has_mfa_enabled(user),
        **get_safe_email_otp_status_for_user(user),
        **mfa_policy_context_for_user(user),
    }


