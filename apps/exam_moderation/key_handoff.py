"""
Legacy in-app secure access-key handoff (EM-SEC-2).

Retired in EM-SEC-4D. Revocation helpers remain for historical grant cleanup.
New uploads use ExamModerationPackageSecret (EM-SEC-4B).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

from .models import SecureExamPaper, SecureExamPaperAccessGrant, SecureExamPaperKeyHandoff
from .paper_access import exam_paper_version_from_kind
from .secure_papers import SecurePaperAccessError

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
    """Retired (EM-SEC-4D). Do not call for new secure uploads."""
    raise RuntimeError(
        "In-app key handoff is retired. Use ExamModerationPackageSecret instead."
    )


@transaction.atomic
def pickup_handoff_key(handoff: SecureExamPaperKeyHandoff) -> str:
    """Retired (EM-SEC-4D). Historical pickup is not permitted."""
    raise SecurePaperAccessError(
        "In-app key handoff has been retired. Use the shared package key provided by the lecturer."
    )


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
    """Retired (EM-SEC-4D)."""
    return []


def build_recipient_handoff_cards(user: User, req: ExamModerationRequest) -> list[dict]:
    """Retired (EM-SEC-4D)."""
    return []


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
