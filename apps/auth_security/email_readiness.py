"""
Email OTP / SMTP readiness (AUTH-SEC-4.1).
Settings-only diagnostics; never exposes SMTP passwords.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings

from .email_otp import (
    email_otp_enabled,
    email_otp_login_enabled,
    email_otp_password_reset_enabled,
)


def _mask_email(value: str) -> str:
    addr = (value or "").strip()
    if not addr:
        return ""
    if "@" not in addr:
        return "set" if addr else ""
    local, domain = addr.split("@", 1)
    masked_local = f"{local[:2]}***" if len(local) > 2 else "***"
    return f"{masked_local}@{domain}"


def _mask_host(host: str) -> str:
    h = (host or "").strip()
    if not h:
        return ""
    if len(h) <= 4:
        return "***"
    return f"{h[:2]}***{h[-2:]}"


def _is_smtp_backend(backend: str) -> bool:
    return "smtp" in (backend or "").lower()


def _is_dev_mail_backend(backend: str) -> bool:
    lowered = (backend or "").lower()
    return any(token in lowered for token in ("console", "locmem", "filebased"))


def _from_email_valid(from_email: str) -> bool:
    addr = (from_email or "").strip()
    return bool(addr) and "@" in addr and "." in addr.split("@")[-1]


def get_email_otp_readiness() -> dict[str, Any]:
    backend = getattr(settings, "EMAIL_BACKEND", "") or ""
    host = (getattr(settings, "EMAIL_HOST", "") or "").strip()
    port = getattr(settings, "EMAIL_PORT", None)
    host_user = (getattr(settings, "EMAIL_HOST_USER", "") or "").strip()
    host_password = (getattr(settings, "EMAIL_HOST_PASSWORD", "") or "").strip()
    from_email = (getattr(settings, "DEFAULT_FROM_EMAIL", "") or "").strip()

    master_enabled = email_otp_enabled()
    login_setting = bool(getattr(settings, "AUTH_SECURITY_EMAIL_OTP_LOGIN_ENABLED", False))
    reset_setting = bool(getattr(settings, "AUTH_SECURITY_EMAIL_OTP_PASSWORD_RESET_ENABLED", True))

    email_host_configured = bool(host)
    email_port_configured = port is not None and str(port).strip() != ""
    email_host_user_configured = bool(host_user)
    email_host_password_configured = bool(host_password)
    default_from_email_configured = _from_email_valid(from_email)

    smtp_backend = _is_smtp_backend(backend)
    smtp_config_complete = bool(
        smtp_backend
        and email_host_configured
        and email_port_configured
        and email_host_user_configured
        and email_host_password_configured
        and default_from_email_configured
    )
    mail_delivery_configured = bool(
        default_from_email_configured
        and (smtp_config_complete or _is_dev_mail_backend(backend))
    )

    warnings: list[str] = []

    if master_enabled and not smtp_config_complete:
        warnings.append("Email OTP is enabled but SMTP configuration is incomplete.")

    if login_setting and not master_enabled:
        warnings.append(
            "AUTH_SECURITY_EMAIL_OTP_LOGIN_ENABLED is on but AUTH_SECURITY_EMAIL_OTP_ENABLED is off."
        )

    if reset_setting and not master_enabled:
        warnings.append(
            "AUTH_SECURITY_EMAIL_OTP_PASSWORD_RESET_ENABLED is on but AUTH_SECURITY_EMAIL_OTP_ENABLED is off."
        )

    if not default_from_email_configured:
        warnings.append(
            "DEFAULT_FROM_EMAIL is missing or invalid. Use a domain address such as no-reply@utascompanion.com."
        )

    if not getattr(settings, "DEBUG", True) and _is_dev_mail_backend(backend):
        warnings.append(
            "Non-SMTP email backend (console/locmem) detected while DEBUG is off. Use SMTP in production."
        )
    elif master_enabled and _is_dev_mail_backend(backend):
        warnings.append(
            "Email OTP is enabled but EMAIL_BACKEND is not SMTP. Configure smtp.EmailBackend for production delivery."
        )

    return {
        "email_backend": backend.split(".")[-1] if backend else "unset",
        "email_host_configured": email_host_configured,
        "email_port_configured": email_port_configured,
        "email_host_user_configured": email_host_user_configured,
        "email_host_password_configured": email_host_password_configured,
        "default_from_email_configured": default_from_email_configured,
        "smtp_config_complete": smtp_config_complete,
        "mail_delivery_configured": mail_delivery_configured,
        "smtp_readiness_label": "Ready" if smtp_config_complete else "Incomplete",
        "email_otp_enabled": master_enabled,
        "login_otp_setting_enabled": login_setting,
        "password_reset_otp_setting_enabled": reset_setting,
        "login_otp_enabled": email_otp_login_enabled(),
        "password_reset_otp_enabled": email_otp_password_reset_enabled(),
        "masked_from_email": _mask_email(from_email),
        "masked_host": _mask_host(host) or "not configured",
        "masked_host_user": _mask_email(host_user) if host_user else "",
        "warnings": warnings,
    }
