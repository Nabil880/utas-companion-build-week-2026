"""Account security and MFA views (AUTH-SEC-2)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.utils import timezone
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from apps.auth_security.mfa_policy import (
    clear_mfa_setup_required_session,
    mfa_required_for_user,
    record_mfa_disable_blocked_event,
)
from apps.auth_security.mfa_services import (
    MFA_GENERIC_FAILURE,
    SESSION_MFA_PENDING_SECRET,
    SESSION_MFA_RECOVERY_CODES_ONCE,
    SESSION_PENDING_MFA_BACKEND,
    build_totp_uri,
    clear_mfa_verify_failures,
    clear_pending_mfa_session,
    disable_mfa_for_user,
    enable_mfa_for_user,
    generate_totp_secret,
    get_or_create_mfa_setting,
    get_pending_mfa_user,
    mfa_globally_enabled,
    record_mfa_event,
    record_mfa_verify_failure,
    regenerate_recovery_codes,
    user_has_mfa_enabled,
    verify_and_consume_recovery_code,
    verify_totp_code,
    verify_totp_for_user,
)
from apps.auth_security.models import AuthSecurityEvent
from apps.auth_security.overview import build_auth_security_overview_context, staff_security_context
from apps.auth_security.services import record_login_success

from .views import _complete_login_after_auth


@login_required
@require_http_methods(["GET"])
def account_security(request):
    if not mfa_globally_enabled():
        messages.info(request, "Multi-factor authentication is not available on this deployment.")
    return render(
        request,
        "accounts/security.html",
        staff_security_context(request.user),
    )


@login_required
@require_http_methods(["GET"])
def auth_security_overview(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    return render(
        request,
        "accounts/auth_security_overview.html",
        build_auth_security_overview_context(request.user),
    )


@login_required
@require_POST
def auth_security_send_test_email(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    from apps.auth_security.email_test import send_security_test_email

    ok, message = send_security_test_email(request.user, request=request)
    if ok:
        messages.success(request, message)
    else:
        messages.error(request, message)
    return redirect("auth_security_overview")


@login_required
@require_http_methods(["GET", "POST"])
def mfa_setup(request):
    if not mfa_globally_enabled():
        return redirect("account_security")
    if user_has_mfa_enabled(request.user):
        messages.info(request, "Multi-factor authentication is already enabled.")
        return redirect("account_security")

    if request.method == "GET":
        secret = generate_totp_secret()
        request.session[SESSION_MFA_PENDING_SECRET] = secret
        request.session.modified = True
        record_mfa_event(
            AuthSecurityEvent.EVENT_MFA_SETUP_STARTED,
            request=request,
            user=request.user,
        )
        return render(
            request,
            "accounts/mfa_setup.html",
            {
                "manual_secret": secret,
                "otpauth_uri": build_totp_uri(request.user, secret),
            },
        )

    secret = request.session.get(SESSION_MFA_PENDING_SECRET)
    code = (request.POST.get("totp_code") or "").strip()
    if not secret:
        messages.error(request, "Your setup session expired. Start again.")
        return redirect("mfa_setup")

    if not verify_totp_code(secret, code):
        record_mfa_event(
            AuthSecurityEvent.EVENT_MFA_SETUP_FAILED,
            request=request,
            user=request.user,
        )
        messages.error(request, MFA_GENERIC_FAILURE)
        return render(
            request,
            "accounts/mfa_setup.html",
            {
                "manual_secret": secret,
                "otpauth_uri": build_totp_uri(request.user, secret),
            },
        )

    _setting, codes = enable_mfa_for_user(request.user, plain_secret=secret)
    request.session.pop(SESSION_MFA_PENDING_SECRET, None)
    request.session[SESSION_MFA_RECOVERY_CODES_ONCE] = codes
    clear_mfa_setup_required_session(request.session)
    request.session.modified = True
    record_mfa_event(
        AuthSecurityEvent.EVENT_MFA_ENABLED,
        request=request,
        user=request.user,
        metadata={"recovery_codes_remaining": len(codes)},
    )
    messages.success(request, "Multi-factor authentication is now enabled.")
    return redirect("mfa_recovery_codes")


@login_required
@require_http_methods(["GET", "POST"])
def mfa_recovery_codes(request):
    if not user_has_mfa_enabled(request.user):
        return redirect("account_security")

    if request.method == "GET":
        codes = request.session.pop(SESSION_MFA_RECOVERY_CODES_ONCE, None)
        if codes:
            request.session.modified = True
        return render(
            request,
            "accounts/mfa_recovery_codes.html",
            {
                "recovery_codes": codes or [],
                "show_once": bool(codes),
                **staff_security_context(request.user),
            },
        )

    if not request.POST.get("confirm_regenerate"):
        messages.error(request, "Confirm that you want new recovery codes.")
        return redirect("mfa_recovery_codes")

    codes = regenerate_recovery_codes(request.user)
    request.session[SESSION_MFA_RECOVERY_CODES_ONCE] = codes
    request.session.modified = True
    record_mfa_event(
        AuthSecurityEvent.EVENT_MFA_RECOVERY_CODES_REGENERATED,
        request=request,
        user=request.user,
        metadata={"recovery_codes_remaining": len(codes)},
    )
    messages.warning(
        request,
        "New recovery codes were generated. Previous unused codes no longer work.",
    )
    return redirect("mfa_recovery_codes")


@login_required
@require_http_methods(["GET", "POST"])
def mfa_disable(request):
    if not user_has_mfa_enabled(request.user):
        return redirect("account_security")

    if mfa_required_for_user(request.user):
        record_mfa_disable_blocked_event(request=request, user=request.user)
        messages.error(
            request,
            "MFA is required by the current security policy and cannot be disabled for this account.",
        )
        return redirect("account_security")

    if request.method == "GET":
        return render(request, "accounts/mfa_disable.html", staff_security_context(request.user))

    code = (request.POST.get("verification_code") or "").strip()
    recovery = (request.POST.get("recovery_code") or "").strip()
    setting = get_or_create_mfa_setting(request.user)
    ok = False
    if recovery:
        ok = verify_and_consume_recovery_code(setting, recovery)
        if ok:
            record_mfa_event(
                AuthSecurityEvent.EVENT_MFA_RECOVERY_CODE_USED,
                request=request,
                user=request.user,
                metadata={"context": "disable_mfa"},
            )
    elif code:
        ok = verify_totp_for_user(request.user, code)

    if not ok:
        messages.error(request, MFA_GENERIC_FAILURE)
        return render(request, "accounts/mfa_disable.html", staff_security_context(request.user))

    disable_mfa_for_user(request.user)
    request.session.pop(SESSION_MFA_PENDING_SECRET, None)
    request.session.modified = True
    record_mfa_event(
        AuthSecurityEvent.EVENT_MFA_DISABLED,
        request=request,
        user=request.user,
    )
    messages.success(request, "Multi-factor authentication has been disabled.")
    return redirect("account_security")


@require_http_methods(["GET", "POST"])
def mfa_verify_login(request):
    user = get_pending_mfa_user(request.session)
    if not user:
        messages.error(request, "Your sign-in session expired. Please sign in again.")
        return redirect("login")

    from apps.auth_security.mfa_services import check_mfa_verify_allowed

    if request.method == "GET":
        return render(request, "accounts/mfa_verify.html", {})

    allowed, block_msg = check_mfa_verify_allowed(request, user)
    if not allowed:
        messages.error(request, block_msg)
        return render(request, "accounts/mfa_verify.html", {})

    code = (request.POST.get("totp_code") or "").strip()
    recovery = (request.POST.get("recovery_code") or "").strip()
    setting = get_or_create_mfa_setting(user)
    verified = False
    used_recovery = False

    if recovery:
        verified = verify_and_consume_recovery_code(setting, recovery)
        used_recovery = verified
    elif code:
        verified = verify_totp_for_user(user, code)

    if not verified:
        record_mfa_verify_failure(request, user)
        messages.error(request, MFA_GENERIC_FAILURE)
        return render(request, "accounts/mfa_verify.html", {})

    backend = request.session.get(
        SESSION_PENDING_MFA_BACKEND,
        "django.contrib.auth.backends.ModelBackend",
    )
    clear_pending_mfa_session(request.session)
    clear_mfa_verify_failures(user)
    setting.last_verified_at = timezone.now()
    setting.save(update_fields=["last_verified_at", "updated_at"])

    from django.contrib.auth import login

    login(request, user, backend=backend)
    record_login_success(request, user.username, user)
    if used_recovery:
        record_mfa_event(
            AuthSecurityEvent.EVENT_MFA_RECOVERY_CODE_USED,
            request=request,
            user=user,
            metadata={"context": "login", "recovery_codes_remaining": setting.recovery_codes_remaining},
        )
    record_mfa_event(
        AuthSecurityEvent.EVENT_MFA_VERIFICATION_SUCCESS,
        request=request,
        user=user,
    )
    return _complete_login_after_auth(request, user)
