"""
Superuser SMTP test email (AUTH-SEC-4.1). No OTP; recipient is always request.user.email.
"""

from __future__ import annotations

import logging
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail

from apps.workflows.models import AuditLog

from .email_readiness import get_email_otp_readiness
from .hashing import hash_email
from .models import AuthSecurityEvent
from .services import record_event, _safe_metadata

User = get_user_model()
logger = logging.getLogger(__name__)

TEST_EMAIL_SUBJECT = "UTAS Companion security email test"
TEST_EMAIL_BODY = (
    "This is a test email from UTAS Companion confirming that SMTP delivery is configured "
    "for authentication security features. No OTP or password data is included."
)
GENERIC_TEST_FAILURE = (
    "The test email could not be sent. Check SMTP environment variables and try again."
)
GENERIC_TEST_BLOCKED_SMTP = (
    "SMTP configuration is incomplete. Configure EMAIL_* environment variables before sending a test email."
)
GENERIC_TEST_BLOCKED_NO_EMAIL = (
    "Add an email address to your account before sending a test email."
)


def _record_test_event(
    event_type: str,
    *,
    request,
    user,
    metadata: dict[str, Any] | None = None,
) -> None:
    meta = _safe_metadata(**(metadata or {}))
    record_event(event_type, request=request, username=user.username, user=user, metadata=meta)
    AuditLog.objects.create(
        actor=user,
        action=event_type,
        entity_type="AuthSecurityEmailTest",
        entity_id=str(user.pk),
        after=meta,
    )


def _readiness_metadata(readiness: dict[str, Any]) -> dict[str, Any]:
    return {
        "smtp_config_complete": readiness.get("smtp_config_complete"),
        "email_otp_enabled": readiness.get("email_otp_enabled"),
        "readiness": readiness.get("smtp_readiness_label"),
    }


def send_security_test_email(user, *, request) -> tuple[bool, str]:
    recipient = (getattr(user, "email", "") or "").strip()
    if not recipient:
        readiness = get_email_otp_readiness()
        _record_test_event(
            AuthSecurityEvent.EVENT_AUTH_EMAIL_TEST_BLOCKED,
            request=request,
            user=user,
            metadata={
                **_readiness_metadata(readiness),
                "reason": "missing_superuser_email",
            },
        )
        return False, GENERIC_TEST_BLOCKED_NO_EMAIL

    readiness = get_email_otp_readiness()
    if not readiness.get("mail_delivery_configured"):
        _record_test_event(
            AuthSecurityEvent.EVENT_AUTH_EMAIL_TEST_BLOCKED,
            request=request,
            user=user,
            metadata={
                **_readiness_metadata(readiness),
                "reason": "smtp_incomplete",
                "recipient_hash": hash_email(recipient),
            },
        )
        return False, GENERIC_TEST_BLOCKED_SMTP

    from_email = (getattr(settings, "DEFAULT_FROM_EMAIL", "") or "").strip()
    try:
        send_mail(
            TEST_EMAIL_SUBJECT,
            TEST_EMAIL_BODY,
            from_email,
            [recipient],
            fail_silently=False,
        )
    except Exception as exc:
        logger.exception("Security test email failed for user %s", user.pk)
        category = type(exc).__name__
        _record_test_event(
            AuthSecurityEvent.EVENT_AUTH_EMAIL_TEST_FAILED,
            request=request,
            user=user,
            metadata={
                **_readiness_metadata(readiness),
                "recipient_hash": hash_email(recipient),
                "error_category": category,
            },
        )
        return False, GENERIC_TEST_FAILURE

    _record_test_event(
        AuthSecurityEvent.EVENT_AUTH_EMAIL_TEST_SENT,
        request=request,
        user=user,
        metadata={
            **_readiness_metadata(readiness),
            "recipient_hash": hash_email(recipient),
            "target_user_id": user.pk,
        },
    )
    return True, f"Test email sent to {_mask_recipient_for_message(recipient)}."


def _mask_recipient_for_message(email: str) -> str:
    if "@" not in email:
        return "your account email"
    local, domain = email.split("@", 1)
    masked = f"{local[:2]}***@{domain}" if len(local) > 2 else f"***@{domain}"
    return masked
