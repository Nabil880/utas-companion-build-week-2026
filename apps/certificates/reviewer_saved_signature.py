"""HoU/HoD saved approval signature integration for Certificates (SIG-H2-1C)."""

from __future__ import annotations

from apps.accounts.saved_signature import (
    NoActiveSavedSignatureError,
    get_active_saved_signature,
    mark_saved_signature_used,
    snapshot_saved_signature_to_content_file,
)
from apps.certificates.models import CertificateRequest

MISSING_SAVED_SIGNATURE_MESSAGE = (
    "Add your saved approval signature before approving certificates."
)


def _assign_signature_image(cert_request: CertificateRequest, field_name: str, content_file) -> None:
    prev = getattr(cert_request, field_name)
    if prev:
        prev.delete(save=False)
    setattr(cert_request, field_name, content_file)


def _attach_reviewer_signature_for_approval(
    user,
    cert_request: CertificateRequest,
    *,
    field_name: str,
    approval_role: str,
) -> str | None:
    """
    Snapshot active saved signature onto the certificate request.

    Returns a staff-facing error message when no active saved signature exists.
    """
    if not get_active_saved_signature(user):
        return MISSING_SAVED_SIGNATURE_MESSAGE
    try:
        content_file = snapshot_saved_signature_to_content_file(user)
    except NoActiveSavedSignatureError:
        return MISSING_SAVED_SIGNATURE_MESSAGE
    _assign_signature_image(cert_request, field_name, content_file)
    mark_saved_signature_used(
        user,
        module="certificates",
        entity_type="CertificateRequest",
        entity_id=cert_request.pk,
        approval_role=approval_role,
        actor=user,
    )
    return None


def attach_hou_signature_for_approval(user, cert_request: CertificateRequest) -> str | None:
    return _attach_reviewer_signature_for_approval(
        user,
        cert_request,
        field_name="hou_signature_image",
        approval_role="HOU",
    )


def attach_hod_signature_for_approval(user, cert_request: CertificateRequest) -> str | None:
    return _attach_reviewer_signature_for_approval(
        user,
        cert_request,
        field_name="hod_signature_image",
        approval_role="HOD",
    )
