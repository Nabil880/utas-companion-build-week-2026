"""
Secure exam paper storage, grants, and integration helpers (EM-SEC-1).
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from .models import SecureExamPaper, SecureExamPaperAccessGrant  # noqa: F401
from .secure_papers import (
    SecurePaperAccessError,
    build_aad_context,
    decrypt_exam_file_with_access_key,
    encrypt_exam_file,
    fingerprint_access_key,
    generate_access_secret,
    storage_unwrap_dek,
    storage_wrap_dek,
    wrap_dek,
)

if TYPE_CHECKING:
    from .models import ExamModerationRequest


def secure_exam_paper_upload_to(instance, filename: str) -> str:
    rid = instance.moderation_request_id or "pending"
    ver = instance.version or 1
    token = secrets.token_hex(8)
    return f"exam_moderation/secure_papers/{rid}/v{ver}/{token}.bin"


SECURE_SUBMISSION_FILE_KINDS = ("exam_paper_v1", "exam_paper_v2", "key_answers")


def exam_paper_version_from_kind(file_kind: str) -> int:
    if file_kind == "exam_paper_v1":
        return SecureExamPaper.VERSION_EXAM_1
    if file_kind == "exam_paper_v2":
        return SecureExamPaper.VERSION_EXAM_2
    if file_kind == "key_answers":
        return SecureExamPaper.VERSION_KEY_ANSWERS
    raise ValueError(file_kind)


def secure_submission_file_kind(file_kind: str) -> bool:
    return file_kind in SECURE_SUBMISSION_FILE_KINDS


def get_active_secure_paper(req: ExamModerationRequest, version: int) -> SecureExamPaper | None:
    return (
        SecureExamPaper.objects.filter(
            moderation_request=req,
            version=version,
            is_active=True,
        )
        .order_by("-uploaded_at")
        .first()
    )


def has_exam_paper_v1(req: ExamModerationRequest) -> bool:
    if get_active_secure_paper(req, SecureExamPaper.VERSION_EXAM_1):
        return True
    art = req.exam_paper_artifact
    return bool(art and art.file)


def has_exam_paper_v2(req: ExamModerationRequest) -> bool:
    if get_active_secure_paper(req, SecureExamPaper.VERSION_EXAM_2):
        return True
    art = req.exam_paper_version_2_artifact
    return bool(art and art.file)


def has_key_answers(req: ExamModerationRequest) -> bool:
    if get_active_secure_paper(req, SecureExamPaper.VERSION_KEY_ANSWERS):
        return True
    art = req.supporting_documents_artifact
    return bool(art and art.file)


def is_encrypted_exam_paper(req: ExamModerationRequest, version: int) -> bool:
    return get_active_secure_paper(req, version) is not None


def is_encrypted_submission_file(req: ExamModerationRequest, file_kind: str) -> bool:
    if not secure_submission_file_kind(file_kind):
        return False
    return is_encrypted_exam_paper(req, exam_paper_version_from_kind(file_kind))


def read_legacy_artifact_bytes(artifact) -> bytes:
    artifact.file.open("rb")
    try:
        return artifact.file.read()
    finally:
        artifact.file.close()


def read_exam_paper_plain_bytes_approved(req: ExamModerationRequest, version: int = 1) -> bytes:
    """Decrypt for MODERATION_APPROVED export paths (server storage wrap, not user access key)."""
    paper = get_active_secure_paper(req, version)
    if not paper:
        art = req.exam_paper_artifact if version == 1 else req.exam_paper_version_2_artifact
        if not art or not art.file:
            raise SecurePaperAccessError("Exam paper is not available.")
        return read_legacy_artifact_bytes(art)
    paper.encrypted_file.open("rb")
    try:
        ciphertext = paper.encrypted_file.read()
    finally:
        paper.encrypted_file.close()
    from .secure_papers import decrypt_exam_file_with_dek

    dek = storage_unwrap_dek(
        bytes(paper.storage_wrap_nonce),
        bytes(paper.storage_wrapped_dek),
        paper.pk,
    )
    return decrypt_exam_file_with_dek(
        ciphertext,
        dek=dek,
        nonce=bytes(paper.file_nonce),
        aad_context=paper.aad_context,
    )


def _revoke_grants_for_paper(
    paper: SecureExamPaper,
    *,
    revoked_by: User | None,
    reason: str,
) -> int:
    from .key_handoff import revoke_pending_handoffs_for_paper

    revoke_pending_handoffs_for_paper(paper, revoked_by=revoked_by)
    now = timezone.now()
    qs = SecureExamPaperAccessGrant.objects.filter(secure_paper=paper, status="ACTIVE")
    count = qs.count()
    qs.update(
        status="REVOKED",
        revoked_by=revoked_by,
        revoked_at=now,
        revoked_reason=reason[:255],
    )
    return count


@transaction.atomic
def revoke_access_grants_for_request(
    req: ExamModerationRequest,
    *,
    revoked_by: User | None,
    reason: str,
    roles: tuple[str, ...] | None = None,
) -> tuple[list[int], list[int]]:
    """Revoke active reviewer grants; return (grant_ids, revoked_handoff_ids)."""
    from .key_handoff import revoke_pending_handoffs_for_request

    handoff_ids = revoke_pending_handoffs_for_request(req, roles=roles)
    grant_ids: list[int] = []
    papers = SecureExamPaper.objects.filter(moderation_request=req, is_active=True)
    for paper in papers:
        qs = SecureExamPaperAccessGrant.objects.filter(secure_paper=paper, status="ACTIVE")
        if roles:
            qs = qs.filter(role__in=roles)
        grant_ids.extend(list(qs.values_list("pk", flat=True)))
        now = timezone.now()
        qs.update(
            status="REVOKED",
            revoked_by=revoked_by,
            revoked_at=now,
            revoked_reason=reason[:255],
        )
    return grant_ids, handoff_ids


def create_access_grant(
    paper: SecureExamPaper,
    *,
    role: str,
    recipient: User | None,
    created_by: User,
    dek: bytes,
    access_key: str | None = None,
    create_handoff: bool = True,
) -> tuple[SecureExamPaperAccessGrant, str]:
    """Persist grant metadata; return (grant, plaintext_key_once)."""
    key = access_key or generate_access_secret()
    salt = secrets.token_bytes(16)
    wrap_nonce, wrapped = wrap_dek(dek, key, salt, paper.pk)
    grant = SecureExamPaperAccessGrant.objects.create(
        secure_paper=paper,
        recipient=recipient,
        role=role,
        status="ACTIVE",
        key_fingerprint=fingerprint_access_key(key, salt),
        salt=salt,
        wrap_nonce=wrap_nonce,
        wrapped_dek=wrapped,
        created_by=created_by,
    )
    if (
        create_handoff
        and recipient
        and role
        in (
            SecureExamPaperAccessGrant.ROLE_MODERATOR,
            SecureExamPaperAccessGrant.ROLE_PROGRAM_COORDINATOR,
        )
    ):
        from .key_handoff import create_key_handoff

        req = paper.moderation_request
        create_key_handoff(
            req=req,
            paper=paper,
            grant=grant,
            recipient=recipient,
            role=role,
            created_by=created_by,
            access_key=key,
        )
    return grant, key


@transaction.atomic
def store_encrypted_exam_paper_upload(
    req: ExamModerationRequest,
    *,
    version: int,
    plain_bytes: bytes,
    original_filename: str,
    content_type: str,
    uploaded_by: User,
    reviewer_role: str,
    reviewer: User | None,
) -> tuple[SecureExamPaper, str]:
    """
    Replace active paper for version, encrypt at rest, create reviewer access grant.
    Returns (paper, one_time_access_key).
    """
    aad_context = build_aad_context(request_id=req.pk, version=version)
    payload = encrypt_exam_file(plain_bytes, aad_context=aad_context)

    for old in SecureExamPaper.objects.filter(
        moderation_request=req, version=version, is_active=True
    ):
        _revoke_grants_for_paper(old, revoked_by=uploaded_by, reason="replaced")
        old.is_active = False
        old.superseded_at = timezone.now()
        old.save(update_fields=["is_active", "superseded_at"])

    paper = SecureExamPaper(
        moderation_request=req,
        version=version,
        original_filename=original_filename,
        content_type=content_type or "application/pdf",
        file_nonce=payload.nonce,
        aad_context=aad_context,
        uploaded_by=uploaded_by,
        is_active=True,
    )
    paper.encrypted_file.save(
        f"exam_moderation/secure_papers/{req.pk}/v{version}/pending.bin",
        ContentFile(payload.ciphertext),
        save=False,
    )
    paper.save()

    storage_nonce, storage_wrapped = storage_wrap_dek(payload.dek, paper.pk)
    paper.storage_wrap_nonce = storage_nonce
    paper.storage_wrapped_dek = storage_wrapped
    paper.save(update_fields=["storage_wrap_nonce", "storage_wrapped_dek"])

    _, access_key = create_access_grant(
        paper,
        role=reviewer_role,
        recipient=reviewer,
        created_by=uploaded_by,
        dek=payload.dek,
    )
    return paper, access_key


def decrypt_with_grant(
    grant: SecureExamPaperAccessGrant,
    access_key: str,
) -> bytes:
    paper = grant.secure_paper
    paper.encrypted_file.open("rb")
    try:
        ciphertext = paper.encrypted_file.read()
    finally:
        paper.encrypted_file.close()
    return decrypt_exam_file_with_access_key(grant, paper, access_key, ciphertext)


def user_may_use_grant(user: User, req: ExamModerationRequest, grant: SecureExamPaperAccessGrant) -> bool:
    if grant.status != "ACTIVE":
        return False
    if grant.role == "MODERATOR":
        return req.moderator_id == user.id
    if grant.role == "PROGRAM_COORDINATOR":
        return req.program_coordinator_id == user.id
    if grant.role == "LECTURER_OWNER":
        return req.owner_id == user.id
    return False


def find_active_grant_for_unlock(
    paper: SecureExamPaper,
    user: User,
    req: ExamModerationRequest,
) -> SecureExamPaperAccessGrant | None:
    qs = SecureExamPaperAccessGrant.objects.filter(
        secure_paper=paper,
        status="ACTIVE",
    )
    if user.id == req.moderator_id:
        qs = qs.filter(role="MODERATOR")
    elif user.id == req.program_coordinator_id:
        qs = qs.filter(role="PROGRAM_COORDINATOR")
    else:
        return None
    return qs.order_by("-created_at").first()


from .workflow_status import PC_REVIEW_ACCESS_KEY_STATUSES


def user_may_access_secure_submission_files(user: User, req: ExamModerationRequest) -> bool:
    """Moderator or assigned Program Coordinator (including superuser when assigned)."""
    return user.id in {req.program_coordinator_id, req.moderator_id}


@transaction.atomic
def issue_pc_review_access_keys(
    req: ExamModerationRequest,
    *,
    created_by: User,
) -> list[tuple[int, str, int]]:
    """
    Issue fresh PROGRAM_COORDINATOR grants for all active secure papers.
    Returns (paper_id, handoff_id, version) tuples for audit (no plaintext keys).
    """
    revoke_access_grants_for_request(
        req,
        revoked_by=created_by,
        reason="pc_review_key_issue",
        roles=(SecureExamPaperAccessGrant.ROLE_PROGRAM_COORDINATOR,),
    )
    from .key_handoff import latest_handoff_for_paper_role

    results: list[tuple[int, int, int]] = []
    for paper in SecureExamPaper.objects.filter(moderation_request=req, is_active=True):
        dek = storage_unwrap_dek(
            bytes(paper.storage_wrap_nonce),
            bytes(paper.storage_wrapped_dek),
            paper.pk,
        )
        create_access_grant(
            paper,
            role=SecureExamPaperAccessGrant.ROLE_PROGRAM_COORDINATOR,
            recipient=req.program_coordinator,
            created_by=created_by,
            dek=dek,
        )
        handoff = latest_handoff_for_paper_role(
            paper, SecureExamPaperAccessGrant.ROLE_PROGRAM_COORDINATOR
        )
        if handoff:
            results.append((paper.pk, handoff.pk, paper.version))
    return results
