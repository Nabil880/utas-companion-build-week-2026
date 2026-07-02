"""Shared helpers for certificate saved-signature tests (SIG-H2-1C)."""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.accounts.models import UserSavedSignature
from apps.accounts.saved_signature import create_or_replace_saved_signature, get_active_saved_signature

TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)

DISTINCT_SAVED_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x02\x00\x00\x00\x02"
    b"\x08\x06\x00\x00\x00\xf6\x8c\xc4\xb4\x00\x00\x00\x0cIDATx\x9cc"
    b"\xf8\xcf\xc0\x00\x00\x00\x03\x00\x01\x00\x05\xfe\xd4\x00\x00\x00\x00"
    b"IEND\xaeB`\x82"
)

REPLACED_SAVED_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x03\x00\x00\x00\x03"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\x0bIDATx\x9cc"
    b"\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xdc\xcc\x59\xe7\x00\x00\x00\x00"
    b"IEND\xaeB`\x82"
)

LEGACY_PROFILE_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x04\x00\x00\x00\x04"
    b"\x08\x06\x00\x00\x00\x9f\x98\x9d\x6e\x00\x00\x00\x0bIDATx\x9cc"
    b"\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa0\x5e\x48\x87\x00\x00\x00\x00"
    b"IEND\xaeB`\x82"
)


def ensure_saved_signature(
    user: AbstractBaseUser,
    *,
    png_bytes: bytes = TINY_PNG,
    filename: str = "test_sig.png",
) -> None:
    if get_active_saved_signature(user):
        return
    create_or_replace_saved_signature(
        user,
        uploaded_file=SimpleUploadedFile(filename, png_bytes, content_type="image/png"),
        source_type=UserSavedSignature.SOURCE_UPLOADED,
        actor=user,
    )
