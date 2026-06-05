"""Django system checks for email OTP readiness (AUTH-SEC-4.1)."""

from django.core.checks import Warning, register

from .email_readiness import get_email_otp_readiness


@register()
def check_email_otp_configuration(app_configs, **kwargs):
    readiness = get_email_otp_readiness()
    return [
        Warning(message, id="auth_security.W001")
        for message in readiness.get("warnings", [])
    ]
