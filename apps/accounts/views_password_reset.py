"""Password reset via email OTP (AUTH-SEC-4)."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from apps.auth_security.email_otp import (
    EmailOTPSendError,
    GENERIC_OTP_FAILURE,
    GENERIC_PASSWORD_RESET_ACK,
    SESSION_PASSWORD_RESET_CHALLENGE_ID,
    SESSION_PASSWORD_RESET_USER_ID,
    clear_password_reset_session,
    create_and_send_email_otp,
    email_otp_password_reset_enabled,
    invalidate_password_reset_challenges,
    record_email_otp_event,
    resolve_user_for_password_reset,
    resend_email_otp_challenge,
    verify_email_otp_challenge,
)
from apps.auth_security.models import AuthEmailOTPChallenge, AuthSecurityEvent

User = get_user_model()


def _get_reset_challenge(request):
    challenge_id = request.session.get(SESSION_PASSWORD_RESET_CHALLENGE_ID)
    user_id = request.session.get(SESSION_PASSWORD_RESET_USER_ID)
    if not challenge_id or not user_id:
        return None, None
    try:
        user = User.objects.get(pk=user_id, is_active=True)
        challenge = AuthEmailOTPChallenge.objects.get(
            pk=challenge_id,
            user=user,
            purpose=AuthEmailOTPChallenge.PURPOSE_PASSWORD_RESET,
        )
    except (User.DoesNotExist, AuthEmailOTPChallenge.DoesNotExist):
        clear_password_reset_session(request.session)
        return None, None
    return user, challenge


@require_http_methods(["GET", "POST"])
def password_reset_request(request):
    if not email_otp_password_reset_enabled():
        messages.error(request, "Password reset is not available.")
        return redirect("login")

    if request.method == "GET":
        return render(request, "accounts/password_reset_request.html")

    identifier = (request.POST.get("identifier") or "").strip()
    user = resolve_user_for_password_reset(identifier)
    if user and (user.email or "").strip():
        try:
            challenge = create_and_send_email_otp(
                user,
                AuthEmailOTPChallenge.PURPOSE_PASSWORD_RESET,
                request=request,
            )
            request.session[SESSION_PASSWORD_RESET_CHALLENGE_ID] = challenge.pk
            request.session.modified = True
            record_email_otp_event(
                AuthSecurityEvent.EVENT_PASSWORD_RESET_REQUESTED,
                request=request,
                user=user,
                metadata={"challenge_id": challenge.pk},
            )
        except EmailOTPSendError:
            pass
        except Exception:
            pass

    messages.success(request, GENERIC_PASSWORD_RESET_ACK)
    return redirect("password_reset_verify")


@require_http_methods(["GET", "POST"])
def password_reset_verify(request):
    if not email_otp_password_reset_enabled():
        return redirect("login")

    challenge_id = request.session.get(SESSION_PASSWORD_RESET_CHALLENGE_ID)
    if not challenge_id and request.method == "GET":
        return redirect("password_reset_request")

    if request.method == "GET":
        return render(request, "accounts/password_reset_verify.html")

    try:
        challenge = AuthEmailOTPChallenge.objects.get(pk=challenge_id)
    except AuthEmailOTPChallenge.DoesNotExist:
        messages.error(request, GENERIC_OTP_FAILURE)
        return redirect("password_reset_request")

    code = (request.POST.get("otp_code") or "").strip()
    if verify_email_otp_challenge(challenge, code, request=request):
        request.session[SESSION_PASSWORD_RESET_USER_ID] = challenge.user_id
        request.session[SESSION_PASSWORD_RESET_CHALLENGE_ID] = challenge.pk
        request.session.modified = True
        record_email_otp_event(
            AuthSecurityEvent.EVENT_PASSWORD_RESET_VERIFIED,
            request=request,
            user=challenge.user,
            metadata={"challenge_id": challenge.pk},
        )
        return redirect("password_reset_confirm")

    record_email_otp_event(
        AuthSecurityEvent.EVENT_PASSWORD_RESET_FAILED,
        request=request,
        user=challenge.user,
        metadata={"challenge_id": challenge.pk, "stage": "verify"},
    )
    messages.error(request, GENERIC_OTP_FAILURE)
    return render(request, "accounts/password_reset_verify.html")


@require_POST
def password_reset_resend(request):
    challenge_id = request.session.get(SESSION_PASSWORD_RESET_CHALLENGE_ID)
    if not challenge_id:
        return redirect("password_reset_request")
    try:
        challenge = AuthEmailOTPChallenge.objects.get(pk=challenge_id)
        resend_email_otp_challenge(challenge, request=request)
        messages.info(request, "A new verification code has been sent.")
    except EmailOTPSendError as exc:
        messages.error(request, str(exc))
    return redirect("password_reset_verify")


@require_http_methods(["GET", "POST"])
def password_reset_confirm(request):
    if not email_otp_password_reset_enabled():
        return redirect("login")

    user, challenge = _get_reset_challenge(request)
    if not user or not challenge or challenge.status != AuthEmailOTPChallenge.STATUS_VERIFIED:
        messages.error(request, "Your reset session expired. Please start again.")
        return redirect("password_reset_request")

    if request.method == "GET":
        return render(request, "accounts/password_reset_confirm.html")

    new = (request.POST.get("new_password") or "").strip()
    confirm = (request.POST.get("confirm_password") or "").strip()
    if not new or len(new) < 8:
        messages.error(request, "Password must be at least 8 characters.")
        return render(request, "accounts/password_reset_confirm.html")
    if new != confirm:
        messages.error(request, "Passwords do not match.")
        return render(request, "accounts/password_reset_confirm.html")
    try:
        validate_password(new, user=user)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return render(request, "accounts/password_reset_confirm.html")

    user.set_password(new)
    user.save()
    invalidate_password_reset_challenges(user)
    clear_password_reset_session(request.session)
    record_email_otp_event(
        AuthSecurityEvent.EVENT_PASSWORD_RESET_COMPLETED,
        request=request,
        user=user,
    )
    messages.success(request, "Your password has been updated. You can sign in now.")
    return redirect("login")
