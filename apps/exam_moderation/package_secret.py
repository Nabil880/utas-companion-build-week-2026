"""
Shared package secret for Exam Moderation secure uploads (EM-SEC-4B).

One secret per moderation request unlocks all active secure files for authorized
moderator/PC actors. Plaintext secret is shown once to the lecturer only.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

from .models import ExamModerationPackageSecret, SecureExamPaper, SecureExamPaperAccessGrant
from .paper_access import has_exam_paper_v1, has_exam_paper_v2, has_key_answers
from .secure_papers import (
    SecurePaperAccessError,
    decrypt_exam_file_with_package_secret,
    fingerprint_access_key,
    generate_access_secret,
    seal_package_secret_for_server,
    storage_unwrap_dek,
    unseal_package_secret_from_server,
    verify_access_key,
    wrap_dek,
)

if TYPE_CHECKING:
    from .models import ExamModerationRequest


def get_package_secret(req: ExamModerationRequest) -> ExamModerationPackageSecret | None:
    return ExamModerationPackageSecret.objects.filter(moderation_request=req).first()


def uses_shared_package_secret(req: ExamModerationRequest) -> bool:
    pkg = get_package_secret(req)
    return bool(pkg and pkg.access_model == ExamModerationPackageSecret.ACCESS_SHARED_SECRET)


def has_active_secure_uploads(req: ExamModerationRequest) -> bool:
    return SecureExamPaper.objects.filter(moderation_request=req, is_active=True).exists()


def package_key_required_for_submit(req: ExamModerationRequest) -> bool:
    """True when encrypted submission files exist but no shared package key is configured."""
    return has_active_secure_uploads(req) and not uses_shared_package_secret(req)


def package_key_revealed_for_submit(req: ExamModerationRequest) -> bool:
    """Legacy: owner_key_revealed_at flag. No longer gates submit (EM-UPLOAD-ENCRYPT-H1)."""
    pkg = get_package_secret(req)
    if not pkg or pkg.access_model != ExamModerationPackageSecret.ACCESS_SHARED_SECRET:
        return False
    return bool(pkg.owner_key_revealed_at)


def submit_post_includes_new_uploads(request) -> bool:
    files = getattr(request, "FILES", None)
    if not files:
        return False
    return bool(
        files.get("supporting_file") or files.get("file") or files.get("version_2_file")
    )


def submit_to_moderator_package_gate_satisfied(req: ExamModerationRequest) -> bool:
    """Package upload/key requirements for secure-upload moderation requests (no ack gate)."""
    if not has_active_secure_uploads(req):
        return True
    if req.number_of_students_enrolled is None:
        return False
    if not has_key_answers(req) or not has_exam_paper_v1(req):
        return False
    if req.number_of_students_enrolled > 20 and not has_exam_paper_v2(req):
        return False
    if package_key_required_for_submit(req):
        return False
    return True


_UPLOAD_ENCRYPT_SUBMIT_BLOCKER = (
    "Upload and encrypt the exam files first before submitting to the moderator."
)


def submit_to_moderator_gate_prompt(req: ExamModerationRequest) -> str | None:
    if not has_active_secure_uploads(req):
        return None
    if submit_to_moderator_package_gate_satisfied(req):
        return None
    if package_key_required_for_submit(req):
        return _UPLOAD_ENCRYPT_SUBMIT_BLOCKER
    return _UPLOAD_ENCRYPT_SUBMIT_BLOCKER


def build_submit_to_moderator_gate_context(req: ExamModerationRequest) -> dict:
    has_secure = has_active_secure_uploads(req)
    gate_satisfied = submit_to_moderator_package_gate_satisfied(req)
    pkg = get_package_secret(req)
    return {
        "submit_to_moderator_package_gate_satisfied": gate_satisfied,
        "submit_to_moderator_disabled": bool(has_secure and not gate_satisfied),
        "submit_to_moderator_gate_prompt": submit_to_moderator_gate_prompt(req),
        # Legacy context keys — templates no longer use acknowledgement UI (EM-UPLOAD-ENCRYPT-H1).
        "package_secret_acknowledged": package_key_revealed_for_submit(req),
        "package_secret_needs_acknowledgement": bool(
            pkg
            and pkg.access_model == ExamModerationPackageSecret.ACCESS_SHARED_SECRET
            and not pkg.owner_key_revealed_at
        ),
    }


def submit_to_moderator_blocked_reason(
    req: ExamModerationRequest,
    user: User,
    request,
) -> str | None:
    del user  # reserved for future owner checks; submit view already enforces owner
    if submit_post_includes_new_uploads(request):
        return _UPLOAD_ENCRYPT_SUBMIT_BLOCKER
    if not has_active_secure_uploads(req):
        return None
    if req.number_of_students_enrolled is None:
        return "Please enter and save the number of enrolled students before submitting to the moderator."
    if not has_key_answers(req):
        return "Please upload the key answers / marking scheme PDF before submitting to the moderator."
    if not has_exam_paper_v1(req):
        return "Please upload the exam paper PDF before submitting to the moderator."
    if req.number_of_students_enrolled > 20 and not has_exam_paper_v2(req):
        return (
            "Because the enrolled student count is above 20, please upload both exam paper "
            "Version 1 and Version 2 before submitting to the moderator."
        )
    if package_key_required_for_submit(req):
        return _UPLOAD_ENCRYPT_SUBMIT_BLOCKER
    return None


def _clear_owner_key_acknowledgement(pkg: ExamModerationPackageSecret) -> None:
    """Legacy owner_key_revealed_* fields — cleared on rotate; not used for submit gating."""
    pkg.owner_key_revealed_at = None
    pkg.owner_key_revealed_by = None


@transaction.atomic
def mark_owner_package_key_revealed(
    req: ExamModerationRequest,
    user: User,
    *,
    audit_fn,
) -> bool:
    """
    Legacy acknowledgement helper (EM-SEC owner_key_revealed_* fields).

    Retained for historical compatibility; no longer invoked from owner edit UI
    after EM-UPLOAD-ENCRYPT-H1.
    """
    if not user_may_manage_package_secret(user, req):
        raise SecurePaperAccessError("Not allowed.")
    pkg = get_package_secret(req)
    if not pkg or pkg.access_model != ExamModerationPackageSecret.ACCESS_SHARED_SECRET:
        raise SecurePaperAccessError("No shared package key exists to acknowledge.")
    if pkg.owner_key_revealed_at:
        return False
    pkg.owner_key_revealed_at = timezone.now()
    pkg.owner_key_revealed_by = user
    pkg.save(update_fields=["owner_key_revealed_at", "owner_key_revealed_by"])
    audit_fn(
        user,
        "EXAM_MODERATION_SECURE_KEY_REVEALED",
        "ExamModerationPackageSecret",
        pkg.pk,
        after={
            "moderation_request_id": req.pk,
            "package_secret_id": pkg.pk,
            "generation": pkg.generation,
            "key_fingerprint": pkg.key_fingerprint,
        },
    )
    return True


def user_may_manage_package_secret(user: User, req: ExamModerationRequest) -> bool:
    """Only the request owner may generate or rotate the shared package key."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if req.owner_id != user.id:
        return False
    if req.status == "MODERATION_APPROVED":
        return False
    return True


def has_legacy_grants_without_package(req: ExamModerationRequest) -> bool:
    if uses_shared_package_secret(req):
        return False
    if not has_active_secure_uploads(req):
        return False
    return SecureExamPaperAccessGrant.objects.filter(
        secure_paper__moderation_request=req,
        secure_paper__is_active=True,
        status=SecureExamPaperAccessGrant.STATUS_ACTIVE,
    ).exists()


def _paper_dek(paper: SecureExamPaper) -> bytes:
    return storage_unwrap_dek(
        bytes(paper.storage_wrap_nonce),
        bytes(paper.storage_wrapped_dek),
        paper.pk,
    )


def _wrap_paper_access_dek(paper: SecureExamPaper, dek: bytes, access_key: str, salt: bytes) -> None:
    wrap_nonce, wrapped = wrap_dek(dek, access_key, salt, paper.pk)
    paper.access_wrap_nonce = wrap_nonce
    paper.access_wrapped_dek = wrapped
    paper.save(update_fields=["access_wrap_nonce", "access_wrapped_dek"])


def _rewrap_all_active_papers(req: ExamModerationRequest, access_key: str, pkg: ExamModerationPackageSecret) -> None:
    salt = bytes(pkg.salt)
    for paper in SecureExamPaper.objects.filter(moderation_request=req, is_active=True):
        dek = _paper_dek(paper)
        _wrap_paper_access_dek(paper, dek, access_key, salt)


def _store_server_wrap_seal(pkg: ExamModerationPackageSecret, access_key: str) -> None:
    nonce, sealed = seal_package_secret_for_server(access_key, pkg.pk)
    pkg.server_wrap_seal_nonce = nonce
    pkg.server_wrap_sealed_secret = sealed
    pkg.save(update_fields=["server_wrap_seal_nonce", "server_wrap_sealed_secret"])


def wrap_new_paper_with_existing_package(paper: SecureExamPaper, pkg: ExamModerationPackageSecret, dek: bytes) -> None:
    """
    Wrap a newly uploaded paper DEK using the server-sealed package secret.

    Re-upload behavior (EM-SEC-4B): when a package secret already exists, new uploads
    are auto-wrapped under the current generation without requiring rotation.
    """
    if not pkg.server_wrap_seal_nonce or not pkg.server_wrap_sealed_secret:
        raise SecurePaperAccessError("Package secret is not ready for new uploads.")
    access_key = unseal_package_secret_from_server(
        bytes(pkg.server_wrap_seal_nonce),
        bytes(pkg.server_wrap_sealed_secret),
        pkg.pk,
    )
    _wrap_paper_access_dek(paper, dek, access_key, bytes(pkg.salt))


@transaction.atomic
def generate_package_secret(
    req: ExamModerationRequest,
    *,
    created_by: User,
) -> tuple[ExamModerationPackageSecret, str]:
    """
    Create or replace shared package secret and re-wrap all active secure papers.
    Returns (package_secret, plaintext_once).
    """
    if not has_active_secure_uploads(req):
        raise SecurePaperAccessError("Upload at least one secure file before generating a package key.")
    if req.status == "MODERATION_APPROVED":
        raise SecurePaperAccessError("Package keys cannot be generated after moderation is approved.")

    pkg = get_package_secret(req)
    if pkg:
        raise SecurePaperAccessError(
            "A shared package key already exists. Use Rotate shared key if you need a new one."
        )

    access_key = generate_access_secret()
    salt = secrets.token_bytes(16)
    fingerprint = fingerprint_access_key(access_key, salt)

    pkg = ExamModerationPackageSecret.objects.create(
        moderation_request=req,
        salt=salt,
        key_fingerprint=fingerprint,
        generation=1,
        access_model=ExamModerationPackageSecret.ACCESS_SHARED_SECRET,
        created_by=created_by,
    )

    _rewrap_all_active_papers(req, access_key, pkg)
    _store_server_wrap_seal(pkg, access_key)
    return pkg, access_key


@transaction.atomic
def rotate_package_secret(
    req: ExamModerationRequest,
    *,
    rotated_by: User,
) -> tuple[ExamModerationPackageSecret, str]:
    """Bump generation, re-wrap all active papers, return plaintext once."""
    pkg = get_package_secret(req)
    if not pkg or pkg.access_model != ExamModerationPackageSecret.ACCESS_SHARED_SECRET:
        raise SecurePaperAccessError("No shared package key exists to rotate.")
    if req.status == "MODERATION_APPROVED":
        raise SecurePaperAccessError("Package keys cannot be rotated after moderation is approved.")

    access_key = generate_access_secret()
    salt = secrets.token_bytes(16)
    pkg.salt = salt
    pkg.key_fingerprint = fingerprint_access_key(access_key, salt)
    pkg.generation += 1
    pkg.rotated_at = timezone.now()
    _clear_owner_key_acknowledgement(pkg)
    pkg.save(
        update_fields=[
            "salt",
            "key_fingerprint",
            "generation",
            "rotated_at",
            "owner_key_revealed_at",
            "owner_key_revealed_by",
        ]
    )

    _rewrap_all_active_papers(req, access_key, pkg)
    _store_server_wrap_seal(pkg, access_key)
    return pkg, access_key


def verify_package_access_key(access_key: str, pkg: ExamModerationPackageSecret) -> bool:
    return verify_access_key(access_key, bytes(pkg.salt), pkg.key_fingerprint)


def decrypt_paper_with_package_secret(
    paper: SecureExamPaper,
    access_key: str,
    pkg: ExamModerationPackageSecret,
) -> bytes:
    return decrypt_exam_file_with_package_secret(
        paper,
        access_key,
        salt=bytes(pkg.salt),
        expected_fingerprint_hex=pkg.key_fingerprint,
    )


def package_secret_audit_payload(pkg: ExamModerationPackageSecret, req: ExamModerationRequest) -> dict:
    return {
        "moderation_request_id": req.pk,
        "package_secret_id": pkg.pk,
        "generation": pkg.generation,
        "access_model": pkg.access_model,
        "course_code": req.course_code,
        "key_fingerprint": pkg.key_fingerprint,
    }


def reviewer_role_for_unlock(user: User, req: ExamModerationRequest) -> str | None:
    if user.id == req.moderator_id:
        return SecureExamPaperAccessGrant.ROLE_MODERATOR
    if user.id == req.program_coordinator_id:
        return SecureExamPaperAccessGrant.ROLE_PROGRAM_COORDINATOR
    return None


MODERATOR_PACKAGE_UNLOCK_STATUSES: frozenset[str] = frozenset({"MODERATOR_ASSIGNED"})


def user_may_package_unlock(user: User, req: ExamModerationRequest) -> tuple[bool, str | None]:
    """
    Return (allowed, role) for package unlock.
    Superuser must be assigned moderator/PC; secret alone is never sufficient.
    """
    role = reviewer_role_for_unlock(user, req)
    if not role:
        return False, None
    if role == SecureExamPaperAccessGrant.ROLE_MODERATOR:
        if req.status not in MODERATOR_PACKAGE_UNLOCK_STATUSES:
            return False, role
        return True, role
    from .workflow_status import PC_PACKAGE_REVIEW_STATUSES

    if req.status not in PC_PACKAGE_REVIEW_STATUSES:
        return False, role
    return True, role
