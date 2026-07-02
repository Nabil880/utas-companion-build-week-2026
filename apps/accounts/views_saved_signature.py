from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.models import UserSavedSignature
from apps.accounts.saved_signature import (
    SavedSignatureValidationError,
    create_or_replace_saved_signature,
    deactivate_saved_signature,
    dismiss_saved_signature_prompt,
    get_active_saved_signature,
    should_show_saved_signature_prompt,
    user_can_manage_saved_approval_signature,
)


def _require_saved_signature_access(user):
    if not user_can_manage_saved_approval_signature(user):
        raise PermissionDenied("You do not have access to saved approval signatures.")


@login_required
def saved_approval_signature_view(request):
    _require_saved_signature_access(request.user)
    active = get_active_saved_signature(request.user)

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "deactivate":
            if deactivate_saved_signature(request.user, actor=request.user):
                messages.success(request, "Approval signature deactivated.")
            else:
                messages.info(request, "No active approval signature to deactivate.")
            return redirect("saved_approval_signature")

        if action in ("save", "replace"):
            uploaded = request.FILES.get("signature")
            drawn = (request.POST.get("signature_data") or "").strip()
            source_type = (
                UserSavedSignature.SOURCE_UPLOADED
                if uploaded
                else UserSavedSignature.SOURCE_DRAWN
            )
            try:
                had_active = active is not None
                create_or_replace_saved_signature(
                    request.user,
                    uploaded_file=uploaded,
                    drawn_signature_data=drawn if not uploaded else None,
                    source_type=source_type,
                    actor=request.user,
                )
            except SavedSignatureValidationError as exc:
                messages.error(request, str(exc))
                return redirect("saved_approval_signature")
            if had_active or action == "replace":
                messages.success(request, "Approval signature replaced.")
            else:
                messages.success(request, "Approval signature saved.")
            return redirect("saved_approval_signature")

    return render(
        request,
        "accounts/saved_approval_signature.html",
        {
            "active_signature": active,
        },
    )


@login_required
@require_POST
def saved_approval_signature_dismiss_prompt(request):
    _require_saved_signature_access(request.user)
    dismiss_saved_signature_prompt(request)
    next_url = request.POST.get("next") or request.META.get("HTTP_REFERER") or ""
    if next_url and next_url.startswith("/"):
        return redirect(next_url)
    return redirect("dashboard_home")
