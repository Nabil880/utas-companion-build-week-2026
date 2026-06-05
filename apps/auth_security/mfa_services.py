"""
MFA / TOTP business logic (AUTH-SEC-2) with policy support (AUTH-SEC-5).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pyotp
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from apps.workflows.models import AuditLog

from .mfa_crypto import (
    decrypt_totp_secret,
    encrypt_totp_secret,
    generate_recovery_codes,
    hash_recovery_code,
    normalize_recovery_code,
    totp_secret_fingerprint,
)
from .models import AuthSecurityEvent, UserMFARecoveryCode, UserMFASetting
from .services import (
    _cache_get_int,
    _cache_set_int,
    _safe_metadata,
    _window_seconds,
    record_event,
)

User = get_user_model()

SESSION_MFA_PENDING_SECRET = "auth_mfa_pending_totp_secret"
SESSION_MFA_RECOVERY_CODES_ONCE = "auth_mfa_recovery_codes_display_once"
SESSION_PENDING_MFA_USER_ID = "pending_mfa_user_id"
SESSION_PENDING_MFA_BACKEND = "pending_mfa_backend"
SESSION_PENDING_MFA_STARTED_AT = "pending_mfa_started_at"

MFA_GENERIC_FAILURE = "The code you entered is not valid. Try again or use a recovery code."
MFA_VERIFY_LOCKOUT = (
    "Too many verification attempts. Please wait and try again or contact the system administrator."
)

_CACHE_MFA_FAIL_USER = "authsec:mfa:fail:user:{user_id}"
_MFA_FAIL_LIMIT = 5

_MAJOR_MFA_AUDIT = frozenset(
    {
        AuthSecurityEvent.EVENT_MFA_ENABLED,
        AuthSecurityEvent.EVENT_MFA_DISABLED,
        AuthSecurityEvent.EVENT_MFA_RECOVERY_CODES_REGENERATED,
        AuthSecurityEvent.EVENT_MFA_SETUP_REQUIRED,
        AuthSecurityEvent.EVENT_MFA_DISABLE_BLOCKED_BY_POLICY,
    }
)


def mfa_globally_enabled() -> bool:
    return bool(getattr(settings, "AUTH_SECURITY_MFA_ENABLED", True))


def user_has_mfa_enabled(user) -> bool:
    if not user or not getattr(user, "pk", None):
        return False
    return UserMFASetting.objects.filter(user=user, is_enabled=True).exists()


def mfa_required_for_user(user) -> bool:
    """Policy mandates MFA for this user (AUTH-SEC-5). See `apps.auth_security.mfa_policy`."""
    from .mfa_policy import mfa_required_for_user as policy_requires

    return policy_requires(user)


def get_or_create_mfa_setting(user) -> UserMFASetting:
    setting, _ = UserMFASetting.objects.get_or_create(user=user)
    return setting


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def build_totp_uri(user, secret: str) -> str:
    issuer = getattr(settings, "AUTH_SECURITY_MFA_ISSUER", "UTAS Companion")
    account = (getattr(user, "username", "") or "").strip() or str(getattr(user, "pk", ""))
    return pyotp.totp.TOTP(secret).provisioning_uri(name=account, issuer_name=issuer)


def verify_totp_code(secret: str, code: str) -> bool:
    normalized = (code or "").strip().replace(" ", "")
    if not secret or not normalized.isdigit() or len(normalized) != 6:
        return False
    return bool(pyotp.TOTP(secret).verify(normalized, valid_window=1))


def _get_user_totp_secret(setting: UserMFASetting) -> str:
    if not setting.encrypted_totp_secret:
        return ""
    return decrypt_totp_secret(setting.encrypted_totp_secret)


def verify_totp_for_user(user, code: str) -> bool:
    try:
        setting = user.mfa_setting
    except UserMFASetting.DoesNotExist:
        return False
    if not setting.is_enabled:
        return False
    secret = _get_user_totp_secret(setting)
    return verify_totp_code(secret, code)


def record_mfa_event(
    event_type: str,
    *,
    request,
    user=None,
    metadata: dict[str, Any] | None = None,
) -> AuthSecurityEvent:
    username = ""
    if user:
        username = getattr(user, "username", "") or ""
    meta = _safe_metadata(**(metadata or {}))
    for blocked in ("code", "totp", "recovery", "secret", "otp"):
        meta.pop(blocked, None)
    event = record_event(
        event_type,
        request=request,
        username=username,
        user=user,
        metadata=meta,
    )
    if event_type in _MAJOR_MFA_AUDIT:
        _write_mfa_audit_log(event_type, user=user, metadata=meta)
    return event


def _write_mfa_audit_log(action: str, *, user=None, metadata: dict | None = None) -> None:
    actor = user
    if not actor or not getattr(actor, "is_active", False):
        actor = User.objects.filter(is_superuser=True).order_by("pk").first()
    if not actor:
        return
    AuditLog.objects.create(
        actor=actor,
        action=action,
        entity_type="UserMFASetting",
        entity_id=str(user.pk if user else 0),
        after=_safe_metadata(**(metadata or {})),
    )


@transaction.atomic
def enable_mfa_for_user(user, *, plain_secret: str) -> tuple[UserMFASetting, list[str]]:
    setting = get_or_create_mfa_setting(user)
    setting.encrypted_totp_secret = encrypt_totp_secret(plain_secret)
    setting.totp_secret_fingerprint = totp_secret_fingerprint(plain_secret)
    setting.is_enabled = True
    setting.confirmed_at = timezone.now()
    setting.last_verified_at = timezone.now()
    setting.save(
        update_fields=[
            "encrypted_totp_secret",
            "totp_secret_fingerprint",
            "is_enabled",
            "confirmed_at",
            "last_verified_at",
            "updated_at",
        ]
    )
    codes = _replace_recovery_codes(setting)
    return setting, codes


@transaction.atomic
def _replace_recovery_codes(setting: UserMFASetting) -> list[str]:
    UserMFARecoveryCode.objects.filter(setting=setting, used_at__isnull=True).update(
        used_at=timezone.now()
    )
    plain_codes = generate_recovery_codes()
    for code in plain_codes:
        UserMFARecoveryCode.objects.create(setting=setting, code_hash=hash_recovery_code(code))
    setting.recovery_codes_generated_at = timezone.now()
    setting.recovery_codes_remaining = len(plain_codes)
    setting.save(update_fields=["recovery_codes_generated_at", "recovery_codes_remaining", "updated_at"])
    return plain_codes


@transaction.atomic
def verify_and_consume_recovery_code(setting: UserMFASetting, code: str) -> bool:
    normalized = normalize_recovery_code(code)
    if len(normalized) < 8:
        return False
    code_hash = hash_recovery_code(code)
    row = (
        UserMFARecoveryCode.objects.select_for_update()
        .filter(setting=setting, code_hash=code_hash, used_at__isnull=True)
        .first()
    )
    if not row:
        return False
    now = timezone.now()
    row.used_at = now
    row.save(update_fields=["used_at"])
    remaining = UserMFARecoveryCode.objects.filter(setting=setting, used_at__isnull=True).count()
    setting.recovery_codes_remaining = remaining
    setting.save(update_fields=["recovery_codes_remaining", "updated_at"])
    return True


@transaction.atomic
def disable_mfa_for_user(user) -> None:
    try:
        setting = user.mfa_setting
    except UserMFASetting.DoesNotExist:
        return
    UserMFARecoveryCode.objects.filter(setting=setting).update(used_at=timezone.now())
    setting.is_enabled = False
    setting.encrypted_totp_secret = ""
    setting.totp_secret_fingerprint = ""
    setting.confirmed_at = None
    setting.recovery_codes_remaining = 0
    setting.save(
        update_fields=[
            "is_enabled",
            "encrypted_totp_secret",
            "totp_secret_fingerprint",
            "confirmed_at",
            "recovery_codes_remaining",
            "updated_at",
        ]
    )


def regenerate_recovery_codes(user) -> list[str]:
    setting = get_or_create_mfa_setting(user)
    if not setting.is_enabled:
        return []
    return _replace_recovery_codes(setting)


def clear_pending_mfa_session(session) -> None:
    for key in (
        SESSION_PENDING_MFA_USER_ID,
        SESSION_PENDING_MFA_BACKEND,
        SESSION_PENDING_MFA_STARTED_AT,
        SESSION_MFA_PENDING_SECRET,
        SESSION_MFA_RECOVERY_CODES_ONCE,
    ):
        session.pop(key, None)
    session.modified = True


def stash_pending_mfa_login(session, user, *, backend: str) -> None:
    session[SESSION_PENDING_MFA_USER_ID] = user.pk
    session[SESSION_PENDING_MFA_BACKEND] = backend
    session[SESSION_PENDING_MFA_STARTED_AT] = timezone.now().isoformat()
    session.modified = True


def get_pending_mfa_user(session):
    user_id = session.get(SESSION_PENDING_MFA_USER_ID)
    if not user_id:
        return None
    started = session.get(SESSION_PENDING_MFA_STARTED_AT)
    if started:
        from django.utils.dateparse import parse_datetime

        started_dt = parse_datetime(started)
        if started_dt:
            if timezone.is_naive(started_dt):
                started_dt = timezone.make_aware(started_dt, timezone.get_current_timezone())
            if timezone.now() - started_dt > timedelta(minutes=15):
                clear_pending_mfa_session(session)
                return None
    try:
        return User.objects.get(pk=user_id, is_active=True)
    except User.DoesNotExist:
        clear_pending_mfa_session(session)
        return None


def check_mfa_verify_allowed(request, user) -> tuple[bool, str]:
    key = _CACHE_MFA_FAIL_USER.format(user_id=user.pk)
    count = _cache_get_int(key)
    if count >= _MFA_FAIL_LIMIT:
        return False, MFA_VERIFY_LOCKOUT
    return True, ""


def record_mfa_verify_failure(request, user) -> None:
    key = _CACHE_MFA_FAIL_USER.format(user_id=user.pk)
    count = _cache_get_int(key) + 1
    _cache_set_int(key, count, _window_seconds())
    record_mfa_event(
        AuthSecurityEvent.EVENT_MFA_VERIFICATION_FAILED,
        request=request,
        user=user,
        metadata={"failure_count": count},
    )


def clear_mfa_verify_failures(user) -> None:
    _cache_set_int(_CACHE_MFA_FAIL_USER.format(user_id=user.pk), 0, 1)

