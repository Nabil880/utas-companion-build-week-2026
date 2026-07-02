"""
Views for public student signing on official advising forms (W3C).
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.accounts.role_policy import user_may_use_advising
from apps.advising.access import actions_for_user, can_manage_action
from apps.advising.advisory_audit_docx import artifact_file_bytes
from apps.advising.advisory_form_docx import (
    AdvisoryFormDocxError,
    generate_final_advisory_form_docx,
    get_existing_final_official_form_docx,
)
from apps.advising.advisory_form_public_sign import (
    PUBLIC_SIGN_INVALID_MESSAGE,
    PublicSignTokenError,
    build_public_form_summary,
    can_create_public_sign_link,
    create_public_sign_token,
    get_active_public_sign_token,
    get_public_sign_token_by_raw,
    record_student_public_form_signature,
    revoke_public_sign_token,
    validate_public_sign_token,
)
from apps.advising.advisory_audit_signoff import signature_file_from_request
from apps.advising.models import AdvisingAction


def _guard_advising(user):
    if not user_may_use_advising(user):
        raise PermissionDenied("You do not have permission to use advising.")


@login_required
@require_http_methods(["POST"])
def advising_public_sign_link_create(request, action_id):
    _guard_advising(request.user)
    action = get_object_or_404(
        AdvisingAction.objects.select_related("student", "owner"),
        pk=action_id,
    )
    if not can_manage_action(request.user, action):
        raise PermissionDenied("You do not have permission to manage this action.")
    try:
        result = create_public_sign_token(action=action, actor=request.user)
    except PermissionDenied:
        raise
    public_url = request.build_absolute_uri(result.public_path)
    request.session[f"advising_public_sign_url_{action.pk}"] = public_url
    messages.success(request, "Student signing link created. Copy the link below and share it with the student.")
    return redirect("advising_action_detail", action_id=action.pk)


@login_required
@require_http_methods(["POST"])
def advising_public_sign_link_revoke(request, action_id):
    _guard_advising(request.user)
    action = get_object_or_404(
        AdvisingAction.objects.select_related("student", "owner"),
        pk=action_id,
    )
    if not can_manage_action(request.user, action):
        raise PermissionDenied("You do not have permission to manage this action.")
    if revoke_public_sign_token(action=action, actor=request.user):
        request.session.pop(f"advising_public_sign_url_{action.pk}", None)
        messages.success(request, "Student signing link revoked.")
    else:
        messages.info(request, "No active student signing link to revoke.")
    return redirect("advising_action_detail", action_id=action.pk)


@login_required
def advising_official_form_docx_final_download(request, action_id):
    _guard_advising(request.user)
    action = get_object_or_404(
        actions_for_user(request.user).select_related(
            "student",
            "advisor_signature_artifact",
            "student_signature_artifact",
        ),
        pk=action_id,
    )
    if not can_manage_action(request.user, action):
        raise PermissionDenied("You do not have permission to download this document.")
    if not action.student_signed_at:
        raise PermissionDenied("Final DOCX is available after the student has signed.")

    try:
        document = generate_final_advisory_form_docx(action=action, actor=request.user)
    except AdvisoryFormDocxError as exc:
        messages.error(request, exc.user_message)
        return redirect("advising_action_detail", action_id=action.pk)

    content = artifact_file_bytes(document.artifact)
    if not content:
        messages.error(request, "Generated document file is missing.")
        return redirect("advising_action_detail", action_id=action.pk)

    filename = document.artifact.original_name or "official_form_final.docx"
    response = HttpResponse(
        content,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@require_http_methods(["GET", "POST"])
def advising_public_student_sign(request, token):
    sign_token = get_public_sign_token_by_raw(token)
    if not sign_token:
        return render(
            request,
            "advising/public_student_sign.html",
            {"invalid_link": True, "invalid_message": PUBLIC_SIGN_INVALID_MESSAGE},
            status=404,
        )

    action = sign_token.action

    if sign_token.used_at or action.student_signed_at:
        summary = build_public_form_summary(action)
        return render(
            request,
            "advising/public_student_sign.html",
            {
                "already_signed": True,
                "summary": summary,
                "signed_at": action.student_signed_at or sign_token.used_at,
            },
        )

    try:
        validate_public_sign_token(sign_token)
    except PublicSignTokenError:
        return render(
            request,
            "advising/public_student_sign.html",
            {"invalid_link": True, "invalid_message": PUBLIC_SIGN_INVALID_MESSAGE},
            status=404,
        )

    if action.status == AdvisingAction.STATUS_CANCELLED or not action.advisor_signed_at:
        return render(
            request,
            "advising/public_student_sign.html",
            {"invalid_link": True, "invalid_message": PUBLIC_SIGN_INVALID_MESSAGE},
            status=404,
        )

    summary = build_public_form_summary(action)

    if request.method == "POST":
        sig_file = signature_file_from_request(request)
        if not sig_file:
            messages.error(request, "Draw your signature or upload an image file.")
        else:
            try:
                record_student_public_form_signature(token=sign_token, signature_file=sig_file)
                return render(
                    request,
                    "advising/public_student_sign.html",
                    {"signed_success": True, "summary": summary},
                )
            except (PublicSignTokenError, ValidationError) as exc:
                user_message = getattr(exc, "user_message", None) or str(exc)
                if isinstance(exc, PublicSignTokenError):
                    return render(
                        request,
                        "advising/public_student_sign.html",
                        {"invalid_link": True, "invalid_message": PUBLIC_SIGN_INVALID_MESSAGE},
                        status=404,
                    )
                messages.error(request, user_message)

    return render(
        request,
        "advising/public_student_sign.html",
        {
            "summary": summary,
            "advisor_signed_at": action.advisor_signed_at,
            "form_action": reverse("advising_public_student_sign", args=[token]),
        },
    )
