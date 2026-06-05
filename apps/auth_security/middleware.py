"""
Restrict authenticated users who must enroll in MFA (AUTH-SEC-5).
"""

from __future__ import annotations

from django.contrib import messages
from django.shortcuts import redirect
from django.urls import reverse

from .mfa_policy import (
    mfa_policy_mandates_enrollment,
    user_has_enabled_mfa,
)

MFA_ENROLLMENT_MESSAGE = (
    "Multi-factor authentication is required for your account before you can continue."
)

_ALLOWED_PATH_PREFIXES = (
    "/accounts/login",
    "/accounts/logout",
    "/accounts/security",
    "/accounts/set-password",
    "/accounts/password-reset",
    "/static/",
    "/media/",
    "/admin/login",
)


class MandatoryMFAEnrollmentMiddleware:
    """Redirect policy-bound users without MFA to enrollment routes only."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user and user.is_authenticated:
            if user_has_enabled_mfa(user):
                response = self.get_response(request)
                return response
            if mfa_policy_mandates_enrollment(user):
                path = request.path or ""
                if not self._path_allowed(path):
                    if not request.session.get("_authsec_mfa_enroll_msg"):
                        messages.warning(request, MFA_ENROLLMENT_MESSAGE)
                        request.session["_authsec_mfa_enroll_msg"] = True
                        request.session.modified = True
                    return redirect(reverse("account_security"))
        return self.get_response(request)

    @staticmethod
    def _path_allowed(path: str) -> bool:
        return any(path.startswith(prefix) for prefix in _ALLOWED_PATH_PREFIXES)
