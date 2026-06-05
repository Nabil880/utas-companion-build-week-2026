"""
In-app secure access-key handoff (EM-SEC-2).

Plaintext keys exist only transiently during envelope creation and one-time pickup.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

from .models import SecureExamPaper, SecureExamPaperAccessGrant, SecureExamPaperKeyHandoff
from .paper_access import exam_paper_version_from_kind
from .secure_papers import SecurePaperAccessError, seal_access_key_for_handoff, unseal_access_key_from_handoff

if TYPE_CHECKING:
    from .models import ExamModerationRequest


def secure_document_label(version: int) -> str:
    if version == SecureExamPaper.VERSION_KEY_ANSWERS:
        return "Key answers / marking scheme"
    if version == SecureExamPaper.VERSION_EXAM_2:
        return "Exam paper — Version 2"
    return "Exam paper — Version 1"


def file_kind_from_version(version: int) -> str:
    if version == SecureExamPaper.VERSION_EXAM_2:
        return "exam_paper_v2"
    if version == SecureExamPaper.VERSION_KEY_ANSWERS:
        return "key_answers"
    return "exam_paper_v1"


HANDOFF_STATUS_LABELS = {
    SecureExamPaperKeyHandoff.STATUS_PENDING: "Pending pickup",
    SecureExamPaperKeyHandoff.STATUS_PICKED_UP: "Picked up",
    SecureExamPaperKeyHandoff.STATUS_EXPIRED: "Expired",
    SecureExamPaperKeyHandoff.STATUS_REVOKED: "Revoked",
}


def user_may_pickup_handoff(user: User, req: ExamModerationRequest, handoff: SecureExamPaperKeyHandoff) -> bool:
    if handoff.recipient_id != user.id:
        return False
    if handoff.role == SecureExamPaperAccessGrant.ROLE_MODERATOR:
        return req.moderator_id == user.id
    if handoff.role == SecureExamPaperAccessGrant.ROLE_PROGRAM_COORDINATOR:
        return req.program_coordinator_id == user.id
    return False


def _revoke_handoffs_qs(qs, *, revoked_by: User | None = None) -> list[int]:
    now = timezone.now()
    ids = list(qs.filter(status=SecureExamPaperKeyHandoff.STATUS_PENDING).values_list("pk", flat=True))
    if not ids:
        return []
    qs.filter(pk__in=ids).update(
        status=SecureExamPaperKeyHandoff.STATUS_REVOKED,
        revoked_at=now,
        sealed_nonce=None,
        sealed_key_blob=None,
    )
    return ids


def revoke_pending_handoffs_for_paper(
    paper: SecureExamPaper,
    *,
    revoked_by: User | None = None,
) -> list[int]:
    return _revoke_handoffs_qs(
        SecureExamPaperKeyHandoff.objects.filter(secure_exam_paper=paper),
        revoked_by=revoked_by,
    )


def revoke_pending_handoffs_for_request(
    req: ExamModerationRequest,
    *,
    roles: tuple[str, ...] | None = None,
) -> list[int]:
    qs = SecureExamPaperKeyHandoff.objects.filter(moderation_request=req)
    if roles:
        qs = qs.filter(role__in=roles)
    return _revoke_handoffs_qs(qs)


@transaction.atomic
def create_key_handoff(
    *,
    req: ExamModerationRequest,
    paper: SecureExamPaper,
    grant: SecureExamPaperAccessGrant,
    recipient: User,
    role: str,
    created_by: User,
    access_key: str,
) -> SecureExamPaperKeyHandoff:
    handoff = SecureExamPaperKeyHandoff.objects.create(
        moderation_request=req,
        secure_exam_paper=paper,
        access_grant=grant,
        recipient=recipient,
        created_by=created_by,
        role=role,
        status=SecureExamPaperKeyHandoff.STATUS_PENDING,
        paper_version=paper.version,
    )
    nonce, sealed = seal_access_key_for_handoff(access_key, handoff.pk)
    handoff.sealed_nonce = nonce
    handoff.sealed_key_blob = sealed
    handoff.save(update_fields=["sealed_nonce", "sealed_key_blob"])
    return handoff


@transaction.atomic
def pickup_handoff_key(handoff: SecureExamPaperKeyHandoff) -> str:
    if handoff.status != SecureExamPaperKeyHandoff.STATUS_PENDING:
        raise SecurePaperAccessError("This secure key is no longer available.")
    if not handoff.sealed_nonce or not handoff.sealed_key_blob:
        raise SecurePaperAccessError("This secure key is no longer available.")
    if handoff.access_grant.status != SecureExamPaperAccessGrant.STATUS_ACTIVE:
        raise SecurePaperAccessError("This secure key is no longer available.")
    if not handoff.secure_exam_paper.is_active:
        raise SecurePaperAccessError("This secure key is no longer available.")

    access_key = unseal_access_key_from_handoff(
        bytes(handoff.sealed_nonce),
        bytes(handoff.sealed_key_blob),
        handoff.pk,
    )
    now = timezone.now()
    handoff.status = SecureExamPaperKeyHandoff.STATUS_PICKED_UP
    handoff.picked_up_at = now
    handoff.sealed_nonce = None
    handoff.sealed_key_blob = None
    handoff.save(update_fields=["status", "picked_up_at", "sealed_nonce", "sealed_key_blob"])
    return access_key


def latest_handoff_for_paper_role(
    paper: SecureExamPaper,
    role: str,
) -> SecureExamPaperKeyHandoff | None:
    return (
        SecureExamPaperKeyHandoff.objects.filter(
            secure_exam_paper=paper,
            role=role,
        )
        .order_by("-created_at")
        .first()
    )


def build_lecturer_handoff_status(req: ExamModerationRequest) -> list[dict]:
    """Status rows for lecturer edit page (no key material)."""
    rows: list[dict] = []
    for version in (
        SecureExamPaper.VERSION_EXAM_1,
        SecureExamPaper.VERSION_EXAM_2,
        SecureExamPaper.VERSION_KEY_ANSWERS,
    ):
        from .paper_access import get_active_secure_paper

        paper = get_active_secure_paper(req, version)
        if not paper:
            continue
        handoff = latest_handoff_for_paper_role(
            paper, SecureExamPaperAccessGrant.ROLE_MODERATOR
        )
        if not handoff:
            rows.append(
                {
                    "label": secure_document_label(version),
                    "status_code": "none",
                    "status_label": "No in-app handoff (assign moderator or re-upload)",
                    "recipient_label": "",
                }
            )
            continue
        recipient_label = ""
        if req.moderator_id:
            recipient_label = getattr(
                getattr(req.moderator, "staff_profile", None), "name", None
            ) or req.moderator.get_username()
        rows.append(
            {
                "label": secure_document_label(version),
                "status_code": handoff.status.lower(),
                "status_label": HANDOFF_STATUS_LABELS.get(handoff.status, handoff.status),
                "recipient_label": recipient_label,
            }
        )
    return rows


def build_recipient_handoff_cards(user: User, req: ExamModerationRequest) -> list[dict]:
    from django.urls import reverse

    pending = SecureExamPaperKeyHandoff.objects.filter(
        moderation_request=req,
        recipient=user,
        status=SecureExamPaperKeyHandoff.STATUS_PENDING,
    ).select_related("secure_exam_paper")
    cards: list[dict] = []
    for handoff in pending:
        if not user_may_pickup_handoff(user, req, handoff):
            continue
        file_kind = file_kind_from_version(handoff.paper_version)
        cards.append(
            {
                "handoff_id": handoff.pk,
                "label": secure_document_label(handoff.paper_version),
                "file_kind": file_kind,
                "pickup_url": reverse(
                    "exam_moderation_key_handoff_pickup",
                    args=[req.pk, file_kind, handoff.pk],
                ),
                "unlock_url": reverse(
                    "exam_moderation_exam_paper_unlock",
                    args=[req.pk, file_kind],
                ),
            }
        )
    return cards


def handoff_audit_payload(handoff: SecureExamPaperKeyHandoff, req: ExamModerationRequest) -> dict:
    return {
        "moderation_request_id": req.pk,
        "secure_exam_paper_id": handoff.secure_exam_paper_id,
        "grant_id": handoff.access_grant_id,
        "handoff_id": handoff.pk,
        "role": handoff.role,
        "recipient_user_id": handoff.recipient_id,
        "paper_version": handoff.paper_version,
        "status": handoff.status,
        "course_code": req.course_code,
    }


def validate_handoff_file_kind(handoff: SecureExamPaperKeyHandoff, file_kind: str) -> bool:
    expected = exam_paper_version_from_kind(file_kind)
    return handoff.paper_version == expected
