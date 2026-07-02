"""HoU/HoD saved approval signature (SIG-H2-1A)."""

from __future__ import annotations

import base64
import re
from pathlib import Path

from django.contrib.auth.models import AbstractBaseUser
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import UserSavedSignature
from apps.accounts.role_resolution import user_effective_role_in
from apps.workflows.audit_log import create_audit_log

MAX_SIGNATURE_BYTES = 2 * 1024 * 1024
SESSION_PROMPT_DISMISSED_KEY = "saved_signature_prompt_dismissed"


class SavedSignatureError(Exception):
    """Base error for saved signature operations."""


class SavedSignaturePermissionError(SavedSignatureError):
    """User may not manage saved signatures."""


class SavedSignatureValidationError(SavedSignatureError):
    """Invalid or missing signature payload."""


class NoActiveSavedSignatureError(SavedSignatureError):
    """No active saved signature exists for the user."""


def user_can_manage_saved_approval_signature(user: AbstractBaseUser | None) -> bool:
    """HoU, HoD, and superuser may manage a saved approval signature."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    return user_effective_role_in(user, "HOU", "HOD")


def get_active_saved_signature(user: AbstractBaseUser | None) -> UserSavedSignature | None:
    if not user or not getattr(user, "is_authenticated", False):
        return None
    return (
        UserSavedSignature.objects.filter(user=user, is_active=True)
        .select_related("user")
        .order_by("-created_at")
        .first()
    )


def user_has_active_saved_signature(user: AbstractBaseUser | None) -> bool:
    return get_active_saved_signature(user) is not None


def should_show_saved_signature_prompt(request) -> bool:
    """Non-blocking dashboard prompt for eligible users without an active signature."""
    user = getattr(request, "user", None)
    if not user_can_manage_saved_approval_signature(user):
        return False
    if user_has_active_saved_signature(user):
        return False
    return not request.session.get(SESSION_PROMPT_DISMISSED_KEY)


def dismiss_saved_signature_prompt(request) -> None:
    request.session[SESSION_PROMPT_DISMISSED_KEY] = True


def _decode_signature_bytes(
    *,
    uploaded_file=None,
    drawn_signature_data: str | None = None,
) -> tuple[bytes, str]:
    if uploaded_file is not None:
        size = getattr(uploaded_file, "size", 0) or 0
        if size > MAX_SIGNATURE_BYTES:
            raise SavedSignatureValidationError("Signature file is too large (max 2 MB).")
        content_type = (getattr(uploaded_file, "content_type", "") or "").lower()
        if content_type and not content_type.startswith("image/"):
            raise SavedSignatureValidationError("Please upload a PNG or JPEG image.")
        try:
            uploaded_file.seek(0)
            raw = uploaded_file.read()
            uploaded_file.seek(0)
        except Exception as exc:
            raise SavedSignatureValidationError("Unable to read uploaded signature file.") from exc
        if not raw:
            raise SavedSignatureValidationError("Uploaded signature file is empty.")
        if len(raw) > MAX_SIGNATURE_BYTES:
            raise SavedSignatureValidationError("Signature file is too large (max 2 MB).")
        name = getattr(uploaded_file, "name", "") or "signature.png"
        suffix = Path(name).suffix.lower()
        if suffix in (".jpg", ".jpeg"):
            fname = "signature.jpg"
        elif suffix == ".png":
            fname = "signature.png"
        else:
            # Sniff PNG/JPEG magic bytes when content-type/name are unreliable.
            if raw[:8] == b"\x89PNG\r\n\x1a\n":
                fname = "signature.png"
            elif raw[:3] == b"\xff\xd8\xff":
                fname = "signature.jpg"
            else:
                raise SavedSignatureValidationError("Please upload a PNG or JPEG image.")
        return raw, fname

    data_url = (drawn_signature_data or "").strip()
    if not data_url:
        raise SavedSignatureValidationError("Draw your signature or upload an image.")

    if data_url.startswith("data:image"):
        match = re.match(
            r"data:image/(png|jpeg|jpg);base64,(.+)",
            data_url,
            re.IGNORECASE | re.DOTALL,
        )
        if not match:
            raise SavedSignatureValidationError("Invalid signature image format. Use PNG or JPEG.")
        try:
            raw = base64.b64decode(match.group(2))
        except Exception as exc:
            raise SavedSignatureValidationError("Invalid signature encoding.") from exc
        ext = match.group(1).lower()
        fname = "signature.jpg" if ext in ("jpeg", "jpg") else "signature.png"
    else:
        try:
            raw = base64.b64decode(data_url)
        except Exception as exc:
            raise SavedSignatureValidationError("Invalid signature data.") from exc
        fname = "signature.png"

    if len(raw) < 32:
        raise SavedSignatureValidationError("Signature is too small.")
    if len(raw) > MAX_SIGNATURE_BYTES:
        raise SavedSignatureValidationError("Signature image is too large (max 2 MB).")
    return raw, fname


@transaction.atomic
def create_or_replace_saved_signature(
    user: AbstractBaseUser,
    *,
    uploaded_file=None,
    drawn_signature_data: str | None = None,
    source_type: str,
    actor: AbstractBaseUser | None = None,
) -> UserSavedSignature:
    actor = actor or user
    if not user_can_manage_saved_approval_signature(user):
        raise SavedSignaturePermissionError("You do not have permission to manage a saved approval signature.")
    if source_type not in (
        UserSavedSignature.SOURCE_UPLOADED,
        UserSavedSignature.SOURCE_DRAWN,
    ):
        raise SavedSignatureValidationError("Invalid signature source type.")

    raw, filename = _decode_signature_bytes(
        uploaded_file=uploaded_file,
        drawn_signature_data=drawn_signature_data,
    )
    previous = (
        UserSavedSignature.objects.select_for_update()
        .filter(user=user, is_active=True)
        .order_by("-created_at")
        .first()
    )
    if previous:
        previous.is_active = False
        previous.updated_by = actor
        previous.save(update_fields=["is_active", "updated_at", "updated_by"])

    saved = UserSavedSignature.objects.create(
        user=user,
        signature_image=ContentFile(raw, name=filename),
        source_type=source_type,
        is_active=True,
        created_by=actor,
        updated_by=actor,
    )
    action = "USER_SIGNATURE_UPDATED" if previous else "USER_SIGNATURE_CREATED"
    payload = {
        "user_id": user.pk,
        "saved_signature_id": saved.pk,
        "source_type": source_type,
    }
    if previous:
        payload["previous_saved_signature_id"] = previous.pk
    create_audit_log(
        actor,
        action,
        "UserSavedSignature",
        saved.pk,
        after=payload,
    )
    return saved


@transaction.atomic
def deactivate_saved_signature(user: AbstractBaseUser, *, actor: AbstractBaseUser | None = None) -> bool:
    actor = actor or user
    if not user_can_manage_saved_approval_signature(user):
        raise SavedSignaturePermissionError("You do not have permission to manage a saved approval signature.")
    active = (
        UserSavedSignature.objects.select_for_update()
        .filter(user=user, is_active=True)
        .order_by("-created_at")
        .first()
    )
    if not active:
        return False
    active.is_active = False
    active.updated_by = actor
    active.save(update_fields=["is_active", "updated_at", "updated_by"])
    create_audit_log(
        actor,
        "USER_SIGNATURE_DEACTIVATED",
        "UserSavedSignature",
        active.pk,
        after={
            "user_id": user.pk,
            "saved_signature_id": active.pk,
        },
    )
    return True


def snapshot_saved_signature_to_content_file(user: AbstractBaseUser) -> ContentFile:
    """Return a copy of the active saved signature bytes for approval snapshots."""
    saved = get_active_saved_signature(user)
    if not saved or not saved.signature_image:
        raise NoActiveSavedSignatureError("No saved approval signature is on file.")
    saved.signature_image.open("rb")
    try:
        data = saved.signature_image.read()
    finally:
        saved.signature_image.close()
    if not data:
        raise NoActiveSavedSignatureError("No saved approval signature is on file.")
    name = Path(saved.signature_image.name).name or "signature.png"
    return ContentFile(data, name=name)


def mark_saved_signature_used(
    user: AbstractBaseUser,
    *,
    module: str,
    entity_type: str,
    entity_id,
    approval_role: str,
    actor: AbstractBaseUser | None = None,
) -> UserSavedSignature:
    """Record usage for audit and update last_used_at (future module integrations)."""
    actor = actor or user
    saved = get_active_saved_signature(user)
    if not saved:
        raise NoActiveSavedSignatureError("No saved approval signature is on file.")
    saved.last_used_at = timezone.now()
    saved.save(update_fields=["last_used_at", "updated_at"])
    create_audit_log(
        actor,
        "USER_SIGNATURE_USED_FOR_APPROVAL",
        "UserSavedSignature",
        saved.pk,
        after={
            "user_id": user.pk,
            "saved_signature_id": saved.pk,
            "source_type": saved.source_type,
            "module": module,
            "entity_type": entity_type,
            "entity_id": str(entity_id),
            "approval_role": approval_role,
        },
    )
    return saved
