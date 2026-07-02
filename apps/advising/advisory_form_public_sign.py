"""
Public student signing for official advising forms (W3C).
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.auth_security.hashing import hash_identifier
from apps.artifacts.models import Artifact

from .access import can_manage_action
from .action_services import _log_action_event, change_action_status
from .advisory_audit_signoff import signature_file_from_request
from .advisory_form_docx import generate_final_advisory_form_docx
from .advisory_form_registry import form_key_for_action, get_form_definition, is_official_form_action
from .models import AdvisingAction, AdvisingActionAuditLog, AdvisingActionPublicSignToken

ARTIFACT_TYPE_STUDENT_SIGNATURE = "ADVISING_ACTION_STUDENT_SIGNATURE"
TOKEN_HASH_NAMESPACE = "advising_public_sign"

PUBLIC_SIGN_INVALID_MESSAGE = "This signing link is no longer valid."


class PublicSignTokenError(Exception):
    """Raised when a public signing token cannot be used."""

    def __init__(self, *, user_message: str = PUBLIC_SIGN_INVALID_MESSAGE, detail: str = ""):
        self.user_message = user_message
        self.detail = detail
        super().__init__(detail or user_message)


@dataclass
class PublicSignTokenResult:
    token: AdvisingActionPublicSignToken
    raw_token: str
    public_path: str


def hash_public_sign_token(raw_token: str) -> str:
    return hash_identifier(raw_token.strip(), namespace=TOKEN_HASH_NAMESPACE)


def _token_ttl_days() -> int:
    return max(1, int(getattr(settings, "ADVISING_PUBLIC_SIGN_TOKEN_TTL_DAYS", 14)))


def can_create_public_sign_link(*, user, action: AdvisingAction) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not can_manage_action(user, action):
        return False
    if not is_official_form_action(action):
        return False
    if action.status != AdvisingAction.STATUS_ADVISOR_SIGNED:
        return False
    if action.status == AdvisingAction.STATUS_CANCELLED:
        return False
    if not action.advisor_signed_at:
        return False
    if action.student_signed_at or action.student_signature_artifact_id:
        return False
    return True


def get_active_public_sign_token(action: AdvisingAction) -> AdvisingActionPublicSignToken | None:
    now = timezone.now()
    return (
        AdvisingActionPublicSignToken.objects.filter(
            action=action,
            revoked_at__isnull=True,
            used_at__isnull=True,
            expires_at__gt=now,
        )
        .order_by("-created_at", "-id")
        .first()
    )


def _revoke_active_tokens(*, action: AdvisingAction, actor, note: str = "") -> list[int]:
    now = timezone.now()
    active = AdvisingActionPublicSignToken.objects.filter(
        action=action,
        revoked_at__isnull=True,
        used_at__isnull=True,
        expires_at__gt=now,
    )
    revoked_ids = []
    for token in active:
        token.revoked_at = now
        token.revoked_by = actor
        token.save(update_fields=["revoked_at", "revoked_by"])
        revoked_ids.append(token.pk)
        _log_action_event(
            action=action,
            actor=actor,
            event_type=AdvisingActionAuditLog.ACTION_PUBLIC_LINK_REVOKED,
            new_value={"action_id": action.pk, "token_id": token.pk},
            note=note,
        )
    return revoked_ids


@transaction.atomic
def create_public_sign_token(*, action: AdvisingAction, actor) -> PublicSignTokenResult:
    if not can_create_public_sign_link(user=actor, action=action):
        raise PermissionDenied("You cannot create a student signing link for this action.")

    action = AdvisingAction.objects.select_for_update().get(pk=action.pk)
    _revoke_active_tokens(action=action, actor=actor, note="Replaced by new public signing link.")

    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_public_sign_token(raw_token)
    expires_at = timezone.now() + timezone.timedelta(days=_token_ttl_days())
    token = AdvisingActionPublicSignToken.objects.create(
        token_hash=token_hash,
        action=action,
        created_by=actor,
        expires_at=expires_at,
    )
    _log_action_event(
        action=action,
        actor=actor,
        event_type=AdvisingActionAuditLog.ACTION_PUBLIC_LINK_CREATED,
        new_value={
            "action_id": action.pk,
            "action_type": action.action_type,
            "form_template_key": action.form_template_key,
            "token_id": token.pk,
            "expires_at": expires_at.isoformat(),
        },
    )
    public_path = f"/advising/public/sign/{raw_token}/"
    return PublicSignTokenResult(token=token, raw_token=raw_token, public_path=public_path)


@transaction.atomic
def revoke_public_sign_token(*, action: AdvisingAction, actor) -> bool:
    if not can_create_public_sign_link(user=actor, action=action):
        raise PermissionDenied("You cannot revoke the student signing link for this action.")
    action = AdvisingAction.objects.select_for_update().get(pk=action.pk)
    revoked = _revoke_active_tokens(action=action, actor=actor, note="Revoked by advisor.")
    return bool(revoked)


def get_public_sign_token_by_raw(raw_token: str) -> AdvisingActionPublicSignToken | None:
    if not raw_token or not raw_token.strip():
        return None
    token_hash = hash_public_sign_token(raw_token)
    return (
        AdvisingActionPublicSignToken.objects.select_related(
            "action",
            "action__student",
            "action__owner",
            "action__advisor_signature_artifact",
            "action__student_signature_artifact",
        )
        .filter(token_hash=token_hash)
        .first()
    )


def validate_public_sign_token(token: AdvisingActionPublicSignToken) -> None:
    now = timezone.now()
    if token.revoked_at:
        raise PublicSignTokenError(detail="Token revoked.")
    if token.used_at:
        raise PublicSignTokenError(detail="Token already used.")
    if token.expires_at <= now:
        raise PublicSignTokenError(detail="Token expired.")


def get_valid_public_sign_token(raw_token: str) -> AdvisingActionPublicSignToken:
    token = get_public_sign_token_by_raw(raw_token)
    if not token:
        raise PublicSignTokenError(detail="Token not found.")
    validate_public_sign_token(token)
    return token


def public_sign_action_eligible(action: AdvisingAction) -> bool:
    if not is_official_form_action(action):
        return False
    if action.status == AdvisingAction.STATUS_CANCELLED:
        return False
    if not action.advisor_signed_at:
        return False
    if action.student_signed_at or action.student_signature_artifact_id:
        return False
    return action.status == AdvisingAction.STATUS_ADVISOR_SIGNED


def build_public_form_summary(action: AdvisingAction) -> dict:
    form_key = form_key_for_action(action)
    definition = get_form_definition(form_key) if form_key else {}
    payload = dict(action.structured_payload_json or {})
    rows = []
    for field in definition.get("text_fields", ()):
        value = payload.get(field, "")
        if value in (None, "", False):
            continue
        rows.append({"key": field, "label": field.replace("_", " ").title(), "value": str(value)})
    for key in definition.get("checkbox_keys", ()):
        if key not in payload:
            continue
        rows.append(
            {
                "key": key,
                "label": key.replace("_", " ").title(),
                "value": "Yes" if payload.get(key) else "No",
            }
        )
    return {
        "form_label": definition.get("label", action.get_action_type_display()),
        "rows": rows,
        "student_name": payload.get("student_name") or action.typed_student_name or action.student.student_name,
        "student_id": payload.get("student_id") or action.student.student_id,
        "advisor_name": payload.get("advisor_name") or action.typed_advisor_name or "",
    }


@transaction.atomic
def record_student_public_form_signature(
    *,
    token: AdvisingActionPublicSignToken,
    signature_file,
) -> AdvisingAction:
    if not signature_file:
        raise ValidationError("Draw your signature or upload an image file.")

    token = AdvisingActionPublicSignToken.objects.select_for_update().get(pk=token.pk)
    validate_public_sign_token(token)

    action = AdvisingAction.objects.select_for_update().select_related("student", "owner").get(pk=token.action_id)
    if not public_sign_action_eligible(action):
        raise PublicSignTokenError(detail=f"Action not eligible: status={action.status}")

    if action.student_signature_artifact_id or action.student_signed_at:
        raise PublicSignTokenError(detail="Student already signed.")

    payload_before = dict(action.structured_payload_json or {})
    sig_artifact = Artifact.objects.create(
        artifact_type=ARTIFACT_TYPE_STUDENT_SIGNATURE,
        uploaded_by=action.owner,
        file=signature_file,
        original_name=getattr(signature_file, "name", "signature.png") or "signature.png",
        metadata={
            "action_id": action.pk,
            "student_id": action.student.student_id,
            "form_template_key": action.form_template_key,
            "public_sign_token_id": token.pk,
            "signed_via": "public_link",
        },
    )
    now = timezone.now()
    action.student_signature_artifact = sig_artifact
    action.student_signed_at = now
    action.save(
        update_fields=[
            "student_signature_artifact",
            "student_signed_at",
            "updated_at",
        ]
    )
    token.used_at = now
    token.save(update_fields=["used_at"])

    change_action_status(
        action=action,
        actor=action.owner,
        status=AdvisingAction.STATUS_COMPLETED,
        note="Student signed via public link.",
    )

    _log_action_event(
        action=action,
        actor=action.owner,
        event_type=AdvisingActionAuditLog.ACTION_STUDENT_SIGNED,
        new_value={
            "action_id": action.pk,
            "action_type": action.action_type,
            "student_id": action.student.student_id,
            "student_signed_at": now.isoformat(),
            "signed_via": "public_link",
            "token_id": token.pk,
        },
        note="Student signed via public link.",
    )

    action.refresh_from_db()
    if dict(action.structured_payload_json or {}) != payload_before:
        raise ValidationError("Form payload was unexpectedly modified during student signing.")

    generate_final_advisory_form_docx(action=action, actor=action.owner)
    return action
