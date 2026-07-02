"""
Exam moderation secure paper cryptography (EM-SEC-1).

- AES-256-GCM for file encryption at rest and DEK wrapping.
- SHA-256 HMAC-style fingerprints for access-key verification (never store plaintext keys).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

if TYPE_CHECKING:
    from .models import SecureExamPaper, SecureExamPaperAccessGrant

ACCESS_KEY_BYTES = 32
FILE_DEK_BYTES = 32
GCM_NONCE_BYTES = 12
SALT_BYTES = 16


class SecurePaperAccessError(Exception):
    """Safe, user-facing access failure (no key/content leakage)."""

    default_message = "Access denied. Check the access key and try again."

    def __init__(self, message: str | None = None):
        super().__init__(message or self.default_message)


def generate_access_secret() -> str:
    """High-entropy URL-safe key for manual copy (shown once; never stored)."""
    return secrets.token_urlsafe(ACCESS_KEY_BYTES)


def _aad_bytes(aad_context: str) -> bytes:
    return aad_context.encode("utf-8")


def _wrap_info(paper_id: int) -> bytes:
    return f"exam-paper-dek-wrap:{paper_id}".encode("utf-8")


def fingerprint_access_key(access_key: str, salt: bytes) -> str:
    digest = hmac.new(salt, access_key.encode("utf-8"), hashlib.sha256).digest()
    return digest.hex()


def verify_access_key(access_key: str, salt: bytes, expected_fingerprint_hex: str) -> bool:
    computed = fingerprint_access_key(access_key, salt)
    return hmac.compare_digest(computed, expected_fingerprint_hex)


def derive_wrap_key(access_key: str, salt: bytes, paper_id: int) -> bytes:
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=FILE_DEK_BYTES,
        salt=salt,
        info=_wrap_info(paper_id),
    )
    return hkdf.derive(access_key.encode("utf-8"))


@dataclass(frozen=True)
class EncryptedExamPayload:
    dek: bytes
    nonce: bytes
    ciphertext: bytes
    aad_context: str


def encrypt_exam_file(plain_bytes: bytes, *, aad_context: str) -> EncryptedExamPayload:
    """Encrypt exam bytes with a fresh DEK and 96-bit nonce."""
    dek = secrets.token_bytes(FILE_DEK_BYTES)
    nonce = secrets.token_bytes(GCM_NONCE_BYTES)
    ciphertext = AESGCM(dek).encrypt(nonce, plain_bytes, _aad_bytes(aad_context))
    return EncryptedExamPayload(
        dek=dek,
        nonce=nonce,
        ciphertext=ciphertext,
        aad_context=aad_context,
    )


def wrap_dek(dek: bytes, access_key: str, salt: bytes, paper_id: int) -> tuple[bytes, bytes]:
    """Return (wrap_nonce, wrapped_dek_with_tag)."""
    wrap_key = derive_wrap_key(access_key, salt, paper_id)
    wrap_nonce = secrets.token_bytes(GCM_NONCE_BYTES)
    wrapped = AESGCM(wrap_key).encrypt(wrap_nonce, dek, _wrap_info(paper_id))
    return wrap_nonce, wrapped


def unwrap_dek(
    wrap_nonce: bytes,
    wrapped: bytes,
    access_key: str,
    salt: bytes,
    paper_id: int,
) -> bytes:
    wrap_key = derive_wrap_key(access_key, salt, paper_id)
    try:
        return AESGCM(wrap_key).decrypt(wrap_nonce, wrapped, _wrap_info(paper_id))
    except Exception as exc:
        raise SecurePaperAccessError() from exc


def decrypt_exam_file_with_dek(
    ciphertext: bytes,
    *,
    dek: bytes,
    nonce: bytes,
    aad_context: str,
) -> bytes:
    try:
        return AESGCM(dek).decrypt(nonce, ciphertext, _aad_bytes(aad_context))
    except Exception as exc:
        raise SecurePaperAccessError() from exc


def build_aad_context(*, request_id: int, version: int) -> str:
    return f"exam-moderation:{request_id}:v{version}"


def storage_wrap_dek(dek: bytes, paper_id: int) -> tuple[bytes, bytes]:
    """Wrap DEK with deployment secret for post-approval export only (not reviewer bypass)."""
    from django.conf import settings

    salt = b"utas-companion-exam-paper-storage-v1"
    info = f"exam-paper-storage-wrap:{paper_id}".encode("utf-8")
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=FILE_DEK_BYTES,
        salt=salt,
        info=info,
    )
    storage_key = hkdf.derive(settings.SECRET_KEY.encode("utf-8"))
    wrap_nonce = secrets.token_bytes(GCM_NONCE_BYTES)
    wrapped = AESGCM(storage_key).encrypt(wrap_nonce, dek, info)
    return wrap_nonce, wrapped


def storage_unwrap_dek(wrap_nonce: bytes, wrapped: bytes, paper_id: int) -> bytes:
    from django.conf import settings

    salt = b"utas-companion-exam-paper-storage-v1"
    info = f"exam-paper-storage-wrap:{paper_id}".encode("utf-8")
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=FILE_DEK_BYTES,
        salt=salt,
        info=info,
    )
    storage_key = hkdf.derive(settings.SECRET_KEY.encode("utf-8"))
    return AESGCM(storage_key).decrypt(wrap_nonce, wrapped, info)


def decrypt_stored_exam_ciphertext(paper: SecureExamPaper, ciphertext: bytes) -> bytes:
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


def _handoff_envelope_info(handoff_id: int) -> bytes:
    return f"exam-paper-key-handoff:{handoff_id}".encode("utf-8")


def _derive_handoff_envelope_key(handoff_id: int) -> bytes:
    from django.conf import settings

    salt = b"utas-companion-exam-paper-handoff-v1"
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=FILE_DEK_BYTES,
        salt=salt,
        info=_handoff_envelope_info(handoff_id),
    )
    return hkdf.derive(settings.SECRET_KEY.encode("utf-8"))


def seal_access_key_for_handoff(access_key: str, handoff_id: int) -> tuple[bytes, bytes]:
    """Seal plaintext access key for in-app handoff (never store plaintext in DB)."""
    envelope_key = _derive_handoff_envelope_key(handoff_id)
    nonce = secrets.token_bytes(GCM_NONCE_BYTES)
    sealed = AESGCM(envelope_key).encrypt(
        nonce,
        access_key.encode("utf-8"),
        _handoff_envelope_info(handoff_id),
    )
    return nonce, sealed


def unseal_access_key_from_handoff(nonce: bytes, sealed: bytes, handoff_id: int) -> str:
    envelope_key = _derive_handoff_envelope_key(handoff_id)
    try:
        plain = AESGCM(envelope_key).decrypt(nonce, sealed, _handoff_envelope_info(handoff_id))
    except Exception as exc:
        raise SecurePaperAccessError("This secure key is no longer available.") from exc
    return plain.decode("utf-8")


def _package_secret_server_wrap_info(package_secret_id: int) -> bytes:
    return f"exam-package-secret-server-wrap:{package_secret_id}".encode("utf-8")


def _derive_package_secret_server_wrap_key(package_secret_id: int) -> bytes:
    from django.conf import settings

    salt = b"utas-companion-exam-package-secret-wrap-v1"
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=FILE_DEK_BYTES,
        salt=salt,
        info=_package_secret_server_wrap_info(package_secret_id),
    )
    return hkdf.derive(settings.SECRET_KEY.encode("utf-8"))


def seal_package_secret_for_server(access_key: str, package_secret_id: int) -> tuple[bytes, bytes]:
    """Seal shared package secret for server-side upload re-wrap (never store plaintext)."""
    envelope_key = _derive_package_secret_server_wrap_key(package_secret_id)
    nonce = secrets.token_bytes(GCM_NONCE_BYTES)
    sealed = AESGCM(envelope_key).encrypt(
        nonce,
        access_key.encode("utf-8"),
        _package_secret_server_wrap_info(package_secret_id),
    )
    return nonce, sealed


def unseal_package_secret_from_server(nonce: bytes, sealed: bytes, package_secret_id: int) -> str:
    envelope_key = _derive_package_secret_server_wrap_key(package_secret_id)
    try:
        plain = AESGCM(envelope_key).decrypt(
            nonce, sealed, _package_secret_server_wrap_info(package_secret_id)
        )
    except Exception as exc:
        raise SecurePaperAccessError("Package secret is not available for re-wrap.") from exc
    return plain.decode("utf-8")


def decrypt_exam_file_with_package_secret(
    paper: SecureExamPaper,
    access_key: str,
    *,
    salt: bytes,
    expected_fingerprint_hex: str,
) -> bytes:
    if not paper.is_active:
        raise SecurePaperAccessError()
    if not verify_access_key(access_key, salt, expected_fingerprint_hex):
        raise SecurePaperAccessError()
    if not paper.access_wrap_nonce or not paper.access_wrapped_dek:
        raise SecurePaperAccessError()
    dek = unwrap_dek(
        bytes(paper.access_wrap_nonce),
        bytes(paper.access_wrapped_dek),
        access_key,
        salt,
        paper.pk,
    )
    paper.encrypted_file.open("rb")
    try:
        ciphertext = paper.encrypted_file.read()
    finally:
        paper.encrypted_file.close()
    return decrypt_exam_file_with_dek(
        ciphertext,
        dek=dek,
        nonce=bytes(paper.file_nonce),
        aad_context=paper.aad_context,
    )


def decrypt_exam_file_with_access_key(
    grant: SecureExamPaperAccessGrant,
    paper: SecureExamPaper,
    access_key: str,
    ciphertext: bytes,
) -> bytes:
    if grant.status != "ACTIVE" or not paper.is_active:
        raise SecurePaperAccessError()
    if not verify_access_key(access_key, bytes(grant.salt), grant.key_fingerprint):
        raise SecurePaperAccessError()
    dek = unwrap_dek(
        bytes(grant.wrap_nonce),
        bytes(grant.wrapped_dek),
        access_key,
        bytes(grant.salt),
        paper.pk,
    )
    return decrypt_exam_file_with_dek(
        ciphertext,
        dek=dek,
        nonce=bytes(paper.file_nonce),
        aad_context=paper.aad_context,
    )
