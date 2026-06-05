"""Email OTP login step-up (AUTH-SEC-4)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import login
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from apps.auth_security.email_otp import (
    EmailOTPSendError,
    GENERIC_OTP_FAILURE,
    SESSION_PENDING_EMAIL_OTP_BACKEND,
    clear_pending_email_otp_session,
    get_pending_email_otp_challenge,
    resend_email_otp_challenge,
    verify_email_otp_challenge,
)
from .views import _complete_login_after_auth


@require_http_methods(["GET", "POST"])
def email_otp_verify_login(request):
    user, challenge = get_pending_email_otp_challenge(request.session)
    if not user or not challenge:
        messages.error(request, "Your sign-in session expired. Please sign in again.")
        return redirect("login")

    if request.method == "GET":
        return render(request, "accounts/email_otp_verify.html", {})

    code = (request.POST.get("otp_code") or "").strip()
    if verify_email_otp_challenge(challenge, code, request=request):
        backend = request.session.get(
            SESSION_PENDING_EMAIL_OTP_BACKEND,
            "django.contrib.auth.backends.ModelBackend",
        )
        clear_pending_email_otp_session(request.session)
        login(request, user, backend=backend)
        return _complete_login_after_auth(request, user, username=user.username)

    messages.error(request, GENERIC_OTP_FAILURE)
    return render(request, "accounts/email_otp_verify.html", {})


@require_POST
def email_otp_resend_login(request):
    user, challenge = get_pending_email_otp_challenge(request.session)
    if not user or not challenge:
        messages.error(request, "Your sign-in session expired. Please sign in again.")
        return redirect("login")
    try:
        resend_email_otp_challenge(challenge, request=request)
        messages.info(request, "A new verification code has been sent to your email.")
    except EmailOTPSendError as exc:
        messages.error(request, str(exc))
    return redirect("email_otp_verify_login")


@require_POST
def email_otp_cancel_login(request):
    from apps.auth_security.email_otp import cancel_email_otp_challenge

    _user, challenge = get_pending_email_otp_challenge(request.session)
    if challenge:
        cancel_email_otp_challenge(challenge)
    clear_pending_email_otp_session(request.session)
    messages.info(request, "Sign-in cancelled.")
    return redirect("login")
