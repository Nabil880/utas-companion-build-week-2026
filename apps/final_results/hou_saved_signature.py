"""HoU saved approval signature integration for Course Grade Analysis (SIG-H2-1B)."""

from __future__ import annotations

from django.core.files.base import ContentFile

from apps.accounts.models import UserSavedSignature
from apps.accounts.saved_signature import (
    NoActiveSavedSignatureError,
    SavedSignatureValidationError,
    create_or_replace_saved_signature,
    get_active_saved_signature,
    mark_saved_signature_used,
    snapshot_saved_signature_to_content_file,
    user_has_active_saved_signature,
)
from apps.final_results.signature_utils import attach_signature_from_request


def _assign_hou_signature_image(offering, content_file) -> None:
    prev = offering.hou_signature_image
    if prev:
        prev.delete(save=False)
    offering.hou_signature_image = content_file


def maybe_bootstrap_saved_signature_from_request(user, request) -> bool:
    """
    After a successful canvas/upload HoU approval, save the first central signature.
    Does nothing when an active saved signature already exists.
    """
    if user_has_active_saved_signature(user):
        return False
    uploaded = request.FILES.get("signature")
    data_url = (request.POST.get("signature_data") or "").strip()
    if not uploaded and not data_url:
        return False
    source_type = (
        UserSavedSignature.SOURCE_UPLOADED
        if uploaded
        else UserSavedSignature.SOURCE_DRAWN
    )
    try:
        create_or_replace_saved_signature(
            user,
            uploaded_file=uploaded if uploaded else None,
            drawn_signature_data=data_url if not uploaded else None,
            source_type=source_type,
            actor=user,
        )
    except SavedSignatureValidationError:
        return False
    return True


def attach_hou_signature_for_approval(request, offering) -> tuple[str | None, bool]:
    """
    Attach HoU signature to the offering for approval.

    Returns (error_message, bootstrapped_central_signature).
    When the HoU has an active saved signature, snapshots it and ignores request input.
    """
    user = request.user
    if get_active_saved_signature(user):
        try:
            content_file = snapshot_saved_signature_to_content_file(user)
        except NoActiveSavedSignatureError:
            return "No saved approval signature is on file.", False
        _assign_hou_signature_image(offering, content_file)
        mark_saved_signature_used(
            user,
            module="final_results",
            entity_type="FinalResultsOffering",
            entity_id=offering.pk,
            approval_role="HOU",
            actor=user,
        )
        return None, False

    sig_err = attach_signature_from_request(request, offering, "hou_signature_image")
    if sig_err:
        return sig_err, False

    bootstrapped = maybe_bootstrap_saved_signature_from_request(user, request)
    return None, bootstrapped
