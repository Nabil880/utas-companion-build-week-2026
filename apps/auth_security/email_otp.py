"""
Email OTP challenges and delivery (AUTH-SEC-4).
"""

from __future__ import annotations

import logging
import secrets
import uuid
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from apps.workflows.models import AuditLog

from .hashing import hash_email, hash_ip, hash_user_agent
from .mfa_policy import mfa_login_step_up_required, mfa_policy_mandates_enrollment
from .models import AuthEmailOTPChallenge, AuthSecurityEvent
from .services import _cache_get_int, _cache_set_int, _safe_metadata, get_client_ip, record_event

User = get_user_model()
logger = logging.getLogger(__name__)

GENERIC_OTP_FAILURE = "The verification code is not valid. Try again or request a new code."
GENERIC_OTP_RATE_LIMIT = "Too many verification attempts. Please try again later."
GENERIC_OTP_RESEND_COOLDOWN = "Please wait before requesting another code."
GENERIC_OTP_SEND_FAILURE = (
    "We could not send a verification email right now. Please try again later or contact the administrator."
)
GENERIC_PASSWORD_RESET_ACK = (
    "If the account exists and has an email address, a verification code has been sent."
)
LOGIN_NO_EMAIL_MESSAGE = (
    "Your account does not have an email address on file. Contact the system administrator to sign in."
)

SESSION_PENDING_EMAIL_OTP_CHALLENGE_ID = "pending_email_otp_challenge_id"
SESSION_PENDING_EMAIL_OTP_USER_ID = "pending_email_otp_user_id"
SESSION_PENDING_EMAIL_OTP_BACKEND = "pending_email_otp_backend"
SESSION_PENDING_EMAIL_OTP_STARTED_AT = "pending_email_otp_started_at"
SESSION_PASSWORD_RESET_USER_ID = "password_reset_user_id"
SESSION_PASSWORD_RESET_CHALLENGE_ID = "password_reset_challenge_id"

_CACHE_DAILY_USER = "authsec:emailotp:daily:user:{user_id}"
_CACHE_DAILY_IP = "authsec:emailotp:daily:ip:{ip_hash}"

_MAJOR_EMAIL_OTP_AUDIT = frozenset(
    {
        AuthSecurityEvent.EVENT_EMAIL_OTP_RATE_LIMITED,
        AuthSecurityEvent.EVENT_PASSWORD_RESET_COMPLETED,
    }
)


class EmailOTPSendError(Exception):
    """Email could not be sent; no OTP in message."""


def email_otp_enabled() -> bool:
    return bool(getattr(settings, "AUTH_SECURITY_EMAIL_OTP_ENABLED", False))


def email_otp_login_enabled() -> bool:
    return email_otp_enabled() and bool(
        getattr(settings, "AUTH_SECURITY_EMAIL_OTP_LOGIN_ENABLED", False)
    )


def email_otp_password_reset_enabled() -> bool:
    return email_otp_enabled() and bool(
        getattr(settings, "AUTH_SECURITY_EMAIL_OTP_PASSWORD_RESET_ENABLED", True)
    )


def _ttl_seconds() -> int:
    return max(60, int(getattr(settings, "AUTH_SECURITY_EMAIL_OTP_TTL_SECONDS", 600)))


def _otp_length() -> int:
    return max(4, min(8, int(getattr(settings, "AUTH_SECURITY_EMAIL_OTP_LENGTH", 6))))


def _max_attempts() -> int:
    return max(1, int(getattr(settings, "AUTH_SECURITY_EMAIL_OTP_MAX_ATTEMPTS", 5)))


def _resend_cooldown() -> int:
    return max(1, int(getattr(settings, "AUTH_SECURITY_EMAIL_OTP_RESEND_COOLDOWN_SECONDS", 60)))


def _daily_user_limit() -> int:
    return int(getattr(settings, "AUTH_SECURITY_EMAIL_OTP_DAILY_LIMIT_PER_USER", 10))


def _daily_ip_limit() -> int:
    return int(getattr(settings, "AUTH_SECURITY_EMAIL_OTP_DAILY_LIMIT_PER_IP", 30))


def _derive_otp_key() -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    material = (getattr(settings, "AUTH_SECURITY_HASH_KEY", "") or "").strip() or settings.SECRET_KEY
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"utas-companion-email-otp-v1",
        info=b"email-otp-hmac-key",
    )
    return hkdf.derive(material.encode("utf-8"))


def _hash_otp(*, code: str, correlation_id: str, nonce: str) -> str:
    import hashlib
    import hmac

    normalized = (code or "").strip().replace(" ", "")
    msg = f"{correlation_id}:{nonce}:{normalized}".encode("utf-8")
    return hmac.new(_derive_otp_key(), msg, hashlib.sha256).hexdigest()


def generate_numeric_otp(length: int | None = None) -> str:
    n = length if length is not None else _otp_length()
    return "".join(secrets.choice("0123456789") for _ in range(n))


def user_has_usable_email(user) -> bool:
    if not user:
        return False
    return bool((getattr(user, "email", "") or "").strip())


def email_otp_login_required_for_user(user) -> bool:
    if not email_otp_login_enabled():
        return False
    if mfa_login_step_up_required(user):
        return False
    if mfa_policy_mandates_enrollment(user):
        return False
    return user_has_usable_email(user)


def email_otp_login_blocks_user_without_email(user) -> bool:
    if not email_otp_login_enabled():
        return False
    if mfa_login_step_up_required(user) or mfa_policy_mandates_enrollment(user):
        return False
    return not user_has_usable_email(user)


def _request_hashes(request) -> dict[str, str]:
    if not request:
        return {"ip_hash": "", "user_agent_hash": ""}
    return {
        "ip_hash": hash_ip(get_client_ip(request)),
        "user_agent_hash": hash_user_agent(request.META.get("HTTP_USER_AGENT", "") or ""),
    }


def record_email_otp_event(
    event_type: str,
    *,
    request=None,
    user=None,
    metadata: dict[str, Any] | None = None,
) -> AuthSecurityEvent:
    username = getattr(user, "username", "") if user else ""
    meta = _safe_metadata(**(metadata or {}))
    event = record_event(
        event_type,
        request=request,
        username=username,
        user=user,
        metadata=meta,
    )
    if event_type in _MAJOR_EMAIL_OTP_AUDIT:
        actor = user if user and user.is_active else User.objects.filter(is_superuser=True).first()
        if actor:
            AuditLog.objects.create(
                actor=actor,
                action=event_type,
                entity_type="AuthEmailOTPChallenge",
                entity_id=str(meta.get("challenge_id", "")),
                after=meta,
            )
    return event


def _seconds_until_midnight() -> int:
    now = timezone.now()
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(60, int((tomorrow - now).total_seconds()))


def _check_daily_limits(*, user_id: int | None, ip_hash: str, request=None) -> bool:
    if user_id:
        key = _CACHE_DAILY_USER.format(user_id=user_id)
        if _cache_get_int(key) >= _daily_user_limit():
            record_email_otp_event(
                AuthSecurityEvent.EVENT_EMAIL_OTP_RATE_LIMITED,
                request=request,
                user=User.objects.filter(pk=user_id).first(),
                metadata={"scope": "daily_user"},
            )
            return False
    if ip_hash:
        key = _CACHE_DAILY_IP.format(ip_hash=ip_hash)
        if _cache_get_int(key) >= _daily_ip_limit():
            record_email_otp_event(
                AuthSecurityEvent.EVENT_EMAIL_OTP_RATE_LIMITED,
                request=request,
                metadata={"scope": "daily_ip"},
            )
            return False
    return True


def _increment_daily_counters(*, user_id: int | None, ip_hash: str) -> None:
    timeout = _seconds_until_midnight()
    if user_id:
        key = _CACHE_DAILY_USER.format(user_id=user_id)
        _cache_set_int(key, _cache_get_int(key) + 1, timeout)
    if ip_hash:
        key = _CACHE_DAILY_IP.format(ip_hash=ip_hash)
        _cache_set_int(key, _cache_get_int(key) + 1, timeout)


def expire_old_email_otp_challenges() -> int:
    now = timezone.now()
    qs = AuthEmailOTPChallenge.objects.filter(
        status=AuthEmailOTPChallenge.STATUS_PENDING,
        expires_at__lt=now,
    )
    count = qs.count()
    qs.update(status=AuthEmailOTPChallenge.STATUS_EXPIRED)
    return count


def _cancel_pending_for_user(user, purpose: str) -> None:
    AuthEmailOTPChallenge.objects.filter(
        user=user,
        purpose=purpose,
        status=AuthEmailOTPChallenge.STATUS_PENDING,
    ).update(status=AuthEmailOTPChallenge.STATUS_CANCELLED)


@transaction.atomic
def create_email_otp_challenge(
    user,
    purpose: str,
    *,
    request=None,
) -> tuple[AuthEmailOTPChallenge, str]:
    expire_old_email_otp_challenges()
    email = (user.email or "").strip()
    if not email:
        raise ValueError("User has no email address")

    req_hashes = _request_hashes(request)
    if not _check_daily_limits(user_id=user.pk, ip_hash=req_hashes["ip_hash"], request=request):
        raise EmailOTPSendError(GENERIC_OTP_RATE_LIMIT)

    _cancel_pending_for_user(user, purpose)

    correlation_id = uuid.uuid4().hex
    nonce = secrets.token_hex(16)
    plain_otp = generate_numeric_otp()
    now = timezone.now()
    challenge = AuthEmailOTPChallenge.objects.create(
        user=user,
        recipient_hash=hash_email(email),
        delivery_email=email,
        purpose=purpose,
        otp_hash=_hash_otp(code=plain_otp, correlation_id=correlation_id, nonce=nonce),
        otp_nonce=nonce,
        status=AuthEmailOTPChallenge.STATUS_PENDING,
        expires_at=now + timedelta(seconds=_ttl_seconds()),
        ip_hash=req_hashes["ip_hash"],
        user_agent_hash=req_hashes["user_agent_hash"],
        correlation_id=correlation_id,
        metadata_json=_safe_metadata(purpose=purpose),
    )
    record_email_otp_event(
        AuthSecurityEvent.EVENT_EMAIL_OTP_CREATED,
        request=request,
        user=user,
        metadata={"challenge_id": challenge.pk, "purpose": purpose},
    )
    return challenge, plain_otp


def send_email_otp_challenge(
    challenge: AuthEmailOTPChallenge,
    plain_otp: str,
    *,
    request=None,
) -> None:
    if challenge.status != AuthEmailOTPChallenge.STATUS_PENDING:
        return
    ttl_minutes = max(1, _ttl_seconds() // 60)
    subject = "Your UTAS Companion verification code"
    body = (
        "Your UTAS Companion verification code is:\n\n"
        f"{plain_otp}\n\n"
        f"This code expires in {ttl_minutes} minutes.\n\n"
        "Do not share this code with anyone. UTAS Companion staff will never ask for it.\n"
        "If you did not request this code, you can ignore this email."
    )
    from_email = getattr(settings, "DEFAULT_FROM_EMAIL", "") or "no-reply@utascompanion.com"
    recipient = (challenge.delivery_email or "").strip()
    if not recipient:
        raise EmailOTPSendError(GENERIC_OTP_SEND_FAILURE)

    try:
        send_mail(
            subject,
            body,
            from_email,
            [recipient],
            fail_silently=False,
        )
    except Exception:
        logger.exception("Email OTP send failed for challenge %s", challenge.pk)
        record_email_otp_event(
            AuthSecurityEvent.EVENT_EMAIL_OTP_SEND_FAILED,
            request=request,
            user=challenge.user,
            metadata={"challenge_id": challenge.pk, "purpose": challenge.purpose},
        )
        raise EmailOTPSendError(GENERIC_OTP_SEND_FAILURE) from None

    challenge.last_sent_at = timezone.now()
    challenge.save(update_fields=["last_sent_at"])
    _increment_daily_counters(
        user_id=challenge.user_id,
        ip_hash=challenge.ip_hash,
    )
    record_email_otp_event(
        AuthSecurityEvent.EVENT_EMAIL_OTP_SENT,
        request=request,
        user=challenge.user,
        metadata={"challenge_id": challenge.pk, "purpose": challenge.purpose},
    )


def create_and_send_email_otp(
    user,
    purpose: str,
    *,
    request=None,
) -> AuthEmailOTPChallenge:
    challenge, plain_otp = create_email_otp_challenge(user, purpose, request=request)
    send_email_otp_challenge(challenge, plain_otp, request=request)
    return challenge


def _challenge_expired(challenge: AuthEmailOTPChallenge) -> bool:
    if challenge.status != AuthEmailOTPChallenge.STATUS_PENDING:
        return challenge.status == AuthEmailOTPChallenge.STATUS_EXPIRED
    if timezone.now() >= challenge.expires_at:
        challenge.status = AuthEmailOTPChallenge.STATUS_EXPIRED
        challenge.save(update_fields=["status"])
        return True
    return False


@transaction.atomic
def verify_email_otp_challenge(
    challenge: AuthEmailOTPChallenge,
    code: str,
    *,
    request=None,
) -> bool:
    challenge = AuthEmailOTPChallenge.objects.select_for_update().get(pk=challenge.pk)
    if _challenge_expired(challenge):
        record_email_otp_event(
            AuthSecurityEvent.EVENT_EMAIL_OTP_EXPIRED,
            request=request,
            user=challenge.user,
            metadata={"challenge_id": challenge.pk},
        )
        return False

    if challenge.status != AuthEmailOTPChallenge.STATUS_PENDING:
        return False

    expected = _hash_otp(
        code=code,
        correlation_id=challenge.correlation_id,
        nonce=challenge.otp_nonce,
    )
    if secrets.compare_digest(expected, challenge.otp_hash):
        challenge.status = AuthEmailOTPChallenge.STATUS_VERIFIED
        challenge.verified_at = timezone.now()
        challenge.delivery_email = ""
        challenge.save(
            update_fields=["status", "verified_at", "delivery_email"],
        )
        record_email_otp_event(
            AuthSecurityEvent.EVENT_EMAIL_OTP_VERIFIED,
            request=request,
            user=challenge.user,
            metadata={"challenge_id": challenge.pk, "purpose": challenge.purpose},
        )
        return True

    challenge.attempts_count += 1
    if challenge.attempts_count >= _max_attempts():
        challenge.status = AuthEmailOTPChallenge.STATUS_FAILED
    challenge.save(update_fields=["attempts_count", "status"])
    record_email_otp_event(
        AuthSecurityEvent.EVENT_EMAIL_OTP_FAILED,
        request=request,
        user=challenge.user,
        metadata={"challenge_id": challenge.pk, "attempts": challenge.attempts_count},
    )
    return False


@transaction.atomic
def resend_email_otp_challenge(
    challenge: AuthEmailOTPChallenge,
    *,
    request=None,
) -> AuthEmailOTPChallenge:
    challenge = AuthEmailOTPChallenge.objects.select_for_update().get(pk=challenge.pk)
    if challenge.status != AuthEmailOTPChallenge.STATUS_PENDING:
        raise EmailOTPSendError(GENERIC_OTP_FAILURE)

    if _challenge_expired(challenge):
        raise EmailOTPSendError(GENERIC_OTP_FAILURE)

    if challenge.last_sent_at:
        elapsed = (timezone.now() - challenge.last_sent_at).total_seconds()
        if elapsed < _resend_cooldown():
            raise EmailOTPSendError(GENERIC_OTP_RESEND_COOLDOWN)

    user = challenge.user
    if not user or not user_has_usable_email(user):
        raise EmailOTPSendError(GENERIC_OTP_SEND_FAILURE)

    req_hashes = _request_hashes(request)
    if not _check_daily_limits(user_id=user.pk, ip_hash=req_hashes["ip_hash"], request=request):
        raise EmailOTPSendError(GENERIC_OTP_RATE_LIMIT)

    plain_otp = generate_numeric_otp()
    challenge.otp_nonce = secrets.token_hex(16)
    challenge.otp_hash = _hash_otp(
        code=plain_otp,
        correlation_id=challenge.correlation_id,
        nonce=challenge.otp_nonce,
    )
    challenge.resend_count += 1
    challenge.attempts_count = 0
    challenge.delivery_email = (user.email or "").strip()
    challenge.save(
        update_fields=[
            "otp_nonce",
            "otp_hash",
            "resend_count",
            "attempts_count",
            "delivery_email",
        ]
    )
    send_email_otp_challenge(challenge, plain_otp, request=request)
    record_email_otp_event(
        AuthSecurityEvent.EVENT_EMAIL_OTP_RESENT,
        request=request,
        user=user,
        metadata={"challenge_id": challenge.pk},
    )
    return challenge


def cancel_email_otp_challenge(challenge: AuthEmailOTPChallenge) -> None:
    if challenge.status == AuthEmailOTPChallenge.STATUS_PENDING:
        challenge.status = AuthEmailOTPChallenge.STATUS_CANCELLED
        challenge.delivery_email = ""
        challenge.save(update_fields=["status", "delivery_email"])


def get_last_verified_email_otp_at(user):
    row = (
        AuthEmailOTPChallenge.objects.filter(
            user=user,
            status=AuthEmailOTPChallenge.STATUS_VERIFIED,
        )
        .order_by("-verified_at")
        .values_list("verified_at", flat=True)
        .first()
    )
    return row


def get_safe_email_otp_status_for_user(user) -> dict[str, Any]:
    return {
        "has_email": user_has_usable_email(user),
        "email_otp_enabled": email_otp_enabled(),
        "login_email_otp_enabled": email_otp_login_enabled(),
        "password_reset_email_otp_enabled": email_otp_password_reset_enabled(),
        "last_email_otp_verified_at": get_last_verified_email_otp_at(user),
    }


def get_email_config_posture() -> dict[str, Any]:
    from .email_readiness import get_email_otp_readiness

    readiness = get_email_otp_readiness()
    return {
        "email_otp_enabled": readiness["email_otp_enabled"],
        "login_step_up_enabled": readiness["login_otp_enabled"],
        "password_reset_enabled": readiness["password_reset_otp_enabled"],
        "email_backend": readiness["email_backend"],
        "default_from_email_present": readiness["default_from_email_configured"],
        "default_from_email_masked": readiness["masked_from_email"] or "Missing",
        "smtp_host_masked": readiness["masked_host"],
        "smtp_configured": readiness["smtp_config_complete"],
    }


def email_otp_stats_today() -> dict[str, int]:
    start = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
    sent_types = (
        AuthSecurityEvent.EVENT_EMAIL_OTP_SENT,
        AuthSecurityEvent.EVENT_EMAIL_OTP_RESENT,
    )
    return {
        "otp_sent_today": AuthSecurityEvent.objects.filter(
            event_type__in=sent_types,
            created_at__gte=start,
        ).count(),
        "otp_failed_today": AuthSecurityEvent.objects.filter(
            event_type=AuthSecurityEvent.EVENT_EMAIL_OTP_FAILED,
            created_at__gte=start,
        ).count(),
        "otp_rate_limited_today": AuthSecurityEvent.objects.filter(
            event_type=AuthSecurityEvent.EVENT_EMAIL_OTP_RATE_LIMITED,
            created_at__gte=start,
        ).count(),
        "password_resets_completed_today": AuthSecurityEvent.objects.filter(
            event_type=AuthSecurityEvent.EVENT_PASSWORD_RESET_COMPLETED,
            created_at__gte=start,
        ).count(),
    }


def clear_pending_email_otp_session(session) -> None:
    for key in (
        SESSION_PENDING_EMAIL_OTP_CHALLENGE_ID,
        SESSION_PENDING_EMAIL_OTP_USER_ID,
        SESSION_PENDING_EMAIL_OTP_BACKEND,
        SESSION_PENDING_EMAIL_OTP_STARTED_AT,
    ):
        session.pop(key, None)
    session.modified = True


def stash_pending_email_otp_login(session, user, challenge: AuthEmailOTPChallenge, *, backend: str) -> None:
    session[SESSION_PENDING_EMAIL_OTP_CHALLENGE_ID] = challenge.pk
    session[SESSION_PENDING_EMAIL_OTP_USER_ID] = user.pk
    session[SESSION_PENDING_EMAIL_OTP_BACKEND] = backend
    session[SESSION_PENDING_EMAIL_OTP_STARTED_AT] = timezone.now().isoformat()
    session.modified = True


def get_pending_email_otp_challenge(session):
    challenge_id = session.get(SESSION_PENDING_EMAIL_OTP_CHALLENGE_ID)
    user_id = session.get(SESSION_PENDING_EMAIL_OTP_USER_ID)
    if not challenge_id or not user_id:
        return None, None

    started = session.get(SESSION_PENDING_EMAIL_OTP_STARTED_AT)
    if started:
        from django.utils.dateparse import parse_datetime

        started_dt = parse_datetime(started)
        if started_dt:
            if timezone.is_naive(started_dt):
                started_dt = timezone.make_aware(started_dt, timezone.get_current_timezone())
            if timezone.now() - started_dt > timedelta(minutes=15):
                clear_pending_email_otp_session(session)
                return None, None

    try:
        user = User.objects.get(pk=user_id, is_active=True)
        challenge = AuthEmailOTPChallenge.objects.get(
            pk=challenge_id,
            user=user,
            purpose=AuthEmailOTPChallenge.PURPOSE_LOGIN_STEP_UP,
        )
    except (User.DoesNotExist, AuthEmailOTPChallenge.DoesNotExist):
        clear_pending_email_otp_session(session)
        return None, None
    return user, challenge


def clear_password_reset_session(session) -> None:
    session.pop(SESSION_PASSWORD_RESET_USER_ID, None)
    session.pop(SESSION_PASSWORD_RESET_CHALLENGE_ID, None)
    session.modified = True


def resolve_user_for_password_reset(identifier: str):
    ident = (identifier or "").strip()
    if not ident:
        return None
    if "@" in ident:
        return User.objects.filter(email__iexact=ident, is_active=True).first()
    return User.objects.filter(username__iexact=ident, is_active=True).first()


def invalidate_password_reset_challenges(user) -> None:
    AuthEmailOTPChallenge.objects.filter(
        user=user,
        purpose=AuthEmailOTPChallenge.PURPOSE_PASSWORD_RESET,
        status=AuthEmailOTPChallenge.STATUS_PENDING,
    ).update(status=AuthEmailOTPChallenge.STATUS_CANCELLED)
